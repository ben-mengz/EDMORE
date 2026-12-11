"""Image formation of the TEM twin in Python: what reaches the screen and the camera.

A port of the page's sections "high magnification: exit wave x CTF", "scattered beams in a focused-probe image",
"rendering" (the detector intensity, not the drawing), "observation" and "metrics" of web/tem-alignment-twin.html.
The page computes pixel by pixel; here whole frames are computed with numpy and give the same numbers.
"""

import base64
import math

import numpy as np

from .jsmath import O, clamp, hyp, sub, sign, smooth, js_round
from . import core as _core
from .core import E_PER_NA, DA_WOBBLE, DET_ORDER
from .multi import SERVER_PARTICLE
from .stem import Stem
from .specimen import Specimen, MS_PX, hash_np, vnoise_np, OUTSIDE, RIM, BAR, HOLE, VAC, CLUSTER, PARTICLE

NH = 256                      # high-resolution grid of the camera tiles
FFT_PX = 0.0977               # nm: pixel of the 1:1 camera region of interest


def _screen():
    """Grids of the live frame (core.N x core.N): rebound when the user chooses another screen resolution."""
    global N, M, OFF, HN, NHL, _idx, U, V, IN_CIRCLE
    N, M, OFF = _core.N, _core.M, _core.OFF
    HN, NHL = N // 2, 2 * N     # half the screen in pixels; live high-resolution grid (twice the field, see the page)
    _idx = np.arange(N)
    U = ((_idx + 0.5) / HN - 1)[None, :] * np.ones((N, 1))    # screen coordinates of the pixel centres, x right
    V = ((_idx + 0.5) / HN - 1)[:, None] * np.ones((1, N))    # y down (the page's v)
    IN_CIRCLE = U * U + V * V <= 1


_screen()
_core.SCREEN_HOOKS.append(_screen)


def _ifft2(a):
    """Inverse FFT; grids above 512 px (screens of 512 and 1024 px) on every core."""
    if a.shape[0] > 512:
        try:
            import scipy.fft
            return scipy.fft.ifft2(a, workers=-1)
        except ImportError:
            pass
    return np.fft.ifft2(a)


_LCG = [np.ones(0, dtype=np.uint64), np.zeros(0, dtype=np.uint64)]


def stop_hit(px, py):
    """Beam stop: a rod with a round tip above the screen (units of 1/40 of the screen radius)."""
    return ((np.abs(px) < 1.3) & (py < 0)) | (np.hypot(px, py) < 2.6)


def circle_overlap(r1, r2, d):
    if d >= r1 + r2:
        return 0
    if d <= abs(r1 - r2):
        return math.pi * min(r1, r2) ** 2
    a1 = math.acos((d * d + r1 * r1 - r2 * r2) / (2 * d * r1))
    a2 = math.acos((d * d + r2 * r2 - r1 * r1) / (2 * d * r2))
    return r1 * r1 * a1 + r2 * r2 * a2 - 0.5 * math.sqrt(max(0, (-d + r1 + r2) * (d + r1 - r2) * (d - r1 + r2) * (d + r1 + r2)))


def lcg_noise(seed, count):
    """The page's per-pixel noise generator: count numbers in [0, 1) after seed (ns = ns*1664525 + 1013904223)."""
    # x_k = a^k x_0 + c (1 + a + ... + a^(k-1)) mod 2^32, in wrapping uint64 (2^32 divides 2^64): exactly the loop's values
    if count <= 0:
        return np.empty(0, dtype=np.float64), seed
    A, Sm = _LCG
    if A.size < count:
        n = max(count, 2 * A.size, 1 << 16)
        A = np.empty(n, dtype=np.uint64)
        A[0] = 1664525
        k = 1
        while k < n:                                      # a^(k+1..2k) = a^(1..k) * a^k
            m = min(k, n - k)
            A[k:k + m] = A[:m] * A[k - 1]
            k += m
        A &= np.uint64(0xFFFFFFFF)                        # A[k] = a^(k+1)
        Sm = np.cumsum(np.concatenate(([np.uint64(1)], A[:-1])), dtype=np.uint64)    # Sm[k] = 1 + a + ... + a^k
        _LCG[:] = [A, Sm]
    with np.errstate(over="ignore"):
        x = (A[:count] * np.uint64(seed) + np.uint64(1013904223) * Sm[:count]) & np.uint64(0xFFFFFFFF)
    return x.astype(np.float64) / 4294967296, int(x[-1])


class Imaging:
    """The frames of one Column: live frame (raw, clean), screen current, observation."""

    def __init__(self, col, spec=None):
        self.col = col
        self.spec = spec or Specimen(col)
        self.raw = np.zeros((N, N), dtype=np.float32)      # detector intensity with shot noise, before display mapping
        self.clean = np.zeros((N, N), dtype=np.float32)    # without shot noise (nA/µm² or nA/mrad²), for acquisitions
        self.screenCurrent = 0.0
        self.noiseSeed = 1
        self.frameNo = 0
        self.lastObs = None
        self.stem = Stem(col, self.spec, self.on_screen)
        self.wave_cache, self.opt_cache, self.spec_cache = {}, {}, {}
        col.caches += [self.wave_cache, self.opt_cache, self.spec_cache, self]
        self.ctf_key = self.ctf = None                      # the last exit wave x transfer function (hr_image)

    def clear(self):                                        # a column cache: col.clear_caches()
        self.ctf_key = self.ctf = None

    @staticmethod
    def _put(cache, key, value, size=6):
        cache[key] = value
        if len(cache) > size:
            cache.pop(next(iter(cache)))

    # ------------------------------------------------------------------ camera state the live frame depends on
    def on_screen(self):
        return self.col.S.screen == "in"

    def cam_live(self):
        cam = self.col.S.cam
        return cam.modes[cam.live] if cam["in"] and not self.on_screen() and cam.live != "off" else None

    def live_exposure(self):
        md = self.cam_live()
        return md.exp if md else self.col.LENS.frame

    # ------------------------------------------------------------------ specimen image
    def geometry(self, ox, oy, R):
        col = self.col
        S, P = col.S, col.proj_params()
        crystal = col.SAMPLE.film.type == "crystal"
        key = (f"{ox:.3f}", f"{oy:.3f}", R, S.spec, col.SAMPLE_VER, S.stage.a, S.stage.b, f"{P.rot:.4f}", P.k3, S.ht,
               (S.obj["in"], S.obj.size, f"{S.btilt.x:.1f}", f"{S.btilt.y:.1f}") if crystal else "", self.spec.waves.ver)
        if key in self.spec_cache:
            g = self.spec_cache[key]
            # the page keeps BF_TABLE from the frame that filled the cache; it only matters while sampling
            return g
        g = self.spec.geometry(ox, oy, R)
        g.key = key
        self._put(self.spec_cache, key, g)
        return g

    def exit_wave(self, ox, oy, px, n=None):
        """FFT of the specimen's exit wave on an n x n grid of px nm around (ox, oy), and its transmission map."""
        col, spec = self.col, self.spec
        S, SAMPLE = col.S, col.SAMPLE
        n = n or NH
        P = col.proj_params()
        P.k3 = P.ks = 0
        crystal = SAMPLE.film.type == "crystal"
        key = (n, f"{ox:.4f}", f"{oy:.4f}", px, S.spec, col.SAMPLE_VER, S.ht, S.stage.a, S.stage.b, f"{P.rot:.4f}",
               (f"{S.btilt.x:.2f}", f"{S.btilt.y:.2f}") if crystal else "",
               ("ew", spec.waves.ver, f"{S.btilt.x:.2f}", f"{S.btilt.y:.2f}") if spec.waves.on and S.spec and px < MS_PX else "")
        if key in self.wave_cache:
            return self.wave_cache[key]
        idx = np.arange(n)
        dx, dy = np.meshgrid((idx - n / 2 + 0.5) * px, -(idx - n / 2 + 0.5) * px)
        if S.spec:
            sx, sy = spec.to_spec_np(dx, dy, 1, P)
            ewOn = spec.waves.on and px < MS_PX
            w = spec.world(ox + sx, oy + sy, px, ewOn)
            wave = np.sqrt(w.t) * np.exp(1j * w.ph)
            t0 = w.t.astype(np.float32)
            if ewOn and np.any(w.ewT > 0):                  # abTEM exit wave of the crystal at each point and thickness
                at = w.ewT > 0
                wave[at] = wave[at] * spec.waves.sample(px, w.ewK[at], w.ewX[at], w.ewY[at], w.ewT[at])
                t0 = np.where(at, wave.real ** 2 + wave.imag ** 2, t0).astype(np.float32)
            if crystal and px < MS_PX and not ewOn:
                # a perfect crystal: the multislice wave at the thickness of the field centre, translated
                ms = spec.multislice(n, px, js_round(float(spec.film_thickness(ox, oy)) * 2) / 2)
                sx0, sy0 = js_round(ox / px), js_round(oy / px)
                shifted = ms.psi[np.ix_((idx - sy0) % n, (idx + sx0) % n)]
                wave = np.where(w.inCrys, wave * shifted, wave)
                t0 = np.where(w.inCrys, shifted.real ** 2 + shifted.imag ** 2, t0).astype(np.float32)
        else:
            wave, t0 = np.ones((n, n), dtype=np.complex128), np.ones((n, n), dtype=np.float32)
        c0 = (n - N) // 2 - OFF                             # buffer index -> grid index (n = N: wraps)
        sel = (np.arange(M) + c0) & (n - 1)
        W = O(fft=np.fft.fft2(wave), T=t0[np.ix_(sel, sel)], key=key)
        self._put(self.wave_cache, key, W)
        return W

    def hr_image(self, m, df, pxOverride=None, cx=None, cy=None, n=None):
        """High magnification: exit wave x contrast transfer function (aberrations, envelopes, objective aperture)."""
        col = self.col
        S = col.S
        R = col.MAGS[S.mag].R
        n = n or NHL
        px, lam = pxOverride or R / HN, m.lam
        VO, tw = col.view_origin(), (m.tauV if S.wob == "ht" else m.tau)
        oxr = (VO.x if cx is None else cx) + df * tw.x * 1e-3     # off-axis rotation centre: image walks with focus
        oyr = (VO.y if cy is None else cy) + df * tw.y * 1e-3
        # the exit wave sits on a grid snapped to 256-px pixels (any screen resolution: it is recomputed as often, in
        # nm, as at 256 px while the specimen drifts); the remainder is applied as a phase ramp
        q = px * N / 256 if pxOverride is None else px
        ox, oy = js_round(oxr / q) * q, js_round(oyr / q) * q
        sdx, sdy = oxr - ox, oyr - oy                           # sub-pixel remainder, applied as a phase ramp
        W = self.exit_wave(ox, oy, px, n)
        A, phiA = hyp(m.ast), math.atan2(m.ast.y, m.ast.x) / 2
        A2, phiA2 = (hyp(m.a2), math.atan2(m.a2.y, m.a2.x) / 3) if m.a2 else (0, 0)
        key = (W.key, n, f"{df:.1f}", f"{m.ast.x:.2f}", f"{m.ast.y:.2f}", S.obj["in"], S.obj.size, f"{S.obj.x:.2f}",
               f"{S.obj.y:.2f}", f"{m.tau.x:.3f}", f"{m.tau.y:.3f}", f"{m.illum:.2e}", S.ht, f"{sdx:.4f}", f"{sdy:.4f}")
        if key in self.opt_cache:
            return self.opt_cache[key]
        # exit wave x transfer function without the sub-pixel ramp: kept while only the drift moves the image
        tkey = key[:-2]
        if self.ctf_key != tkey:
            self.ctf_key, self.ctf = tkey, self._transfer(m, df, n, px, W, A, phiA, A2, phiA2)
        F, kk = self.ctf
        if sdx or sdy:                                          # the ramp exp(2 pi i (kx sdx + ky sdy)), separable
            F = F * np.exp(2j * math.pi * kk * sdx)[None, :] * np.exp(-2j * math.pi * kk * sdy)[:, None]
        psi = _ifft2(F)
        c0 = (n - N) // 2 - OFF
        sel = (np.arange(M) + c0) & (n - 1)
        cut = psi[np.ix_(sel, sel)]
        res = O(img=(cut.real ** 2 + cut.imag ** 2).astype(np.float32), T=W.T, df=df, px=px)
        self._put(self.opt_cache, key, res)
        return res

    def _transfer(self, m, df, n, px, W, A, phiA, A2, phiA2):
        """FFT of the exit wave times the transfer function (aberrations, envelopes, objective aperture) on the n x n
        grid, computed only where something passes; and the grid's spatial frequencies (1/nm)."""
        col, S, lam = self.col, self.col.S, m.lam
        CS, C5 = col.CS, col.C5
        dk, ofx, ofy, r2 = 1 / (n * px), m.objE.x - m.tau.x, m.objE.y - m.tau.y, m.objR * m.objR
        a, delta, l3 = m.illum, m.delta, lam * lam * lam
        tx, ty = m.tau.x * 1e-3, m.tau.y * 1e-3
        t2 = tx * tx + ty * ty
        A2r, A2i = A2 * math.cos(3 * phiA2), A2 * math.sin(3 * phiA2)
        Pr, Pi = A2r * tx + A2i * ty, A2i * tx - A2r * ty
        idx = np.arange(n)
        kk = np.where(idx < n / 2, idx, idx - n) * dk
        kx, ky = kk[None, :] * np.ones((n, 1)), -kk[:, None] * np.ones((1, n))
        k2 = kx * kx + ky * ky
        et = 0.5 * math.pi * math.pi * lam * lam * delta * delta * k2 * k2
        keep = et <= 14                                         # temporal envelope < 1e-6: nothing passes
        if S.obj["in"]:
            keep &= (kx * lam * 1000 - ofx) ** 2 + (ky * lam * 1000 - ofy) ** 2 <= r2
        at = np.nonzero(keep)
        kx, ky, k2, et = kx[at], ky[at], k2[at], et[at]
        k, phk = np.sqrt(k2), np.arctan2(ky, kx)
        d = df + A * np.cos(2 * (phk - phiA))
        kt = kx * tx + ky * ty
        x = (math.pi * lam * d * k2 + 0.5 * math.pi * CS * l3 * k2 * k2
             + math.pi * CS * (2 * lam * lam * k2 * kt + 2 * lam * kt * kt + lam * k2 * t2)
             + (2 * math.pi / 3) * A2 * lam * lam * k2 * k * np.cos(3 * (phk - phiA2))
             + 2 * math.pi * lam * (Pr * (kx * kx - ky * ky) + 2 * Pi * kx * ky)
             + (math.pi / 3) * C5 * l3 * lam * lam * k2 * k2 * k2)
        sp = math.pi * a * (CS * lam * lam * k2 * k + d * k + C5 * l3 * lam * k2 * k2 * k)
        F = np.zeros((n, n), dtype=np.complex128)
        F[at] = W.fft[at] * np.exp(-sp * sp - et) * np.exp(-1j * x)
        return F, kk

    def specimen_image(self, m, dfExtra=0):
        col, spec = self.col, self.spec
        S = col.S
        mg = col.MAGS[S.mag]
        R, df = mg.R, m.dfEff + dfExtra
        if mg.hr:
            return self.hr_image(m, df)
        VO, tw = col.view_origin(), (m.tauV if S.wob == "ht" else m.tau)
        ox, oy = VO.x + df * tw.x * 1e-3, VO.y + df * tw.y * 1e-3
        q = R / 128 / 4                                     # quarter of a 256-px pixel, at any screen resolution
        g = self.geometry(js_round(ox / q) * q, js_round(oy / q) * q, R)
        # LM: the diffraction lens focuses the image (dfLM), the SA aperture forms the contrast and the diffraction
        # stigmator corrects the image astigmatism
        lm, saPass = m.lm, hyp(m.saE) * 10 < col.SAS[S.sa.size].d / 2
        astg = O(x=m.dsE.x * 1000, y=m.dsE.y * 1000) if lm else m.ast
        key = (g.key, f"{df:.1f}", f"{astg.x:.2f}", f"{astg.y:.2f}", S.obj["in"], S.obj.size, m.objPass, lm, S.sa["in"],
               S.sa.size, saPass)
        if key in self.opt_cache:
            return self.opt_cache[key]
        T = g.T
        if lm:
            contrast = O(ctr=col.SAS[S.sa.size].ctr, ok=saPass) if S.sa["in"] else None
        else:
            contrast = O(ctr=col.OBJS[S.obj.size].ctr, ok=m.objPass) if S.obj["in"] else None
        # crystal films: the objective aperture's diffraction contrast is already in T (multislice bright-field fraction)
        if contrast and S.spec and not (col.SAMPLE.film.type == "crystal" and not lm and contrast.ok):
            T64 = T.astype(np.float64)
            T = (np.maximum(0.02, 1 - (1 - T64) * contrast.ctr) if contrast.ok else 0.03 + (1 - T64) * 0.85).astype(np.float32)
        k, cap = 0.004 / g.px, 40 * N / 256                # blur radii in pixels; the cap is the same in nm at any resolution
        sx, sy = min(cap, abs(df + astg.x) * k + 0.35), min(cap, abs(df - astg.x) * k + 0.35)
        out = spec.box_blur(T, sx, sy)
        fr = clamp(-df / 4000, -0.7, 0.7) * 0.4
        if abs(fr) > 0.02:
            b2 = spec.box_blur(out, 1.6 * N / 256, 1.6 * N / 256)
            o64 = out.astype(np.float64)
            out = np.maximum(0, o64 + fr * (o64 - b2.astype(np.float64))).astype(np.float32)
        res = O(img=out, T=g.T, df=df, px=g.px)
        self._put(self.opt_cache, key, res)
        return res

    # ------------------------------------------------------------------ scattered beams, selected area
    def coverage(self, wx, wy):
        """(particle scattering weight, film fraction, transmission or None) at a specimen point."""
        col = self.col
        F, P = col.SAMPLE.film, col.SAMPLE.particles
        if col.SAMPLE.grid:
            if wx * wx + wy * wy > 1.2e6 * 1.2e6:
                return (0, 0, 0)                            # outside the grid's mesh: rim of the 3 mm disc
            gx, gy = (wx + 31000) % 62000, (wy + 31000) % 62000
            if gx < 8000 or gx > 54000 or gy < 8000 or gy > 54000:
                return (0, 0, 0)                            # Cu grid bar: opaque
        one = np.array([0], dtype=np.int64)
        hx, hy = one + math.floor(wx / 3200), one + math.floor(wy / 3200)

        def h(s):
            return float(hash_np(hx, hy, s)[0])
        if F.type != "none" and h(11) < F.holes:
            cx, cy = (hx[0] + 0.5 + (h(12) - 0.5) * 0.18) * 3200, (hy[0] + 0.5 + (h(13) - 0.5) * 0.18) * 3200
            rr = 700 + h(14) * 600
            if (wx - cx) ** 2 + (wy - cy) ** 2 < rr * rr:
                return (0, 0, None)
        c = 0 if F.type == "none" else F.thickness_nm / 20 * (F.V0 / 9)
        if not P:
            return (0, c, None)
        lo = 1 - P.coverage
        f = float(vnoise_np(np.float64(wx / 700), np.float64(wy / 700), 5)) * 0.65 + float(vnoise_np(np.float64(wx / 180), np.float64(wy / 180), 6)) * 0.35
        return (0.6 * smooth(lo, lo + 0.28, f) * P.scatter, c, None)

    def scatter_rings(self, m):
        col = self.col
        S = col.S
        if not S.spec or S.mode != "img" or m.lm:
            return None
        R, rad = m.R, max(abs(m.s) * m.R, m.R / 64)
        au = c = n = 0
        VO, P = col.view_origin(), col.proj_params()
        for a in range(-2, 3):
            for b in range(-2, 3):
                if a * a + b * b > 5:
                    continue
                qx, qy = col.to_spec(m.C.x * R + a * rad / 2, m.C.y * R + b * rad / 2, R, P)
                cv = self.coverage(VO.x + qx, VO.y + qy)
                au += cv[0]
                c += cv[1]
                n += 1
        au /= n
        c /= n
        dz, P0, rings = abs(m.dfEff), 8.3 * m.flux, []
        cut = m.objR - m.objRel if S.obj["in"] else 1e9

        def add(thetaMrad, Pw, wFrac, spotty, id_):
            if thetaMrad > cut or Pw <= 0:
                return
            rho = thetaMrad * 1e-3 * dz / R
            w = math.hypot(abs(m.se) * 0.7, wFrac * rho + 0.006)
            rr = max(rho, w)
            # a scattered beam only separates from the direct beam once its displacement exceeds the beam radius
            vis = smooth(0.3, 1.5, rho / max(abs(m.se), 1e-3))
            rings.append(O(rho=rho, w=w, k=vis * Pw / (2 * math.pow(math.pi, 1.5) * rr * w), spotty=spotty, id=id_, gauss=False))
        for r, d in enumerate(col.D_AU):
            add(m.lam / d * 1000, P0 * 0.1 * au * col.I_AU[r], 0.03, True, r)
        add(12, P0 * 0.09 * c * (1 if col.SAMPLE.film.type == "amorphous" else 0.15), 0.45, False, 9)   # amorphous halo
        add(0, P0 * 0.05 * c, 0, False, 10)                 # small-angle diffuse scattering
        if rings and rings[-1].id == 10:
            g = rings[-1]
            g.w = math.hypot(abs(m.se) * 0.7, 6e-3 * dz / R + 0.006)
            g.k = smooth(0.3, 1.5, 6e-3 * dz / R / max(abs(m.se), 1e-3)) * P0 * 0.05 * c / (math.pi * g.w * g.w)
            g.gauss = True
        return rings or None

    def selected_area(self, m):
        """Diffraction: the SA aperture or the beam selects the area. Fraction of the current inside and its coverage."""
        col = self.col
        S = col.S
        beamR, bc = max(m.Rill, 1), m.Cnm
        selR, sc, frac = beamR, bc, 1
        if S.sa["in"]:
            selR = col.SAS[S.sa.size].d / 2 / col.LENS.Mobj * 1000
            sc = O(x=m.saE.x * 10 / col.LENS.Mobj * 1000, y=m.saE.y * 10 / col.LENS.Mobj * 1000)
            frac = circle_overlap(beamR, selR, math.hypot(bc.x - sc.x, bc.y - sc.y)) / (math.pi * beamR * beamR)
        r = min(beamR, selR)
        use_sa = S.sa["in"] and selR < beamR
        cx, cy = (sc.x, sc.y) if use_sa else (bc.x, bc.y)
        au = c = tr = n = 0
        VO = col.view_origin()
        for a in range(-3, 4):
            for b in range(-3, 4):
                if a * a + b * b > 10:
                    continue
                cv = self.coverage(VO.x + cx + a * r / 3.2, VO.y + cy + b * r / 3.2) if S.spec else (0, 0, 1)
                au += cv[0]
                c += cv[1]
                tr += 1 if cv[2] is None else cv[2]
                n += 1
        # which particles are in the selected area: the spot pattern of the rings follows the area
        cell = max(150, r / 3)
        seed = math.floor((VO.x + cx) / cell) * 7919 + math.floor((VO.y + cy) / cell) * 104729 + js_round(math.log2(cell)) * 31
        return O(frac=frac, au=au / n / 0.3, c=c / n, t=tr / n, seed=int(seed) & 0x7fffffff, r=r)

    # ------------------------------------------------------------------ the live frame
    def render(self, t):
        """One frame at the time t (ms): advances drift, fills raw / clean and the screen current. Returns model()."""
        col = self.col
        S, LENS = col.S, col.LENS
        col.update_realism(t)
        self.frameNo += 1
        phase = 1 if math.floor(t / 333) % 2 else -1
        w = DA_WOBBLE.get(col.UI.dir)
        col.DW = O(x=phase * w.x, y=phase * w.y) if w else O(x=0, y=0)
        m = col.model()
        on = S.ht > 0 and S.beam and S.valves
        screen = self.on_screen()
        wobShift = dfExtra = 0
        if S.mode == "img" and S.wob == "image":
            wobShift = clamp(phase * m.zE * 1000 * 0.02 / m.R, -0.24, 0.24)
        if S.mode == "img" and S.wob == "focus":
            dfExtra = phase * 3000
        if S.mode == "img" and S.wob == "ht":
            dfExtra = phase * LENS.Cc * 5e-4                # HT wobbler
        spec = self.specimen_image(m, dfExtra) if on and S.mode == "img" else None
        # multiscale specimen: the properly computed image of this field, once it is here
        REF = self.spec.multi.live(m, on, dfExtra, wobShift) if col.SAMPLE.server else None
        rings = self.scatter_rings(m) if on else None
        # as in the page, where the product is a double (it loses its low bits above 2^53) before >>> 0
        self.noiseSeed = int(float(self.noiseSeed) * 1103515245.0 + 12345.0) & 0xFFFFFFFF
        cosT, sinT = math.cos(m.th), math.sin(m.th)
        kEdge = min(300, 4 * min(m.rA, m.rB) / m.edge + 4)
        lam, R = m.lam, m.R
        # field stops in the image: SA aperture in HM, objective aperture in LM (area selection)
        stop = None
        if S.mode == "img" and not m.lm and S.sa["in"]:
            d = col.SAS[S.sa.size].d
            stop = O(r=d / 2 / LENS.Mobj * 1000 / R, x=m.saE.x * 10 / LENS.Mobj * 1000 / R, y=m.saE.y * 10 / LENS.Mobj * 1000 / R)
        if S.mode == "img" and m.lm and S.obj["in"]:
            d = col.OBJS[S.obj.size].d
            stop = O(r=d / 2 * LENS.lmField * 1000 / R, x=m.objE.x * 2 * LENS.lmField * 1000 / R, y=m.objE.y * 2 * LENS.lmField * 1000 / R)
        diffSel = O(frac=1, au=1, c=1, t=None, seed=0)
        if on and S.mode == "diff":
            diffSel = self.selected_area(m)
        xtal = None
        # STEM: Ronchigram / CBED / detector shadows
        stemPat = self.stem.pattern(m) if on and S.mode == "diff" and S.stem.on else None
        if on and S.mode == "diff" and not S.stem.on and S.spec and col.SAMPLE.film.type == "crystal" and diffSel.c > 0.001:
            VO, F = col.view_origin(), col.SAMPLE.film
            thick = js_round(float(self.spec.film_thickness(VO.x + m.Cnm.x, VO.y + m.Cnm.y)))
            wv = self.spec.waves
            spots = wv.diffraction(thick, self.spec.crystal_tilt()) if wv.on else self.spec.crystal_diffraction(thick)
            d0 = next((s for s in spots if s["x"] ** 2 + s["y"] ** 2 < 0.01), None)
            xtal = O(spots=spots, I0=d0["I"] if d0 else 0, c=clamp(diffSel.c / max(1e-6, F.thickness_nm / 20 * F.V0 / 9), 0, 1))
        dsA, dsPhi = hyp(m.dsE) * 0.08, math.atan2(m.dsE.y, m.dsE.x) / 2    # diffraction astigmatism (ellipticity)
        diffHalf = col.tem_diff_half()
        dxProj, dyProj = m.projE.x * diffHalf, m.projE.y * diffHalf
        pa = col.pix_area()                                 # pixel area: µm² or mrad²
        ePer = pa * self.live_exposure() * E_PER_NA         # electrons per unit intensity per frame
        active = ~(screen & ~IN_CIRCLE) if screen else np.ones((N, N), dtype=bool)
        I = np.zeros((N, N))
        if on:
            if S.mode == "img":
                dx, dy = U - m.C.x, -V - m.C.y
                xr, yr = dx * cosT + dy * sinT, -dx * sinT + dy * cosT
                q = np.sqrt((xr / m.rA) ** 2 + (yr / m.rB) ** 2)
                with np.errstate(over="ignore"):
                    mask = 1 / (1 + np.exp((q - 1) * kEdge))
                if not S.c2["in"]:
                    mask = np.where(q > 1, mask + 0.06 * np.exp(-(q - 1) * 3), mask)
                si = np.clip(np.floor(_idx + OFF + wobShift * HN + 0.5).astype(int), 0, M - 1)
                sj = np.clip(_idx + OFF, 0, M - 1)
                val = (REF.reshape(N, N) if REF is not None else spec.img[np.ix_(sj, si)]).astype(np.float64)
                if REF is None and m.shadow > 0.001:
                    # the specimen buffer reaches 1.25 screen radii: the projection is limited to |ig| <= 1.2 and fades
                    # out where it would read outside the buffer (clamped reads drew flat bands and a square corner)
                    ig = clamp(m.ig, -1.2, 1.2)
                    sx, sy = m.C.x + dx * ig + wobShift, m.C.y + dy * ig
                    wIn = np.clip((1.15 - np.maximum(np.abs(sx), np.abs(sy))) / 0.2, 0, 1)
                    fx = np.clip((sx + 1) * HN - 0.5 + OFF, 0, M - 1.001)
                    fy = np.clip((1 - sy) * HN - 0.5 + OFF, 0, M - 1.001)
                    x0, y0 = fx.astype(int), fy.astype(int)
                    ax, ay, T = fx - x0, fy - y0, spec.T.astype(np.float64)
                    tv = (T[y0, x0] * (1 - ax) + T[y0, x0 + 1] * ax) * (1 - ay) + (T[y0 + 1, x0] * (1 - ax) + T[y0 + 1, x0 + 1] * ax) * ay
                    val = val + (tv - val) * m.shadow * wIn
                I = m.I * mask * val
                if stop:
                    I = np.where(np.hypot(dx + m.C.x - stop.x, dy + m.C.y - stop.y) > stop.r, I * 0.002, I)
                if rings:
                    r = np.hypot(dx, dy)
                    ang = np.arctan2(dy, dx)
                    turn = (ang + math.pi) / (2 * math.pi)
                    for g in rings:
                        if g.gauss:
                            e = r / g.w
                            I = I + np.where(e < 4, g.k * np.exp(-e * e), 0)
                            continue
                        e = (r - g.rho) / g.w
                        mod = 1
                        if g.spotty:                        # hash of the angular bin, looked up per bin (same values)
                            b = np.floor(turn * 70 * (g.id + 1)).astype(np.int64)
                            lo = int(b.min())
                            bins = np.arange(lo, int(b.max()) + 1, dtype=np.int64)
                            h = hash_np(bins, np.full(bins.shape, g.id), 91)[b - lo]
                            mod = 0.35 + 1.95 * h * h
                        w = e * e                           # in place: g.k mod exp(-e^2) for |e| <= 4, else 0
                        np.negative(w, out=w)
                        np.exp(w, out=w)
                        w[np.abs(e) > 4] = 0
                        I = I + (g.k * mod) * w if g.spotty else I + g.k * w
            elif stemPat is not None:
                I = stemPat.astype(np.float64)
            else:
                px, py = U * diffHalf, -V * diffHalf
                oxm, oym = dxProj + m.tau.x, dyProj + m.tau.y
                qx, qy = px - oxm, py - oym
                k0 = np.hypot(qx, qy)
                ang = np.arctan2(qy, qx)
                k = k0 * (1 + dsA * np.cos(2 * (ang - dsPhi)))          # diffraction stigmator
                ac = m.alphaC
                acv = max(ac, 0.7)
                fd = m.fluxD * diffSel.frac * (1 if diffSel.t is None else diffSel.t)    # grid bars block the beam
                scat = 0
                if S.spec:
                    scat = xtal.c * (1 - xtal.I0) if xtal else 0.12 * diffSel.c + 0.1 * min(diffSel.au, 2)
                with np.errstate(over="ignore"):
                    I = fd * (1 - scat) * 4 / (acv * acv) * (1 / (1 + np.exp((k - acv) * 6 / acv))) + fd * 0.016 * np.exp(-k / 1.1) * diffSel.c
                if S.spec and diffSel.au > 0.001:
                    for r, d in enumerate(col.D_AU):
                        th, wd = lam / d * 1000, 0.3 + ac * 0.8
                        dd = (k - th) / wd
                        sp = hash_np(np.floor((ang + math.pi) / (2 * math.pi) * 90 * (r + 1)).astype(np.int64), np.full((N, N), r), 77 + (diffSel.seed or 0))
                        I = I + np.where(np.abs(dd) < 3, 0.0045 * fd * diffSel.au * col.I_AU[r] * np.exp(-dd * dd) * (0.3 + 1.6 * sp * sp * sp), 0)
                if xtal:                                    # single-crystal film: dynamical Bragg discs from multislice
                    for s in xtal.spots:
                        if s["x"] ** 2 + s["y"] ** 2 < 0.01:
                            continue
                        r2 = (qx - s["x"]) ** 2 + (qy - s["y"]) ** 2
                        with np.errstate(over="ignore"):
                            disc = fd * xtal.c * s["I"] * 4 / (acv * acv) * (1 / (1 + np.exp((np.sqrt(r2) - acv) * 6 / acv)))
                        I = I + np.where(r2 > 4 * acv * acv, 0, disc)
                if S.spec:
                    I = I + fd * 0.0045 * np.exp(-k / 6) * diffSel.c * (1 if col.SAMPLE.film.type == "amorphous" else 0.15)
                if S.obj["in"]:
                    ax, ay = dxProj + m.objE.x, dyProj + m.objE.y
                    I = np.where(np.hypot(px - ax, py - ay) > m.objR, I * 1e-4, I)   # Pt aperture is opaque (small leak)
            if S.stop and stemPat is None:
                I = np.where(stop_hit(U * 40, -V * 40), I * 0.01, I)     # beam stop above the screen (the STEM pattern has it)
            I = np.where(active, I, 0)
            # outside the screen's circle the page leaves `clean` as the last frame that reached those pixels left it
            self.clean = np.where(active, I, self.clean).astype(np.float32)
            u01, _ = lcg_noise(self.noiseSeed, int(active.sum()))
            noise = np.zeros((N, N))
            noise[active] = u01
            ne = I * ePer                                   # shot noise from the electrons in this pixel per frame
            noisy = np.maximum(I * (1 + (noise - 0.5) * 3.4641 / np.sqrt(ne + 1)), 0)
            self.raw = np.where(active, noisy, 0).astype(np.float32)
        else:
            self.clean = np.where(active, 0, self.clean).astype(np.float32)
            self.raw = np.zeros((N, N), dtype=np.float32)
        self.screenCurrent = float(self.clean[IN_CIRCLE].sum(dtype=np.float64)) * pa      # nA reaching the viewing screen
        if S.stem.on:                                       # the scanned field's signals, Auto C/B on the first frame
            self.stem.live(t, m, on)
        self.lastObs = None
        return m

    # ------------------------------------------------------------------ observation, metrics
    def observe(self):
        """Beam position and shape from the lit area (pixels above 25 % of the peak), as an operator judges it."""
        if self.lastObs:
            return self.lastObs
        raw = self.raw.astype(np.float64)
        peak = float(raw.max())
        if peak <= 1e-12:
            self.lastObs = {"current": 0, "centroid": {"x": 0, "y": 0}, "radius": 0, "ellipticity": 0, "angle": 0}
            return self.lastObs
        lit = raw >= 0.25 * peak
        u, v = U[lit], -V[lit]
        s = u.size
        cx, cy = float(u.sum()) / s, float(v.sum()) / s
        du, dv = u - cx, v - cy
        xx, yy, xy = float((du * du).sum()) / s, float((dv * dv).sum()) / s, float((du * dv).sum()) / s
        tr, det = xx + yy, xx * yy - xy * xy
        disc = math.sqrt(max(0, tr * tr / 4 - det))
        l1, l2 = tr / 2 + disc, max(1e-9, tr / 2 - disc)
        self.lastObs = {"current": self.screenCurrent, "centroid": {"x": cx, "y": cy}, "radius": 2 * math.sqrt((l1 + l2) / 2),
                        "ellipticity": 1 - math.sqrt(l2 / l1) if l1 else -math.inf, "angle": 0.5 * math.atan2(2 * xy, xx - yy)}
        return self.lastObs

    def metrics(self):
        """Ground truth of the alignment state."""
        col = self.col
        S, H, D, TH, m = col.S, col.H, col.DRIFT, col.THERM, col.model()

        def r(v, n):
            return float(f"{v:.{n}f}")
        return {
            "beamShift": hyp(m.bsE), "c2Aperture": hyp(sub(S.c2, col.ap_centre("c2"))) if S.c2["in"] else None,
            "c2Stig": hyp(sub(S.c2stig, H.cs)), "gunTilt": m.gE, "eucentricZ_um": m.zE, "rotationCentre_mrad": hyp(m.tau),
            "objApertureOffset_mrad": m.objRel if S.obj["in"] else None, "projector": hyp(m.projE), "objStig_nm": hyp(m.ast),
            "defocus_nm": m.dfEff, "scherzer_nm": -sign(col.CS) * 1.2 * math.sqrt(abs(col.CS) * m.lam),
            "gunShift": hyp(m.gsE), "pivotX": hyp(m.ppxE), "pivotY": hyp(m.ppyE), "comaFree_mrad": hyp(sub(S.btilt, H.tau)),
            "diffStig": hyp(m.dsE), "saAperture_um": hyp(m.saE) * 10 if S.sa["in"] else None, "seed": col.seed,
            "threefoldAstig_nm": hyp(H.a2), "voltageCentre_mrad": hyp(m.tauV), "stageTilt_deg": [S.stage.a or 0, S.stage.b or 0],
            "drift_nm": [r(D.x, 2), r(D.y, 2)], "level": col.MIS.level,
            "c2LensOffAxis_um": hyp(m.cax) if S.ishift is None else None, "intensityWalk_nm": col.intensity_walk(m),
            "thermal_nm": [r(TH.x, 2), r(TH.y, 2)], "htDrift_ppm": r(D.ht or 0, 3), "htDefocus_nm": r(m.htDf, 2),
            "gunDrift": hyp(D.gun) if D.gun else 0,
            "fullsim": {"defocus_nm": m.dfEff, "A1_nm": hyp(m.ast), "A1_deg": math.atan2(m.ast.y, m.ast.x) / 2 * 180 / math.pi,
                        "tilt_mrad": [m.tau.x, m.tau.y], "objOff_mrad": [m.objE.x - m.tau.x, m.objE.y - m.tau.y], "lm": bool(m.lm)},
        }

    # ------------------------------------------------------------------ camera detail, class and truth maps
    def beam_on(self):
        S = self.col.S
        return bool(S.ht > 0 and S.beam and S.valves)

    def camera_detail(self, n, f=1):
        """Fine-sampled relative intensity of the central fraction f of the field at n x n pixels (BM-Ceta images).

        HRTEM tiles (exit wave x CTF) in the high-resolution range, mass-thickness transmission elsewhere. None when
        there is nothing finer than the live frame to add (diffraction, no specimen, n too small).
        """
        col, spec = self.col, self.spec
        S = col.S
        mg = col.MAGS[S.mag]
        n = int(n)
        if S.mode != "img" or not S.spec or not self.beam_on() or n < 2 * N * f or n % NH:
            return None
        m, px, VO, P = col.model(), 2 * mg.R * f / n, col.view_origin(), col.proj_params()
        out = np.zeros((n, n), dtype=np.float32)
        if mg.hr:
            # 256-px tiles are periodic (FFT): keep only their central part (stride 192 px) so the edges do not show
            Pr, OV = O(rot=P.rot, k3=0, ks=0), 32
            ST = NH - 2 * OV
            b0 = (OV - ((NH - N) // 2 - OFF)) % NH          # buffer index of grid index OV (OV + OFF at N = 256)
            nt = math.ceil(n / ST)
            for b in range(nt):
                for c in range(nt):
                    x0, y0 = c * ST, b * ST
                    dx, dy = col.to_spec((x0 + ST / 2 - n / 2) * px, (n / 2 - (y0 + ST / 2)) * px, 1, Pr)   # block centre
                    h = self.hr_image(m, m.dfEff, px, VO.x + dx, VO.y + dy, NH)
                    hh, ww = min(ST, n - y0), min(ST, n - x0)
                    out[y0:y0 + hh, x0:x0 + ww] = h.img[b0:b0 + hh, b0:b0 + ww]
            return out
        # medium / low magnification: transmission of the specimen at the camera pixel, with the objective (or SA in
        # LM) aperture contrast and the defocus blur of specimen_image()
        lm, saPass = m.lm, hyp(m.saE) * 10 < col.SAS[S.sa.size].d / 2
        if lm:
            contrast = O(ctr=col.SAS[S.sa.size].ctr, ok=saPass) if S.sa["in"] else None
        else:
            contrast = O(ctr=col.OBJS[S.obj.size].ctr, ok=m.objPass) if S.obj["in"] else None
        xtal = col.SAMPLE.film.type == "crystal" and not lm and contrast and contrast.ok
        tw = m.tauV if S.wob == "ht" else m.tau
        ox, oy = VO.x + m.dfEff * tw.x * 1e-3, VO.y + m.dfEff * tw.y * 1e-3
        xs = (np.arange(n) - n / 2 + 0.5) * px
        for j0 in range(0, n, 256):                         # in bands of rows, to bound the memory
            rows = np.arange(j0, min(n, j0 + 256))
            dx, dy = np.meshgrid(xs, -(rows - n / 2 + 0.5) * px)
            sx, sy = spec.to_spec_np(dx, dy, mg.R, P)
            t = spec.world(ox + sx, oy + sy, px).t
            if contrast and not xtal:
                t = np.maximum(0.02, 1 - (1 - t) * contrast.ctr) if contrast.ok else 0.03 + (1 - t) * 0.85
            out[rows] = t
        astg_x = m.dsE.x * 1000 if lm else m.ast.x
        r = js_round(abs(m.dfEff + astg_x) * 0.004 / px / math.sqrt(2))
        if r >= 1:                                          # separable box blur (defocus)
            out = spec.box1(spec.box1(out, r, 1), r, 0)
        return out

    def class_map_array(self, n=256):
        """Region class of every pixel of the image field: 0 unlit, 1 hole / vacuum, 2 support film, 3 particle, 4 grid."""
        col, spec = self.col, self.spec
        S = col.S
        n = int(clamp(int(n or 0) or 256, 16, 1024))
        m, R, P = col.model(), col.MAGS[S.mag].R, col.proj_params()
        px, s = R / HN, N / n
        VO, tw, df = col.view_origin(), (m.tauV if S.wob == "ht" else m.tau), m.dfEff
        ox, oy = VO.x + df * tw.x * 1e-3, VO.y + df * tw.y * 1e-3
        lab = np.zeros((n, n), dtype=np.uint8)
        if not (self.beam_on() and S.mode == "img"):
            return lab
        c = (np.arange(n) + 0.5) * s
        u, v = np.meshgrid(c / HN - 1, c / HN - 1)
        dx, dy = u - m.C.x, -v - m.C.y
        xr, yr = dx * math.cos(m.th) + dy * math.sin(m.th), -dx * math.sin(m.th) + dy * math.cos(m.th)
        lit = ~(np.hypot(xr / m.rA, yr / m.rB) > 1)
        if not S.spec:
            lab[lit] = 1
            return lab
        gx, gy = np.meshgrid((c - HN) * px, -(c - HN) * px)
        sx, sy = spec.to_spec_np(gx, gy, R, P)
        w = spec.world(ox + sx, oy + sy, px)
        cls = np.full((n, n), 2, dtype=np.uint8)
        cls[np.isin(w.cls, (HOLE, VAC, OUTSIDE))] = 1
        cls[np.isin(w.cls, (CLUSTER, PARTICLE, SERVER_PARTICLE))] = 3
        cls[w.opq] = 4
        lab[lit] = cls[lit]
        return lab

    def class_map(self, n=256):
        col = self.col
        S, lab = col.S, self.class_map_array(n)
        m, VO, R = col.model(), col.view_origin(), col.MAGS[S.mag].R
        tw = m.tauV if S.wob == "ht" else m.tau
        return {"n": lab.shape[0], "data": base64.b64encode(lab.tobytes()).decode("ascii"),
                "names": ["unlit", "hole / vacuum", "support film", "particle", "grid"], "px_nm": 2 * R / lab.shape[0],
                "origin_nm": {"x": VO.x + m.dfEff * tw.x * 1e-3, "y": VO.y + m.dfEff * tw.y * 1e-3}, "mag": col.MAGS[S.mag].mag}

    def truth_map(self, n, f=1, kind="tem"):
        """Specimen class and particle under every pixel of a BM-Ceta image (central fraction f at n x n).

        Classes: 0 vacuum or hole, 1 support film, 2 particle (individual), 3 particle cluster, 4 grid bar or rim.
        """
        col, spec = self.col, self.spec
        S = col.S
        m, mg, VO, P = col.model(), col.MAGS[S.mag], col.view_origin(), col.proj_params()
        px = col.stem_fov() / n if kind == "stem" else 2 * mg.R * f / n
        c = (np.arange(n) - n / 2 + 0.5) * px
        dx, dy = np.meshgrid(c, -c)
        if kind == "stem":                                  # the scanned field: centre and scan rotation
            rot, sc = S.stem.rot * math.pi / 180, self.stem.centre(m)
            wx, wy = sc.x + dx * math.cos(rot) - dy * math.sin(rot), sc.y + dx * math.sin(rot) + dy * math.cos(rot)
        elif mg.hr:
            sx, sy = spec.to_spec_np(dx, dy, 1, O(rot=P.rot, k3=0, ks=0))
            wx, wy = VO.x + sx, VO.y + sy
        else:
            tw = m.tauV if S.wob == "ht" else m.tau
            sx, sy = spec.to_spec_np(dx, dy, mg.R, P)
            wx, wy = VO.x + m.dfEff * tw.x * 1e-3 + sx, VO.y + m.dfEff * tw.y * 1e-3 + sy
        w = spec.world(wx, wy, px)
        cls = np.ones((n, n), dtype=np.uint8)
        cls[np.isin(w.cls, (HOLE, VAC, OUTSIDE))] = 0
        cls[np.isin(w.cls, (BAR, RIM))] = 4
        cls[w.cls == CLUSTER] = 3
        cls[w.cls == PARTICLE] = 2
        if not S.spec:
            cls[:] = 0
        inst = np.zeros((n, n), dtype=np.int32)
        particles = []
        sel = (w.pid != 0) & (cls == 2)
        if sel.any():
            flat = np.nonzero(sel.ravel())[0]                # raster order: particles are numbered as they appear
            pids, first = np.unique(w.pid.ravel()[flat], return_index=True)
            order = np.argsort(first)
            number = {int(pids[k]): i + 1 for i, k in enumerate(order)}
            inst.ravel()[flat] = [number[int(p)] for p in w.pid.ravel()[flat]]
            pcx, pcy, pd = (a.ravel() for a in w.part)
            for k in order:
                q = flat[first[k]]
                particles.append({"id": number[int(pids[k])], "x_nm": float(pcx[q]), "y_nm": float(pcy[q]), "d_nm": float(pd[q])})

        def b64(a):
            return base64.b64encode(a.tobytes()).decode("ascii")
        return {"n": n, "px_nm": px, "kind": kind, "classes": ["vacuum_or_hole", "film", "particle", "particle_cluster", "grid"],
                "cls": b64(cls), "inst": b64(inst), "particles": particles, "individual": px < 5, "sample": col.SAMPLE.name,
                "S": col.get()}

    def twin_optics(self):
        """The optical conditions the server-side simulations need (the page's twinOptics)."""
        col, spec = self.col, self.spec
        S, SAMPLE = col.S, col.SAMPLE
        m, th, F, VO, PJ = col.model(), spec.crystal_tilt(), SAMPLE.film, col.view_origin(), col.proj_params()
        stem, st = self.stem, S.stem
        sp, SC = stem.probe(m), stem.centre(m)

        def det(d):
            a, b = stem.det_angles(d)
            D, sd = col.STEM.dets[d], st.det.get(d)
            return {"name": D.get("display") or d, "inner_mrad": a, "outer_mrad": b,
                    "in": bool(sd and sd["in"]) and (not D.get("panther") or bool(st.panther)) and (d == "HAADF" or not self.on_screen())}
        beamR = max(m.Rill, 1)
        r, c = beamR, m.Cnm
        # the illuminated / selected area on the specimen: where imaging showed it (the image shift moves the picture
        # of the specimen under the beam in imaging, so diffraction takes the same specimen point)
        VA = col.view_origin(as_imaging=True)
        if S.sa["in"]:
            sr = col.SAS[S.sa.size].d / 2 / col.LENS.Mobj * 1000
            if sr < beamR:
                r, c = sr, O(x=m.saE.x * 10 / col.LENS.Mobj * 1000, y=m.saE.y * 10 / col.LENS.Mobj * 1000)
        return {
            "view_origin_nm": [VO.x, VO.y], "proj_rot_rad": PJ.rot, "proj_k3": PJ.k3, "proj_ks": PJ.ks,
            "stage_deg": [S.stage.a or 0, S.stage.b or 0], "spec_in": bool(S.spec), "lm": bool(m.lm),
            "stem_centre_nm": [SC.x, SC.y], "sel_area": {"r_nm": r, "x_nm": VA.x + c.x, "y_nm": VA.y + c.y},
            "ht_kv": S.ht or 200, "lam_nm": m.lam, "df_nm": m.dfEff, "Cs_nm": col.CS, "C5_nm": col.C5,
            "probe_Cs_nm": col.PCS if col.PCS is not None else col.CS, "probe_C5_nm": col.PC5 if col.PC5 is not None else col.C5,
            "A1_nm": hyp(m.ast), "phiA1": math.atan2(m.ast.y, m.ast.x) / 2, "A2_nm": hyp(m.a2) if m.a2 else 0,
            "phiA2": math.atan2(m.a2.y, m.a2.x) / 3 if m.a2 else 0, "tau_mrad": [m.tau.x, m.tau.y], "illum_rad": m.illum,
            "delta_nm": m.delta, "obj_in": bool(S.obj["in"] and not m.lm), "obj_r_mrad": m.objR,
            "obj_off_mrad": [m.objE.x, m.objE.y], "tilt_rad": [th.x, th.y],
            "orient_rad": (F.get("orientation_deg") or 0) * math.pi / 180 - th.rot, "field_nm": 2 * col.MAGS[S.mag].R,
            "mag": col.MAGS[S.mag].label,
            "thickness_nm": float(spec.film_thickness(VO.x, VO.y)) if F.type == "crystal" else F.thickness_nm,
            "mode": S.mode, "sample": SAMPLE.name,
            "stem": {"on": bool(st.on), "alpha_mrad": sp.alpha, "df_nm": sp.df, "A1_nm": sp.A1, "phiA": sp.phiA,
                     "src_nm": sp.src, "I_nA": sp.I, "fov_nm": col.stem_fov(), "rot_deg": st.rot,
                     "dets": [det(d) for d in DET_ORDER]},
        }
