"""The TEM twin's column in Python: state, hidden misalignment, drift, vacuum and the optical model.

A port of the corresponding parts of web/tem-alignment-twin.html (sections "constants" to "optical model", "vacuum",
"FEG registers", "instrument profile", "lens tables"). Names follow the page (S, H, MIS, DRIFT, HYST, THERM, CAL, LENS,
model(), viewOrigin(), ...), so the two can be read side by side and checked against each other
(engine_check/golden_check.py compares them number by number).

One Column object is one microscope. Nothing here touches a browser.
"""

import json
import math
import time

from .jsmath import O, obj, plain, clone, deep_merge, rng, polar, hash3, clamp, smooth, hyp, sub, sign, js_round

RANGES = ["LM", "Mi", "SA", "Mh"]
N, M, OFF = 256, 320, 32                 # screen px, specimen buffer px, margin (set_screen changes them)
SCREEN_SIZES = (256, 512, 1024)          # live-frame resolutions the user can choose (same field, finer pixels)
SCREEN_HOOKS = []                        # callables run after set_screen: modules that keep grids of the screen size


def screen_grid(n):
    """(N, M, OFF) of an n x n live frame: the specimen buffer reaches 1.25 screen radii, as at 256 (320, margin 32)."""
    return n, n * 5 // 4, n // 8


def set_screen(n):
    """The live frame's resolution: n x n pixels over the same field (pixel size 2R/n). Physics is per nm or mrad,
    so only the sampling changes; 256 is the reference the golden checks use."""
    global N, M, OFF
    n = int(n)
    if n not in SCREEN_SIZES:
        raise ValueError("screen resolution %r: choose one of %s" % (n, ", ".join(map(str, SCREEN_SIZES))))
    if n == N:
        return False
    N, M, OFF = screen_grid(n)
    for f in list(SCREEN_HOOKS):
        f()
    return True
E_PER_NA = 6.2415e9                      # electrons per second per nA

MAG_TABLE_TALOS = {
    "LM": [25, 34, 46, 62, 84, 115, 155, 210, 280, 380, 520, 700, 940, 1250, 1700, 2300],
    "Mi": [2600, 3400, 4400, 5700, 7300, 9500],
    "SA": [11500, 14500, 20000, 25500, 33000, 43000, 57000, 74000, 97000, 125000, 160000, 205000, 260000, 330000, 400000],
    "Mh": [520000, 650000, 790000, 1050000, 1300000, 1500000],
}

SAMPLE_DEFAULT = {
    "name": "Au nanoparticles on holey carbon",
    "grid": True,
    "film": {"type": "amorphous", "name": "amorphous carbon", "thickness_nm": 20, "V0": 9, "absorb_per_nm": 0.009,
             "holes": 0.78, "orientation_deg": 0, "fringes": []},
    "particles": {"name": "Au", "coverage": 0.5, "d_min_nm": 6, "d_max_nm": 19, "V0": 25, "absorb_per_nm": 0.045,
                  "zone_fraction": 0.7, "scatter": 1, "fringes": [{"d": 0.2355, "amp": 0.5, "ang": 0}],
                  "rings": [{"d": 0.2355, "I": 1}, {"d": 0.2039, "I": 0.55}, {"d": 0.1442, "I": 0.32},
                            {"d": 0.1230, "I": 0.34}, {"d": 0.1177, "I": 0.1}]},
}

AP_HOLE_ERR = {"c2": [0.1, 0.4], "obj": [0.8, 3.0], "sa": [0.15, 0.5]}
AP_REPEAT = {"c2": 0.015, "obj": 0.15, "sa": 0.03}

MIS_LEVELS = {
    "perfect":   dict(f=0,    ap=0,    tau=0,    bs=0,    z0=0,    cax=0,   creep=0,     settleV=0,   walk=0,     therm=dict(amp=0,  tau=180), hyst=0,   htDrift=0,    gunDrift=0),
    "slight":    dict(f=0.05, ap=0.03, tau=0.1,  bs=0.03, z0=0.03, cax=0.5, creep=0.003, settleV=0.2, walk=0.005, therm=dict(amp=3,  tau=120), hyst=0.5, htDrift=0.05, gunDrift=0.002),
    "realistic": dict(f=0.3,  ap=0.1,  tau=0.5,  bs=0.05, z0=0.03, gun=0.1, cax=2.2, creep=0.005, settleV=0.3, walk=0.02,  therm=dict(amp=10, tau=180), hyst=1,   htDrift=0.15, gunDrift=0.005),
    "poor":      dict(f=0.6,  ap=0.4,  tau=0.8,  bs=0.3,  z0=0.3,  cax=5,   creep=0.01,  settleV=0.5, walk=0.05,  therm=dict(amp=25, tau=240), hyst=1.8, htDrift=0.4,  gunDrift=0.015),
    "severe":    dict(f=1,    ap=1,    tau=1,    bs=1,    z0=1,    cax=12,  creep=0.03,  settleV=1,   walk=0.12,  therm=dict(amp=60, tau=300), hyst=3,   htDrift=1,    gunDrift=0.04),
}
MIS_PAIRS = {"bs": "bs", "gun": "gun", "gs": "gshift", "cs": "c2stig", "os": "objstig", "tau": "btilt", "ppx": "ppx",
             "ppy": "ppy", "proj": "proj", "ds": "dstig"}       # H key: control key

# ---- STEM (the page's section "STEM: nanoprobe, scan, detectors"): tables and the state S.stem
STEM_MAGS_TALOS = [1000, 1500, 2000, 3000, 4500, 6500, 9100, 13000, 18500, 26000, 38000, 54000, 77000, 110000, 160000,
                   225000, 320000, 450000, 640000, 910000, 1.3e6, 1.8e6, 2.55e6, 3.6e6, 5.1e6, 7.2e6, 10.5e6, 14.5e6, 20.5e6]
CLS_TALOS = [27, 34, 44, 55, 70, 98, 125, 160, 205, 260, 330, 420, 520, 660, 820, 1050]   # camera lengths (mm)
STEM_DETS = {             # radii in the camera plane (mm); collection angle = r / camera length
    "HAADF": {"display": "HAADF", "rings": [[5.7, 30]], "nseg": 1, "upper": True, "maxMrad": 200},
    "BF": {"display": "BF", "rings": [[0, 1.0]], "nseg": 1},
    "DF2": {"display": "DF2", "rings": [[2.6, 5.6]], "nseg": 2},
    "DF4": {"display": "DF4", "rings": [[1.3, 4.6]], "nseg": 4},
    "BF-S": {"display": "Panther BF-S", "rings": [[0, 1.0]], "nseg": 4, "panther": True},
    "DF-S": {"display": "Panther DF-S", "rings": [[1.3, 2.8], [2.8, 5.2]], "nseg": 4, "panther": True},
}
DET_ORDER = ["HAADF", "BF", "DF2", "DF4", "BF-S", "DF-S"]
COMPOSITES = ["DPC", "iDPC", "dDPC"]


def seg_names(d):
    D = STEM_DETS[d]
    if d == "DF-S":
        return ["Inner1", "Inner2", "Inner3", "Inner4", "Outer1", "Outer2", "Outer3", "Outer4"]
    return ["Single"] if D["nseg"] == 1 else ["Segment" + str(k + 1) for k in range(D["nseg"])]


def stem_defaults():
    return obj({
        "on": False, "mag": 9, "fov": 0, "cl": 5, "rot": 0, "scan": "search", "view": "scan", "live": "HAADF",
        "panther": True, "blank": False,
        "presets": {"search": {"size": 512, "dwell": 4e-6}, "preview": {"size": 1024, "dwell": 10e-6},
                    "acquire": {"size": 2048, "dwell": 10e-6}},
        "det": {d: {"in": d == "HAADF", "gain": {"HAADF": 62, "BF": 36, "BF-S": 36}.get(d, 46), "offset": -80,
                    "segs": seg_names(d), "sg": {}} for d in DET_ORDER},
        "pos": {"x": 0.5, "y": 0.5}, "dpc": {"rot": 0, "src": "DF4"}, "contrast": {"auto": True},
        "eds": {"in": True, "live": 10, "disp": 10, "bins": 4096, "segs": [1, 2, 3, 4]},
    })


def nearest_idx(lst, v):
    b = 0
    for i, x in enumerate(lst):
        if abs(math.log(x / v)) < abs(math.log(lst[b] / v)):
            b = i
    return b


FEG_KEYS = ["ht", "spot", "bright", "gun", "gshift", "c2", "c2stig", "bs"]
DA_WOBBLE = {"ppx": O(x=4, y=0), "ppy": O(x=0, y=4), "cfx": O(x=5, y=0), "cfy": O(x=0, y=5)}   # mrad


def js_num(x):
    """A number as JavaScript prints it in a string concatenation."""
    if isinstance(x, float) and x.is_integer():
        x = int(x)
    return repr(x)


def nice_step(v):
    p = 10 ** math.floor(math.log10(v))
    r = v / p
    return (1 if r < 1.5 else 2 if r < 3.5 else 5 if r < 7.5 else 10) * p


def mag_label(x):
    if x >= 1e6:
        return js_num(x / 1e6) + " M×"
    if x >= 1e4:
        return js_num(x / 1e3) + " k×"
    return f"{x:,}×" if float(x).is_integer() else f"{x:,.3f}".rstrip("0").rstrip(".") + "×"


def lambda_nm(kv):
    """Electron wavelength (nm): 120 and 200 kV keep the twin's table values, the rest is relativistic."""
    if kv == 120:
        return 0.003349
    if kv == 200:
        return 0.002508
    return 1.2264262 / math.sqrt(kv * 1000 * (1 + 0.97847573e-6 * kv * 1000)) if kv and kv > 0 else None


def unit(v):
    length = hyp(v) or 1
    return O(x=v.x / length, y=v.y / length)


class Column:
    """One microscope column: everything the page keeps in S, H and its other module-level state."""

    def __init__(self, seed=20260925, clock=None):
        self.clock = clock or (lambda: time.time() * 1000.0)      # ms; drift and the vacuum follow it
        self.messages = []                                         # the page's log lines, newest last
        self.on_log = None
        self.MAG_TABLE = {k: list(v) for k, v in MAG_TABLE_TALOS.items()}
        self.CAL = O(halfField=None, rot=None, imageShift=False, isGain=1, isRot=0, zCouple=O(x=0, y=0), beamOffset=None)
        self.MAGS, self.MI, self.lastInRange = [], O(), O()
        self.CS, self.C5, self.PCS, self.PC5, self.GUN = 1.2e6, 0, None, None, "X-FEG"
        self.STAGE_LIM = O(z=[-375, 375], a=[-70, 70], b=[-30, 30])
        self.C2S = obj([{"n": "50 µm", "d": 50}, {"n": "70 µm", "d": 70}, {"n": "150 µm", "d": 150}])
        self.C2NONE = O(d=300, halo=True)
        self.OBJS = obj([{"n": "Small · 10 µm", "r": 5, "ctr": 1.9, "d": 10}, {"n": "Medium · 20 µm", "r": 9, "ctr": 1.5, "d": 20},
                         {"n": "Large · 40 µm", "r": 18, "ctr": 1.2, "d": 40}])
        self.SAS = obj([{"n": "10 µm", "d": 10, "ctr": 2.0}, {"n": "40 µm", "d": 40, "ctr": 1.6}, {"n": "100 µm", "d": 100, "ctr": 1.3},
                        {"n": "200 µm", "d": 200, "ctr": 1.15}])
        self.AP0 = O(c2=clone(self.C2S), obj=clone(self.OBJS), sa=clone(self.SAS))
        self.XO = 45
        self.LENS = O(Kc2=2.0e7, alpha50=1.6e-3, rProbe1=5.1, I150=25, walk=0.9e-3, astZ=1.9e5, gunShift=1500, pivot=100, zBeam=O(x=0.012, y=-0.008),
                      cax=1000, gsC2=5, Mobj=25, lmField=2.5, Cc=1.4e6, dE=0.8, frame=0.2, lmIllum=40)
        self.CETA = O(name="BM-Ceta", display="Ceta 16M", native=4096, pixel_um=14, binnings=[1, 2, 4, 8])
        self.TEM_CLS = [250]
        self.STEM_MAGS, self.CLS = list(STEM_MAGS_TALOS), list(CLS_TALOS)
        # mrad of probe semi-angle per µm of C2 aperture; nm of probe astigmatism per condenser-stigmator unit; nm of
        # probe defocus per % of Intensity; mrad of BF-disc offset per C2-aperture unit; nm source sigma at spot 9;
        # mm screen field radius in camera-plane units; s of flyback per line
        self.STEM = O(alphaPerUm=0.15, astig=100, kI=200, apWalk=6, src9=0.035, screenR=6.0, flyback=20e-6, dets=obj(STEM_DETS))
        self.APP_MODE = ""                   # "tem" / "stem": the page opened as one application only (?mode=)
        self.SL = O(key="", E=None, P=None, chans=[], autoPending=False, kNP=None, tc=0)   # live scan (engine/stem.py)
        self.INSTR, self.COLUMN, self.OPTICS_KEY = None, None, None
        self.SAMPLE, self.SAMPLE_VER, self.SAMPLE_SPEC, self.D_AU, self.I_AU = None, 0, None, [], []
        self.build_mags()
        self.set_sample(None)
        self.S = obj({
            "ht": 0, "spec": False, "beam": False, "spot": 3, "bright": 75, "ishift": 2000,
            "bs": {"x": 0, "y": 0},
            "c2": {"in": False, "size": 1, "x": 0, "y": 0}, "obj": {"in": False, "size": 2, "x": 0, "y": 0},
            "sa": {"in": False, "size": 1, "x": 0, "y": 0},
            "c2stig": {"x": 0, "y": 0}, "objstig": {"x": 0, "y": 0}, "dstig": {"x": 0, "y": 0},
            "gun": {"x": 0, "y": 0}, "gshift": {"x": 0, "y": 0}, "calign": {"x": 0, "y": 0}, "btilt": {"x": 0, "y": 0},
            "proj": {"x": 0, "y": 0}, "ppx": {"x": 0, "y": 0}, "ppy": {"x": 0, "y": 0},
            "stage": {"x": 0, "y": 0, "z": 0, "a": 0, "b": 0}, "mode": "img", "mag": self.MI.start, "tem_cl_mm": 250,
            "dfc": 0, "dfLM": 0, "wob": "off", "fft": False, "stop": False, "display": "camera", "valves": False,
            "screen": "in", "flu": {"mode": "natural", "sens": 0}, "view": "full",
            "cam": {"in": True, "live": "off", "frames": 4, "correction": "default", "sat": True,
                    "modes": {"search": {"area": "Full", "exp": 0.1, "bin": 2}, "preview": {"area": "Full", "exp": 0.5, "bin": 1},
                              "acquire": {"area": "Full", "exp": 1.0, "bin": 1}},
                    "contrast": {"auto": True, "black": 0, "white": 100, "gamma": 1},
                    "model": {"counts_per_e": 30, "full_well": 8000, "read_noise": 0.5, "bias": 200, "dqe0": 0.55,
                              "mtf_f0": 0.515, "gain_sigma": 0.03}},
            "drift": True, "projector": True,
        })
        self.S.stem = stem_defaults()
        self.UI = O(apSel="c2", stig="c2", dir="gun", coarse=False, guide=True, truth=False)
        self.H, self.seed = None, 0
        self.AP_MECH, self.apInsertN = {}, 0
        self.DRIFT = O(x=0, y=0, vx=0, vy=0, settle=0, t=0, last=O(x=0, y=0), lastZ=None, rnd=None, ht=0, gun=O(x=0, y=0))
        self.HYST = O(obj=0, c2=O(x=0, y=0), mag=O(x=0, y=0), last=O(dfc=0, bright=75, mag=0))
        self.THERM = O(x=0, y=0, gx=0, gy=0)
        self.MIS = O(level="", H0=None, start=None, creep=0.005, settleV=0.3, settleTau=30, walk=0,
                     therm=O(amp=0, tau=180), hyst=1, htDrift=0, gunDrift=0)
        self.VAC = O(gun=4e-7, col=1.2e-5, prj=2.4e-4, ready=5e-5, pre=0.8, spikeIn=4e-3, spikeOut=1.5e-3, tau=0.22,
                     t=0, kind=None, lastSpec=None, airlock=None)
        self.DW = O(x=0, y=0)                # beam-tilt wobble of a Direct Alignment, set per rendered frame
        self.caches = []                     # objects with .clear(), emptied when the column or the specimen changes
        self.sample_hooks = []               # callables run after every set_sample
        self.randomize(seed)
        self.sync()

    # ------------------------------------------------------------------ log, caches
    def log(self, text):
        self.messages.append(text)
        del self.messages[:-200]
        if self.on_log:
            self.on_log(text)

    def clear_caches(self):
        for c in self.caches:
            c.clear()

    # ------------------------------------------------------------------ magnification table
    def mag_index(self, v, sub_=None):
        b = -1
        for i, m in enumerate(self.MAGS):
            if sub_ is not None and self.MAG_TABLE.get(sub_) and m.sub != sub_:
                continue
            if b < 0 or abs(math.log(m.mag / v)) < abs(math.log(self.MAGS[b].mag / v)):
                b = i
        return b

    def build_mags(self):
        """MAGS, MI and lastInRange from MAG_TABLE (start-up and apply_optics)."""
        hf = self.CAL.halfField
        self.MAGS[:] = []
        for sub_ in RANGES:
            for mag in self.MAG_TABLE[sub_]:
                R = (hf and cal_get(hf, mag)) or 5e7 / mag
                fine = nice_step(2 * math.pow(R / 12.5, 0.77))            # focus step grows with the field of view
                self.MAGS.append(O(mag=mag, sub=sub_, name=sub_, label=mag_label(mag), R=R, f=[fine, 10 * fine],
                                   hr=R <= 400, lm=sub_ == "LM"))
        mi = self.mag_index
        self.MI.update(start=mi(7300, "Mi" if self.MAG_TABLE["Mi"] else "SA"), low=mi(1700, "LM"), sa=mi(20000, "SA"),
                       hi=mi(125000, "SA"), top=mi(400000, "SA"), vhi=mi(1.5e6, "Mh"))

        def first(sub_):
            return next((i for i, m in enumerate(self.MAGS) if m.sub == sub_), -1)
        self.lastInRange.update(LM=self.MI.low, Mi=self.MI.start, SA=self.MI.sa, Mh=self.MI.vhi)
        for sub_ in RANGES:
            if self.MAGS[self.lastInRange[sub_]].sub != sub_ and first(sub_) >= 0:
                self.lastInRange[sub_] = first(sub_)

    def lam(self, kv=None):
        kv = self.S.ht if kv is None else kv
        return lambda_nm(kv) or lambda_nm(200)

    def sigma_e(self, kv):
        lam, mc2, e = self.lam(kv), 511, kv or 200
        return 2 * math.pi / (lam * e * 1000) * (mc2 + e) / (2 * mc2 + e)       # interaction constant, rad/(V nm)

    def r_probe(self, spot):
        return self.LENS.rProbe1 * math.pow(0.7, spot - 1)

    def beam_current(self, spot, d):
        return self.LENS.I150 * math.pow(self.LENS.get("spotI") or 0.55, spot - 1) * (d / 150) * (d / 150)

    # ------------------------------------------------------------------ sample
    def set_sample(self, spec):
        self.SAMPLE_SPEC = clone(spec) if spec else None
        d, sp = SAMPLE_DEFAULT, spec or {}
        film = O({**obj(d["film"]), **obj(sp.get("film") or {})})
        if "particles" in sp and sp["particles"] is None:
            part = None
        else:
            part = O({**obj(d["particles"]), **obj(sp.get("particles") or {})})
        if part and sp.get("particles") and sp["particles"].get("rings") and not sp["particles"].get("fringes"):
            part.fringes = [O(d=part.rings[0].d, amp=0.5, ang=0)]
        self.SAMPLE = O(name=sp.get("name") or d["name"], grid=bool(sp["grid"]) if "grid" in sp else d["grid"], film=film,
                        particles=part, server=bool(sp.get("server")))
        rings = part.rings if part else ([O(d=f.d, I=f.amp) for f in film.fringes] if film.type == "crystal" else [])
        self.D_AU, self.I_AU = [r.d for r in rings], [r.I for r in rings]
        if not self.D_AU:
            self.D_AU, self.I_AU = [0.2355], [0]
        self.SAMPLE_VER += 1
        self.clear_caches() if hasattr(self, "caches") else None
        for fn in getattr(self, "sample_hooks", ()):         # e.g. the multiscale maps belong to the old sample
            fn()
        return self.SAMPLE

    # ------------------------------------------------------------------ hidden misalignment
    def simulate_drift(self):
        """The page's simulateDrift (button "Simulate drift"): the alignment drifts, the controls stay."""
        import random
        H = self.H

        def d(a):
            return (random.random() - 0.5) * 2 * a
        for k, a in (("bs", 0.15), ("c2", 0.06), ("cs", 0.12), ("gun", 0.12), ("tau", 1.2), ("os", 10)):
            H[k].x += d(a)
            H[k].y += d(a)
        H.z0 += d(3)
        for c in self.caches:
            c.clear()
        self.log("Drift applied to the column; controls unchanged. Correct it in the alignment tabs.")

    def randomize(self, s=None):
        self.seed = (int(s) if s is not None else int(self.clock()) * 2654435761) & 0xFFFFFFFF
        seed, S = self.seed, self.S
        r = rng(seed)
        H = O(bs=polar(r, 0.45, 0.8), c2=polar(r, 0.22, 0.45), cs=polar(r, 0.3, 0.6), gun=polar(r, 0.35, 0.65))
        H.z0 = (-1 if r() < .5 else 1) * (15 + 30 * r())
        H.update(tau=polar(r, 2, 4.5), obj=polar(r, 6, 13), os=polar(r, 18, 45), proj=polar(r, 0.3, 0.5))
        # drawn after the original set, so a seed gives the same values as in the first twin for those
        H.update(gs=polar(r, 0.2, 0.45), ppx=polar(r, 0.5, 1.5), ppy=polar(r, 0.5, 1.5), ds=polar(r, 0.15, 0.35),
                 sa=polar(r, 1.5, 3.5))
        H.a2 = polar(r, 120, 380)                                   # three-fold astigmatism A2 (nm)
        H.vc = O(x=H.tau.x + (r() - 0.5) * 1.2, y=H.tau.y + (r() - 0.5) * 1.2)     # voltage centre
        H.cax = polar(rng((seed ^ 0x2c1a5e) & 0xFFFFFFFF), 4, 12)   # µm: beam off the C2 lens axis (MIS)
        self.H = H
        self.MIS.H0, self.MIS.level, self.MIS.start = clone(H), "", None
        D = self.DRIFT
        D.x = D.y = 0
        D.rnd = rng((seed ^ 0x7f4a7c15) & 0xFFFFFFFF)
        D.ht, D.gun = 0, O(x=0, y=0)
        self.reset_hyst()
        self.reset_therm()
        for k in ("c2", "obj", "sa"):                               # a new column: no stored hole positions
            S[k].pop("mem", None)
            self.AP_MECH.pop(k, None)
        self.clear_caches()
        return seed

    # ------------------------------------------------------------------ aperture mechanisms
    def ap_centre(self, k, size=None):
        base, i = self.H[k], self.S[k].size if size is None else size
        if not i:
            return base                                             # hole 0 defines the mechanism position
        r = rng((self.seed ^ ((i + 1) * 0x9e3779b1 & 0xFFFFFFFF) ^ {"c2": 11, "obj": 23, "sa": 37}[k]) & 0xFFFFFFFF)
        lo, hi = AP_HOLE_ERR[k]
        e = polar(r, lo, hi)
        return O(x=base.x + e.x, y=base.y + e.y)

    def ap_mechanisms(self):
        """Called from sync(): hole changes, insertions."""
        for k in ("c2", "obj", "sa"):
            a, w = self.S[k], self.AP_MECH.get(k)
            if w and a.size != w.size:
                a.setdefault("mem", O())
                a.mem[str(w.size)] = O(x=a.x, y=a.y)                # the drive stores the hole it leaves
                m = a.mem.get(str(a.size))
                if m:
                    a.x, a.y = m.x, m.y                             # a hole used before: its stored position
            if w and a["in"] and not w["in"]:                       # inserted: within the drive's repeatability
                self.apInsertN += 1
                r = rng((self.seed ^ (self.apInsertN * 0x85ebca6b & 0xFFFFFFFF) ^ {"c2": 5, "obj": 7, "sa": 9}[k]) & 0xFFFFFFFF)
                q = AP_REPEAT[k]
                a.x += (r() - 0.5) * 2 * q
                a.y += (r() - 0.5) * 2 * q
            self.AP_MECH[k] = O({"in": a["in"], "size": a.size})

    # ------------------------------------------------------------------ drift, hysteresis, thermal relaxation
    def reset_hyst(self):
        self.HYST.obj, self.HYST.c2, self.HYST.mag = 0, O(x=0, y=0), O(x=0, y=0)

    def reset_therm(self):
        T = self.THERM
        T.x = T.y = T.gx = T.gy = 0

    def gauss(self):
        u, v = max(self.DRIFT.rnd(), 1e-12), self.DRIFT.rnd()
        return math.sqrt(-2 * math.log(u)) * math.cos(2 * math.pi * v)

    def therm_kick(self, a):
        """A new thermal state after a lens change: mostly along the column's own direction."""
        if not a:
            return
        th = hash3(self.seed & 0xffff, 5, 11) * 2 * math.pi + (self.DRIFT.rnd() - 0.5) * 1.6
        self.THERM.gx += a * math.cos(th)
        self.THERM.gy += a * math.sin(th)

    def tilt_rad(self):
        return O(a=(self.S.stage.a or 0) * math.pi / 180, b=(self.S.stage.b or 0) * math.pi / 180)

    def beta_z_nm(self):
        """Height (nm) of the beta-tilt axis above the alpha eucentric height: 0 (default) puts both tilt axes through
        the same eucentric point; a double-tilt holder's beta axis is often not eucentric (twin.state betaZ_um)."""
        return float(self.S.get("betaZ_um") or 0.0) * 1000.0

    def update_realism(self, t):
        """Advance drift, hysteresis and thermal relaxation to the time t (ms); once per frame in the page."""
        S, D, MIS, HYST, THERM, H = self.S, self.DRIFT, self.MIS, self.HYST, self.THERM, self.H
        dt = min(0.5, (t - D.t) / 1000) if D.t else 0
        D.t = t
        mv = O(x=S.stage.x - D.last.x, y=S.stage.y - D.last.y)
        mvl = math.hypot(mv.x, mv.y)
        if mvl > 0.5:                                               # nm/s along the move
            D.vx, D.vy, D.settle = MIS.settleV * mv.x / mvl, MIS.settleV * mv.y / mvl, 1
        D.last = O(x=S.stage.x, y=S.stage.y)
        # a stage-Z move settles too (the goniometer's Z drive pushes the rod): drift along the column's own
        # direction, more for a larger move, settling with the same tau as an X/Y move
        if D.lastZ is None:
            D.lastZ = S.stage.z
        dzm = S.stage.z - D.lastZ
        if abs(dzm) > 0.002:                                        # µm
            th, v = hash3(self.seed & 0xffff, 7, 13) * 2 * math.pi, MIS.settleV * min(1, 0.3 + abs(dzm) / 0.5)
            k = 1 if dzm > 0 else -1
            D.vx, D.vy, D.settle = k * v * math.cos(th), k * v * math.sin(th), 1
        D.lastZ = S.stage.z
        if S.drift and H:
            D.settle *= math.exp(-dt / MIS.settleTau)
            th = hash3(self.seed & 0xffff, 3, 9) * 2 * math.pi       # thermal drift
            D.x += (D.vx * D.settle + MIS.creep * math.cos(th)) * dt
            D.y += (D.vy * D.settle + MIS.creep * math.sin(th)) * dt
            if MIS.walk and dt > 0:                                 # stage random walk
                q = MIS.walk * math.sqrt(dt)
                D.x += q * self.gauss()
                D.y += q * self.gauss()
            if MIS.therm.amp or THERM.x or THERM.gx:
                k = 1 - math.exp(-dt / MIS.therm.tau)
                THERM.x += (THERM.gx - THERM.x) * k
                THERM.y += (THERM.gy - THERM.y) * k
            if dt > 0:                                              # HT and gun: slow random walks
                if MIS.htDrift:
                    D.ht = D.ht * math.exp(-dt / 1800) + MIS.htDrift * math.sqrt(dt / 60) * self.gauss()
                if MIS.gunDrift:
                    q = MIS.gunDrift * math.sqrt(dt / 60)
                    gx = D.gun.x + q * self.gauss()
                    D.gun = O(x=gx, y=D.gun.y + q * self.gauss())

            def sg(v):
                return 1 if v > 0 else -1
            hk, A = MIS.hyst, MIS.therm.amp
            if S.dfc != HYST.last.dfc:
                d = S.dfc - HYST.last.dfc
                HYST.obj = 6 * hk * sg(d)
                self.therm_kick(A * min(1, abs(d) / 5000) * 0.3)
                HYST.last.dfc = S.dfc
            if S.bright != HYST.last.bright:
                d = S.bright - HYST.last.bright
                k = sg(d)
                # C2 hysteresis: the beam offset moves toward the side of the turning direction and saturates after
                # 0.2 of intensity; a small reversal (a hand's jitter on the knob) moves it only a little. Before it
                # jumped to the other side on any reversal: ~13 nm, the whole field at 2.95 Mx.
                f = min(1, abs(d) / 0.2)
                HYST.c2 = O(x=HYST.c2.x + (8 * k * hk - HYST.c2.x) * f, y=HYST.c2.y + (-5 * k * hk - HYST.c2.y) * f)
                self.therm_kick(A * min(1, abs(d) / 5) * 0.3)
                HYST.last.bright = S.bright
            if S.mag != HYST.last.mag:
                k = sg(S.mag - HYST.last.mag)
                R = self.MAGS[S.mag].R
                HYST.mag = O(x=4 * k * hk * R / 1000, y=3 * k * hk * R / 1000)
                self.therm_kick(A)
                HYST.last.mag = S.mag
        else:
            HYST.last = O(dfc=S.dfc, bright=S.bright, mag=S.mag)

    # ------------------------------------------------------------------ geometry
    def stem_on(self):
        st = self.S.get("stem")
        return bool(st and st.get("on"))

    def stem_fov(self, i=None):
        """Scan field (nm): from the magnification table (100 mm display), or a free value (scan_field_of_view)."""
        st = self.S.stem
        if (i is None or i == st.mag) and st.fov > 0:
            return st.fov
        return 1e8 / self.STEM_MAGS[int(clamp(st.mag if i is None else i, 0, len(self.STEM_MAGS) - 1))]

    def cl_mm(self):
        return self.CLS[int(clamp(self.S.stem.cl, 0, len(self.CLS) - 1))]

    @staticmethod
    def cl_rot(i):
        return 24 * math.sin(1.7 * i + 0.4)                 # rotation of the pattern at the detectors per camera length (deg)

    def stem_screen_half(self):
        return self.STEM.screenR / self.cl_mm() * 1000      # mrad

    def det_fitted(self, d):
        return not self.INSTR or d in ((self.INSTR.get("detectors") or {}).get("scanning") or [])

    def stem_set_on(self, on):
        """stemSetOn: STEM = nanoprobe, projector in diffraction (camera length), C2 aperture in, small spot."""
        S, st = self.S, self.S.stem
        if st.on == on:
            return
        if self.APP_MODE == "tem" and on:
            raise ValueError("This is the TEM application: STEM runs in the STEM application")
        if self.APP_MODE == "stem" and not on:
            raise ValueError("This is the STEM application: TEM imaging runs in the TEM application")
        if on and not self.instr_has("stem"):
            raise ValueError(f"STEM is not available on {self.INSTR.get('name')}")
        st.on = on
        if on:
            if self.MAGS[S.mag].lm:
                S.mag = self.MI.hi
            S.mode, S.bright = "diff", self.XO
            if S.obj["in"]:
                self.log("STEM: retract the objective aperture (it clips the probe-forming cone)")
            if not S.c2["in"]:                              # Talos guide, STEM imaging: 70 µm C2 aperture, spot size 7
                S.c2["in"] = True
                S.c2.size = min(range(len(self.C2S)), key=lambda i: (abs(self.C2S[i].d - 70), i))
                self.log(f"STEM: inserted the {self.C2S[S.c2.size].n} C2 aperture")
            if S.spot < 6:
                S.spot = 7
                self.log("STEM: spot size 7")
            self.SL.autoPending = True
            if not st.presets.get(st.scan):
                st.scan = "search"
        else:
            S.mode, st.view = "img", "scan"
        self.SL.key = ""
        self.sync()

    def view_origin(self, as_imaging=False):
        """Specimen point (world nm) imaged at the screen centre. as_imaging: the point that TEM imaging would show
        there, also in diffraction (the image shift counts): the beam on the specimen as the user saw it in imaging."""
        S, H, CAL, D, HY, TH = self.S, self.H, self.CAL, self.DRIFT, self.HYST, self.THERM
        t, zE, d = self.tilt_rad(), (S.stage.z - (H.z0 if H else 0)) * 1000, 1 if S.drift else 0
        se, zc = S.get("calStage") or O(x=0, y=0), CAL.zCouple
        ix = iy = 0
        if CAL.imageShift and (S.mode == "img" or as_imaging) and not self.stem_on():
            P, g, r = self.proj_params(), CAL.isGain, CAL.isRot * math.pi / 180
            px, py = S.proj.x * 2500, S.proj.y * 2500
            mx, my = g * (px * math.cos(r) - py * math.sin(r)), g * (px * math.sin(r) + py * math.cos(r))
            c, s, ux, uy = math.cos(P.rot), math.sin(P.rot), -mx, -my
            ix, iy = ux * c - uy * s, ux * s + uy * c
        # beta tilts about its own axis, betaZ above the alpha eucentric height (0 by default: the same point)
        return O(x=S.stage.x + d * (D.x + HY.mag.x + TH.x) + (zE - self.beta_z_nm()) * math.sin(t.b) + se.x + zE * zc.x + ix,
                 y=S.stage.y + d * (D.y + HY.mag.y + TH.y) + zE * math.sin(t.a) + se.y + zE * zc.y + iy)

    def proj_params(self):
        """Image rotation (rad) and distortion of the current magnification step."""
        S, i = self.S, self.S.mag
        mg = self.MAGS[i]
        if not S.projector:
            return O(rot=0, k3=0, ks=0)
        if mg.lm:
            rot, k3, ks = -71 + 13 * i, -0.035, 0.012
        elif mg.sub == "Mi":
            rot, k3, ks = 38 + 2 * (i % 4), -0.012, 0.004
        else:
            rot, k3, ks = 3.5 + 0.15 * (i % 5), (0 if mg.hr else -0.002), 0
        if self.CAL.rot and cal_get(self.CAL.rot, mg.mag) is not None:
            rot = cal_get(self.CAL.rot, mg.mag)                     # the instrument's measured image rotation (deg)
        return O(rot=rot * math.pi / 180, k3=k3, ks=ks)

    def to_spec(self, dx, dy, R, P):
        """Screen offset (nm, x right / y up, at the specimen scale) -> specimen offset (nm, world)."""
        t = self.tilt_rad()
        x, y = dx, dy
        if P.k3 or P.ks:
            r2 = (dx * dx + dy * dy) / (R * R)
            f, sp = 1 + P.k3 * r2, P.ks * r2
            x, y = f * (dx * math.cos(sp) - dy * math.sin(sp)), f * (dx * math.sin(sp) + dy * math.cos(sp))
        c, s = math.cos(P.rot), math.sin(P.rot)
        return [(x * c - y * s) / math.cos(t.b), (x * s + y * c) / math.cos(t.a)]

    def tem_diff_half(self):
        return 1e4 / self.S.tem_cl_mm

    def pix_area(self):
        if self.S.mode == "img":
            return math.pow(2 * self.MAGS[self.S.mag].R / N / 1000, 2)
        return math.pow(2 * (self.stem_screen_half() if self.stem_on() else self.tem_diff_half()) / N, 2)

    def thick_f(self):
        t = self.tilt_rad()
        return 1 / (math.cos(t.a) * math.cos(t.b))

    # ------------------------------------------------------------------ optical model
    def c2_off_axis(self, gsE):
        """The beam's distance from the C2 lens axis (µm)."""
        H, S, g = self.H, self.S, self.LENS.gsC2
        return O(x=H.cax.x - S.calign.x + gsE.x * g, y=H.cax.y - S.calign.y + gsE.y * g)

    def intensity_walk(self, m):
        """Beam movement at the specimen per unit of intensity (nm), TEM."""
        S, L = self.S, self.LENS
        if self.stem_on():
            return 0
        lmf = L.lmIllum if m.lm else 1
        w = L.alpha50 * 20 / 25 / lmf * L.Kc2 * lmf * lmf
        x, y = m.apE.x * w, m.apE.y * w
        if S.ishift is None:
            x += L.cax * lmf * m.cax.x
            y += L.cax * lmf * m.cax.y
        elif S.ishift:
            x += 0.8 * S.ishift * lmf
            y += 0.6 * S.ishift * lmf
        return math.hypot(x, y)

    def model(self):
        S, H, L, CAL, XO = self.S, self.H, self.LENS, self.CAL, self.XO
        ST, st = self.STEM, self.stem_on()                          # STEM nanoprobe: probe-forming cone, small source image
        lam = self.lam()
        mg = self.MAGS[S.mag]
        R, lm = mg.R, mg.lm
        ap = self.C2S[S.c2.size] if S.c2["in"] else self.C2NONE
        # --- condenser system
        lmf = L.lmIllum if lm else 1                                # LM: no objective pre-field compressing the beam
        alpha = ST.alphaPerUm * ap.d * 1e-3 if st else L.alpha50 * ap.d / 50 / lmf   # cone semi-angle at the crossover (rad)
        rp = 2.355 * ST.src9 * math.pow(1 / 0.7, 9 - S.spot) if st else self.r_probe(S.spot) * lmf   # source radius (nm)
        # crossover above (+) / below (-) the specimen (nm)
        zc = ST.kI * (S.bright - XO) if st else L.Kc2 * lmf * lmf * (S.bright / 100 - XO / 100)
        hy = self.HYST if S.drift else O(obj=0, c2=O(x=0, y=0))
        ce = sub(S.c2stig, H.cs)
        dz = (ST.astig if st else L.astZ) * hyp(ce)                                    # condenser astigmatism: two line foci +/- dz
        zE = S.stage.z - H.z0
        htDf = L.Cc * (self.DRIFT.ht or 0) * 1e-6 if S.drift else 0
        # a beta axis off the eucentric height also lowers the specimen by betaZ (1 - cos beta) as it tilts
        bz = self.beta_z_nm()
        bzDf = bz * (1 - math.cos((S.stage.b or 0) * math.pi / 180)) if bz else 0
        dfEff = (S.dfLM if lm else S.dfc) + zE * 1000 + bzDf + hy.obj + htDf
        zi = alpha * dfEff / R if S.mode == "img" else 0            # spread of the cone between specimen and imaged plane
        s = alpha * zc / R
        se, m = s + zi, rp / R                                      # (screen radii)
        rA, rB = math.hypot(alpha * (zc + dz) / R + zi, m), math.hypot(alpha * (zc - dz) / R + zi, m)
        th = math.atan2(ce.y, ce.x) / 2
        ig = 1                                                      # shadow projection of a defocused specimen
        if zi != 0:
            ig = 8 * (sign(s) or 1) if abs(se) < 1e-4 else clamp(s / se, -8, 8)
        shadow = smooth(0.3, 0.8, abs(ig - 1))
        # --- beam position at the specimen (nm)
        bsE = sub(S.bs, H.bs)
        apE = sub(S.c2, self.ap_centre("c2")) if S.c2["in"] else O(x=0, y=0)
        gsE, gsK = sub(S.gshift, H.gs), L.gunShift * (S.spot - 1) / 8
        tilt = O(x=S.btilt.x + self.DW.x, y=S.btilt.y + self.DW.y)  # mrad
        ppxE, ppyE = sub(S.ppx, H.ppx), sub(S.ppy, H.ppy)
        walk = L.walk if st else L.alpha50 * 20 / 25 / lmf
        bo = (CAL.beamOffset and cal_get(CAL.beamOffset, mg.mag)) or [0, 0]
        Cnm = O(x=bsE.x * 2500 + apE.x * walk * zc + gsE.x * gsK + L.pivot * (ppxE.x * tilt.x + ppyE.x * tilt.y) + hy.c2.x + bo[0],
                y=bsE.y * 2500 + apE.y * walk * zc + gsE.y * gsK + L.pivot * (ppxE.y * tilt.x + ppyE.y * tilt.y) + hy.c2.y + bo[1])
        if not st and S.ishift:
            di = S.ishift * lmf * (S.bright - XO) / 100
            Cnm.x += 0.8 * di
            Cnm.y += 0.6 * di
        if not st:                                                  # the illumination is not parallel to stage Z:
            Cnm.x += zE * 1000 * L.zBeam.x                          # off the eucentric height the beam lands
            Cnm.y += zE * 1000 * L.zBeam.y                          # elsewhere (nm per nm of Z)
        cax = self.c2_off_axis(gsE)
        if not st and S.ishift is None:
            di = L.cax * lmf * (S.bright - XO) / 100
            Cnm.x += cax.x * di
            Cnm.y += cax.y * di
        C = O(x=Cnm.x / R, y=Cnm.y / R)
        # --- current and intensity
        gd = self.DRIFT.gun if S.drift and self.DRIFT.gun else O(x=0, y=0)
        gE = hyp(O(x=S.gun.x - H.gun.x + gd.x, y=S.gun.y - H.gun.y + gd.y))
        gf = math.exp(-(gE * gE) / (0.45 * 0.45))
        Ibeam = self.beam_current(S.spot, ap.d) * gf                # nA through the C2 aperture
        Rum = R / 1000
        flux = Ibeam / (8.33 * Rum * Rum)
        fluxD = Ibeam / (4 * math.pi)
        I = flux * 2.65 / (rA * rB)
        # --- local illumination angle (brightness conservation) and diffraction-disc size
        Rill = max(min(rA, rB) * R, rp)
        alphaLoc = alpha * rp / Rill
        illum = max(alphaLoc, 5e-6)
        alphaC = clamp(alphaLoc * 1000, 0.35, 8)
        delta = abs(L.Cc) * L.dE / (math.sqrt(8 * math.log(2)) * (S.ht or 200) * 1000)   # RMS focal spread (nm)
        # --- objective
        ast = sub(S.objstig, H.os)
        tau = sub(tilt, H.tau)
        tauV = sub(tilt, H.vc)
        projE = sub(S.proj, H.proj)
        objE = sub(S.obj, self.ap_centre("obj"))
        objR = self.OBJS[S.obj.size].r
        objRel = hyp(sub(objE, tau))
        thetaG = lam / self.D_AU[0] * 1000
        objIn = S.obj["in"] and not lm
        objPass = (not objIn) or objRel < objR
        fringePass = (not objIn) or (objR - objRel) > thetaG + 0.5 * alphaC
        dsE = sub(S.dstig, H.ds)
        saE = sub(S.sa, self.ap_centre("sa"))
        return O(lam=lam, ap=ap, R=R, lm=lm, s=s, se=se, zi=zi, ig=ig, shadow=shadow, m=m, rA=rA, rB=rB, th=th, C=C, Cnm=Cnm,
                 cax=cax, htDf=htDf, bsE=bsE, apE=apE, gsE=gsE, gE=gE, gf=gf, Ibeam=Ibeam, flux=flux, fluxD=fluxD, I=I, zE=zE,
                 dfEff=dfEff, ast=ast, tau=tau, tauV=tauV, tilt=tilt, a2=H.a2, projE=projE, objE=objE, objR=objR,
                 objRel=objRel, alphaC=alphaC, illum=illum, alphaLoc=alphaLoc, delta=delta, thetaG=thetaG, objPass=objPass,
                 fringePass=fringePass, dsE=dsE, saE=saE, ppxE=ppxE, ppyE=ppyE, zc=zc, alpha=alpha, rp=rp, Rill=Rill,
                 edge=0.012 if S.c2["in"] else 0.12)

    def bright_for_radius(self, r):
        """Intensity (0-100) that gives an illuminated radius of r nm, on the over-focus side of crossover."""
        S, L = self.S, self.LENS
        lmf = L.lmIllum if self.MAGS[S.mag].lm else 1
        ap = self.C2S[S.c2.size] if S.c2["in"] else self.C2NONE
        alpha, rp = L.alpha50 * ap.d / 50 / lmf, self.r_probe(S.spot) * lmf
        return clamp(self.XO + math.sqrt(max(r * r - rp * rp, 0)) / (alpha * L.Kc2 * lmf * lmf) * 100, 0, 100)

    def beam_frac(self, f):
        self.S.bright = self.bright_for_radius(f * self.MAGS[self.S.mag].R)

    def beam_nm(self, r):
        self.S.bright = self.bright_for_radius(r)

    # ------------------------------------------------------------------ misalignment and drift levels
    def apply_level(self, level, params=None):
        """params["keep"]: only the drift numbers change; the hidden misalignment H and S.ishift stay (Column stability menu)."""
        S, MIS = self.S, self.MIS
        params = params or {}
        # "perfect" is perfect (Meng 2026-12-08): also from the Column stability menu it takes away the column's
        # residual misalignment (eucentric height, beam shift, pivot points, ...), not only the drift
        keep = bool(params.get("keep")) and level != "perfect"
        if not self.H or not MIS.H0:
            raise ValueError("no column yet")
        keys = ["creep", "settleV", "settleTau", "walk", "therm", "hyst", "htDrift", "gunDrift"]
        if not MIS.start:
            MIS.start = O(H=clone(self.H), ishift=S.ishift, p=clone(O((k, MIS[k]) for k in keys)))
        if level in ("start", ""):
            if not keep:
                self.H = clone(MIS.start.H)
                S.ishift = MIS.start.ishift
            MIS.update(clone(MIS.start.p))
            MIS.level = ""
            self.reset_hyst()
            self.reset_therm()
            self.DRIFT.ht, self.DRIFT.gun = 0, O(x=0, y=0)
            self.clear_caches()
            self.sync()
            return self.mis_state()
        if level != "custom" and level not in MIS_LEVELS:
            raise ValueError(f"unknown level {level}: {', '.join(MIS_LEVELS)}, custom")
        L = obj(clone(MIS_LEVELS.get(level) or MIS_LEVELS["realistic"]))
        for k, v in params.items():
            if k == "keep":
                continue
            if k == "therm" and isinstance(v, dict):
                L.therm.update(v)
            else:
                L[k] = v
        if not keep:
            self.misalign_column(L)
        for k in ("creep", "settleV", "settleTau", "walk", "hyst", "htDrift", "gunDrift"):
            if L.get(k) is not None:
                MIS[k] = float(L[k])
        MIS.therm = O(amp=float(L.therm.amp), tau=max(1, float(L.therm.tau)))
        if "ishift" in params:
            S.ishift = params["ishift"]
        elif not keep:
            S.ishift = None                                         # the beam walk comes from the misalignment
        MIS.level = level
        self.reset_hyst()
        self.reset_therm()
        self.DRIFT.ht, self.DRIFT.gun, self.DRIFT.settle = 0, O(x=0, y=0), 0
        self.clear_caches()
        self.sync()
        if keep:
            self.log(f"Column stability: {level} (drift, thermal relaxation, hysteresis, HT and gun drift; "
                     "the column's misalignment is kept)")
            return self.mis_state()
        self.log(f"Alignment level: {level} (rotation centre {hyp(sub(S.btilt, self.H.tau)):.2f} mrad off, "
                 f"beam {self.intensity_walk(self.model()):.0f} nm per unit of intensity)")
        return self.mis_state()

    def misalign_column(self, L):
        """Set the hidden misalignment H under the controls as they stand: each error = fraction x the seed's full error."""
        S, MIS, L_ = self.S, self.MIS, self.LENS
        H, H0, f = self.H, MIS.H0, float(L.f)

        def fr(h):                                                  # per error: its own fraction or f
            return float(L[h]) if L.get(h) is not None else f
        for h, c in MIS_PAIRS.items():
            if H0.get(h):
                q = fr(h)
                H[h] = O(x=S[c].x + q * H0[h].x, y=S[c].y + q * H0[h].y)
        H.vc = O(x=H.tau.x + f * (H0.vc.x - H0.tau.x), y=H.tau.y + f * (H0.vc.y - H0.tau.y))
        H.z0 = S.stage.z + fr("z0") * H0.z0
        for k in ("c2", "obj", "sa"):                               # ap_centre = H[k] + the hole's own error
            fk, he = fr("ap" if k == "c2" else k), sub(self.ap_centre(k), H[k])
            H[k] = O(x=S[k].x + fk * H0[k].x - he.x, y=S[k].y + fk * H0[k].y - he.y)
        u = unit(H0.cax)
        gs = O(x=(S.gshift.x - H.gs.x) * L_.gsC2, y=(S.gshift.y - H.gs.y) * L_.gsC2)
        H.cax = O(x=S.calign.x + L.cax * u.x - gs.x, y=S.calign.y + L.cax * u.y - gs.y)

    def mis_state(self):
        S, MIS, m = self.S, self.MIS, self.model()
        return {"level": MIS.level,
                "params": {"creep": MIS.creep, "settleV": MIS.settleV, "settleTau": MIS.settleTau, "walk": MIS.walk,
                           "therm": plain(MIS.therm), "hyst": MIS.hyst, "htDrift": MIS.htDrift, "gunDrift": MIS.gunDrift},
                "ishift": S.ishift, "c2_lens_off_axis_um": hyp(m.cax), "intensity_walk_nm_per_unit": self.intensity_walk(m),
                "rotation_centre_mrad": hyp(m.tau), "c2_aperture_off": hyp(m.apE) if S.c2["in"] else None,
                "beam_shift_off": hyp(m.bsE), "eucentric_um": m.zE, "gun_tilt_off": m.gE, "gun_shift_off": hyp(m.gsE)}

    # ------------------------------------------------------------------ calibration to a real instrument
    def apply_calibration(self, a):
        S, CAL, H, LENS = self.S, self.CAL, self.H, self.LENS
        done = []
        if a.get("half_field_nm"):
            CAL.halfField = a["half_field_nm"]
            done.append("field per step")
        if a.get("rotation_deg"):
            CAL.rot = a["rotation_deg"]
            done.append("image rotation per step")
        if "image_shift_moves_picture" in a:
            CAL.imageShift = bool(a["image_shift_moves_picture"])
            done.append("image shift " + ("moves the picture" if CAL.imageShift else "off"))
        if a.get("image_shift_gain") is not None:
            CAL.isGain = float(a["image_shift_gain"])
        if a.get("image_shift_rotation_deg") is not None:
            CAL.isRot = float(a["image_shift_rotation_deg"])
        if a.get("z_couple"):
            CAL.zCouple = O(x=float(a["z_couple"][0] or 0), y=float(a["z_couple"][1] or 0))
            done.append("stage-Z walk")
        if "beam_offset_nm" in a:
            CAL.beamOffset = a["beam_offset_nm"] or None
            done.append(f"beam offsets {len(CAL.beamOffset or {})}")
        if a.get("lens"):
            for k in ("I150", "Kc2", "spotI", "rProbe1", "alpha50"):
                if a["lens"].get(k) is not None:
                    LENS[k] = float(a["lens"][k])
            done.append("condenser")
        if a.get("xo") is not None:
            self.XO = float(a["xo"])
            done.append(f"crossover at intensity {self.XO / 100:.4f}")
        if a.get("half_field_nm") or a.get("rotation_deg"):
            cur = self.MAGS[S.mag].mag if 0 <= S.mag < len(self.MAGS) else 20000
            self.build_mags()
            S.mag = self.mag_index(cur)
        once = CAL.get("calibratedSeed") != self.seed               # a column that was given its state keeps it
        if a.get("aligned") is not None and H and once:             # the column as an operator left it
            f = max(0, float(a["aligned"]))
            for k in ("bs", "cs", "gun", "tau", "os", "gs", "ppx", "ppy", "ds", "vc"):
                if H.get(k):
                    H[k] = O(x=H[k].x * f, y=H[k].y * f)
            # eucentric height: its own residual (Meng 2026-12-08: sharp at Z = 0 at the start), else f
            H.z0 *= float(a["eucentric"]) if a.get("eucentric") is not None else f
            H.proj, S.proj = O(x=0, y=0), O(x=0, y=0)               # projector aligned: image shift 0 is on the axis
            c = self.ap_centre("c2")
            S.c2.x, S.c2.y = c.x, c.y
            done.append(f"aligned column (residual {js_num(f)})")
        if a.get("stig_start_nm") and H and once:                   # objective stigmator at the operator's setting
            v = O(x=float(a["stig_start_nm"][0]), y=float(a["stig_start_nm"][1]))
            H.os = O(x=v.x + H.os.x, y=v.y + H.os.y)
            S.objstig = v
        if a.get("c2_um"):                                          # the C2 aperture the instrument has in
            i = next((i for i, c in enumerate(self.C2S) if c.d == float(a["c2_um"])), -1)
            if i >= 0:
                S.c2["in"], S.c2.size = True, i
                c = self.ap_centre("c2")
                S.c2.x, S.c2.y = c.x, c.y
                done.append(f"C2 {self.C2S[i].n}")
        if H and (a.get("aligned") is not None or a.get("stig_start_nm")):
            CAL.calibratedSeed = self.seed
        if a.get("state"):
            self.set(a["state"])
        self.clear_caches()
        self.sync()
        if done:
            self.log(f"Calibration ({a.get('name') or 'instrument'}): {' · '.join(done)}")
        return {"done": done, "xo": self.XO, "lens": {"I150": LENS.I150, "Kc2": LENS.Kc2, "spotI": LENS.get("spotI") or 0.55},
                "imageShift": CAL.imageShift}

    # ------------------------------------------------------------------ instrument profile
    def instr_has(self, mode):
        return not self.INSTR or mode in (self.INSTR.get("operation_modes") or [])

    def apply_column(self, c):
        """Cs / Cc, energy spread, aperture sizes, camera and stage limits from the instrument's NeXus file / profile."""
        if not c or c.get("error"):
            return
        S, LENS = self.S, self.LENS
        self.COLUMN = c
        if c.get("cs_mm") is not None:
            self.CS = c["cs_mm"] * 1e6
        if c.get("c5_mm") is not None:
            self.C5 = c["c5_mm"] * 1e6
        if c.get("probe_cs_mm") is not None or c.get("probe_c5_mm") is not None:
            self.PCS = c["probe_cs_mm"] * 1e6 if c.get("probe_cs_mm") is not None else None
            self.PC5 = c["probe_c5_mm"] * 1e6 if c.get("probe_c5_mm") is not None else None
        if c.get("cc_mm") is not None:
            LENS.Cc = c["cc_mm"] * 1e6
        if c.get("energy_spread_ev") is not None:
            LENS.dE = c["energy_spread_ev"]
        A = c.get("apertures_um") or {}

        def um(d):
            return f"{js_num(float(f'{d:.4g}'))} µm"

        def interp(table, key, d):                                  # log-diameter interpolation, clamped
            t, x = [(math.log(o["d"]), o[key]) for o in table], math.log(d)
            if x <= t[0][0]:
                return t[0][1]
            if x >= t[-1][0]:
                return t[-1][1]
            for i in range(1, len(t)):
                if x <= t[i][0]:
                    f = (x - t[i - 1][0]) / (t[i][0] - t[i - 1][0])
                    return t[i - 1][1] + f * (t[i][1] - t[i - 1][1])
        if A.get("c2"):
            self.C2S[:] = [O(n=um(d), d=d) for d in A["c2"]]
            S.c2.size = min(S.c2.size, len(self.C2S) - 1)
        if A.get("objective"):
            names = ["Small", "Medium", "Large"] if len(A["objective"]) == 3 else None
            ratio = [{"d": o.d, "k": o.r / o.d} for o in self.AP0.obj]
            self.OBJS[:] = [O(n=(names[i] + " · " if names else "") + um(d), d=d, r=d * interp(ratio, "k", d),
                              ctr=interp(self.AP0.obj, "ctr", d)) for i, d in enumerate(A["objective"])]
            S.obj.size = min(S.obj.size, len(self.OBJS) - 1)
        if A.get("sa"):
            self.SAS[:] = [O(n=um(d), d=d, ctr=interp(self.AP0.sa, "ctr", d)) for d in A["sa"]]
            S.sa.size = min(S.sa.size, len(self.SAS) - 1)
        cam = c.get("camera") or {}
        if cam.get("pixels"):
            self.CETA.native = cam["pixels"]
        if cam.get("pixel_um"):
            self.CETA.pixel_um = cam["pixel_um"]
        lim = c.get("stage_limits") or {}
        if lim.get("z"):
            self.STAGE_LIM.z = [v * 1e6 for v in lim["z"]]
        for ax in ("a", "b"):
            if lim.get(ax):
                self.STAGE_LIM[ax] = [v * 180 / math.pi for v in lim[ax]]
        self.clear_caches()

    def apply_optics(self, o):
        """Magnification steps, camera lengths and the gun name from the instrument profile."""
        key = json.dumps(o, sort_keys=True)
        if not o or key == self.OPTICS_KEY:
            return
        self.OPTICS_KEY = key
        S, mt, changed = self.S, o.get("magnifications") or {}, False
        if any(mt.get(r) is not None and list(mt[r]) != self.MAG_TABLE[r] for r in RANGES):
            cur = self.MAGS[S.mag].mag if 0 <= S.mag < len(self.MAGS) else 20000
            for r in RANGES:
                if mt.get(r) is not None:
                    self.MAG_TABLE[r] = list(mt[r])
            self.build_mags()
            S.mag = self.mag_index(cur)
            changed = True
        if o.get("tem_camera_lengths_mm") and list(o["tem_camera_lengths_mm"]) != self.TEM_CLS:
            self.TEM_CLS = list(o["tem_camera_lengths_mm"])
            changed = True
        if o.get("stem_magnifications") and list(o["stem_magnifications"]) != self.STEM_MAGS:
            cur = self.STEM_MAGS[S.stem.mag]
            self.STEM_MAGS[:] = list(o["stem_magnifications"])
            S.stem.mag = nearest_idx(self.STEM_MAGS, cur)
            changed = True
        if o.get("camera_lengths_mm") and list(o["camera_lengths_mm"]) != self.CLS:
            cur = self.CLS[S.stem.cl]
            self.CLS[:] = list(o["camera_lengths_mm"])
            S.stem.cl = nearest_idx(self.CLS, cur)
            changed = True
        if o.get("stem_convergence_mrad_per_um") and o["stem_convergence_mrad_per_um"] != self.STEM.alphaPerUm:
            self.STEM.alphaPerUm = o["stem_convergence_mrad_per_um"]
            changed = True
        if o.get("gun") and o["gun"] != self.GUN:
            self.GUN = o["gun"]
            changed = True
        if changed:
            self.clear_caches()

    def apply_instrument(self, p):
        if not p or not p.get("operation_modes"):
            return
        S = self.S
        self.INSTR = p
        if p.get("column"):
            self.apply_column(p["column"])
        kv = p.get("high_tension_kv") or [120, 200]
        if S.ht and S.ht not in kv:
            S.ht = max(kv)
        if p.get("optics"):
            self.apply_optics(p["optics"])
        if not self.instr_has("tem_diffraction") and S.mode == "diff":
            S.mode = "img"
        if not self.instr_has("stem") and S.stem.on:
            try:
                self.stem_set_on(False)
            except ValueError:
                pass
        sc = (p.get("detectors") or {}).get("scanning") or []
        S.stem.panther = "BF-S" in sc or "DF-S" in sc
        if not self.det_fitted(S.stem.live) and sc and S.stem.live not in COMPOSITES:
            S.stem.live = sc[0]
        if not self.instr_has("eds"):
            S.stem.eds["in"] = False
        self.log(f"Instrument: {p.get('name')} · {', '.join(p.get('operation_modes') or [])} · {'/'.join(js_num(v) for v in kv)} kV")
        self.sync()

    # ------------------------------------------------------------------ vacuum
    def vacuum(self, now=None):
        """Pressures (Pa), the airlock and the column-valve interlock."""
        S, V = self.S, self.VAC
        now = self.clock() if now is None else now
        col = V.col
        if V.t:
            dt = (now - V.t) / 1000
            if dt >= 0:
                col += (V.spikeIn if V.kind == "in" else V.spikeOut) * math.exp(-dt / V.tau)
        airlock = V.airlock is not None
        ready = col < V.ready and not airlock
        return {"state": "Ready" if ready else "Busy", "ready": ready, "gun_Pa": V.gun * (1 + 0.04 * math.sin(now / 7000)),
                "column_Pa": col, "projection_Pa": V.prj * (1 + 0.05 * math.sin(now / 11000)), "ready_below_Pa": V.ready,
                "airlock": max(0, V.pre - (now - V.airlock) / 1000) if airlock else 0,
                "valves": "Opened" if S.valves else ("Closed" if ready else "NotAllowed"),
                "holder": "in" if S.spec else ("airlock" if airlock else "out")}

    def vac_watch(self):
        """A holder move from any path starts a pump-down; the interlock closes the valves. Also ends the airlock."""
        S, V = self.S, self.VAC
        if V.airlock is not None and self.clock() - V.airlock >= V.pre * 1000:
            # the holder went in when the airlock had pre-pumped, whenever this is first noticed
            V.t, V.kind, V.lastSpec = V.airlock + V.pre * 1000, "in", True
            V.airlock, S.spec = None, True
            self.log("Specimen holder inserted: column pumping down")
        if V.lastSpec is None:
            V.lastSpec = S.spec
        if S.spec != V.lastSpec:
            V.lastSpec, V.t, V.kind = S.spec, self.clock(), "in" if S.spec else "out"
        if S.valves and not self.vacuum()["ready"]:
            S.valves = False
            self.log("Vacuum: column pressure too high, column valves closed (interlock)")

    def holder_toggle(self):
        S, V = self.S, self.VAC
        if S.spec:
            if S.valves:
                S.valves = False
                self.log("Column valves closed before the holder is pulled")
            S.spec = False
            self.log("Specimen holder removed")
            self.sync()
            return
        if V.airlock is not None:
            return
        V.airlock = self.clock()                 # vac_watch() inserts the holder once the airlock has pre-pumped
        self.log("Specimen holder: airlock pre-pumping")
        self.sync()

    # ------------------------------------------------------------------ state access (the page's TEM.get / TEM.set / sync)
    def sync(self):
        S, lim = self.S, self.STAGE_LIM
        self.vac_watch()
        self.ap_mechanisms()
        S.stem.mag, S.stem.cl = clamp(S.stem.mag, 0, len(self.STEM_MAGS) - 1), clamp(S.stem.cl, 0, len(self.CLS) - 1)
        S.dfc, S.dfLM = clamp(S.dfc, -30000, 30000), clamp(S.dfLM, -3e6, 3e6)
        S.spot = clamp(js_round(S.spot), 1, 9)
        S.stage.z = clamp(S.stage.z, lim.z[0], lim.z[1])
        S.stage.a = clamp(S.stage.a or 0, lim.a[0], lim.a[1])
        S.stage.b = clamp(S.stage.b or 0, lim.b[0], lim.b[1])
        if S.tem_cl_mm not in self.TEM_CLS:
            S.tem_cl_mm = min(self.TEM_CLS, key=lambda v: abs(math.log(v / 250)))
        S.mag = clamp(js_round(S.mag or 0), 0, len(self.MAGS) - 1)
        if S.display == "screen":                                   # older scripts: set({display: "screen"})
            S.display, S.screen = "camera", "in"

    def get(self):
        return plain(self.S)

    def set(self, patch):
        patch = patch or {}
        on = bool(patch["stem"]["on"]) if isinstance(patch.get("stem"), dict) and "on" in patch["stem"] else None
        deep_merge(self.S, patch)
        if on is not None:                                  # switching STEM on or off takes the page's stemSetOn
            self.S.stem.on = not on
            self.stem_set_on(on)
        self.sync()

    def feg_snap(self):
        return plain({k: self.S[k] for k in FEG_KEYS})

    def feg_apply(self, state, name):
        deep_merge(self.S, state)
        self.log(f'FEG register "{name}" recalled')
        self.sync()

    def mags(self):
        return [{"mag": m.mag, "sub": m.sub, "R": m.R, "hr": m.hr} for m in self.MAGS]

    def tick(self, t=None):
        """Advance the time-dependent state (drift, hysteresis, vacuum); the page does it once per rendered frame."""
        self.update_realism(self.clock() if t is None else t)
        self.vac_watch()

    # ------------------------------------------------------------------ snapshot for subscribers
    def snapshot(self):
        """Everything a view needs to show this column: plain JSON."""
        D = self.DRIFT
        return {"S": self.get(), "seed": self.seed, "H": plain(self.H), "vacuum": self.vacuum(),
                "drift": {"x": D.x, "y": D.y, "ht": D.ht, "gun": plain(D.gun)}, "hyst": plain(self.HYST),
                "therm": plain(self.THERM), "mis": {"level": self.MIS.level}, "sample": plain(self.SAMPLE),
                "mags": self.mags(), "instrument": (self.INSTR or {}).get("name")}


def cal_get(table, mag):
    """A calibration table keyed by magnification: JSON keys are strings ("20000"), the page indexes them by number."""
    if mag in table:
        return table[mag]
    for k in (str(mag), str(int(mag)) if float(mag).is_integer() else None, repr(float(mag))):
        if k is not None and k in table:
            return table[k]
    return None
