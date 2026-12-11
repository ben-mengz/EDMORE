"""The twin's built-in specimen in Python: grid, holey film, particles, crystalline films (multislice).

A port of the page's sections "specimen", "multislice for crystalline films" and geometry() (web/tem-alignment-twin.html).
The page evaluates world() point by point; here it is evaluated for whole arrays of points with numpy, with the same
seeded hashes, so a point of the specimen is the same in both.
"""

import math

import numpy as np

from .multi import Multi
from .waves import Waves
from .jsmath import O, clamp, hash3, js_round
from . import core as _core


def _screen():
    global N, M, HN
    N, M, HN = _core.N, _core.M, _core.N // 2


_screen()
_core.SCREEN_HOOKS.append(_screen)

M32 = 0xFFFFFFFF
MS_PX = 0.5                               # nm: below this pixel size crystal films are imaged by multislice

CLASSES = ["vacuum", "outside the grid", "Cu grid rim", "Cu grid bar", "hole (vacuum)", "film", "particle cluster",
           "particle"]
VAC, OUTSIDE, RIM, BAR, HOLE, FILM, CLUSTER, PARTICLE = range(8)


def _u32(a):
    return (np.asarray(a).astype(np.int64) & M32).astype(np.uint32)


def hash_np(x, y, s):
    """hash() of the page for integer arrays x, y (values as after JavaScript's |0) and an integer s."""
    with np.errstate(over="ignore"):                  # 32-bit wrap-around is the point
        h = _u32(x) * np.uint32(374761393) + _u32(y) * np.uint32(668265263) + np.uint32((int(s) * 982451653) & M32)
        h = (h ^ (h >> np.uint32(13))) * np.uint32(1274126177)
        h = h ^ (h >> np.uint32(16))
    return h / 4294967296.0


def vnoise_np(x, y, s):
    xi, yi = np.floor(x), np.floor(y)
    xf, yf = x - xi, y - yi
    u, v = xf * xf * (3 - 2 * xf), yf * yf * (3 - 2 * yf)
    xi, yi = xi.astype(np.int64), yi.astype(np.int64)
    a, b, c, d = hash_np(xi, yi, s), hash_np(xi + 1, yi, s), hash_np(xi, yi + 1, s), hash_np(xi + 1, yi + 1, s)
    return a + (b - a) * u + (c - a) * v + (a - b - c + d) * u * v


def vnoise(x, y, s):
    return float(vnoise_np(np.float64(x), np.float64(y), s))


def smooth_np(a, b, x):
    t = np.clip((x - a) / (b - a), 0, 1)
    return t * t * (3 - 2 * t)


class Specimen:
    """The specimen of one Column (col.SAMPLE) and the fields the image formation needs from it."""

    def __init__(self, col):
        self.col = col
        self.BF_TABLE = None                      # set by geometry() for the frame being sampled
        self.multi = Multi(col)                   # multiscale specimen (computed by the server), if one is loaded
        col.sample_hooks.append(self.multi.reset)
        self.waves = Waves(col)                   # abTEM exit wave selected as the specimen's crystal, if any
        self.ms_cache = {}
        col.caches.append(self.ms_cache)

    # ------------------------------------------------------------------ film
    def film_thickness(self, wx, wy):
        """Projected film thickness (nm): nominal x local variation (+ wedge for crystals) / cos(tilt)."""
        F = self.col.SAMPLE.film
        wx, wy = np.asarray(wx, dtype=np.float64), np.asarray(wy, dtype=np.float64)
        tk = F.thickness_nm * (0.9 + 0.25 * vnoise_np(wx / 15000, wy / 15000, 3)) + (F.get("wedge_nm_per_um") or 0) * wx / 1000
        return np.maximum(2, tk) * self.col.thick_f()

    # ------------------------------------------------------------------ world
    def world(self, wx, wy, px, ew=False, lattice=False):
        """The specimen at the points (wx, wy) (nm, arrays) sampled with pixels of px nm.

        Returns O(t, ph, cls, inCrys, tkF, tkP, opq, lat, phn, pid): intensity transmission, phase shift (rad), class
        index (CLASSES; class_name() gives the page's label), multislice region, film / particle thickness (nm),
        opaque, lattice phase, amorphous phase noise and particle id.

        ew (from exit_wave, with an abTEM exit wave selected): crystal regions also report their thickness, crystal-frame
        position and tilt index (ewT, ewX, ewY, ewK); exit_wave() multiplies in the stored abTEM wave there.

        lattice (the page's STEM_LAT, set by the STEM scan and the Ronchigram): a crystal film in the multislice regime
        reports its projected lattice potential (atom columns) in lat and ph.

        px may be an array with one pixel size per point (the Ronchigram's shadow image) as long as all of them are in
        the same regime (< 0.12, < MS_PX, < 5 or coarser): the first one then decides the branches.
        """
        col = self.col
        S, SAMPLE = col.S, col.SAMPLE
        if SAMPLE.server:                                   # multiscale specimen: maps computed by the server
            return self.multi.world(np.asarray(wx, dtype=np.float64), np.asarray(wy, dtype=np.float64), px)
        pxa = px                                            # per point where the pixel grid itself matters (white noise)
        if isinstance(px, np.ndarray):
            px = float(px.flat[0]) if px.size else 1.0
        F, P, sig = SAMPLE.film, SAMPLE.particles, col.sigma_e(S.ht)
        wx, wy = np.asarray(wx, dtype=np.float64), np.asarray(wy, dtype=np.float64)
        shape = wx.shape
        zeros = np.zeros(shape)
        done = np.zeros(shape, dtype=bool)                  # points where world() has returned
        t_out, cls = np.ones(shape), np.full(shape, VAC, dtype=np.int16)
        opq = np.zeros(shape, dtype=bool)
        if SAMPLE.grid:
            r2 = wx * wx + wy * wy
            outside = r2 > 1.525e6 * 1.525e6
            rim = (r2 > 1.2e6 * 1.2e6) & ~outside
            gx, gy = np.mod(wx + 31000, 62000), np.mod(wy + 31000, 62000)
            bar = ~outside & ~rim & ((gx < 8000) | (gx > 54000) | (gy < 8000) | (gy > 54000))
            cls[outside], cls[rim], cls[bar] = OUTSIDE, RIM, BAR
            t_out[rim | bar] = 0.02
            opq |= rim | bar
            done |= outside | rim | bar
        hx, hy = np.floor(wx / 3200).astype(np.int64), np.floor(wy / 3200).astype(np.int64)
        if F.type != "none":
            cx = (hx + 0.5 + (hash_np(hx, hy, 12) - 0.5) * 0.18) * 3200
            cy = (hy + 0.5 + (hash_np(hx, hy, 13) - 0.5) * 0.18) * 3200
            rr = 700 + hash_np(hx, hy, 14) * 600
            hole = ~done & (hash_np(hx, hy, 11) < F.holes) & ((wx - cx) ** 2 + (wy - cy) ** 2 < rr * rr)
            cls[hole] = HOLE
            done |= hole
        live = ~done
        t, ph = np.ones(shape), np.zeros(shape)
        inCrys = np.zeros(shape, dtype=bool)
        tkF, tkP, lat, phn = zeros.copy(), zeros.copy(), zeros.copy(), zeros.copy()
        pid = np.zeros(shape, dtype=np.int64)
        part = None                                         # (centre x, centre y, diameter) of the particle under each point
        ewT, ewX, ewY, ewK = (zeros.copy(), zeros.copy(), zeros.copy(), np.zeros(shape, dtype=np.int64)) if ew else (None,) * 4
        EW_W = self.waves.beam_world() if ew else None
        if F.type != "none":
            tk = self.film_thickness(wx, wy)
            tkF = np.where(live, tk, 0)
            t = np.exp(-F.absorb_per_nm * tk)
            ph = sig * F.V0 * tk
            cls[live] = FILM

            def white():
                return hash_np(np.floor(wx / pxa).astype(np.int64), np.floor(wy / pxa).astype(np.int64), 41) - 0.5
            if F.type == "crystal" and px < MS_PX:
                # multislice regime: potential, absorption and dynamical scattering come from multislice(); here only
                # the thin amorphous surface layer
                inCrys = live.copy()
                t = np.ones(shape)
                ph = 0.1 * math.sqrt(F.thickness_nm / 20) * white()
                phn = ph.copy()
                if ew:
                    o = -(F.get("orientation_deg") or 0) * math.pi / 180
                    c, s_, mis = math.cos(o), math.sin(o), F.get("misorient_mrad") or O(x=0, y=0)
                    bx, by = EW_W.x + mis.x, EW_W.y + mis.y
                    ewT = np.where(live, tk, 0)
                    ewX, ewY = wx * c - wy * s_, wx * s_ + wy * c
                    ewK = np.full(shape, int(self.waves.tilt_k(bx * c - by * s_, bx * s_ + by * c)), dtype=np.int64)
                if lattice:                                 # STEM: the projected lattice potential itself (atom columns)
                    o = F.orientation_deg * math.pi / 180
                    for f in F.fringes:
                        a = o + f.ang * math.pi / 180
                        lat = lat + f.amp * np.cos(2 * math.pi * (wx * math.cos(a) + wy * math.sin(a)) / f.d + (f.get("ph") or 0))
                    ph = ph + lat
            elif F.type == "crystal" and S.obj["in"] and not col.MAGS[S.mag].lm:
                t = t * self.bf_fraction(tk)                # bright-field diffraction contrast
            elif px < 5:
                if F.type == "crystal":
                    o = F.orientation_deg * math.pi / 180
                    for f in F.fringes:
                        a = o + f.ang * math.pi / 180
                        v = f.amp * np.cos(2 * math.pi * (wx * math.cos(a) + wy * math.sin(a)) / f.d + (f.get("ph") or 0))
                        ph = ph + v
                        lat = lat + v
                    phn = 0.1 * math.sqrt(F.thickness_nm / 20) * white()
                else:                                       # amorphous: white-noise phase
                    phn = 0.42 * math.sqrt(F.thickness_nm / 20) * (F.V0 / 9) * white()
                ph = ph + phn
        if P:
            lo = 1 - P.coverage
            f = vnoise_np(wx / 700, wy / 700, 5) * 0.65 + vnoise_np(wx / 180, wy / 180, 6) * 0.35
            p = smooth_np(lo, lo + 0.28, f)
            on = live & (p > 0)
            if px >= 5:
                cut = min(0.95, 0.6 * P.absorb_per_nm / 0.045 * (P.d_min_nm + P.d_max_nm) / 25) * p * (0.75 + 0.5 * vnoise_np(wx / 60, wy / 60, 8))
                t = np.where(on, t * (1 - cut), t)
                with np.errstate(divide="ignore", invalid="ignore"):
                    tkP = np.where(on, -np.log(1 - np.where(on, cut, 0)) / P.absorb_per_nm, 0)
                cls[on & (p > 0.5)] = CLUSTER
            else:
                cell, rmin, rmax = max(24, P.d_max_nm + 5), P.d_min_nm / 2, P.d_max_nm / 2
                cxI, cyI = np.floor(wx / cell).astype(np.int64), np.floor(wy / cell).astype(np.int64)
                r = rmin + hash_np(cxI, cyI, 22) * (rmax - rmin)
                room = np.maximum(0, cell / 2 - r - 0.5)
                pcx = (cxI + 0.5) * cell + (hash_np(cxI, cyI, 23) - 0.5) * 2 * room
                pcy = (cyI + 0.5) * cell + (hash_np(cxI, cyI, 24) - 0.5) * 2 * room
                d2 = ((wx - pcx) ** 2 + (wy - pcy) ** 2) / (r * r)
                inside = on & (hash_np(cxI, cyI, 21) < p * 0.95) & (d2 < 1)
                chord = 2 * r * np.sqrt(np.clip(1 - d2, 0, None))     # projected thickness of a sphere
                tkP = np.where(inside, chord, 0)
                a32 = (cxI * 73856093) & M32
                b32 = (cyI * 19349663) & M32
                raw = (a32 ^ b32).astype(np.int64)
                raw = np.where(raw >= 2 ** 31, raw - 2 ** 32, raw)    # |0: as a signed 32-bit integer
                pid = np.where(inside, np.where(raw == 0, 1, raw), 0)
                cls[inside] = PARTICLE
                if ew:                                      # on a zone axis: the abTEM wave of this particle
                    zew = inside & (hash_np(cxI, cyI, 25) < P.zone_fraction)
                    a0 = -hash_np(cxI, cyI, 26) * 2 * math.pi
                    c, s_, dx, dy = np.cos(a0), np.sin(a0), wx - pcx, wy - pcy
                    ewT = np.where(zew, chord, ewT)
                    ewX = np.where(zew, dx * c - dy * s_ + hash_np(cxI, cyI, 27) * self.waves.E.Lx, ewX)
                    ewY = np.where(zew, dx * s_ + dy * c + hash_np(cxI, cyI, 28) * self.waves.E.Ly, ewY)
                    if np.any(zew):                         # beam direction in each particle's frame
                        kz = self.waves.tilt_k((EW_W.x * c - EW_W.y * s_)[zew], (EW_W.x * s_ + EW_W.y * c)[zew])
                        ewK[zew] = kz
                    inside = inside & ~zew                  # the page returns here: film transmission and phase only
                t = np.where(inside, t * np.exp(-P.absorb_per_nm * chord), t)
                ph = np.where(inside, ph + sig * P.V0 * chord, ph)
                part = (pcx, pcy, 2 * r)
                if px < 0.12:                               # on a zone axis: lattice fringes
                    zone = inside & (hash_np(cxI, cyI, 25) < P.zone_fraction)
                    a0 = np.floor(hash_np(cxI, cyI, 26) * 12) * math.pi / 12
                    th = chord / (2 * r)
                    for fr in P.fringes:
                        a = a0 + fr.ang * math.pi / 180
                        v = fr.amp * th * np.cos(2 * math.pi * (wx * np.cos(a) + wy * np.sin(a)) / fr.d + (fr.get("ph") or 0))
                        ph = np.where(zone, ph + v, ph)
                        lat = np.where(zone, lat + v, lat)
        t = np.where(live, t, t_out)
        ph = np.where(live, ph, 0)
        return O(t=t, ph=ph, cls=cls, inCrys=inCrys & live, tkF=tkF, tkP=np.where(live, tkP, 0), opq=opq,
                 lat=np.where(live, lat, 0), phn=np.where(live, phn, 0), pid=pid, part=part,
                 ewT=np.where(live, ewT, 0) if ew else None, ewX=ewX, ewY=ewY, ewK=ewK)

    def class_name(self, code):
        """The page's region label (_cls) of a class index."""
        SAMPLE = self.col.SAMPLE
        if code == FILM:
            return SAMPLE.film.name
        if code == CLUSTER:
            return SAMPLE.particles.name + " particle cluster"
        if code == PARTICLE:
            return SAMPLE.particles.name + " particle"
        return CLASSES[code]

    def region(self, x=None, y=None):
        S = self.col.S
        if not S.spec:
            return "no specimen"
        w = self.world(np.array([S.stage.x if x is None else x]), np.array([S.stage.y if y is None else y]), 0.05)
        return self.multi.class_label(w, 0) if self.col.SAMPLE.server else self.class_name(int(w.cls[0]))

    def find_site(self):
        """A place on the film with particles, away from holes: where the stage starts."""
        for r in range(30):
            for a in range(24):
                x, y = math.cos(a / 24 * 2 * math.pi) * r * 400, math.sin(a / 24 * 2 * math.pi) * r * 400
                f = vnoise(x / 700, y / 700, 5) * 0.65 + vnoise(x / 180, y / 180, 6) * 0.35
                if f < 0.66 or f > 0.72:
                    continue
                hx, hy = math.floor(x / 3200), math.floor(y / 3200)
                if hash3(hx, hy, 11) < 0.78:
                    cx = (hx + 0.5 + (hash3(hx, hy, 12) - 0.5) * 0.18) * 3200
                    cy = (hy + 0.5 + (hash3(hx, hy, 13) - 0.5) * 0.18) * 3200
                    rr = 700 + hash3(hx, hy, 14) * 600
                    if math.hypot(x - cx, y - cy) < rr + 300:
                        continue
                return O(x=x, y=y)
        return O(x=0, y=0)

    # ------------------------------------------------------------------ multislice for crystalline films
    def crystal_tilt(self):
        """Beam direction relative to the zone axis (rad), in screen coordinates."""
        col = self.col
        S, F, t, P = col.S, col.SAMPLE.film, col.tilt_rad(), col.proj_params()
        mis = F.get("misorient_mrad") or O(x=0, y=0)
        wx, wy = t.b + (S.btilt.x + mis.x) * 1e-3, t.a + (S.btilt.y + mis.y) * 1e-3
        c, s = math.cos(-P.rot), math.sin(-P.rot)
        return O(x=wx * c - wy * s, y=wx * s + wy * c, rot=P.rot)

    def multislice(self, n, px, thick, dz=None, maxSlices=None, ap=0, rec=0, keepK=False):
        """psi_{n+1} = IFFT[P(k) FFT[t(r) psi_n]] (Kirkland ch. 6), with a 2/3 bandwidth limit."""
        col = self.col
        S, F = col.S, col.SAMPLE.film
        lam, sig, th = col.lam(), col.sigma_e(S.ht), self.crystal_tilt()
        dz0 = dz or F.get("slice_nm") or 0.4
        Ns = int(clamp(js_round(thick / dz0), 1, maxSlices or 400))
        dz = thick / Ns
        key = ("ms", n, px, f"{thick:.1f}", f"{th.x * 1e4:.0f}", f"{th.y * 1e4:.0f}", f"{th.rot:.3f}", S.ht, col.SAMPLE_VER,
               ap or 0, f"{dz:.3f}", rec or 0, keepK)
        if key in self.ms_cache:
            return self.ms_cache[key]
        amp = math.exp(-0.5 * F.absorb_per_nm * dz)
        o, perNm = F.orientation_deg * math.pi / 180 - th.rot, 1 / max(F.thickness_nm, 1e-6)
        # reflections snapped to the reciprocal grid of the periodic box (no spectral leakage = no fake spots); all of
        # them are integer combinations of two snapped basis reflections so that g1 + g2 = g3 still holds
        dkb = 1 / (n * px)

        def snap(v):
            return js_round(v / dkb) * dkb
        G = [(math.cos(o + f.ang * math.pi / 180) / f.d, math.sin(o + f.ang * math.pi / 180) / f.d) for f in F.fringes]
        b1 = G[0]
        b2 = next((g for g in G if abs(g[0] * b1[1] - g[1] * b1[0]) > 1e-3 * (g[0] * g[0] + g[1] * g[1])), None)
        det = b1[0] * b2[1] - b1[1] * b2[0] if b2 else 0
        s1, s2 = (snap(b1[0]), snap(b1[1])), ((snap(b2[0]), snap(b2[1])) if b2 else None)
        waves = []
        for f, (cx, cy) in zip(F.fringes, G):
            if det:
                m, l = (cx * b2[1] - cy * b2[0]) / det, (b1[0] * cy - b1[1] * cx) / det
                mr, lr = js_round(m), js_round(l)
                if abs(m - mr) < 0.02 and abs(l - lr) < 0.02:
                    cx, cy = mr * s1[0] + lr * s2[0], mr * s1[1] + lr * s2[1]
                else:
                    cx, cy = snap(cx), snap(cy)
            else:
                cx, cy = snap(cx), snap(cy)
            waves.append((cx, cy, f.amp * perNm, f.get("ph") or 0))
        idx = np.arange(n)
        x = ((idx - n / 2 + 0.5) * px)[None, :]
        y = (-(idx - n / 2 + 0.5) * px)[:, None]
        v = np.full((n, n), sig * F.V0)
        for cx, cy, a, p in waves:
            v = v + a * np.cos(2 * math.pi * (x * cx + y * cy) + p)
        tr = amp * np.exp(1j * v * dz)
        # propagator with the 2/3 bandwidth limit
        dk, kmax = 1 / (n * px), (2 / 3) * 0.5 / px
        kk = np.where(idx < n / 2, idx, idx - n) * dk
        kx, ky = kk[None, :], -kk[:, None]
        k2 = kx * kx + ky * ky
        prop = np.where(k2 > kmax * kmax, 0, np.exp(1j * (-math.pi * lam * dz * k2 + 2 * math.pi * dz * (kx * th.x + ky * th.y))))
        psi = np.ones((n, n), dtype=np.complex128)
        frac, recs = [], []
        apK = ap * 1e-3 / lam if ap else 0
        inAp = k2 <= apK * apK
        nn = 1 / (n * n * n * n)
        for s in range(Ns):
            psi = np.fft.fft2(psi * tr) * prop
            if apK:
                w = psi.real ** 2 + psi.imag ** 2
                tot = w.sum()
                frac.append(float(w[inAp].sum()) * nn if tot > 0 else 1)
            if rec and (s + 1) % rec == 0:
                w = (psi.real ** 2 + psi.imag ** 2) * nn
                flat = w.ravel()
                sel = np.nonzero(flat > 2e-5)[0]
                sel = sel[sel != 0]
                sel = sel[np.argsort(-flat[sel], kind="stable")][:60]
                recs.append({"u0": float(flat[0]), "tot": float(flat.sum()),
                             "list": [{"x": float(kk[q % n] * lam * 1000), "y": float(-kk[q // n] * lam * 1000), "I": float(flat[q])} for q in sel]})
            if s < Ns - 1 or not keepK:
                psi = np.fft.ifft2(psi)
        out = O(psi=psi, n=n, px=px, N=Ns, dz=dz, frac=frac, rec=recs, every=rec or 0, k=bool(keepK))
        self.ms_cache[key] = out
        if len(self.ms_cache) > 8:
            self.ms_cache.pop(next(iter(self.ms_cache)))
        return out

    def bf_table(self):
        """Bright-field fraction vs thickness (thickness fringes) for the current tilt and objective aperture."""
        return self.multislice(128, 0.04, 400, dz=1, ap=self.col.OBJS[self.col.S.obj.size].r, maxSlices=400)

    def bf_fraction(self, tk):
        ms = self.BF_TABLE
        if not ms or not ms.frac:
            return 1
        fr = np.asarray(ms.frac)
        x = np.clip(np.asarray(tk) / ms.dz - 1, 0, len(fr) - 1)
        i = np.floor(x).astype(int)
        f = x - i
        return fr[i] * (1 - f) + fr[np.minimum(i + 1, len(fr) - 1)] * f

    def crystal_diffraction(self, thick):
        """Spots (mrad, screen frame) with their intensities from the multislice exit wave, incl. the direct beam."""
        lam, n, px = self.col.lam(), 256, 0.02
        ms = self.multislice(n, px, thick, keepK=True)
        if ms.get("spots") is not None:
            return ms.spots
        I = (ms.psi.real ** 2 + ms.psi.imag ** 2) / (n * n * n * n)
        dk = 1 / (n * px)
        nb = [np.roll(np.roll(I, -dj, axis=0), -di, axis=1) for dj in (-1, 0, 1) for di in (-1, 0, 1)]
        total = sum(nb)
        peak = np.ones_like(I, dtype=bool)
        for k, a in enumerate(nb):
            if k != 4:
                peak &= ~(a > I)
        idx = np.arange(n)
        kk = np.where(idx < n / 2, idx, idx - n) * dk
        spots = [{"x": float(kk[i] * lam * 1000), "y": float(-kk[j] * lam * 1000), "I": float(total[j, i])}
                 for j, i in zip(*np.nonzero((I >= 2e-5) & peak))]
        ms.spots = spots
        return spots

    # ------------------------------------------------------------------ low / medium magnification
    def to_spec_np(self, dx, dy, R, P):
        """Column.to_spec for arrays."""
        t = self.col.tilt_rad()
        x, y = dx, dy
        if P.k3 or P.ks:
            r2 = (dx * dx + dy * dy) / (R * R)
            f, sp = 1 + P.k3 * r2, P.ks * r2
            x, y = f * (dx * np.cos(sp) - dy * np.sin(sp)), f * (dx * np.sin(sp) + dy * np.cos(sp))
        c, s = math.cos(P.rot), math.sin(P.rot)
        return (x * c - y * s) / math.cos(t.b), (x * s + y * c) / math.cos(t.a)

    def geometry(self, ox, oy, R):
        """Mass-thickness transmission on the M x M grid around the specimen point (ox, oy), half field R (nm)."""
        col = self.col
        S, SAMPLE = col.S, col.SAMPLE
        P = col.proj_params()
        px = R / HN
        crystal_bf = S.spec and SAMPLE.film.type == "crystal" and S.obj["in"] and not col.MAGS[S.mag].lm and px >= MS_PX
        self.BF_TABLE = (self.waves.bf_table() if self.waves.on else self.bf_table()) if crystal_bf else None
        if not S.spec:
            return O(T=np.ones((M, M), dtype=np.float32), px=px)
        idx = np.arange(M)
        dx, dy = np.meshgrid((idx - M / 2 + 0.5) * px, -(idx - M / 2 + 0.5) * px)
        sx, sy = self.to_spec_np(dx, dy, R, P)
        wx, wy = ox + sx, oy + sy
        if px < 2000:
            T = self.world(wx, wy, px).t
        else:                                               # low magnification: 3 x 3 samples per pixel
            T = sum(self.world(wx + q * px / 3, wy + r * px / 3, px).t for q in (-1, 0, 1) for r in (-1, 0, 1)) / 9
        return O(T=T.astype(np.float32), px=px)

    def box_blur(self, src, rx, ry):
        """Two passes of a box blur with clamped edges (the page's boxBlur), radii rx, ry in pixels."""
        r1, r2 = js_round(rx / math.sqrt(2)), js_round(ry / math.sqrt(2))
        out = np.asarray(src, dtype=np.float32)

        def blur(a, r, axis):
            if r < 1:
                return a
            n = a.shape[axis]
            idx = np.clip(np.arange(-r, n + r), 0, n - 1)
            c = np.cumsum(np.take(a, idx, axis=axis).astype(np.float64), axis=axis)
            pad = [(0, 0), (0, 0)]
            pad[axis] = (1, 0)
            c = np.pad(c, pad)
            w = 2 * r + 1
            win = np.take(c, np.arange(w, n + w), axis=axis) - np.take(c, np.arange(0, n), axis=axis)
            return (win / w).astype(np.float32)
        for _ in range(2):
            out = blur(out, r1, 1)
            out = blur(out, r2, 0)
        return out

    @staticmethod
    def box1(a, r, axis):
        """One pass of a box blur of radius r pixels along an axis, edges clamped."""
        if r < 1:
            return a
        n = a.shape[axis]
        idx = np.clip(np.arange(-r, n + r), 0, n - 1)
        c = np.cumsum(np.take(a, idx, axis=axis).astype(np.float64), axis=axis)
        pad = [(0, 0), (0, 0)]
        pad[axis] = (1, 0)
        c = np.pad(c, pad)
        w = 2 * r + 1
        return ((np.take(c, np.arange(w, n + w), axis=axis) - np.take(c, np.arange(0, n), axis=axis)) / w).astype(np.float32)
