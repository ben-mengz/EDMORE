"""
Auto alignment of a TEM using only AutoScript TEM client calls.

Each step measures its alignment from camera images (or the screen current), corrects it only when it is out
of tolerance, and leaves aligned steps untouched. Magnification, intensity, defocus, projector mode, stage X/Y
and the screen position are restored at the end; only stage Z keeps its eucentric correction.

Deflector responses are calibrated on the fly (a small known step and the measured image response give a 2x2
matrix), so the code does not assume that deflector axes line up with the camera. The same code drives the
digital twin (through its AutoScript server) and an AutoScript-enabled microscope.

    python -m tem_twin3.autoalign                  # align (twin on localhost)
    python -m tem_twin3.autoalign --check          # measure and report only
    python -m tem_twin3.autoalign --steps beam,z   # selected steps

    from tem_twin3.autoalign import AutoAligner
    AutoAligner(microscope).run(fix=True)

Cameras: everything that looks at the beam itself (focused spot, spread beam, diffraction central beam, objective
aperture in diffraction) is measured on the FluCam, with the fluorescent screen in; only specimen images (eucentric
focus, rotation centre, coma, Thon rings, SA aperture) use the BM-Ceta, with the screen out. --beam-camera changes
this; on a camera other than the FluCam a dim beam is never retried at a longer exposure.

On a real instrument: check that the C2 aperture is motorised (otherwise only beam shift is corrected), and set cs
to the objective lens value.
"""

import argparse
import logging
import json
import math
import time

import numpy as np
from autoscript_tem_microscope_client.enumerations import CameraType, FocusMethod
from autoscript_tem_microscope_client.structures import (Point, RunBeamTiltAutoFocusSettings,
                                                         RunObjectiveAutoStigmatorSettings, StagePosition, Variant)

from . import autoscript_compat as compat
from .autofunctions import fit_astigmatism, fit_defocus_map, image_shift, power_spectrum

STEPS = [
    ("beam", "Beam shift + C2 aperture", "focused spot within 0.02 and spread beam within 0.01 of the field centre"),
    ("gun", "Gun tilt", "no probe direction raises the screen current by more than 0.5 %"),
    ("gshift", "Gun shift", "focused spot moves less than 0.01 of the half field between spot 3 and spot 9"),
    ("c2stig", "Condenser astigmatism", "beam ellipticity below 0.03"),
    ("z", "Eucentric focus (stage Z)", "sample within 100 nm of eucentric focus"),
    ("pivot", "Beam tilt pivot points", "focused spot moves less than 0.02 of the half field under a ±4 mrad tilt wobble"),
    ("rot", "Rotation centre", "beam-tilt offset below 0.8 mrad"),
    ("proj", "Diffraction pattern centring", "central beam within 0.01 of the camera centre in diffraction (projector / diffraction shift)"),
    ("ostig", "Objective astigmatism", "below 3 nm (needs amorphous film in view)"),
    ("coma", "Coma-free alignment", "beam tilt within 0.2 mrad of the coma-free axis"),
    ("objap", "Objective aperture centring", "aperture centre within 0.05 of its radius from the central beam (diffraction)"),
    ("saap", "SA aperture centring", "aperture centre within 0.05 of its radius from the screen centre"),
]

# Mechanism attribute per aperture key of an aperture plan
APERTURE_KEYS = {"c2": "C2", "objective": "objective", "sa": "SA"}
HIGH_MAG = 500e3                                      # Mh range (Talos: 520 kx and up): objective aperture normally out


def aperture_plan(c2="as is", objective="as is", sa="as is", objective_at_high_mag=False):
    """Aperture plan for AutoAligner.run(apertures=...) from user choices: "as is", "none" or a diameter in µm."""
    def v(x):
        if x is None or str(x).strip().lower() in ("none", "out", "no", "0", ""):
            return None
        if str(x).strip().lower() in ("as is", "keep", "current"):
            return "as is"
        return float(str(x).lower().replace("um", "").replace("µm", "").strip())
    return {"c2": v(c2), "objective": v(objective), "sa": v(sa), "objective_at_high_mag": bool(objective_at_high_mag)}


class Stopped(Exception):
    pass


# ------------------------------------------------------------------ extra / replacement steps
# Add an alignment, or replace a built-in one, without touching this file: write a function in
# user_alignments.py (or in any .py file in the folder named by TEM_TWIN_USER_STEPS) and decorate it:
#
#     @alignment_step("mystep", "My alignment", "what 'aligned' means", after="rot")
#     def mystep(al, fix):            # al: the running AutoAligner (al.m = AutoScript microscope client)
#         ...                         # measure with AutoScript calls, correct only if fix is True
#         return "ok" | "off" | "fixed" | "skip" | "err", "short text"
#
# Using the id of a built-in step ("beam", "gun", "gshift", "c2stig", "z", "pivot", "rot", "proj", "ostig",
# "coma") replaces that step. Files are reloaded before every run, so edits apply without restarting the server.
_USER_STEPS = []


def alignment_step(step_id, name, tolerance, after=None, enabled=True):
    def deco(fn):
        _USER_STEPS.append({"id": step_id, "name": name, "tol": tolerance, "fn": fn, "after": after, "enabled": enabled})
        return fn
    return deco


def load_user_steps():
    """(Re)load user_alignments.py and the files in $TEM_TWIN_USER_STEPS; returns the registered steps."""
    import importlib
    import importlib.util
    import os
    import sys
    del _USER_STEPS[:]
    mod = sys.modules.get(__package__ + ".user_alignments")
    try:
        if mod is None:
            importlib.import_module(__package__ + ".user_alignments")
        else:
            importlib.reload(mod)
    except Exception as ex:
        logging.getLogger("tem_twin.autoalign").warning("user_alignments.py could not be loaded: %s", ex)
    folder = os.environ.get("TEM_TWIN_USER_STEPS")
    if folder and os.path.isdir(folder):
        for fn in sorted(os.listdir(folder)):
            if fn.endswith(".py"):
                spec = importlib.util.spec_from_file_location("tem_twin_user_" + fn[:-3], os.path.join(folder, fn))
                try:
                    spec.loader.exec_module(importlib.util.module_from_spec(spec))
                except Exception as ex:
                    logging.getLogger("tem_twin.autoalign").warning("%s could not be loaded: %s", fn, ex)
    return list(_USER_STEPS)


def all_steps(reload=True):
    """Built-in steps plus user steps: [(id, name, tolerance, function or None, origin, enabled)]."""
    user = load_user_steps() if reload else list(_USER_STEPS)
    steps = [[sid, name, tol, None, "built-in", True] for sid, name, tol in STEPS]
    for u in user:
        row = [u["id"], u["name"], u["tol"], u["fn"], "user", u["enabled"]]
        ids = [r[0] for r in steps]
        if u["id"] in ids:
            steps[ids.index(u["id"])] = row
        elif u["after"] in ids:
            steps.insert(ids.index(u["after"]) + 1, row)
        else:
            steps.append(row)
    return [tuple(r) for r in steps]


def step_sources():
    """Source code of every step, for the twin page's script viewer."""
    import inspect
    out = []
    for sid, name, tol, fn, origin, enabled in all_steps():
        f = fn or getattr(AutoAligner, "step_" + sid, None)
        try:
            code = inspect.getsource(f)
            path, line = inspect.getsourcefile(f), inspect.getsourcelines(f)[1]
        except Exception:
            code, path, line = "# source not available", "", 0
        out.append({"id": sid, "name": name, "tol": tol, "origin": origin, "enabled": enabled,
                    "file": path, "line": line, "code": code})
    return out


def electron_wavelength_nm(volts):
    h, m0, e, c = 6.62607015e-34, 9.1093837e-31, 1.602176634e-19, 2.99792458e8
    return h / math.sqrt(2 * m0 * e * volts * (1 + e * volts / (2 * m0 * c * c))) * 1e9


class AutoAligner:
    def __init__(self, microscope, camera=None, cs=None, progress=None, log=print,
                 spot_exposure=None, spread_exposure=None, image_exposure=None, beam_camera=None,
                 beam_size=None, pivot_parameters=None):
        """camera: specimen images (eucentric focus, rotation centre, coma, Thon rings, SA aperture).
        beam_camera: everything that looks at the beam itself (focused spot, spread beam, diffraction central beam,
        objective aperture in diffraction). Default FluCam (SmartCam on the fluorescent screen), so the BM-Ceta never
        sees a focused spot or a central beam. Beam measurements on any other camera are never retried at a longer
        exposure.
        Arguments left as None come from the auto_align section of twin_settings.yaml (defaults: BM-Ceta, FluCam,
        Cs 1.2 mm, exposures 0.005 / 0.02 / 0.2 s).
        beam_size: "auto" (optics.beam_diameter where the server has it, else the C2 lens calibrated on the beam
        camera: two-condenser columns such as the Talos F200X), "diameter" or "intensity".
        pivot_parameters: {"x": [[element, parameter], [element, parameter]], "y": [...]} for the beam-tilt pivot
        points; None or "auto" takes them from optics.alignments.get_available_parameters()."""
        from . import settings
        d = settings.aligner_defaults()
        camera = camera or d["camera"]
        beam_camera = beam_camera or d["beam_camera"]
        if cs is None:                                    # a twin reports its instrument's column Cs
            try:
                col = json.loads(microscope.service.autoscript.server.configuration.get_value("twin.instrument")).get("column") or {}
                if col.get("cs_mm") is not None:
                    d["cs"] = float(col["cs_mm"]) * 1e-3
            except Exception:
                pass
        cs = d["cs"] if cs is None else cs
        spot_exposure = d["spot_exposure"] if spot_exposure is None else spot_exposure
        spread_exposure = d["spread_exposure"] if spread_exposure is None else spread_exposure
        image_exposure = d["image_exposure"] if image_exposure is None else image_exposure
        beam_size = beam_size or d.get("beam_size", "auto")
        pivot_parameters = d.get("pivot_parameters") if pivot_parameters is None else pivot_parameters
        self.m = microscope
        self.camera = camera
        self.beam_camera = beam_camera
        self.cs_nm = cs * 1e9
        self.progress = progress or (lambda step, status, text: None)
        self.log = log
        self.exp = {"spot": spot_exposure, "spread": spread_exposure, "image": image_exposure}
        self.stop_requested = False
        self.results = {}
        self.dark = {}                                    # dark level (99.95th percentile) per camera
        self.fov_m = None                                 # field of view of the beam camera
        self.plan = None                                  # aperture plan of the current run (see run())
        self.ap_start = {}
        self.beam_size = compat.BeamSize(self, beam_size)
        self.frame_px = compat.FRAME_PX                   # camera frames: the Talos gives nothing smaller than 512 px
        self.pivot_config = pivot_parameters
        self._pivots = None                               # resolved pivot-point parameters (see _pivot)

    # ================================================================== apertures
    def _mech(self, key):
        return getattr(self.m.optics.aperture_mechanisms, APERTURE_KEYS[key])

    def aperture_state(self):
        """{"c2"|"objective"|"sa": diameter in µm if inserted, else None}"""
        out = {}
        for k in APERTURE_KEYS:
            try:
                out[k] = compat.current_aperture_um(self._mech(k))
            except Exception:
                out[k] = None
        return out

    def select_aperture(self, key, um):
        """Retract (um None) or select the aperture nearest to um µm and insert it. A fixed mechanism (C1 / C2 on the
        Talos: is_retractable False) stays in. The mechanism is inserted before the size is chosen: a retracted
        mechanism does not answer aperture reads on the Talos."""
        mech = self._mech(key)
        if um is None:
            if compat.is_inserted(mech) and compat.is_retractable(mech):
                mech.retract()
            return
        aps = list(mech.apertures)
        best = min(aps, key=lambda a: abs(compat.aperture_um(a) - um))
        if abs(compat.aperture_um(best) - um) > 0.5:
            raise RuntimeError("no %g µm %s aperture; available: %s" % (um, APERTURE_KEYS[key], ", ".join(
                "%g µm" % round(compat.aperture_um(a), 1) for a in aps)))
        if not compat.is_inserted(mech):
            mech.insert()
        if abs(compat.aperture_m(mech.aperture) - compat.aperture_m(best)) > 1e-9:
            mech.aperture = best

    def _want(self, key):
        """Aperture diameter (µm) this run aligns with, or None (aperture not used). With no C2 aperture in the plan,
        the C2 aperture is still used while aligning (c2_use): condenser astigmatism needs a sharp beam edge and the
        Thon-ring steps need coherent (low-convergence) illumination. It is retracted at the end."""
        if self.plan and key == "c2" and "c2_use" in self.plan:
            return self.plan["c2_use"]
        return (self.plan or self.aperture_state()).get(key)

    def _make_plan(self, apertures, fix):
        cur = dict(self.ap_start)
        c2 = self._mech("c2")
        c2_size = compat.current_aperture_um(c2) or round(compat.aperture_um(c2.aperture), 1)
        if not fix:                                       # check only: measure the column as it is
            return dict(cur, objective_at_high_mag=True, c2_use=cur["c2"] if cur["c2"] is not None else c2_size)
        plan = dict(apertures) if apertures else aperture_plan()
        for k in APERTURE_KEYS:
            if plan.get(k, "as is") == "as is":
                plan[k] = cur[k]
                if k == "c2" and apertures is None and cur[k] is None:      # default: the C2 aperture belongs in the beam
                    plan[k] = c2_size
        if plan["c2"] is None and not compat.is_retractable(c2):
            plan["c2"] = c2_size                          # fixed C2 (Talos): it cannot be left out
            self.log("  the C2 aperture is fixed on this column: aligning with the %g µm aperture" % c2_size)
        plan.setdefault("objective_at_high_mag", False)
        plan["c2_use"] = plan["c2"] if plan["c2"] is not None else c2_size
        return plan

    def _is_high_mag(self, mag):
        sub = getattr(mag, "magnification_sub_mode", None)
        return sub == "Mh" if sub else mag.nominal >= HIGH_MAG

    @staticmethod
    def _blur5(a):
        k = np.ones(5) / 5                                # 5x5 box blur against shot noise
        a = np.apply_along_axis(lambda r: np.convolve(r, k, "same"), 0, np.maximum(a, 0))
        return np.apply_along_axis(lambda r: np.convolve(r, k, "same"), 1, a)

    # ================================================================== cameras
    @staticmethod
    def _is_flucam(cam):
        return str(cam).lower() == str(CameraType.FLUCAM).lower()

    def _screen(self, inserted):
        """The FluCam sees the fluorescent screen, so the screen must be in; the BM-Ceta sits below it, so it must be out."""
        scr = self.m.detectors.screen
        if (str(scr.position) == "Inserted") != inserted:
            scr.insert() if inserted else scr.retract()

    def acquire(self, cam, size, exposure):
        self._check()
        self._screen(self._is_flucam(cam))
        return self.m.acquisition.acquire_camera_image(cam, size, exposure)

    def cam_for(self, kind):
        """'spot' and 'spread' frames look at the beam itself: beam camera. 'image' frames look at the specimen."""
        return self.beam_camera if kind in ("spot", "spread") else self.camera

    def _dark(self, cam):
        return self.dark.get(str(cam), 0.0)

    def _avg_frame(self, exposure, frames, cam=None):
        cam = cam or self.camera
        acc = 0.0
        for _ in range(frames):
            acc = acc + self.acquire(cam, self.frame_px, exposure).data.astype(np.float64)
        return self._blur5(acc / frames)

    def aperture_ref(self, frames=3, cam=None):
        """Reference frame for aperture_disc(), taken with the aperture out. The exposure is raised until the
        median pixel has ~2000 counts (~100 on the FluCam), so that the weak diffuse scattering is well above the
        camera noise. Pass cam=self.beam_camera in diffraction: the central beam is in the frame."""
        cam = cam or self.camera
        want = 100.0 if self._is_flucam(cam) else 2000.0
        t = self.exp["image"]
        ref = self._avg_frame(t, 1, cam)
        for _ in range(3):
            med = float(np.median(ref[ref > 0])) if (ref > 0).any() else 0.0
            if med > want / 2:
                break
            t = min(t * min(want / max(med, 1.0), 20.0), 2.0 if self._is_flucam(cam) else 5.0)
            ref = self._avg_frame(t, 1, cam)
        self._ap_exp, self._ap_cam = t, cam
        return self._avg_frame(t, frames, cam)

    def aperture_disc(self, ref, frames=3):
        """The disc an aperture lets through: the frame divided by a reference frame taken with the aperture out (the
        aperture's transmission map, ~1 inside and ~0 outside, independent of the specimen and the central beam).
        Edge at half transmission. Centre (field half-widths, x right, y up) and radius, or None if no clear disc."""
        b = self._avg_frame(self._ap_exp, frames, self._ap_cam)
        pos = ref[ref > 0]
        if pos.size < 1000:
            return None
        valid = ref > 0.02 * np.median(pos)                # too little signal to divide
        T = np.zeros(ref.shape)
        T[valid] = b[valid] / ref[valid]                   # transmission: ~1 inside the aperture, ~0 outside
        mask = valid & (T > 0.5)                           # half-transmission edge = aperture edge
        out = valid & ~mask
        n = b.shape[0]
        frac = float(mask.mean())
        if not 0.002 < frac < 0.85 or out.sum() < 50 or T[mask].mean() < 0.7 or T[out].mean() > 0.25:
            return None
        ys, xs = np.nonzero(mask)
        c = np.array([((xs + 0.5) / (n / 2) - 1).mean(), (1 - (ys + 0.5) / (n / 2)).mean()])
        return {"c": c, "r": math.sqrt(frac * n * n / math.pi) / (n / 2), "frac": frac}

    def _centre_aperture(self, key, measure, target, r, fix, tol, label):
        """Move an aperture until measure() (disc centre) reaches target; tol is relative to the disc radius r."""
        mech = self._mech(key)
        c = measure()
        if c is None:
            return None
        e0 = float(np.hypot(*(c - target))) / r
        txt = "%.2f of the radius off %s" % (e0, label)
        if e0 < tol:
            return "ok", txt
        if not fix:
            return "off", txt
        diameter = compat.aperture_m(mech.aperture)
        probe = 0.12 * diameter
        J = self.jacobian(lambda: measure() - target, lambda: mech.position, lambda p: setattr(mech, "position", p), probe)
        e = e0
        for _ in range(10):
            d = self._limit(np.linalg.solve(J, c - target), 0.5 * diameter)
            p = mech.position
            mech.position = Point(p.x - d[0], p.y - d[1])
            c = measure()
            if c is None:
                break
            e = float(np.hypot(*(c - target))) / r
            if e < 0.3 * tol:
                break
        return "fixed", "%.2f -> %.2f of the radius off %s" % (e0, e, label)

    # ================================================================== helpers
    def _check(self):
        if self.stop_requested:
            raise Stopped("stopped")

    def frame(self, kind="image", size=None):
        img = self.acquire(self.cam_for(kind), size or self.frame_px, self.exp[kind])
        return img.data.astype(np.float64), img.metadata.binary_result.pixel_size.x

    def goto_mag(self, target, at_least=False):
        """Nearest HM magnification step; at_least: the lowest step at or above target (the steps differ between
        instruments: the Talos has 120 kx and 150 kx where the twin's default table has 125 kx)."""
        vals = list(self.m.optics.magnification.available_values)
        hm = [v for v in vals if v.objective_lens_mode != "LM"] or vals
        above = [v for v in hm if v.nominal >= 0.98 * target]
        best = (min(above, key=lambda v: v.nominal) if at_least and above
                else min(hm, key=lambda v: abs(math.log(v.nominal / target))))
        self.m.optics.magnification.value = best
        self.fov_m = compat.field_of_view_m(self.acquire(self.cam_for("spread"), self.frame_px, self.exp["spread"]))

    def set_beam(self, fraction):
        """Beam diameter as a fraction of the field of view (0.02 = focused spot, 1.1 = spread past the field)."""
        self.beam_size.set_m(fraction * self.fov_m)

    def beam(self, kind="spot"):
        """Lit-area centroid (field half-widths, x right, y up), radius and ellipticity; None if no beam.
        On the FluCam a dim beam (gun tilt far off, small spot) is retried with 10x and 100x the exposure; on any
        other camera it is not (a longer exposure on a focused spot could damage the detector)."""
        cam = self.cam_for(kind)
        for gain in ((1, 10, 100) if self._is_flucam(cam) else (1,)):
            a = self.acquire(cam, self.frame_px, self.exp[kind] * gain).data.astype(np.float64)
            peak = np.percentile(a, 99.95)
            # Ceta: the dark level grows with the exposure; FluCam: it is read noise and does not
            if peak > max(5 * self._dark(cam) * (1 if self._is_flucam(cam) else gain), 20):
                break
        else:
            return None
        ys, xs = np.nonzero(a > 0.25 * peak)
        if len(xs) < 4:
            return None
        n = a.shape[0]
        u = (xs + 0.5) / (n / 2) - 1
        v = 1 - (ys + 0.5) / (n / 2)
        c = np.array([u.mean(), v.mean()])
        cov = np.cov(np.vstack([u - c[0], v - c[1]]))
        l1, l2 = sorted(np.linalg.eigvalsh(cov), reverse=True)
        return {"c": c, "r": 2 * math.sqrt(max((l1 + l2) / 2, 0)), "ell": 1 - math.sqrt(max(l2, 1e-12) / max(l1, 1e-12))}

    def spot(self):
        self.set_beam(0.02)
        return self.beam("spot")

    def spread(self):
        self.set_beam(0.9)
        return self.beam("spread")

    @staticmethod
    def _pt(p):
        return np.array([p.x, p.y], float)

    def jacobian(self, measure, get, set_, probe):
        """2x2 response of a measured vector to a Point-valued control, from +probe steps in x and y."""
        base = get()
        c0 = measure()
        cols = []
        for d in ((probe, 0.0), (0.0, probe)):
            set_(Point(base.x + d[0], base.y + d[1]))
            c = measure()
            cols.append((c - c0) / probe)
        set_(base)
        J = np.column_stack(cols)
        if not np.isfinite(J).all() or abs(np.linalg.det(J)) < 1e-12 or np.linalg.cond(J) > 50:
            raise RuntimeError("calibration failed (no clear response to the control)")
        return J

    @staticmethod
    def _limit(v, lim):
        n = float(np.hypot(*v))
        return v * (lim / n) if n > lim else v

    def _pattern_search(self, get, set_, measure, step, min_step, maximise, max_evals=80):
        best = measure()
        better = (lambda a, b: a > b) if maximise else (lambda a, b: a < b)
        evals = 0
        while step >= min_step and evals < max_evals:
            improved = False
            for dx, dy in ((step, 0), (-step, 0), (0, step), (0, -step)):
                p = get()
                set_(Point(p.x + dx, p.y + dy))
                v = measure(); evals += 1
                if better(v, best):
                    best, improved = v, True
                    break
                set_(p)
            if not improved:
                step /= 2
        return best

    # ================================================================== beam finding
    def find_beam(self):
        """Bring the focused spot onto the camera: spread the beam (and pull C2 if needed) and shift it back."""
        defl = self.m.optics.deflectors
        for _ in range(8):
            if self.spot() is not None:
                return
            b = self.spread()
            c2 = self.m.optics.aperture_mechanisms.C2
            pulled = False
            if b is None:
                self.set_beam(1.6)
                b = self.beam("spread")
            if b is None and compat.is_inserted(c2) and compat.is_retractable(c2):
                c2.retract(); pulled = True
                b = self.beam("spread")
            if b is None:
                if pulled:
                    c2.insert()
                raise RuntimeError("no beam on the camera even with a spread beam; check gun tilt and valves")
            bs = defl.beam_shift
            defl.beam_shift = Point(bs.x - 1.2 * b["c"][0] * self.fov_m / 2, bs.y - 1.2 * b["c"][1] * self.fov_m / 2)
            if pulled:
                c2.insert()
        if self.spot() is None:
            raise RuntimeError("could not bring the focused beam onto the camera")

    # ================================================================== steps
    def step_beam(self, fix):
        m = self.m
        defl = m.optics.deflectors
        c2 = m.optics.aperture_mechanisms.C2
        self.goto_mag(20e3)
        self.find_beam()
        want = self._want("c2")
        if fix and (want is None) == (str(c2.insertion_state) == "Inserted"):
            self.select_aperture("c2", want)              # follow the aperture plan (insert / retract)
            self.log(("inserted the %g µm C2 aperture" % want) if want else "retracted the C2 aperture (not used)")
            self.find_beam()
        c2_in = str(c2.insertion_state) == "Inserted"
        s0 = float(np.hypot(*self.spot()["c"]))
        p0 = float(np.hypot(*self.spread()["c"])) if c2_in else 0.0
        before = "spot %.3f" % s0 + (", spread %.3f" % p0 if c2_in else " (no C2 aperture)")
        if s0 < 0.02 and (not c2_in or p0 < 0.01):
            return "ok", before
        if not fix:
            return "off", before

        spot_c = lambda: self.spot()["c"]
        spread_c = lambda: self.spread()["c"]
        Jb = self.jacobian(spot_c, lambda: defl.beam_shift, lambda p: setattr(defl, "beam_shift", p), 0.05 * self.fov_m / 2)
        Ja = None
        for _ in range(16):
            c = spot_c()
            d = self._limit(np.linalg.solve(Jb, c), 0.5 * self.fov_m / 2)
            bs = defl.beam_shift
            defl.beam_shift = Point(bs.x - d[0], bs.y - d[1])
            if not c2_in:
                if np.hypot(*spot_c()) < 0.004:
                    break
                continue
            try:
                if Ja is None:
                    best = (np.hypot(*spread_c()), c2.position)
                    Ja = self.jacobian(spread_c, lambda: c2.position, lambda p: setattr(c2, "position", p), 2e-6)
                c = spread_c()
            except TypeError:                             # spread beam lost (clipped by the aperture): go back
                c2.position = best[1]
                self.log("  C2 centring lost the spread beam; C2 back at its best position")
                break
            e = float(np.hypot(*c))
            if e < best[0]:
                best = (e, c2.position)
            elif e > 2 * best[0] + 0.05:                  # diverging: back to the best position
                c2.position = best[1]
                break
            if e < 0.004:
                break
            d = self._limit(np.linalg.solve(Ja, c), 6e-6)
            p = c2.position
            c2.position = Point(p.x - d[0], p.y - d[1])
        c = spot_c()
        d = np.linalg.solve(Jb, c)
        bs = defl.beam_shift
        defl.beam_shift = Point(bs.x - d[0], bs.y - d[1])
        s1 = float(np.hypot(*self.spot()["c"]))
        p1 = float(np.hypot(*self.spread()["c"])) if c2_in else 0.0
        return "fixed", "%s -> spot %.3f" % (before, s1) + (", spread %.3f" % p1 if c2_in else "")

    def step_gun(self, fix):
        m = self.m
        defl = m.optics.deflectors
        self.goto_mag(20e3)
        self.set_beam(0.35)                               # partly converged, whole beam on the screen

        def current():
            self._check()
            return 0.5 * (m.detectors.screen.measure_current() + m.detectors.screen.measure_current())

        ok, why = compat.writable(lambda: defl.gun_tilt, lambda p: setattr(defl, "gun_tilt", p))
        if not ok:
            return "skip", "gun tilt is not writable from AutoScript on this account (%s)" % why
        try:
            c0 = current()
        except Exception as ex:                           # noqa: BLE001
            return "skip", "screen current not available (%s)" % ex
        if not c0 or c0 <= 0:
            return "skip", "no screen current (screen out, or beam blanked)"
        gain = 0.0
        base = defl.gun_tilt
        for dx, dy in ((0.03, 0), (-0.03, 0), (0, 0.03), (0, -0.03)):
            defl.gun_tilt = Point(base.x + dx, base.y + dy)
            gain = max(gain, current() / c0 - 1)
        defl.gun_tilt = base
        if gain < 0.005:
            return "ok", "%.3g A (at maximum)" % c0
        if not fix:
            return "off", "%.3g A, +%.1f %% available" % (c0, gain * 100)
        best = self._pattern_search(lambda: defl.gun_tilt, lambda p: setattr(defl, "gun_tilt", p),
                                    current, 0.1, 0.005, maximise=True)
        return "fixed", "%.3g A -> %.3g A" % (c0, best)

    def step_c2stig(self, fix):
        """Condenser astigmatism splits the C2 crossover into two line foci (±dz). Off crossover by zc the beam is an
        ellipse (ellipticity ~ 2dz/zc) that turns round again when dz > zc (a false minimum). Coarse search far from
        crossover (beam 0.6 of the field), then fine search at 0.2 of the field."""
        stig = self.m.optics.stigmators
        self.goto_mag(20e3)
        self.set_beam(0.2)                                # just off crossover: condenser astigmatism shows as an ellipse

        def ell():
            b = self.beam("spot")
            return 1.0 if b is None else b["ell"]

        def ell_far():
            self.set_beam(0.6)
            b = self.beam("spread")
            return 1.0 if b is None else b["ell"]
        e0 = ell()
        if e0 < 0.03:
            return "ok", "ellipticity %.3f" % e0
        if not fix:
            return "off", "ellipticity %.3f" % e0
        get, set_ = (lambda: stig.condenser_stigmator), (lambda p: setattr(stig, "condenser_stigmator", p))
        self._pattern_search(get, set_, ell_far, 0.2, 0.02, maximise=False, max_evals=60)
        self.set_beam(0.2)
        e1 = self._pattern_search(get, set_, ell, 0.03, 0.002, maximise=False, max_evals=60)
        return "fixed", "ellipticity %.3f -> %.3f" % (e0, e1)

    def step_z(self, fix):
        m = self.m
        stage = m.specimen.stage
        self.goto_mag(125e3, at_least=True)
        self.beam_size.set_m(4e-6)                    # 2 µm radius: uniform field, pivot errors do not matter
        compat.set_focus(m, 0.0)                          # objective at eucentric focus
        z0 = stage.position.z
        self._screen(self._is_flucam(self.camera))
        m.auto_functions.run_beam_tilt_auto_focus(RunBeamTiltAutoFocusSettings(
            camera_detector=self.camera, focus_method=FocusMethod.STAGE_Z, maximum_iterations=6))
        dz = stage.position.z - z0
        before = "Z offset %.3f um" % (-dz * 1e6)
        if abs(dz) < 100e-9:
            stage.absolute_move(StagePosition(z=z0))      # within tolerance: leave the stage where it was
            return "ok", before
        if not fix:
            stage.absolute_move(StagePosition(z=z0))
            return "off", before
        return "fixed", "%s -> corrected by %+.2f um" % (before, dz * 1e6)

    def _wobble_shift(self, wob):
        m = self.m
        d0 = compat.get_defocus(m)
        compat.set_defocus(m, d0 + wob); a, _ = self.frame("image")
        compat.set_defocus(m, d0 - wob); b, _ = self.frame("image")
        compat.set_defocus(m, d0)
        return np.array(image_shift(b, a))

    def step_rot(self, fix):
        m = self.m
        if not fix and self.results.get("z", ("",))[0] == "off":
            return "skip", "correct eucentric focus first; the image is too far from focus to measure the tilt"
        defl = m.optics.deflectors
        self.goto_mag(125e3, at_least=True)
        self.beam_size.set_m(2e-6)                    # 1 µm radius: nearly parallel, enough electrons per pixel
        px = self.frame("image")[1]                       # pixel of the imaging camera (the beam camera may differ)
        # focus wobble giving ~3 px of image shift per mrad, so offsets up to ~10 mrad stay inside the correlation window
        wob = float(np.clip(1500 * px, 150e-9, 8e-6))
        shift = lambda: 0.5 * (self._wobble_shift(wob) + self._wobble_shift(wob))
        s0 = shift()
        # calibrate the image-shift response to beam tilt with central differences
        base = defl.beam_tilt
        probe = 1.5e-3
        cols = []
        for d in ((probe, 0.0), (0.0, probe)):
            defl.beam_tilt = Point(base.x + d[0], base.y + d[1]); sp = shift()
            defl.beam_tilt = Point(base.x - d[0], base.y - d[1]); sm = shift()
            cols.append((sp - sm) / (2 * probe))
        defl.beam_tilt = base
        J = np.column_stack(cols)
        sv = np.linalg.svd(J, compute_uv=False)
        if not np.isfinite(J).all() or sv[1] <= 0 or sv[0] / sv[1] > 3:
            return "err", "calibration failed (beam-tilt response is not a clean rotation); try on a thinner area"
        tau = np.linalg.solve(J, s0)
        t0 = float(np.hypot(*tau)) * 1e3
        if t0 < 0.8:
            return "ok", "%.2f mrad" % t0
        if not fix:
            return "off", "%.2f mrad" % t0
        gain, s_prev = 1.0, float(np.hypot(*s0))
        for _ in range(8):
            step = self._limit(gain * tau, 5e-3)
            bt = defl.beam_tilt
            defl.beam_tilt = Point(bt.x - step[0], bt.y - step[1])
            s1 = shift()
            if np.hypot(*s1) > s_prev:                    # got worse: undo and take a smaller step
                defl.beam_tilt = bt
                gain /= 2
                if gain < 0.1:
                    break
                continue
            s_prev = float(np.hypot(*s1))
            tau = np.linalg.solve(J, s1)
            if np.hypot(*tau) * 1e3 < 0.1:
                break
        return "fixed", "%.2f -> %.2f mrad" % (t0, float(np.hypot(*tau)) * 1e3)

    def _central_spot(self):
        """Centre of the undiffracted beam in a diffraction pattern (field half-widths, x right, y up)."""
        a = 0.5 * (self.frame("spot")[0] + self.frame("spot")[0])     # two frames against shot noise
        peak = np.percentile(a, 99.99)
        if peak <= max(5 * self._dark(self.beam_camera), 20):
            return None
        ys, xs = np.nonzero(a > 0.5 * peak)
        w = a[ys, xs] - 0.5 * peak                                     # weight above the threshold: sub-pixel centre
        n = a.shape[0]
        return np.array([((xs + 0.5) / (n / 2) - 1) @ w, (1 - (ys + 0.5) / (n / 2)) @ w]) / w.sum()

    def step_proj(self, fix):
        """Diffraction mode: bring the central beam onto the camera centre with the projector (diffraction) shift,
        calibrated as a 2x2 response. Done after the rotation centre, because beam tilt also moves the pattern."""
        m = self.m
        defl = m.optics.deflectors
        stopper = m.optics.beam_stopper
        stop_was = str(stopper.insertion_state)
        self.goto_mag(20e3)
        self.set_beam(1.0)                                # parallel illumination: sharp central spot
        m.optics.projector_mode = "Diffraction"
        try:
            if stop_was != "Retracted":
                stopper.retract()
            c = self._central_spot()
            if c is None:
                return "err", "no central beam in the diffraction pattern"
            c0 = float(np.hypot(*c))
            if c0 < 0.01:
                return "ok", "central beam %.3f from centre" % c0
            if not fix:
                return "off", "central beam %.3f from centre" % c0
            J = self.jacobian(self._central_spot, lambda: defl.image_shift,
                              lambda p: setattr(defl, "image_shift", p), 0.05 * 2.5e-6)
            for _ in range(8):
                d = self._limit(np.linalg.solve(J, c), 0.5 * 2.5e-6)
                p = defl.image_shift
                defl.image_shift = Point(p.x - d[0], p.y - d[1])
                c = self._central_spot()
                if np.hypot(*c) < 0.002:
                    break
            return "fixed", "central beam %.3f -> %.3f from centre" % (c0, float(np.hypot(*c)))
        finally:
            if stop_was != "Retracted":
                stopper.insert()
            m.optics.projector_mode = "Imaging"           # the next steps image the specimen

    # ------------------------------------------------------------------ gun shift (Talos guide pp. 102, 106)
    def step_gshift(self, fix):
        """Centre spot 9 with gun shift and spot 3 with beam shift until changing the spot no longer moves it."""
        m = self.m
        defl = m.optics.deflectors
        self.goto_mag(20e3)
        sp0 = m.optics.spot_size_index
        ok, why = compat.writable(lambda: defl.gun_shift, lambda p: setattr(defl, "gun_shift", p))
        if not ok:
            return "skip", "gun shift is not writable from AutoScript on this account (%s)" % why

        def at(sp):
            m.optics.spot_size_index = sp
            b = self.spot()
            return None if b is None else b["c"]
        try:
            c3, c9 = at(3), at(9)
            if c3 is None or c9 is None:
                return "err", "focused spot not visible at spot 3 and 9"
            d0 = float(np.hypot(*(c9 - c3)))
            if d0 < 0.01:
                return "ok", "spot 3 -> 9 moves %.3f" % d0
            if not fix:
                return "off", "spot 3 -> 9 moves %.3f" % d0
            m.optics.spot_size_index = 9
            Jg = self.jacobian(lambda: at(9), lambda: defl.gun_shift, lambda p: setattr(defl, "gun_shift", p), 0.05)
            m.optics.spot_size_index = 3
            Jb = self.jacobian(lambda: at(3), lambda: defl.beam_shift, lambda p: setattr(defl, "beam_shift", p),
                               0.05 * self.fov_m / 2)
            d = d0
            for _ in range(10):
                c9 = at(9)
                g = self._limit(np.linalg.solve(Jg, c9), 0.3)
                p = defl.gun_shift
                defl.gun_shift = Point(p.x - g[0], p.y - g[1])
                c3 = at(3)
                b = np.linalg.solve(Jb, c3)
                p = defl.beam_shift
                defl.beam_shift = Point(p.x - b[0], p.y - b[1])
                d = float(np.hypot(*(at(9) - at(3))))
                if d < 0.002:
                    break
            return "fixed", "spot 3 -> 9 moves %.3f -> %.3f" % (d0, d)
        finally:
            m.optics.spot_size_index = sp0

    # ------------------------------------------------------------------ beam tilt pivot points (Talos pp. 100, 106)
    def _pivot(self, axis):
        """Getter and setter of one pivot point as a Point. The parameter names come from the server (see
        compat.pivot_parameters); _pivots must have been resolved by step_pivot."""
        px, py = self._pivots[axis]
        al = self.m.optics.alignments
        get = lambda: Point(al.read_parameter(px).value_double, al.read_parameter(py).value_double)

        def set_(p):
            al.write_parameter(px, Variant(value_double=float(p.x)))
            al.write_parameter(py, Variant(value_double=float(p.y)))
        return get, set_

    def _resolve_pivots(self):
        """None if the pivot points can be used, else the reason to skip the step."""
        if self._pivots is None:
            pivots, how = compat.pivot_parameters(self.m, self.pivot_config if self.pivot_config != "auto" else None)
            if pivots is None:
                return how
            self._pivots = pivots
            self.log("  pivot points %s: %s" % (how, ", ".join("%s.%s" % (p.element, p.parameter)
                                                               for a in ("x", "y") for p in pivots[a])))
        for axis in ("x", "y"):
            get, set_ = self._pivot(axis)
            try:
                value = get()
            except Exception as ex:                       # noqa: BLE001
                return "pivot point %s cannot be read (%s)" % (axis, ex)
            if value.x is None or value.y is None:
                return "pivot point %s is not a number on this server" % axis
            ok, why = compat.writable(get, set_)
            if not ok:
                return "pivot point %s is not writable from AutoScript (%s)" % (axis, why)
        return None

    def _tilt_move(self, axis, w=4e-3):
        """Half the displacement of the focused spot between +w and -w beam tilt along axis (field half-widths).
        If the spot leaves the field (pivot points far off), the wobble is reduced and the result scaled back."""
        defl = self.m.optics.deflectors
        b0 = defl.beam_tilt
        for k in (1, 2, 4, 8):
            wk = w / k
            e = (wk, 0.0) if axis == "x" else (0.0, wk)
            defl.beam_tilt = Point(b0.x + e[0], b0.y + e[1]); p = self.spot()
            defl.beam_tilt = Point(b0.x - e[0], b0.y - e[1]); q = self.spot()
            defl.beam_tilt = b0
            if p is not None and q is not None and max(np.abs(p["c"]).max(), np.abs(q["c"]).max()) < 0.9:
                return (p["c"] - q["c"]) / 2 * k
        raise RuntimeError("focused spot left the field during the tilt wobble")

    def _recentre_spot(self):
        """Put the focused spot back on the field centre with beam shift (a changed pivot point moves it, because the
        static beam tilt is then pivoted about another point)."""
        defl = self.m.optics.deflectors
        for _ in range(4):
            s = self.spot()
            if s is None:
                self.find_beam()
                continue
            if np.hypot(*s["c"]) < 0.05:
                return
            bs = defl.beam_shift
            defl.beam_shift = Point(bs.x - s["c"][0] * self.fov_m / 2, bs.y - s["c"][1] * self.fov_m / 2)

    def step_pivot(self, fix):
        if not fix and self.results.get("z", ("",))[0] == "off":
            return "skip", "correct eucentric focus first; off focus a tilt also moves the beam image"
        why = self._resolve_pivots()
        if why:
            return "skip", why
        self.goto_mag(43e3)                               # coarse: a large error keeps the spot on screen
        f43 = self.fov_m
        d0 = max(np.hypot(*self._tilt_move("x")), np.hypot(*self._tilt_move("y"))) * f43
        self.goto_mag(125e3, at_least=True)
        d0 /= self.fov_m
        if d0 < 0.2:
            d0 = max(np.hypot(*self._tilt_move("x")), np.hypot(*self._tilt_move("y")))
        if d0 < 0.02:
            return "ok", "spot moves %.3f" % d0
        if not fix:
            return "off", "spot moves %.3f" % d0
        moves = {}
        for target in (43e3, 125e3):
            self.goto_mag(target)
            for axis in ("x", "y"):
                self._recentre_spot()
                get, set_ = self._pivot(axis)
                J = self.jacobian(lambda: self._tilt_move(axis), get, set_, 0.1 if target < 1e5 else 0.03)
                mv = self._tilt_move(axis)
                for _ in range(8):
                    if np.hypot(*mv) < 0.003:
                        break
                    d = self._limit(np.linalg.solve(J, mv), 1.0)
                    p = get()
                    for frac in (1.0, 0.5, 0.25):         # a step that loses the spot is taken back and shortened
                        set_(Point(p.x - frac * d[0], p.y - frac * d[1]))
                        self._recentre_spot()
                        try:
                            mv = self._tilt_move(axis)
                            break
                        except RuntimeError:
                            set_(p)
                    else:
                        raise RuntimeError("focused spot left the field during the tilt wobble")
                moves[axis] = float(np.hypot(*mv))
        return "fixed", "spot moves %.3f -> %.3f" % (d0, max(moves.values()))

    # ------------------------------------------------------------------ coma-free alignment (Talos p. 105)
    def _defocus_fit(self):
        imgs, px = [], None
        for _ in range(4):
            a, px = self.frame("image")
            imgs.append(a)
        lam = electron_wavelength_nm(self._ht())
        theta, d, q = fit_defocus_map(power_spectrum(imgs), px * 1e9, lam, cs_nm=self.cs_nm)
        return fit_astigmatism(theta, d, q)

    def step_coma(self, fix):
        """Wobble the beam tilt between +w and -w along x and along y; a tilt t off the coma-free axis adds 2 Cs |t|^2
        of defocus, so the defocus difference is 8 Cs (t.w). Adjust the beam tilt until both differences vanish."""
        m = self.m
        if not fix and self.results.get("z", ("",))[0] == "off":
            return "skip", "correct eucentric focus first"
        if abs(self.cs_nm) < 0.1e6:                      # Cs below 0.1 mm: an aberration-corrected column
            return "skip", "aberration-corrected column (Cs %.3g mm): coma is tuned with the corrector" % (self.cs_nm * 1e-6)
        defl = m.optics.deflectors
        self.goto_mag(1.5e6)
        self.beam_size.set_m(1.4e-6)
        d0 = compat.get_defocus(m)
        compat.set_defocus(m, d0 - 1000e-9)
        w = 5e-3

        def g(axis):
            b = defl.beam_tilt
            e = (w, 0.0) if axis == "x" else (0.0, w)
            defl.beam_tilt = Point(b.x + e[0], b.y + e[1]); p = self._defocus_fit()
            defl.beam_tilt = Point(b.x - e[0], b.y - e[1]); q = self._defocus_fit()
            defl.beam_tilt = b
            return None if p is None or q is None else p[0] - q[0]
        try:
            gx, gy = g("x"), g("y")
            if gx is None or gy is None:
                return "skip", "no Thon rings here: move to amorphous film"
            slope0 = 8 * self.cs_nm * w * 1e-3                 # nm of defocus difference per mrad (theory)
            t0 = float(np.hypot(gx, gy)) / slope0
            if t0 < 0.2:
                return "ok", "%.2f mrad" % t0
            if not fix:
                return "off", "%.2f mrad" % t0
            sl = {}
            for axis, g0 in (("x", gx), ("y", gy)):              # calibrate sign and size with a 0.5 mrad step
                b = defl.beam_tilt
                defl.beam_tilt = Point(b.x + (0.5e-3 if axis == "x" else 0), b.y + (0.5e-3 if axis == "y" else 0))
                g1 = g(axis)
                defl.beam_tilt = b
                s_ = (g1 - g0) / 0.5 if g1 is not None else slope0
                sl[axis] = s_ if 0.3 * slope0 < abs(s_) < 3 * slope0 else np.sign(s_ or 1) * slope0
            t = t0
            for _ in range(4):
                if t < 0.05:
                    break
                b = defl.beam_tilt
                dx = float(np.clip(gx / sl["x"], -2, 2)) * 1e-3
                dy = float(np.clip(gy / sl["y"], -2, 2)) * 1e-3
                defl.beam_tilt = Point(b.x - dx, b.y - dy)
                gx, gy = g("x"), g("y")
                if gx is None or gy is None:
                    break
                t = float(np.hypot(gx / sl["x"], gy / sl["y"]))
            return "fixed", "%.2f -> %.2f mrad" % (t0, t)
        finally:
            compat.set_defocus(m, d0)

    def _astigmatism(self):
        imgs, px = [], None
        for _ in range(4):
            a, px = self.frame("image")
            imgs.append(a)
        lam = electron_wavelength_nm(self._ht())
        theta, d, q = fit_defocus_map(power_spectrum(imgs), px * 1e9, lam, cs_nm=self.cs_nm)
        fit = fit_astigmatism(theta, d, q)
        return None if fit is None else float(np.hypot(*fit[1]))

    def _ht(self):
        try:
            return float(self.m.source.acceleration_voltage.value)
        except Exception:
            return 200e3

    def step_ostig(self, fix):
        m = self.m
        if not fix and self.results.get("z", ("",))[0] == "off":
            return "skip", "correct eucentric focus first; Thon rings are unreadable this far from focus"
        self.goto_mag(1.5e6)
        self.beam_size.set_m(1.4e-6)                      # 0.7 µm radius: parallel enough for Thon rings
        d0 = compat.get_defocus(m)
        compat.set_focus(m, 0.0)
        compat.set_defocus(m, compat.get_defocus(m) - 1000e-9)   # ~1 µm underfocus: 8-9 Thon rings inside Nyquist at 1.5 Mx
        try:
            a0 = self._astigmatism()
            if a0 is None:
                return "skip", "no Thon rings here: move to amorphous film"
            if a0 < 3:
                return "ok", "%.1f nm" % a0
            if not fix:
                return "off", "%.1f nm" % a0
        finally:
            compat.set_defocus(m, d0)
        self._screen(self._is_flucam(self.camera))
        r = m.auto_functions.run_objective_auto_stigmator(RunObjectiveAutoStigmatorSettings(camera_detector=self.camera))
        return "fixed", "%.1f -> %.1f nm" % (a0, r.astigmatism * 1e9)

    def step_objap(self, fix):
        """Objective aperture: in diffraction its disc (filled with diffuse scattering from the film) must be centred on
        the central beam. Done last, because the beam tilt (rotation centre / coma-free) moves the central beam."""
        m = self.m
        want = self._want("objective")
        if want is None:
            return "skip", "no objective aperture (left out)"
        stopper = m.optics.beam_stopper
        stop_was = str(stopper.insertion_state)
        self.goto_mag(20e3)
        self.set_beam(1.0)
        m.optics.projector_mode = "Diffraction"
        try:
            if stop_was != "Retracted":
                stopper.retract()
            self.select_aperture("objective", None)       # central beam and reference frame without the aperture
            c0 = self._central_spot()
            ref = self.aperture_ref(cam=self.beam_camera)   # diffraction: the central beam is in the frame
            self.select_aperture("objective", want)
            if c0 is None:
                return "err", "no central beam in the diffraction pattern"
            disc = self.aperture_disc(ref)
            if disc is None:
                return "skip", "aperture not visible in diffraction: move onto amorphous film"
            r = self._centre_aperture("objective", lambda: (self.aperture_disc(ref) or {"c": None})["c"], c0,
                                      disc["r"], fix, 0.05, "the central beam")
            return r or ("skip", "aperture lost while centring")
        finally:
            if stop_was != "Retracted":
                stopper.insert()
            m.optics.projector_mode = "Imaging"

    def step_saap(self, fix):
        """SA aperture: in imaging it limits the illuminated field to a disc that must sit on the screen centre.
        The magnification is chosen so the disc fills about a third of the field."""
        m = self.m
        want = self._want("sa")
        if want is None:
            return "skip", "no SA aperture (left out)"
        mag = 20e3 * 40.0 / want
        disc = ref = None
        for _ in range(6):
            self.goto_mag(mag)
            self.set_beam(1.4)
            self.select_aperture("sa", None)
            ref = self.aperture_ref()
            self.select_aperture("sa", want)
            disc = self.aperture_disc(ref)
            if disc is None or disc["r"] > 0.6:
                mag /= 2                                  # disc larger than the field (no edge visible)
            elif disc["r"] < 0.15:
                mag *= 2
            else:
                break
        else:
            return "skip", "SA aperture edge not found (try a thinner area or a spread beam)"
        r = self._centre_aperture("sa", lambda: (self.aperture_disc(ref) or {"c": None})["c"], np.zeros(2),
                                  disc["r"], fix, 0.05, "the screen centre")
        return r or ("skip", "aperture lost while centring")

    # ================================================================== run
    def run(self, fix=True, steps=None, apertures=None):
        """apertures: plan from aperture_plan() - which C2 / objective / SA aperture (µm) to align with, or None for
        "no aperture". Default: C2 inserted, objective and SA as they are. The objective and SA apertures stay out
        while the column is aligned and are centred at the end; at high magnification (Mh) the objective aperture is
        left out unless objective_at_high_mag is set. Check only measures with the apertures as they are."""
        if apertures is None and fix:                    # aperture choice from twin_settings.yaml, if any
            from . import settings
            ch = settings.aperture_choice()
            if ch:
                apertures = aperture_plan(ch.get("c2", "as is"), ch.get("objective", "as is"), ch.get("sa", "as is"),
                                          bool(ch.get("objective_at_high_mag")))
        m = self.m
        try:                                   # the alignments are TEM procedures
            if str(m.optics.optical_mode) == "Stem":
                m.optics.optical_mode = "Tem"
                self.log("optical mode: STEM -> TEM for the alignment")
        except Exception:
            pass
        plan = all_steps()
        steps = steps or [s[0] for s in plan if s[5]]
        self.stop_requested = False
        self.results = {}
        for cam in (self.camera, self.beam_camera):
            if not compat.has_camera(m, cam):
                raise RuntimeError("camera %s is not on this microscope (cameras: %s); set auto_align.camera / beam_camera"
                                   % (cam, compat.camera_names(m)))
        stage = m.specimen.stage
        saved = {
            "mag": m.optics.magnification.value, "intensity": m.optics.intensity, "defocus": compat.get_defocus(m),
            "projector": m.optics.projector_mode, "pos": stage.position,
            "screen": m.detectors.screen.position,
        }
        self.log(("Auto align" if fix else "Check alignment") + " (AutoScript): start")
        try:
            m.optics.projector_mode = "Imaging"
            if saved["screen"] == "Inserted":
                m.detectors.screen.retract()
            compat.blank(m)                               # dark level of each camera
            self.fov_m = compat.field_of_view_m(self.acquire(self.cam_for("spread"), self.frame_px, self.exp["spread"]))
            for cam in {str(self.camera): self.camera, str(self.beam_camera): self.beam_camera}.values():
                self.dark[str(cam)] = float(np.percentile(self.acquire(cam, self.frame_px, self.exp["spread"]).data, 99.95))
            compat.unblank(m)
            self.log("  cameras: beam measurements on %s, specimen images on %s" % (self.beam_camera, self.camera))
            self.ap_start = self.aperture_state()
            self.plan = self._make_plan(apertures, fix)
            fmt = lambda v: "none" if v is None else "%g µm" % v
            self.log("  apertures: C2 %s, objective %s, SA %s" % (
                fmt(self.plan["c2"]), fmt(self.plan["objective"]), fmt(self.plan["sa"])))
            self.select_aperture("c2", self.plan["c2_use"])
            if self.plan["c2"] is None:
                self.log("  the %g µm C2 aperture is used while %s and retracted at the end"
                         % (self.plan["c2_use"], "aligning" if fix else "measuring"))
            for k in ("objective", "sa"):                 # out while the column is aligned; centred by their own steps
                self.select_aperture(k, None)
            order = [s[0] for s in plan]
            for sid, name, tol, fn, origin, enabled in plan:
                if sid not in steps:
                    continue
                self.progress(sid, "run", "measuring…")
                try:
                    status, text = fn(self, fix) if fn else getattr(self, "step_" + sid)(fix)
                except Stopped:
                    self.progress(sid, "err", "stopped")
                    raise
                except Exception as ex:
                    status, text = "err", str(ex)
                if not fix and status == "off" and any(self.results.get(p, ("",))[0] == "off" for p in order[:order.index(sid)]):
                    text += " (approximate: earlier steps are out of tolerance)"
                self.results[sid] = (status, text)
                if status == "fixed" and sid in ("beam", "gun", "gshift", "c2stig"):
                    self.beam_size.cal = None         # the illumination changed: calibrate the C2 lens again
                self.progress(sid, status, text)
                self.log("  %s: %s · %s" % (name, status, text))
            # gun tilt and condenser stigmation move the beam slightly: touch up the beam centring at the end
            if fix and "beam" in steps and any(self.results.get(k, ("",))[0] == "fixed"
                                               for k in ("gun", "gshift", "c2stig", "pivot", "rot", "coma")):
                for k in ("objective", "sa"):         # back in at the end (they would clip the spread beam)
                    self.select_aperture(k, None)
                try:
                    status, text = self.step_beam(True)
                except Stopped:
                    raise
                except Exception as ex:                   # the touch-up must not lose the alignment done so far
                    status, text = "err", str(ex)
                    self.log("  Beam shift + C2 aperture: final touch-up failed · %s" % ex)
                if status == "fixed":
                    self.log("  Beam shift + C2 aperture: re-centred after gun tilt / C2 stigmation · " + text)
            self.log(("Auto align" if fix else "Check alignment") + " (AutoScript): done")
        except Stopped:
            self.log("Auto align (AutoScript): stopped")
        finally:
            try:
                compat.unblank(m)
                m.optics.magnification.value = saved["mag"]
                m.optics.intensity = saved["intensity"]
                compat.set_defocus(m, saved["defocus"])
                m.optics.projector_mode = saved["projector"]
                self._finish_apertures(fix, saved["mag"])
                p = saved["pos"]
                stage.absolute_move(StagePosition(x=p.x, y=p.y))
                self._screen(str(saved["screen"]) == "Inserted")     # as it was (the FluCam steps insert it)
            except Exception as ex:
                self.log("  could not restore working conditions: %s" % ex)
        return self.results

    def _finish_apertures(self, fix, mag):
        """Leave the objective and SA apertures as planned (fix) or as they were (check only)."""
        if self.plan is None:
            return
        if self.plan["c2"] is None:
            self.select_aperture("c2", None)
            self.log("  C2 aperture retracted (not used)")
        for k in ("objective", "sa"):
            want = self.plan[k] if fix else self.ap_start.get(k)
            if fix and k == "objective" and want is not None and not self.plan["objective_at_high_mag"] \
                    and self._is_high_mag(mag):
                self.select_aperture(k, None)
                self.log("  objective aperture centred, then left out: the working magnification (%s) is high; "
                         "insert it when you go to lower magnification" % (getattr(mag, "label", None) or mag.nominal))
                continue
            self.select_aperture(k, want)


def main(argv=None):
    from autoscript_tem_microscope_client import TemMicroscopeClient
    ap = argparse.ArgumentParser(description="Auto alignment with AutoScript calls only")
    ap.add_argument("--host", default="localhost")
    ap.add_argument("--port", type=int, default=7524)
    ap.add_argument("--check", action="store_true", help="measure and report only")
    ap.add_argument("--steps", default="", help="comma-separated subset (default: all enabled steps): " +
                    ",".join(s[0] for s in all_steps()))
    ap.add_argument("--camera", help="camera for specimen images (default from twin_settings.yaml: BM-Ceta)")
    ap.add_argument("--beam-camera",
                    help="camera for the focused spot, spread beam and diffraction central beam (default Flucam, "
                         "so the BM-Ceta never sees them)")
    ap.add_argument("--cs", type=float, help="objective Cs in metres (default from twin_settings.yaml: 1.2e-3)")
    ap.add_argument("--c2", default="as is", help="C2 aperture in µm, 'none' or 'as is' (default: as is, inserted)")
    ap.add_argument("--objective", default="as is", help="objective aperture in µm, 'none' or 'as is'")
    ap.add_argument("--sa", default="as is", help="SA aperture in µm, 'none' or 'as is'")
    ap.add_argument("--objective-at-high-mag", action="store_true",
                    help="keep the objective aperture in when the working magnification is Mh")
    a = ap.parse_args(argv)
    m = TemMicroscopeClient()
    m.connect(a.host, a.port)
    try:
        t0 = time.time()
        plan = None if (a.c2, a.objective, a.sa) == ("as is",) * 3 and not a.objective_at_high_mag else \
            aperture_plan(a.c2, a.objective, a.sa, a.objective_at_high_mag)
        AutoAligner(m, camera=a.camera, cs=a.cs, beam_camera=a.beam_camera).run(fix=not a.check, steps=a.steps.split(",") if a.steps else None,
                                                     apertures=plan)
        print("took %.1f s" % (time.time() - t0))
    finally:
        m.disconnect()


if __name__ == "__main__":
    # run through the package module, so steps registered by user_alignments.py land in the same registry
    from tem_twin3 import autoalign as _canonical
    _canonical.main()
