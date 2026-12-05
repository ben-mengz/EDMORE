# SPDX-License-Identifier: GPL-3.0-only
# This file contains or uses code that Hüseyin Çelik contributed under the GNU General Public License v3.0
# (tem-alignment-twin, commit 70dcc14). It is therefore distributed under GPL-3.0, not under EDMORE's Apache-2.0;
# see vendor/emtwin/LICENSE.GPL-3.0 and vendor/emtwin/NOTICE.
"""
WaveSim - from ray tracing to coherent waves (Wigner picture), abTEM multislice and wave propagation
======================================================================================================

**Rays as a Wigner function.**  A set of rays leaving one point of the source
with one energy (a *pure state*) samples, in every plane z, a Lagrangian
manifold of the 4-D phase space (x, p): the geometric-optics limit of the
Wigner function of the coherent wave is

    W(x, p) ~ rho(x) delta(p - grad S(x))          (position representation)
            ~ rho~(p) delta(x - grad_p W~(p))       (momentum representation)

with S the eikonal (optical path) and p the *canonical* slope
(p = x' - kappa J x, kappa = eta B_z / (2 sqrt(phi_hat)), the Busch / Larmor
term in magnetic fields).  The coherent wave is therefore reconstructed from
the rays by

1. fitting smooth maps launch-coordinate u -> x(u), p(u) (launch
   coordinates = normalised aperture coordinates of the rays);
2. choosing the representation in which the manifold is a graph (no
   caustic): position representation if det(dx/du) has no zero (e.g.
   parallel illumination of a TEM specimen), momentum representation if
   det(dp/du) has no zero (a focused probe, where all rays cross);
3. integrating the gradient field (eikonal):  p = grad_x S(x)  or
   x = grad_p W(p), by a least-squares fit of a polynomial potential (the
   momentum-space version *is* the wave-aberration function, so the fit
   directly yields the probe aberrations C1, A1, B2, C3 ... in Krivanek
   notation);
4. amplitude from the ray density (Jacobian; transport of intensity):
   |psi|^2 = I0(u) / |det(dx/du)|  (or |det(dp/du)| in momentum space), with
   the aperture rim from the rim rays (soft edge);
5. psi = sqrt(rho) exp(2 pi i S / lambda)  or  psi~(k) = sqrt(rho~)
   exp(-2 pi i W(lambda k) / lambda), transformed to real space on the
   specimen grid.

A *mixed state* (finite source size, energy spread) is an incoherent sum of
such pure states (``coherence_modes``); the rays of a Monte-Carlo beam form
the classical (smoothed) Wigner function, see ``ray_phase_space`` and
``wigner_1d`` for comparisons.

**Specimen.**  ``mos2_specimen`` builds a (2H) MoS2 monolayer with ASE,
``transmit`` runs the abTEM multislice (Lobato potentials, infinite
projection) for the reconstructed incident wave.

**Propagation through subsequent elements.**

* ``far_field_to_detector``: diffraction-type planes (detector far from an
  image plane, e.g. Timepix3 below the specimen in the SEM): generalised
  Fresnel/Collins integral with the canonical transfer matrix from RaySim
  (chirp e^{i pi x B^-1 A x / lambda} if the Fresnel number is not
  negligible) and the *non-linear*, ray-traced angle -> detector map
  (includes the aberrations, rotation and misalignment of the post-specimen
  lens), evaluated per pixel with the Jacobian.
* ``image_to_detector``: image planes (TEM): object-referred wave
  aberrations of the whole imaging system (objective + corrector +
  projector + filter) from ray tracing, exp(-i chi(k)) with objective
  aperture, then lateral magnification / rotation onto the camera pixels.
* ``propagate_collins``: general linear canonical transform to any plane
  (e.g. the energy-selecting slit plane of the imaging filter).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np
from scipy import ndimage

from . import aberrations as ab
from .RaySim import RaySim, Rays, wavelength, phi_hat, ETA

J2 = np.array([[0.0, -1.0], [1.0, 0.0]])


# =============================================================================
# data containers
# =============================================================================
@dataclass
class CoherentWave:
    """Complex wave psi[ix, iy] (x along axis 0, as in abTEM) on a grid with
    spacing ``sampling`` = (dx, dy) [m]; the array centre (index N//2) is at
    the lab position ``origin`` (x0, y0) in the plane z."""
    array: np.ndarray
    sampling: Tuple[float, float]
    energy: float                       # kinetic energy [eV]
    z: float
    origin: Tuple[float, float] = (0.0, 0.0)
    label: str = ""
    meta: Dict = field(default_factory=dict)

    @property
    def wavelength(self) -> float:
        return wavelength(self.energy)

    @property
    def gpts(self):
        return self.array.shape

    @property
    def extent(self):
        return (self.array.shape[0] * self.sampling[0], self.array.shape[1] * self.sampling[1])

    def coords(self):
        nx, ny = self.array.shape
        x = self.origin[0] + (np.arange(nx) - nx // 2) * self.sampling[0]
        y = self.origin[1] + (np.arange(ny) - ny // 2) * self.sampling[1]
        return x, y

    @property
    def intensity(self):
        return np.abs(self.array) ** 2

    def norm(self) -> float:
        return float(np.sum(self.intensity) * self.sampling[0] * self.sampling[1])

    def to_abtem(self):
        import abtem
        return abtem.Waves(np.asarray(self.array, np.complex64), energy=self.energy,
                           sampling=(self.sampling[0] * 1e10, self.sampling[1] * 1e10))

    def copy(self, array=None, **kw):
        d = dict(array=self.array.copy() if array is None else array, sampling=self.sampling, energy=self.energy,
                 z=self.z, origin=self.origin, label=self.label, meta=dict(self.meta))
        d.update(kw)
        return CoherentWave(**d)


@dataclass
class Specimen:
    atoms: object
    potential: object
    gpts: Tuple[int, int]
    sampling: Tuple[float, float]       # m
    extent: Tuple[float, float]         # m
    info: Dict = field(default_factory=dict)


# =============================================================================
# polynomial maps (launch coordinates -> phase space)
# =============================================================================
def _poly_terms(u, deg):
    cols = []
    for n in range(deg + 1):
        for i in range(n + 1):
            cols.append(u[:, 0] ** (n - i) * u[:, 1] ** i)
    return np.stack(cols, 1)


def _poly_jac(u, coef, deg):
    """Jacobian d f / d u of a 2-component polynomial map with coefficients coef (nterm, 2)."""
    dx, dy = [], []
    for n in range(deg + 1):
        for i in range(n + 1):
            a, b = n - i, i
            dx.append(a * u[:, 0] ** max(a - 1, 0) * u[:, 1] ** b if a > 0 else 0 * u[:, 0])
            dy.append(b * u[:, 0] ** a * u[:, 1] ** max(b - 1, 0) if b > 0 else 0 * u[:, 0])
    Dx = np.stack(dx, 1) @ coef          # (N, 2): d f_k / d u_x
    Dy = np.stack(dy, 1) @ coef
    return np.stack([Dx, Dy], 2)         # J[n, k, j] = d f_k / d u_j


class PolyMap:
    """Least-squares polynomial map R^2 -> R^2 with input/output scaling."""

    def __init__(self, u, f, deg=5):
        self.deg = deg
        self.us = np.max(np.abs(u)) or 1.0
        self.fo = f.mean(0)
        self.fs = np.max(np.abs(f - self.fo)) or 1.0
        A = _poly_terms(u / self.us, deg)
        self.coef, *_ = np.linalg.lstsq(A, (f - self.fo) / self.fs, rcond=None)
        self.rms = float(np.sqrt(np.mean((A @ self.coef - (f - self.fo) / self.fs) ** 2))) * self.fs

    def __call__(self, u):
        u = np.atleast_2d(u)
        return _poly_terms(u / self.us, self.deg) @ self.coef * self.fs + self.fo

    def jac(self, u):
        u = np.atleast_2d(u)
        return _poly_jac(u / self.us, self.coef, self.deg) * self.fs / self.us

    def det(self, u):
        Jm = self.jac(u)
        return Jm[:, 0, 0] * Jm[:, 1, 1] - Jm[:, 0, 1] * Jm[:, 1, 0]


def _tukey(n, frac):
    """Cosine-tapered window (suppresses FFT streaks from the finite box)."""
    w = np.ones(n)
    m = max(1, int(frac * n))
    ramp = 0.5 * (1 - np.cos(np.pi * np.arange(m) / m))
    w[:m] = ramp
    w[-m:] = ramp[::-1]
    return w


def _rim_radius_function(points, center):
    """Radius of a closed rim (points (N,2)) as a function of azimuth about center."""
    d = points - center
    ang = np.arctan2(d[:, 1], d[:, 0])
    rad = np.hypot(d[:, 0], d[:, 1])
    o = np.argsort(ang)
    ang, rad = ang[o], rad[o]
    ang = np.concatenate([ang - 2 * np.pi, ang, ang + 2 * np.pi])
    rad = np.concatenate([rad, rad, rad])
    return lambda a: np.interp(a, ang, rad)


# =============================================================================
# WaveSim
# =============================================================================
class WaveSim:
    """Coherent / partially coherent wave optics on top of a solved RaySim."""

    def __init__(self, rs: RaySim):
        self.rs = rs
        self.scope = rs.scope

    # ------------------------------------------------------------------ phase space
    def phase_space(self, rays: Rays, z: float, canonical: bool = True):
        """Ray positions and (canonical) slopes at plane z: (x (N,2), p (N,2), alive)."""
        res = self.rs.trace(rays, planes=[(z, "p")], apertures=False)
        o, al = res.at("p")
        x, t = o[:, :2], o[:, 2:]
        if canonical:
            k = self.rs.kappa(z)
            t = t - k * x @ J2.T                    # p = x' - kappa J x
        return x, t, al & np.all(np.isfinite(o), 1)

    def manifold_quality(self, u, x, p, deg=5):
        """How well the Lagrangian manifold projects on x and on p:
        q = min|det| / max|det| of the Jacobians over the launch disc and
        whether det changes sign (caustic)."""
        mx, mp = PolyMap(u, x, deg), PolyMap(u, p, deg)
        g = np.linspace(-0.98, 0.98, 41)
        U = np.array([(a, b) for a in g for b in g if a * a + b * b <= 0.98 ** 2]) * mx.us
        dx, dp = mx.det(U), mp.det(U)
        qx = np.min(np.abs(dx)) / np.max(np.abs(dx)) if np.any(dx) else 0.0
        qp = np.min(np.abs(dp)) / np.max(np.abs(dp)) if np.any(dp) else 0.0
        if np.min(dx) * np.max(dx) < 0:
            qx = 0.0
        if np.min(dp) * np.max(dp) < 0:
            qp = 0.0
        return dict(q_position=float(qx), q_momentum=float(qp), map_x=mx, map_p=mp)

    def wave_from_rays(self, rays: Rays, z: float, gpts: Tuple[int, int], sampling: Tuple[float, float],
                       origin=None, representation: str = "auto", max_order: int = 5, deg: int = 5,
                       edge_px: float = 0.7, label: str = "", normalize: str = "auto") -> Tuple[CoherentWave, Dict]:
        """Coherent wave in plane z from a pure-state ray bundle (all rays from one
        source point, one energy; ray 0 = chief ray; ``rays.u`` = launch
        coordinates; ``rays.info['rim']`` = rim rays).  ``gpts``/``sampling``
        define the output grid (e.g. that of the specimen potential)."""
        if not rays.pure:
            raise ValueError("wave_from_rays needs a pure state (one source point, one energy)")
        dE = float(rays.dE[0])
        E = self.rs.energy_at(z) + dE
        lam = wavelength(E)
        x, p, ok = self.phase_space(rays, z)
        rim = rays.info.get("rim", slice(0, 0))
        grid = rays.info.get("grid", slice(1, rays.n))
        idx = np.arange(rays.n)
        g_idx = idx[grid][ok[grid]]
        r_idx = idx[rim][ok[rim]] if isinstance(rim, slice) else np.array([], int)
        u = rays.u
        mq = self.manifold_quality(u[g_idx], x[g_idx], p[g_idx], deg)
        rep = representation
        if rep == "auto":
            rep = "momentum" if mq["q_momentum"] >= mq["q_position"] else "position"
        xc = x[0]
        if origin is None:
            origin = tuple(xc) if rep == "momentum" else (0.0, 0.0)
        nx, ny = gpts
        dx, dy = sampling
        info = dict(representation=rep, quality=mq, wavelength=lam, energy=E, chief=np.r_[x[0], p[0]],
                    z=z, dE=dE)
        if rep == "momentum":
            # --- W(p): x - x_c = grad_p W
            th = p[g_idx]
            coef, rms = ab.fit(th, x[g_idx] - xc, max_order=max_order, exclude=("C01_a", "C01_b"))
            info.update(coef=coef, fit_rms=rms, haider=ab.to_haider(coef))
            kx = np.fft.fftfreq(nx, dx)
            ky = np.fft.fftfreq(ny, dy)
            KX, KY = np.meshgrid(kx, ky, indexing="ij")
            TX, TY = lam * KX, lam * KY
            # amplitude: ray density in p (inverse map p -> u)
            inv = PolyMap(p[g_idx], u[g_idx], deg)
            T = np.stack([TX.ravel(), TY.ravel()], 1)
            dens = np.abs(inv.det(T)).reshape(TX.shape)
            if len(r_idx) >= 8:
                pc = p[0]
                rimf = _rim_radius_function(p[r_idx], pc)
                ang = np.arctan2(TY - pc[1], TX - pc[0])
                rr = np.hypot(TX - pc[0], TY - pc[1])
                dk = lam / max(nx * dx, ny * dy)
                A = np.clip((rimf(ang) - rr) / (edge_px * dk) + 0.5, 0, 1)
                info["alpha"] = float(np.mean(np.hypot(*(p[r_idx] - pc).T)))
            else:
                A = np.ones_like(TX)
            W = ab.W_eval(coef, TX, TY, max_order)
            # chief-ray position relative to the grid origin -> linear phase
            sx, sy = xc[0] - origin[0], xc[1] - origin[1]
            psi_k = np.sqrt(A * dens) * np.exp(-2j * np.pi * W / lam) * np.exp(-2j * np.pi * (KX * sx + KY * sy))
            psi = np.fft.fftshift(np.fft.ifft2(psi_k))
            if normalize in ("auto", "probability"):
                psi = psi / math.sqrt(np.sum(np.abs(psi) ** 2) * dx * dy)
        else:
            # --- S(x): p = grad_x S  (incl. tilt = linear term)
            xx = x[g_idx]
            ref = np.array(origin)
            coef, rms = ab.fit(xx - ref, p[g_idx], max_order=max_order)
            info.update(coef_position=coef, fit_rms=rms)
            X = origin[0] + (np.arange(nx) - nx // 2) * dx
            Y = origin[1] + (np.arange(ny) - ny // 2) * dy
            XX, YY = np.meshgrid(X, Y, indexing="ij")
            S = ab.W_eval(coef, XX - ref[0], YY - ref[1], max_order)
            inv = PolyMap(xx, u[g_idx], deg)
            P = np.stack([XX.ravel(), YY.ravel()], 1)
            dens = np.abs(inv.det(P)).reshape(XX.shape)
            if len(r_idx) >= 8:
                rimf = _rim_radius_function(x[r_idx], xc)
                ang = np.arctan2(YY - xc[1], XX - xc[0])
                rr = np.hypot(XX - xc[0], YY - xc[1])
                A = np.clip((rimf(ang) - rr) / (edge_px * max(dx, dy)) + 0.5, 0, 1)
                info["illuminated_radius"] = float(np.mean(np.hypot(*(x[r_idx] - xc).T)))
            else:
                A = np.ones_like(XX)
            info["mean_tilt"] = p[g_idx].mean(0)
            psi = np.sqrt(A * dens) * np.exp(2j * np.pi * S / lam)
            if normalize in ("auto", "plane"):
                psi = psi / math.sqrt(np.mean(np.abs(psi) ** 2))       # plane-wave convention |psi| ~ 1
        wave = CoherentWave(psi.astype(np.complex128), (dx, dy), E, z, tuple(origin), label or f"wave at z={z * 1e3:.3f} mm",
                            meta=dict(representation=rep))
        return wave, info

    def incident_wave(self, specimen: Specimen, limit: Optional[str] = None, dE: float = 0.0, source_xy=(0.0, 0.0),
                      n_grid: int = 21, n_rim: int = 72, representation: str = "auto", z: Optional[float] = None,
                      **kw) -> Tuple[CoherentWave, Dict]:
        """Pure-state wave at the specimen plane from a point of the source
        filling the limiting aperture ``limit`` (default: the last aperture
        above the specimen), on the grid of ``specimen``."""
        sc = self.scope
        z = sc.sample.z if z is None else z
        if limit is None:
            aps = [e for e in sc.elements if e.model == "aperture" and e.z < z]
            limit = aps[-1].name
        rays = self.rs.point_source_rays(limit, n_grid=n_grid, n_rim=n_rim, dE=dE, source_xy=source_xy)
        return self.wave_from_rays(rays, z, specimen.gpts, specimen.sampling, representation=representation, **kw)

    # ------------------------------------------------------------------ Wigner functions
    @staticmethod
    def wigner_1d(psi_line: np.ndarray, dx: float, wavelength_m: float):
        """Wigner function W(x, theta) of a 1-D wave (theta = lambda k).
        Returns (W (N, N) [x, theta], x offsets, theta)."""
        f = np.asarray(psi_line, complex)
        N = len(f)
        Wd = np.zeros((N, N))
        n = np.arange(N)
        for i in range(N):
            s = np.arange(-min(i, N - 1 - i), min(i, N - 1 - i) + 1)
            c = np.zeros(N, complex)
            c[s % N] = f[i + s] * np.conj(f[i - s])
            Wd[i] = np.fft.fftshift(np.fft.fft(c)).real
        theta = np.fft.fftshift(np.fft.fftfreq(N, 2 * dx)) * wavelength_m
        x = (n - N // 2) * dx
        return Wd, x, theta

    def ray_phase_space(self, rays: Rays, z: float, cut: float = None, axis: int = 0):
        """(x, p) samples of the rays in plane z along one transverse axis, for
        rays with |other coordinate| < cut (default: all)."""
        x, p, ok = self.phase_space(rays, z)
        o = 1 - axis
        sel = ok if cut is None else ok & (np.abs(x[:, o]) < cut)
        return x[sel, axis], p[sel, axis], rays.weight[sel]

    # ------------------------------------------------------------------ specimen (abTEM)
    def mos2_specimen(self, extent: float = 5e-9, sampling: float = 0.025e-9, slice_thickness: float = 0.5e-10,
                      structure: Optional[Dict] = None, vacuum: float = 2e-10) -> Specimen:
        """MoS2 (2H) monolayer, orthogonal cell repeated to ~``extent`` [m],
        abTEM potential (Lobato, infinite projection)."""
        import abtem
        from ase.build import mx2
        st = dict(structure or {})
        if self.scope.sample is not None:
            st = {**self.scope.sample.params.get("structure", {}), **st}
        a = float(st.get("lattice_constant", 3.19e-10)) * 1e10
        t = float(st.get("layer_thickness", 3.19e-10)) * 1e10
        atoms = mx2("MoS2", kind=str(st.get("kind", "2H")), a=a, thickness=t, vacuum=vacuum * 1e10)
        atoms = abtem.orthogonalize_cell(atoms)
        cx, cy = atoms.cell[0, 0], atoms.cell[1, 1]
        rep = (max(1, int(round(extent * 1e10 / cx))), max(1, int(round(extent * 1e10 / cy))))
        atoms = atoms * (rep[0], rep[1], 1)
        Lx, Ly = atoms.cell[0, 0], atoms.cell[1, 1]
        gpts = (int(2 * round(Lx / (sampling * 1e10) / 2)), int(2 * round(Ly / (sampling * 1e10) / 2)))
        pot = abtem.Potential(atoms, gpts=gpts, slice_thickness=slice_thickness * 1e10, projection="infinite",
                              parametrization="lobato")
        samp = (Lx / gpts[0] * 1e-10, Ly / gpts[1] * 1e-10)
        return Specimen(atoms, pot, gpts, samp, (Lx * 1e-10, Ly * 1e-10),
                        dict(repetitions=rep, lattice_constant=a * 1e-10, formula="MoS2", kind=st.get("kind", "2H"),
                             n_atoms=len(atoms), num_slices=pot.num_slices))

    def transmit(self, wave: CoherentWave, specimen: Specimen) -> CoherentWave:
        """Multislice transmission (abTEM) of ``wave`` through ``specimen``."""
        if tuple(wave.gpts) != tuple(specimen.gpts):
            raise ValueError("wave and specimen grids differ")
        w = wave.to_abtem()
        ex = w.multislice(specimen.potential).compute()
        arr = np.asarray(ex.array, complex)
        return wave.copy(array=arr, label="exit wave", meta=dict(wave.meta, specimen=specimen.info.get("formula")))

    # ------------------------------------------------------------------ propagation helpers
    def _detector_pixels(self, det, roi=None, supersample=1):
        """Lab coordinates (in the detector plane frame) of pixel (sub)centres.
        Returns (Xloc, Yloc) arrays (n, n, s*s) in the detector frame and the
        pixel area.  roi = (i0, i1, j0, j1) (pixel index ranges)."""
        nx, ny = det.npix
        i0, i1, j0, j1 = roi or (0, nx, 0, ny)
        ss = (np.arange(supersample) + 0.5) / supersample - 0.5
        I, Jn = np.meshgrid(np.arange(i0, i1), np.arange(j0, j1), indexing="ij")
        X = [((I + ox) - (nx - 1) / 2) * det.pixel_size[0] for ox in ss for oy in ss]
        Y = [((Jn + oy) - (ny - 1) / 2) * det.pixel_size[1] for ox in ss for oy in ss]
        return np.stack(X, -1), np.stack(Y, -1), det.pixel_size[0] * det.pixel_size[1]

    def angle_map(self, z0: float, z1: float, theta_max: float, dE: float = 0.0, n_grid: int = 25, deg: int = 5,
                  det=None, x0=(0.0, 0.0), refine_pupil: bool = False):
        """Ray-traced (non-linear) map canonical angle at z0 -> position at z1
        (in the detector frame if ``det`` is given) for rays from point x0,
        plus its polynomial inverse.  Rays stopped by apertures between z0
        and z1 (e.g. the bore of a post-specimen lens) define the angular
        acceptance ``limit(phi)``; the maps are fitted to transmitted rays only.
        For diffraction, refine the grid around a small pupil if the full detector angle undersamples it."""
        ax = np.linspace(-1, 1, n_grid)
        grid = np.stack(np.meshgrid(ax, ax, indexing="ij"), axis=-1).reshape(-1, 2)
        k0 = self.rs.kappa(z0, dE)
        x0 = np.asarray(x0, float)
        min_rays = (deg + 1)*(deg + 2)  # twice the number of polynomial coefficients
        for _ in range(10 if refine_pupil else 1):
            T = grid * theta_max
            slopes = T + k0 * (J2 @ x0)                  # kinetic slope from canonical
            S = np.hstack([np.tile(x0, (len(T), 1)), slopes])
            rays = Rays(z0, S, np.full(len(T), dE), np.ones(len(T)), grid)
            res = self.rs.trace(rays, planes=[(z1, "o")], apertures=True)
            o, al = res.at("o")
            ok = al & np.all(np.isfinite(o), 1)
            if not refine_pupil or np.count_nonzero(ok) >= min_rays:
                break
            theta_max *= 0.5
        else:
            raise RuntimeError("Too few transmitted rays to resolve the diffraction pupil")
        # acceptance: largest transmitted angle per azimuth sector
        ang = np.arctan2(T[:, 1], T[:, 0])
        rad = np.hypot(T[:, 0], T[:, 1])
        nb = 36
        edges = np.linspace(-np.pi, np.pi, nb + 1)
        lim = np.full(nb, np.inf)
        for b in range(nb):
            sel = (ang >= edges[b]) & (ang < edges[b + 1])
            if np.any(sel & ~ok):
                blocked = rad[sel & ~ok].min()
                passed = rad[sel & ok & (rad < blocked)]
                lim[b] = 0.5 * (blocked + (passed.max() if len(passed) else 0.0))
        X = o[ok, :2]
        if det is not None:
            Xl = (det.R.T @ (np.hstack([X, np.full((len(X), 1), det.z)]) - det.center).T).T[:, :2]
        else:
            Xl = X
        fwd = PolyMap(T[ok], Xl, deg)
        inv = PolyMap(Xl, T[ok], deg)
        centers = 0.5 * (edges[1:] + edges[:-1])
        finite = np.isfinite(lim)

        def limit(phi):
            if not np.any(finite):
                return np.full_like(np.asarray(phi, float), np.inf)
            l2 = np.where(finite, lim, np.max(lim[finite]) * 10)
            return np.interp(phi, np.r_[centers - 2 * np.pi, centers, centers + 2 * np.pi], np.r_[l2, l2, l2])
        return dict(forward=fwd, inverse=inv, theta=T[ok], X=Xl, rms=(fwd.rms, inv.rms), limit=limit,
                    acceptance=float(np.min(lim)) if np.any(finite) else np.inf)

    def far_field_to_detector(self, wave: CoherentWave, det=None, dE: float = 0.0, pad: int = 2,
                              supersample: int = 2, theta_max: Optional[float] = None, roi=None,
                              amap=None, taper: float = 0.1) -> Dict:
        """Intensity (electrons per pixel for a normalised wave) on a detector
        far from any image plane: Fraunhofer/Collins propagation with the
        ray-traced angle -> pixel map (rotation, PSL aberrations, misalignment)."""
        det = det or self.scope.detectors[-1]
        lam = wave.wavelength
        tr = self.rs.transfer(wave.z, det.z, dE)
        Bk = tr["M_can"][:2, 2:]
        A = tr["M_can"][:2, :2]
        nx, ny = wave.gpts
        dx, dy = wave.sampling
        x, y = wave.coords()
        XX, YY = np.meshgrid(x - wave.origin[0], y - wave.origin[1], indexing="ij")
        Q = np.linalg.solve(Bk, A)
        Q = 0.5 * (Q + Q.T)
        fres = float(np.max(np.abs(Q)) * (max(wave.extent) / 2) ** 2 / lam)
        psi = wave.array
        if fres > 0.05:
            psi = psi * np.exp(1j * np.pi / lam * (Q[0, 0] * XX ** 2 + 2 * Q[0, 1] * XX * YY + Q[1, 1] * YY ** 2))
        if taper:
            psi = psi * _tukey(nx, taper)[:, None] * _tukey(ny, taper)[None, :]
        NPx, NPy = nx * pad, ny * pad
        big = np.zeros((NPx, NPy), complex)
        ox, oy = NPx // 2 - nx // 2, NPy // 2 - ny // 2
        big[ox:ox + nx, oy:oy + ny] = psi
        F = np.fft.fftshift(np.fft.fft2(np.fft.ifftshift(big))) * dx * dy        # continuous FT, origin-centred
        dkx, dky = 1.0 / (NPx * dx), 1.0 / (NPy * dy)
        if amap is None:
            tmax = theta_max or self._detector_theta_max(det, Bk)
            amap = self.angle_map(wave.z, det.z, tmax, dE, det=det, x0=wave.origin)
        Xl, Yl, apix = self._detector_pixels(det, roi, supersample)
        P = np.stack([Xl.ravel(), Yl.ravel()], 1)
        T = amap["inverse"](P)
        jac = np.abs(amap["inverse"].det(P))
        acc = np.hypot(T[:, 0], T[:, 1]) <= amap["limit"](np.arctan2(T[:, 1], T[:, 0]))
        tfit = np.max(np.hypot(*amap["theta"].T))
        acc &= np.hypot(T[:, 0], T[:, 1]) <= tfit
        # A polynomial inverse can fold back into the pupil when extrapolated.
        fitted = amap["X"]
        acc &= np.all((P >= fitted.min(axis=0)) & (P <= fitted.max(axis=0)), axis=1)
        kx, ky = T[:, 0] / lam, T[:, 1] / lam
        ix = kx / dkx + NPx // 2
        iy = ky / dky + NPy // 2
        re = ndimage.map_coordinates(F.real, [ix, iy], order=1, mode="constant")
        im = ndimage.map_coordinates(F.imag, [ix, iy], order=1, mode="constant")
        I = (re ** 2 + im ** 2) / lam ** 2 * jac * apix * acc
        I = I.reshape(Xl.shape).mean(-1)
        return dict(intensity=I, detector=det.name, fresnel_number=fres, angle_map=amap, transfer=tr,
                    theta_max=float(np.max(np.hypot(T[:, 0], T[:, 1]))), total=float(I.sum()))

    def _detector_theta_max(self, det, Bk):
        half = 0.5 * math.hypot(det.npix[0] * det.pixel_size[0], det.npix[1] * det.pixel_size[1])
        s = np.linalg.svd(np.linalg.inv(Bk), compute_uv=False)[0]
        return 1.15 * half * s

    def imaging_transfer(self, z_obj: float, z_img: float, theta_max: float, dE: float = 0.0, max_order: int = 5,
                         n_grid: int = 11) -> Dict:
        """Object-referred aberrations + lateral magnification of the imaging
        z_obj -> z_img (RaySim), for energy deviation dE."""
        a = self.rs.imaging_aberrations(z_obj, z_img, theta_max, n_grid=n_grid, max_order=max_order, dE=dE)
        # position of the image of the object origin
        S = np.zeros((1, 4))
        res = self.rs.trace(Rays(z_obj, S, np.full(1, dE), np.ones(1), np.zeros((1, 2))), planes=[(z_img, "i")],
                            apertures=False)
        a["image_origin"] = res.at("i")[0][0, :2]
        return a

    def image_to_detector(self, wave: CoherentWave, det=None, dE: float = 0.0, transfer: Optional[Dict] = None,
                          objective_aperture=None, theta_max_fit: float = 20e-3,
                          extra_coef: Optional[Dict] = None, roi=None, supersample: int = 1) -> Dict:
        """Image of ``wave`` (object plane) on a detector in an image plane:
        psi_img = IFFT[ FFT(psi) exp(-2 pi i W(lambda k)/lambda) aperture ], then
        mapped through the lateral magnification matrix onto the pixels."""
        det = det or self.scope.detectors[-1]
        lam = wave.wavelength
        if transfer is None:
            transfer = self.imaging_transfer(wave.z, det.z, theta_max_fit, dE)
        coef = dict(transfer["coef"])
        for k, v in (extra_coef or {}).items():
            coef[k] = coef.get(k, 0.0) + v
        nx, ny = wave.gpts
        dx, dy = wave.sampling
        KX, KY = np.meshgrid(np.fft.fftfreq(nx, dx), np.fft.fftfreq(ny, dy), indexing="ij")
        TX, TY = lam * KX, lam * KY
        W = ab.W_eval(coef, TX, TY, 5)
        H = np.exp(-2j * np.pi * W / lam)
        if objective_aperture is not None:
            # angle (rad) or callable limit(phi) (e.g. angle_map(...)['limit'] from traced rays)
            dk = 1.0 / max(nx * dx, ny * dy)
            lim = objective_aperture(np.arctan2(KY, KX)) if callable(objective_aperture) else objective_aperture
            H = H * np.clip((lim / lam - np.hypot(KX, KY)) / (0.7 * dk) + 0.5, 0, 1)
        psi_img = np.fft.ifft2(np.fft.fft2(wave.array) * H)
        # map to pixels: X_det_frame = R^T (A x + offset) ...
        A = transfer["A"]
        apix = float(np.prod(det.pixel_size))
        area_scale = abs(np.linalg.det(A))
        I0 = np.abs(psi_img) ** 2
        if math.sqrt(apix / area_scale) >= min(wave.extent) / 2:
            # Integrate a patch spanning only a few camera pixels. Pixel-centre sampling can miss it entirely.
            i0, i1, j0, j1 = roi or (0, det.npix[0], 0, det.npix[1])
            xy = np.stack(np.meshgrid(*wave.coords(), indexing="ij"), axis=-1).reshape(-1, 2)
            points = xy @ A.T + transfer["image_origin"] - det.center[:2]
            local = points @ det.R[:2, :2]
            ix, iy = np.floor(local / det.pixel_size + np.asarray(det.npix) / 2).astype(int).T
            inside = (ix >= i0) & (ix < i1) & (iy >= j0) & (iy < j1)
            I = np.zeros((max(i1 - i0, 0), max(j1 - j0, 0)))
            np.add.at(I, (ix[inside] - i0, iy[inside] - j0), I0.ravel()[inside] * (dx * dy * area_scale / apix))
        else:
            Xl, Yl, _ = self._detector_pixels(det, roi, supersample)
            P = np.stack([Xl.ravel(), Yl.ravel()], 1)
            Pl = P @ det.R[:2, :2].T + det.center[:2]                             # lab
            xo = np.linalg.solve(A, (Pl - transfer["image_origin"]).T).T         # object coordinates
            ix = (xo[:, 0] - wave.origin[0]) / dx + nx // 2
            iy = (xo[:, 1] - wave.origin[1]) / dy + ny // 2
            I = ndimage.map_coordinates(I0, [ix % nx, iy % ny], order=1, mode="grid-wrap")
            inside = (ix >= 0) & (ix < nx) & (iy >= 0) & (iy < ny)
            I = np.where(inside, I, np.nan).reshape(Xl.shape).mean(-1)
        return dict(intensity=I, image_wave=wave.copy(array=psi_img, label="image (object coordinates)"),
                    pixel_area_at_object=apix / area_scale,
                    coef=coef, transfer=transfer, detector=det.name,
                    magnification=float(math.sqrt(area_scale)),
                    rotation_deg=float(math.degrees(math.atan2(A[1, 0] - A[0, 1], A[0, 0] + A[1, 1]))))

    def propagate_collins(self, wave: CoherentWave, z1: float, dE: float = 0.0, gpts=None, sampling=None,
                          pad: int = 2, taper: float = 0.15) -> CoherentWave:
        """Linear canonical (generalised Collins) transform of ``wave`` to plane z1
        (any plane with non-singular B block, e.g. a diffraction / slit plane),
        output on a grid matched to B (default)."""
        lam = wave.wavelength
        tr = self.rs.transfer(wave.z, z1, dE)
        Mn = tr["M_can"]
        A, B, D = Mn[:2, :2], Mn[:2, 2:], Mn[2:, 2:]
        nx, ny = wave.gpts
        dx, dy = wave.sampling
        x, y = wave.coords()
        XX, YY = np.meshgrid(x - wave.origin[0], y - wave.origin[1], indexing="ij")
        Q = np.linalg.solve(B, A)
        Q = 0.5 * (Q + Q.T)
        psi = wave.array * np.exp(1j * np.pi / lam * (Q[0, 0] * XX ** 2 + 2 * Q[0, 1] * XX * YY + Q[1, 1] * YY ** 2))
        if taper:
            psi = psi * _tukey(nx, taper)[:, None] * _tukey(ny, taper)[None, :]
        NPx, NPy = nx * pad, ny * pad
        big = np.zeros((NPx, NPy), complex)
        ox, oy = NPx // 2 - nx // 2, NPy // 2 - ny // 2
        big[ox:ox + nx, oy:oy + ny] = psi
        F = np.fft.fftshift(np.fft.fft2(np.fft.ifftshift(big))) * dx * dy
        dkx, dky = 1.0 / (NPx * dx), 1.0 / (NPy * dy)
        gpts = gpts or (NPx, NPy)
        if sampling is None:
            s = np.linalg.svd(B, compute_uv=False)
            sampling = (lam * s[0] * dkx, lam * s[0] * dky)
        X = (np.arange(gpts[0]) - gpts[0] // 2) * sampling[0]
        Y = (np.arange(gpts[1]) - gpts[1] // 2) * sampling[1]
        XO, YO = np.meshgrid(X, Y, indexing="ij")
        P = np.stack([XO.ravel(), YO.ravel()], 1)
        Kk = np.linalg.solve(B, P.T).T / lam
        ix, iy = Kk[:, 0] / dkx + NPx // 2, Kk[:, 1] / dky + NPy // 2
        val = (ndimage.map_coordinates(F.real, [ix, iy], order=1, mode="constant") +
               1j * ndimage.map_coordinates(F.imag, [ix, iy], order=1, mode="constant"))
        DB = D @ np.linalg.inv(B)
        DB = 0.5 * (DB + DB.T)
        ph = np.exp(1j * np.pi / lam * (DB[0, 0] * P[:, 0] ** 2 + 2 * DB[0, 1] * P[:, 0] * P[:, 1] + DB[1, 1] * P[:, 1] ** 2))
        out = (val * ph / (1j * lam * math.sqrt(abs(np.linalg.det(B))))).reshape(gpts)
        ref = tr["offset"][:2]
        return CoherentWave(out, tuple(sampling), self.rs.energy_at(z1) + dE, z1, tuple(ref),
                            label=f"Collins z={z1 * 1e3:.1f} mm")

    # ------------------------------------------------------------------ partial coherence
    def coherence_modes(self, energy_fwhm: Optional[float] = None, n_energy: int = 5,
                        source_fwhm: Optional[float] = None, n_source: int = 1,
                        energy_samples: Optional[Tuple[np.ndarray, np.ndarray]] = None) -> List[Dict]:
        """Incoherent decomposition of the mixed state: Gauss-Hermite samples of
        the energy distribution (or given (dE, weights) samples, e.g. after the
        monochromator) x Gauss-Hermite source positions."""
        src = self.scope.source
        if energy_samples is not None:
            xe, we = np.asarray(energy_samples[0], float), np.asarray(energy_samples[1], float)
        else:
            fw = src.energy_spread if energy_fwhm is None else energy_fwhm
            if n_energy > 1 and fw > 0:
                xe, we = np.polynomial.hermite_e.hermegauss(n_energy)
                xe = xe * fw / 2.3548
            else:
                xe, we = np.zeros(1), np.ones(1)
        we = we / we.sum()
        sf = src.virtual_source_size if source_fwhm is None else source_fwhm
        if n_source > 1 and sf > 0:
            xs, ws = np.polynomial.hermite_e.hermegauss(n_source)
            xs, ws = xs * sf / 2.3548, ws / ws.sum()
        else:
            xs, ws = np.zeros(1), np.ones(1)
        modes = []
        for e, w_e in zip(xe, we):
            for ix_, wx in zip(xs, ws):
                for iy_, wy in zip(xs, ws):
                    modes.append(dict(dE=float(e), source_xy=(float(ix_), float(iy_)), weight=float(w_e * wx * wy)))
        return modes

    def energy_distribution(self, limit: str, plane: Optional[str] = None, n: int = 40000, n_samples: int = 7,
                            seed: int = 3) -> Dict:
        """Energy distribution of the electrons that reach ``plane`` (default:
        sample) through all apertures and slits (e.g. after a monochromator),
        from a Monte-Carlo mixed-state beam; returns quantile samples (dE, w)."""
        rays = self.rs.beam_rays(limit, n=n, seed=seed)
        z = self.scope.sample.z if plane is None else self.scope.z_of(plane)
        res = self.rs.trace(rays, planes=[(z, "p")])
        al = res.at("p")[1]
        dE = rays.dE[al]
        out = dict(transmission=float(al.mean()), n_transmitted=int(al.sum()), dE_all=rays.dE, dE=dE,
                   fwhm_in=2.3548 * float(np.std(rays.dE)))
        if len(dE) > 10:
            q = (np.arange(n_samples) + 0.5) / n_samples
            out["samples"] = (np.quantile(dE, q), np.full(n_samples, 1.0 / n_samples))
            out["fwhm"] = 2.3548 * float(np.std(dE))
            out["mean"] = float(np.mean(dE))
        return out


# =============================================================================
# large-area (defocused) illumination of a periodic specimen: Bragg-beam decomposition
# =============================================================================
def bragg_beams(ws: "WaveSim", energy: float, n_rep=(4, 3), sampling: float = 0.02e-9, theta_max: float = 0.12,
                min_intensity: float = 1e-7, structure: Optional[Dict] = None):
    """Transmission coefficients t_g of a periodic specimen (MoS2 monolayer) for
    normal incidence: plane-wave abTEM multislice through an orthogonal supercell,
    Fourier coefficients at the reciprocal-lattice vectors.  For a monolayer the
    t_g hardly depend on the incidence angle within a few mrad, so the exit wave of
    *any* smooth illumination psi_in is  sum_g t_g psi_in(x) exp(2 pi i g.x).
    Returns a list of dicts (g (1/m), theta = lambda g, t_g, intensity)."""
    import abtem
    from ase.build import mx2
    st = {**(ws.scope.sample.params.get("structure", {}) if ws.scope.sample else {}), **(structure or {})}
    a = float(st.get("lattice_constant", 3.19e-10)) * 1e10
    t = float(st.get("layer_thickness", 3.19e-10)) * 1e10
    atoms = abtem.orthogonalize_cell(mx2("MoS2", kind=str(st.get("kind", "2H")), a=a, thickness=t, vacuum=2.0))
    atoms = atoms * (n_rep[0], n_rep[1], 1)
    Lx, Ly = atoms.cell[0, 0], atoms.cell[1, 1]
    gpts = (int(2 * round(Lx / (sampling * 1e10) / 2)), int(2 * round(Ly / (sampling * 1e10) / 2)))
    pot = abtem.Potential(atoms, gpts=gpts, slice_thickness=0.5, projection="infinite", parametrization="lobato")
    w = abtem.Waves(np.ones(gpts, np.complex64), energy=energy, sampling=(Lx / gpts[0], Ly / gpts[1]))
    ex = np.asarray(w.multislice(pot).compute().array, complex)
    F = np.fft.fft2(ex) / ex.size
    lam = wavelength(energy)
    kx = np.fft.fftfreq(gpts[0], Lx * 1e-10 / gpts[0])
    ky = np.fft.fftfreq(gpts[1], Ly * 1e-10 / gpts[1])
    KX, KY = np.meshgrid(kx, ky, indexing="ij")
    I = np.abs(F) ** 2
    # only reciprocal-lattice points of the primitive orthogonal cell (the supercell grid is n_rep times finer)
    IX, IY = np.meshgrid(np.arange(gpts[0]), np.arange(gpts[1]), indexing="ij")
    hh = np.round(KX * Lx * 1e-10).astype(int)
    kk = np.round(KY * Ly * 1e-10).astype(int)
    on_lattice = (hh % n_rep[0] == 0) & (kk % n_rep[1] == 0)
    # the orthogonal (a, a sqrt3) cell of the hexagonal lattice is C-centred: h + k even
    on_lattice &= ((hh // n_rep[0] + kk // n_rep[1]) % 2 == 0)
    sel = on_lattice & (I > min_intensity) & (lam * np.hypot(KX, KY) <= theta_max)
    beams = [dict(g=np.array([KX[i], KY[i]]), theta=lam * np.array([KX[i], KY[i]]), t=complex(F[i]), intensity=float(I[i]))
             for i in zip(*np.nonzero(sel))]
    beams.sort(key=lambda b: np.hypot(*b["g"]))
    return beams, dict(supercell=(Lx * 1e-10, Ly * 1e-10), gpts=gpts, total=float(I.sum()), atoms=atoms,
                       lattice_constant=a * 1e-10)


def bragg_detector_image(ws: "WaveSim", beams: List[Dict], limit: str, det=None, n_grid: Tuple[int, int, int] = (121, 81, 45),
                         dE: float = 0.0, chunk: int = 20000):
    """Detector intensity for a pure-state illumination (point of the source,
    filling the aperture ``limit``) that is *not* focused on the periodic
    specimen.  Every Bragg beam g is the illumination with all slopes shifted by
    lambda g at the specimen.  Its rays (launched on a fine Cartesian grid of the
    aperture, each carrying the flux of its grid cell) are traced with the
    Runge-Kutta tracer through the post-specimen optics, apertures included, and
    deposited on the pixels (cloud-in-cell) - i.e. the intensity follows from the
    exact ray density, without any fitted map, so strongly aberrated beams
    (passing the lens far off axis) are handled correctly.

    Interference between overlapping beams produces fringes with the period of a
    shadow-projected lattice spacing (sub-nm on the detector), which average out
    over a pixel; the pixel intensities are therefore the incoherent sum
    sum_g |t_g|^2 I_g(X).  ``n_grid`` = launch-grid sizes for the direct beam,
    strong beams (|t_g|^2 > 1e-4) and weak beams.  Returns dict(intensity, discs)."""
    rs, sc = ws.rs, ws.scope
    det = det or sc.detectors[-1]
    zs = sc.sample.z
    nx, ny = det.npix
    img = np.zeros((nx, ny))
    discs = []
    cache = {}
    for b in beams:
        n = n_grid[0] if np.hypot(*b["theta"]) == 0 else (n_grid[1] if b["intensity"] > 1e-4 else n_grid[2])
        if n not in cache:
            ill = rs.point_source_rays(limit, n_grid=n, n_rim=0, dE=dE)
            g = ill.info["grid"]
            o, _ = rs.trace(ill, planes=[(zs, "s")], apertures=False).at("s")
            du = 2.0 / (n - 1)
            cache[n] = (o[g], ill.u[g], du * du / math.pi)       # flux per ray (unit-disc launch density 1/pi)
        So, U, w = cache[n]
        S = So.copy()
        S[:, 2:] += b["theta"]
        Xs, alive = [], []
        for i0 in range(0, len(S), chunk):
            res = rs.trace(Rays(zs, S[i0:i0 + chunk], np.full(len(S[i0:i0 + chunk]), dE),
                                np.ones(len(S[i0:i0 + chunk])), U[i0:i0 + chunk]),
                           planes=[(det.z, "d")], apertures=True)
            od, al = res.at("d")
            Xs.append(od[:, :2])
            alive.append(al & np.all(np.isfinite(od), 1))
        X = np.vstack(Xs)
        ok = np.concatenate(alive)
        Xl = (det.R.T @ (np.hstack([X[ok], np.full((ok.sum(), 1), det.z)]) - det.center).T).T[:, :2]
        fi = Xl[:, 0] / det.pixel_size[0] + (nx - 1) / 2
        fj = Xl[:, 1] / det.pixel_size[1] + (ny - 1) / 2
        i0f, j0f = np.floor(fi).astype(int), np.floor(fj).astype(int)
        ti, tj = fi - i0f, fj - j0f
        flux = b["intensity"] * w
        for di, wi in ((0, 1 - ti), (1, ti)):
            for dj, wj in ((0, 1 - tj), (1, tj)):
                ii, jj = i0f + di, j0f + dj
                m = (ii >= 0) & (ii < nx) & (jj >= 0) & (jj < ny)
                np.add.at(img, (ii[m], jj[m]), flux * (wi * wj)[m])
        c = Xl.mean(0) if len(Xl) else np.full(2, np.nan)
        discs.append(dict(theta=b["theta"], intensity=b["intensity"], center=c, transmitted=float(ok.mean()),
                          on_detector=float(flux * np.sum((fi >= -0.5) & (fi < nx - 0.5) & (fj >= -0.5) & (fj < ny - 0.5))),
                          n_rays=int(len(S))))
    return dict(intensity=img, discs=discs, n_beams=len(discs))


def disc_outline(rs: RaySim, limit: str, theta, det=None, n_rim: int = 180, apertures: bool = False):
    """Detector-frame outline of the disc of the beam tilted by ``theta`` at the specimen
    (rim rays of the pure-state illumination traced through the post-specimen optics)."""
    sc = rs.scope
    det = det or sc.detectors[-1]
    ill = rs.point_source_rays(limit, n_grid=1, n_rim=n_rim)
    o, _ = rs.trace(ill, planes=[(sc.sample.z, "s")], apertures=False).at("s")
    S = o[ill.info["rim"]].copy()
    S[:, 2:] += np.asarray(theta, float)
    od, al = rs.trace(Rays(sc.sample.z, S, np.zeros(len(S)), np.ones(len(S)), ill.u[ill.info["rim"]]),
                      planes=[(det.z, "d")], apertures=apertures).at("d")
    X = (det.R.T @ (np.hstack([od[:, :2], np.full((len(od), 1), det.z)]) - det.center).T).T[:, :2]
    return X, al


def _extent_along(outline, c, u):
    """Distance from c to the outline along the unit direction u (outline = closed polygon)."""
    d = outline - c
    ang = np.arctan2(d[:, 1], d[:, 0])
    rad = np.hypot(d[:, 0], d[:, 1])
    o = np.argsort(ang)
    a, r = ang[o], rad[o]
    a = np.concatenate([a - 2 * np.pi, a, a + 2 * np.pi])
    r = np.concatenate([r, r, r])
    return float(np.interp(np.arctan2(u[1], u[0]), a, r))


def disc_geometry(rs: RaySim, limit: str, theta_g, det=None, n_rim: int = 72):
    """Ray-traced radius of the direct disc and its distance to the Bragg disc g on
    the detector -> overlap width relative to the disc radius, (2R - S) / R."""
    sc = rs.scope
    det = det or sc.detectors[-1]
    ill = rs.point_source_rays(limit, n_grid=1, n_rim=n_rim)
    o, _ = rs.trace(ill, planes=[(sc.sample.z, "s")], apertures=False).at("s")
    out = []
    for th in (np.zeros(2), np.asarray(theta_g, float)):
        S = o.copy()
        S[:, 2:] += th
        od, _ = rs.trace(Rays(sc.sample.z, S, np.zeros(len(S)), np.ones(len(S)), ill.u), planes=[(det.z, "d")],
                         apertures=False).at("d")
        rim = od[ill.info["rim"], :2]
        c = rim.mean(0)
        out.append((c, float(np.mean(np.hypot(*(rim - c).T)))))
    (c0, R0), (c1, R1) = out
    R = 0.5 * (R0 + R1)
    S = float(np.hypot(*(c1 - c0)))
    # overlap width measured along the line joining the two disc centres (distorted discs)
    o0, _ = disc_outline(rs, limit, np.zeros(2), det)
    o1, _ = disc_outline(rs, limit, theta_g, det)
    u = (c1 - c0) / S
    w = _extent_along(o0, c0, u) + _extent_along(o1, c1, -u) - S
    return dict(radius=R, separation=S, overlap_mean_radius=(2 * R - S) / R, overlap_width=w,
                overlap=w / R, center0=c0, center_g=c1, outline0=o0, outline_g=o1)
