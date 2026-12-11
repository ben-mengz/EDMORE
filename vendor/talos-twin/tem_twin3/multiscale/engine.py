"""
Image formation for multiscale specimens: TEM images (any magnification), selected-area diffraction patterns and
STEM signals, with the level of detail chosen from the pixel size.

Level of detail
    atomic  pixel <= px_atomic (0.3 nm) and the window fits the grid budget at <= 0.04 nm sampling: atom-based
            exit waves (amorphous tiles of relaxed atoms, multislice through each particle, zone-axis multislice
            LUT of crystals), sampling <= 0.025 nm
    meso    everything else: analytic projected shapes, Gaussian amorphous tiles, dynamical two-beam diffraction
            contrast (lattice fringes still appear when they are resolved), mass-thickness contrast

The exit wave is always computed on a square window in the beam frame that is 1.3 × the (rotated) field of view
plus the image delocalisation of the lens, so that the wrap-around of the FFT-based optics never reaches the field
of view.  The image is then resampled to the camera pixels (box-filtered, with the projector rotation and
distortion of the twin).
"""

import math
import os
import time

import numpy as np

from .. import crystal as cr
from .beams import reflection_set
from .context import LOD_ATOMIC, LOD_MESO, RenderContext
from .wave import Window, ctf_image, ctf_image_tilted, delocalisation_nm, fft2, focus_levels, good_size, ifft2

try:
    from scipy import ndimage as ndi
except Exception:                                      # pragma: no cover
    ndi = None


NANO_BEAM_NM = 100.0               # illuminated discs up to this radius: columns through single particles
MAX_DIFF_PARTICLES = 1500          # particles taken into a diffraction pattern (a representative part of a large disc)


def _beam_kernel(psf, n):
    """The beam shape (psf, n × n, centred at n // 2) normalised to 1 and cut to its support: (kernel, half size),
    or (None, 0) without a psf."""
    if psf is None:
        return None, 0
    psf = np.clip(np.asarray(psf, float), 0, None)
    tot = psf.sum()
    if tot <= 0:
        return None, 0
    c = n // 2
    ii, jj = np.nonzero(psf > psf.max() * 1e-4)
    h = int(max(np.abs(ii - c).max(), np.abs(jj - c).max())) + 1
    h = min(h, c - 1)
    k = psf[c - h:c + h + 1, c - h:c + h + 1]
    return k / k.sum(), h


def _paste_spots(n, spots, pxm, ker, h):
    """Spots (θx, θy mrad, intensity) on the n × n grid, each a copy of the beam kernel: pasted where it lies instead of
    one convolution of the whole frame (the frame can be 4096 px: seconds per FFT)."""
    P = np.zeros((n, n), np.float64)
    if not spots:
        return P
    S = np.array(spots)
    u = S[:, 0] / pxm + (n - 1) / 2
    v = -S[:, 1] / pxm + (n - 1) / 2
    ok = (u >= 0) & (u < n - 1) & (v >= 0) & (v < n - 1)
    u, v, w = u[ok], v[ok], S[ok, 2]
    i0, j0 = np.floor(v).astype(int), np.floor(u).astype(int)
    fy, fx = v - i0, u - j0
    D = np.zeros((n, n), np.float64)
    for di, dj, ww in ((0, 0, (1 - fx) * (1 - fy)), (0, 1, fx * (1 - fy)), (1, 0, (1 - fx) * fy), (1, 1, fx * fy)):
        np.add.at(D, (i0 + di, j0 + dj), w * ww)
    if ker is None:
        return D
    if (2 * h + 1) ** 2 * np.count_nonzero(D) > 4 * n * n * math.log2(n):       # a wide beam on many spots: FFT
        from scipy.signal import fftconvolve
        return fftconvolve(D, ker, mode="same")
    for i, j in zip(*np.nonzero(D)):
        a, b, c_, d_ = max(0, i - h), min(n, i + h + 1), max(0, j - h), min(n, j + h + 1)
        P[a:b, c_:d_] += D[i, j] * ker[a - i + h:b - i + h, c_ - j + h:d_ - j + h]
    return P


def _probe_conv(obj, P_levels):
    """obj ⊛ |probe|², with one probe per defocus level blended per pixel (tilted specimen)."""
    F = fft2(obj)
    if len(P_levels) == 1:
        return np.real(ifft2(F * P_levels[0][0]))
    return sum(w * np.real(ifft2(F * P)) for P, w in P_levels)


def _bilinear(img, u, v, order=1):
    """Sample img[iy, ix] at fractional indices (v = row, u = column)."""
    if ndi is not None:
        return ndi.map_coordinates(img, [v, u], order=order, mode="nearest")
    n0, n1 = img.shape
    u = np.clip(u, 0, n1 - 1.001)
    v = np.clip(v, 0, n0 - 1.001)
    if order == 0:
        return img[np.rint(v).astype(int), np.rint(u).astype(int)]
    i0, j0 = np.floor(v).astype(int), np.floor(u).astype(int)
    fy, fx = v - i0, u - j0
    return (img[i0, j0] * (1 - fx) + img[i0, j0 + 1] * fx) * (1 - fy) + (img[i0 + 1, j0] * (1 - fx) + img[i0 + 1, j0 + 1] * fx) * fy


def _box(img, k):
    if k <= 1.05:
        return img
    if ndi is not None:
        return ndi.uniform_filter(img, size=int(round(k)), mode="nearest")
    return img


class Engine:
    def __init__(self, specimen, n_max=4096, px_atomic=0.3, atomic_max_d=0.04, atom_budget=4_000_000, margin=1.3):
        self.specimen = specimen
        self.n_max = int(n_max)
        self.px_atomic = float(px_atomic)
        self.atomic_max_d = float(atomic_max_d)
        self.atom_budget = int(atom_budget)
        self.margin = float(margin)
        self.last = {}
        self._waves = {}
        # exit waves kept for focal / astigmatism series; each atomic-level window holds about 1 GB
        # (wave + coordinates): TEM_TWIN_WAVE_CACHE=1 for machines with 8 GB of memory
        self.wave_cache = max(1, int(os.environ.get("TEM_TWIN_WAVE_CACHE", "3")))

    # ------------------------------------------------------------------ windows
    def plan(self, optics, field_nm, n, rot_rad=0.0, k3=0.0, ks=0.0, lod=None, stage_deg=(0.0, 0.0)):
        """Window (beam frame, centred at 0) and level of detail for a field of view field_nm imaged on n pixels."""
        px = field_nm / n
        box = field_nm * (abs(math.cos(rot_rad)) + abs(math.sin(rot_rad))) * (1 + abs(k3) + abs(ks))
        from .wave import information_limit
        kres = min(0.5 / px, information_limit(optics))
        o_ = dict(optics, df_nm=abs(optics.get("df_nm", 0.0)) + 0.5 * field_nm * abs(math.sin(math.radians(max(map(abs, stage_deg))))))
        deloc = min(delocalisation_nm(o_, kres), field_nm)
        W = self.margin * box + 2 * deloc
        # atomic sampling 0.025 nm for fine pixels, else (or when the window is too wide for it) 0.04 nm: a fine screen
        # (1024 px, padded live field) must not fall back to meso where 512 px is atomic (v0.4.2 Windows test 3.11)
        fine = px <= 0.08 and W / self.n_max <= 0.025
        if lod is None:
            lod = LOD_ATOMIC if (px <= self.px_atomic and W / self.n_max <= self.atomic_max_d) else LOD_MESO
        if lod == LOD_ATOMIC:
            d = 0.025 if fine else self.atomic_max_d              # quantised: particle waves are cached per sampling
        else:
            d = px / 1.5 if px < 2.0 else px
        nw = good_size(W / d)
        if nw > self.n_max:
            d = W / self.n_max
            nw = good_size(W / d)
            if nw > self.n_max:
                nw = self.n_max
                d = W / nw
        return Window(0.0, 0.0, nw, d), lod, px

    # ------------------------------------------------------------------ TEM image
    def image(self, optics, centre_nm, field_nm, n=512, rot_rad=0.0, k3=0.0, ks=0.0, stage_deg=(0.0, 0.0), lod=None,
              truth=True, specimen_in=True, keep_wave=True):
        """Image intensity relative to vacuum (n × n, rows downwards, x right / y up on the screen) of the field of
        view field_nm centred at the specimen point centre_nm; returns {"image", "labels", "px_nm", "lod", ...}."""
        t0 = time.time()
        if not specimen_in:
            return {"image": np.ones((n, n), np.float32), "px_nm": field_nm / n, "lod": "none", "seconds": 0.0}
        win, lod, px = self.plan(optics, field_nm, n, rot_rad, k3, ks, lod, stage_deg)
        # the exit wave does not depend on the lens aberrations: a focal / astigmatism series reuses it
        o = optics
        key = (round(centre_nm[0], 4), round(centre_nm[1], 4), win.n, round(win.d, 7), lod, round(px, 7), tuple(np.round(stage_deg, 4)),
               o.get("ht_kv"), bool(o.get("obj_in")), round(float(o.get("obj_r_mrad", 0)), 3),
               tuple(np.round(o.get("obj_off_mrad", (0, 0)), 3)), tuple(np.round(o.get("tau_mrad", (0, 0)), 3)))
        hit = self._waves.get(key)
        if hit is None:
            ctx = RenderContext(optics, centre_nm, win, px, lod, stage_deg, seed=self.specimen.seed, truth=truth,
                                atom_budget=self.atom_budget)
            r = self.specimen.render_window(ctx)
            if keep_wave:                                      # prefetched tilts must not evict the current wave
                self._waves[key] = (r, ctx)
            while len(self._waves) > self.wave_cache:
                self._waves.pop(next(iter(self._waves)))
        else:
            r, ctx = hit
        zg = ctx.height_gradient()
        I = ctf_image_tilted(r["psi"], win, optics, r["inc"], zg)
        # screen pixel -> window index
        c = (np.arange(n) - (n - 1) / 2) * px
        SX, SY = np.meshgrid(c, -c)
        if k3 or ks:
            r2 = (SX * SX + SY * SY) / (field_nm / 2) ** 2
            f, sp = 1 + k3 * r2, ks * r2
            SX, SY = f * (SX * np.cos(sp) - SY * np.sin(sp)), f * (SX * np.sin(sp) + SY * np.cos(sp))
        cr_, sr_ = math.cos(rot_rad), math.sin(rot_rad)
        XB, YB = SX * cr_ - SY * sr_, SX * sr_ + SY * cr_
        x0 = -(win.n - 1) / 2 * win.d
        u, v = (XB - x0) / win.d, (YB - x0) / win.d
        img = _bilinear(_box(I, px / win.d), u, v).astype(np.float32)
        out = {"image": img, "px_nm": px, "lod": lod, "window": repr(win), "window_nm": win.side, "seconds": round(time.time() - t0, 3),
               "defocus_gradient_nm_per_nm": [round(zg[0], 6), round(zg[1], 6)]}
        if truth:
            out["labels"] = _bilinear(r["cls"], u, v, order=0).astype(np.uint8)
            out["instance"] = _bilinear(r["inst"], u, v, order=0).astype(np.int32)
            out["thickness_nm"] = _bilinear(r["thick"], u, v).astype(np.float32)
            for k, m in r["maps"].items():
                out[k] = _bilinear(m, u, v).astype(np.float32)
            out["objects"] = _objects_summary(r["objects"], ctx, field_nm)
        self.last = {"window": win, "lod": lod, "ctx": ctx}
        return out

    # ------------------------------------------------------------------ diffraction
    def diffraction(self, optics, centre_nm, radius_nm, n=256, field_mrad=80.0, stage_deg=(0.0, 0.0), psf=None,
                    samples=24, halo=True):
        """Selected-area or nano-beam diffraction pattern (n × n, rows downwards) over field_mrad (full width) of the
        disc of radius radius_nm around centre_nm, from the mesoscale models (fast, well below a second): Bragg spots of
        crystals, grains and particles as dynamical two-beam intensities (Howie-Whelan columns sampled over the
        illuminated disc), diffuse halos of amorphous material, and the transmitted beam.  See diffraction_dynamical()
        for the multislice pattern of a small illuminated disc.  psf: the shape of the transmitted beam on the same
        pixel grid (e.g. the twin's vacuum frame); every spot is a copy of it.
        Returns {"pattern" (fractions of the incident intensity per pixel), "transmitted", "scattered", "model"}."""
        from . import components as C
        sp = self.specimen
        kv = float(optics.get("ht_kv", 200))
        lam = cr.wavelength_A(kv) / 10
        sig = cr.sigma_per_VA(kv) * 10
        pxm = field_mrad / n
        R_stage = __import__("tem_twin3.multiscale.fields", fromlist=["x"]).stage_rotation(*stage_deg)
        tau = optics.get("tau_mrad", (0, 0))
        spots = []                                    # (θx mrad, θy mrad, intensity fraction)
        halos = []                                    # (material, thickness-weighted area fraction)
        # sample the illuminated disc (finer for a nano-beam: the columns through single particles)
        nano = radius_nm <= NANO_BEAM_NM
        m = max(samples, 64) if nano else samples
        g = (np.arange(m) + 0.5) / m * 2 - 1
        GX, GY = np.meshgrid(g, g)
        inside = GX * GX + GY * GY <= 1
        X = centre_nm[0] + GX[inside] * radius_nm
        Y = centre_nm[1] + GY[inside] * radius_nm
        w_pt = 1.0 / inside.sum()
        path = 1.0 / max(0.05, math.cos(math.radians(stage_deg[0])) * math.cos(math.radians(stage_deg[1])))
        trans = np.ones(len(X))                       # transmitted amplitude² per sample point
        opaque = np.zeros(len(X), bool)
        for comp in sp.components:
            if isinstance(comp, C.GridBars):
                cov = comp.grid.bar_cover(X, Y, 1.0)
                opaque |= cov > 0.5
            elif isinstance(comp, C.AmorphousLayer):
                t = comp.thickness_fn(X, Y, 1.0) * path
                lam_el = comp.mat.elastic_mfp_nm(kv)
                trans *= np.exp(-t / lam_el)
                halos.append((comp.mat, float(np.sum(t)) * w_pt))
            elif isinstance(comp, C.CrystalDomains):
                t = comp.thickness.thickness(X, Y, 1.0) * path
                thx, thy = comp.bending.tilt(X, Y) if comp.bending is not None else (np.zeros_like(X), np.zeros_like(X))
                for dom in comp.domains:
                    mm = (t > 0.05) & ((dom.region(X, Y) > 0) if dom.region is not None else True)
                    if not np.any(mm):
                        continue
                    rs = reflection_set(dom.mat, kv)
                    Gb = rs.beam_frame(R_stage @ dom.R_c)
                    s = rs.excitation(Gb, tau, tilt=(thx[mm], thy[mm]))
                    idx = np.arange(len(rs))
                    p0, pg = rs.amplitudes(idx, s, t[mm])
                    I = np.abs(pg) ** 2
                    trans[mm] *= np.abs(p0) ** 2
                    w = I.sum(0) * w_pt
                    th = Gb[:, :2] * lam * 1e3 + np.array(tau)
                    spots += [(a, b, c) for (a, b), c in zip(th, w) if c > 1e-7]
            elif isinstance(comp, C.Polycrystal):
                t = comp.thickness.thickness(X, Y, 1.0) * path
                gi, gj, _ = comp.grains.assign(X, Y)
                keys = {}
                for k, (a, b) in enumerate(zip(gi.tolist(), gj.tolist())):
                    if t[k] > 0.05:
                        keys.setdefault((a, b), []).append(k)
                for (a, b), ks in keys.items():
                    ph = int(comp.grains.phase_index(a, b))
                    mat = comp.grains.phases[ph][0]
                    rs = reflection_set(mat, kv)
                    Gb = rs.beam_frame(R_stage @ comp.grains.orientation(a, b))
                    tt = t[ks]
                    s = np.repeat(rs.excitation(Gb, tau)[None, :], len(ks), 0)
                    p0, pg = rs.amplitudes(np.arange(len(rs)), s, tt)
                    trans[ks] *= np.abs(p0) ** 2
                    w = (np.abs(pg) ** 2).sum(0) * w_pt
                    th = Gb[:, :2] * lam * 1e3 + np.array(tau)
                    spots += [(x_, y_, c) for (x_, y_), c in zip(th, w) if c > 1e-7]
            elif isinstance(comp, C.Particles) and nano:
                # nano-beam: two-beam columns through every particle at the sample points of the disc
                parts = comp.in_rect(centre_nm[0] - radius_nm - 60, centre_nm[1] - radius_nm - 60,
                                     centre_nm[0] + radius_nm + 60, centre_nm[1] + radius_nm + 60)
                for p in parts:
                    near = np.hypot(X - p.x, Y - p.y) <= 0.5 * p.extent + 0.5
                    if not near.any():
                        continue
                    Rb = R_stage @ p.R
                    Xs, Ys = X[near] - p.x, Y[near] - p.y
                    tr = np.ones(int(near.sum()))
                    for role, body, minus in comp._bodies(p):
                        tt = body.rotated(Rb).thickness(Xs, Ys)
                        if minus is not None:
                            tt = tt - minus.rotated(Rb).thickness(Xs, Ys)
                        tt = np.clip(tt, 0, None) * path
                        if not np.any(tt > 0.05):
                            continue
                        mat = p.pop.shell_mat if role == "shell" else p.pop.mat
                        if mat.kind != "crystal":
                            tr *= np.exp(-tt / mat.elastic_mfp_nm(kv))
                            halos.append((mat, float(np.sum(tt)) * w_pt))
                            continue
                        Rcr = Rb @ p.pop.R_sc if (role != "shell" or getattr(p.pop, "epitaxial", True)) else Rb
                        rs = reflection_set(mat, kv)
                        Gb = rs.beam_frame(Rcr)
                        on = tt > 0.05
                        idx = rs.active(Gb, tau, t_max=float(tt.max()))
                        if len(idx) == 0:
                            continue
                        s_ = np.repeat(rs.excitation(Gb, tau)[None, idx], int(on.sum()), 0)
                        p0, pg = rs.amplitudes(idx, s_, tt[on])
                        sub = np.ones(len(tt))
                        sub[on] = np.abs(p0) ** 2
                        tr *= sub
                        w = (np.abs(pg) ** 2).sum(0) * w_pt
                        th = Gb[idx, :2] * lam * 1e3 + np.array(tau)
                        spots += [(a, b, c) for (a, b), c in zip(th, w) if c > 1e-8]
                    trans[near] *= tr
            elif isinstance(comp, C.Particles):
                # a large illuminated disc holds very many particles: a representative central part of it, weighted up
                area = math.pi * radius_nm ** 2
                n_exp = sum(p.density for p in comp.pops) / 1e6 * area
                r_use = radius_nm * math.sqrt(min(1.0, MAX_DIFF_PARTICLES / max(n_exp, 1e-9)))
                up = (radius_nm / r_use) ** 2
                parts = comp.in_rect(centre_nm[0] - r_use, centre_nm[1] - r_use, centre_nm[0] + r_use, centre_nm[1] + r_use)
                for p in parts:
                    if (p.x - centre_nm[0]) ** 2 + (p.y - centre_nm[1]) ** 2 > r_use ** 2:
                        continue
                    mat = p.pop.mat
                    vol = p.pop.volume(p.size)
                    ext = max(p.extent, 1.0)
                    a_proj = min(vol / max(ext * 0.6, 0.3), ext * ext)
                    tmean = vol / a_proj
                    frac = min(a_proj, area) / area * up
                    if mat.kind != "crystal":
                        halos.append((mat, tmean * frac))
                        continue
                    rs = reflection_set(mat, kv)
                    Gb = rs.beam_frame(R_stage @ p.R @ p.pop.R_sc)
                    I0, Ig = rs.kinematic_intensity(Gb, tmean, tau)
                    th = Gb[:, :2] * lam * 1e3 + np.array(tau)
                    spots += [(a, b, c * frac) for (a, b), c in zip(th, Ig) if c * frac > 1e-8]
                    halos.append((mat, 0.0))
        trans[opaque] = 0.0
        T = float(trans.mean())
        ker, h = _beam_kernel(psf, n)
        P = _paste_spots(n, spots, pxm, ker, h)
        if halo and any(tw > 0 and mat.kind != "crystal" for mat, tw in halos):
            # the halos are smooth: computed on at most 512 × 512 pixels and interpolated
            nh = min(n, 512)
            ph = field_mrad / nh
            # centred on the transmitted beam: the beam's own centre on the camera when its shape is given (the
            # projector may put the pattern off the camera centre), else the beam tilt
            if ker is not None:
                ps_ = np.clip(np.asarray(psf, float), 0, None)
                col_, row_ = ps_.sum(0), ps_.sum(1)
                wsum = col_.sum()
                ox = ((np.arange(n) * col_).sum() / wsum - (n - 1) / 2) * pxm
                oy = -((np.arange(n) * row_).sum() / wsum - (n - 1) / 2) * pxm
            else:
                ox, oy = tau[0], tau[1]
            c = (np.arange(nh) - (nh - 1) / 2) * ph
            QX, QY = np.meshgrid(c - ox, -c - oy)
            k = np.hypot(QX, QY) * 1e-3 / lam                  # 1/nm
            from .wave import amorphous_halo
            H = np.zeros((nh, nh))
            for mat, tw in halos:
                if tw <= 0 or mat.kind == "crystal":
                    continue
                H += sig * sig * tw * amorphous_halo(mat, k)    # per (1/nm)² of reciprocal space
            H *= (pxm * 1e-3 / lam) ** 2 * (1 - np.mean(opaque))
            if nh != n:
                import cv2
                H = cv2.resize(H.astype(np.float32), (n, n), interpolation=cv2.INTER_LINEAR)
            P += H
        P = np.clip(P, 0, None)
        if ker is not None:                            # the transmitted beam: the beam itself, where it is
            ps = np.clip(np.asarray(psf, float), 0, None)
            P += T * ps / ps.sum()
        else:
            P[(n - 1) // 2 + int(round(-tau[1] / pxm)) % n, (n - 1) // 2 + int(round(tau[0] / pxm)) % n] += T
        return {"pattern": P.astype(np.float32), "transmitted": T, "scattered": float(P.sum() - T), "mrad_per_px": pxm,
                "spots": len(spots), "model": "two-beam (mesoscale)"}

    def diffraction_dynamical(self, optics, centre_nm, radius_nm, n=256, field_mrad=80.0, stage_deg=(0.0, 0.0),
                              psf=None, max_window_px=2048):
        """Dynamical (multislice) diffraction pattern of a small illuminated disc (a nano-beam on a particle): the
        atomic exit wave of the disc (all atoms, the same multislice as the HRTEM images), Fourier transformed, on the
        pattern grid of diffraction(), convolved with the beam shape psf.  Returns None if the disc needs a window of
        more than max_window_px pixels (use diffraction() there).  Takes seconds to a minute."""
        t0 = time.time()
        kv = float(optics.get("ht_kv", 200))
        lam = cr.wavelength_A(kv) / 10
        tau = optics.get("tau_mrad", (0, 0))
        th_max = 0.75 * field_mrad * 1e-3                       # the corners of the pattern, with a margin
        d = min(0.025, lam / (2 * th_max))
        nw = good_size(max(2.5 * radius_nm, 8.0) / d)
        if nw > max_window_px:
            return None
        win = Window(0.0, 0.0, nw, d)
        ctx = RenderContext(optics, centre_nm, win, d, LOD_ATOMIC, stage_deg, seed=self.specimen.seed, truth=False,
                            atom_budget=self.atom_budget)
        r = self.specimen.render_window(ctx)
        psi = r["psi"]
        c = (np.arange(nw) - (nw - 1) / 2) * d
        RR = np.hypot(*np.meshgrid(c, c))
        A = np.clip((radius_nm - RR) / d + 0.5, 0, 1)
        F = np.fft.fftshift(fft2(psi * A))
        I = (np.abs(F) ** 2 / (nw * nw * max(float((A * A).sum()), 1e-9))).astype(np.float64)
        # FFT pixel -> pattern pixel (rows downwards, y up)
        dth = lam / (nw * d) * 1e3                              # mrad per FFT pixel
        pxm = field_mrad / n
        q = (np.arange(nw) - nw // 2) * dth
        QX, QY = np.meshgrid(q + tau[0], q + tau[1])
        u = QX / pxm + (n - 1) / 2
        v = -QY / pxm + (n - 1) / 2
        P = np.zeros((n, n))
        ok = (u >= 0) & (u < n - 1) & (v >= 0) & (v < n - 1)
        u, v, w = u[ok], v[ok], I[ok]
        i0, j0 = np.floor(v).astype(int), np.floor(u).astype(int)
        fy, fx = v - i0, u - j0
        for di, dj, ww in ((0, 0, (1 - fx) * (1 - fy)), (0, 1, fx * (1 - fy)), (1, 0, (1 - fx) * fy), (1, 1, fx * fy)):
            P += np.bincount((i0 + di) * n + (j0 + dj), weights=w * ww, minlength=n * n).reshape(n, n)
        if psf is not None:
            ker, h = _beam_kernel(psf, n)
            if ker is not None:
                from scipy.signal import fftconvolve
                P = np.clip(fftconvolve(P, ker, mode="same"), 0, None)
        inc = r.get("inc")
        T = float(I[nw // 2 - 2:nw // 2 + 3, nw // 2 - 2:nw // 2 + 3].sum())
        return {"pattern": P.astype(np.float32), "transmitted": T, "scattered": float(P.sum() - T),
                "mrad_per_px": pxm, "model": "dynamical (multislice)", "window_px": nw, "seconds": round(time.time() - t0, 2),
                "incoherent_ignored": bool(inc is not None)}

    # ------------------------------------------------------------------ STEM
    def stem(self, optics, centre_nm, fov_nm, n, rot_rad=0.0, stage_deg=(0.0, 0.0), detectors=None, lod=None):
        """Expected fraction of the probe current on each detector channel for an n × n scan over fov_nm.
        detectors: {channel: (inner_mrad, outer_mrad)}; channels named "X/SegmentN" are azimuthal segments.
        Incoherent model: E(x) = |probe|² ⊛ [scattered fraction into the detector (screened Rutherford per element,
        from the local projected composition) · column modulation (projected potential², atomic level of detail)];
        BF via reciprocity with the TEM pipeline; segments add the beam deflection ∝ ∇φ (DPC)."""
        sp = optics.get("stem", {})
        win, lod, px = self.plan(dict(optics, df_nm=sp.get("df_nm", 0.0)), fov_nm, n, rot_rad, 0, 0, lod, stage_deg)
        ctx = RenderContext(optics, centre_nm, win, px, lod, stage_deg, seed=self.specimen.seed, truth=False,
                            atom_budget=self.atom_budget)
        ctx.want_stem = True
        r = self.specimen.render_window(ctx)
        psi = r["psi"]
        kv = ctx.kv
        lam = ctx.lam
        alpha = float(sp.get("alpha_mrad", 10.0))
        # probe intensity on the window
        KX, KY = win.kgrid()
        po = dict(lam_nm=lam, df_nm=sp.get("df_nm", 0.0), Cs_nm=optics.get("probe_Cs_nm", optics.get("Cs_nm", 1.2e6)),
                  C5_nm=optics.get("probe_C5_nm", optics.get("C5_nm", 0.0)), A1_nm=sp.get("A1_nm", 0.0),
                  phiA1=sp.get("phiA", 0.0), A2_nm=0.0, phiA2=0.0, tau_mrad=[0, 0], illum_rad=0.0, delta_nm=0.0)
        from ..atomistic import chi_env
        chi, _ = chi_env(KX, KY, po)
        A = (np.hypot(KX, KY) * lam * 1e3 <= alpha).astype(float)
        probe = np.abs(ifft2(A * np.exp(-1j * chi))) ** 2
        src = float(sp.get("src_nm", 0.0))
        P = fft2(probe / probe.sum()) * np.exp(-2 * math.pi ** 2 * src ** 2 * (KX * KX + KY * KY))
        # tilted specimen: the probe is focused at different heights across the scan (one probe per defocus level)
        lv = focus_levels(win, float(sp.get("df_nm", 0.0)), ctx.height_gradient(), alpha * 1e-3 / lam, lam, 16)
        P_levels = [(P, None)] if len(lv) == 1 else []
        for dfl, w in (lv if len(lv) > 1 else []):
            c2, _ = chi_env(KX, KY, dict(po, df_nm=dfl))
            pr = np.abs(ifft2(A * np.exp(-1j * c2))) ** 2
            P_levels.append((fft2(pr / pr.sum()) * np.exp(-2 * math.pi ** 2 * src ** 2 * (KX * KX + KY * KY)), w))
        maps = r["maps"]
        tau_s = np.asarray(maps.get("_tau", 0.0)) * np.ones((win.n, win.n))
        th0sq = np.asarray(maps.get("_tauth0", 0.0)) / np.maximum(tau_s, 1e-12)
        p_scat = 1 - np.exp(-tau_s)
        opaque = (r["cls"] == 3)
        zmod = np.ones((win.n, win.n))
        if lod == LOD_ATOMIC and "_vproj" in maps:
            vp = np.asarray(maps["_vproj"], float) * np.ones((win.n, win.n))
            v2 = vp * vp
            sm = np.real(ifft2(fft2(v2) * np.exp(-2 * math.pi ** 2 * 0.6 ** 2 * (KX * KX + KY * KY))))
            zmod = np.where(sm > 1e-9, v2 / np.maximum(sm, 1e-9), 1.0)
        out = {}
        c = (np.arange(n) - (n - 1) / 2) * px
        SX, SY = np.meshgrid(c, -c)
        XB, YB = SX * math.cos(rot_rad) - SY * math.sin(rot_rad), SX * math.sin(rot_rad) + SY * math.cos(rot_rad)
        x0 = -(win.n - 1) / 2 * win.d
        u, v = (XB - x0) / win.d, (YB - x0) / win.d
        dpx = dpy = None
        for ch, (a1, a2) in (detectors or {"HAADF": (60.0, 200.0)}).items():
            name = ch.split("/")[0]
            if a2 <= alpha * 1.05 and a1 < alpha:
                # bright field (reciprocity): TEM image with objective aperture = probe convergence and illumination
                # divergence = detector half-angle
                o2 = dict(optics, df_nm=sp.get("df_nm", 0.0), A1_nm=sp.get("A1_nm", 0.0), phiA1=sp.get("phiA", 0.0),
                          obj_in=True, obj_r_mrad=alpha, obj_off_mrad=[0, 0], tau_mrad=[0, 0], illum_rad=a2 * 1e-3, delta_nm=0.0)
                I = ctf_image_tilted(psi, win, o2, None, ctx.height_gradient()) * min(1.0, (a2 / alpha) ** 2)
                if a1 > 0:
                    I = I * (1 - (a1 / a2) ** 2)
                E = I
            else:
                b1 = max(a1, alpha)
                f_ann = th0sq / (th0sq + b1 * b1) - th0sq / (th0sq + a2 * a2)
                obj = p_scat * f_ann * zmod
                E = _probe_conv(obj, P_levels)
                if a1 < alpha < a2:                                    # annulus overlapping the BF disc (e.g. DF4 at long CL)
                    E = E + (1 - (a1 / alpha) ** 2) * np.abs(psi) ** 2
            if "/" in ch:
                seg = ch.split("/")[1]
                k = int("".join(ch for ch in seg if ch.isdigit()) or 1)
                ns = 4
                if dpx is None:
                    ph = np.angle(psi)
                    gy, gx = np.gradient(np.unwrap(np.unwrap(ph, axis=0), axis=1), win.d)
                    defl_x = lam / (2 * math.pi) * gx * 1e3                # mrad
                    defl_y = lam / (2 * math.pi) * gy * 1e3
                    dpx = np.real(ifft2(fft2(defl_x) * P))
                    dpy = np.real(ifft2(fft2(defl_y) * P))
                phi = (k - 1) * 2 * math.pi / ns + math.pi / ns
                E = E / ns * (1 + (4 / math.pi) * (dpx * math.cos(phi) + dpy * math.sin(phi)) / max(alpha, 1e-3))
            E = np.where(opaque, 0.0, E)
            out[ch] = np.clip(_bilinear(_box(np.asarray(E, float), px / win.d), u, v), 0, None).astype(np.float32)
        return {"E": out, "px_nm": px, "lod": lod, "window_nm": win.side}


def _specimen_z(sp):
    from . import components as C
    zs = []
    for c in sp.components:
        if isinstance(c, C.AmorphousLayer):
            zs.append(c.mat.Z_eff)
        elif isinstance(c, C.CrystalDomains):
            zs += [d.mat.Z_eff for d in c.domains]
        elif isinstance(c, C.Polycrystal):
            zs += [m.Z_eff for m, _ in c.grains.phases]
        elif isinstance(c, C.Particles):
            zs += [p.mat.Z_eff for p in c.pops]
    return float(np.mean(zs)) if zs else 6.0


def _objects_summary(objects, ctx, field_nm):
    out = {"particles": [], "grains": [], "defects": []}
    seen = set()
    for kind, o in objects:
        if kind == "particle":
            if o.id in seen:
                continue
            seen.add(o.id)
            out["particles"].append(o.describe())
        elif kind == "grain":
            gid, i, j, ph, R, npx = o
            from .fields import euler_from_matrix
            out["grains"].append({"id": gid, "phase_index": ph, "pixels_in_window": npx,
                                  "euler_bunge_deg": [round(v, 2) for v in euler_from_matrix(R)]})
        elif kind == "defect":
            key = ("d", o.id)
            if key in seen:
                continue
            seen.add(key)
            out["defects"].append(o.describe())
    return out
