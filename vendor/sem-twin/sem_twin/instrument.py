"""
The GeminiSEM twin: microscope state, SmartSEM Remote API semantics (Get / Set / Execute / Grab / stage), timing
(EHT run-up, pump-down, stage motion, frame scanning, freeze at end of frame) and the auto functions.

Every public API method returns exactly what the COM control returns to Python (win32com):

    InitialiseRemoting() -> 0
    Get(name, 0)         -> (code, value)        AP_* float, DP_* string
    Set(name, value)     -> (code, value)        code 0 = accepted
    Execute(cmd)         -> code
    Grab(x, y, w, h, reduction, filename) -> code
    GetStagePosition()   -> (code, x, y, z, t, r, m)    metres / degrees
    MoveStage(x, y, z, t, r, m) -> code
    GetLimits(name)      -> (code, low, high)

The methods prefixed Twin... exist only on the twin (ground truth, misalignments, live view).
"""

import collections
import copy
import io
import logging
import math
import os
import random
import threading
import time
from pathlib import Path

import cv2
import numpy as np
import yaml

from . import calibration
from . import catalog as C
from . import imaging
from . import scene3d
from .column import Column  # noqa: F401  (first-order model; emtwin_column.make_column chooses)
from .emtwin_column import make_column
from .autotune import Tuner
from .extscan import ExtScan

log = logging.getLogger("sem_twin")
ROOT = Path(__file__).resolve().parent.parent
MAX_RENDER = 8192 * 6144


def load_profile(name_or_path="geminisem_500"):
    p = Path(name_or_path)
    if not p.suffix:
        p = ROOT / "instruments" / (name_or_path + ".yaml")
    with open(p, encoding="utf-8") as f:
        prof = yaml.safe_load(f)
    prof["_file"] = str(p)
    return calibration.apply(prof)     # the calibration to the real SEM the profile names (calibration.py)


class O_(dict):
    """A dict with attribute access (the live view's state)."""
    __getattr__ = dict.__getitem__

    def __setattr__(self, k, v):
        self[k] = v


class State:
    """Everything the column, stage and detectors are set to (SI units)."""

    def __init__(self, prof):
        st, ob, eht = prof["stage"], prof["objective"], prof["eht"]
        self.profile_z_top = st["z_top_mm"] * 1e-3
        self.vacuum = "Vac OK"
        self.runup = "EHT Off"
        self.target_volts = eht["default_kv"] * 1e3
        self.volts = 0.0
        self.aperture = int(prof["default_aperture"])
        self.high_current = False
        self.current = 100e-12
        self.condenser = None                             # emtwin column: None = follow AP_IPROBE, else set directly
        self.wd = ob["default_wd_mm"] * 1e-3
        self.stig_x = self.stig_y = 0.0
        self.ap_align = {}                                 # per aperture: [x %, y %] (stored per aperture, as SmartSEM)
        self.mag = 1000.0
        self.store = int(prof["default_store"])
        self.scan_rate = int(prof["default_scan_rate"])
        self.scanrot_on = False
        self.scanrot_deg = 0.0
        self.beamshift_x = self.beamshift_y = 0.0
        self.brightness = 50.0
        self.contrast = 50.0
        self.detector = prof["default_detector"]
        self.absd_segment = "A+B+C+D"                   # DP_ABSD_SEGMENT: A, B, C, D or A+B+C+D
        self.blanked = False
        self.gun_valve_open = True                        # column chamber valve (gun / column isolation): beam path
        self.ext_scan = False                              # DP_EXT_SCAN_CONTROL: the scan comes from outside
        self.ext_select = "Ext 0"                          # DP_EXT_SCAN_SELECT
        self.beam_blanked = False                          # DP_BEAM_BLANKED: the slow blanker
        self.frozen = False
        self.freeze_on = 2
        self.freeze_pending = False
        self.high_vacuum = True
        self.cc_in = False
        self.cc_level = 0.0
        self.hp_target = 30.0
        h = st["home"]
        self.stage = {"x": h["x_mm"] * 1e-3, "y": h["y_mm"] * 1e-3, "z": h["z_mm"] * 1e-3,
                      "t": h["t_deg"], "r": h["r_deg"], "m": h["m_mm"] * 1e-3}
        self.stage_target = None
        self.auto_fn = "Off"
        self.specimen_seed = 1
        self.hidden = {"stig_x": 0.0, "stig_y": 0.0, "ap_x": 0.0, "ap_y": 0.0}
        self.drift = [0.0, 0.0]
        self.drift_v = [0.0, 0.0]
        self.wobble = "off"                                # off | focus | stig_x | stig_y

        self.stig_align_x = self.stig_align_y = 0.0        # stigmator centring (SmartSEM: Stigmation alignment)
        self.stage_err = [0.0, 0.0]                        # hidden: where the stage really is minus what it reads (m)
        self.cal = {}                                      # calibration response (calibration.py), read by imaging

    # convenient views
    @property
    def beam_on(self):
        return self.runup == "Beam On"

    @property
    def vacuum_ok(self):
        return self.vacuum == "Vac OK"

    @property
    def ap_align_x(self):
        return self.ap_align.get(self.aperture, [0.0, 0.0])[0]

    @property
    def ap_align_y(self):
        return self.ap_align.get(self.aperture, [0.0, 0.0])[1]

    dwell = 0.0                                            # set by the twin from the scan rate


class GeminiSemTwin:
    def __init__(self, profile="geminisem_500", seed=20261117, time_scale=None, start_beam_on=True, hub=False,
                 real_page=None, column_model="emtwin"):
        # hub: this object is the SEM device's hold on the REAL microscope (sem_twin.hub); it never simulates.
        # real_page: this twin is simulation only; the real microscope is its own device, whose page is there.
        self.hub, self.real_page = bool(hub), real_page or None
        self.prof = load_profile(profile) if isinstance(profile, str) else profile
        # column_model "emtwin": probe from emtwin ray tracing (emtwin_column.py); "first-order": column.py
        self.col = make_column(self.prof, column_model)
        self.st = State(self.prof)
        self._columns = {getattr(self.col, "model", "first-order"): self.col}
        if hasattr(self.col, "bind"):
            self.col.bind(self.st)
        self.cal = self.prof.get("_calibration") or {}
        self.api = dict(self.cal.get("api") or {})
        self.resp = dict(self.cal.get("response") or {})
        self.st.cal = self.resp
        if self.col.table:                                   # calibrated probe current: fixed by aperture, HC, EHT
            self.st.current = self.col.current_range(self.st.aperture, self.st.high_current, self.st.target_volts)[1]
        _, lo, hi = self.GetLimits("AP_MAG")                # start inside the (calibrated) magnification range
        self.st.mag = min(max(self.st.mag, lo), hi)
        self._stage_last = {"x": 0, "y": 0}
        self._stage_from = None
        self.lock = threading.RLock()
        self.time_scale = float(time_scale if time_scale is not None else self.prof["timing"]["time_scale"])
        self.rng = np.random.default_rng(seed)
        self.seed = seed
        self.clients = set()
        self.calls = collections.deque(maxlen=200)          # API call log for the twin page
        self.frame = None                                   # last frozen frame (uint8) and its truth
        self.frame_truth = None
        self.last_truth = None
        self._frame_start = time.time()
        self._eht_t0 = None
        self._pump_t0 = None
        self._auto_thread = None
        self._auto_abort = False
        self._last_tick = time.time()
        self.drift_enabled = True
        self.ext = ExtScan(self)                            # external scan input + the NI card
        self.tuner = Tuner(self)                            # auto focus / stigmation, brightness / contrast, aperture
        self.real = None                                    # RealBridge while the page drives the real microscope
        self.real_mode = False
        self.wobble_fast = True                             # the wobbler's speed (SmartSEM: "Wobble Fast")
        self._twin_snapshot = None
        self.randomize(seed)
        self._update_dwell()
        if start_beam_on:
            self.st.runup, self.st.volts = "Beam On", self.st.target_volts
        self._stop = threading.Event()
        threading.Thread(target=self._ticker, daemon=True).start()

    # ================================================================ hidden misalignments (ground truth)
    def randomize(self, seed=None):
        """New hidden astigmatism and aperture misalignment (what an operator has to correct)."""
        r = random.Random(seed)
        with self.lock:
            self._hid_base = {"stig_x": r.uniform(-6, 6), "stig_y": r.uniform(-6, 6),
                              "ap_x": r.uniform(-12, 12), "ap_y": r.uniform(-12, 12),
                              "sa_x": r.uniform(-15, 15), "sa_y": r.uniform(-15, 15),
                              "bsd_gain": [r.uniform(0.8, 1.2) for _ in range(4)],
                              "bsd_offset": [r.uniform(-0.02, 0.02) for _ in range(4)]}
            self._hid_seed = r.randrange(1 << 30)
            self._refresh_hidden()
        return seed

    def _refresh_hidden(self):
        """Astigmatism and aperture centring depend a little on EHT and on the aperture (each hole is off-centre)."""
        r = random.Random(self._hid_seed * 31 + self.st.aperture)
        kvb = round(math.log2(max(self.st.target_volts, 20) / 1000.0))
        r2 = random.Random(self._hid_seed * 17 + kvb)
        b = self._hid_base
        self.st.hidden = {"stig_x": b["stig_x"] + r2.uniform(-1.5, 1.5), "stig_y": b["stig_y"] + r2.uniform(-1.5, 1.5),
                          "ap_x": b["ap_x"] * 0.4 + r.uniform(-8, 8), "ap_y": b["ap_y"] * 0.4 + r.uniform(-8, 8),
                          "sa_x": b["sa_x"], "sa_y": b["sa_y"],    # stigmator centring (stig alignment X / Y)
                          "bsd_gain": b["bsd_gain"], "bsd_offset": b["bsd_offset"]}   # aBSD segments A-D

    # ================================================================ derived quantities
    def store_wh(self, idx=None):
        w, h = self.prof["store_resolutions"][self.st.store if idx is None else idx].split("*")
        return int(w), int(h)               # int() takes " 768": SmartSEM writes "1024 * 768"

    def field_width(self):
        m = self.prof["magnification"]
        ref = m["reference_width_mm"] + m.get("reference_width_per_mm_wd", 0.0) * (self.st.wd * 1e3 - m.get("reference_wd_mm", 5.0))
        return ref * 1e-3 / self.st.mag

    def pixel_size(self):
        return self.field_width() / self.store_wh()[0]

    def frame_time(self):
        w, h = self.store_wh()
        over = self.prof.get("scan_line_overhead_s") or []      # calibration: line flyback per scan rate
        o = float(over[self.st.scan_rate]) if self.st.scan_rate < len(over) else 0.0
        return h * (w * self.st.dwell + o)

    def _update_dwell(self):
        self.st.dwell = float(self.prof["scan_rate_dwell_s"][self.st.scan_rate])

    WOBBLE_MODES = ("off", "focus", "stig_x", "stig_y")

    def wobble_amplitude(self):
        """Focus wobble amplitude (m) and stigmator wobble amplitude (%), scaled with the field like SmartSEM."""
        return min(max(self.field_width() * 0.2, 0.3e-6), 100e-6), 3.0

    def _wobble(self, st):
        """Apply the wobbler to a copy of the state; returns the focus offset (m)."""
        if st.wobble in ("off", False, None):
            return 0.0
        s = math.sin(2 * math.pi * time.time() / (0.7 if getattr(self, "wobble_fast", True) else 1.8))
        fa, sa = self.wobble_amplitude()
        if st.wobble == "stig_x":
            st.stig_x += sa * s
        elif st.wobble == "stig_y":
            st.stig_y += sa * s
        else:
            return fa * s
        return 0.0

    def _wd_offset(self):
        return self._wobble(copy.copy(self.st)) if self.st.wobble == "focus" else 0.0

    # ================================================================ background: run-up, pumping, stage, frames
    def _ticker(self):
        while not self._stop.is_set():
            time.sleep(0.05)
            with self.lock:
                self._tick()

    def _tick(self):
        if self.real_mode:                                   # the state is the microscope's: nothing is simulated
            self._last_tick = time.time()
            return
        now = time.time()
        dt = now - self._last_tick
        self._last_tick = now
        st, ts = self.st, max(self.time_scale, 1e-3)
        if self._pump_t0 is not None and now - self._pump_t0 > self.prof["vacuum"]["pump_s"] * ts:
            st.vacuum, self._pump_t0 = "Vac OK", None
        if st.runup == "Running Up":
            T = self.prof["eht"]["runup_s"] * ts
            f = min((now - self._eht_t0) / T, 1.0)
            st.volts = st.target_volts * f
            if f >= 1.0:
                st.runup = "Beam On"
        elif st.beam_on and st.volts != st.target_volts:
            st.volts = st.target_volts
        if st.stage_target is not None:
            self._move_stage_step(dt / ts)
        if self.drift_enabled:                               # thermal drift; strong just after a stage move
            dr = self.resp.get("drift") or {}
            tau, walk = float(dr.get("settle_tau_s", 30.0)), float(dr.get("random_nm_s", 0.15))
            base = dr.get("steady_nm_s") or [0.0, 0.0]
            for k in (0, 1):
                st.drift_v[k] *= math.exp(-dt / tau)
                st.drift[k] += (st.drift_v[k] + float(base[k]) + self.rng.normal(0, walk)) * dt
        if not st.frozen and st.freeze_pending:
            if now - self._frame_start >= self.frame_time() * ts:
                self._freeze_now()

    def _move_stage_step(self, dt):
        st, sp = self.st, self.prof["stage"]
        lin, ang = sp["speed_mm_s"] * 1e-3 * dt, sp["speed_deg_s"] * dt
        done = True
        for k, v in st.stage_target.items():
            step = ang if k in ("t", "r") else lin
            d = v - st.stage[k]
            if abs(d) <= step:
                st.stage[k] = v
            else:
                st.stage[k] += math.copysign(step, d)
                done = False
        if done:
            st.stage_target = None
            self._stage_error()
            ang_ = self.rng.uniform(0, 2 * math.pi)
            v0 = float((self.resp.get("drift") or {}).get("settle_nm_s", 12.0))
            st.drift_v = [v0 * math.cos(ang_), v0 * math.sin(ang_)]   # nm/s settling drift
            st.drift = [0.0, 0.0]

    def _stage_error(self):
        """Calibration (response.stage): the specimen moves a little less or more than the stage reads (scale), and
        an axis that reverses loses its backlash. Hidden: GetStagePosition reads as asked, the picture shows it."""
        sc = self.resp.get("stage") or {}
        frm, self._stage_from = self._stage_from, None
        if not sc or frm is None or not getattr(self, "stage_error_enabled", True):
            return
        for i, k in enumerate(("x", "y")):
            d = self.st.stage[k] - frm[k]
            if abs(d) < 1e-12:
                continue
            sign = 1 if d > 0 else -1
            # the scale error was measured on short moves (micrometres to ~0.1 mm, within one field); a long move
            # (to another stub, mm) is not 10-30 % off, it ends within a few micrometres of its target
            ds = math.copysign(min(abs(d), float(sc.get("scale_range_m", 1e-4))), d)
            err = (float(sc.get("scale_mean", 1.0)) - 1.0) * ds
            sig = float(sc.get("scale_sigma", 0.0))
            if sig:
                err += self.rng.normal(0, sig) * ds
            if abs(d) > abs(ds):
                err += self.rng.normal(0, float(sc.get("long_move_sigma_m", 2e-6)))
            lo, hi = (sc.get("backlash_nm") or [0.0, 0.0])[:2]
            if self._stage_last[k] and sign != self._stage_last[k] and float(hi) > 0:
                err -= sign * min(abs(d), self.rng.uniform(float(lo), float(hi)) * 1e-9)
            self._stage_last[k] = sign
            self.st.stage_err[i] += err

    def _freeze_now(self):
        st = self.st
        img, truth = self.render_store()
        self.frame, self.frame_truth = img, truth
        st.frozen, st.freeze_pending = True, False

    # ================================================================ rendering
    def render(self, width, height, pixel=None, wd_offset=None, reuse=False):
        with self.lock:
            st = copy.deepcopy(self.st)
            if st.beam_blanked:
                st.blanked = True
            pixel = pixel or self.field_width() / width
            off = self._wobble(st) if wd_offset is None else wd_offset
        img, truth = imaging.render(st, self.col, width, height, pixel, self.rng, wd_offset=off, reuse=reuse)
        self.last_truth = truth
        return img, truth

    def render_store(self):
        self._live_preempt()                                      # an acquisition goes first (never cancelled itself)
        w, h = self.store_wh()
        if w * h > MAX_RENDER:
            raise C.ApiError(C.API_E_GRAB_FAIL, "store resolution above the twin's limit")
        if h <= 1536:
            return self.render(w, h)
        # large stores: strips (the specimen is a function of position, so strips join seamlessly)
        px = self.field_width() / w
        out = np.empty((h, w), np.uint8)
        truth = None
        with self.lock:
            st0 = copy.deepcopy(self.st)
        strip = 1024
        for r0 in range(0, h, strip):
            r1 = min(h, r0 + strip)
            st = copy.deepcopy(st0)
            dy = (h / 2 - (r0 + r1) / 2) * px                # strip centre relative to frame centre, rotated
            phi = -math.radians((st.scanrot_deg if st.scanrot_on else 0.0) + st.stage["r"])
            st.stage["x"] += -math.sin(phi) * dy
            st.stage["y"] += math.cos(phi) * dy
            img, t = imaging.render(st, self.col, w, r1 - r0, px, self.rng)
            out[r0:r1] = img
            truth = truth or t
        return out, truth

    def live_jpeg(self, width=768, quality=80, preview=True):
        """Live view for the twin page: the frozen frame, or a TV-rate scan of the current state.
        With external scan on, SmartSEM does not scan: the page shows what the external scan records."""
        return self.live_jpeg_info(width, quality, preview)[0]

    def live_jpeg_info(self, width=768, quality=80, preview=True):
        """live_jpeg and how the frame was made: {"mode": "full" | "preview" | "computing" | "frozen", "seconds",
        "busy": seconds the computed frame has been computing}."""
        info = {"mode": "full", "seconds": 0.0}
        if self.real_mode and self.real is not None:
            return (self.ext.live_jpeg(width, quality) if self.ext.running else self.real.live_jpeg(width, quality)), info
        if self.hub:                                  # the device is not connected to the microscope: nothing to show
            img = np.full((int(round(width * 0.75)), width), 24, np.uint8)
            cv2.putText(img, "not connected to the microscope", (20, img.shape[0] // 2), cv2.FONT_HERSHEY_SIMPLEX,
                        width / 900.0, 160, 1, cv2.LINE_AA)
            ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])
            return buf.tobytes(), info
        if self.st.ext_scan or (self.ext.backend == "sem" and (self.ext.running or self.ext.frames)):
            return self.ext.live_jpeg(width, quality), info
        w, h = self.store_wh()
        height = int(round(width * h / w))
        with self.lock:
            frozen = self.st.frozen and self.frame is not None
            frame = self.frame
        if frozen:
            img = cv2.resize(frame, (width, height), interpolation=cv2.INTER_AREA)
            info = {"mode": "frozen", "seconds": 0.0}
        elif not preview:
            img, _ = self.render(width, height)
        else:
            img, info = self._live_frame(width, height)
        ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])
        return buf.tobytes(), info

    # ------------------------------------------------------------------ live view of slow scenes
    # As the TEM twin's live view (tem_twin3/engine/multi.py + multiscale/twin_bridge.py): 3-D stubs under tilt at
    # high magnification take seconds per frame, so the live view never waits for one.
    #   - Fast scenes (a frame within LIVE_BUDGET_S) are scanned every frame, as before.
    #   - While the controls change, a preview with fewer pixels (scaled up) is shown, computed once per setting.
    #   - Once the controls have been still for LIVE_SETTLE_S, the frame at the full live resolution is asked for. One
    #     worker thread computes it; the newest request wins: a request for another setting cancels the frame being
    #     computed (scene3d.Cancelled, polled inside the rendering), so a burst of changes computes only the last one.
    #     The preview stays on the screen meanwhile ("computing"); the computed frame then stays until something changes.
    #   - Focus, stigmation and the wobbler do not change what the scan sees, only the probe: as the TEM twin reuses the
    #     exit wave for a focal series, the scan geometry of the computed frame is kept (imaging.geometry_key) and every
    #     focus step is then a full frame at once (only the blur is computed), so the user sees every intermediate state.
    #     A frame being computed is not cancelled by a focus change either: its geometry serves the new focus too.
    #   - An acquisition (Grab, the API, the Workbench) cancels the live frame being computed and is never cancelled
    #     itself, never reuses a kept geometry: always computed at full quality for the present settings.
    LIVE_BUDGET_S = 0.35                     # a preview takes about this long
    LIVE_SETTLE_S = 0.3                      # controls still this long: the full frame is asked for

    def _live_init(self):
        if getattr(self, "_lv", None) is not None:
            return
        self._lv = O_(lock=threading.Condition(), key=None, since=0.0, spp=0.0, prev=None, full=None,
                      job=None, running=None, cancel=threading.Event(), thread=None)

    def _view_key(self, width, height):
        """Everything the image depends on except the slow drift and the shot noise."""
        with self.lock:
            v = {k: val for k, val in vars(self.st).items() if k not in ("drift", "drift_v", "cal", "calls")}
        return repr((width, height, sorted(v.items(), key=lambda kv: kv[0])))

    def _geom_key(self, width, height):
        """The scan geometry of the present view (imaging.geometry_key)."""
        with self.lock:
            st = copy.deepcopy(self.st)
            px = self.field_width() / width
        return imaging.geometry_key(st, width, height, px * float((getattr(st, "cal", None) or {}).get("field_scale", 1.0)))

    def _live_preempt(self):
        """An acquisition: the live frame being computed gives way (it is asked for again afterwards)."""
        lv = getattr(self, "_lv", None)
        if lv is not None:
            with lv.lock:
                if lv.running is not None:
                    lv.cancel.set()

    def _live_frame(self, width, height):
        self._live_init()
        lv = self._lv
        key, now = self._view_key(width, height), time.time()
        wob = self.st.wobble not in ("off", False, None)          # the wobbler changes the image every frame
        with lv.lock:
            if key != lv.key:                                    # another setting: wait until it is still
                lv.key, lv.since = key, now
            if lv.full is not None and lv.full[0] == key and not wob:
                return lv.full[1], {"mode": "full", "seconds": lv.full[2]}
            est = lv.spp * width * height
            if lv.spp == 0.0 and imaging._use_scene3d(self.st):   # a 3-D scene, cost not known yet: preview first
                est = 1e9
            busy = lv.running is not None or lv.job is not None
        if not (est <= self.LIVE_BUDGET_S and not busy):         # slow: is the geometry of this view computed already?
            with self.lock:
                st = copy.deepcopy(self.st)
            if imaging.geometry_cached(st, width, height, self.field_width() / width):
                t0 = time.time()                                 # only the probe changed: a full frame at once
                img, _ = self.render(width, height, reuse=True)
                dt = time.time() - t0
                with lv.lock:
                    if lv.key == key and not wob:
                        lv.full = (key, img, round(dt, 2))
                return img, {"mode": "full", "seconds": round(dt, 2)}
        if est <= self.LIVE_BUDGET_S and not busy:               # a fast scene: scan every frame
            t0 = time.time()
            img, _ = self.render(width, height)
            dt = time.time() - t0
            with lv.lock:
                lv.spp = dt / (width * height)
                if dt > self.LIVE_BUDGET_S and lv.key == key:    # it was slow after all: keep it as the computed frame
                    lv.full = (key, img, round(dt, 2))
            return img, {"mode": "full", "seconds": round(dt, 2)}
        # a slow scene: the preview of this setting (computed once), and the full frame in the background
        with lv.lock:
            prev = lv.prev if lv.prev is not None and lv.prev[0] == key and not wob else None
        if prev is None:
            f = math.sqrt(self.LIVE_BUDGET_S / max(est, 1e-9))
            pw = max(96, min(width, int(width * f) // 8 * 8))
            ph = max(72, int(round(pw * height / width)))
            t0 = time.time()
            small, _ = self.render(pw, ph, pixel=self.field_width() / pw, reuse=True)
            dt = time.time() - t0
            img = cv2.resize(small, (width, height), interpolation=cv2.INTER_LINEAR) if pw != width else small
            with lv.lock:
                lv.prev = (key, img, round(dt, 2))
                if pw * ph > 0 and dt > 0.05:                    # keep the cost estimate current
                    lv.spp = max(lv.spp, dt / (pw * ph))
            prev = lv.prev
        with lv.lock:
            if not wob and time.time() - lv.since >= self.LIVE_SETTLE_S:
                self._live_ask(key, width, height)
            run = lv.running
            computing = run is not None and run[0] == key
            info = {"mode": "computing" if computing else "preview", "seconds": prev[2],
                    "busy": round(time.time() - run[3], 1) if computing else 0.0}
        return prev[1], info

    def _live_ask(self, key, width, height):
        """Ask for the full frame of this setting (lock held): newest wins."""
        lv = self._lv
        if (lv.running is not None and lv.running[0] == key) or (lv.job is not None and lv.job[0] == key):
            return
        lv.job = (key, width, height)
        if lv.running is not None and lv.running[4] != self._geom_key(width, height):
            lv.cancel.set()                                      # a frame of another view: cancel it (not for focus)
        if lv.thread is None or not lv.thread.is_alive():
            lv.thread = threading.Thread(target=self._live_work, daemon=True, name="sem-live")
            lv.thread.start()
        lv.lock.notify_all()

    def _live_work(self):
        lv = self._lv
        scene3d.cancel_check(lv.cancel.is_set)                  # only this thread's renders can be cancelled
        while True:
            with lv.lock:
                while lv.job is None:
                    lv.lock.wait()
                key, width, height = lv.job
                lv.job = None
                lv.cancel.clear()
                lv.running = (key, width, height, time.time(), self._geom_key(width, height))
            try:
                if key != self._view_key(width, height):        # changed while it waited
                    continue
                with self.lock:
                    st = copy.deepcopy(self.st)
                kept = imaging.geometry_cached(st, width, height, self.field_width() / width)
                t0 = time.time()
                img, _ = self.render(width, height, reuse=True)
                dt = time.time() - t0
                with lv.lock:
                    if not kept:                                 # the cost of a whole frame
                        lv.spp = dt / (width * height)
                    if lv.key == key:
                        lv.full = (key, img, round(dt, 2))
            except scene3d.Cancelled:
                pass
            except Exception:                                    # never let the live view kill the worker
                logging.getLogger("sem_twin").exception("live frame failed")
            finally:
                with lv.lock:
                    lv.running = None

    # ================================================================ SmartSEM Remote API
    def _log(self, text):
        self.calls.append((time.strftime("%H:%M:%S"), text))

    def InitialiseRemoting(self, client="local"):
        self.clients.add(client)
        self._log("sem.InitialiseRemoting()  # %s" % client)
        return C.OK

    def ClosingControl(self, client="local"):
        self.clients.discard(client)
        self._log("sem.ClosingControl()  # %s" % client)
        return C.OK

    # ---------------------------------------------------------------- Get
    def Get(self, name, _value=0):
        name = str(name).strip().upper()
        try:
            with self.lock:
                v = self._get_api(name)
            return C.OK, v
        except C.ApiError as ex:
            return ex.code, 0

    def GetValue(self, name):
        code, v = self.Get(name)
        return code, v

    def GetState(self, name):
        code, v = self.Get(name)
        return code, str(v)

    def _get_api(self, n):
        """Get as the calibrated SmartSEM answers (calibration api: aliases, units, state texts, read-only constants)."""
        api = self.api
        alias = (api.get("aliases") or {}).get(n)
        try:
            v = self._get(alias or n)
        except C.ApiError:
            if n == "AP_LINE_TIME" and api.get("line_time"):
                v = self.frame_time() / self.store_wh()[1]
                n = "AP_FRAME_TIME"
            elif n in (api.get("constants") or {}):
                return api["constants"][n]
            else:
                raise
        if isinstance(v, float):
            return v * float((api.get("get_scale") or {}).get(n, 1.0))
        texts = (api.get("state_text") or {}).get(n)
        if texts and str(v) in texts:
            return texts[str(v)]
        return v

    def _from_api_text(self, n, value):
        """A state text of the real SEM ("Idle", "High Vacuum") -> the twin's own one, for Set."""
        texts = (self.api.get("state_text") or {}).get(n)
        if texts and isinstance(value, str):
            back = {str(b).lower(): a for a, b in texts.items()}
            return back.get(value.strip().lower(), value)
        return value

    def _get(self, n):
        st = self.st
        stage = st.stage
        ap = {
            "AP_MAG": lambda: float(st.mag),
            "AP_WD": lambda: float(st.wd),
            "AP_MANUALKV": lambda: float(st.target_volts),
            "AP_ACTUALKV": lambda: float(st.volts),
            "AP_IPROBE": lambda: float(st.current),
            "AP_APERTURESIZE": lambda: self.col.apertures_um[st.aperture] * 1e-6,
            "AP_STIG_X": lambda: float(st.stig_x),
            "AP_STIG_Y": lambda: float(st.stig_y),
            "AP_SCANROTATION": lambda: float(st.scanrot_deg),
            "AP_CHAMBER_PRESSURE": lambda: (2.0e-6 if st.high_vacuum else st.hp_target / 100.0)
                                           if st.vacuum_ok else (1000.0 if st.vacuum == "Vented" else 1.0),
            "AP_HP_TARGET": lambda: float(st.hp_target),
            "AP_CC_PRESSURE": lambda: float(st.cc_level),
            "AP_PIXEL_SIZE": self.pixel_size,
            "AP_WIDTH": self.field_width,
            "AP_BRIGHTNESS": lambda: float(st.brightness),
            "AP_CONTRAST": lambda: float(st.contrast),
            "AP_BEAMSHIFT_X": lambda: float(st.beamshift_x),
            "AP_BEAMSHIFT_Y": lambda: float(st.beamshift_y),
            "AP_APERTURE_ALIGN_X": lambda: float(st.ap_align_x),
            "AP_APERTURE_ALIGN_Y": lambda: float(st.ap_align_y),
            "AP_STIG_ALIGN_X": lambda: float(st.stig_align_x),
            "AP_STIG_ALIGN_Y": lambda: float(st.stig_align_y),
            "AP_STAGE_AT_X": lambda: stage["x"], "AP_STAGE_AT_Y": lambda: stage["y"],
            "AP_STAGE_AT_Z": lambda: stage["z"], "AP_STAGE_AT_T": lambda: stage["t"],
            "AP_STAGE_AT_R": lambda: stage["r"], "AP_STAGE_AT_M": lambda: stage["m"],
            "AP_FRAME_TIME": self.frame_time,
            "AP_PIXEL_DWELL": lambda: st.dwell,
            "AP_PROBE_SIZE": lambda: self.col.probe_size(st.volts or st.target_volts, st.current, st.aperture, st.wd),
        }
        if n.startswith("AP_TWIN_") and hasattr(self.col, "state_probe"):    # emtwin column (twin only)
            p = self.col.state_probe(st)
            twin = {"AP_TWIN_CONDENSER": p["condenser"], "AP_TWIN_ALPHA": p["alpha"], "AP_TWIN_CS": p["Cs"],
                    "AP_TWIN_CC": p["Cc"], "AP_TWIN_SOURCE_IMAGE": p["d_source_m"]}
            if n in twin:
                return float(twin[n])
        if n in ap:
            return float(ap[n]())
        dp = {
            "DP_RUNUPSTATE": lambda: st.runup,
            "DP_VACUUM": lambda: st.vacuum,
            "DP_VAC_MODE": lambda: "High vacuum" if st.high_vacuum else "Variable pressure",
            "DP_VP_SYSTEM": lambda: "Yes" if self.prof["vacuum"].get("vp_system") else "No",
            "DP_CAPCC_FITTED": lambda: "No",
            "DP_CC_STATUS": lambda: "On" if st.cc_in else "Off",
            "DP_HIGH_CURRENT": lambda: "On" if st.high_current else "Off",
            "DP_APERTURE": lambda: str(st.aperture),
            "DP_IMAGE_STORE": lambda: self.prof["store_resolutions"][st.store],
            "DP_FREEZE_ON": lambda: ["Command", "End Line", "End Frame"][st.freeze_on],
            "DP_FROZEN": lambda: "Frozen" if st.frozen else "Live",
            "DP_SCANRATE": lambda: str(st.scan_rate),
            "DP_SCAN_ROT": lambda: "On" if st.scanrot_on else "Off",
            "DP_BEAM_BLANKING": lambda: "On" if st.blanked else "Off",
            "DP_BEAM_BLANKED": lambda: "Yes" if st.beam_blanked else "No",
            "DP_COLUMN_CHAMBER_VALVE": lambda: "Open" if getattr(st, "gun_valve_open", True) else "Closed",
            "DP_EXT_SCAN_CONTROL": lambda: "On" if st.ext_scan else "Off",
            "DP_EXT_SCAN_SELECT": lambda: st.ext_select,
            "DP_AUTO_FUNCTION": lambda: st.auto_fn,
            "DP_AUTO_FN_STATUS": lambda: "Busy" if st.auto_fn != "Off" else "Idle",
            "DP_STAGE_IS": lambda: "Busy" if st.stage_target is not None else "Idle",
            "DP_DETECTOR_TYPE": lambda: st.detector,
            "DP_ABSD_SEGMENT": lambda: st.absd_segment,
            "DP_DETECTOR_CHANNEL": lambda: "A",
            "DP_TWIN_COLUMN_MODEL": lambda: getattr(self.col, "model", "first-order"),
        }
        if n in dp:
            return dp[n]()
        raise C.ApiError(C.API_E_GET_TRANSLATE_FAIL)

    def GetLimits(self, name):
        name = str(name).strip().upper()
        p, st = self.prof, self.st
        api = self.api
        if name == "AP_MAG" and api.get("mag_limits_vs_wd"):
            rows = api["mag_limits_vs_wd"]
            wd = st.wd
            lo = calibration.interp(wd, [r[0] for r in rows], [r[1] for r in rows])
            hi = calibration.interp(wd, [r[0] for r in rows], [r[2] for r in rows])
            return C.OK, float(lo), float(hi)
        if name in (api.get("limits") or {}):
            lo, hi = api["limits"][name]
            return C.OK, float(lo), float(hi)
        lim = {
            "AP_MAG": (p["magnification"]["min"], p["magnification"]["max"]),
            "AP_WD": (p["objective"]["wd_min_mm"] * 1e-3, p["objective"]["wd_max_mm"] * 1e-3),
            "AP_MANUALKV": (p["eht"]["min_kv"] * 1e3, p["eht"]["max_kv"] * 1e3),
            "AP_IPROBE": self.col.current_range(st.aperture, st.high_current, st.target_volts),
            "AP_STIG_X": (-100.0, 100.0), "AP_STIG_Y": (-100.0, 100.0),
            "AP_SCANROTATION": (0.0, 360.0),
            "AP_BRIGHTNESS": (0.0, 100.0), "AP_CONTRAST": (0.0, 100.0),
            "AP_BEAMSHIFT_X": (-100.0, 100.0), "AP_BEAMSHIFT_Y": (-100.0, 100.0),
            "AP_APERTURE_ALIGN_X": (-100.0, 100.0), "AP_APERTURE_ALIGN_Y": (-100.0, 100.0),
            "AP_STIG_ALIGN_X": (-100.0, 100.0), "AP_STIG_ALIGN_Y": (-100.0, 100.0),
            "AP_HP_TARGET": (5.0, 500.0), "AP_CC_PRESSURE": (0.0, 100.0),
        }
        if hasattr(self.col, "state_probe"):
            from .emtwin_column import COND_RANGE
            lim["AP_TWIN_CONDENSER"] = COND_RANGE
        if name not in lim:
            return C.API_E_GET_TRANSLATE_FAIL, 0.0, 0.0
        lo, hi = lim[name]
        return C.OK, float(lo), float(hi)

    # ---------------------------------------------------------------- Set
    def Set(self, name, value):
        name = str(name).strip().upper()
        try:
            with self.lock:
                self._set(name, self._from_api_text(name, value))
            self._log('sem.Set("%s", %r)' % (name, value))
            return C.OK, value
        except C.ApiError as ex:
            self._log('sem.Set("%s", %r)  -> %d %s' % (name, value, ex.code, ex))
            return ex.code, value

    SetValue = Set
    SetState = Set

    def _num(self, name, value):
        try:
            v = float(value)
        except (TypeError, ValueError):
            raise C.ApiError(C.API_E_SET_FLOAT_FAIL)
        code, lo, hi = self.GetLimits(name)
        if code == C.OK:
            if v < lo - 1e-12 * max(1, abs(lo)):
                raise C.ApiError(C.API_E_SET_FLOAT_LIMIT_LOW)
            if v > hi + 1e-12 * max(1, abs(hi)):
                raise C.ApiError(C.API_E_SET_FLOAT_LIMIT_HIGH)
        return v

    def _index(self, value, labels=None, n=None):
        if labels and isinstance(value, str) and not value.strip().lstrip("-").isdigit():
            low = [l.lower() for l in labels]
            if value.strip().lower() in low:
                return low.index(value.strip().lower())
            raise C.ApiError(C.API_E_SET_BAD_VALUE)
        try:
            i = int(float(value))
        except (TypeError, ValueError):
            raise C.ApiError(C.API_E_SET_BAD_VALUE)
        if i < 0 or (n is not None and i >= n):
            raise C.ApiError(C.API_E_SET_BAD_VALUE)
        return i

    def _set(self, n, value):
        st = self.st
        if n in C.AP and C.AP[n][1] or n in C.DP and C.DP[n][1]:
            raise C.ApiError(C.API_E_SET_BAD_PARAMETER)
        if n == "AP_MAG":
            st.mag = self._num(n, value)
        elif n == "AP_WD":
            st.wd = self._num(n, value)
        elif n == "AP_MANUALKV":
            st.target_volts = self._num(n, value)
            self._refresh_hidden()
            if self.col.table:                               # calibrated: the current follows EHT and aperture
                lo, hi = self.col.current_range(st.aperture, st.high_current, st.target_volts)
                st.current = min(max(st.current, lo), hi)
            self._column_follow()
        elif n == "AP_IPROBE":
            v = float(value)
            lo, hi = self.col.current_range(st.aperture, st.high_current, st.target_volts)
            if v <= 0:
                raise C.ApiError(C.API_E_SET_FLOAT_LIMIT_LOW)
            if v > self.col.i_max_total * 1.0001:
                raise C.ApiError(C.API_E_SET_FLOAT_LIMIT_HIGH)
            st.current = min(max(v, lo), hi)                 # limited by the aperture, read back AP_IPROBE
            st.condenser = None                              # emtwin column: the condenser follows the current
        elif n == "AP_TWIN_CONDENSER":                       # twin only (emtwin column): condenser excitation
            if not hasattr(self.col, "state_probe"):
                raise C.ApiError(C.API_E_SET_TRANSLATE_FAIL)
            st.condenser = self._num(n, value)
            st.current = self.col.state_probe(st)["current_A"]
        elif n in ("AP_STIG_X", "AP_STIG_Y"):
            setattr(st, n[3:].lower(), self._num(n, value))
        elif n == "AP_SCANROTATION":
            st.scanrot_deg = self._num(n, value)
        elif n == "AP_BRIGHTNESS":
            st.brightness = self._num(n, value)
        elif n == "AP_CONTRAST":
            st.contrast = self._num(n, value)
        elif n in ("AP_BEAMSHIFT_X", "AP_BEAMSHIFT_Y"):
            setattr(st, "beamshift_" + n[-1].lower(), self._num(n, value))
        elif n in ("AP_APERTURE_ALIGN_X", "AP_APERTURE_ALIGN_Y"):
            v = self._num(n, value)
            cur = st.ap_align.setdefault(st.aperture, [0.0, 0.0])
            cur[0 if n.endswith("X") else 1] = v
        elif n in ("AP_STIG_ALIGN_X", "AP_STIG_ALIGN_Y"):
            setattr(st, "stig_align_" + n[-1].lower(), self._num(n, value))
        elif n == "AP_HP_TARGET":
            st.hp_target = self._num(n, value)
        elif n == "AP_CC_PRESSURE":
            st.cc_level = self._num(n, value)
        elif n == "DP_APERTURE":
            st.aperture = self._index(value, n=len(self.col.apertures_um))
            self._refresh_hidden()
            lo, hi = self.col.current_range(st.aperture, st.high_current, st.target_volts)
            st.current = min(max(st.current, lo), hi)
            self._column_follow()
        elif n == "DP_HIGH_CURRENT":
            st.high_current = bool(self._index(value, ["Off", "On"], 2))
            lo, hi = self.col.current_range(st.aperture, st.high_current, st.target_volts)
            st.current = min(max(st.current, lo), hi)
            self._column_follow()
        elif n == "DP_IMAGE_STORE":
            st.store = self._index(value, self.prof["store_resolutions"], len(self.prof["store_resolutions"]))
        elif n == "DP_FREEZE_ON":
            st.freeze_on = self._index(value, ["Command", "End Line", "End Frame"], 3)
        elif n == "DP_SCAN_ROT":
            st.scanrot_on = bool(self._index(value, ["Off", "On"], 2))
        elif n == "DP_BEAM_BLANKING":
            st.blanked = bool(self._index(value, ["Off", "On"], 2))
        elif n == "DP_COLUMN_CHAMBER_VALVE":                 # the gun valve: the beam reaches the specimen only when open
            want = bool(self._index(value, ["Closed", "Open"], 2))
            if want and not st.vacuum_ok:
                raise C.ApiError(C.API_E_SET_BAD_VALUE, "the column chamber valve opens only with Vac OK")
            st.gun_valve_open = want
        elif n == "DP_BEAM_BLANKED":
            st.beam_blanked = bool(self._index(value, ["No", "Yes"], 2))
        elif n == "DP_EXT_SCAN_CONTROL":
            st.ext_scan = bool(self._index(value, ["Off", "On"], 2))
        elif n == "DP_EXT_SCAN_SELECT":
            st.ext_select = "Ext %d" % self._index(value, ["Ext 0", "Ext 1", "Ext 2", "Ext 3"], 4)
        elif n == "DP_TWIN_COLUMN_MODEL":                    # twin only: switch the column model while running
            model = ["emtwin", "first-order"][self._index(value, ["emtwin", "first-order"], 2)]
            col = self._columns.get(model)
            if col is None:
                col = make_column(self.prof, model)
                if getattr(col, "model", "first-order") != model:
                    raise C.ApiError(C.API_E_SET_BAD_VALUE, "emtwin column not available (see the twin's log)")
                self._columns[model] = col
            self.col = col
            st.condenser = None
            if hasattr(col, "bind"):
                col.bind(st)
            else:
                lo, hi = col.current_range(st.aperture, st.high_current, st.target_volts)
                st.current = hi if col.table else min(max(st.current, lo), hi)
        elif n == "DP_DETECTOR_TYPE":
            dets = self.prof["detectors"]
            st.detector = dets[self._index(value, dets, len(dets))]
        elif n == "DP_ABSD_SEGMENT":                         # twin name (not confirmed on SmartSEM): aBSD segment(s)
            v = str(value).upper().replace(" ", "")
            if v not in ("A", "B", "C", "D", "A+B+C+D"):
                raise C.ApiError(C.API_E_SET_BAD_VALUE)
            st.absd_segment = v
        elif n in C.AP or n in C.DP:
            raise C.ApiError(C.API_E_SET_BAD_PARAMETER)
        else:
            raise C.ApiError(C.API_E_SET_TRANSLATE_FAIL)

    def _column_follow(self):
        """emtwin column with the condenser set directly: the current follows high tension, aperture and HC."""
        st = self.st
        if hasattr(self.col, "state_probe") and st.condenser is not None:
            st.current = self.col.state_probe(st)["current_A"]
        elif hasattr(self.col, "state_probe"):
            lo, hi = self.col.current_range(st.aperture, st.high_current, st.target_volts)
            st.current = min(max(st.current, lo), hi)

    # ---------------------------------------------------------------- Execute
    def Execute(self, cmd):
        cmd = str(cmd).strip().upper()
        try:
            with self.lock:
                self._execute(cmd)
            self._log('sem.Execute("%s")' % cmd)
            return C.OK
        except C.ApiError as ex:
            self._log('sem.Execute("%s")  -> %d %s' % (cmd, ex.code, ex))
            return ex.code

    def _execute(self, c):
        st = self.st
        if c.startswith("CMD_SCANRATE") and c[12:].isdigit():
            i = int(c[12:])
            if i >= len(self.prof["scan_rate_dwell_s"]):
                raise C.ApiError(C.API_E_EXEC_TRANSLATE_FAIL)
            st.scan_rate = i
            self._update_dwell()
        elif c == "CMD_BEAM_ON":
            if not st.vacuum_ok:
                raise C.ApiError(C.API_E_EXEC_CMD_FAIL, "EHT needs vacuum (DP_VACUUM = Vac OK)")
            if st.runup == "EHT Off":
                st.runup, self._eht_t0 = "Running Up", time.time()
        elif c == "CMD_EHT_OFF":
            st.runup, st.volts = "EHT Off", 0.0
        elif c == "CMD_UNFREEZE_ALL":
            st.frozen, st.freeze_pending = False, False
            st.beam_blanked = False                      # seen on the microscope: unfreezing opens the slow blanker
            self._frame_start = time.time()
        elif c == "CMD_FREEZE_ALL":
            if st.freeze_on == 0:
                self._freeze_now()
            else:
                st.freeze_pending = True
        elif c in ("CMD_AUTO_FOCUS_FINE", "CMD_AUTO_FOCUS_COARSE", "CMD_AUTO_STIG", "CMD_FOCUS_STIG"):
            if st.auto_fn != "Off":
                raise C.ApiError(C.API_E_EXEC_CMD_FAIL, "an auto function is running")
            st.auto_fn = {"CMD_AUTO_STIG": "Stig", "CMD_FOCUS_STIG": "Focus+Stig"}.get(c, "Focus")
            self._auto_abort = False
            self._auto_thread = threading.Thread(target=self._auto, args=(c,), daemon=True)
            self._auto_thread.start()
        elif c == "CMD_ABORT_AUTO":
            self._auto_abort = True
        elif c == "CMD_GOTO_HV":
            st.high_vacuum = True
        elif c == "CMD_GOTO_VP":
            if not self.prof["vacuum"].get("vp_system"):
                raise C.ApiError(C.API_E_EXEC_CMD_FAIL, "no variable-pressure system")
            st.high_vacuum = False
        elif c in ("CMD_CC_IN", "CMD_CC_OUT"):
            raise C.ApiError(C.API_E_EXEC_CMD_FAIL, "no charge compensation fitted")
        elif c == "CMD_MODE_NORMAL":
            pass
        elif c == "CMD_VENT":
            st.runup, st.volts, st.vacuum, self._pump_t0 = "EHT Off", 0.0, "Vented", None
            st.gun_valve_open = False                        # the column chamber valve closes before venting
        elif c == "CMD_PUMP":
            if st.vacuum == "Vented":
                st.vacuum, self._pump_t0 = "Pumping", time.time()
        elif c == "CMD_STAGE_ABORT":
            st.stage_target = None
        else:
            raise C.ApiError(C.API_E_EXEC_TRANSLATE_FAIL)

    # ---------------------------------------------------------------- stage
    def GetStagePosition(self):
        with self.lock:
            s = self.st.stage
            return C.OK, s["x"], s["y"], s["z"], s["t"], s["r"], s["m"]

    def MoveStage(self, x, y, z, t, r, m=0.0):
        sp = self.prof["stage"]
        tgt = {"x": float(x), "y": float(y), "z": float(z), "t": float(t), "r": float(r) % 360.0, "m": float(m)}
        for k, (lo, hi) in (("x", sp["x_mm"]), ("y", sp["y_mm"]), ("z", sp["z_mm"]), ("m", sp["m_mm"])):
            if not lo * 1e-3 - 1e-9 <= tgt[k] <= hi * 1e-3 + 1e-9:
                self._log("MoveStage: %s = %.4f mm outside %s mm" % (k, tgt[k] * 1e3, [lo, hi]))
                return C.API_E_SET_FLOAT_LIMIT_HIGH if tgt[k] > hi * 1e-3 else C.API_E_SET_FLOAT_LIMIT_LOW
        lo, hi = sp["t_deg"]
        if not lo <= tgt["t"] <= hi:
            return C.API_E_SET_FLOAT_LIMIT_HIGH if tgt["t"] > hi else C.API_E_SET_FLOAT_LIMIT_LOW
        with self.lock:
            # the specimen must not touch the pole piece: WD of the specimen surface >= 0.5 mm
            if self.st.profile_z_top - tgt["z"] < 0.5e-3:
                self._log("MoveStage refused: Z %.3f mm too close to the pole piece" % (tgt["z"] * 1e3))
                return C.API_E_SET_STATE_FAIL
            self.st.stage_target = tgt
            self._stage_from = dict(self.st.stage)
        self._log("sem.MoveStage(%.6f, %.6f, %.6f, %.2f, %.2f, %.6f)" % (x, y, z, t, r, m))
        return C.OK

    # ---------------------------------------------------------------- Grab
    def Grab(self, x, y, width, height, reduction, filename):
        """Save the image to `filename` (format from the extension: .tif .png .bmp .jpg).

        Twin convention (CHECK on your SmartSEM): x, y, width, height are in 1024 x 768 display coordinates and are
        scaled to the store resolution, so Grab(0, 0, 1024, 768, 0, f) saves the full frame at any store resolution
        (this is how SBEMimage uses it).  reduction n > 0 saves at 1 / 2**n size."""
        try:
            with self.lock:
                frozen = self.st.frozen and self.frame is not None
                img = self.frame if frozen else None
            if img is None:
                img, truth = self.render_store()
                self.frame_truth = truth
            H, W = img.shape
            sx, sy = W / 1024.0, H / 768.0
            if self.api.get("grab_region") == "store":           # calibrated: the region is in store pixels
                sx = sy = 1.0
            x0, y0 = int(round(x * sx)), int(round(y * sy))
            x1 = W if not width else min(W, int(round((x + width) * sx)))
            y1 = H if not height else min(H, int(round((y + height) * sy)))
            img = img[y0:y1, x0:x1]
            if reduction and int(reduction) > 0:
                f = 2 ** int(reduction)
                img = cv2.resize(img, (max(1, img.shape[1] // f), max(1, img.shape[0] // f)),
                                 interpolation=cv2.INTER_AREA)
            path = str(filename)
            if not os.path.isabs(path):                       # relative: in the twin folder
                path = str(ROOT / path)
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
            ok = cv2.imwrite(path, img)
            self._log('sem.Grab(%s, %s, %s, %s, %s, r"%s")  # %d x %d' % (x, y, width, height, reduction, path,
                                                                            img.shape[1], img.shape[0]))
            return C.OK if ok else C.API_E_GRAB_FAIL
        except Exception as ex:
            self._log("Grab failed: %s" % ex)
            return C.API_E_GRAB_FAIL

    # ================================================================ auto functions (image based, like the microscope)
    def _auto(self, cmd):
        try:
            if cmd in ("CMD_AUTO_FOCUS_FINE", "CMD_AUTO_FOCUS_COARSE", "CMD_FOCUS_STIG"):
                self._autofocus(coarse=cmd == "CMD_AUTO_FOCUS_COARSE")
            if cmd in ("CMD_AUTO_STIG", "CMD_FOCUS_STIG"):
                for _ in range(2):
                    self._autostig()
                    self._autofocus(coarse=False, narrow=True)
        except Exception as ex:
            log.warning("auto function %s: %s", cmd, ex)
            self._log("%s failed: %s" % (cmd, ex))
        finally:
            with self.lock:
                self.st.auto_fn = "Off"

    def _sharpness(self, **override):
        """Focus measure of a 256 x 192 scan of the current field (smoothed Laplacian energy, robust to noise)."""
        with self.lock:
            if not (self.st.beam_on and self.st.vacuum_ok) or self.st.blanked or not self.st.gun_valve_open:
                raise RuntimeError("no beam")
            saved = {k: getattr(self.st, k) for k in override}
            for k, v in override.items():
                setattr(self.st, k, v)
            try:
                st = copy.deepcopy(self.st)
            finally:
                for k, v in saved.items():
                    setattr(self.st, k, v)
            px = self.field_width() / 768                     # the central half of the field, finer pixels
        img, _ = imaging.render(st, self.col, 384, 288, px, self.rng)
        time.sleep(384 * 288 * st.dwell * self.time_scale)
        # isotropic measure: the weakest of four directional gradient energies.  A plain sharpness measure peaks at
        # the line foci of an astigmatic probe (sharp in one direction only); this one peaks at the circle of least
        # confusion, where stigmation has to be done
        f = cv2.GaussianBlur(img.astype(np.float32), (0, 0), 1.0)
        e = [((f[:, 1:] - f[:, :-1]) ** 2).mean(), ((f[1:, :] - f[:-1, :]) ** 2).mean(),
             ((f[1:, 1:] - f[:-1, :-1]) ** 2).mean() / 2, ((f[1:, :-1] - f[:-1, 1:]) ** 2).mean() / 2]
        return float(min(e))

    def _scan_param(self, name, centre, half, n=9, lo=None, hi=None):
        best, vals = centre, []
        for k in range(n):
            if self._auto_abort:
                raise RuntimeError("aborted")
            v = centre - half + 2 * half * k / (n - 1)
            if lo is not None:
                v = min(max(v, lo), hi)
            vals.append((v, self._sharpness(**{name: v})))
        vs = np.array(vals)
        i = int(np.argmax(vs[:, 1]))
        contrast = (vs[:, 1].max() - vs[:, 1].min()) / max(vs[:, 1].mean(), 1e-9)
        if contrast < 0.05:                              # nothing to focus on (flat specimen, too noisy)
            return None
        if 0 < i < n - 1:                                # parabola through the best three points
            (x0, y0), (x1, y1), (x2, y2) = vs[i - 1], vs[i], vs[i + 1]
            den = (y0 - 2 * y1 + y2)
            if den < 0:
                best = x1 + 0.5 * (x2 - x1) * (y0 - y2) / den
                return float(min(max(best, x0), x2))
        return float(vs[i, 0])

    def _autofocus(self, coarse=False, narrow=False):
        with self.lock:
            a = self.col.alpha(self.st.aperture, self.st.wd)
            px = self.field_width() / 768
            wd0 = self.st.wd
        half = min(max(12 * px / a, 0.3e-6), 3e-3)
        if coarse:
            half *= 10
        if narrow:
            half /= 3
        wd = wd0
        for shrink in (1.0, 0.25, 0.08):
            r = self._scan_param("wd", wd, half * shrink, lo=0.0, hi=self.prof["objective"]["wd_max_mm"] * 1e-3)
            if r is None:
                self._log("Auto focus: no structure in the field - focus unchanged")
                with self.lock:
                    self.st.wd = wd0
                return False
            wd = r
            with self.lock:
                self.st.wd = wd
        self._log("Auto focus: WD %.4f mm" % (wd * 1e3))
        return True

    def _autostig(self):
        for name, half in (("stig_x", 8.0), ("stig_y", 8.0), ("stig_x", 2.5), ("stig_y", 2.5),
                           ("stig_x", 0.8), ("stig_y", 0.8)):
            with self.lock:
                c = getattr(self.st, name)
            r = self._scan_param(name, c, half, lo=-100.0, hi=100.0)
            if r is None:
                self._log("Auto stig: no structure in the field")
                return False
            with self.lock:
                setattr(self.st, name, r)
        self._log("Auto stig: X %.2f %%, Y %.2f %%" % (self.st.stig_x, self.st.stig_y))
        return True

    # ================================================================ twin-only
    def true_wd(self):
        """Working distance of the specimen surface under the centre third of the field (m), computed now."""
        from . import specimen
        with self.lock:
            st = copy.deepcopy(self.st)
            fw = self.field_width()
        x, y, v = imaging.scan_grid(st, 32, 24, fw / 3 / 32)
        hgt, _ = specimen.evaluate(x, y, fw / 96 * 1e9, st.specimen_seed)
        return st.profile_z_top - st.stage["z"] - float(np.median(hgt)) * 1e-9

    def TwinTruth(self):
        """Hidden misalignments and the physics of the last image (not on the microscope)."""
        if self.real_mode:
            return {"real": True}
        true_wd = self.true_wd()
        with self.lock:
            st = self.st
            t = {k: v for k, v in (self.last_truth or {}).items() if not k.startswith("_")}
            t.update(true_wd_m=true_wd, defocus_m=st.wd - true_wd)
            t.update(hidden_stig=[st.hidden["stig_x"], st.hidden["stig_y"]],
                     stig_to_set=[-st.hidden["stig_x"], -st.hidden["stig_y"]],
                     hidden_aperture=[st.hidden["ap_x"], st.hidden["ap_y"]],
                     aperture_align_to_set=[-st.hidden["ap_x"], -st.hidden["ap_y"]],
                     residual_stig=[st.hidden["stig_x"] + st.stig_x, st.hidden["stig_y"] + st.stig_y],
                     residual_aperture=[st.hidden["ap_x"] + st.ap_align_x, st.hidden["ap_y"] + st.ap_align_y],
                     hidden_stig_centring=[st.hidden["sa_x"], st.hidden["sa_y"]],
                     residual_stig_centring=[st.hidden["sa_x"] + st.stig_align_x, st.hidden["sa_y"] + st.stig_align_y],
                     depth_of_field_m=self.pixel_size() / max(self.col.alpha(st.aperture, st.wd), 1e-6),
                     drift_nm=list(st.drift), specimen_seed=st.specimen_seed, stage_err_m=list(st.stage_err),
                     bsd_gain=list(st.hidden.get("bsd_gain", [1.0] * 4)), bsd_offset=list(st.hidden.get("bsd_offset", [0.0] * 4)),
                     stub=__import__("sem_twin.specimen", fromlist=["stub_at"]).stub_at(st.stage["x"] * 1e3,
                                                                                       st.stage["y"] * 1e3))
        return t

    def TwinLastTruth(self, fields=None):
        """Truth of the last grabbed (or frozen) image, with its per-pixel maps (twin only): scalars, and the arrays
        material, height_nm, wd_true_m (true WD of every pixel), clean (mean detected electrons per pixel, before
        noise), and on 3-D scenes world_nm and normal, as base64 of a compressed .npz (key "npz_b64")."""
        import base64
        import io
        if self.real_mode:
            return {"real": True}
        with self.lock:
            t = self.frame_truth or self.last_truth or {}
            out = {k: v for k, v in t.items() if not k.startswith("_")}
            arrs = {k[1:]: v for k, v in t.items() if k.startswith("_") and isinstance(v, np.ndarray)}
        if fields:
            arrs = {k: v for k, v in arrs.items() if k in fields}
        buf = io.BytesIO()
        np.savez_compressed(buf, **arrs)
        out["npz_b64"] = base64.b64encode(buf.getvalue()).decode()
        out["arrays"] = sorted(arrs)
        from . import specimen as _spec
        out["materials"] = [_spec.MATERIALS[i][0] for i in range(len(_spec.MATERIALS))]   # names of the material codes
        out.setdefault("wd_reported_m", float(self.st.wd))
        out["wd_offset_m"] = 0.0                     # the twin's AP_WD is where the probe is focused
        return out

    def TwinProbe(self, defocus_m=(0.0,)):
        """Probe d50 (m) of the present state at the given defocus values (m), with the hidden astigmatism and the
        aperture as they are (twin only): the scorer's measure of whether a pixel was in focus."""
        if self.real_mode:
            return {"real": True}
        with self.lock:
            st = copy.deepcopy(self.st)
        d = []
        for dz in defocus_m:
            su, sv = self.col.psf(st, float(dz))[:2]
            d.append(2.0 * math.sqrt(2.0 * math.log(2.0) * su * sv))
        return {"defocus_m": [float(x) for x in defocus_m], "d50_m": d}

    def TwinColumn(self, settings=None):
        """The probe-forming column (twin only, not on the microscope).

        Without settings: the column model, the condenser excitation and the probe of the present state (convergence
        semi-angle, source image, current, Cs, Cc, d50 probe size), with the parts of the probe size.
        With settings {"kv", "aperture", "high_current", "condenser" or "current_A", "wd_mm", "defocus_nm",
        "astig_nm"}: the same numbers for those settings, computed without changing the twin (missing keys: the
        present state). Needs the emtwin column model (DP_TWIN_COLUMN_MODEL = emtwin)."""
        if self.real_mode:
            return {"real": True}
        col = self.col
        if not hasattr(col, "state_probe"):
            return {"model": getattr(col, "model", "first-order"),
                    "error": "the column model is first-order; set column_model: emtwin in twin_settings.yaml"}
        with self.lock:
            st = copy.deepcopy(self.st)
        s = dict(settings or {})
        kv = float(s.get("kv", (st.volts or st.target_volts) / 1e3))
        ap = int(s.get("aperture", st.aperture))
        hc = bool(s.get("high_current", st.high_current))
        wd = float(s["wd_mm"]) * 1e-3 if "wd_mm" in s else st.wd
        if "condenser" in s:
            cond = float(s["condenser"])
        elif "current_A" in s:
            cond = col._cond_for(round(kv, 3), ap, hc, float("%.4g" % float(s["current_A"])))
        elif settings and any(k in s for k in ("kv", "aperture", "high_current")):
            cond = col._cond_for(round(kv, 3), ap, hc, float("%.4g" % st.current))
        else:
            cond = col.condenser(st)
        p = col.probe(kv, cond, ap, hc, wd)
        from .emtwin_column import probe_diameters
        dz = float(s.get("defocus_nm", 0.0)) * 1e-9
        astig = [float(a) * 1e-9 for a in s.get("astig_nm", (0.0, 0.0))]
        d = probe_diameters(p, dz, astig)
        lo, hi = col.current_range(ap, hc, kv * 1e3)
        return {"model": col.model, "kv": kv, "aperture": ap, "aperture_um": p["aperture_um"], "high_current": hc,
                "wd_mm": wd * 1e3, "condenser": p["condenser"], "condenser_follows_current": st.condenser is None
                and not settings, "alpha_mrad": p["alpha"] * 1e3, "source_image_nm": p["d_source_m"] * 1e9,
                "current_A": p["current_A"], "current_range_A": [lo, hi], "cs_mm": p["Cs"] * 1e3,
                "cc_mm": p["Cc"] * 1e3, "energy_spread_eV": p["energy_spread_eV"], "wavelength_pm": p["wavelength"] * 1e12,
                "defocus_nm": dz * 1e9, "astig_nm": [a * 1e9 for a in astig],
                "d50_nm": d["d50_m"] * col.probe_scale * 1e9, "d59_nm": d["d59_m"] * col.probe_scale * 1e9,
                "depth_of_field_um_per_nm_pixel": 1e-3 / max(p["alpha"], 1e-9)}

    def TwinAcquire(self, width=512):
        """The current view as a JPEG (base64) and its numbers, for the workbench and MCP (twin only)."""
        import base64
        w, h = self.store_wh()
        height = int(round(width * h / w))
        img, truth = self.render(width, height)
        ok, buf = cv2.imencode(".png", img)
        return {"png_b64": base64.b64encode(buf.tobytes()).decode(), "width": width, "height": height,
                "pixel_size_m": self.field_width() / width}

    # ---------------------------------------------------------------- external scan (the NI card of the twin)
    def TwinDaqScan(self, volts_b64, rate, inputs=None):
        """One external-scan frame: analog outputs follow the voltages (float32, shape (2, N): y, x; base64),
        the analog inputs are sampled on the same clock. Returns the samples (float32, (inputs, N), base64)."""
        import base64
        volts = np.frombuffer(base64.b64decode(volts_b64), dtype=np.float32).reshape(2, -1)
        inputs = list(inputs) if inputs else ["ai0", "ai1"]
        data = self.ext.scan(volts, rate, inputs).astype(np.float32)
        self._log("daq: %d samples at %.0f kS/s -> %s" % (volts.shape[1], rate / 1e3, ", ".join(inputs)))
        return {"data_b64": base64.b64encode(data.tobytes()).decode(), "shape": list(data.shape), "inputs": inputs}

    def TwinDaqBlanker(self, blanked):
        """Fast blanker line (PFI14): True = HIGH = beam blanked."""
        self.ext.set_fast_blanker(blanked)
        return C.OK

    def TwinDaqPark(self, y_volt, x_volt):
        """Leave the analog outputs at these voltages (beam parked)."""
        self.ext.park(y_volt, x_volt)
        return C.OK

    def TwinExtScan(self, action, params=None):
        """The scan generator inside the twin: action "start", "stop" or "set" (params: nx, ny, dwell_s,
        samples_per_pixel, discard_samples, flyback_nx, fov_fraction). Returns its status.
        action "backend" with {"backend": "twin"} or {"backend": "sem", "confirm": "real microscope"} chooses
        between the simulated microscope and the REAL one (NI card Dev1 + SmartSEM on this PC)."""
        error = None
        params = dict(params) if params else None
        if params and "view" in params:                      # which image the page shows: "both", "InLens", "SE2"
            error = self.ext.set_view(params.pop("view"))
        if action == "backend":
            error = self.ext.set_backend((params or {}).get("backend"), (params or {}).get("confirm"))
        elif params and error is None:
            error = self.ext.set_params(params)
        saved = None
        if error is None and action == "start":
            self.ext.start()
        elif action == "stop":
            self.ext.stop()
        elif action == "internal":                           # an internal detector was chosen: SmartSEM scans, live
            error = self.ext.to_internal()
        elif action in ("pause", "resume"):                  # freeze / unfreeze the external scan
            self.ext.pause(action == "pause")
        elif action == "save":                               # the last external images, into images/
            saved = self.ext.save(ROOT / "images")
        elif action not in ("set", "start", "status", "backend", "view", "internal"):
            error = "unknown action %r" % (action,)
        with self.lock:
            status = self.ext.status()
        status["refused"] = error
        if saved is not None:
            status["saved"] = saved
        return status

    def TwinWobble(self, on=None, fast=None, box=None):
        """The focus wobbler, as SmartSEM's Aperture panel has it: on = True / False, fast = True / False.
        Switching it on also switches the external scan's scan box on (only that part of the picture is scanned, so
        it refreshes quickly; the rest keeps the last full frame), switching it off switches the box off; box = True /
        False sets the box by itself. On the real microscope this is SmartSEM's own wobbler (DP_WOBBLE and
        DP_WOBBLE_SPEED; its amplitude can only be set in SmartSEM). Returns {"on", "fast", "box", "error"}."""
        error = None
        try:
            if fast is not None:
                self.wobble_fast = bool(fast)
            if on is not None:
                if self.real_mode and self.real is not None:
                    code = self.real.Set("DP_WOBBLE", "On" if on else "Off")[0]
                    if code != 0:
                        error = "SmartSEM refused the wobbler (code %s)" % code
                else:
                    with self.lock:
                        self.st.wobble = "focus" if on else "off"
                    self._log('TwinWobble(%s)' % bool(on))
                if error is None and box is None:
                    box = bool(on)
            if self.real_mode and self.real is not None and error is None:
                is_on = bool(on) if on is not None else str(self.real.values.get("DP_WOBBLE")) == "On"
                if is_on and (on or fast is not None):       # SmartSEM takes the speed only while the wobbler is on
                    self.real.Set("DP_WOBBLE_SPEED", "Yes" if self.wobble_fast else "No")
            if box is not None:
                error = self.ext.set_params({"box_on": 1 if box else 0}) or error
        except Exception as ex:
            error = str(ex).splitlines()[0] if str(ex) else type(ex).__name__
        return dict(self.wobble_state(), error=error)

    def wobble_state(self):
        if self.real_mode and self.real is not None:
            on = str(self.real.values.get("DP_WOBBLE")) == "On"
            speed = self.real.values.get("DP_WOBBLE_SPEED")
            fast = self.wobble_fast if speed is None or not on else str(speed) == "Yes"
        else:
            on, fast = self.st.wobble == "focus", self.wobble_fast
        return {"on": on, "fast": bool(fast), "box": bool(self.ext.params.get("box_on"))}

    def TwinSnapshot(self, auto=None):
        """Real-microscope mode: take one new frame from SmartSEM for the page (a Grab freezes SmartSEM, so it is
        set back to how it was afterwards). auto = True / False switches the page's live view of a live SmartSEM
        (a grab-and-restore about once per frame) on or off instead. Returns {"error": text or None, "auto": bool}."""
        if not (self.real_mode and self.real is not None):
            return {"error": "only in real-microscope mode"}
        try:
            if auto is None:
                self.real.snapshot()
            else:
                self.real.auto_live = bool(auto)
                self._log("REAL SEM: live view by grab-and-restore %s" % ("on" if auto else "off"))
            return {"error": None, "auto": self.real.auto_live}
        except Exception as ex:
            return {"error": str(ex).splitlines()[0] if str(ex) else type(ex).__name__}

    def TwinSaveState(self):
        """Every setting an operator can change (for saved alignments / restoring after a script)."""
        with self.lock:
            st = self.st
            return {"kv": st.target_volts / 1e3, "aperture": st.aperture, "current_pA": st.current * 1e12,
                    "high_current": st.high_current, "wd_mm": st.wd * 1e3, "mag": st.mag,
                    "stig": [st.stig_x, st.stig_y], "stig_align": [st.stig_align_x, st.stig_align_y],
                    "ap_align": {str(k): v for k, v in st.ap_align.items()}, "detector": st.detector,
                    "brightness": st.brightness, "contrast": st.contrast}

    def TwinAuto(self, action="status", options=None):
        """Automatic routines on the external scan (see sem_twin.autotune): "focus_calibrate", "focus" (focus and
        stigmation), "focus_only", "focus_coarse" (one frame at each of a row of working distances, go to the
        sharpest), "bc" (brightness / contrast), "aperture", "abort", "status".
        The focus routines take options, e.g. TwinAuto("focus", {"coarse": True, "range_um": 400}): the status entry
        "focus_options" lists every option with its limits; "data" holds the numbers of the last run (final working
        distance, converged or not, the coarse search's sharpness curve). A wrong option is refused ("refused")."""
        error = None
        if action == "abort":
            self.tuner.abort()
        elif action != "status":
            error = self.tuner.start(action, options)
        status = self.tuner.status()
        status["refused"] = error
        return status

    # Whether API clients other than the twin's own page (the assistant's device service) may act on the REAL
    # microscope. Off whenever the page connects to it; only the page can switch it (see server.dispatch).
    agent_access = False

    def TwinAgentAccess(self, on=None):
        """Real-microscope mode: let the assistant's device service read and control the microscope (True / False).
        Without an argument: reports. Returns {"agent_access": bool, "real": bool}."""
        if on is not None:
            self.agent_access = bool(on)
            self._log("assistant access to the %s: %s" % ("REAL MICROSCOPE" if self.real_mode else "microscope",
                                                           "ON" if self.agent_access else "off"))
        return {"agent_access": bool(self.agent_access), "real": bool(self.real_mode)}

    def TwinExtFrame(self, params=None, detector=None, save=True):
        """One external-scan frame with these scan settings (the current ones where not given; nx, ny, dwell_s,
        samples_per_pixel, discard_samples, flyback_nx, fov_fraction, rotation_deg), taken by the running scan
        generator between its own frames. Returns the image of `detector` ("InLens" or "SE2"; default: the one the
        page shows) as PNG (base64, 8 bit, stretched between the 0.5 and 99.5 percentiles), its numbers, and - with
        save - the files written to images/ (PNG as shown, .npy in volts)."""
        import base64
        if not self.ext.running:
            return {"error": "the external scan is not running: start it first"}
        names = list(self.ext.detectors())
        detector = detector or (self.ext.view if self.ext.view in names else names[0])
        if detector not in names:
            return {"error": "detector must be one of %s" % names}
        allowed = ("nx", "ny", "dwell_s", "samples_per_pixel", "discard_samples", "flyback_nx", "fov_fraction", "rotation_deg")
        params = dict(params or {})
        unknown = sorted(set(params) - set(allowed))
        if unknown:
            return {"error": "unknown scan settings %s; settings: %s" % (unknown, ", ".join(allowed))}
        from .extscan import LIMITS
        for k, v in params.items():
            lo, hi = LIMITS[k]
            if not lo <= float(v) <= hi:
                return {"error": "%s = %g is outside %g ... %g" % (k, float(v), lo, hi)}
            params[k] = int(v) if isinstance(LIMITS[k][0], int) else float(v)
        try:
            images, p = self.ext.request_frame(params)
        except Exception as ex:
            return {"error": str(ex).splitlines()[0] if str(ex) else type(ex).__name__}
        image = np.asarray(images[names.index(detector)], float)
        lo, hi = np.percentile(image, (0.5, 99.5))
        grey = np.clip((image - lo) / max(hi - lo, 1e-9) * 255.0 + 0.5, 0, 255).astype(np.uint8)
        ok, buf = cv2.imencode(".png", grey)
        d = self.ext.derived(p)
        out = {"error": None, "detector": detector, "shape": [int(image.shape[0]), int(image.shape[1])],
               "pixel_m": float(d["pixel_m"]), "field_m": [float(d["pixel_m"]) * image.shape[1], float(d["pixel_m"]) * image.shape[0]],
               "dwell_s": float(p["dwell_s"]), "volts": {"min": float(image.min()), "max": float(image.max()), "mean": float(image.mean())},
               "grey_from_volts": [float(lo), float(hi)], "png_b64": base64.b64encode(buf.tobytes()).decode()}
        if save:
            folder = ROOT / "images"
            folder.mkdir(parents=True, exist_ok=True)
            stamp = time.strftime("frame_%Y-%m-%dT%H-%M-%S") + "_%s" % detector
            cv2.imwrite(str(folder / (stamp + ".png")), grey)
            np.save(str(folder / (stamp + "_volts.npy")), image.astype(np.float32))
            out["files"] = [str(folder / (stamp + ".png")), str(folder / (stamp + "_volts.npy"))]
        return out

    def TwinMode(self, mode=None, confirm=None):
        """Which microscope the page drives. In the Microscopy Hackathon app this is always "twin": the app carries
        no code that reaches a real microscope (vendor/sem-twin/PROVENANCE.md)."""
        error = None
        if mode == "sem":
            error = "this app has only the digital twin; it never connects to a real microscope"
        elif mode not in (None, "twin"):
            error = "mode must be 'twin'"
        return {"mode": "twin", "error": error}

    def _leave_real(self):
        self.agent_access = False
        bridge, self.real = self.real, None
        if bridge is not None:
            bridge.close()
        with self.lock:
            if self._twin_snapshot is not None:
                self.st, self.prof["magnification"]["reference_width_mm"] = self._twin_snapshot
                self._twin_snapshot = None
            self.real_mode = False
            self._update_dwell()
            self._last_tick = time.time()
        self.ext.set_backend("twin")

    def TwinRandomize(self, seed=None):
        if self.real_mode:
            return C.API_E_SET_STATE_FAIL
        self.randomize(seed)
        self._log("TwinRandomize(%s)" % seed)
        return C.OK

    def TwinSet(self, key, value):
        """Twin switches: wobble (focus wobbler), drift, time_scale, specimen_seed, stage_error."""
        if self.real_mode:
            return C.API_E_SET_STATE_FAIL            # these exist only in the simulation
        with self.lock:
            if key == "wobble":                        # off | focus | stig_x | stig_y (True = focus)
                v = {True: "focus", False: "off", None: "off"}.get(value, value) if not isinstance(value, str) else value
                if v not in self.WOBBLE_MODES:
                    return C.API_E_SET_BAD_VALUE
                self.st.wobble = v
            elif key == "drift":
                self.drift_enabled = bool(value)
                if not value:
                    self.st.drift, self.st.drift_v = [0.0, 0.0], [0.0, 0.0]
            elif key == "time_scale":
                self.time_scale = float(value)
            elif key == "specimen_seed":
                self.st.specimen_seed = int(value)
            elif key == "stage_error":                 # the calibrated stage error of moves (on by default)
                self.stage_error_enabled = bool(value)
                if not value:
                    self.st.stage_err = [0.0, 0.0]
            else:
                return C.API_E_SET_TRANSLATE_FAIL
        return C.OK

    def TwinStatus(self):
        """Everything the twin page shows in its status bar."""
        try:
            twd = None if self.real_mode else self.true_wd()
        except Exception:
            twd = None
        with self.lock:
            st = self.st
            w, h = self.store_wh()
            from . import specimen
            status = {
                "optics": self.col.optics(st), "true_wd_mm": None if twd is None else twd * 1e3,
                "defocus_um": None if twd is None else (st.wd - twd) * 1e6,
                "dof_um": self.pixel_size() / max(self.col.alpha(st.aperture, st.wd), 1e-6) * 1e6,
                "stig_align": [st.stig_align_x, st.stig_align_y],
                "wobble_amp": self.wobble_amplitude(),
                "stub": specimen.stub_at(st.stage["x"] * 1e3, st.stage["y"] * 1e3),
                "pressure_mbar": self._get("AP_CHAMBER_PRESSURE"),
                "limits": {"stage": self.prof["stage"], "eht": self.prof["eht"], "mag": self.prof["magnification"]},
                "seed": self.seed,
                "name": self.prof["name"], "runup": st.runup, "vacuum": st.vacuum, "kv": st.volts / 1e3,
                "kv_target": st.target_volts / 1e3, "mag": st.mag, "wd_mm": st.wd * 1e3, "iprobe_pA": st.current * 1e12,
                "aperture_um": self.col.apertures_um[st.aperture], "aperture": st.aperture,
                "apertures_um": self.col.apertures_um, "high_current": st.high_current,
                "stig": [st.stig_x, st.stig_y], "ap_align": [st.ap_align_x, st.ap_align_y],
                "beamshift": [st.beamshift_x, st.beamshift_y], "scanrot": [st.scanrot_on, st.scanrot_deg],
                "brightness": st.brightness, "contrast": st.contrast, "detector": st.detector,
                "detectors": self.prof["detectors"], "store": "%d*%d" % (w, h), "stores": self.prof["store_resolutions"],
                "scan_rate": st.scan_rate, "dwell_s": st.dwell, "frame_time_s": self.frame_time(),
                "pixel_nm": self.pixel_size() * 1e9, "field_um": self.field_width() * 1e6,
                "frozen": st.frozen, "freeze_pending": st.freeze_pending, "blanked": st.blanked,
                "gun_valve_open": bool(getattr(st, "gun_valve_open", True)),
                "auto_fn": st.auto_fn, "stage_busy": st.stage_target is not None,
                "stage": {"x_mm": st.stage["x"] * 1e3, "y_mm": st.stage["y"] * 1e3, "z_mm": st.stage["z"] * 1e3,
                          "t": st.stage["t"], "r": st.stage["r"], "m_mm": st.stage["m"] * 1e3},
                "probe_nm": self.col.probe_size(st.volts or st.target_volts, st.current, st.aperture, st.wd) * 1e9,
                "wobble": st.wobble, "drift": self.drift_enabled, "clients": len(self.clients),
                "time_scale": self.time_scale,
                "calls": list(self.calls)[-40:],
                "ext": self.ext.status(),
                "auto": self.tuner.status(), "agent_access": bool(self.agent_access),
                "wobbler": self.wobble_state(),
            }
            status["real"] = False
            status["hub"], status["real_page"] = self.hub, self.real_page
            if self.real_mode and self.real is not None:
                status.update(self.real.status_overrides())
            return status
