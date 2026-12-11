"""STEM of the twin in Python: nanoprobe, scan, detectors (BF, DF2, DF4, HAADF, Panther BF-S / DF-S), Ronchigram, EDS.

A port of the page's sections "STEM: nanoprobe, scan, detectors", "materials", "probe", "crystal films: dynamical Bragg
beams", "detector context", "one tile of scan positions", "the scan", "fluorescent screen / camera in STEM" and
"Super-X EDS" (web/tem-alignment-twin.html), with the page's names. Image formation (Kirkland ch. 3, 5):

 * probe psi(k) = A(k) exp(-i chi(k)), A = C2 aperture (semi-angle alpha), chi = defocus + Cs + two-fold astigmatism
   (condenser stigmator) + coma (beam tilt off the coma-free axis, C2 aperture off-centre); source size and focal
   spread blur the probe intensity.
 * every detector channel integrates the far-field intensity over its own region: the unscattered bright-field disc
   (deflected by the specimen's phase gradient -> DPC), elastic scattering with a screened-Rutherford distribution per
   material, Bragg rings of the particles and dynamical Bragg beams of crystal films, convolved with the probe.
 * at atomic resolution the ADF signal follows the projected lattice potential and the bright-field-type detectors
   get the coherent weak-phase transfer function of their own region.

The page computes scan position by scan position; here whole tiles are computed with numpy and give the same numbers.
What the page only draws (the noisy live scan lines, DPC colour wheel, thumbnails, spectrum plot) is not here: the
server draws the counting noise of an acquisition itself from the expected signals this module returns.
"""

import json
import math
import re

import numpy as np

from .jsmath import O, clamp, hyp, sub, plain, js_round
from . import core as _core
from .core import DET_ORDER, COMPOSITES, seg_names, lambda_nm


def _screen():
    global N
    N = _core.N


_screen()
_core.SCREEN_HOOKS.append(_screen)
from .specimen import MS_PX, hash_np, vnoise_np

_n = 360
_k = np.arange(_n)
_r = np.sqrt((_k + 0.5) / _n)
_ga = math.pi * (3 - math.sqrt(5))
DISC_X, DISC_Y = _r * np.cos(_k * _ga), _r * np.sin(_k * _ga)      # points filling the unit disc evenly (sunflower)

# ---------------- materials: Z, atom densities (EDS), elastic scattering ----------------
ZNUM = {"C": 6, "N": 7, "O": 8, "Na": 11, "Mg": 12, "Al": 13, "Si": 14, "S": 16, "Cl": 17, "Ti": 22, "Fe": 26, "Ni": 28,
        "Cu": 29, "Ga": 31, "Ge": 32, "As": 33, "Zr": 40, "Mo": 42, "Pd": 46, "Ag": 47, "Ce": 58, "W": 74, "Pt": 78, "Au": 79}
MATDB = {        # atoms per nm³ of each element
    "carbon": {"C": 95}, "Au": {"Au": 59.0}, "Ag": {"Ag": 58.6}, "Pt": {"Pt": 66.2}, "Pd": {"Pd": 68.0}, "Cu": {"Cu": 84.9},
    "Ni": {"Ni": 91.4}, "Al": {"Al": 60.3}, "Fe": {"Fe": 84.9}, "W": {"W": 63.2}, "Si": {"Si": 50.0}, "Ge": {"Ge": 44.2},
    "MgO": {"Mg": 53.6, "O": 53.6}, "NaCl": {"Na": 22.4, "Cl": 22.4}, "CeO2": {"Ce": 25.2, "O": 50.4},
    "ZrO2": {"Zr": 30.0, "O": 60.0}, "SiO2": {"Si": 22.0, "O": 44.0}, "MoS2": {"Mo": 19.5, "S": 39.0},
    "GaAs": {"Ga": 22.1, "As": 22.1}, "TiO2": {"Ti": 31.9, "O": 63.8}, "SrTiO3": {"Ti": 16.8, "O": 50.4},
}

# ---------------- Super-X EDS ----------------
# lines: [energy keV, zeta = sigma * omega * (Omega/4 pi) * efficiency (nm² per atom, per electron)], Super-X ~0.9 sr
EDS_LINES = {
    "C": [[0.277, 2.8e-11]], "N": [[0.392, 4.5e-11]], "O": [[0.525, 6.7e-11]], "Na": [[1.041, 1.2e-10]], "Mg": [[1.254, 1.5e-10]],
    "Al": [[1.487, 1.8e-10]], "Si": [[1.740, 2.0e-10], [1.836, 1.0e-11]], "S": [[2.307, 2.1e-10], [2.464, 1.5e-11]],
    "Cl": [[2.622, 2.1e-10], [2.816, 1.5e-11]], "Ti": [[4.511, 1.9e-10], [4.932, 2.5e-11], [0.452, 3.0e-11]],
    "Fe": [[6.404, 1.8e-10], [7.058, 2.5e-11], [0.705, 4.0e-11]], "Ni": [[7.478, 1.7e-10], [8.265, 2.4e-11], [0.851, 4.5e-11]],
    "Cu": [[8.048, 1.7e-10], [8.905, 2.3e-11], [0.930, 5.0e-11]], "Ga": [[9.252, 1.6e-10], [10.26, 2.2e-11], [1.098, 5.5e-11]],
    "Ge": [[9.886, 1.6e-10], [10.98, 2.2e-11], [1.188, 6.0e-11]], "As": [[10.54, 1.6e-10], [11.73, 2.2e-11], [1.282, 6.0e-11]],
    "Zr": [[2.042, 2.2e-10], [15.775, 9.0e-11], [17.67, 1.5e-11]], "Mo": [[2.293, 2.3e-10], [17.479, 8.0e-11], [19.61, 1.4e-11]],
    "Pd": [[2.838, 2.4e-10], [21.18, 6.0e-11]], "Ag": [[2.984, 2.4e-10], [3.151, 6.0e-11], [22.16, 5.5e-11]],
    "Ce": [[4.840, 2.4e-10], [5.262, 1.2e-10], [0.883, 5.0e-11]], "W": [[1.775, 4.0e-10], [8.398, 3.2e-10], [9.672, 1.8e-10]],
    "Pt": [[2.048, 4.1e-10], [9.442, 3.4e-10], [11.07, 1.9e-10]],
    "Au": [[2.123, 4.1e-10], [2.205, 4.0e-11], [9.713, 3.6e-10], [11.442, 2.0e-10], [13.38, 3.5e-11]],
}
EDS_KB = 6e-18                    # Kramers continuum: counts per eV per electron per (atom/nm²) per Z x (E0-E)/E


def eds_fwhm(eV):
    return math.sqrt(69 * 69 + 2.355 * 2.355 * 0.115 * 3.64 * eV)       # eV (136 eV at Mn Ka)


def eds_eff(keV):
    keV = np.asarray(keV, dtype=np.float64)
    return (1 - np.exp(-np.power(keV / 0.18, 3))) * (1 - np.exp(-np.power(18 / keV, 2.7)))


def to_precision(v, p):
    """JavaScript toPrecision, for texts and cache keys."""
    if v == 0:
        return "0" if p == 1 else "0." + "0" * (p - 1)
    e = math.floor(math.log10(abs(v)))
    r = round(v / 10 ** e, p - 1)
    if abs(r) >= 10:
        r, e = r / 10, e + 1
    if e < -6 or e >= p:
        return f"{r:.{p - 1}f}e{'+' if e >= 0 else '-'}{abs(e)}"
    return f"{v:.{max(0, p - 1 - e)}f}"


def wrap_pi(a):
    return np.mod(a + math.pi, 2 * math.pi) - math.pi


def seg_regions(dets, d, seg=None):
    """Regions of a detector segment: [{r1, r2 (mm), a: centre azimuth (rad) or None for the full ring, h: half span}]."""
    D = dets.get(d)
    if not D:
        raise ValueError(f"no scanning detector {d}")
    if not seg or seg in ("Single", "All"):
        return [O(r1=r[0], r2=r[1], a=None) for r in D.rings]
    if seg in ("InnerRing", "OuterRing"):
        if len(D.rings) < 2:
            raise ValueError(f"{d} has no {seg}")
        r = D.rings[0 if seg == "InnerRing" else 1]
        return [O(r1=r[0], r2=r[1], a=None)]
    ring, mt = 0, re.fullmatch(r"Segment(\d)", seg)
    if mt:
        k = int(mt.group(1))
    else:
        mt = re.fullmatch(r"(Inner|Outer)(\d)", seg)
        if not mt or len(D.rings) < 2:
            raise ValueError(f"{d} has no segment {seg}")
        ring, k = (1 if mt.group(1) == "Outer" else 0), int(mt.group(2))
    if k < 1 or k > D.nseg:
        raise ValueError(f"{d} has no segment {seg}")
    r = D.rings[ring]
    return [O(r1=r[0], r2=r[1], a=(k - 1) * 2 * math.pi / D.nseg, h=math.pi / D.nseg)]


def rutherford(b1, b2, t0):
    t2 = t0 * t0
    return t2 * (1 / (b1 * b1 + t2) - (1 / (b2 * b2 + t2) if math.isfinite(b2) else 0))


def band_frac(b1, b2, th, a):
    return clamp((min(b2, th + a) - max(b1, th - a)) / (2 * a), 0, 1)


def mat_elements(o):
    if not o:
        return {}
    if o.get("elements"):
        return dict(o["elements"])
    nm = str(o.get("name") or "")
    if re.search(r"carbon|graphene|graphite", nm, re.I):
        return MATDB["carbon"]
    for k in sorted((k for k in MATDB if k != "carbon"), key=lambda k: -len(k)):
        if re.search("(^|[^A-Za-z])" + re.sub(r"[()]", "", k) + "([^a-z]|$)", nm):
            return MATDB[k]
    if o.get("Z"):
        return {next((e for e, z in ZNUM.items() if z == o["Z"]), "C"): 60}
    return MATDB["carbon"]


def mat_z(el):
    a = b = 0
    for e, n in el.items():
        z = ZNUM.get(e) or 6
        a += n * z * z
        b += n * z
    return a / b if b else 6


def pct_f(a, p):
    """The page's percentile of a (sub-sampled) array."""
    a = np.asarray(a).ravel()
    s = np.sort(a[::max(1, a.size // 40000)])
    return float(s[min(s.size - 1, math.floor(p * s.size))])


def _kk(n, d):
    i = np.arange(n)
    return np.where(i < n / 2, i, i - n) * d


class Stem:
    """STEM of one Column: probe, detector signals of a scan, the pattern on the screen, EDS."""

    PAGE_TILES = False          # True: the page's fixed tile overlap of 16 (engine_check/golden_check.py compares with the page)

    def __init__(self, col, spec, on_screen):
        self.col, self.spec, self.on_screen = col, spec, on_screen
        self.probe_cache = {}                 # the page's probeCache: probe transfer functions, oldest out after 24
        self.SL = col.SL                      # live scan: expected signals of the field on show
        self.SP = O(key="", I=None)           # the pattern on the screen

    # ------------------------------------------------------------------ detectors
    def seg_regions(self, d, seg=None):
        return seg_regions(self.col.STEM.dets, d, seg)

    def chan_regions(self, ch):
        """Channel = "HAADF" (enabled segments summed) or "DF4/Segment1"."""
        d, _, seg = ch.partition("/")
        if seg:
            return self.seg_regions(d, seg)
        det, all_ = self.col.S.stem.det.get(d), seg_names(d)
        segs = det.segs if det and det.get("segs") is not None else all_
        if len(segs) == len(all_):
            return self.seg_regions(d, "All")
        return [g for s in segs for g in self.seg_regions(d, s)]

    def reg_angles(self, d, rg, cl=None):
        """Collection angles (mrad) of a region at the current camera length."""
        cl = self.col.cl_mm() if cl is None else cl
        D, b1, b2 = self.col.STEM.dets[d], rg.r1 / cl * 1000, rg.r2 / cl * 1000
        return [b1, min(b2, D.maxMrad) if D.get("maxMrad") else b2]

    def det_angles(self, d, cl=None):
        a = [self.reg_angles(d, O(r1=r[0], r2=r[1]), cl) for r in self.col.STEM.dets[d].rings]
        return [a[0][0], a[-1][1]]

    def in_regs(self, regs, d, x, y, cl):
        """Detector-plane points (mrad, arrays) inside the channel?"""
        D, rho = self.col.STEM.dets[d], np.hypot(x, y)
        r = rho * cl / 1000
        hit = np.zeros(np.shape(r), dtype=bool)
        az = None
        for g in regs:
            ring = (r >= g.r1) & (r < g.r2)
            if g.a is not None:
                if az is None:
                    az = np.arctan2(y, x)
                ring &= np.abs(wrap_pi(az - g.a)) <= g.h
            hit |= ring
        if D.get("maxMrad"):
            hit &= ~(rho > D.maxMrad)
        return hit

    def disc_frac(self, regs, d, cx, cy, a, cl, step=1):
        """Fraction of a uniform disc (centre cx, cy, radius a; mrad) on the channel; cx, cy may be arrays."""
        cx, cy = np.asarray(cx, dtype=np.float64), np.asarray(cy, dtype=np.float64)
        px, py = DISC_X[::step], DISC_Y[::step]
        hit = self.in_regs(regs, d, cx[..., None] + a * px, cy[..., None] + a * py, cl)
        return hit.sum(axis=-1) / px.size

    def det_go(self, ch):
        """Analog detector gain / offset of a channel ("DF4/Segment1" may carry its own)."""
        d, _, sg = ch.partition("/")
        D = self.col.S.stem.det[d]
        o = (sg and D.get("sg") and D.sg.get(sg)) or {}
        gain, offset = o.get("gain"), o.get("offset")
        return {"gain": D.gain if gain is None else gain, "offset": D.offset if offset is None else offset}

    def stem_usable(self, d):
        col = self.col
        D = col.S.stem.det.get(d)
        return bool(D and D["in"] and col.det_fitted(d) and (not col.STEM.dets[d].get("panther") or col.S.stem.panther))

    def dpc_names(self):
        src = self.col.S.stem.dpc.src
        return ["Inner1", "Inner2", "Inner3", "Inner4"] if src == "DF-S" else seg_names(src)

    def live_chans(self):
        st = self.col.S.stem
        ch = [d for d in DET_ORDER if self.stem_usable(d)]
        if st.live in COMPOSITES and self.stem_usable(st.dpc.src):
            ch += [st.dpc.src + "/" + sg for sg in self.dpc_names()]
        return ch

    def detectors(self):
        st, dets = self.col.S.stem, self.col.STEM.dets
        return [{"name": d, "display": dets[d].display, "inserted": st.det[d]["in"], "segments": seg_names(d),
                 "angles_mrad": self.det_angles(d), "gain": st.det[d].gain, "offset": st.det[d].offset} for d in DET_ORDER]

    # ------------------------------------------------------------------ materials
    def materials(self, lam):
        SAMPLE = self.col.SAMPLE

        def one(o, absorb):
            if not o:
                return None
            el = mat_elements(o)
            Z = o.get("Z_eff") or mat_z(el)
            t0 = 1000 * lam * math.cbrt(Z) / (2 * math.pi * 0.0529)
            return O(el=el, Z=Z, t0=t0, mu=absorb * (100 + t0 * t0) / (t0 * t0))   # total elastic 1/mfp
        F, P = SAMPLE.film, SAMPLE.particles
        return O(F=None if F.type == "none" else one(F, F.absorb_per_nm), P=one(P, P.absorb_per_nm) if P else None)

    # ------------------------------------------------------------------ probe
    def probe_cs(self):
        return self.col.PCS if self.col.PCS is not None else self.col.CS

    def probe_c5(self):
        return self.col.PC5 if self.col.PC5 is not None else self.col.C5

    def probe(self, m=None):
        col = self.col
        S, H, ST = col.S, col.H, col.STEM
        m = m or col.model()
        apD = col.C2S[S.c2.size].d if S.c2["in"] else col.C2NONE.d
        ce = sub(S.c2stig, H.cs)
        apE = sub(S.c2, col.ap_centre("c2")) if S.c2["in"] else O(x=0, y=0)
        beam = S.ht and S.beam and S.valves and not S.stem.blank
        return O(lam=m.lam, alpha=ST.alphaPerUm * apD, A1=ST.astig * hyp(ce), phiA=math.atan2(ce.y, ce.x) / 2,
                 df=m.dfEff + ST.kI * (S.bright - col.XO), apOff=O(x=apE.x * ST.apWalk, y=apE.y * ST.apWalk),
                 tilt=O(x=m.tau.x, y=m.tau.y), src=ST.src9 * math.pow(1 / 0.7, 9 - S.spot), I=m.Ibeam if beam else 0,
                 delta=m.delta, halo=not S.c2["in"])

    def probe_k(self, P, n, px, rot, dfOff=0):
        """Probe wave in k-space on an n x n grid (pixel px, nm), in the scan frame rotated by rot; sum |psi|² = 1."""
        lam = P.lam
        l3, pCs, pC5 = lam * lam * lam, self.probe_cs(), self.probe_c5()
        # k is measured from the optical (coma-free) axis; the illumination cone (C2 aperture image) is centred on
        # aperture offset + beam tilt, so an off-axis cone samples chi off-centre (coma, image shift)
        ka = P.alpha * 1e-3 / lam
        kox, koy = (P.apOff.x + P.tilt.x) * 1e-3 / lam, (P.apOff.y + P.tilt.y) * 1e-3 / lam
        c, s = math.cos(rot), math.sin(rot)
        kk = _kk(n, 1 / (n * px))
        kx0, ky0 = kk[None, :], -kk[:, None]
        kx, ky = kx0 * c - ky0 * s, kx0 * s + ky0 * c                # specimen frame
        inside = ~((kx - kox) ** 2 + (ky - koy) ** 2 > ka * ka)
        q2 = kx * kx + ky * ky
        d = P.df + dfOff + P.A1 * np.cos(2 * (np.arctan2(ky, kx) - P.phiA))
        chi = math.pi * lam * d * q2 + 0.5 * math.pi * pCs * l3 * q2 * q2 + (math.pi / 3) * pC5 * l3 * lam * lam * q2 * q2 * q2
        tot = int(inside.sum())
        f = 1 / math.sqrt(tot) if tot else 0
        return np.where(inside, (np.cos(chi) - 1j * np.sin(chi)) * f, 0), tot

    def _cache(self, key, out):
        self.probe_cache[key] = out
        if len(self.probe_cache) > 24:
            self.probe_cache.pop(next(iter(self.probe_cache)))
        return out

    def _probe_key(self, P):
        return (P.alpha, f"{P.df:.2f}", f"{P.A1:.2f}", f"{P.phiA:.3f}", f"{P.apOff.x:.3f}", f"{P.apOff.y:.3f}",
                f"{P.tilt.x:.3f}", f"{P.tilt.y:.3f}")

    def probe_otf(self, P, n, px, rot):
        """Probe intensity transfer (FFT of |P(r)|², incl. focal spread and source size) on the n x n grid."""
        key = ("otf", n, to_precision(px, 6), f"{rot:.4f}") + self._probe_key(P) + (f"{P.src:.4f}", P.lam)
        if key in self.probe_cache:
            return self.probe_cache[key]
        lam = P.lam
        ka, dk = P.alpha * 1e-3 / lam, 1 / (n * px)
        wave = ka < 0.5 * n * dk * 0.9
        I = np.zeros((n, n))
        if wave:                                            # aperture resolved on this grid: wave-optical probe
            for w, o in ((0.25, -P.delta), (0.5, 0), (0.25, P.delta)):
                pk = np.fft.ifft2(self.probe_k(P, n, px, rot, o)[0])
                a2 = pk.real ** 2 + pk.imag ** 2
                I += w * a2 / (float(a2.sum()) or 1)
        else:                                               # geometric probe: defocused disc (astigmatic ellipse) + blur
            a = P.alpha * 1e-3
            rA, rB, c, s = abs(P.df + P.A1) * a, abs(P.df - P.A1) * a, math.cos(rot), math.sin(rot)
            ca, sa = math.cos(P.phiA), math.sin(P.phiA)
            shx, shy = (P.apOff.x + P.tilt.x) * 1e-3 * P.df, (P.apOff.y + P.tilt.y) * 1e-3 * P.df
            pp = _kk(n, px)
            x0, y0 = pp[None, :], -pp[:, None]
            x, y = x0 * c - y0 * s - shx, x0 * s + y0 * c - shy
            u, v = x * ca + y * sa, -x * sa + y * ca
            I = ((u * u) / max(rA * rA, 1e-9) + (v * v) / max(rB * rB, 1e-9) <= 1).astype(np.float64)
            t = float(I.sum())
            if not t:
                I[0, 0], t = 1, 1
            I /= t
        F = np.fft.fft2(I)
        sig = math.hypot(P.src, 0.5 * lam / (P.alpha * 1e-3) * (0 if wave else 1))   # source (+ diffraction if geometric)
        q = _kk(n, dk)
        F = F * np.exp(-2 * math.pi * math.pi * sig * sig * (q[None, :] ** 2 + q[:, None] ** 2))
        return self._cache(key, O(F=F, wave=wave))

    def probe_info(self, P=None):
        """Probe size estimate (FWHM, nm) and current, for the readouts."""
        P = P or self.probe()
        lam, a = P.lam, P.alpha * 1e-3
        geo, dif = 2 * a * math.hypot(abs(P.df) + 0, P.A1), 0.61 * lam / a
        cs, src = abs(0.5 * self.probe_cs() * a * a * a + self.probe_c5() * math.pow(a, 5) / 6), 2.355 * P.src
        fwhm = math.sqrt(geo * geo + dif * dif + cs * cs + src * src)
        if fwhm < 3:                                        # numerical FWHM on a fine grid when the probe is small
            n, px = 128, max(0.006, fwhm / 14)
            pk = np.fft.ifft2(self.probe_k(P, n, px, 0)[0])
            I = pk.real ** 2 + pk.imag ** 2
            cnt = int((I >= I.max() / 2).sum())
            fwhm = math.hypot(2 * math.sqrt(cnt / math.pi) * px, src)
        return {"fwhm_nm": fwhm, "alpha_mrad": P.alpha, "current_pA": P.I * 1000, "defocus_nm": P.df, "astig_nm": P.A1}

    # ------------------------------------------------------------------ crystal films: dynamical Bragg beams vs thickness
    def bragg_table(self, tmax):
        T = min(800, max(20, math.ceil(tmax / 20) * 20 + 20))
        return self.spec.multislice(128, 0.025, T, dz=1, maxSlices=1000, rec=2)

    # ------------------------------------------------------------------ detector context
    def context(self, chans, rot):
        """Everything that does not depend on the scan position."""
        col = self.col
        m = col.model()
        P, cl, rho, lam = self.probe(m), col.cl_mm(), col.cl_rot(col.S.stem.cl) * math.pi / 180, m.lam
        cr, sr = math.cos(rho), math.sin(rho)

        def toDet(x, y):
            return x * cr - y * sr, x * sr + y * cr
        delta = O(x=m.projE.x * 40, y=m.projE.y * 40)       # diffraction alignment: pattern centre on the detectors (mrad)
        ax, ay = toDet(P.apOff.x + P.tilt.x, P.apOff.y + P.tilt.y)
        c0 = O(x=delta.x + ax, y=delta.y + ay)
        mats = self.materials(lam)
        ringTh, ringI = [lam / d * 1000 for d in col.D_AU], list(col.I_AU)
        ringS = sum(ringI) or 1
        screenIn = self.on_screen()
        G, W = 17, max(0.25 * P.alpha, 1.5)
        g = np.arange(G) / (G - 1) * 2 - 1
        C = []
        for ch in chans:
            d = ch.split("/")[0]
            D, regs = col.STEM.dets[d], self.chan_regions(ch)
            blocked = (not D.get("upper")) and screenIn     # BF/DF detectors sit below the fluorescent screen
            ang = [self.reg_angles(d, rg, cl) for rg in regs]

            def sec(rg):
                return 1 if rg.a is None else rg.h / math.pi

            def w(mt):
                return sum(rutherford(ang[k][0], ang[k][1], mt.t0) * sec(rg) for k, rg in enumerate(regs)) if mt else 0
            wP = w(mats.P)
            if mats.P:                                      # 30 % of the particle scattering in its Debye rings
                rb = sum(sec(rg) * sum(ringI[r] / ringS * band_frac(ang[k][0], ang[k][1], th, P.alpha) for r, th in enumerate(ringTh))
                         for k, rg in enumerate(regs))
                wP = 0.7 * wP + 0.3 * rb
            # bright-field disc on this channel vs the disc centre (lookup table around c0)
            lut = self.disc_frac(regs, d, c0.x + g[None, :] * W, c0.y + g[:, None] * W, P.alpha, cl, 1).astype(np.float32)
            C.append(O(ch=ch, d=d, regs=regs, ang=ang, blocked=blocked, wF=w(mats.F), wP=wP, lut=lut, G=G, W=W,
                       adf=all(a[0] >= P.alpha for a in ang)))
        return O(m=m, P=P, cl=cl, rho=rho, rot=rot, toDet=toDet, delta=delta, c0=c0, mats=mats, chans=C, lam=lam)

    @staticmethod
    def lut_at(c, x, y, c0):
        G = c.G
        fx = np.clip(((x - c0.x) / c.W + 1) / 2 * (G - 1), 0, G - 1.0001)
        fy = np.clip(((y - c0.y) / c.W + 1) / 2 * (G - 1), 0, G - 1.0001)
        i, j = fx.astype(np.int64), fy.astype(np.int64)
        ax, ay, L = fx - i, fy - j, c.lut.astype(np.float64)
        return (L[j, i] * (1 - ax) + L[j, i + 1] * ax) * (1 - ay) + (L[j + 1, i] * (1 - ax) + L[j + 1, i + 1] * ax) * ay

    def coherent_t(self, ctx, c, n, px):
        """Coherent (weak-phase) transfer function of one channel on the n x n grid: T = i (C1(Q) - conj(C1(-Q)))."""
        P = ctx.P
        key = ("T", c.ch, n, to_precision(px, 6), f"{ctx.rot:.4f}") + self._probe_key(P) + (
            ctx.cl, f"{ctx.delta.x:.3f}", f"{ctx.delta.y:.3f}", json.dumps(plain(c.regs)), f"{P.src:.4f}")
        if key in self.probe_cache:
            return self.probe_cache[key]
        pk, _ = self.probe_k(P, n, px, ctx.rot)
        dk, lam, cR, sR = 1 / (n * px), ctx.lam, math.cos(ctx.rot), math.sin(ctx.rot)
        kk = _kk(n, dk)
        kx0, ky0 = kk[None, :], -kk[:, None]
        ddx, ddy = ctx.toDet((kx0 * cR - ky0 * sR) * lam * 1000, (kx0 * sR + ky0 * cR) * lam * 1000)
        on = (pk != 0) & self.in_regs(c.regs, c.d, ctx.delta.x + ddx, ctx.delta.y + ddy, ctx.cl)
        A = np.fft.ifft2(np.where(on, np.conj(pk), 0)) * (n * n)        # â(r) = sum a(k) e^{+2 pi i k r}
        B = np.fft.fft2(pk)                                             # b̌(r) = sum b(k) e^{-2 pi i k r}
        C1 = np.fft.fft2(A * B) / (n * n)
        Cm = np.roll(C1[::-1, ::-1], 1, axis=(0, 1))                    # C1(-Q)
        env = np.exp(-2 * math.pi * math.pi * P.src * P.src * (kk[None, :] ** 2 + kk[:, None] ** 2))
        dr, di = C1.real - Cm.real, C1.imag + Cm.imag
        return self._cache(key, (-di + 1j * dr) * env)

    # ------------------------------------------------------------------ one tile of scan positions
    def tile(self, ctx, ox, oy, n, px):
        """Expected fraction of the probe current on each channel for n x n scan positions around (ox, oy)."""
        col, spec = self.col, self.spec
        S, SAMPLE = col.S, col.SAMPLE
        rot = ctx.rot
        c, s = math.cos(rot), math.sin(rot)
        tkF, tkP = np.zeros((n, n), dtype=np.float32), np.zeros((n, n), dtype=np.float32)
        opq, ph, lat = np.zeros((n, n), dtype=bool), np.zeros((n, n)), np.zeros((n, n), dtype=np.float32)
        anyLat = False
        idx = np.arange(n)
        if S.spec:
            if not px > 40:
                x, y = ((idx - n / 2 + 0.5) * px)[None, :], (-(idx - n / 2 + 0.5) * px)[:, None]
                w = spec.world(ox + x * c - y * s, oy + x * s + y * c, px, lattice=True)
                tkF, tkP, opq, ph = w.tkF.astype(np.float32), w.tkP.astype(np.float32), w.opq.copy(), w.ph.astype(np.float64)
                lat, anyLat = w.lat.astype(np.float32), bool(np.any(w.lat != 0))
            else:                                           # coarse pixels: 2 x 2 samples each
                f, p, o = np.zeros((n, n)), np.zeros((n, n)), np.zeros((n, n))
                for b in range(2):
                    for a in range(2):
                        x, y = ((idx - n / 2 + 0.25 + 0.5 * a) * px)[None, :], (-(idx - n / 2 + 0.25 + 0.5 * b) * px)[:, None]
                        w = spec.world(ox + x * c - y * s, oy + x * s + y * c, px, lattice=True)
                        f, p, o = f + w.tkF, p + w.tkP, o + w.opq
                tkF, tkP, opq = (f / 4).astype(np.float32), (p / 4).astype(np.float32), o >= 2
        maxF = float(tkF.max()) if S.spec else 0
        tkF64, tkP64 = tkF.astype(np.float64), tkP.astype(np.float64)
        mF, mP = ctx.mats.F, ctx.mats.P
        crys = S.spec and SAMPLE.film.type == "crystal" and mF
        bt = self.bragg_table(maxF) if crys else None
        dk, qc = 1 / (n * px), 0.5 * ctx.P.alpha * 1e-3 / ctx.lam
        kk = _kk(n, dk)
        k2 = kk[None, :] ** 2 + kk[:, None] ** 2
        # centre-of-mass deflection of the bright-field disc from the low-passed phase gradient
        needCoM = any(not cc.blocked and (any(g.a is not None for g in cc.regs) or not cc.adf) for cc in ctx.chans)
        comX = comY = None
        if needCoM and S.spec:
            Fp = np.fft.fft2(ph - ph.sum() / (n * n)) * np.exp(-k2 / (2 * qc * qc))
            gx = np.fft.ifft2(2j * math.pi * kk[None, :] * Fp).real              # d/dx -> 2 pi i qx
            gy = np.fft.ifft2(2j * math.pi * (-kk[:, None]) * Fp).real
            k, cr, sr = 1000 * ctx.lam / (2 * math.pi), math.cos(ctx.rho + rot), math.sin(ctx.rho + rot)
            gx, gy = gx * k, gy * k
            comX, comY = (gx * cr - gy * sr).astype(np.float32), (gx * sr + gy * cr).astype(np.float32)   # mrad, detector frame
        # atomic-resolution ADF: incoherent object ~ (projected lattice potential)^1.5
        OB = None
        if anyLat:
            has = lat != 0
            OB = np.ones((n, n), dtype=np.float32)
            if has.any():
                lo = float(lat[has].min())
                OB[has] = np.power(lat[has].astype(np.float64) - lo + 1e-3, 1.5).astype(np.float32)
                OB[has] = (OB[has].astype(np.float64) * (int(has.sum()) / float(OB[has].sum(dtype=np.float64)))).astype(np.float32)
        # Bragg contributions of the crystal film per channel and recorded thickness
        btCh = None
        if bt:
            key = "btch|" + ",".join(cc.ch for cc in ctx.chans) + f"|{ctx.cl}|{ctx.P.alpha}|{ctx.delta.x:.3f}|{ctx.delta.y:.3f}"
            if bt.get("ch") is None or bt.get("chKey") != key:
                t0, kmax = mF.t0, 33
                bt.ch = []
                for cc in ctx.chans:
                    row = []
                    lostW = sum(rutherford(max(cc.ang[k][0], kmax), max(cc.ang[k][1], kmax), t0) * (1 if g.a is None else g.h / math.pi)
                                for k, g in enumerate(cc.regs)) / rutherford(kmax, math.inf, t0)
                    for sl in bt.rec:
                        v = 0
                        if sl["list"]:
                            sx, sy = np.array([sp["x"] for sp in sl["list"]]), np.array([sp["y"] for sp in sl["list"]])
                            ddx, ddy = ctx.toDet(sx, sy)
                            fr = self.disc_frac(cc.regs, cc.d, ctx.c0.x + ddx, ctx.c0.y + ddy, ctx.P.alpha, ctx.cl, 3)
                            for sp, f in zip(sl["list"], fr):
                                v += sp["I"] * float(f)
                        row.append(v + max(0, 1 - sl["tot"]) * lostW)
                    bt.ch.append(row)
                bt.chKey = key
            btCh = bt.ch
        E = {}
        phiHP = None
        if px <= 0.1 and S.spec:                            # high-passed phase for the coherent (lattice) transfer
            phiHP = np.fft.fft2(ph) * (1 - np.exp(-k2 / (2 * qc * qc)))
        otf = self.probe_otf(ctx.P, n, px, rot)
        a = ctx.P.alpha * 1e-3
        probeBig = math.hypot(2 * a * math.hypot(ctx.P.df, ctx.P.A1), 2.355 * ctx.P.src, 0.61 * ctx.lam / a) > 0.7 * px
        eP = np.exp(-mP.mu * tkP64) if mP else 1
        for ci, cc in enumerate(ctx.chans):
            if cc.blocked or not ctx.P.I:
                E[cc.ch] = np.zeros((n, n), dtype=np.float32)
                continue
            tab = btCh[ci] if btCh else None
            if tab:
                sl = np.clip(np.floor(tkF64 / bt.dz / bt.every + 0.5).astype(np.int64) - 1, 0, len(tab) - 1)
                uF, sF = np.array([r["u0"] for r in bt.rec])[sl], np.array(tab)[sl]
            elif mF:
                uF = np.exp(-mF.mu * tkF64)
                sF = (1 - uF) * cc.wF
            else:
                uF, sF = 1, 0
            u = uF * eP
            cx = ctx.c0.x + comX if comX is not None else np.full((n, n), ctx.c0.x)
            cy = ctx.c0.y + comY if comY is not None else np.full((n, n), ctx.c0.y)
            bf = u * self.lut_at(cc, cx, cy, ctx.c0)
            sc = sF * eP + ((1 - eP) * cc.wP if mP else 0)
            v = bf + sc * OB if OB is not None and cc.adf else bf + sc
            out = np.where(opq, 0, v).astype(np.float32)
            if probeBig:                                    # probe: correlate with |P|²
                out = np.maximum(0, np.fft.ifft2(np.fft.fft2(out) * np.conj(otf.F)).real).astype(np.float32)
            if phiHP is not None and not cc.adf:            # coherent bright-field / ABF / segment contrast
                r = np.fft.ifft2(phiHP * self.coherent_t(ctx, cc, n, px)).real
                uMean = float(np.where(opq, 0, np.exp(-mF.mu * tkF64) if mF else 1).sum()) / (n * n)
                out = np.maximum(0, out + uMean * r).astype(np.float32)
            E[cc.ch] = out
        return E

    def compute(self, n, fov, cx, cy, rot, chans):
        """Expected signals for a scan of n x n positions (field fov nm, centre cx, cy, rotation rot); tiles of 256."""
        ctx, px = self.context(chans, rot), fov / n
        if n <= 256:
            nt = max(16, 1 << math.ceil(math.log2(n)))
            E, o = self.tile(ctx, cx, cy, nt, px), (nt - n) >> 1
            return O(E={ch: np.ascontiguousarray(E[ch][o:o + n, o:o + n]) for ch in chans}, ctx=ctx, px=px)
        out = {ch: np.zeros((n, n), dtype=np.float32) for ch in chans}
        # Each tile is blurred by the probe with an FFT, which wraps around the tile's edges: the overlap that is cut
        # off has to hold the probe's tails, or the tiles show as squares of different brightness (a defocused probe
        # is tens of pixels wide). The page used a fixed overlap of 16 (hackathon app, 2026-12-06).
        a = ctx.P.alpha * 1e-3
        fw = math.hypot(2 * a * math.hypot(ctx.P.df, ctx.P.A1), 2.355 * ctx.P.src, 0.61 * ctx.lam / a)   # probe size (nm), as tile()
        OV = 16 if self.PAGE_TILES else min(448, max(16, math.ceil(1.5 * fw / px)))
        NT = 256 if OV <= 64 else 512 if OV <= 192 else 1024
        ST = NT - 2 * OV
        nb, c, s = math.ceil(n / ST), math.cos(rot), math.sin(rot)
        for tj in range(nb):
            for ti in range(nb):
                i0, j0 = ti * ST, tj * ST                    # output pixels i0..i0+ST-1
                xc, yc = (i0 + ST / 2 - n / 2) * px, -(j0 + ST / 2 - n / 2) * px     # tile centre from the field centre (nm)
                E = self.tile(ctx, cx + xc * c - yc * s, cy + xc * s + yc * c, NT, px)
                h, w = min(ST, n - j0), min(ST, n - i0)
                for ch in chans:
                    out[ch][j0:j0 + h, i0:i0 + w] = E[ch][OV:OV + h, OV:OV + w]
        return O(E=out, ctx=ctx, px=px)

    # ------------------------------------------------------------------ the scan: centre, presets
    def centre(self, m=None):
        col = self.col
        m = m or col.model()
        VO = col.view_origin()
        return O(x=VO.x + m.bsE.x * 2500, y=VO.y + m.bsE.y * 2500)

    def beam_position(self, m=None):
        """Where the parked probe sits (nm, specimen)."""
        st = self.col.S.stem
        c, f, r = self.centre(m), self.col.stem_fov(), st.rot * math.pi / 180
        x, y = (st.pos.x - 0.5) * f, -(st.pos.y - 0.5) * f
        return O(x=c.x + x * math.cos(r) - y * math.sin(r), y=c.y + x * math.sin(r) + y * math.cos(r))

    def acquire(self, preset, chans=None, region=None):
        """stemAcquire: the expected signals of an acquisition (the counting noise is added by whoever records it)."""
        col = self.col
        st = col.S.stem
        m, n = col.model(), int(preset["size"])
        nc, fov, rot = min(n, 2048), col.stem_fov(), st.rot * math.pi / 180
        chans = chans or [c for c in self.live_chans() if "/" not in c or st.live in COMPOSITES]
        c, f = self.centre(m), fov
        if region:                                          # reduced area: [x, y, w, h] as fractions of the field
            rx, ry, rw = region[0], region[1], region[2]
            x, y = (rx + rw / 2 - 0.5) * fov, -(ry + rw / 2 - 0.5) * fov
            c, f = O(x=c.x + x * math.cos(rot) - y * math.sin(rot), y=c.y + x * math.sin(rot) + y * math.cos(rot)), fov * rw
        r = self.compute(nc, f, c.x, c.y, rot, chans)
        return O(E=r.E, n=nc, nOut=n, P=r.ctx.P, fov=f, cl=r.ctx.cl, rot=st.rot, chans=chans,
                 angles={cc.ch: [min(a[0] for a in cc.ang), max(a[1] for a in cc.ang)] for cc in r.ctx.chans},
                 blocked={cc.ch: bool(cc.blocked) for cc in r.ctx.chans})

    # ------------------------------------------------------------------ the live scan: what a rendered frame changes
    def key(self, m, chans, pos=True):
        col = self.col
        S, st = col.S, col.S.stem
        c, px = self.centre(m), col.stem_fov() / N

        def q(v):
            return js_round(v / (px / 3)) if pos else 0
        return json.dumps(plain([S.spot, S.c2, S.c2stig, S.bright, S.dfc, S.stage.z, S.stage.a, S.stage.b, S.proj, S.btilt,
                                 S.gun, S.ht, S.spec, col.SAMPLE_VER, S.screen, st.mag, st.cl, st.rot, st.panther, chans,
                                 [",".join(st.det[d].segs) for d in DET_ORDER], q(c.x), q(c.y), S.obj["in"], col.seed, S.beam,
                                 S.valves, st.blank]))

    def live(self, t, m, on):
        """stemLive without the drawing: the expected signals of the scanned field, recomputed when the settings change
        (the field only moved: at most twice a second), and Auto contrast/brightness on the first frame after STEM on."""
        col, SL = self.col, self.SL
        st = col.S.stem
        p = st.presets.get(st.scan)
        scanning = bool(on and p and not st.blank)
        chans = self.live_chans()
        if not SL.E or ",".join(chans) != ",".join(SL.chans):
            SL.chans, SL.key = chans, ""
        if not scanning:
            return
        key, kNP = self.key(m, chans), self.key(m, chans, False)
        if key != SL.key and (kNP != SL.kNP or t - (SL.tc or 0) > 450):
            SL.kNP, SL.tc = kNP, t
            c = self.centre(m)
            ctx = self.context(chans, st.rot * math.pi / 180)
            SL.E, SL.P, SL.key = self.tile(ctx, c.x, c.y, N, col.stem_fov() / N), ctx.P, key
            if SL.autoPending:                              # first frame after STEM on / camera length / detector change
                SL.autoPending = False
                for ch in chans:
                    if "/" not in ch:
                        self.auto_cb(ch)
                if any(ch.startswith(st.dpc.src + "/") for ch in chans):
                    self.auto_cb("DPC")

    def auto_cb(self, which=None):
        """Velox Auto: gain and offset so that the image fills the 16-bit range (0.1 % -> 10 %, 99.9 % -> 85 %)."""
        col, SL = self.col, self.SL
        st = col.S.stem
        which = st.live if which is None else which
        ds = [st.dpc.src + "/" + self.dpc_names()[0]] if which in COMPOSITES else [which]
        for d in ds:
            # from the expected detector current of the last computed field (complete and noise-free)
            E = SL.E.get(d) if SL.E else None
            if E is None or not SL.P:
                continue
            D = st.det[d.split("/")[0]]
            cur = (E.astype(np.float64) * SL.P.I * 1000).astype(np.float32)
            lo, hi = pct_f(cur, 0.001), pct_f(cur, 0.999)   # pA
            if not hi > lo:
                continue
            G2 = 0.75 * 65535 / (hi - lo)
            off = (0.10 * 65535 - G2 * lo) / 32768 * 100 - 100
            if off < -100:                                  # large background: lower the gain instead
                off, G2 = -100, 0.85 * 65535 / max(hi, 1e-12)
            D.gain, D.offset = clamp(20 * math.log10(G2 / 10), 0, 80), clamp(off, -100, 100)
            col.log(f"STEM {d}: auto contrast/brightness · gain {D.gain:.1f} dB, offset {D.offset:.1f} %")
        col.sync()

    # ------------------------------------------------------------------ fluorescent screen / camera: Ronchigram, CBED
    def _world_px(self, wx, wy, px):
        """world() with one pixel size per point: tkF, tkP, opq, lat (points are grouped by the regime of their pixel)."""
        out = O(tkF=np.zeros(wx.shape), tkP=np.zeros(wx.shape), opq=np.zeros(wx.shape, dtype=bool), lat=np.zeros(wx.shape))
        if self.col.SAMPLE.server:
            regime = np.zeros(wx.shape, dtype=np.int8)
        else:
            regime = np.digitize(px, [0.12, MS_PX, 5]).astype(np.int8)
        for k in np.unique(regime):
            sel = regime == k
            w = self.spec.world(wx[sel], wy[sel], px[sel], lattice=True)
            out.tkF[sel], out.tkP[sel], out.opq[sel], out.lat[sel] = w.tkF, w.tkP, w.opq, w.lat
        return out

    def pattern(self, m):
        """stemPattern: what the probe leaves on the screen (N x N, nA per mrad²)."""
        col, spec, SP = self.col, self.spec, self.SP
        S, st, SAMPLE = col.S, col.S.stem, col.SAMPLE
        P, Th, cl, rho = self.probe(m), col.stem_screen_half(), col.cl_mm(), col.cl_rot(st.cl) * math.pi / 180
        pCs, pC5 = self.probe_cs(), self.probe_c5()
        scanning = bool(st.presets.get(st.scan))
        bp = self.centre(m) if scanning else self.beam_position(m)
        key = json.dumps(plain([P, Th, rho, scanning, js_round(bp.x * 20), js_round(bp.y * 20), S.spec, col.SAMPLE_VER,
                                st.det.HAADF["in"], S.stop, S.screen, m.projE, st.fov, col.stem_fov(), S.obj["in"], S.obj.x, S.obj.y]))
        if SP.key == key and SP.I is not None:
            return SP.I
        lam, a = m.lam, P.alpha
        mats, fd = self.materials(lam), P.I / (math.pi * a * a)
        delta, cr, sr = O(x=m.projE.x * 40, y=m.projE.y * 40), math.cos(-rho), math.sin(-rho)
        # materials under the probe (or over the scanned field while scanning)
        tF = tP = op = nS = 0
        fov = col.stem_fov()
        spread = fov * 0.4 if scanning else 0
        if S.spec:
            for b in range(-2, 3):
                for c in range(-2, 3):
                    if not scanning and (b or c):
                        continue
                    w = spec.world(np.array([bp.x + c * spread / 2]), np.array([bp.y + b * spread / 2]), max(1, spread / 4))
                    tF, tP, op, nS = tF + float(w.tkF[0]), tP + float(w.tkP[0]), op + (1 if w.opq[0] else 0), nS + 1
        if nS:
            tF, tP, op = tF / nS, tP / nS, op / nS
        mF, mP = mats.F, mats.P
        crys = bool(S.spec and SAMPLE.film.type == "crystal" and mF and op < 0.5)
        sl = None
        if crys:
            bt = self.bragg_table(tF)
            sl = bt.rec[int(clamp(js_round(tF / bt.dz / bt.every) - 1, 0, len(bt.rec) - 1))]
        eF = sl["u0"] if crys else (math.exp(-mF.mu * tF) if mF else 1)
        eP = math.exp(-mP.mu * tP) if mP else 1
        u = (1 - op) * eF * eP
        scF = (1 - op) * (0 if crys else (1 - math.exp(-mF.mu * tF) if mF else 0)) * eP
        scP = (1 - op) * (1 - eP if mP else 0)
        ringTh, ringS = [lam / d * 1000 for d in col.D_AU], (sum(col.I_AU) or 1)
        haadf = col.STEM.dets.HAADF.rings[0][0] / cl * 1000 if st.det.HAADF["in"] else math.inf
        dth = 2 * Th / N
        g = (np.arange(N) + 0.5) / (N / 2) - 1
        X, Y = (g * Th)[None, :] * np.ones((N, 1)), (-g * Th)[:, None] * np.ones((1, N))     # detector plane (mrad)
        dx, dy = X - delta.x, Y - delta.y
        sx, sy = dx * cr - dy * sr, dx * sr + dy * cr                                        # specimen frame
        val = np.zeros((N, N))
        ex, ey = sx - P.apOff.x - P.tilt.x, sy - P.apOff.y - P.tilt.y
        with np.errstate(over="ignore"):
            edge = 1 / (1 + np.exp((np.hypot(ex, ey) - a) / (0.15 + (3 if P.halo else 0))))
        lit = edge > 1e-3
        if lit.any():
            # Ronchigram: shadow image of the specimen through the defocused probe (geometric optics incl. Cs, astigmatism)
            T = np.ones(int(lit.sum()))
            if S.spec and scanning:                         # the field average: no shadow image while the probe scans
                T = np.full(T.shape, u)
            elif S.spec:
                tx, ty = sx[lit] * 1e-3, sy[lit] * 1e-3
                t2 = tx * tx + ty * ty
                dfe = P.df + P.A1 * np.cos(2 * (np.arctan2(ty, tx) - P.phiA))
                px_ = np.clip(np.abs(dfe + 3 * pCs * t2 + 5 * pC5 * t2 * t2) * dth * 1e-3, 0.02, 4000)
                wx, wy = bp.x + dfe * tx + (pCs + pC5 * t2) * t2 * tx, bp.y + dfe * ty + (pCs + pC5 * t2) * t2 * ty
                w = self._world_px(wx, wy, px_)
                e2 = np.where(w.opq, 0, 1) * (sl["u0"] if crys else (np.exp(-mF.mu * w.tkF) if mF else 1)) * (np.exp(-mP.mu * w.tkP) if mP else 1)
                # amorphous film: phase grains with a physical correlation length (~0.2 nm), so the shadow image
                # is a magnified speckle whose grain size shows the local magnification (Ronchigram tuning)
                am = np.sqrt(w.tkF / 20) * (SAMPLE.film.V0 / 9) if SAMPLE.film.type == "amorphous" else np.zeros(T.shape)
                sp = np.where(am != 0, 0.65 * vnoise_np(wx / 0.22, wy / 0.22, 41) + 0.35 * vnoise_np(wx / 0.11, wy / 0.11, 42) - 0.5, 0)
                T = np.maximum(0, e2 * (1 + 1.6 * am * sp + 1.2 * w.lat))
            val[lit] += fd * edge[lit] * T
        if S.spec:
            th = np.hypot(sx, sy)
            if mF and scF > 0:
                t0 = mF.t0
                val += P.I * scF * t0 * t0 / (math.pi * np.power(th * th + t0 * t0, 2))
            if mP and scP > 0:
                t0 = mP.t0
                val += 0.7 * P.I * scP * t0 * t0 / (math.pi * np.power(th * th + t0 * t0, 2))
                ang = np.arctan2(sy, sx)
                for r, rt in enumerate(ringTh):
                    e = (th - rt) / a
                    hs = hash_np(np.floor((ang + math.pi) / (2 * math.pi) * 90 * (r + 1)).astype(np.int64), np.full((N, N), r), 77)
                    val += np.where(np.abs(e) > 1, 0, 0.3 * P.I * scP * col.I_AU[r] / ringS / (2 * math.pi * rt * 2 * a) * (0.3 + 1.6 * hs * hs * hs))
            if crys:
                for spt in sl["list"]:
                    ddx, ddy = ex - spt["x"], ey - spt["y"]
                    val += np.where(ddx * ddx + ddy * ddy < a * a, P.I * (1 - op) * eP * spt["I"] / (math.pi * a * a), 0)
        rad = np.hypot(X, Y)
        val = np.where(rad >= haadf, val * 0.01, val)       # HAADF detector (above the screen) shadows the pattern
        if S.stop:
            val = np.where(((np.abs(X) < 1.3 * Th / 40) & (Y < 0)) | (rad < 2.6 * Th / 40), val * 0.01, val)
        SP.key, SP.I = key, val.astype(np.float32)
        return SP.I

    # ------------------------------------------------------------------ Super-X EDS
    def eds_profiles(self, disp=None, bins=None, E0=None):
        """Expected counts per channel per electron for 1 atom/nm² of each element (lines + continuum, detector)."""
        S = self.col.S
        disp = S.stem.eds.disp if disp is None else disp
        bins = int(S.stem.eds.bins if bins is None else bins)
        E0 = (S.ht or 200) if E0 is None else E0
        out = {}
        E = (np.arange(bins) + 0.5) * disp / 1000
        ok = ~((E < 0.1) | (E >= E0))
        eff = eds_eff(E)
        for el, lines in EDS_LINES.items():
            p = np.where(ok, EDS_KB * (ZNUM.get(el) or 6) * (E0 - E) / E * disp * eff, 0).astype(np.float32)
            for En, z in lines:
                if En >= E0:
                    continue
                s, c = eds_fwhm(En * 1000) / 2.355, En * 1000 / disp - 0.5
                w = s / disp
                A = z * float(eds_eff(En)) / (math.sqrt(2 * math.pi) * w)
                b0, b1 = max(0, math.floor(c - 5 * w)), min(bins - 1, math.ceil(c + 5 * w))
                if b1 >= b0:
                    b = np.arange(b0, b1 + 1)
                    p[b0:b1 + 1] = (p[b0:b1 + 1].astype(np.float64) + A * np.exp(-0.5 * ((b - c) / w) ** 2)).astype(np.float32)
            out[el] = p
        return out

    def areal_map(self, wx, wy, px=1):
        """arealAt for arrays: atoms per nm² of each element at specimen points (+ stray Cu from the grid and holder)."""
        col = self.col
        S = col.S
        o = {"Cu": np.full(wx.shape, 3.0)}
        if not S.spec:
            return o
        w = self.spec.world(wx, wy, px)
        mats = self.materials(lambda_nm(S.ht) or lambda_nm(200))
        o["Cu"] = np.where(w.opq, 3.0 + 85 * 200, 3.0)
        if w.opq.all():
            return o
        for mt, tk in ((mats.F, w.tkF), (mats.P, w.tkP)):
            if mt:
                for e, n in mt.el.items():
                    o[e] = np.where(w.opq, o.get(e, 0.0), o.get(e, 0.0) + n * tk)
        return o

    def eds_areal(self):
        """Under the parked probe, or averaged over the scanned field."""
        col = self.col
        st = col.S.stem
        m = col.model()
        scanning = bool(st.presets.get(st.scan)) and st.on
        if not scanning:
            p = self.beam_position(m) if st.on else col.view_origin()
            return {e: float(v[0]) for e, v in self.areal_map(np.array([p.x]), np.array([p.y]), 0.2).items()}
        c, f, r, n = self.centre(m), col.stem_fov(), st.rot * math.pi / 180, 24
        g = (np.arange(n) + 0.5) / n - 0.5
        x, y = (g * f)[None, :], (-g * f)[:, None]
        a = self.areal_map(c.x + x * math.cos(r) - y * math.sin(r), c.y + x * math.sin(r) + y * math.cos(r), f / n)
        return {e: float((v / (n * n)).sum()) for e, v in a.items()}
