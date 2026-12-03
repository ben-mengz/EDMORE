"""
Dynamical diffraction of crystal domains whose thickness, orientation and displacement vary in space (bent foils,
wedges, grains, particles, strain fields of defects), in the column approximation.

Two models:

ReflectionSet  independent dynamical two-beam solutions for every reflection g (with absorption), valid for any
               orientation.  For each pixel: excitation error s_g from the local orientation (stage tilt, bending,
               lattice rotation, beam tilt), thickness t; amplitudes
                   φ_g = e^{iπst} i q sin(πγt)/γ · e^{iφ(V_g)},   φ_0 = Π_g e^{iπst} [cos(πγt) - i s sin(πγt)/γ],
               q = σ|V_g|/π (= 1/ξ_g) with anomalous absorption, γ = √(s² + q²).  Gives thickness fringes, bend
               contours, bright and dark field, and lattice fringes of the beams that are resolved.

ZoneLUT        zone-axis multislice through the real atoms of the CIF (the twin's SliceCell), on a grid of small
               crystal tilts around the zone axis, recording the exit-wave Fourier coefficients after every period
               of the zone axis: W_b(t, θ).  Pixels interpolate in thickness and tilt.  Dynamical many-beam HRTEM of
               single crystals, bicrystals and large grains on (or near) a zone axis.

Both synthesise the exit wave as ψ(x) = Σ_b W_b(x) exp(2πi g_b·(x - O) - 2πi g_b·u(x)), where O is the lattice
origin and u the elastic displacement field (dislocations), so that lattice fringes bend and terminate at defects.
"""

import math

import numpy as np

from .. import crystal as cr
from ..atomistic import SliceCell, _propagator, fft2 as _fft2, ifft2 as _ifft2


class ReflectionSet:
    def __init__(self, mat, kv=200, g_max=12.0, v_min=0.05, n_max=400, kappa=0.08):
        st = mat.structure
        self.mat, self.kv = mat, kv
        self.lam = cr.wavelength_A(kv) / 10
        self.sigma = cr.sigma_per_VA(kv) * 10                        # rad/(V nm)
        hkl = np.array([h for h in st._hkl_box(10.0 / g_max) if h != (0, 0, 0)], float)
        G = hkl @ st.B * 10.0                                         # 1/nm, crystal Cartesian
        gl = np.linalg.norm(G, axis=1)
        keep = gl <= g_max
        hkl, G, gl = hkl[keep], G[keep], gl[keep]
        V = st.V_g(hkl)
        a = np.abs(V)
        keep = a >= v_min
        hkl, G, gl, V, a = hkl[keep], G[keep], gl[keep], V[keep], a[keep]
        order = np.argsort(-a)[:n_max]
        self.hkl, self.G, self.g, self.V = hkl[order], G[order], gl[order], V[order]
        self.q = self.sigma * np.abs(self.V) / math.pi * (1 + 1j * kappa)     # 1/ξ_g (1/nm) with absorption
        self.ph = np.angle(self.V)
        self.V0 = mat.V0

    def __len__(self):
        return len(self.g)

    def beam_frame(self, R):
        """Reciprocal vectors in the beam frame for orientation R (crystal Cartesian -> beam frame)."""
        return self.G @ np.asarray(R).T

    def excitation(self, Gb, tau_mrad=(0, 0), tilt=None):
        """Excitation errors s (1/nm) of all reflections; tilt = (θx, θy) arrays (rad) of local lattice tilts."""
        tx, ty = tau_mrad[0] * 1e-3, tau_mrad[1] * 1e-3
        gz = Gb[:, 2] + tx * Gb[:, 0] + ty * Gb[:, 1]
        s = -(gz + 0.5 * self.lam * self.g ** 2)
        if tilt is None:
            return s
        thx, thy = tilt
        return s[None, :] + (np.asarray(thx)[:, None] * Gb[None, :, 0] + np.asarray(thy)[:, None] * Gb[None, :, 1])

    def active(self, Gb, tau_mrad=(0, 0), tilt_range=0.0, t_max=100.0, thresh=0.02):
        """Indices of reflections that can be noticeably excited: |q|/|γ| > thresh for some tilt within ±tilt_range."""
        s = self.excitation(Gb, tau_mrad)
        smin = np.maximum(0, np.abs(s) - tilt_range * np.hypot(Gb[:, 0], Gb[:, 1]))
        q = np.abs(self.q)
        amp = q / np.sqrt(smin ** 2 + q ** 2)
        amp = np.minimum(amp, math.pi * q * t_max)                    # kinematic limit for thin crystals
        return np.nonzero(amp > thresh)[0]

    def amplitudes(self, idx, s, t):
        """φ_0 (P,) and φ_g (P, G) for reflections idx with excitation errors s (P, G) and thicknesses t (P,)."""
        t = np.asarray(t, float)[:, None]
        q = self.q[idx][None, :]
        g = np.sqrt(s * s + q * q)
        g = np.where(np.abs(g) < 1e-12, 1e-12, g)
        arg = math.pi * g * t
        e = np.exp(1j * math.pi * s * t)
        sn = np.sin(arg) / g
        phig = e * 1j * q * sn * np.exp(1j * self.ph[idx])[None, :]
        phi0g = e * (np.cos(arg) - 1j * s * sn)
        phi0 = np.prod(phi0g, axis=1) if phi0g.shape[1] else np.ones(t.shape[0], complex)
        # keep the total intensity <= 1 when several strong beams are excited at once
        tot = np.abs(phi0) ** 2 + np.sum(np.abs(phig) ** 2, axis=1)
        f = np.where(tot > 1, 1 / np.sqrt(tot), 1.0)
        return phi0 * f, phig * f[:, None]

    def kinematic_intensity(self, Gb, t, tau_mrad=(0, 0)):
        """Diffracted intensities |φ_g|² of all reflections for one orientation and thickness (diffraction patterns)."""
        s = self.excitation(Gb, tau_mrad)[None, :]
        idx = np.arange(len(self))
        p0, pg = self.amplitudes(idx, s, np.array([t]))
        return np.abs(p0[0]) ** 2, np.abs(pg[0]) ** 2


_LUTS = {}


class ZoneLUT:
    """Zone-axis multislice lookup table W_b(t, θ) for one crystal and zone axis (see module docstring)."""

    def __init__(self, mat, zone, kv=200, g_max=14.0, dx_A=0.1, t_max_nm=120.0, tilt_step_mrad=0.5):
        self.mat, self.zone, self.kv = mat, [int(v) for v in zone], kv
        st = mat.structure
        self.cell = SliceCell(st, self.zone)
        self.lamA = cr.wavelength_A(kv)
        self.sigma = cr.sigma_per_VA(kv)
        n1, n2 = self.cell.grid(dx_A)
        self.n1, self.n2 = n1, n2
        V = self.cell.slice_potentials(n1, n2)
        self.T = np.exp(1j * self.sigma * V).astype(np.complex64)
        H, Kk, Kx, Ky = self.cell.kvec(n1, n2)
        K = np.hypot(Kx, Ky) * 10                                     # 1/nm
        kmax = (2 / 3) * min(n1 / 2 * np.linalg.norm(self.cell.q[0]), n2 / 2 * np.linalg.norm(self.cell.q[1])) * 10
        sel = np.nonzero((K <= min(g_max, kmax)).ravel())[0]
        self.sel = sel
        self.hk = np.stack([H.ravel()[sel], Kk.ravel()[sel]], 1).astype(int)
        # beam vectors in the crystal Cartesian frame (1/nm): K = h q1 + k q2 in (e1, e2) coordinates
        q3 = [self.cell.q[i, 0] * self.cell.e1 + self.cell.q[i, 1] * self.cell.e2 for i in range(2)]
        self.Gc = (self.hk[:, 0:1] * q3[0] + self.hk[:, 1:2] * q3[1]) * 10.0
        self.L_nm = self.cell.L / 10
        self.n_t = max(1, int(math.ceil(t_max_nm / self.L_nm)))
        self.step = tilt_step_mrad
        self.nodes = {}
        self.e1, self.e2, self.ez = self.cell.e1, self.cell.e2, self.cell.ez
        # keep only the beams that carry noticeable amplitude somewhere within ±3 mrad of the zone axis
        strength = np.zeros(len(self.sel))
        for ij in ((0, 0), (6, 0), (0, 6), (-6, -6)):
            strength = np.maximum(strength, np.abs(self._run(*ij)).max(axis=0))
        act = (strength > 2e-3) | np.all(self.hk == 0, axis=1)
        self.sel, self.hk, self.Gc = self.sel[act], self.hk[act], self.Gc[act]
        self.nodes = {}

    def node(self, i, j):
        """Fourier coefficients (n_t, n_beams) at the tilt node (i, j)·step (mrad) in the (e1, e2) frame."""
        key = (i, j)
        if key not in self.nodes:
            if len(self.nodes) > 2000:
                self.nodes.clear()
            self.nodes[key] = self._run(i, j)
        return self.nodes[key]

    def _run(self, i, j):
        tilt = np.array([i, j], float) * self.step * 1e-3
        P, _ = _propagator(self.cell, self.n1, self.n2, self.lamA, self.cell.dz, tilt)
        P = P.astype(np.complex64)
        psi = np.ones((self.n1, self.n2), np.complex64)
        out = np.zeros((self.n_t, len(self.sel)), np.complex64)
        nsl = self.cell.nslice
        for k in range(self.n_t):
            for s in range(nsl):
                psi = _ifft2(_fft2(psi * self.T[s]) * P).astype(np.complex64)
            out[k] = (_fft2(psi) / (self.n1 * self.n2)).ravel()[self.sel]
        return out

    def tilts(self, Rb, tau_mrad=(0, 0), extra=None):
        """Tilt of the beam relative to the zone axis in the crystal's (e1, e2) frame (mrad) for the orientation Rb
        (crystal Cartesian -> beam frame); extra = (θx, θy) arrays of local lattice tilts in the beam frame."""
        Rb = np.asarray(Rb)
        b = np.array([tau_mrad[0] * 1e-3, tau_mrad[1] * 1e-3, 1.0])
        if extra is None:
            bc = Rb.T @ b
            bc /= np.linalg.norm(bc)
            return np.array([bc @ self.e1, bc @ self.e2]) * 1e3
        thx, thy = (np.asarray(v, float) for v in extra)
        # a lattice tilted by +θ looks like a beam tilted by -θ
        B = np.stack([b[0] - thx, b[1] - thy, np.ones_like(thx)], -1)
        bc = B @ Rb
        bc /= np.linalg.norm(bc, axis=-1, keepdims=True)
        return np.stack([bc @ self.e1, bc @ self.e2], -1) * 1e3

    def node_sum(self, i, j):
        """Σ_b |W_b|² (n_t,) at a node (total intensity in the kept beams)."""
        key = ("S", i, j)
        if key not in self.nodes:
            self.nodes[key] = np.sum(np.abs(self.node(i, j)) ** 2, axis=1).astype(np.float32)
        return self.nodes[key]

    def coefficients(self, t_nm, tilt_mrad, beams=None, with_sum=False):
        """W (P, n_beams): bilinear in tilt, linear in thickness; t_nm (P,), tilt_mrad (P, 2).  beams: indices of
        the beams wanted (default all); with_sum: also return Σ_all |W_b|² (P,) interpolated the same way."""
        t = np.asarray(t_nm, float)
        tl = np.atleast_2d(np.asarray(tilt_mrad, float))
        if tl.shape[0] == 1 and len(t) > 1:
            tl = np.repeat(tl, len(t), 0)
        u = tl / self.step
        i0, j0 = np.floor(u[:, 0]).astype(int), np.floor(u[:, 1]).astype(int)
        fi, fj = (u[:, 0] - i0).astype(np.float32), (u[:, 1] - j0).astype(np.float32)
        kt = np.clip(t / self.L_nm - 1, 0, self.n_t - 1)
        k0 = np.floor(kt).astype(int)
        k1 = np.minimum(k0 + 1, self.n_t - 1)
        fk = (kt - k0).astype(np.float32)[:, None]
        bsel = np.arange(len(self.sel)) if beams is None else np.asarray(beams, int)
        W = np.zeros((len(t), len(bsel)), np.complex64)
        Ssum = np.zeros(len(t), np.float32) if with_sum else None
        cells = np.unique(np.stack([i0, j0], 1), axis=0)
        for ci, cj in cells:
            m = (i0 == ci) & (j0 == cj)
            idx = np.nonzero(m)[0] if len(cells) > 1 else slice(None)
            a, b = fi[idx][:, None], fj[idx][:, None]
            kk0, kk1, ff = k0[idx], k1[idx], fk[idx]
            acc = None
            sacc = None
            for di, dj, w in ((0, 0, (1 - a) * (1 - b)), (1, 0, a * (1 - b)), (0, 1, (1 - a) * b), (1, 1, a * b)):
                N = self.node(int(ci) + di, int(cj) + dj)[:, bsel]
                term = (N[kk0] * (1 - ff) + N[kk1] * ff) * w
                acc = term if acc is None else acc + term
                if with_sum:
                    Sn = self.node_sum(int(ci) + di, int(cj) + dj)
                    st = (Sn[kk0] * (1 - ff[:, 0]) + Sn[kk1] * ff[:, 0]) * w[:, 0]
                    sacc = st if sacc is None else sacc + st
            W[idx] = acc
            if with_sum:
                Ssum[idx] = sacc
        thin = t < self.L_nm
        if thin.any():
            vac = np.zeros(len(bsel), np.complex64)
            vac[np.all(self.hk[bsel] == 0, axis=1)] = 1
            f = np.clip(t[thin] / self.L_nm, 0, 1).astype(np.float32)[:, None]
            W[thin] = vac[None, :] * (1 - f) + W[thin] * f
            if with_sum:
                Ssum[thin] = 1 - f[:, 0] + Ssum[thin] * f[:, 0]
        return (W, Ssum) if with_sum else W


def zone_lut(mat, zone, kv=200, t_max_nm=120.0):
    t_max_nm = next(v for v in (60.0, 120.0, 250.0, 500.0, 1e9) if v >= t_max_nm)
    t_max_nm = min(t_max_nm, 500.0)
    key = (mat.name, tuple(int(v) for v in zone), kv, int(t_max_nm))
    if key not in _LUTS:
        _LUTS[key] = ZoneLUT(mat, zone, kv=kv, t_max_nm=t_max_nm)
    return _LUTS[key]


def reflection_set(mat, kv=200):
    key = ("rs", mat.name, kv)
    if key not in _LUTS:
        _LUTS[key] = ReflectionSet(mat, kv)
    return _LUTS[key]


def aperture_pass(Gb_perp, lam_nm, optics):
    """True for beams (reciprocal vectors in the beam frame, 1/nm, (G, 2)) that pass the objective aperture."""
    if not optics.get("obj_in"):
        return np.ones(len(Gb_perp), bool)
    tau = np.array(optics.get("tau_mrad", [0, 0]), float)
    off = np.array(optics.get("obj_off_mrad", [0, 0]), float)
    r = optics.get("obj_r_mrad", 10.0)
    pos = tau + Gb_perp * lam_nm * 1e3
    return np.sum((pos - off) ** 2, axis=1) <= r * r
