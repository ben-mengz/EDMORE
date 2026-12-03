"""
Image-based SEM alignment with SmartSEM Remote API calls only, so it runs on the twin and on the GeminiSEM.

Every step first MEASURES its alignment from scans and corrects it only if it is out of tolerance:

    focus        focus measure at WD and WD +- 2 depths of field; fix: CMD_AUTO_FOCUS_FINE
    aperture     focus wobble: image shift between WD - d and WD + d; fix: AP_APERTURE_ALIGN_X/Y from a measured
                 2 x 2 response (move each axis, measure the change of the shift), up to 4 iterations
    stig_centre  stigmator wobble X then Y: image shift between stig -s and +s; fix: AP_STIG_ALIGN_X / _Y
    stig         focus measure at stig +-1 % in X and Y; fix: CMD_AUTO_STIG, then auto focus
    bc           grey-level histogram; fix: AP_CONTRAST / AP_BRIGHTNESS until 1-99 % of the pixels span 8-92 % grey

Shifts are measured by phase correlation (cv2.phaseCorrelate) of two frames.  Use a magnification at which the
specimen shows structure in the whole field (10-50 kx on the tin-ball stub).

    from sem_twin.client import connect
    from sem_twin.autoalign import AutoAligner
    al = AutoAligner(connect(), log=print)
    al.run(fix=True)            # or al.step_aperture(fix=False) to measure only
"""

import math
import time

import cv2
import numpy as np

STEPS = [  # id, name, tolerance text
    ("focus", "Focus", "best focus within 2 depths of field"),
    ("aperture", "Aperture alignment", "image shift < 1.5 px over the focus wobble"),
    ("stig_centre", "Stigmator centring", "image shift < 1.5 px over the stigmator wobble"),
    ("stig", "Astigmatism", "no gain in sharpness from +-1 % stigmator"),
    ("bc", "Brightness / contrast", "1-99 % of the pixels between 8 and 92 % grey"),
]
ORDER = ["focus", "aperture", "stig_centre", "stig", "focus", "bc"]


def all_steps():
    """(id, name, tolerance, function or None, origin, enabled) for built-in and user steps."""
    out = [(sid, name, tol, None, "built-in", True) for sid, name, tol in STEPS]
    try:
        from . import user_alignments
        for s in getattr(user_alignments, "STEPS", []):
            out.append((s["id"], s["name"], s.get("tolerance", ""), s["function"], "user", s.get("enabled", True)))
    except Exception:
        pass
    return out


class StepResult(dict):
    def __init__(self, step, status, result, **kw):
        super().__init__(step=step, status=status, result=result, **kw)


class AutoAligner:
    def __init__(self, m, log=print, progress=None, size_store=1, scan_rate=3, stop=None):
        self.m = m
        self.log = log or (lambda *a: None)
        self.progress = progress or (lambda step, status, text: None)
        self.store = size_store            # DP_IMAGE_STORE index for measurement frames (1 = 512*384)
        self.scan_rate = scan_rate
        self.stop = stop or (lambda: False)
        self.stop_requested = False

    # ------------------------------------------------------------- API helpers
    def get(self, n):
        code, v = self.m.Get(n, 0)
        if code:
            raise RuntimeError('Get("%s") -> %s' % (n, code))
        return v

    def set(self, n, v):
        code = self.m.Set(n, v)[0]
        if code:
            raise RuntimeError('Set("%s", %r) -> %s' % (n, v, code))

    def execute(self, c):
        code = self.m.Execute(c)
        if code:
            raise RuntimeError('Execute("%s") -> %s' % (c, code))

    def _check(self):
        if self.stop_requested or self.stop():
            raise RuntimeError("stopped")

    def frame(self):
        from sem_twin.workbench.context import grab_frame
        self._check()
        img, px = grab_frame(self.m, self.scan_rate, self.store)
        return img.astype(np.float32), px

    def field(self):
        return 0.114 / float(self.get("AP_MAG"))      # SmartSEM: field width = 114 mm / magnification

    def alpha(self):
        try:
            ap = float(self.get("AP_APERTURESIZE"))
        except Exception:
            ap = 30e-6
        return 4e-3 * ap / 30e-6                      # Gemini at ~5 mm WD (rough, for step sizes only)

    @staticmethod
    def sharpness(img):
        f = cv2.GaussianBlur(img, (0, 0), 1.0)
        e = [((f[:, 1:] - f[:, :-1]) ** 2).mean(), ((f[1:, :] - f[:-1, :]) ** 2).mean(),
             ((f[1:, 1:] - f[:-1, :-1]) ** 2).mean() / 2, ((f[1:, :-1] - f[:-1, 1:]) ** 2).mean() / 2]
        return float(min(e))

    @staticmethod
    def shift(a, b):
        """Shift (px) of b relative to a, by phase correlation."""
        win = cv2.createHanningWindow(a.shape[::-1], cv2.CV_32F)
        (dx, dy), resp = cv2.phaseCorrelate(a, b, win)
        return np.array([dx, dy]), resp

    def wait_auto(self, timeout=300):
        time.sleep(0.2)
        t0 = time.time()
        while self.get("DP_AUTO_FN_STATUS") == "Busy":
            self._check()
            if time.time() - t0 > timeout:
                self.execute("CMD_ABORT_AUTO")
                raise TimeoutError("auto function still busy")
            time.sleep(0.2)

    def _wobble_shift(self, name, centre, delta):
        self.set(name, centre - delta)
        a, px = self.frame()
        self.set(name, centre + delta)
        b, _ = self.frame()
        self.set(name, centre)
        s, resp = self.shift(a, b)
        return s, resp

    # ------------------------------------------------------------- steps
    def step_focus(self, fix=True):
        wd = float(self.get("AP_WD"))
        img, px = self.frame()
        dof = px / self.alpha()
        d = 2 * dof
        s0 = self.sharpness(img)
        self.set("AP_WD", wd - d); sm = self.sharpness(self.frame()[0])
        self.set("AP_WD", wd + d); sp = self.sharpness(self.frame()[0])
        self.set("AP_WD", wd)
        ok = s0 >= 0.97 * max(sm, sp)
        text = "sharpness %.3g at WD, %.3g / %.3g at -/+ %.2f um" % (s0, sm, sp, d * 1e6)
        if ok or not fix:
            return StepResult("focus", "ok" if ok else "out", text)
        self.execute("CMD_AUTO_FOCUS_FINE")
        self.wait_auto()
        return StepResult("focus", "fixed", "auto focus: WD %.4f -> %.4f mm" % (wd * 1e3, float(self.get("AP_WD")) * 1e3))

    def _align_pair(self, sid, wobble_param, centre, delta, actuators, tol_px=1.5, cal=3.0, max_iter=4, fix=True):
        """Measure the wobble shift; fix it with the actuators via a measured response matrix."""
        s, resp = self._wobble_shift(wobble_param, centre, delta)
        text0 = "shift %.2f, %.2f px over the wobble" % tuple(s)
        if resp < 0.03:
            return StepResult(sid, "err", "no structure for the shift measurement (correlation %.2f)" % resp)
        if np.hypot(*s) < tol_px or not fix:
            return StepResult(sid, "ok" if np.hypot(*s) < tol_px else "out", text0)
        vals = [float(self.get(a)) for a in actuators]
        J = np.zeros((2, len(actuators)))
        for i, a in enumerate(actuators):                    # response of the shift to each actuator
            self.set(a, vals[i] + cal)
            s1, _ = self._wobble_shift(wobble_param, centre, delta)
            self.set(a, vals[i])
            J[:, i] = (s1 - s) / cal
            self.log("  %s +%.1f %%: shift changes by %.2f, %.2f px" % (a, cal, *J[:, i]))
        for it in range(max_iter):
            step, *_ = np.linalg.lstsq(J, -s, rcond=None)
            step = np.clip(step, -25, 25)
            vals = [v + d for v, d in zip(vals, step)]
            for a, v in zip(actuators, vals):
                self.set(a, max(-100.0, min(100.0, v)))
            s, _ = self._wobble_shift(wobble_param, centre, delta)
            self.log("  iteration %d: %s -> shift %.2f, %.2f px" % (it + 1, ", ".join("%.2f" % v for v in vals), *s))
            if np.hypot(*s) < tol_px:
                return StepResult(sid, "fixed", "%s; now %.2f, %.2f px (%s)" % (text0, *s, ", ".join(
                    "%s %.2f %%" % (a.replace("AP_", ""), v) for a, v in zip(actuators, vals))))
        return StepResult(sid, "out", "%s; still %.2f, %.2f px after %d iterations" % (text0, *s, max_iter))

    def step_aperture(self, fix=True):
        wd = float(self.get("AP_WD"))
        delta = min(max(0.15 * self.field(), 0.3e-6), 50e-6)
        return self._align_pair("aperture", "AP_WD", wd, delta, ["AP_APERTURE_ALIGN_X", "AP_APERTURE_ALIGN_Y"],
                                fix=fix)

    def step_stig_centre(self, fix=True):
        out = []
        for ax in ("X", "Y"):
            c = float(self.get("AP_STIG_" + ax))
            r = self._align_pair("stig_centre", "AP_STIG_" + ax, c, 3.0, ["AP_STIG_ALIGN_" + ax], cal=5.0, fix=fix)
            out.append(r)
            self.log("  stigmator %s: %s" % (ax, r["result"]))
        worst = "err" if any(r["status"] == "err" for r in out) else "out" if any(r["status"] == "out" for r in out) \
            else "fixed" if any(r["status"] == "fixed" for r in out) else "ok"
        return StepResult("stig_centre", worst, " | ".join("%s: %s" % (ax, r["result"]) for ax, r in zip("XY", out)))

    def step_stig(self, fix=True):
        sx, sy = float(self.get("AP_STIG_X")), float(self.get("AP_STIG_Y"))
        s0 = self.sharpness(self.frame()[0])
        gains = []
        for n, v in (("AP_STIG_X", sx), ("AP_STIG_Y", sy)):
            for d in (-1.0, 1.0):
                self.set(n, v + d)
                gains.append(self.sharpness(self.frame()[0]) / max(s0, 1e-9))
            self.set(n, v)
        ok = max(gains) < 1.04
        text = "best gain from +-1 %% stigmator: %.1f %%" % (100 * (max(gains) - 1))
        if ok or not fix:
            return StepResult("stig", "ok" if ok else "out", text)
        self.execute("CMD_AUTO_STIG")
        self.wait_auto()
        self.execute("CMD_AUTO_FOCUS_FINE")
        self.wait_auto()
        return StepResult("stig", "fixed", "%s; auto stig: X %.2f, Y %.2f %%" % (text, float(self.get("AP_STIG_X")),
                                                                                  float(self.get("AP_STIG_Y"))))

    def step_bc(self, fix=True):
        def spread():
            img = self.frame()[0]
            lo, hi = np.percentile(img, [1, 99])
            return lo / 255.0, hi / 255.0
        lo, hi = spread()
        ok = lo >= 0.03 and hi <= 0.97 and (hi - lo) >= 0.6
        text = "1-99 %% of the pixels: %.0f-%.0f %% grey" % (lo * 100, hi * 100)
        if ok or not fix:
            return StepResult("bc", "ok" if ok else "out", text)
        for _ in range(6):                    # contrast for the spread, brightness for the middle
            c, b = float(self.get("AP_CONTRAST")), float(self.get("AP_BRIGHTNESS"))
            if hi - lo > 0.01:
                c = c + 10 * math.log2(0.84 / (hi - lo))
            self.set("AP_CONTRAST", max(0.0, min(100.0, c)))
            lo, hi = spread()
            b = b + 50 * (0.5 - (lo + hi) / 2)
            self.set("AP_BRIGHTNESS", max(0.0, min(100.0, b)))
            lo, hi = spread()
            if lo >= 0.03 and hi <= 0.97 and abs((lo + hi) / 2 - 0.5) < 0.08 and hi - lo > 0.6:
                break
        return StepResult("bc", "fixed", "now %.0f-%.0f %% grey (B %.1f %%, C %.1f %%)" % (
            lo * 100, hi * 100, float(self.get("AP_BRIGHTNESS")), float(self.get("AP_CONTRAST"))))

    # ------------------------------------------------------------- all
    def run_step(self, sid, fix=True):
        for s, name, tol, fn, origin, enabled in all_steps():
            if s == sid:
                self.progress(sid, "run", name)
                try:
                    r = fn(self, fix) if fn else getattr(self, "step_" + sid)(fix)
                except Exception as ex:
                    r = StepResult(sid, "err", "%s: %s" % (type(ex).__name__, ex))
                self.progress(sid, r["status"], r["result"])
                self.log("%-22s %-6s %s" % (name, r["status"], r["result"]))
                return r
        raise KeyError("no alignment step %r" % sid)

    def run(self, fix=True, steps=None):
        order = steps or ORDER + [s for s, *_ , origin, en in all_steps() if origin == "user" and en]
        out = []
        for sid in order:
            self._check()
            out.append(self.run_step(sid, fix))
        return out
