"""
Automatic focus + stigmation, brightness / contrast and aperture alignment on the external scan.

The three routines are ports of the notebooks in Simple_GUI (2026-11-18), with the same settings and the same
safety clamps; only the plumbing differs (frames come from the twin's scan generator, values go through the
twin's API or, in real-microscope mode, through SmartSEM):

    focus / stigmation    Autofocus_mapfost_extscan.ipynb    MAPFoSt estimate from an image pair at WD -T / +T,
                                                              NA and response matrix J calibrated, damped correction
    brightness / contrast Auto_brightness_contrast.ipynb     histogram inside 0..255 grey; rule steps while clipped,
                                                              then Newton steps with a measured 2x2 sensitivity
    aperture alignment    Aperture_alignment_extscan.ipynb   wobble shift between focus -d / +d, per-axis scans,
                                                              zero crossing from a Theil-Sen line

One routine runs at a time, in its own thread. It can be aborted between frames; on abort or error the values it
changed are put back. While it runs, the scan generator takes only the frames the routine asks for.
"""

import collections
import json
import math
import sys
import threading
import time
import types
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
NOTEBOOK_DATA = Path(r"C:\Main\Projects\2024_Timepix\Simple_GUI\data")     # calibrations saved by the notebooks


class Aborted(Exception):
    pass


# ============================================================================================== settings
FOCUS = dict(nx=512, dwell_s=4e-6, samples_per_pixel=2, discard_samples=1, flyback_nx=4,      # scan (notebook 1)
             settle_s=0.3, max_change_um=100.0, stig_max_change=10.0,
             # the working distance may be changed by 100 um or 12 T, whichever is more (at low magnification T is
             # tens of um and 100 um would be only a few steps), never by more than 1 mm
             max_change_T=12.0, max_change_cap_um=1000.0,
             step_min_T=0.5, step_grow=1.6,  # steps in one direction grow until a pair shows the other side
             na=0.004, radial_aperture=0.25, crop_margin=100,
             na_offsets=(-2.0, -1.0, 0.0, 1.0, 2.0), na_rounds=3, stig_probe=1.0,
             gain=0.8, max_iter=18, max_step_stig=2.0,
             # everything about focus is in units of T, the focus step of the image pair (400 pixels / 0.01, about
             # 1.6 depths of field), so the routine behaves the same at every magnification
             tol_focus_T=0.1, tol_astig_T=0.03, astig_sigma=3.0, max_step_focus_T=3.0,
             far_T=1.5,                      # equally sharp pair and an estimate larger than this: far from focus
             ratio_min=0.04,                 # |ln(sharpness +T / sharpness -T)| above which the pair shows a side
             ratio_tol=0.08,                 # ... below which the focus is good (about 0.08 T, a fifth of the depth of field)
             ratio_slope=-1.0,               # ln ratio per T of defocus near focus, until calibration has measured it
             peak_min=1.05,                  # see _autofocus: image between the pair vs. the pair (twin: 1.12-1.17 in focus
                                             # at 24.5k-100k, 0.92-0.98 far from focus)
             coarse_step_T=2.0, coarse_grow=1.6, coarse_max_T=8.0,
             worse=0.90,                     # end sharpness below this fraction of the start: put everything back
             # How much the checks below give way, 0 (as written) to 3. A caller that failed raises it one step at a
             # time: on a place with little structure two frames of the same focus differ by more than a tenth, and
             # a focus that had not changed is refused at level 0 (seen on the microscope: x 0.87, x 0.82).
             leniency=0,
             step_worse=0.95,                # pair sharpness below this fraction after a step: take the step back
             # calibration is only kept if its numbers are plausible
             noise_repeats=3, min_response_sigma=5.0, j00_range=(0.25, 4.0))
BC = dict(nx=256, dwell_s=4e-6, samples_per_pixel=2, discard_samples=1, flyback_nx=4,
          settle_s=0.2, limits=(0.0, 100.0), max_change=40.0, brightness_sign=+1,
          noise_filter=3, p_lo=0.0, p_hi=100.0, target_fill=0.80, tol_center=0.02, tol_fill=0.05, clip_frac=0.0,
          probe_b=2.0, probe_c=2.0, max_step_b=6.0, max_step_c=6.0, desat_b=2.0, desat_c=2.0, gain=0.8,
          max_iter=20, ext_clip_tol=3.0)
APERTURE = dict(nx=256, dwell_s=15e-6, samples_per_pixel=4, discard_samples=1, flyback_nx=4,
                focus_settle_s=0.3, focus_max_change_um=100.0, delta_candidates_um=(2, 5, 10, 20, 40),
                min_corr_rel=0.6, settle_s=0.3, max_change=10.0,
                half_range=5.0, points=7, rounds=4, shrink=0.5, min_half_range=0.5, max_extrapolate=0.5,
                min_response=4.0, n_avg=3, tol_px_min=0.2, max_shift_px=60, verify_fractions=(0.25, 0.5, 1.0),
                n_verify=3)


STAGE = dict(nx=256, dwell_s=8e-6, samples_per_pixel=4, discard_samples=1, flyback_nx=4,
             step_fraction=0.12, max_step_um=20.0, settle_s=0.8, rotation_test_deg=15.0)


def _mapfost():
    try:
        import requests  # noqa: F401  (mapfost imports it only for its own installation test)
    except ImportError:
        sys.modules["requests"] = types.ModuleType("requests")
    import mapfost.mapfost as mf
    return mf


def sharpness(im):
    """How sharp an image is, for comparing images of the same place taken with the same detector settings (only
    ratios of it are used): the variance of its Laplacian after a slight blur, which keeps pixel noise from
    counting as detail."""
    from scipy import ndimage as ndi
    return float(ndi.gaussian_laplace(np.asarray(im, float), 1.5).var())


def _prep(im, blur):
    from scipy import ndimage as ndi
    from scipy.signal import windows
    im = ndi.gaussian_filter(np.asarray(im, float), blur)
    im -= im.mean()
    return im * np.outer(windows.hann(im.shape[0]), windows.hann(im.shape[1]))


# Options of the focus routines ("focus", "focus_only", "focus_coarse", "focus_calibrate"), for a person or an agent:
# TwinAuto("focus", {"coarse": True, "range_um": 400}). name: (setting it replaces, lowest, highest, what it does).
FOCUS_OPTIONS = {
    "range_um": (None, 5.0, 2000.0, "how far the working distance may be changed from the start, in um "
                                    "(default: 100 um or 12 T, whichever is more, at most 1000)"),
    "coarse": (None, 0, 1, "true: first a coarse search (one frame at each of a row of working distances, go to the "
                           "sharpest), then the fine routine. For a start far from focus or an unknown specimen height"),
    "coarse_range_um": (None, 5.0, 2000.0, "half width of the coarse search around the current working distance, in um "
                                           "(default: range_um)"),
    "coarse_points": (None, 5, 61, "frames of the coarse search (default: spacing of 1.5 T, between 7 and 41 frames)"),
    "pair_T_scale": (None, 0.25, 4.0, "multiplies T, the defocus between the two images of a pair (default 1). Larger "
                                      "if the pair's sharpness ratio answers weakly (coarse specimen, large depth of field)"),
    "max_iter": ("max_iter", 1, 60, "most image pairs of the fine routine (default 18)"),
    "max_step_T": ("max_step_focus_T", 0.2, 10.0, "largest focus step, in T (default 3)"),
    "step_min_T": ("step_min_T", 0.05, 5.0, "first focus step while only one side of the focus has been seen, in T (default 0.5)"),
    "step_grow": ("step_grow", 1.0, 3.0, "factor by which steps in the same direction grow (default 1.6)"),
    "tol_focus_T": ("tol_focus_T", 0.01, 1.0, "focus tolerance, in T (default 0.1)"),
    "tol_astig_T": ("tol_astig_T", 0.005, 1.0, "astigmatism tolerance, in T (default 0.03)"),
    "stig_gain": ("gain", 0.1, 1.0, "fraction of the computed stigmator correction that is applied (default 0.8)"),
    "max_step_stig": ("max_step_stig", 0.1, 5.0, "largest stigmator step, in % (default 2)"),
    "stig_range": ("stig_max_change", 0.5, 20.0, "how far the stigmators may be changed from the start, in % (default 10)"),
    "settle_s": ("settle_s", 0.0, 5.0, "wait after each change, in s (default 0.3)"),
    "dwell_s": ("dwell_s", 5e-7, 5e-5, "pixel dwell time of the routine's frames, in s (default 4e-6)"),
    "leniency": ("leniency", 0, 3, "how far the acceptance checks give way: 0 as designed (default), 1 a little, 2, 3 "
                                   "most. Raise it by one after a failure on a place with little structure"),
}


def lenient(c):
    """The three acceptance limits at the caller's leniency (0 strict ... 3): the end sharpness that is still kept, as
    a fraction of the start; the weakest answer of the image pair to focus that a calibration keeps; and the gain
    below which a run that did not converge is refused."""
    level = min(max(int(round(c.get("leniency", 0) or 0)), 0), 3)
    return {"worse": c["worse"] - 0.10 * level, "slope": (-0.08, -0.05, -0.03, -0.02)[level], "gain": (1.05, 0.97, 0.90, 0.80)[level],
            "off_focus": (0.25, 0.35, 0.45, 0.55)[level]}


def focus_config(options):
    """(settings, extras) for a focus routine from the caller's options; ValueError names what is wrong."""
    cfg = dict(FOCUS)
    opt = {"coarse": False, "coarse_range_um": None, "coarse_points": None, "range_um": None, "pair_T_scale": 1.0}
    for k, v in (options or {}).items():
        if k not in FOCUS_OPTIONS:
            raise ValueError("unknown option %r. Options: %s" % (k, ", ".join(FOCUS_OPTIONS)))
        key, lo, hi, _ = FOCUS_OPTIONS[k]
        if k == "coarse":
            opt[k] = v in (True, 1, "1", "true", "True", "yes", "on")
            continue
        try:
            v = float(v)
        except (TypeError, ValueError):
            raise ValueError("option %s: %r is not a number" % (k, v))
        if not lo <= v <= hi:
            raise ValueError("option %s = %g is outside %g ... %g" % (k, v, lo, hi))
        if k in ("max_iter", "coarse_points", "leniency"):
            v = int(round(v))
        if key:
            cfg[key] = v
        else:
            opt[k] = v
    return cfg, opt


# ============================================================================================== the tuner
class Tuner:
    def __init__(self, twin):
        self.twin = twin
        self.state, self.task, self.error, self.result = "idle", "", None, ""
        self.lines = collections.deque(maxlen=300)
        self._thread = None
        self._abort = threading.Event()
        self._cal = {}
        self.F, self.opt = focus_config(None)                 # settings of the focus routines for this run
        self.data = {}                                        # numbers of the last run, for scripts and agents

    # ------------------------------------------------------------------ plumbing
    @property
    def backend(self):
        return "sem" if self.twin.real_mode else "twin"

    def say(self, text):
        self.lines.append(time.strftime("%H:%M:%S  ") + str(text))

    def get(self, name):
        code, value = (self.twin.real.Get(name) if self.twin.real_mode else self.twin.Get(name))[:2]
        if code != 0:
            raise RuntimeError("Get %s returned %s" % (name, code))
        return float(value)

    def set(self, name, value):
        code = (self.twin.real.Set(name, float(value)) if self.twin.real_mode else self.twin.Set(name, float(value)))[0]
        if code != 0:
            why = self.twin.real.message if self.twin.real_mode else ""
            raise RuntimeError("Set %s = %g was refused (code %s) %s" % (name, value, code, why))

    def wait(self, seconds):
        """Settling time after a change: real time on the microscope, scaled on the twin."""
        seconds = seconds if self.twin.real_mode else seconds * min(self.twin.time_scale, 1.0)
        if self._abort.wait(max(seconds, 0.0)):
            raise Aborted()

    def frame(self, cfg, detector=None):
        """One external-scan frame with this routine's scan settings: the image of one detector, in volts."""
        if self._abort.is_set():
            raise Aborted()
        ext = self.twin.ext
        params = dict(nx=cfg["nx"], ny=cfg["nx"], dwell_s=cfg["dwell_s"], samples_per_pixel=cfg["samples_per_pixel"],
                      discard_samples=cfg["discard_samples"], flyback_nx=cfg["flyback_nx"])
        images, _ = ext.request_frame(params)
        names = list(ext.detectors())
        detector = detector or self.detector
        return np.asarray(images[names.index(detector)], float)

    def pixel_um(self, cfg):
        ext = self.twin.ext
        p = dict(ext.params, nx=cfg["nx"], ny=cfg["nx"])
        return ext.derived(p)["pixel_m"] * 1e6

    # ------------------------------------------------------------------ calibration file
    def _cal_path(self):
        return ROOT / ("autotune_%s.json" % self.backend)

    def cal(self):
        if self._cal.get("_backend") != self.backend:
            data = {}
            try:
                data = json.loads(self._cal_path().read_text(encoding="utf-8"))
            except Exception:
                if self.backend == "sem":
                    data = self._notebook_calibration()
            if "grey_map" not in data and self.backend == "twin":
                from .extscan import VIDEO_V
                lo, hi = VIDEO_V                            # the twin's video signal: grey = (V - lo) / (hi - lo) * 255
                data["grey_map"] = {"a": 255.0 / (hi - lo), "b": -lo * 255.0 / (hi - lo), "source": "twin video levels"}
            data["_backend"] = self.backend
            self._cal = data
        return self._cal

    def _save_cal(self):
        data = {k: v for k, v in self._cal.items() if not k.startswith("_")}
        self._cal_path().write_text(json.dumps(data, indent=1), encoding="utf-8")

    def _notebook_calibration(self):
        """First use on the microscope: what the notebooks measured (grey map, NA, response matrix)."""
        data = {}
        try:
            maps = sorted(NOTEBOOK_DATA.glob("auto_bc_*/ext_grey_mapping.json"))
            good = [m for m in maps if json.loads(m.read_text()).get("consistent")]
            if good:
                m = json.loads(good[-1].read_text())
                data["grey_map"] = {"a": m["a"], "b": m["b"], "source": str(good[-1]), "date": m.get("date")}
        except Exception:
            pass
        try:
            runs = sorted(NOTEBOOK_DATA.glob("autofocus_*/J_calibration.npz"))
            if runs:
                z = np.load(runs[-1])
                data["focus"] = {"na": float(z["NA"]), "J": np.asarray(z["J"], float).tolist(), "pix_um": None,
                                 "source": str(runs[-1]), "date": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(runs[-1].stat().st_mtime))}
        except Exception:
            pass
        return data

    # ------------------------------------------------------------------ running
    @property
    def running(self):
        return self._thread is not None and self._thread.is_alive()

    def start(self, task, options=None):
        tasks = {"stage_calibrate": self._stage_calibrate, "click_move": lambda: self._click_move(options or {}),
                 "focus_calibrate": self._focus_calibrate, "focus": lambda: self._autofocus(True),
                 "focus_only": lambda: self._autofocus(False), "focus_coarse": self._focus_coarse,
                 "bc": self._auto_bc, "aperture": self._aperture}
        if task not in tasks:
            return "unknown routine %r" % task
        if self.running:
            return "%s is still running" % self.task
        try:
            cfg, opt = focus_config(options if task.startswith("focus") else None)
        except ValueError as ex:
            return str(ex)
        self.F, self.opt, self.data = cfg, opt, {}
        self._abort.clear()
        self.state, self.task, self.error, self.result = "running", task, None, ""
        self.lines.clear()
        self._thread = threading.Thread(target=self._run, args=(tasks[task],), daemon=True, name="autotune")
        self._thread.start()
        return None

    def abort(self):
        self._abort.set()

    def _run(self, routine):
        ext = self.twin.ext
        started_scan = not ext.running
        try:
            ext.hold = True                                   # only the frames this routine asks for
            if started_scan:
                self.say("starting the external scan")
                ext.start()
                t0 = time.time()
                while not ext.session_open and ext.running and time.time() - t0 < 20:
                    time.sleep(0.05)
                if not ext.session_open:
                    raise RuntimeError("the external scan did not start: %s" % (ext.error or "no answer"))
            self.detector = ext.view if ext.view != "both" else list(ext.detectors())[0]
            self.say("detector: %s" % self.detector)
            routine()
            self.state = "done"
        except Aborted:
            self.state, self.error = "aborted", "aborted - values put back"
            self.say("ABORTED")
        except Exception as ex:
            self.state, self.error = "failed", "%s: %s" % (type(ex).__name__, str(ex).splitlines()[0] if str(ex) else "")
            self.say("FAILED: " + self.error)
        finally:
            ext.hold = False
            if started_scan:                                  # back to the internal scan it was in before
                ext.stop()
                try:
                    (self.twin.real if self.twin.real_mode else self.twin).Execute("CMD_UNFREEZE_ALL")
                except Exception:
                    pass
                self.say("external scan stopped again (this routine had started it); SmartSEM is scanning")

    def status(self):
        cal = self.cal()
        f, g = cal.get("focus"), cal.get("grey_map")
        return {"state": self.state, "task": self.task, "running": self.running, "error": self.error,
                "result": self.result, "lines": list(self.lines)[-60:], "data": self.data,
                "focus_options": {k: {"min": v[1], "max": v[2], "what": v[3]} for k, v in FOCUS_OPTIONS.items()},
                "stage_map": cal.get("stage_map"),
                "focus_calibrated": bool(f),
                "focus_calibration": ("NA %.5f, %s" % (f["na"], f.get("date") or "")) if f else "none - press Calibrate at a hand-focused state",
                "grey_map": ("grey = %.1f x V %+.1f" % (g["a"], g["b"])) if g else "none"}

    # ================================================================== 0. click-to-move: image <-> stage
    def get_text(self, name):
        code, value = (self.twin.real.Get(name) if self.twin.real_mode else self.twin.Get(name))[:2]
        if code != 0:
            raise RuntimeError("Get %s returned %s" % (name, code))
        return str(value)

    def _stage_pos(self):
        r = (self.twin.real if self.twin.real_mode else self.twin).GetStagePosition()
        if int(r[0]) != 0:
            raise RuntimeError("the stage position could not be read")
        return [float(v) for v in r[1:7]]

    def _stage_go(self, x, y):
        p = self._stage_pos()
        code = (self.twin.real if self.twin.real_mode else self.twin).MoveStage(x, y, p[2], p[3], p[4], p[5])
        if code != 0:
            why = self.twin.real.message if self.twin.real_mode else ""
            raise RuntimeError("the stage move was refused (code %s) %s" % (code, why))
        t0 = time.time()
        while time.time() - t0 < 30:
            if self._abort.wait(0.1):
                raise Aborted()
            if self.get_text("DP_STAGE_IS") == "Idle":
                break
        self.wait(STAGE["settle_s"])

    @staticmethod
    def _displacement(ref, moved):
        """How far the features moved from `ref` to `moved`: (to the right, downwards) in px."""
        from skimage.registration import phase_cross_correlation
        s, _, _ = phase_cross_correlation(_prep(ref, 2.0), _prep(moved, 2.0), upsample_factor=20, normalization=None)
        return -np.asarray(s[::-1], float)              # the function returns the shift that undoes the movement

    def _stage_response(self, axis, step, start, pix_m):
        """Image displacement (m: right, down) per metre of stage travel along one axis; the stage is put back."""
        ref = self.frame(STAGE)
        try:
            self._stage_go(start[0] + (step if axis == 0 else 0.0), start[1] + (step if axis == 1 else 0.0))
            reached = self._stage_pos()
            moved = self.frame(STAGE)
        finally:
            self._stage_go(start[0], start[1])
        travel = reached[axis] - start[axis]
        if abs(travel) < 0.2 * abs(step):                # the read-back did not follow: trust the command
            travel = step
        d = self._displacement(ref, moved) * pix_m
        self.say("stage %s %+.3f um -> image moved (%+.3f right, %+.3f down) um"
                 % ("XY"[axis], travel * 1e6, d[0] * 1e6, d[1] * 1e6))
        return d / travel

    def _click_move(self, opt):
        """Bring the point at image offset (u right, d down; metres) to the centre: move the stage by the calibrated
        directions, look how far the image really moved, and correct the remainder (stage backlash)."""
        import math
        cm = self.cal().get("stage_map")
        if not cm:
            raise RuntimeError("click-to-move is not calibrated (Stage tab, Calibrate)")
        u, d, limit = float(opt["u"]), float(opt["d"]), float(opt.get("max_um", 20.0)) * 1e-6
        A = np.asarray(cm["A"], float)
        U, _, Vt = np.linalg.svd(A)
        Q = U @ Vt                                         # directions only: nearest rotation / mirror, scale 1
        now = self.get("AP_SCANROTATION") if self.get_text("DP_SCAN_ROT") == "On" else 0.0
        if abs(now - cm["theta0"]) > 1 and not cm.get("sign"):
            raise RuntimeError("scan rotation changed since the calibration: calibrate again")
        a = -math.radians(now - cm["theta0"]) * (cm.get("sign") or 0)
        R = np.array([[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]])

        def stage_for(image_move):                         # image displacement wanted -> stage move
            return Q.T @ (R @ np.asarray(image_move, float))

        ext = self.twin.ext
        pix = ext.derived()["pixel_m"]
        field = pix * min(ext.params["nx"], ext.params["ny"])
        names = list(ext.detectors())

        def frame():
            if self._abort.is_set():
                raise Aborted()
            images, _ = ext.request_frame(None)
            return np.asarray(images[names.index(self.detector)], float)

        want = np.array([-u, -d])                          # the image has to move by this
        first = stage_for(want)
        if np.hypot(*first) > limit:
            raise RuntimeError("%.2f um is more than the click-to-move limit of %g um" % (np.hypot(*first) * 1e6, limit * 1e6))
        check = np.hypot(*want) <= 0.35 * field            # further than that the two frames overlap too little
        ref = frame() if check else None
        remaining, total = want.copy(), np.zeros(2)
        for attempt in range(3):
            move = stage_for(remaining)
            pos = self._stage_pos()
            self._stage_go(pos[0] + move[0], pos[1] + move[1])
            total += move
            if not check:
                self.say("stage moved (%+.2f, %+.2f) um, not verified: the click was more than 35 %% of the field away"
                         % (move[0] * 1e6, move[1] * 1e6))
                break
            got = self._displacement(ref, frame()) * pix
            remaining = want - got
            self.say("move %d: stage (%+.2f, %+.2f) um -> image moved (%+.2f, %+.2f) um of (%+.2f, %+.2f); %.2f um left"
                     % (attempt + 1, move[0] * 1e6, move[1] * 1e6, got[0] * 1e6, got[1] * 1e6, want[0] * 1e6, want[1] * 1e6,
                        np.hypot(*remaining) * 1e6))
            if np.hypot(*remaining) < max(1.5 * pix, 0.02 * field):
                break
            if np.hypot(*remaining) > max(1.0e-6, 0.5 * np.hypot(*want)):
                self.say("the image did not follow as expected (repeating pattern?): no further correction")
                break
        left = np.hypot(*remaining) * 1e6 if check else float("nan")
        self.result = ("stage moved X %+.2f um, Y %+.2f um" % (total[0] * 1e6, total[1] * 1e6) +
                       (" · %.2f um from the centre" % left if check else " · not verified"))
        self.say(self.result)

    def _stage_calibrate(self):
        """Measures how the image moves when the stage moves (2 x 2 matrix), and which way scan rotation turns the
        image, so that a click can be turned into the stage move that centres it."""
        c = STAGE
        pix_m = self.pixel_um(STAGE) * 1e-6
        field = pix_m * c["nx"]
        step = min(field * c["step_fraction"], c["max_step_um"] * 1e-6)
        start = self._stage_pos()
        rot_on = self.get_text("DP_SCAN_ROT") == "On"
        angle0 = self.get("AP_SCANROTATION")
        theta0 = angle0 if rot_on else 0.0
        self.say("field %.2f um, test step %.3f um | stage (%.4f, %.4f) mm | scan rotation %s"
                 % (field * 1e6, step * 1e6, start[0] * 1e3, start[1] * 1e3, ("%.1f deg" % theta0) if rot_on else "off"))
        setter = self.twin.real if self.twin.real_mode else self.twin
        try:
            ax = self._stage_response(0, step, start, pix_m)
            ay = self._stage_response(1, step, start, pix_m)
            A = np.array([[ax[0], ay[0]], [ax[1], ay[1]]])           # image (right, down) = A . stage (x, y)
            det = float(np.linalg.det(A))
            scale = float(np.sqrt(abs(det)))
            self.say("A = %s | scale %.2f (1 = stage read-out and pixel size agree) | %s"
                     % (np.round(A, 3).tolist(), scale, "mirrored" if det < 0 else "not mirrored"))
            if not np.isfinite(det) or scale < 0.2 or scale > 5 or np.linalg.cond(A) > 10:
                raise RuntimeError("the image did not follow the stage in a usable way (scale %.2f): choose an area "
                                   "with clear features and a field of a few um or more" % scale)
            # which way does scan rotation turn the image? the same stage step at a second rotation angle
            sign = 0
            try:
                test = theta0 + c["rotation_test_deg"] if theta0 + c["rotation_test_deg"] < 360 else theta0 - c["rotation_test_deg"]
                setter.Set("DP_SCAN_ROT", "On")
                self.set("AP_SCANROTATION", test)
                self.wait(c["settle_s"])
                bx = self._stage_response(0, step, start, pix_m)
                turned = np.degrees(np.arctan2(ax[0] * bx[1] - ax[1] * bx[0], ax[0] * bx[0] + ax[1] * bx[1]))
                want = test - theta0
                if abs(abs(turned) - abs(want)) < 6:
                    sign = 1 if turned * want > 0 else -1
                self.say("scan rotation %+.0f deg turned the image by %+.1f deg -> %s"
                         % (want, turned, {1: "same sense", -1: "opposite sense", 0: "unclear"}[sign]))
            finally:                                      # scan rotation exactly as it was found
                self.set("AP_SCANROTATION", angle0)
                setter.Set("DP_SCAN_ROT", "On" if rot_on else "Off")
        except BaseException:
            try:
                self._stage_go(start[0], start[1])
            except Exception:
                pass
            raise
        self.cal()["stage_map"] = {"A": A.tolist(), "theta0": float(theta0), "rot_on": bool(rot_on), "sign": int(sign),
                                   "scale": scale, "pix_nm": pix_m * 1e9, "date": time.strftime("%Y-%m-%dT%H:%M:%S")}
        self._save_cal()
        self.result = ("click-to-move calibrated: scale %.2f, %s, scan rotation sense %s"
                       % (scale, "mirrored" if det < 0 else "not mirrored", {1: "+", -1: "-", 0: "unknown"}[sign]))
        self.say(self.result)

    # ================================================================== 1. focus and stigmation (MAPFoSt)
    def _focus_state(self):
        return np.array([self.get("AP_WD") * 1e6, self.get("AP_STIG_X"), self.get("AP_STIG_Y")])

    def _focus_set(self, u, what="all"):
        c = self.F
        span = getattr(self, "_span", c["max_change_um"])
        lo, hi = self._f_start[0] - span, self._f_start[0] + span
        if what in ("all", "focus"):
            self.set("AP_WD", float(np.clip(u[0], lo, hi)) * 1e-6)
        if what in ("all", "stig"):
            s = np.clip(u[1:], self._f_start[1:] - c["stig_max_change"], self._f_start[1:] + c["stig_max_change"])
            self.set("AP_STIG_X", s[0])
            self.set("AP_STIG_Y", s[1])
        self.wait(c["settle_s"])

    def _image_pair(self, T):
        f0 = self.get("AP_WD") * 1e6
        try:
            self._focus_set([f0 - T], "focus"); im1 = self.frame(self.F)
            self._focus_set([f0 + T], "focus"); im2 = self.frame(self.F)
        finally:
            self.set("AP_WD", f0 * 1e-6)
        return im1, im2

    def _mapfost_estimate(self, im1, im2, T, na):
        from scipy import ndimage as ndi
        from skimage.registration import phase_cross_correlation
        mf, c = _mapfost(), self.F
        a, b = np.asarray(im1, float), np.asarray(im2, float)
        m, s = (a.mean() + b.mean()) / 2, np.sqrt((a.var() + b.var()) / 2) + 1e-12
        a, b = (a - m) / s * 40 + 128, (b - m) / s * 40 + 128                 # same scaling for both
        sh, _, _ = phase_cross_correlation(_prep(a, 1.5), _prep(b, 1.5), upsample_factor=20)
        if np.max(np.abs(sh)) > c["crop_margin"]:
            raise RuntimeError("image shift %s px between the pair is larger than the crop margin" % sh)
        b = np.real(np.fft.ifft2(ndi.fourier_shift(np.fft.fft2(b), sh)))
        size = a.shape[0] - 2 * c["crop_margin"]
        valid, _, res = mf.est_aberr([a.astype(np.float32), b.astype(np.float32)], [-T, T], pix_size_um=self._pix_um,
                                     num_aperture=na, crop_ref=[c["crop_margin"], c["crop_margin"]],
                                     crop_size=(size, size), radial_aperture=c["radial_aperture"], test_ims_aligned=1)
        if isinstance(valid, str):
            raise RuntimeError("mapfost failed: " + valid.splitlines()[-1])
        if not valid or res is None:
            raise RuntimeError("mapfost: image shift between the pair larger than the crop margin")
        return np.array(res.x, float)

    def _estimate(self, na):
        return self._mapfost_estimate(*self._image_pair(self._T), self._T, na)

    def _focus_begin(self):
        self._f_start = self._focus_state()
        c = self.F
        self._pix_um = self.pixel_um(c)
        self._T = 4.0 * self._pix_um / 0.01 * float(self.opt.get("pair_T_scale") or 1.0)
        self._span = float(self.opt.get("range_um") or
                           min(max(c["max_change_um"], c["max_change_T"] * self._T), c["max_change_cap_um"]))
        self.data.update({"start_wd_um": float(self._f_start[0]), "start_stig": [float(self._f_start[1]), float(self._f_start[2])],
                          "pixel_nm": self._pix_um * 1e3, "T_um": self._T, "range_um": self._span})
        self.say("start: WD %.4f mm, stig (%+.3f, %+.3f) | pixel %.2f nm | focus step T = %.2f um | WD may change by +-%.0f um"
                 % (self._f_start[0] / 1e3, self._f_start[1], self._f_start[2], self._pix_um * 1e3, self._T, self._span))

    def _coarse_sweep(self):
        """One frame at each of a row of working distances around the current one; go to the sharpest. Finds a focus
        that is too far away for the image pair to show a direction. Returns (working distance, peak at the edge)."""
        c, T = self.F, self._T
        f0 = self._focus_state()[0]
        R = float(self.opt.get("coarse_range_um") or self._span)
        lo, hi = max(f0 - R, self._f_start[0] - self._span), min(f0 + R, self._f_start[0] + self._span)
        n = self.opt.get("coarse_points")
        n = int(n) if n else int(np.clip(math.ceil((hi - lo) / (1.5 * T)) + 1, 7, 41))
        W = np.linspace(lo, hi, n)
        step = float(W[1] - W[0])
        self.say("coarse search: %d frames, WD %.4f ... %.4f mm, spacing %.2f um (%.2f T)" % (n, lo / 1e3, hi / 1e3, step, step / T))
        if step > 2.5 * T:
            self.say("note: the spacing is above 2.5 T and the sharpness peak is about 4 T wide: it may fall between two "
                     "frames. More coarse_points, a smaller range, or a lower magnification")
        S = []
        for w in W:                                           # one direction only: the lens is not driven back and forth
            self._focus_set([w], "focus")
            S.append(sharpness(self.frame(c)))
        S = np.array(S)
        i = int(S.argmax())
        best, clear = float(W[i]), float(S[i] / max(np.median(S), 1e-30))
        if 0 < i < n - 1:                                     # between the frames: the top of a parabola through three
            y = np.log(np.maximum(S[i - 1:i + 2], 1e-30))
            den = y[0] - 2 * y[1] + y[2]
            if den < 0:
                best = float(W[i] + 0.5 * (y[0] - y[2]) / den * step)
        edge = i in (0, n - 1)
        self.data["coarse"] = {"wd_um": W.tolist(), "sharpness": S.tolist(), "best_wd_um": best, "peak_over_median": clear,
                               "at_edge": bool(edge), "spacing_T": step / T}
        self.say("coarse search: sharpest at WD %.4f mm (%.2f x the median of the row)%s%s"
                 % (best / 1e3, clear, " - AT THE EDGE of the row: the focus may lie further out" if edge else "",
                    "" if clear >= 1.3 else " - no clear peak: the row may lie inside the peak, or miss it"))
        self._focus_set([best], "focus")
        return best, edge

    def _focus_coarse(self):
        """The coarse search alone (see _coarse_sweep)."""
        self._focus_begin()
        try:
            s0 = sharpness(self.frame(self.F))
            best, edge = self._coarse_sweep()
            s1 = sharpness(self.frame(self.F))
            if s1 < lenient(self.F)["worse"] * s0:
                raise RuntimeError("the image is less sharp than at the start (x %.2f)" % (s1 / max(s0, 1e-30)))
        except BaseException:
            self._focus_set(self._f_start)
            self.say("values put back: WD %.4f mm" % (self._f_start[0] / 1e3))
            raise
        self.data.update({"wd_um": best, "sharpness_gain": s1 / max(s0, 1e-30)})
        self.result = ("coarse search: WD %.4f -> %.4f mm, sharpness x %.2f%s"
                       % (self._f_start[0] / 1e3, best / 1e3, s1 / max(s0, 1e-30),
                          " (sharpest at the edge of the row: search further out)" if edge else ""))
        self.say(self.result)

    def _focus_calibrate(self):
        """NA fit, then the response matrix J, both around the current (hand-set) state, which is put back."""
        c = self.F
        self._focus_begin()
        f0, na = self._f_start[0], (self.cal().get("focus") or {}).get("na", c["na"])
        try:
            # First, and quickly (three image pairs): how the pair's sharpness ratio answers to defocus: this is what the routine focuses with
            r = []
            for k in (-0.5, 0.0, 0.5):
                self._focus_set([f0 + k * self._T], "focus")
                im1, im2 = self._image_pair(self._T)
                r.append(math.log(max(sharpness(im2), 1e-30) / max(sharpness(im1), 1e-30)))
            self._focus_set(self._f_start)
            ratio_slope = r[2] - r[0]                                  # per T of defocus
            self.say("sharpness ratio of the pair: %+.3f at focus, slope %+.2f per T" % (r[1], ratio_slope))
            if ratio_slope > lenient(c)["slope"]:
                raise RuntimeError("calibration not kept: the pair's sharpness does not follow the focus (slope %+.2f per T, "
                                   "expected clearly negative): not in focus at the start, or too little structure" % ratio_slope)
            # Checked before the slow NA rounds, so a start out of focus fails in seconds, not minutes.
            if abs(r[1]) > lenient(c)["off_focus"] * abs(ratio_slope):
                raise RuntimeError("calibration not kept: the start is not in focus (the pair's images differ in sharpness, "
                                   "ln ratio %+.2f, about %.2f T off): focus first (sem_auto_focus), or calibrate with a higher "
                                   "leniency" % (r[1], abs(r[1] / ratio_slope)))
            K = np.asarray(c["na_offsets"], float) * self._T
            for r in range(c["na_rounds"]):
                E = []
                for k in K:
                    self._focus_set([f0 + k], "focus")
                    E.append(self._estimate(na)[0])
                slope, icpt = np.polyfit(K, E, 1)
                self.say("NA round %d: NA %.5f  slope %+.3f  intercept %+.2f um" % (r, na, slope, icpt))
                if slope <= 0:
                    raise RuntimeError("the defocus estimate does not grow with the applied defocus: no contrast, "
                                       "or not in focus at the start")
                na *= np.sqrt(slope)
            self._focus_set(self._f_start)
            # how much the estimate scatters when nothing is changed: every response below has to stand clear of it
            D = np.array([self._estimate(na) for _ in range(c["noise_repeats"])])
            sigma = D.std(axis=0, ddof=1) + 1e-9
            self.say("noise of the estimate (%d repeats): defocus %.3f um, astigmatism (%.3f, %.3f) um"
                     % (len(D), sigma[0], sigma[1], sigma[2]))
            steps = np.array([self._T, c["stig_probe"], c["stig_probe"]])
            J, weak = np.zeros((3, 3)), []
            for i in range(3):
                name = ("WD", "stig x", "stig y")[i]
                u = self._f_start.copy(); u[i] += steps[i]; self._focus_set(u); ep = self._estimate(na)
                u = self._f_start.copy(); u[i] -= steps[i]; self._focus_set(u); em = self._estimate(na)
                J[:, i] = (ep - em) / (2 * steps[i])
                clear = np.abs(ep - em) / (np.sqrt(2.0) * sigma)          # the response in units of its own noise
                rows = [0] if i == 0 else [1, 2]                          # what this control is meant to change
                self.say("response to %s: %s   (%.0f x noise)" % (name, np.round(J[:, i], 3).tolist(), clear[rows].max()))
                if clear[rows].max() < c["min_response_sigma"]:
                    weak.append("%s (%.1f x noise)" % (name, clear[rows].max()))
        finally:
            self._focus_set(self._f_start)
        cond = float(np.linalg.cond(J))
        self.say("J = %s   cond %.1f" % (np.round(J, 3).tolist(), cond))
        stig_ok = not any(w.startswith("stig") for w in weak)
        if any(w.startswith("WD") for w in weak):
            raise RuntimeError("calibration not kept: the response to %s is not clear of the noise - more structure in "
                               "the image, a slower scan or more probe current is needed" % ", ".join(weak))
        if not stig_ok:
            # Typical at low magnification, where a per cent of stigmator is far below a pixel: focusing still works
            # (it uses the pair's sharpness), the stigmators are left alone with this calibration.
            self.say("NOTE: the response to %s is not clear of the noise: this calibration is used for focus only"
                     % ", ".join(weak))
        if not c["j00_range"][0] <= J[0, 0] <= c["j00_range"][1]:
            raise RuntimeError("calibration not kept: the defocus response is %.2f (expected near 1)" % J[0, 0])
        if stig_ok and (not np.isfinite(cond) or cond > 100):
            raise RuntimeError("the response matrix is not usable (condition %.0f): more structure or contrast needed" % cond)
        self.cal()["focus"] = {"na": float(na), "J": J.tolist(), "pix_um": self._pix_um, "noise": sigma.tolist(),
                               "ratio_slope": float(ratio_slope), "stig_ok": bool(stig_ok),
                               "date": time.strftime("%Y-%m-%dT%H:%M:%S"), "source": "calibrated from the twin page"}
        self._save_cal()
        self.result = ("calibrated%s: NA %.5f, J[0,0] %.2f (ideal 1), condition %.1f"
                       % ("" if stig_ok else " FOR FOCUS ONLY (stigmators not clear of the noise)", na, J[0, 0], cond))
        self.say(self.result)

    def _autofocus(self, correct_stig):
        c = self.F
        cal = self.cal().get("focus")
        if not cal:
            raise RuntimeError("not calibrated: focus and stigmate by hand, then press Calibrate")
        na, J = float(cal["na"]), np.asarray(cal["J"], float)
        self._focus_begin()
        if correct_stig and not cal.get("stig_ok", True):
            correct_stig = False
            self.say("this calibration is for focus only (the stigmators' response was not clear of the noise): focusing")
        if cal.get("pix_um") and not 0.5 < self._pix_um / cal["pix_um"] < 2.0:
            self.say("note: calibrated at %.2f nm pixels, now %.2f nm - recalibrate if this does not converge"
                     % (cal["pix_um"] * 1e3, self._pix_um * 1e3))
        T = self._T
        lim = np.array([c["max_step_focus_T"] * T, c["max_step_stig"], c["max_step_stig"]])
        span = self._span
        converged, gain_s = False, c["gain"]
        slope = float(cal.get("ratio_slope") or c["ratio_slope"])   # d ln(sharpness +T / sharpness -T) per T of defocus
        slope_known = bool(cal.get("ratio_slope"))            # measured at calibration; otherwise only its sign is used
        r_lo = r_hi = None                                    # the ratio seen at `lo` and at `hi`
        run_dir, run_n = 0, 0                                 # focus steps in a row in one direction
        stride, last_far = c["coarse_step_T"] * T, 0          # far from focus: stride and its direction
        prev = None                                           # (state, pair sharpness) before the last stigmator step
        best = None                                           # (pair sharpness, state): the sharpest state seen
        # The focus lies between `lo` and `hi`: a pair whose +T image is clearly the sharper one puts the focus above
        # that working distance, one whose -T image is sharper puts it below. Only what pairs have shown counts.
        lo, hi, has_lo, has_hi = self._f_start[0] - span, self._f_start[0] + span, False, False
        noise = np.asarray(cal.get("noise") or [0.0, 0.0, 0.0], float) * (self._pix_um / (cal.get("pix_um") or self._pix_um))
        astig_floor = c["astig_sigma"] * noise[1:]            # the scatter measured at calibration, scaled to this pixel
        Js = J[1:, 1:]                                        # stigmators -> astigmatism
        try:
            sharp_start = sharpness(self.frame(c))
            if self.opt.get("coarse"):
                self._coarse_sweep()
            for it in range(c["max_iter"]):
                u = self._focus_state()
                im1, im2 = self._image_pair(T)                         # at WD - T and WD + T
                s1, s2 = max(sharpness(im1), 1e-30), max(sharpness(im2), 1e-30)
                # FOCUS comes from the pair itself: the two images are equally sharp exactly when the working distance
                # is in the middle between them, whatever the specimen. ln(s2 / s1) falls steadily through zero there
                # (measured on the twin at 3.5k, 24.5k and 100k). The MAPFoSt estimate is used for what the pair cannot
                # tell: the direction when both images are equally blurred far from focus, and the astigmatism.
                ratio, pair_sharp = math.log(s2 / s1), math.sqrt(s1 * s2)
                if prev is not None and pair_sharp < c["step_worse"] * prev[1]:
                    gain_s *= 0.5
                    self.say("iter %d: stigmator step taken back (pair sharpness x %.2f); gain now %.2f" % (it, pair_sharp / prev[1], gain_s))
                    self._focus_set(prev[0])
                    prev = None
                    continue
                prev_step, prev = prev, None
                if best is None or pair_sharp > best[0]:
                    best = (pair_sharp, u.copy())
                try:
                    e = self._mapfost_estimate(im1, im2, T, na)
                except RuntimeError as ex:
                    e = None
                    self.say("iter %d: no estimate (%s)" % (it, str(ex)[:80]))
                if ratio > c["ratio_min"] and u[0] > lo:
                    lo, has_lo, r_lo = u[0], True, ratio
                elif ratio < -c["ratio_min"] and u[0] < hi:
                    hi, has_hi, r_hi = u[0], True, ratio
                bracketed = has_lo and has_hi and lo < hi
                # How steeply the ratio answers here: measured at calibration, or else from the two sides seen in this
                # run. The tolerance follows it (a specimen or beam that answers weakly needs a smaller ratio for the
                # same focus error).
                slope_here = slope
                if not slope_known and bracketed and r_lo is not None and r_hi is not None:
                    slope_here = min((r_hi - r_lo) / ((hi - lo) / T), -1e-3)
                tol_ratio = max(c["ratio_tol"] * min(1.0, abs(slope_here)), 0.5 * c["ratio_min"])
                in_focus = abs(ratio) <= tol_ratio or (bracketed and hi - lo <= c["tol_focus_T"] * T and lo <= u[0] <= hi)
                # The ratio is small near the focus AND far from it (beyond a few T both images are equally blurred;
                # it peaks around 2-3 T in between). Until pairs on both sides have pinned the focus, a large estimate
                # says "far": then stride towards the focus instead of solving for the ratio's zero.
                far = not bracketed and e is not None and abs(e[0]) > c["far_T"] * T
                side = 0
                if in_focus and not far and not bracketed:
                    # Equally sharp, but the focus has not been seen from both sides yet, and far from focus the two
                    # images are equally sharp too (equally blurred). Half a T to the side the ratio must answer
                    # clearly if this is the focus; one more pair for each side not seen yet settles it.
                    need = max(2 * c["ratio_min"], 0.15 * abs(slope)) if slope_known else 2 * c["ratio_min"]
                    for s in ([-1] if has_hi and not has_lo else [1] if has_lo and not has_hi else [-1, 1]):
                        self._focus_set([u[0] + s * 0.5 * T], "focus")
                        p1, p2 = self._image_pair(T)
                        r = math.log(max(sharpness(p2), 1e-30) / max(sharpness(p1), 1e-30))
                        if s < 0 and r > need:
                            lo, has_lo, r_lo = u[0] - 0.5 * T, True, r
                        elif s > 0 and r < -need:
                            hi, has_hi, r_hi = u[0] + 0.5 * T, True, r
                    self._focus_set([u[0]], "focus")
                    bracketed = has_lo and has_hi and lo < hi
                    astigmatic = (not bracketed and correct_stig and e is not None and abs(e[0]) < 0.5 * T and
                                  np.max(np.abs(e[1:])) > 3 * np.max(np.maximum(c["tol_astig_T"] * T, astig_floor)))
                    if astigmatic:
                        # Strong astigmatism flattens the answer to defocus, so the check above cannot succeed. The
                        # estimate says: little defocus, much astigmatism. Correct that first (each step is still
                        # checked against the pair's sharpness); the check is repeated afterwards.
                        self.say("iter %d: WD %.4f mm  the ratio barely answers to focus: strong astigmatism (%+.2f, %+.2f um), stigmators first"
                                 % (it, u[0] / 1e3, e[1], e[2]))
                    elif not bracketed:                                # not the focus: which way?
                        side = -1 if has_hi else 1 if has_lo else 0
                        if not side and (e is None or abs(e[0]) < c["tol_focus_T"] * T):
                            raise RuntimeError("the images around this working distance are equally blurred and nothing "
                                               "shows a direction: too little structure, or too far from focus")
                        far = True
                        self.say("iter %d: WD %.4f mm  equally sharp, but not the focus (the ratio does not answer half a T away)" % (it, u[0] / 1e3))
                if far:
                    d = side or ((1 if ratio > 0 else -1) if abs(ratio) > c["ratio_min"] else (-1 if e[0] > 0 else 1))
                    stride = (min(stride * c["coarse_grow"], c["coarse_max_T"] * T) if d == last_far
                              else max(stride / 2, T) if last_far else stride)
                    last_far = d
                    target = float(np.clip(u[0] + d * stride, self._f_start[0] - span, self._f_start[0] + span))
                    self.say("iter %d: WD %.4f mm  far from focus (estimate %s): step %+.2f um"
                             % (it, u[0] / 1e3, "none" if e is None else "%+.1f um" % e[0], target - u[0]))
                    if abs(target - u[0]) < 0.25 * T:
                        raise RuntimeError("the focus is more than %.0f um from the start: outside the range this "
                                           "routine may change" % span)
                    self._focus_set([target], "focus")
                    continue
                last_far = 0
                if not in_focus:
                    if bracketed and r_lo is not None and r_hi is not None:
                        # both sides seen: the zero of the ratio between them (needs no slope)
                        wanted = lo + (hi - lo) * r_lo / (r_lo - r_hi)
                        wanted = float(np.clip(wanted, lo + 0.1 * (hi - lo), hi - 0.1 * (hi - lo)))
                        run_dir, run_n = 0, 0
                    else:
                        # one side only: towards the sharper image. The step is where the ratio would be zero if the
                        # slope is known; in any case it grows while the steps keep going the same way, so a weak
                        # answer or a focus far away cannot hold the routine to small steps.
                        dirn = 1 if ratio > 0 else -1
                        run_n = run_n + 1 if dirn == run_dir else 0
                        run_dir = dirn
                        least = c["step_min_T"] * T * c["step_grow"] ** run_n if (not slope_known or run_n >= 2) else 0.0
                        move = dirn * min(max(abs(ratio / -slope * T), least), c["max_step_focus_T"] * T)
                        wanted = u[0] + move
                        if bracketed and not lo < wanted < hi:         # outside what the pairs have shown: the middle
                            wanted = (lo + hi) / 2
                    target = float(np.clip(wanted, self._f_start[0] - span, self._f_start[0] + span))
                    self.say("iter %d: WD %.4f mm  ln ratio %+.3f  -> focus step %+.2f um" % (it, u[0] / 1e3, ratio, target - u[0]))
                    if target != wanted and abs(target - u[0]) < 0.25 * T:
                        raise RuntimeError("the focus is more than %.0f um from the start: outside the range this "
                                           "routine may change" % span)
                    self._focus_set([target], "focus")
                    continue
                # in focus: the stigmators
                if not correct_stig or e is None:
                    converged = True
                    self.say("iter %d: WD %.4f mm  ln ratio %+.3f: in focus%s" % (it, u[0] / 1e3, ratio, "" if not correct_stig else " (no estimate: stigmators as they are)"))
                    break
                # Astigmatism smaller than the estimate's own scatter is not corrected: at low magnification it is
                # far below a pixel, and following the scatter would only push the stigmators around.
                es = e[1:].copy()
                es[np.abs(es) < astig_floor] = 0.0
                ds = -np.linalg.solve(Js, es)
                self.say("iter %d: WD %.4f mm  ln ratio %+.3f: in focus | stig (%+.3f, %+.3f) -> correction (%+.3f, %+.3f)"
                         % (it, u[0] / 1e3, ratio, u[1], u[2], ds[0], ds[1]))
                if bracketed and np.all(np.abs(es) < np.maximum(c["tol_astig_T"] * T, astig_floor)):
                    converged = True
                    self.say("converged")
                    break
                ds = np.clip(gain_s * ds, -c["max_step_stig"], c["max_step_stig"])
                self._focus_set(np.r_[u[0], u[1:] + ds], "stig")
                prev = (u.copy(), pair_sharp)
                # with other stigmators the image answers to focus differently: what the pairs have shown about
                # where the focus lies was shown for the old ones
                lo, hi, has_lo, has_hi = self._f_start[0] - span, self._f_start[0] + span, False, False
                r_lo = r_hi = None
                run_dir, run_n = 0, 0
            if not converged and best is not None:                     # ran out of iterations: the sharpest state seen
                self._focus_set(best[1])
            sharp_end = sharpness(self.frame(c))
            self.say("sharpness %.3g -> %.3g (x %.2f)" % (sharp_start, sharp_end, sharp_end / max(sharp_start, 1e-30)))
            if sharp_end < lenient(c)["worse"] * sharp_start:
                raise RuntimeError("the image is less sharp than at the start (x %.2f)" % (sharp_end / max(sharp_start, 1e-30)))
            if not converged and sharp_end < lenient(c)["gain"] * sharp_start:   # no gain to keep either (level 0)
                raise RuntimeError("%d iterations without convergence" % c["max_iter"])
        except BaseException:
            self._focus_set(self._f_start)
            self.say("values put back: WD %.4f mm, stig (%+.3f, %+.3f)" % (self._f_start[0] / 1e3, self._f_start[1], self._f_start[2]))
            raise
        u = self._focus_state()
        self.data.update({"converged": bool(converged), "wd_um": float(u[0]), "stig": [float(u[1]), float(u[2])],
                          "sharpness_gain": sharp_end / max(sharp_start, 1e-30), "pairs": it + 1})
        self.result = ("%sWD %.4f -> %.4f mm, stig (%+.3f, %+.3f) -> (%+.3f, %+.3f), sharpness x %.2f"
                       % ("" if converged else "NOT CONVERGED after %d iterations, but sharper: " % c["max_iter"],
                          self._f_start[0] / 1e3, u[0] / 1e3, self._f_start[1], self._f_start[2], u[1], u[2],
                          sharp_end / max(sharp_start, 1e-30)))
        self.say(self.result)

    # ================================================================== 2. brightness and contrast
    def _bc_get(self):
        return np.array([self.get("AP_BRIGHTNESS"), self.get("AP_CONTRAST")])

    def _bc_clamp(self, bc):
        c = BC
        lo = np.maximum(c["limits"][0], self._bc_start - c["max_change"])
        hi = np.minimum(c["limits"][1], self._bc_start + c["max_change"])
        return np.clip(np.asarray(bc, float), lo, hi), lo, hi

    def _bc_set(self, bc):
        b, _, _ = self._bc_clamp(bc)
        self.set("AP_BRIGHTNESS", b[0])
        self.set("AP_CONTRAST", b[1])
        self.wait(BC["settle_s"])

    def _bc_stats(self):
        """One external frame in SEM grey values (grey = a x V + b) and its histogram numbers."""
        from scipy import ndimage as ndi
        c, m = BC, self.cal()["grey_map"]
        im = m["a"] * self.frame(BC) + m["b"]
        lo, hi, tol = 0.0, 255.0, c["ext_clip_tol"]
        span = hi - lo
        imf = ndi.median_filter(im, c["noise_filter"]) if c["noise_filter"] > 1 else im
        p_lo, p_hi = np.percentile(imf, [c["p_lo"], c["p_hi"]])
        frac_lo, frac_hi = float(np.mean(imf <= lo + tol)), float(np.mean(imf >= hi - tol))
        width = max(p_hi - p_lo, 1e-6 * span)
        e = np.array([((p_lo + p_hi) / 2 - (lo + hi) / 2) / span, np.log(width / (c["target_fill"] * span))])
        clip_lo, clip_hi = frac_lo > c["clip_frac"], frac_hi > c["clip_frac"]
        ok = not clip_lo and not clip_hi and abs(e[0]) < c["tol_center"] and abs(e[1]) < np.log1p(c["tol_fill"])
        return dict(p_lo=p_lo, p_hi=p_hi, width=width, frac_lo=frac_lo, frac_hi=frac_hi, clip_lo=clip_lo,
                    clip_hi=clip_hi, e=e, ok=ok, span=span)

    def _auto_bc(self):
        c = BC
        if "grey_map" not in self.cal():
            raise RuntimeError("no grey-value map for the external signal (Auto_brightness_contrast.ipynb, test 6.6)")
        self._bc_start = self._bc_get()
        self.say("start: brightness %.2f %%, contrast %.2f %% | %s" % (self._bc_start[0], self._bc_start[1], self.status()["grey_map"]))
        sb, J = c["brightness_sign"], None
        u, st = self._bc_start.copy(), self._bc_stats()
        desat_n, last_kind, last_frac, converged = 0, None, None, False
        try:
            for it in range(c["max_iter"] + 1):
                self.say("%2d  B %6.2f  C %6.2f | dark end %5.1f, bright end %5.1f, fill %5.1f %%, centre off %+5.1f %%, "
                         "at black %.3f %%, at white %.3f %%" % (it, u[0], u[1], st["p_lo"], st["p_hi"],
                         st["width"] / st["span"] * 100, st["e"][0] * 100, st["frac_lo"] * 100, st["frac_hi"] * 100))
                if st["ok"]:
                    converged = True
                    break
                if it == c["max_iter"]:
                    break
                if st["clip_lo"] or st["clip_hi"]:
                    kind = "both" if (st["clip_lo"] and st["clip_hi"]) else ("white" if st["clip_hi"] else "black")
                    frac = st["frac_lo"] + st["frac_hi"]
                    desat_n = desat_n + 1 if (kind == last_kind and frac > 0.5 * last_frac) else 0
                    f = 2 ** min(desat_n, 3)
                    du = np.zeros(2)
                    if kind == "both" or st["e"][1] > 0:
                        du[1] = -c["desat_c"] * f
                    if kind == "white":
                        du[0] = -sb * c["desat_b"] * f
                    if kind == "black":
                        du[0] = +sb * c["desat_b"] * f
                    last_kind, last_frac = kind, frac
                else:
                    kind, last_kind = "newton", None
                    if J is None:
                        J = self._bc_sensitivity(u, st)
                        self.say("    sensitivity (rows: centre, log width; columns: B, C per %%) = %s" % np.round(J, 4).tolist())
                    du = self._bc_newton(J, st["e"])
                u_new, _, _ = self._bc_clamp(u + du)
                if np.allclose(u_new, u, atol=1e-3):
                    self.say("STOP: at the brightness / contrast limit %s" % np.round(u, 2).tolist())
                    break
                self._bc_set(u_new)
                u_new = self._bc_get()
                st_new = self._bc_stats()
                if J is not None and kind == "newton" and not (st_new["clip_lo"] or st_new["clip_hi"]):
                    du_a, de = u_new - u, st_new["e"] - st["e"]
                    if du_a @ du_a > 1e-6:
                        J = J + np.outer(de - J @ du_a, du_a) / (du_a @ du_a)        # Broyden update
                u, st = u_new, st_new
        except BaseException:
            self._bc_set(self._bc_start)
            raise
        self.result = ("%s: brightness %.2f -> %.2f %%, contrast %.2f -> %.2f %%"
                       % ("converged" if converged else "NOT converged", self._bc_start[0], u[0], self._bc_start[1], u[1]))
        self.say(self.result)

    def _bc_sensitivity(self, u0, st0):
        c, J = BC, np.zeros((2, 2))
        _, lo, hi = self._bc_clamp(u0)
        try:
            for k, (step, d) in enumerate([(c["probe_b"], -c["brightness_sign"] * (np.sign(st0["e"][0]) or 1.0)), (c["probe_c"], -1.0)]):
                at = -1 if u0[k] <= lo[k] + 1e-6 else (1 if u0[k] >= hi[k] - 1e-6 else 0)
                if at == np.sign(d):
                    d = -d
                u = u0.copy(); u[k] += d * step
                self._bc_set(u)
                u_act = self._bc_get()
                J[:, k] = (self._bc_stats()["e"] - st0["e"]) / (u_act[k] - u0[k])
        finally:
            self._bc_set(u0)
        return J

    @staticmethod
    def _bc_newton(J, e):
        c = BC
        try:
            du = -c["gain"] * np.linalg.solve(J, e)
            if not np.all(np.isfinite(du)) or np.linalg.cond(J) > 1e3:
                raise np.linalg.LinAlgError
        except np.linalg.LinAlgError:                  # fall back to the diagonal
            du = -c["gain"] * np.array([e[0] / J[0, 0] if J[0, 0] else 0, e[1] / J[1, 1] if J[1, 1] else 0])
        return np.clip(du, [-c["max_step_b"], -c["max_step_c"]], [c["max_step_b"], c["max_step_c"]])

    # ================================================================== 3. aperture alignment (wobble)
    def _ap_get(self):
        return np.array([self.get("AP_APERTURE_ALIGN_X"), self.get("AP_APERTURE_ALIGN_Y")])

    def _ap_limits(self):
        return self._ap_start - APERTURE["max_change"], self._ap_start + APERTURE["max_change"]

    def _ap_set(self, xy):
        lo, hi = self._ap_limits()
        xy = np.clip(np.asarray(xy, float), lo, hi)
        self.set("AP_APERTURE_ALIGN_X", xy[0])
        self.set("AP_APERTURE_ALIGN_Y", xy[1])
        self.wait(APERTURE["settle_s"])

    def _ap_focus(self, um):
        c = APERTURE
        v = float(np.clip(um, self._ap_f0 - c["focus_max_change_um"], self._ap_f0 + c["focus_max_change_um"]))
        self.set("AP_WD", v * 1e-6)
        self.wait(c["focus_settle_s"])

    def _wobble_pair(self, delta):
        f0 = self.get("AP_WD") * 1e6
        try:
            self._ap_focus(f0 - delta); im_m = self.frame(APERTURE)
            self._ap_focus(f0 + delta); im_p = self.frame(APERTURE)
        finally:
            self.set("AP_WD", f0 * 1e-6)
        return im_m, im_p

    @staticmethod
    def _pair_shift(im_m, im_p):
        """Shift (x, y) in px of the +delta image relative to the -delta image."""
        from skimage.registration import phase_cross_correlation
        s, _, _ = phase_cross_correlation(_prep(im_m, 2.0), _prep(im_p, 2.0), upsample_factor=20, normalization=None)
        return np.asarray(s[::-1], float)

    def _measure_shift(self, delta, n_avg):
        return np.median([self._pair_shift(*self._wobble_pair(delta)) for _ in range(n_avg)], axis=0)

    def _choose_delta(self):
        from scipy import ndimage as ndi
        c, rows = APERTURE, []
        for d in c["delta_candidates_um"]:
            im_m, im_p = self._wobble_pair(d)
            s = self._pair_shift(im_m, im_p)
            a = ndi.gaussian_filter(im_m.astype(float), 2.0)
            b = ndi.shift(ndi.gaussian_filter(im_p.astype(float), 2.0), (s[1], s[0]), order=1, mode="nearest")
            m = int(16 + np.ceil(np.abs(s).max()))
            q = float(np.corrcoef(a[m:-m, m:-m].ravel(), b[m:-m, m:-m].ravel())[0, 1]) if a[m:-m, m:-m].size >= 100 else 0.0
            rows.append((d, s[0], s[1], q))
            self.say("wobble +-%g um: shift (%+.1f, %+.1f) px, match %.2f" % (d, s[0], s[1], q))
        rows = np.array(rows)
        ok = (rows[:, 3] >= c["min_corr_rel"] * rows[0, 3]) & (np.hypot(rows[:, 1], rows[:, 2]) < c["max_shift_px"] / 2)
        return float(rows[ok, 0].max()) if ok.any() else float(c["delta_candidates_um"][0])

    def _wobble_check(self, delta, label):
        """Beam tilt from wobble shifts at several focus steps; returns (tilt mrad xy, error, noise px, shift at delta)."""
        c = APERTURE
        ds = delta * np.asarray(c["verify_fractions"], float)
        S = np.array([[self._pair_shift(*self._wobble_pair(d)) for _ in range(c["n_verify"])] for d in ds])
        x = np.repeat(2 * ds, c["n_verify"])
        A = np.vstack([x, np.ones_like(x)]).T
        slope, err = np.zeros(2), np.zeros(2)
        for k in (0, 1):
            y = S[:, :, k].ravel()
            coef = np.linalg.lstsq(A, y, rcond=None)[0]
            resid = y - A @ coef
            sig2 = max(resid @ resid / max(len(y) - 2, 1), 0.02 ** 2)
            slope[k], err[k] = coef[0], np.sqrt(sig2 * np.linalg.inv(A.T @ A)[0, 0])
        tilt, tilt_err = slope * self._ap_pix_nm, err * self._ap_pix_nm
        noise = S[-1].std(axis=0, ddof=1)
        shift = S[-1].mean(axis=0)
        self.say("%s: tilt x %+.3f +- %.3f, y %+.3f +- %.3f mrad | shift at delta (%+.2f, %+.2f) px"
                 % (label, tilt[0], tilt_err[0], tilt[1], tilt_err[1], shift[0], shift[1]))
        return tilt, tilt_err, float(np.nanmax(noise)), shift

    def _response_scan(self, axis, centre, half_range, delta):
        c = APERTURE
        lo, hi = self._ap_limits()
        vals = np.unique(np.clip(centre + np.linspace(-half_range, half_range, c["points"]), lo[axis], hi[axis]))
        a, rows = self._ap_get(), []
        for v in vals:
            a[axis] = v
            self._ap_set(a)
            try:
                s = self._measure_shift(delta, 1)
                if np.hypot(*s) > c["max_shift_px"]:
                    s = np.full(2, np.nan)
            except Aborted:
                raise
            except Exception as ex:
                self.say("   measurement failed at %.3f: %s" % (v, ex))
                s = np.full(2, np.nan)
            rows.append((self._ap_get()[axis], s[0], s[1]))
        return np.array(rows)

    @staticmethod
    def _fit_axis(rows, axis):
        from scipy.stats import theilslopes
        ok = np.isfinite(rows[:, 1 + axis])
        x, y = rows[ok, 0], rows[ok, 1 + axis]
        out = dict(n=int(ok.sum()), slope=np.nan, zero=np.nan, scatter=np.nan, response=0.0)
        if out["n"] < 3 or np.ptp(x) == 0:
            return out
        slope, icpt, _, _ = theilslopes(y, x)
        resid = y - (icpt + slope * x)
        scatter = max(1.4826 * np.median(np.abs(resid - np.median(resid))), 0.05)
        out.update(slope=slope, zero=-icpt / slope if slope != 0 else np.nan, scatter=scatter,
                   response=abs(slope) * np.ptp(x) / scatter)
        return out

    def _aperture(self):
        c = APERTURE
        self._ap_start, self._ap_f0 = self._ap_get(), self.get("AP_WD") * 1e6
        self._ap_pix_nm = self.pixel_um(APERTURE) * 1e3
        self.say("start: WD %.4f mm, aperture (%+.3f, %+.3f) | pixel %.1f nm" % (self._ap_f0 / 1e3, self._ap_start[0], self._ap_start[1], self._ap_pix_nm))
        try:
            delta = self._choose_delta()
            self.say("wobble step delta = %g um" % delta)
            tilt0, err0, noise_px, _ = self._wobble_check(delta, "before")
            tol_px = max(3 * noise_px / np.sqrt(c["n_avg"]), c["tol_px_min"])
            self.say("shift noise %.2f px per pair -> tolerance %.2f px" % (noise_px, tol_px))
            hr = np.array([c["half_range"], c["half_range"]], float)
            lo, hi = self._ap_limits()
            seen, converged = [False, False], False
            s = self._measure_shift(delta, c["n_avg"])
            for rnd in range(c["rounds"]):
                for axis in (0, 1):
                    if abs(s[axis]) < tol_px / 2 and rnd > 0 and seen[axis]:
                        continue
                    a = self._ap_get()
                    a_old = a[axis]
                    r = self._response_scan(axis, a_old, hr[axis], delta)
                    f = self._fit_axis(r, axis)
                    ok = np.isfinite(r[:, 1 + axis])
                    if f["response"] < c["min_response"] or not np.isfinite(f["zero"]):
                        target, note = a_old, "no clear response - unchanged, range doubled"
                        hr[axis] = min(2 * hr[axis], c["max_change"])
                    else:
                        seen[axis] = True
                        x0, x1 = r[ok, 0].min(), r[ok, 0].max()
                        span, inside = x1 - x0, x0 <= f["zero"] <= x1
                        target = float(np.clip(f["zero"], x0 - c["max_extrapolate"] * span, x1 + c["max_extrapolate"] * span))
                        target = float(np.clip(target, lo[axis], hi[axis]))
                        note = "zero inside the scan" if inside else "zero outside the scan - moved toward it"
                        if inside:
                            hr[axis] = max(hr[axis] * c["shrink"], c["min_half_range"])
                    a[axis] = target
                    self._ap_set(a)
                    self.say("  round %d %s: slope %+.3f px/unit, zero at %+.3f, response/scatter %.1f | %+.3f -> %+.3f (%s)"
                             % (rnd, "xy"[axis], f["slope"], f["zero"], f["response"], a_old, self._ap_get()[axis], note))
                s = self._measure_shift(delta, c["n_avg"])
                a = self._ap_get()
                self.say("after round %d: aperture (%+.3f, %+.3f)  shift (%+.2f, %+.2f) px" % (rnd, a[0], a[1], s[0], s[1]))
                if np.all(np.abs(s) < tol_px) and all(seen):
                    converged = True
                    self.say("converged")
                    break
            tilt1, err1, _, _ = self._wobble_check(delta, "after")
        except BaseException:
            self.set("AP_WD", self._ap_f0 * 1e-6)
            self._ap_set(self._ap_start)
            raise
        a = self._ap_get()
        self.result = ("%s: aperture (%+.3f, %+.3f) -> (%+.3f, %+.3f) | tilt %.3f -> %.3f mrad"
                       % ("converged" if converged else "NOT converged", self._ap_start[0], self._ap_start[1], a[0], a[1],
                          float(np.hypot(*tilt0)), float(np.hypot(*tilt1))))
        self.say(self.result)
