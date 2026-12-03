"""
semcal_analyze: a measurement bundle of sem_calibration.ipynb -> the SEM twin's calibration file.

    python semcal_analyze.py semcal_sem_20261210-101500.zip            # or the bundle folder
        --out ../../vendor/sem-twin/instruments/geminisem_500_calibration.yaml
        --report report.md

Every number in the file names the section and the images it was measured from (`sources`). Conventions:

* image displacements are of the picture's CONTENT, x to the right, y UP, in metres (SmartSEM's AP_PIXEL_SIZE);
* "world" is the twin's specimen frame (sem_twin/imaging.py scan_grid). With scan rotation S (0 when DP_SCAN_ROT is
  Off), stage rotation r, the calibrated sense / offset / mirror, a move D of the scan centre in the world moves the
  content by  T D,   T = -diag(1, m) R(sigma S + rho r + offset).

Needs numpy, OpenCV (cv2), PyYAML, Pillow.
"""

import argparse
import io
import json
import math
import sys
import tempfile
import zipfile
from pathlib import Path

import numpy as np
import yaml
from PIL import Image

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import semcal  # noqa: E402

try:
    import cv2
except ImportError:                     # pragma: no cover
    cv2 = None

E = 1.602176634e-19


# ====================================================================== bundle
class Bundle:
    def __init__(self, path):
        p = Path(path)
        if p.suffix == ".zip":
            self._tmp = tempfile.TemporaryDirectory()
            with zipfile.ZipFile(p) as z:
                z.extractall(self._tmp.name)
            sub = [d for d in Path(self._tmp.name).iterdir() if d.is_dir()]
            p = sub[0]
        self.dir = p
        self.doc = json.loads((p / "bundle.json").read_text(encoding="utf-8"))
        self.meta = self.doc["meta"]
        self.sections = self.doc["sections"]
        self.by_file = {r["file"]: r for r in self.doc["images"]}
        self._cache = {}
        # external-scan bundles (acquire = external): images are 16-bit PNGs of the detector signal in volts, and
        # cover a square of the 1024 x 768 frame at their own pixel size (rec["ext"]["pixel_m"])
        self.external = self.meta.get("acquire") == "external"
        # (low, high) inside which a pixel did not clip: grey levels for Grab, volts for the external scan
        self.unclipped = (-0.98 * semcal.EXT_AI_RANGE, 0.98 * semcal.EXT_AI_RANGE) if self.external else (3, 252)

    def name(self):
        return self.dir.name

    def sec(self, name):
        s = self.sections.get(name) or {}
        return s.get("data") or {}

    def ok(self, name):
        return bool((self.sections.get(name) or {}).get("ok"))

    def img(self, f):
        if f not in self._cache:
            p = self.dir / f
            a = np.load(p) if p.suffix == ".npy" else np.array(Image.open(p))
            if a.ndim == 3:
                a = a[..., 0]
            a = a.astype(np.float64)
            if "ext" in (self.by_file.get(f) or {}):
                a = a / semcal.EXT_PNG_SCALE - semcal.EXT_AI_RANGE       # volts
            self._cache[f] = a
        return self._cache[f]

    def grey(self, f):
        """The image on a grey-level-like scale for thresholds written for 8-bit pictures (external: 1 V = 200)."""
        a = self.img(f)
        return a * 200.0 if "ext" in (self.by_file.get(f) or {}) else a

    def state(self, f):
        return (self.by_file.get(f) or {}).get("state") or {}

    def px(self, f):
        """Pixel size (m) of an image: SmartSEM's AP_PIXEL_SIZE scaled to the saved image width."""
        ext = (self.by_file.get(f) or {}).get("ext")
        if ext and _f(ext.get("pixel_m")):
            return _f(ext["pixel_m"])                 # external scan: its own grid over the frame
        st = self.state(f)
        p = _f(st.get("AP_PIXEL_SIZE"))
        w = _f(st.get("AP_WIDTH"))
        shape = (self.by_file.get(f) or {}).get("shape")
        if w and shape:
            return w / shape[1]
        return p


def _f(v, d=None):
    try:
        return float(v)
    except (TypeError, ValueError):
        return d


def rot(t):
    c, s = math.cos(t), math.sin(t)
    return np.array([[c, -s], [s, c]])


def shift_m(b, f0, f1):
    """Content displacement f0 -> f1 in the image frame (x right, y up), metres, and the peak height."""
    dx, dy, pk = semcal.phase_shift(b.img(f0), b.img(f1))
    p = b.px(f1)
    return np.array([dx * p, -dy * p]), pk


def scan_angle(state):
    """Scan rotation in effect (deg): AP_SCANROTATION when DP_SCAN_ROT is On, else 0."""
    on = str(state.get("DP_SCAN_ROT", "Off")).strip().lower() in ("on", "1", "1.0", "yes")
    return _f(state.get("AP_SCANROTATION"), 0.0) if on else 0.0


def rotation_between(a, b, search=180.0, step=1.0):
    """Rotation (deg, counter-clockwise on screen = positive) that turns image a into b, by search with phase
    correlation on reduced images. Returns (angle, response)."""
    if cv2 is None:
        return None, 0.0
    f = 256.0 / a.shape[1]
    A = cv2.resize(a.astype(np.float32), None, fx=f, fy=f, interpolation=cv2.INTER_AREA)
    B = cv2.resize(b.astype(np.float32), None, fx=f, fy=f, interpolation=cv2.INTER_AREA)
    h, w = A.shape
    win = cv2.createHanningWindow((w, h), cv2.CV_32F)
    c = (w / 2.0, h / 2.0)

    def score(ang):
        M = cv2.getRotationMatrix2D(c, ang, 1.0)
        R = cv2.warpAffine(A, M, (w, h), borderMode=cv2.BORDER_REFLECT)
        (_, _), r = cv2.phaseCorrelate(R, B, win)
        return r

    best = max(np.arange(-search, search + 1e-9, step), key=score)
    for st in (step / 4.0, step / 16.0):
        best = max(np.arange(best - 4 * st, best + 4 * st + 1e-9, st), key=score)
    return float(best), float(score(best))


dir_energy, peak = semcal.dir_energy, semcal.peak


def wedge_power(img, centre_deg, half_deg=22.5, nb=40):
    """Radially binned power spectrum within +-half_deg of a direction (pixel frame)."""
    f = img - img.mean()
    h, w = f.shape
    win = np.outer(np.hanning(h), np.hanning(w))
    P = np.abs(np.fft.fft2(f * win)) ** 2
    fy = np.fft.fftfreq(h)[:, None]
    fx = np.fft.fftfreq(w)[None, :]
    r = np.hypot(fx, fy)
    ang = np.degrees(np.arctan2(fy, fx)) % 180.0
    m = np.abs((ang - centre_deg + 90.0) % 180.0 - 90.0) <= half_deg
    bins = np.linspace(0, 0.5, nb + 1)
    idx = np.digitize(r[m].ravel(), bins)
    pm = P[m].ravel()
    prof = np.array([pm[idx == k].mean() if np.any(idx == k) else np.nan for k in range(1, nb + 1)])
    return 0.5 * (bins[1:] + bins[:-1]), prof


def blur_sigma2(img0, img1):
    """sigma1^2 - sigma0^2 (pixels^2) of a Gaussian blur that turns img0 into img1 (noise removed), averaged over four
    directions so an astigmatic probe counts each direction once."""
    ks = []
    for t in (0.0, 45.0, 90.0, 135.0):
        f, p0 = wedge_power(img0, t)
        _, p1 = wedge_power(img1, t)
        n0, n1 = np.nanmean(p0[-6:]), np.nanmean(p1[-6:])
        s0, s1 = p0 - n0, p1 - n1
        ok = (s0 > 4 * n0) & (s1 > 4 * n1) & (f > 0.01)
        if ok.sum() < 3:
            continue
        y = np.log(s1[ok] / s0[ok])
        x = (2 * math.pi * f[ok]) ** 2
        ks.append(-np.polyfit(x, y, 1)[0])
    return float(np.mean(ks)) if len(ks) >= 2 else None


# ====================================================================== sections
class Analysis:
    def __init__(self, bundle, base_profile=None):
        self.b = bundle
        self.base = base_profile or {}
        self.profile, self.api, self.resp = {}, {}, {}
        self.sources = {}
        self.lines = []
        self.checks = {}
        self.geom = None             # (theta at the stage section's state, mirror, scan sign, stage-r sign, offset)

    def note(self, key, text):
        self.sources[key] = "%s (%s)" % (text, self.b.name())

    def say(self, text):
        self.lines.append(text)

    def run(self):
        for name in ("inventory", "stores_rates", "magnification", "stage_xy", "scan_rotation", "stage_r", "stage_z",
                     "beam_shift", "focus_stig", "aperture_wobble", "stig_centring", "brightness_contrast",
                     "noise_dwell", "detectors", "drift", "resolution", "current_table"):
            fn = getattr(self, "a_" + name)
            if name not in self.b.sections:
                self.say("- **%s**: not measured" % name)
                continue
            try:
                fn()
            except Exception as ex:
                import traceback
                self.say("- **%s**: analysis failed: %s" % (name, ex))
                self.say("```\n%s```" % traceback.format_exc()[-1500:])
        return self

    # ---------------------------------------------------------------- API answers
    def a_inventory(self):
        d = self.b.sec("inventory")
        get = d.get("get", {})
        try:
            sys.path.insert(0, str(HERE.parent.parent / "vendor" / "sem-twin"))
            from sem_twin import catalog as C
            twin_names = set(C.AP) | set(C.DP)
        except Exception:
            twin_names = set()
        ftu = d.get("frame_time_unit") or {}
        unit = ftu.get("unit")
        if unit == "ms":
            self.api.setdefault("get_scale", {})["AP_FRAME_TIME"] = 1000.0
            if "wall_s" in ftu:
                self.note("api.get_scale.AP_FRAME_TIME", "inventory: AP_FRAME_TIME %.4g against one frame of %.2f s"
                          % (ftu["AP_FRAME_TIME"], ftu["wall_s"]))
            else:                                        # external-scan run: no freeze test, unit known from 2026-11-18
                self.note("api.get_scale.AP_FRAME_TIME", "inventory: %s" % ftu.get("from", "unit known"))
        if (get.get("AP_LINE_TIME") or [1])[0] == 0:
            self.api["line_time"] = True
            if unit == "ms":
                self.api["get_scale"]["AP_LINE_TIME"] = 1000.0
        texts, aliases, consts = {}, {}, {}
        val = {k: v[1] for k, v in get.items() if v and v[0] == 0}
        if "DP_AUTO_FUNCTION" in val and str(val["DP_AUTO_FUNCTION"]) != "Off":
            texts["DP_AUTO_FUNCTION"] = {"Off": str(val["DP_AUTO_FUNCTION"])}
        if "DP_VAC_MODE" in val:
            texts["DP_VAC_MODE"] = {"High vacuum": str(val["DP_VAC_MODE"])}
        if "DP_VACSTATUS" in val and "DP_VACSTATUS" not in twin_names:
            aliases["DP_VACSTATUS"] = "DP_VACUUM"
            texts["DP_VACSTATUS"] = {"Vac OK": str(val["DP_VACSTATUS"])}
        if "DP_DETECTOR_CHANNEL" in val and str(val["DP_DETECTOR_CHANNEL"]) == str(val.get("DP_DETECTOR_TYPE")):
            aliases["DP_DETECTOR_CHANNEL"] = "DP_DETECTOR_TYPE"
        skip = {"SV_USER_NAME", "SV_IMAGE_PATH", "SV_OPERATOR"}
        for k, v in val.items():
            if k in twin_names or k in skip or k in aliases or k == "AP_LINE_TIME":
                continue
            if k.startswith("DP_") or k in ("SV_VERSION", "SV_SERIAL_NUMBER", "SV_INSTRUMENT_ID") or k.startswith("AP_STAGE_LOW_") or k.startswith("AP_STAGE_HIGH_"):
                consts[k] = v
        self.api["state_text"], self.api["aliases"], self.api["constants"] = texts, aliases, consts
        self.note("api.state_text", "inventory: state texts SmartSEM answered")
        self.note("api.constants", "inventory: names the twin did not know, with the value SmartSEM answered")
        lim = {k: v for k, v in (d.get("limits") or {}).items() if v and k not in ("AP_MAG", "AP_IPROBE")}
        self.api["limits"] = lim
        self.note("api.limits", "inventory: GetLimits")
        if lim.get("AP_WD"):
            self.profile.setdefault("objective", {}).update(wd_min_mm=lim["AP_WD"][0] * 1e3, wd_max_mm=lim["AP_WD"][1] * 1e3)
        if lim.get("AP_MANUALKV"):
            self.profile.setdefault("eht", {}).update(min_kv=lim["AP_MANUALKV"][0] / 1e3, max_kv=lim["AP_MANUALKV"][1] / 1e3)
        # stage ranges
        stg = {}
        for a, key in (("X", "x_mm"), ("Y", "y_mm"), ("Z", "z_mm"), ("T", "t_deg"), ("R", "r_deg"), ("M", "m_mm")):
            lo, hi = _f(val.get("AP_STAGE_LOW_" + a)), _f(val.get("AP_STAGE_HIGH_" + a))
            if lo is None or hi is None:
                continue
            if hi <= lo:
                self.say("- stage %s: SmartSEM limits %g .. %g (axis locked or not motorised): the twin keeps its own" % (a, lo, hi))
                continue
            f = 1e3 if key.endswith("_mm") else 1.0
            stg[key] = [lo * f, hi * f]
        if stg:
            self.profile["stage"] = dict(self.profile.get("stage", {}), **stg)
            self.note("profile.stage.ranges", "inventory: AP_STAGE_LOW_* / AP_STAGE_HIGH_*")
        known = sum(1 for v in get.values() if v and v[0] == 0)
        self.say("- **inventory**: %d of %d names known, AP_FRAME_TIME in %s, %d state texts, %d aliases, %d constants"
                 % (known, len(get), unit, len(texts), len(aliases), len(consts)))
        self.checks["frame_time_unit"] = unit

    def a_stores_rates(self):
        d = self.b.sec("stores_rates")
        stores = {int(k): v for k, v in (d.get("stores") or {}).items()}
        if stores:
            n = max(stores) + 1
            lst = [stores.get(i) or stores[min(stores, key=lambda k: abs(k - i))] for i in range(n)]
            lst = [s if s.strip() else (stores[i - 1] if i > 0 and stores.get(i - 1) else lst[0]) for i, s in enumerate(lst)]
            self.profile["store_resolutions"] = lst
            start = str(self.b.meta.get("start", {}).get("DP_IMAGE_STORE", lst[0])).replace(" ", "")
            idx = [i for i, s in enumerate(lst) if s.replace(" ", "") == start]
            self.profile["default_store"] = idx[0] if idx else 0
            self.note("profile.store_resolutions", "stores_rates: DP_IMAGE_STORE read back for each index")
        ft = d.get("frame_time") or {}
        dwell, over, rows_out = [], [], []
        for r in range(16):
            pts = []
            for text, rows in ft.items():
                try:
                    w, h = (int(x) for x in text.split("*"))
                except ValueError:                      # a store index SmartSEM answers with an empty name
                    continue
                row = next((x for x in rows if x.get("rate") == r and x.get("frame_s")), None)
                if row:
                    line = _f(row.get("AP_LINE_TIME"))
                    if line is not None and self.checks.get("frame_time_unit") == "ms":
                        line *= 1e-3
                    pts.append((w, h, row["frame_s"], line))
            if not pts:
                break
            W = np.array([p[0] for p in pts], float)
            Lt = np.array([p[2] / p[1] for p in pts])         # frame time per line
            if len(pts) >= 2 and np.ptp(W) > 0:
                k, o = np.polyfit(W, Lt, 1)
            else:
                k, o = Lt[0] / W[0], 0.0
            dwell.append(float(max(k, 1e-9)))
            over.append(float(max(o, 0.0)))
            rows_out.append((r, k, o))
        if dwell:
            self.profile["scan_rate_dwell_s"] = dwell
            self.profile["scan_line_overhead_s"] = over
            self.note("profile.scan_rate_dwell_s", "stores_rates: AP_FRAME_TIME / lines against the store width, per rate")
            self.say("- **scan rates**: dwell %s ns, line overhead %s us" % (
                ", ".join("%.0f" % (x * 1e9) for x in dwell), ", ".join("%.1f" % (x * 1e6) for x in over)))
        shapes = d.get("grab_shapes") or []
        big = [s for s in shapes if s.get("store", "").replace(" ", "") == "2048*1536" and s.get("region", [0])[:4] == [0, 0, 1024, 768]]
        if big and big[0].get("shape"):
            conv = "display_1024" if big[0]["shape"][1] == 2048 else "store"
            self.api["grab_region"] = conv
            self.note("api.grab_region", "stores_rates: Grab(0, 0, 1024, 768) at 2048*1536 saved %s" % big[0]["shape"])
        wall = d.get("wall") or []
        if wall:
            ratio = [np.median(x["wall_s"]) / x["frame_s"] for x in wall if x["frame_s"] > 0.15]
            self.checks["frame_wall_over_readback"] = float(np.median(ratio)) if ratio else None
            if ratio:
                self.say("- frame time: one frame takes %.2f x what AP_FRAME_TIME says (frames above 0.15 s)" % np.median(ratio))
        self.say("- **stores**: %s; Grab region convention: %s" % (", ".join(stores.values()), self.api.get("grab_region")))

    def a_magnification(self):
        d = self.b.sec("magnification")
        rows = [r for r in d.get("mag_sweep", []) if _f(r.get("AP_WIDTH")) and _f(r.get("AP_MAG"))]
        if not rows:
            return
        ref = np.array([_f(r["AP_WIDTH"]) * _f(r["AP_MAG"]) for r in rows])
        refmm = float(np.median(ref) * 1e3)
        spread = float(np.ptp(ref) / np.median(ref))
        m = self.profile.setdefault("magnification", {})
        m["reference_width_mm"] = refmm
        lims = d.get("mag_limits_start")
        if lims:
            m["min"], m["max"] = float(lims[0]), float(lims[1])
        wrows = [r for r in d.get("wd_sweep", []) if _f(r.get("AP_WIDTH")) and _f(r.get("AP_MAG"))]
        if len(wrows) >= 3:
            wd = np.array([_f(r["AP_WD"]) * 1e3 for r in wrows])
            rw = np.array([_f(r["AP_WIDTH"]) * _f(r["AP_MAG"]) * 1e3 for r in wrows])
            k = np.polyfit(wd, rw, 1)[0]
            if abs(k) * np.ptp(wd) > 0.002 * refmm:
                m["reference_width_per_mm_wd"] = float(k)
                m["reference_wd_mm"] = float(np.median(wd))
                m["reference_width_mm"] = float(np.polyval(np.polyfit(wd, rw, 1), np.median(wd)))
            lim_rows = [[_f(r["AP_WD"]), r["mag_limits"][0], r["mag_limits"][1]] for r in wrows if r.get("mag_limits")]
            if lim_rows:
                self.api["mag_limits_vs_wd"] = lim_rows
                self.note("api.mag_limits_vs_wd", "magnification: GetLimits(AP_MAG) at 5 working distances")
        self.note("profile.magnification", "magnification: AP_WIDTH x AP_MAG over %d magnifications (spread %.2g)" % (len(rows), spread))
        self.say("- **magnification**: field width x mag = %.1f mm (twin had %s mm), mag range %s"
                 % (refmm, (self.base.get("magnification") or {}).get("reference_width_mm"), lims))

    # ---------------------------------------------------------------- geometry
    def a_stage_xy(self):
        d = self.b.sec("stage_xy")
        moves = [m for m in d.get("moves", []) if m.get("axis") in ("x", "y")]
        per = {"x": [], "y": []}
        last = {"x": 0, "y": 0}
        rows = []
        for m in moves:
            ax, asked = m["axis"], m["asked_m"]
            v, pk = shift_m(self.b, m["file_before"], m["file_after"])
            sign = 1 if asked > 0 else -1
            rev = last[ax] != 0 and sign != last[ax]
            last[ax] = sign
            rows.append((ax, asked, v, pk, rev, m))
            if not rev and pk > 0.05:
                per[ax].append(v / asked)
        if not per["x"] or not per["y"]:
            raise RuntimeError("too few clean stage moves")
        A = np.column_stack([np.mean(per["x"], axis=0), np.mean(per["y"], axis=0)])
        det = np.linalg.det(A)
        mirror = det < 0
        s = math.sqrt(abs(det))
        R = -np.diag([1.0, -1.0 if mirror else 1.0]) @ A / s
        theta = math.degrees(math.atan2(R[1, 0] - R[0, 1], R[0, 0] + R[1, 1]))
        st = self.b.state(moves[0]["file_after"])
        S, r = scan_angle(st), _f(st.get("stage", {}).get("r"), 0.0)
        # backlash: along the axis' own direction, the reversal moves fall short
        back, scales = [], []
        for ax, asked, v, pk, rev, m in rows:
            unit = A[:, 0 if ax == "x" else 1] / s
            along = float(v @ unit) / s
            if rev:
                back.append(abs(asked) - abs(along))
            elif pk > 0.05:
                scales.append(abs(along) / abs(asked))
        sigma = float(np.std(scales)) if len(scales) > 2 else 0.0
        # rotation sense of the scan rotation from the same +x move at 0 and 30 deg
        sign_rot = None
        for t in d.get("rot_test", []):
            v, pk = shift_m(self.b, t["file_before"], t["file_after"])
            t["_ang"] = math.degrees(math.atan2(v[1], v[0]))
        rt = d.get("rot_test", [])
        if len(rt) == 2:
            dang = (rt[1]["_ang"] - rt[0]["_ang"] + 180) % 360 - 180
            ds = scan_angle(self.b.state(rt[1]["file_after"])) - scan_angle(self.b.state(rt[0]["file_after"]))
            if abs(ds) > 1:
                # content direction of +x is angle(-Mm R(theta) x): it turns by m * dtheta
                sign_rot = float(np.sign(dang * (-1 if mirror else 1) / ds))
                self.checks["scan_rotation_turn_deg"] = [dang, ds]
        sigma_s = sign_rot or 1.0
        self.geom = {"theta_deg": theta, "mirror": mirror, "S": S, "r": r, "sigma": sigma_s, "rho": 1.0}
        self.resp["scan"] = {"rotation_sign": sigma_s, "stage_r_sign": 1.0, "mirror": bool(mirror),
                             "offset_deg": float(((theta - sigma_s * S - r) + 180) % 360 - 180)}
        self.note("response.scan", "stage_xy: content direction of +x / +y stage moves (theta %.1f deg at scan rotation "
                  "%.1f, stage r %.2f), scan rotation 0 -> 30 deg" % (theta, S, r))
        lo, hi = (float(np.percentile(back, 10)), float(np.percentile(back, 90))) if back else (0.0, 0.0)
        self.resp["stage"] = {"scale_mean": s, "scale_sigma": sigma, "backlash_nm": [max(lo * 1e9, 0.0), max(hi * 1e9, 0.0)]}
        self.note("response.stage", "stage_xy: %d moves of %.2f um; scale = picture move / asked move (with SmartSEM's "
                  "pixel size: a field-width error would show here too)" % (len(rows), d.get("step_m", 0) * 1e6))
        # speed
        lg = d.get("long") or []
        if len(lg) >= 2:
            dist = np.array([x["mm"] for x in lg for _ in (0, 1)])
            t = np.array([v for x in lg for v in (x["out_s"], x["back_s"])])
            k, t0 = np.polyfit(dist, t, 1)
            if k > 0:
                self.profile.setdefault("stage", {})["speed_mm_s"] = float(1.0 / k)
                self.note("profile.stage.speed_mm_s", "stage_xy: move time against distance (%.2f s fixed part)" % t0)
                self.checks["stage_move_fixed_s"] = float(t0)
        rb = [abs(m["after"][m["axis"]] - m["target"]) for m in moves if "target" in m]
        self.checks["stage_readback_error_nm"] = float(np.median(rb) * 1e9) if rb else None
        self.say("- **stage x/y**: picture moves %.3f x the asked move (spread %.3f), backlash %.0f-%.0f nm, "
                 "+x/+y turned %.1f deg%s; scan rotation sense %s; speed %s mm/s"
                 % (s, sigma, lo * 1e9, hi * 1e9, theta, " (mirrored)" if mirror else "", sign_rot,
                    "%.2f" % self.profile.get("stage", {}).get("speed_mm_s", float("nan"))))

    def T(self, state):
        g = self.geom or {"theta_deg": 0.0, "mirror": False, "S": 0.0, "r": 0.0, "sigma": 1.0, "rho": 1.0}
        sc = self.resp.get("scan") or {"rotation_sign": 1.0, "stage_r_sign": 1.0, "offset_deg": 0.0, "mirror": False}
        th = sc["rotation_sign"] * scan_angle(state) + sc["stage_r_sign"] * _f((state.get("stage") or {}).get("r"), 0.0) + sc["offset_deg"]
        return -np.diag([1.0, -1.0 if sc["mirror"] else 1.0]) @ rot(math.radians(th))

    def a_scan_rotation(self):
        d = self.b.sec("scan_rotation")
        fr = d.get("frames", [])
        off = next((f for f in fr if f["scan_rot"] == "Off"), None)
        on = [f for f in fr if f["scan_rot"] == "On"]
        if not off or not on:
            return
        out = []
        for f in on:
            a = (f["angle"] + 180) % 360 - 180
            ang, resp = rotation_between(self.b.img(off["file"]), self.b.img(f["file"]), search=180.0, step=2.0)
            if ang is not None:
                out.append((a, ang, resp))
        self.checks["scan_rotation_images"] = out
        good = [(a, g) for a, g, rsp in out if abs(a) > 5 and rsp > 0.05]
        if good:
            k = np.median([g / a for a, g in good])
            self.say("- **scan rotation**: the picture turns %.2f deg per deg of AP_SCANROTATION (images: %s)"
                     % (k, ", ".join("%g->%.1f" % (a, g) for a, g, _ in out)))
            if not (self.resp.get("scan") or {}).get("rotation_sign") or "scan_rotation_turn_deg" not in self.checks:
                mirror = (self.resp.get("scan") or {}).get("mirror", False)
                self.resp.setdefault("scan", {"stage_r_sign": 1.0, "offset_deg": 0.0, "mirror": False})["rotation_sign"] = \
                    float(np.sign(k)) * (-1.0 if mirror else 1.0)
                self.note("response.scan.rotation_sign", "scan_rotation: image rotation against AP_SCANROTATION")

    def a_stage_r(self):
        d = self.b.sec("stage_r")
        fr = d.get("frames", [])
        if len(fr) < 3:
            return
        ref = fr[0]
        res = []
        for f in fr[1:]:
            if abs(f["dr_deg"]) < 1e-6:
                continue
            ang, rsp = rotation_between(self.b.img(ref["file"]), self.b.img(f["file"]), search=3 * abs(f["dr_deg"]) + 2, step=0.5)
            res.append((f["dr_deg"], ang, rsp))
        good = [(a, g) for a, g, r in res if g is not None and r > 0.03]
        if not good:
            return
        k = float(np.median([g / a for a, g in good]))
        mirror = (self.resp.get("scan") or {}).get("mirror", False)
        # twin: content turns by -(rho) * m deg per deg (sense of rotation_between, checked on the twin)
        rho = float(np.sign(k) * (-1.0 if mirror else 1.0))
        self.resp.setdefault("scan", {"rotation_sign": 1.0, "offset_deg": 0.0, "mirror": False})["stage_r_sign"] = rho
        self.note("response.scan.stage_r_sign", "stage_r: picture turned %s for %s deg" % ([round(g, 2) for _, g in good], [a for a, _ in good]))
        self.say("- **stage rotation**: picture turns %.2f deg per deg of stage r" % k)

    def a_stage_z(self):
        d = self.b.sec("stage_z")
        rows = d.get("rows") or []
        if len(rows) < 2:
            return
        z = np.array([r["z"] for r in rows])
        wd = np.array([r["best_wd"] for r in rows])
        k = np.polyfit(z, wd, 1)[0]
        ztop = float(np.median(wd + z) * 1e3)
        self.profile.setdefault("stage", {})["z_top_mm"] = ztop
        self.note("profile.stage.z_top_mm", "stage_z: WD at best focus + stage z at %d heights (dWD/dz = %.3f)" % (len(rows), k))
        self.checks["dwd_dz"] = float(k)
        self.say("- **stage z**: best-focus WD + z = %.3f mm (twin had %s), dWD/dz = %.3f"
                 % (ztop, (self.base.get("stage") or {}).get("z_top_mm"), k))

    def a_beam_shift(self):
        d = self.b.sec("beam_shift")
        per_field = {}
        for ser in d.get("series", []):
            rows = ser["rows"]
            ref = next(r for r in rows if abs(r["step"]) < 1e-9)
            pts = []
            for r in rows:
                if r is ref:
                    continue
                v, pk = shift_m(self.b, ref["file"], r["file"])
                if pk > 0.05:
                    pts.append((r["step"], v))
            if len(pts) < 2:
                continue
            st = np.array([p[0] for p in pts])
            V = np.array([p[1] for p in pts])
            col = np.array([np.polyfit(st, V[:, 0], 1)[0], np.polyfit(st, V[:, 1], 1)[0]])
            per_field.setdefault(ser["field_um"], {})[ser["axis"]] = (col, self.b.state(ref["file"]))
        mats = {}
        for f, cols in per_field.items():
            if "X" in cols and "Y" in cols:
                D = np.column_stack([cols["X"][0], cols["Y"][0]])
                Tm = self.T(cols["X"][1])
                mats[f] = np.linalg.solve(Tm, D) * 1e9          # world nm per %
        if not mats:
            return
        fields = sorted(mats)
        B = mats[fields[0]]
        norms = {f: float(np.linalg.norm(mats[f]) / math.sqrt(2)) for f in fields}
        self.resp["beam_shift_nm_per_pct"] = B.tolist()
        msg = ", ".join("%g um field: %.1f nm/%%" % (f, n) for f, n in norms.items())
        if len(fields) > 1 and abs(math.log(norms[fields[-1]] / norms[fields[0]])) > math.log(1.5):
            self.resp["beam_shift_ref_field_um"] = float(fields[0])
            msg += " (scales with the field)"
        self.note("response.beam_shift_nm_per_pct", "beam_shift: picture move per %% at %s" % msg)
        self.say("- **beam shift**: %s; matrix %s nm/%%" % (msg, np.round(B, 1).tolist()))

    # ---------------------------------------------------------------- optics
    def a_focus_stig(self):
        d = self.b.sec("focus_stig")
        sweeps = d.get("sweeps") or []
        if not sweeps:
            return
        pts = []
        for sw in sweeps:
            wd = [r[0] for r in sw["rows"]]
            E = np.array([dir_energy(self.b.img(r[2])) for r in sw["rows"]])
            p = [peak(wd, E[:, k]) for k in range(4)]
            vx = -(p[0] - p[2]) * 1e6
            vy = -(p[1] - p[3]) * 1e6
            sw["_v"] = [vx, vy]
            pts.append((sw["stig_delta"], [vx, vy]))
        X = np.array([[1.0, a, b] for (a, b), _ in pts])
        Y = np.array([v for _, v in pts])
        coef, *_ = np.linalg.lstsq(X, Y, rcond=None)
        M = coef[1:].T                       # v = v0 + M delta
        v0 = coef[0]
        self.resp["stigmator_sep_um_per_pct"] = M.tolist()
        self.note("response.stigmator_sep_um_per_pct", "focus_stig: line-focus separation (um) per %% from the sharpest "
                  "WD along 0/45/90/135 deg in %d through-focus series" % len(pts))
        self.checks["stig_residual_um_at_start"] = v0.tolist()
        self.say("- **stigmator**: line-focus separation per %% = %s um (start residual %s um)"
                 % (np.round(M, 3).tolist(), np.round(v0, 2).tolist()))
        # convergence angle from the stigmator-0 series
        sw0 = next((s for s in sweeps if abs(s["stig_delta"][0]) < 1e-9 and abs(s["stig_delta"][1]) < 1e-9), None)
        if sw0:
            rows = sw0["rows"]
            wd = np.array([r[0] for r in rows])
            sh = np.array([r[1] for r in rows])
            i0 = int(np.argmax(sh))
            best = peak(wd, sh)
            x, y = [], []
            for r in rows:
                s2 = blur_sigma2(self.b.img(rows[i0][2]), self.b.img(r[2]))
                if s2 is not None and abs(r[0] - best) > 1e-9:
                    px = self.b.px(r[2])
                    x.append((r[0] - best) ** 2)
                    y.append(s2 * px * px)
            if len(x) >= 4:
                dd = np.array([r[0] for r in rows if blur_sigma2(self.b.img(rows[i0][2]), self.b.img(r[2])) is not None
                               and abs(r[0] - best) > 1e-9])
                k = np.polyfit(dd, np.array(y), 2)[0] if len(dd) == len(y) else np.polyfit(x, y, 1)[0]
                if k > 0:
                    alpha = 2 * math.sqrt(k)
                    st = self.b.state(rows[i0][2])
                    a_twin = self._alpha_twin(st)
                    self.checks["alpha_mrad"] = alpha * 1e3
                    if a_twin:
                        self.resp["alpha_scale"] = float(alpha / a_twin)
                        self.note("response.alpha_scale", "focus_stig: blur growth through focus gives alpha %.2f mrad "
                                  "(twin model %.2f mrad at that aperture and WD)" % (alpha * 1e3, a_twin * 1e3))
                    self.say("- **convergence angle**: %.2f mrad (twin model %.2f mrad)" % (alpha * 1e3, (a_twin or 0) * 1e3))

    def _alpha_twin(self, st):
        ob = dict(self.base.get("objective") or {})
        a_ref = _f(ob.get("alpha_mrad_30um_wd5"), 4.0) * 1e-3
        size = _f(st.get("AP_APERTURESIZE"))
        wd = _f(st.get("AP_WD"), 5e-3)
        if not size:
            return None
        return a_ref * (size * 1e6 / 30.0) * (8.0 / (max(wd * 1e3, 0.3) + 3.0))

    def a_aperture_wobble(self):
        d = self.b.sec("aperture_wobble")
        fr = d.get("frames") or []
        w = d.get("wobble_m")
        if len(fr) < 3 or not w:
            return
        X, Y = [], []
        for f in fr:
            v, pk = shift_m(self.b, f["files"][0], f["files"][2])
            if pk < 0.03:
                continue
            X.append([1.0] + list(f["align_delta"]))
            Y.append(v / (2 * w))
        if len(X) < 3:
            return
        coef, *_ = np.linalg.lstsq(np.array(X), np.array(Y), rcond=None)
        K = coef[1:].T
        self.resp["aperture_shift_per_defocus_per_pct"] = K.tolist()
        self.note("response.aperture_shift_per_defocus_per_pct", "aperture_wobble: picture move between WD -+%.0f um "
                  "against aperture alignment" % (w * 1e6))
        self.checks["aperture_offset_shift_at_start"] = coef[0].tolist()
        self.say("- **aperture alignment**: picture move per defocus per %% = %s" % np.round(K, 5).tolist())

    def a_stig_centring(self):
        d = self.b.sec("stig_centring")
        fr = d.get("frames") or []
        if not fr:
            self.say("- **stigmator centring**: not measured (%s)" % "; ".join((self.b.sections.get("stig_centring") or {}).get("notes") or ["no frames"]))
            return
        st_pct = 3.0
        xs, ys = [], []
        for f in fr:
            fl = f["files"]
            vx, _ = shift_m(self.b, fl["x-"], fl["x+"])
            vy, _ = shift_m(self.b, fl["y-"], fl["y+"])
            xs.append((f["stig_align_delta"][0], vx[0] / (2 * st_pct)))
            ys.append((f["stig_align_delta"][1], vy[1] / (2 * st_pct)))
        ks = []
        for pts in (xs, ys):
            a = np.array(pts)
            if np.ptp(a[:, 0]) > 0:
                ks.append(np.polyfit(a[:, 0], a[:, 1], 1)[0])
        if ks:
            kq = float(np.mean(ks))
            self.resp["stig_centring_m_per_pct2"] = kq
            self.note("response.stig_centring_m_per_pct2", "stig_centring: picture move for stigmator -+3 %% against "
                      "stigmator centring (x: %.3g, y: %.3g)" % tuple(ks + ks[:1])[:2])
            self.say("- **stigmator centring**: %.3g m per (%% x %%)" % kq)

    # ---------------------------------------------------------------- signal
    def a_brightness_contrast(self):
        d = self.b.sec("brightness_contrast")
        P = np.arange(2, 98.1, 2.0)

        def quantile_fit(rows, key):
            """Each image's grey-level quantiles against those of the sweep's middle image: offset and slope, from the
            quantiles neither image clips (the picture moves a little between frames; its histogram does not)."""
            if len(rows) < 3:
                return []
            qs = [np.percentile(self.b.img(r["file"]), P) for r in rows]
            ref = qs[len(qs) // 2]
            out = []
            lo, hi = self.b.unclipped
            for r, q in zip(rows, qs):
                ok = (q > lo) & (q < hi) & (ref > lo) & (ref < hi)
                if ok.sum() < 5:
                    continue
                k, c = np.polyfit(ref[ok], q[ok], 1)
                out.append((r[key], float(np.median(q[ok] - ref[ok])), float(k)))
            return out

        bq = quantile_fit(d.get("b_sweep", []), "B")
        cq = quantile_fit(d.get("c_sweep", []), "C")
        bs = [(b_, off) for b_, off, k in bq]
        cs = [(c_, k) for c_, off, k in cq if k > 0]
        bc = {}
        if len(bs) >= 3:
            k = np.polyfit([x[0] for x in bs], [x[1] for x in bs], 1)[0]
            if self.b.external:
                # volts at the NI input per %: the twin's brightness is a fraction of SmartSEM's own grey scale,
                # whose full scale in volts this run does not measure, so it is kept as a check only
                self.checks["extscan_brightness_v_per_pct"] = float(k)
            else:
                bc["brightness_per_pct"] = float(k / 255.0)
        if len(cs) >= 3:
            k = np.polyfit([x[0] for x in cs], np.log2([x[1] for x in cs]), 1)[0]
            if k > 0:
                bc["contrast_doubling_pct"] = float(1.0 / k)
        if bc:
            self.resp["brightness_contrast"] = bc
            self.note("response.brightness_contrast", "brightness_contrast: grey-level quantiles against B (%d images), "
                      "log2 of their spread against C (%d)" % (len(bs), len(cs)))
            self.say("- **brightness / contrast**: %s (twin had 0.02 per %%, doubling every 10 %%)" % bc)
        bl = d.get("blanked") or []
        if bl:
            self.checks["black_level"] = [(r["B"], r["mean"], r["std"]) for r in bl]

    def a_noise_dwell(self):
        d = self.b.sec("noise_dwell")
        rows = d.get("rows") or []
        black = None
        bl = d.get("blanked") or []
        if bl:
            # the long-dwell blanked frame gives the cleaner black level (the short one is noisier)
            black = float(min(bl, key=lambda r: r["std"])["mean"]) if self.b.external else float(np.mean([r["mean"] for r in bl]))
            var0 = float(np.mean([r["std"] ** 2 for r in bl]))
        else:
            var0 = 0.0
        # external scan: the blanked frames were taken at the shortest and the longest dwell, and their noise falls
        # with the dwell; use the blanked variance at each row's own dwell (log-log between the two)
        blk = sorted((r["dwell_s"], r["std"] ** 2) for r in bl if r.get("dwell_s") and r.get("std"))
        out = []
        for r in rows:
            if len(blk) >= 2 and r.get("dwell_s"):
                (d0, v0_), (d1, v1_) = blk[0], blk[-1]
                t = (math.log(r["dwell_s"]) - math.log(d0)) / max(math.log(d1) - math.log(d0), 1e-12)
                var0 = math.exp(math.log(v0_) + t * (math.log(v1_) - math.log(v0_)))
            a, b = self.b.img(r["files"][0]), self.b.img(r["files"][1])
            dx, dy, _ = semcal.phase_shift(a, b)
            b2 = np.roll(np.roll(b, -int(round(dy)), 0), -int(round(dx)), 1)
            m = 16
            lo, hi = self.b.unclipped
            ok = ((a > lo) & (a < hi) & (b2 > lo) & (b2 < hi))[m:-m, m:-m]
            if ok.mean() < 0.2:
                continue
            diff = (a - b2)[m:-m, m:-m][ok]
            var = float(diff.var() / 2.0) - var0
            lvl = float(a[m:-m, m:-m][ok].mean() - (black if black is not None else 0.0))
            st = self.b.state(r["files"][0])
            I = _f(st.get("AP_IPROBE"))
            if "dwell_s" in r:                          # external scan: the samples averaged per pixel
                spp = int(r.get("samples_per_pixel") or 1)
                dwell = r["dwell_s"] * (spp - int(r.get("discard_samples") or 0)) / spp
                key = "%gus" % (r["dwell_s"] * 1e6)
            else:
                w = (self.b.by_file[r["files"][0]]["shape"])
                dwell = r["frame_s"] / (w[0] * w[1])
                key = r["rate"]
            if var > 0 and lvl > 0 and I:
                n = lvl * lvl / var
                out.append((key, dwell, n, n / (I * dwell / E)))
        if out:
            k = float(np.median([o[3] for o in out]))
            det = str(self.b.meta.get("start", {}).get("DP_DETECTOR_TYPE", "InLens"))
            self.resp.setdefault("detected_electrons_per_incident", {})[det] = k
            self.note("response.detected_electrons_per_incident", "noise_dwell: (signal - black)^2 / shot-noise variance "
                      "of frame pairs at %d scan rates, per incident electron (AP_IPROBE x dwell)" % len(out))
            self.checks["noise_rows"] = out
            self.say("- **noise**: %s detects %.3g electrons per incident electron (rates %s)"
                     % (det, k, [o[0] for o in out]))

    def a_detectors(self):
        d = self.b.sec("detectors")
        acc = []
        for r in d.get("names", []):
            if r.get("accepted") and str(r["readback"]) not in acc:
                acc.append(str(r["readback"]))
        idx = {r["index"]: r["readback"] for r in d.get("index", []) if r.get("error") is None and r.get("readback") is not None}
        if acc:
            self.profile["detectors"] = acc
            self.profile["default_detector"] = str(d.get("start") or acc[0])
            self.note("profile.detectors", "detectors: names DP_DETECTOR_TYPE accepted and read back")
        self.checks["detector_index"] = idx
        self.say("- **detectors**: %s; by index: %s" % (acc, idx))

    def a_drift(self):
        d = self.b.sec("drift")
        fr = d.get("frames") or []
        if len(fr) < 4:
            return
        t = np.array([f["since_move_s"] for f in fr])
        pos = [np.zeros(2)]
        for f0, f1 in zip(fr, fr[1:]):
            v, pk = shift_m(self.b, f0["file"], f1["file"])
            pos.append(pos[-1] + v)
        P = np.array(pos) * 1e9                         # nm, image frame
        best = None
        for tau in (5, 10, 20, 30, 45, 60, 90, 120, 200, 400):
            g = tau * (1 - np.exp(-t / tau))
            X = np.column_stack([np.ones_like(t), g, t])
            c, res, *_ = np.linalg.lstsq(X, P, rcond=None)
            r = float(((X @ c - P) ** 2).sum())
            if best is None or r < best[0]:
                best = (r, tau, c)
        r, tau, c = best
        v0 = float(np.hypot(*c[1]))
        steady = c[2]
        resid = P - np.column_stack([np.ones_like(t), tau * (1 - np.exp(-t / tau)), t]) @ c
        inc = np.diff(resid, axis=0)
        dt = float(np.median(np.diff(t)))
        walk = float(inc.std() / math.sqrt(0.05 * dt)) if len(inc) > 2 else 0.15
        Tm = self.T(self.b.state(fr[0]["file"]))
        steady_w = np.linalg.solve(Tm, steady)
        self.resp["drift"] = {"settle_nm_s": v0 * math.exp(-t[0] / tau) if False else v0, "settle_tau_s": float(tau),
                              "steady_nm_s": steady_w.tolist(), "random_nm_s": walk}
        self.note("response.drift", "drift: %d frames over %.0f s after a %.0f um stage move" % (len(fr), t[-1] - t[0], d.get("kick_m", 0) * 1e6))
        self.say("- **drift**: settling %.1f nm/s decaying in %.0f s, steady %s nm/s, random %.2f"
                 % (v0, tau, np.round(steady, 2).tolist(), walk))

    def a_resolution(self):
        d = self.b.sec("resolution")
        res = []
        for f in d.get("frames", []):
            w = edge_width_px(self.b.grey(f["file"]))
            if w:
                res.append((f["field_um"], w * self.b.px(f["file"]) * 1e9, w))
        af = d.get("smartsem_autofocus") or {}
        if af.get("seconds"):
            self.checks["smartsem_autofocus_s"] = af["seconds"]
        if not res:
            return
        fwhm = float(min(r[1] for r in res)) / 0.573      # Gaussian probe: 25-75 % edge rise = 0.573 FWHM
        st = self.b.state(d["frames"][0]["file"])
        self.checks["probe_fwhm_nm_upper_bound"] = fwhm
        kv = _f(st.get("AP_ACTUALKV")) or _f(st.get("AP_MANUALKV"))
        twin = self._probe_twin(st)
        if twin:
            self.resp["probe_scale"] = float(fwhm * 1e-9 / twin)
            self.note("response.probe_scale", "resolution: 25-75 %% edge rise in %s um fields -> probe FWHM <= %.1f nm "
                      "at %.1f kV (twin model %.1f nm)" % ([r[0] for r in res], fwhm, (kv or 0) / 1e3, twin * 1e9))
        self.say("- **resolution**: probe FWHM <= %.1f nm at %.1f kV (edge widths %s nm)"
                 % (fwhm, (kv or 0) / 1e3, [round(r[1], 1) for r in res]))

    def _probe_twin(self, st):
        try:
            sys.path.insert(0, str(HERE.parent.parent / "vendor" / "sem-twin"))
            from sem_twin.column import Column
            prof = dict(self.base)
            for k, v in self.profile.items():
                prof[k] = v
            prof["_calibration"] = {"response": {k: v for k, v in self.resp.items() if k in ("alpha_scale",)}}
            col = Column(prof)
            size = _f(st.get("AP_APERTURESIZE"))
            idx = int(np.argmin([abs(a - size * 1e6) for a in col.apertures_um]))
            return col.probe_size(_f(st.get("AP_ACTUALKV")), _f(st.get("AP_IPROBE")), idx, _f(st.get("AP_WD")))
        except Exception:
            return None

    def a_current_table(self):
        d = self.b.sec("current_table")
        aps = d.get("apertures") or []
        if aps:
            idx = {int(a["index"]): _f(a["size_m"]) for a in aps if _f(a.get("size_m"))}
            n = max(idx) + 1
            sizes = []
            for i in range(n):
                j = i if i in idx else min(idx, key=lambda k: abs(k - i))
                sizes.append(round(idx[j] * 1e6, 3))
            self.profile["apertures_um"] = sizes
            start = d.get("start", {})
            ap0 = _f(start.get("aperture"))
            if ap0 is not None:
                self.profile["default_aperture"] = int(ap0)
            self.note("profile.apertures_um", "current_table: AP_APERTURESIZE for each DP_APERTURE index")
        rows = [r for r in d.get("rows", []) if _f(r.get("AP_IPROBE"))]
        if rows:
            kvs = sorted({r["kv"] for r in rows})
            table = {"kv": kvs}
            for r in rows:
                hc = "On" if str(r["hc_readback"]).strip().lower() in ("on", "1", "1.0", "yes") else "Off"
                key = "%d,%s" % (int(r["aperture"]), hc)
                table.setdefault(key, [None] * len(kvs))[kvs.index(r["kv"])] = _f(r["AP_IPROBE"])
            self.resp["probe_current"] = table
            self.note("response.probe_current", "current_table: AP_IPROBE at %d EHT x %d apertures x high current" % (len(kvs), len(aps)))
            lo = min(_f(r["AP_IPROBE"]) for r in rows)
            hi = max(_f(r["AP_IPROBE"]) for r in rows)
            self.profile["probe_current_A"] = dict((self.base.get("probe_current_A") or {}), min=lo, max=hi)
            self.say("- **probe current**: %.3g ... %.3g A over %d kV x %d apertures" % (lo, hi, len(kvs), len(aps)))
        ramps = d.get("ramps") or []
        tt = []
        for rp in ramps:
            ser = [(t, _f(v)) for t, v in rp["series"] if _f(v) is not None]
            if len(ser) > 2:
                tt.append(ser[-1][0])
        if tt:
            self.checks["kv_change_s"] = float(np.median(tt))


def edge_width_px(img):
    """Median 25-75 % rise distance (pixels) across the strongest edges of an image."""
    if cv2 is None:
        return None
    f = cv2.GaussianBlur(img.astype(np.float32), (0, 0), 0.7)
    gx = cv2.Sobel(f, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(f, cv2.CV_32F, 0, 1, ksize=3)
    mag = np.hypot(gx, gy)
    h, w = f.shape
    m = 12
    core = mag[m:-m, m:-m]
    thr = np.percentile(core, 99.7)
    ys, xs = np.nonzero(core >= thr)
    if len(ys) < 20:
        return None
    sel = np.random.default_rng(0).choice(len(ys), min(400, len(ys)), replace=False)
    widths = []
    s = np.arange(-8, 8.01, 0.25)
    for k in sel:
        y, x = ys[k] + m, xs[k] + m
        g = np.array([gx[y, x], gy[y, x]])
        g /= np.linalg.norm(g) + 1e-9
        px = x + s * g[0]
        py = y + s * g[1]
        prof = cv2.remap(f, px.astype(np.float32)[None, :], py.astype(np.float32)[None, :], cv2.INTER_LINEAR)[0]
        lo, hi = np.median(prof[:8]), np.median(prof[-8:])
        if hi - lo < 10:
            continue
        p = (prof - lo) / (hi - lo)
        try:
            a = s[np.nonzero(p >= 0.25)[0][0]]
            b = s[np.nonzero(p >= 0.75)[0][0]]
        except IndexError:
            continue
        if b > a:
            widths.append(b - a)
    return float(np.median(widths)) if len(widths) > 10 else None


# ====================================================================== output
def analyze(bundle_path, base_profile_path=None, out=None, report=None, fill=()):
    """Analyse one bundle; every bundle in `fill` (analysed the same way) adds the keys the first one lacks
    (a section that was refused or failed there), with its own `sources` entry."""
    b = Bundle(bundle_path)
    base = {}
    bp = Path(base_profile_path) if base_profile_path else HERE.parent.parent / "vendor" / "sem-twin" / "instruments" / "geminisem_500.yaml"
    if bp.exists():
        base = yaml.safe_load(bp.read_text(encoding="utf-8")) or {}
    a = Analysis(b, base).run()
    sv = b.meta.get("sv") or {}
    names, filled = [b.name()], []
    for path in fill or ():
        b2 = Bundle(path)
        a2 = Analysis(b2, base).run()
        for part in ("profile", "api", "resp", "checks"):
            mine, other = getattr(a, part), getattr(a2, part)
            for k, v in other.items():
                if k not in mine:
                    mine[k] = v
                    filled.append("%s.%s" % ({"resp": "response"}.get(part, part), k))
        for k, v in a2.sources.items():
            a.sources.setdefault(k, v)
        names.append(b2.name())
        a.lines.append("\n### Filled in from %s: %s\n" % (b2.name(), ", ".join(filled) or "nothing"))
        a.lines += ["  " + line for line in a2.lines]
    cal = {"calibration": {
        "measured": "%s .. %s, %s, SmartSEM %s" % (b.meta.get("started"), b.meta.get("finished"),
                                                   sv.get("SV_SERIAL_NUMBER"), sv.get("SV_VERSION")),
        "bundle": " + ".join(names), "target": b.meta.get("target"), "acquire": b.meta.get("acquire", "grab"),
        "profile": _clean(a.profile), "api": _clean(a.api), "response": _clean(a.resp),
        "sources": a.sources, "checks": _clean(a.checks)}}
    head = ("# Calibration of the SEM twin to %s (SmartSEM %s), from %s.\n"
            "# Written by calibration/sem/semcal_analyze.py; loaded by vendor/sem-twin/sem_twin/calibration.py when the\n"
            "# instrument profile names this file (calibration: ...). SEM_TWIN_CALIBRATION=off gives the uncalibrated twin.\n"
            "# `sources` says where every number comes from; `checks` holds measured numbers the twin does not use.\n"
            % (sv.get("SV_SERIAL_NUMBER"), sv.get("SV_VERSION"), " + ".join(names)))
    text = yaml.safe_dump(cal, sort_keys=False, allow_unicode=True, width=120, default_flow_style=None)
    if out:
        Path(out).write_text(head + text, encoding="utf-8")
    rep = "# SEM twin calibration: %s\n\n%s\n" % (" + ".join(names), "\n".join(a.lines))
    errs = [(k, v.get("error") or v.get("refused")) for k, v in b.sections.items() if not v.get("ok")]
    if errs:
        rep += "\n## Sections not complete on the microscope (%s)\n\n" % b.name() + "\n".join("- %s: %s" % e for e in errs) + "\n"
    rep = rep.replace(str(HERE.parent.parent) + "\\", "").replace(str(HERE.parent.parent) + "/", "")   # no local paths
    if report:
        Path(report).write_text(rep, encoding="utf-8")
    return {"cal": cal, "text": rep, "yaml": head + text}


def _clean(v):
    """JSON-able, floats to 6 significant digits (the file stays readable)."""
    v = semcal._jsonable(v)
    if isinstance(v, float):
        return float("%.6g" % v)
    if isinstance(v, dict):
        return {k: _clean(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_clean(x) for x in v]
    return v


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("bundle")
    ap.add_argument("--profile", help="the twin's uncalibrated profile (default: geminisem_500.yaml in the repository)")
    ap.add_argument("--out", help="calibration YAML to write")
    ap.add_argument("--report", help="Markdown report to write")
    ap.add_argument("--fill", nargs="*", default=(), help="more bundles: they add what the first bundle did not measure")
    a = ap.parse_args(argv)
    r = analyze(a.bundle, a.profile, a.out, a.report, fill=a.fill)
    print(r["text"])


if __name__ == "__main__":
    main()
