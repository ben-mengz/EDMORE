"""
External scan: the beam is positioned by two voltages from outside, and the detector signals are read outside.

On the microscope an NI card does this (analog outputs ao0 = Y, ao1 = X into the external scan input; analog inputs
ai0 = InLens, ai1 = SE2 from the detector video outputs; a counter line into the fast beam blanker). SmartSEM only
hands the scan over: DP_EXT_SCAN_CONTROL = On, DP_EXT_SCAN_SELECT = "Ext 1".

In the twin:

    ExtScan.scan(volts, rate)       the NI card for one frame: beam positions in, detector samples out (TwinDaqScan)
    ExtScan.start() / stop()        a scan generator inside the twin, same as Simple_GUI/Aperture_alignment_extscan:
                                    square raster, positions held SAMPLES_PER_PIXEL samples, AO on the AI sample clock
    ExtScan.live_jpeg()             what the twin page shows while external scan is on: InLens and SE2 side by side

While external scan is on, the image depends on the external scan (points, dwell, zoom), not on SmartSEM's scan
speed and store resolution. Magnification still sets the field: the external voltages address the 1024 x 768 frame.
"""

import concurrent.futures
import copy
import math
import queue
import threading
import time

import cv2
import numpy as np

from . import imaging

# pixel <-> volt calibration of the external scan input (scan_generatorV1.SEMParameters, the GUI defaults)
NPX_Y, NPX_X = 768, 1024
V_SCALE_Y, V_SCALE_X = 166.0 / 172.0, 495.0 / 506.0
PX_OFFSET_Y, PX_OFFSET_X = 384.0 - 372.0, 512.0 - 501.0
MAXV_Y, MAXV_X = 7.5, 10.0
INTERFACE = 0.8                                # the scan input takes +-8 V
AI_DETECTORS = {"ai0": "InLens", "ai1": "SE2"}  # which detector video signal each analog input carries
AI_RANGE = 2.5                                 # V, inputs clip here
AI_MAX_AGGREGATE = 1.0e6                       # PCIe-6363: 1 MS/s summed over all inputs
VIDEO_V = (-0.25, 0.75)                        # video signal: black and white level of the 8-bit image, in volts
DEFAULTS = {"nx": 256, "ny": 256, "dwell_s": 15e-6, "samples_per_pixel": 4, "discard_samples": 1,
            "flyback_nx": 4, "fov_fraction": 1.0, "rotation_deg": 0.0,
            # scan box (SmartSEM's reduced raster): only this part of the scanned area is scanned, the rest of the
            # picture keeps the last full frame. Centre and size as fractions of the scanned area.
            "box_on": 0, "box_cx": 0.5, "box_cy": 0.5, "box_w": 0.35, "box_h": 0.35}
LIMITS = {"nx": (8, 2048), "ny": (8, 2048), "dwell_s": (1e-6, 1e-2), "samples_per_pixel": (1, 16),
          "discard_samples": (0, 15), "flyback_nx": (0, 64), "fov_fraction": (0.01, 1.0), "rotation_deg": (-360.0, 360.0),
          "box_on": (0, 1), "box_cx": (0.0, 1.0), "box_cy": (0.0, 1.0), "box_w": (0.05, 1.0), "box_h": (0.05, 1.0)}
BOX_MIN = 8                                    # points per side of the smallest scan box


def px_to_volt(row, col):
    """Frame pixel (row, col) of the 1024 x 768 SEM image -> (y volt, x volt)."""
    y = INTERFACE * V_SCALE_Y * ((np.asarray(row) + PX_OFFSET_Y) * 2 * MAXV_Y / NPX_Y - MAXV_Y)
    x = INTERFACE * V_SCALE_X * ((np.asarray(col) + PX_OFFSET_X) * 2 * MAXV_X / NPX_X - MAXV_X)
    return y, x


def volt_to_px(vy, vx):
    row = (np.asarray(vy) / (INTERFACE * V_SCALE_Y) + MAXV_Y) * NPX_Y / (2 * MAXV_Y) - PX_OFFSET_Y
    col = (np.asarray(vx) / (INTERFACE * V_SCALE_X) + MAXV_X) * NPX_X / (2 * MAXV_X) - PX_OFFSET_X
    return row, col


def scan_voltages(p):
    """(2, N) voltages [y; x] of one frame: centred square raster, flyback points held at the line start, every
    position repeated samples_per_pixel times. rotation_deg turns the raster about the frame centre."""
    r, c = scan_pixels(p)
    vy, vx = px_to_volt(r, c)
    return np.repeat(np.vstack([vy.ravel(), vx.ravel()]), p["samples_per_pixel"], axis=1)


def box_params(p):
    """Settings of the scan box of p: the same grid as the full scan, only points x0 .. x0 + nx, y0 .. y0 + ny of it
    (full_nx, full_ny = the full scan's points)."""
    nx, ny = p["nx"], p["ny"]
    bx = int(min(nx, max(BOX_MIN, round(nx * p["box_w"]))))
    by = int(min(ny, max(BOX_MIN, round(ny * p["box_h"]))))
    x0 = int(min(max(round(nx * p["box_cx"] - bx / 2.0), 0), nx - bx))
    y0 = int(min(max(round(ny * p["box_cy"] - by / 2.0), 0), ny - by))
    q = dict(p)
    q.update(nx=bx, ny=by, full_nx=nx, full_ny=ny, x0=x0, y0=y0)
    return q


def scan_pixels(p):
    """Frame pixel (row, col) of every scan position, shape (ny, nx + flyback_nx).
    With full_nx / full_ny / x0 / y0 (see box_params) the positions are that part of the full scan's grid."""
    fnx, fny = p.get("full_nx", p["nx"]), p.get("full_ny", p["ny"])
    step = p["fov_fraction"] * NPX_Y / fny
    rows = NPX_Y / 2 + (p.get("y0", 0) + np.arange(p["ny"]) - fny / 2) * step
    cols = NPX_X / 2 + (p.get("x0", 0) + np.arange(p["nx"]) - fnx / 2) * step
    cols = np.concatenate([np.full(p["flyback_nx"], cols[0]), cols])
    r, c = np.meshgrid(rows, cols, indexing="ij")
    angle = math.radians(p.get("rotation_deg", 0.0))
    if angle:
        dr, dc = r - NPX_Y / 2, c - NPX_X / 2
        r = NPX_Y / 2 + dc * math.sin(angle) + dr * math.cos(angle)
        c = NPX_X / 2 + dc * math.cos(angle) - dr * math.sin(angle)
    return r, c


def to_images(data, p):
    """(inputs, N) samples -> (inputs, ny, nx): flyback columns and the first samples of each pixel dropped."""
    d = data.reshape(data.shape[0], p["ny"], p["nx"] + p["flyback_nx"], p["samples_per_pixel"])
    return d[:, :, p["flyback_nx"]:, p["discard_samples"]:].mean(axis=-1)


def _bilinear(img, i, j):
    h, w = img.shape
    i, j = np.clip(i, 0, h - 1), np.clip(j, 0, w - 1)
    i0, j0 = np.floor(i).astype(np.intp), np.floor(j).astype(np.intp)
    i1, j1 = np.minimum(i0 + 1, h - 1), np.minimum(j0 + 1, w - 1)
    fi, fj = i - i0, j - j0
    return (img[i0, j0] * (1 - fi) * (1 - fj) + img[i0, j1] * (1 - fi) * fj +
            img[i1, j0] * fi * (1 - fj) + img[i1, j1] * fi * fj)


class TwinRig:
    """The simulated microscope as the scan generator sees it: start(), scan(), end(), field_width()."""

    def __init__(self, ext):
        self.ext, self.twin = ext, ext.twin

    def start(self):                                     # session start, as a script would write it
        tw = self.twin
        self.ext.set_fast_blanker(True)
        tw.Set("DP_EXT_SCAN_CONTROL", "On")
        tw.Set("DP_EXT_SCAN_SELECT", "Ext 1")
        tw.Execute("CMD_UNFREEZE_ALL")
        tw.Set("DP_BEAM_BLANKED", "No")                  # slow blanker open, fast blanker closed between scans

    def scan(self, volts, rate):
        self.ext.park(volts[0, 0], volts[1, 0])
        self.ext.set_fast_blanker(False)                 # open only while scanning
        try:
            return self.ext.scan(volts, rate)
        finally:
            self.ext.set_fast_blanker(True)

    def end(self, internal=False):
        tw = self.twin
        self.ext.set_fast_blanker(True)
        self.ext.park(*px_to_volt(NPX_Y / 2, NPX_X / 2))
        if internal:                                     # an internal detector was chosen: hand back, live
            tw.Set("DP_EXT_SCAN_CONTROL", "Off")
            self.ext.set_fast_blanker(False)
            tw.Set("DP_BEAM_BLANKED", "No")
            tw.Execute("CMD_UNFREEZE_ALL")
            return []
        tw.Set("DP_BEAM_BLANKED", "Yes")
        tw.Set("DP_EXT_SCAN_CONTROL", "Off")                 # no freeze (as the real rig, see extscan_hw.end)
        return []

    def field_width(self):
        return self.twin.field_width()


BACKENDS = ("twin", "sem")
CONFIRM_SEM = "real microscope"                          # what switching to the hardware has to be confirmed with


class ExtScan:
    def __init__(self, twin):
        self.twin = twin
        self.backend = "twin"                   # "twin": simulated | "sem": the real NI card and SmartSEM
        self.view = "InLens"                    # what the page shows: one detector ("InLens", "SE2"), or "both"
        self.hw_field = None                    # field width read from the real SEM (m)
        self.rig_factory = None                 # tests put a stand-in for the hardware here
        self.fast_blanked = False               # PFI14: True = HIGH = beam blanked
        self.park_volts = (0.0, 0.0)            # where the outputs were left (y, x)
        self.params = dict(DEFAULTS)
        self.frames = {}                        # detector -> last image (uint8, the rendered scan area)
        self.frame_info = {}
        self.frame_count = 0
        self.error = None
        self.notice = ""                        # what was adjusted automatically, shown on the page
        self.spp_wanted = DEFAULTS["samples_per_pixel"]
        self.discard_wanted = DEFAULTS["discard_samples"]
        self.paused = False                     # frozen: the session stays open, no frames are taken
        self.volts_images = None                # last reconstructed images in volts, for saving
        self._bg, self._bg_sig = None, None     # scan box: the last full frame (volts) and the settings it was taken with
        self._wake = threading.Event()          # a setting changed: do not sit out the rest of a simulated frame
        self._thread = None
        self._stop = threading.Event()
        self._internal = self._handed_back = False   # to_internal(): the session end hands SmartSEM back, live
        self._busy = threading.Lock()           # one frame at a time, as one card
        self._requests = queue.Queue()          # frames asked for by the automatic routines
        self.hold = False                       # a routine has the scan: only requested frames are taken
        self.session_open = False               # the scan thread has switched the microscope to external scan

    # ------------------------------------------------------------------ the NI card
    def set_fast_blanker(self, blanked):
        self.fast_blanked = bool(blanked)

    def park(self, vy, vx):
        self.park_volts = (float(vy), float(vx))

    def scan(self, volts, rate, inputs=("ai0", "ai1")):
        """One finite acquisition: the outputs follow `volts` (2, N: y, x) at `rate` samples per second, every
        input is sampled on the same clock. Returns (len(inputs), N) volts. Takes as long as the real one."""
        volts = np.asarray(volts, dtype=np.float64)
        if volts.ndim != 2 or volts.shape[0] != 2 or volts.shape[1] < 1:
            raise ValueError("volts must have shape (2, N)")
        if np.abs(volts[0]).max() > MAXV_X or np.abs(volts[1]).max() > MAXV_X:
            raise ValueError("requested output is outside the analog-output range of +-%g V" % MAXV_X)
        rate = float(rate)
        if rate * len(inputs) > AI_MAX_AGGREGATE * 1.0001:
            raise ValueError("%.2f MS/s over %d inputs is more than the card's 1 MS/s" % (rate * len(inputs) / 1e6, len(inputs)))
        unknown = [k for k in inputs if k not in AI_DETECTORS]
        if unknown:
            raise ValueError("no detector on input %s" % unknown)
        n = volts.shape[1]
        tw = self.twin
        with self._busy:
            t0 = time.time()
            with tw.lock:
                st = copy.deepcopy(tw.st)
                field = tw.field_width()
                external = st.ext_scan and st.ext_select == "Ext 1"
                wd_offset = tw._wobble(st)                # the wobbler acts on the lens, whoever scans
            if st.beam_blanked or self.fast_blanked:
                st.blanked = True
            data = np.empty((len(inputs), n))
            if external:
                frames, info = self._render_external(st, field, volts, rate, inputs, data, wd_offset)
            else:
                frames, info = self._render_internal(st, field, inputs, data)
            lo, hi = VIDEO_V
            data = np.clip(lo + data / 255.0 * (hi - lo), -AI_RANGE, AI_RANGE)
            self.park_volts = (float(volts[0, -1]), float(volts[1, -1]))
            with tw.lock:
                self.frames, self.frame_info = frames, info
                self.frame_count += 1
            wait = n / rate * max(tw.time_scale, 0.0) - (time.time() - t0)
            if wait > 0:
                self._wake.clear()
                self._wake.wait(wait)                 # a changed setting ends the wait: the next frame starts at once
            return data

    def _render_external(self, st, field, volts, rate, inputs, data, wd_offset=0.0):
        px = field / NPX_X                                           # one pixel of the 1024-wide frame, metres
        row, col = volt_to_px(volts[0], volts[1])
        u, v = (col - NPX_X / 2) * px, (NPX_Y / 2 - row) * px        # metres from the field centre, v upwards
        u0, u1, v0, v1 = u.min(), u.max(), v.min(), v.max()
        nu = max(len(np.unique(np.round(col, 4))), 1)                # distinct positions per axis
        nv = max(len(np.unique(np.round(row, 4))), 1)
        moved = (np.abs(np.diff(col)) + np.abs(np.diff(row))) > 1e-9
        positions = int(moved.sum()) + 1                             # beam positions in the frame
        if nu * nv <= positions * 1.05:                              # axis-parallel raster: render exactly its grid
            p = max((u1 - u0) / max(nu - 1, 1), (v1 - v0) / max(nv - 1, 1))
        else:                                                        # rotated or irregular: a finer grid, then sample
            p = math.sqrt(max((u1 - u0) * (v1 - v0), 0.0) / positions) / 1.4
            nu = nv = int(math.sqrt(positions))
        if p <= 0:                                                   # a parked beam: one point
            p = px
        p = max(p, (u1 - u0) / 1535.0, (v1 - v0) / 1535.0)           # never render more than 1536 points a side
        w, h = int(round((u1 - u0) / p)) + 1, int(round((v1 - v0) / p)) + 1
        cu, cv = (u0 + u1) / 2, (v0 + v1) / 2
        # SmartSEM's scan rotation acts on the external scan too (seen on the microscope); imaging.scan_grid
        # applies it to the rendered grid, here it turns the offset of the scanned area the same way
        phi = -math.radians((st.scanrot_deg if st.scanrot_on else 0.0) + st.stage["r"])
        c, s = math.cos(phi), math.sin(phi)
        st.stage = dict(st.stage, x=st.stage["x"] + c * cu - s * cv, y=st.stage["y"] + s * cu + c * cv)
        st.dwell = max(volts.shape[1] / float(positions), 1.0) / rate   # time the beam spends on one position
        j = (u - cu) / p + w / 2 - 0.5
        i = h / 2 - 0.5 - (v - cv) / p
        frames = {}
        for k, name in enumerate(inputs):
            st.detector = AI_DETECTORS[name]
            img, _ = imaging.render(st, self.twin.col, w, h, p, self.twin.rng, wd_offset=wd_offset)
            frames[st.detector] = img
            data[k] = _bilinear(img.astype(np.float32), i, j)
        return frames, {"external": True, "pixel_m": p, "width": w, "height": h, "dwell_s": st.dwell,
                        "time": time.time(), "blanked": bool(st.blanked)}

    def _render_internal(self, st, field, inputs, data):
        """External scan is off: the microscope scans by itself, so the inputs see its video signal, which has
        nothing to do with the positions that were sent."""
        w, h = 256, 192
        frames = {}
        for k, name in enumerate(inputs):
            st.detector = AI_DETECTORS[name]
            img, _ = imaging.render(st, self.twin.col, w, h, field / w, self.twin.rng)
            frames[st.detector] = img
            data[k] = np.resize(img.astype(np.float32).ravel(), data.shape[1])
        return frames, {"external": False, "pixel_m": field / w, "width": w, "height": h, "dwell_s": st.dwell,
                        "time": time.time(), "blanked": bool(st.blanked)}

    # ------------------------------------------------------------------ scan generator inside the twin
    def derived(self, p=None):
        p = p or self.params
        rate = p["samples_per_pixel"] / p["dwell_s"]
        n = p["ny"] * (p["nx"] + p["flyback_nx"]) * p["samples_per_pixel"]
        field = self.hw_field if self.backend == "sem" and self.hw_field else self.twin.field_width()
        volts = scan_voltages(p)
        return {"ai_rate": rate, "aggregate_rate": rate * len(AI_DETECTORS), "samples": n, "frame_time_s": n / rate,
                "pixel_m": field / NPX_X * p["fov_fraction"] * NPX_Y / p["ny"],
                "field_m": field * p["fov_fraction"] * NPX_Y / NPX_X,
                "volts_y": [float(volts[0].min()), float(volts[0].max())],
                "volts_x": [float(volts[1].min()), float(volts[1].max())]}

    def set_params(self, changes):
        """Change scan settings; they apply from the next frame. Returns an error text or None.
        A dwell too short for the wanted samples per pixel lowers the samples per pixel (and says so) instead of
        being refused, down to one sample per pixel."""
        p = dict(self.params)
        changes = dict(changes or {})
        if "samples_per_pixel" in changes:
            try:
                self.spp_wanted = int(round(float(changes["samples_per_pixel"])))
            except (TypeError, ValueError):
                pass
        if "discard_samples" in changes:
            try:
                self.discard_wanted = int(round(float(changes["discard_samples"])))
            except (TypeError, ValueError):
                pass
        self.notice = ""
        for key, value in (changes or {}).items():
            if key not in DEFAULTS:
                return "unknown setting %r" % key
            value = float(value) if isinstance(DEFAULTS[key], float) else int(round(float(value)))
            lo, hi = LIMITS[key]
            if not lo <= value <= hi:
                return "%s = %g is outside %g .. %g" % (key, value, lo, hi)
            p[key] = value
        if "dwell_s" in changes and "samples_per_pixel" not in changes:
            fit = int(p["dwell_s"] * AI_MAX_AGGREGATE / len(AI_DETECTORS) + 1e-9)      # samples that fit in the dwell
            spp = max(1, min(self.spp_wanted, fit, LIMITS["samples_per_pixel"][1]))
            if spp != p["samples_per_pixel"]:
                p["samples_per_pixel"] = spp
                p["discard_samples"] = min(self.discard_wanted, spp - 1)
                self.notice = "samples per pixel set to %d for a dwell of %g us (the card reads 1 MS/s in total)" % (spp, p["dwell_s"] * 1e6)
        if p["discard_samples"] >= p["samples_per_pixel"]:
            return "discard_samples must be smaller than samples_per_pixel"
        r, c = scan_pixels(p)
        if r.min() < -0.5 or r.max() > NPX_Y + 0.5 or c.min() < -0.5 or c.max() > NPX_X + 0.5:
            return ("the scanned area leaves the %d x %d frame%s: make the scanned area smaller"
                    % (NPX_X, NPX_Y, " when turned by %g deg" % p["rotation_deg"] if p["rotation_deg"] else ""))
        rate = p["samples_per_pixel"] / p["dwell_s"] * len(AI_DETECTORS)
        if rate > AI_MAX_AGGREGATE * 1.0001:
            return ("%.2f MS/s over %d inputs is more than the card's 1 MS/s: longer dwell or fewer samples per pixel"
                    % (rate / 1e6, len(AI_DETECTORS)))
        self.params = p
        self._wake.set()
        return None

    def pause(self, paused=True):
        """Freeze / unfreeze the external scan: the session stays open, the fast blanker stays closed."""
        self.paused = bool(paused)
        self._wake.set()

    def save(self, folder):
        """Write the last external images: <name>_<detector>.png (as shown) and .npy (volts). Returns the PNG names."""
        with self.twin.lock:
            frames, volts = dict(self.frames), self.volts_images
        if not frames:
            return []
        import os
        os.makedirs(folder, exist_ok=True)
        stamp = time.strftime("ext_%Y-%m-%dT%H-%M-%S")
        names = []
        for k, (detector, image) in enumerate(frames.items()):
            name = "%s_%s.png" % (stamp, detector)
            cv2.imwrite(os.path.join(str(folder), name), image)
            if volts is not None and k < len(volts):
                np.save(os.path.join(str(folder), "%s_%s_volts.npy" % (stamp, detector)), volts[k].astype(np.float32))
            names.append(name)
        self.twin._log("external scan: saved %s" % ", ".join(names))
        return names

    @property
    def running(self):
        return self._thread is not None and self._thread.is_alive()

    def set_view(self, view):
        """Which external-scan image the page shows. Returns an error text or None."""
        if view != "both" and view not in AI_DETECTORS.values():
            return "view must be 'both' or one of %s" % list(AI_DETECTORS.values())
        self.view = view
        return None

    def set_backend(self, name, confirm=None):
        """Choose what the scan generator drives. Returns an error text or None."""
        if name not in BACKENDS:
            return "backend must be one of %s" % (BACKENDS,)
        if name == "sem":
            # The Microscopy Hackathon app carries no scan hardware code (vendor/sem-twin/PROVENANCE.md).
            return "this app has only the digital twin; it never drives a real microscope"
        if self.running:
            return "stop the live view before changing the scan hardware"
        if name == "sem" and getattr(self.twin, "real_page", None):
            return "the NI card belongs to the SEM device: use its page (%s)" % self.twin.real_page
        if name == "sem" and confirm != CONFIRM_SEM:
            return "switching to the real microscope has to be confirmed"
        if name != self.backend:
            self.backend, self.hw_field, self.error = name, None, None
            with self.twin.lock:
                self.frames, self.frame_info = {}, {}
            self.twin._log("external scan hardware: %s" % ("REAL MICROSCOPE (NI card + SmartSEM)" if name == "sem" else "digital twin"))
        return None

    def _make_rig(self):
        if self.rig_factory is not None:
            return self.rig_factory()
        if self.backend == "sem":
            from .extscan_hw import HardwareRig       # nidaqmx / win32com are imported only on this path
            shared = self.twin.real.raw_api() if self.twin.real_mode and self.twin.real is not None else None
            rig = HardwareRig(tuple(AI_DETECTORS), log=self.twin._log, api=shared)
            rig.centre_volts = tuple(float(v) for v in px_to_volt(NPX_Y / 2, NPX_X / 2))
            return rig
        return TwinRig(self)

    def start(self):
        """Session start, then frame after frame, then session end: all in one thread (SmartSEM's COM control
        has to stay in the thread that created it)."""
        if self.running:
            return
        self.error = None
        self.paused = False
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="ext-scan")
        self._thread.start()

    def detectors(self):
        """Detector names in the order of the images a frame returns."""
        return list(AI_DETECTORS.values())

    def request_frame(self, params=None, timeout=None):
        """One frame with these scan settings (the current ones where not given), taken by the running scan
        generator between its own frames. Returns (images in volts, shape (detectors, ny, nx); settings used)."""
        if not self.running:
            raise RuntimeError("the external scan is not running")
        p = dict(self.params)
        p.update(params or {})
        r, c = scan_pixels(p)
        if r.min() < -0.5 or r.max() > NPX_Y + 0.5 or c.min() < -0.5 or c.max() > NPX_X + 0.5:
            raise ValueError("the requested scan leaves the frame")
        if p["samples_per_pixel"] / p["dwell_s"] * len(AI_DETECTORS) > AI_MAX_AGGREGATE * 1.0001:
            raise ValueError("the requested scan is faster than the card's 1 MS/s")
        future = concurrent.futures.Future()
        self._requests.put((p, future))
        self._wake.set()
        n = p["ny"] * (p["nx"] + p["flyback_nx"]) * p["dwell_s"]
        return future.result(timeout or (n * 3 + 30)), p

    def _take(self, rig, p, real):
        """One frame: scan, reconstruct, and put it on the page."""
        volts = scan_voltages(p)
        if real:
            self.hw_field = rig.field_width() or self.hw_field
        data = rig.scan(volts, p["samples_per_pixel"] / p["dwell_s"])
        scanned = images = to_images(np.asarray(data, dtype=np.float64), p)
        if "full_nx" in p:                    # a scan box: put it into the last full frame, which stays as it was
            bg = self._bg
            if bg is None or bg.shape != (images.shape[0], p["full_ny"], p["full_nx"]):
                bg = np.zeros((images.shape[0], p["full_ny"], p["full_nx"]))
            bg[:, p["y0"]:p["y0"] + p["ny"], p["x0"]:p["x0"] + p["nx"]] = images
            self._bg, images = bg, bg.copy()
        else:
            self._bg, self._bg_sig = images.copy(), self._full_signature(p)
        if real:                              # signal levels of the microscope vary: stretch each image for display
            grey = np.empty(images.shape, np.uint8)
            for i, image in enumerate(images):
                lo, hi = np.percentile(image, (0.5, 99.5))
                grey[i] = np.clip((image - lo) / max(hi - lo, 1e-9) * 255.0 + 0.5, 0, 255).astype(np.uint8)
        else:
            lo, hi = VIDEO_V
            grey = np.clip((images - lo) / (hi - lo) * 255.0 + 0.5, 0, 255).astype(np.uint8)
        with self.twin.lock:
            self.frames = {AI_DETECTORS[k]: grey[i] for i, k in enumerate(AI_DETECTORS)}
            self.volts_images = images
            if real:
                self.frame_count += 1
                self.frame_info = {"external": True, "blanked": False, "time": time.time(), "real": True,
                                   "volts": [[float(im.min()), float(im.max())] for im in images]}
        return scanned

    @staticmethod
    def _full_signature(p):
        """What a full frame depends on: a scan box may only be drawn into a full frame taken with the same grid."""
        return (p.get("full_nx", p["nx"]), p.get("full_ny", p["ny"]), p["fov_fraction"], p.get("rotation_deg", 0.0))

    def _own_frame(self, rig, real):
        """The live view's next frame: the whole scanned area, or only the scan box (after one full frame as its
        background)."""
        p = dict(self.params)
        if not p.get("box_on"):
            return self._take(rig, p, real)
        if self._bg is None or self._bg_sig != self._full_signature(p):
            self._take(rig, p, real)
        return self._take(rig, box_params(p), real)

    def _loop(self):
        rig, real = None, self.backend == "sem"
        try:
            rig = self._make_rig()
            rig.start()
            self.session_open = True
            while not self._stop.is_set():
                try:
                    p, future = self._requests.get_nowait()
                except queue.Empty:
                    p = None
                if p is not None:                     # a frame an automatic routine asked for
                    try:
                        future.set_result(self._take(rig, p, real))
                    except Exception as ex:
                        future.set_exception(ex)
                    continue
                if self.paused or self.hold:          # frozen, or a routine has the scan: no frames of our own
                    self._wake.clear()
                    self._wake.wait(0.1)
                    continue
                self._own_frame(rig, real)
                self._stop.wait(0.02)
        except Exception as ex:                      # shown on the page; a dead thread says nothing
            self.error = "%s: %s" % (type(ex).__name__, str(ex).splitlines()[0] if str(ex) else "")
            self.twin._log("external scan stopped: %s" % self.error)
        finally:
            self.session_open = False
            while True:                               # nobody may wait for a frame that will not come
                try:
                    self._requests.get_nowait()[1].set_exception(RuntimeError("the external scan stopped"))
                except queue.Empty:
                    break
            if rig is not None:
                try:
                    problems = rig.end(internal=True) if self._internal else rig.end()
                    self._handed_back = self._internal
                except Exception as ex:
                    problems = [str(ex)]
                if problems:
                    self.error = ((self.error + " | ") if self.error else "") + "while stopping: " + "; ".join(problems)

    def stop(self):
        """Stop scanning; the scan thread then ends the session (blankers closed, beam parked, external scan off)."""
        was_running = self.running
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=120.0)
            self._thread = None
        if not was_running and self.backend == "twin" and self.twin.st.ext_scan:
            TwinRig(self).end()                      # external scan was switched on by a script: switch it off

    def to_internal(self):
        """The page chose an internal detector: stop the external scan (waits for its session end), then give the
        microscope its own scan back, live. A running session hands back itself, in its own thread and on its own
        SmartSEM connection (no freeze, no blanking). Returns problems as text, or None."""
        self._internal, self._handed_back = True, False
        try:
            self.stop()
        finally:
            self._internal = False
        if self._handed_back:
            problems = [self.error] if self.error and "while stopping" in self.error else []
        elif self.backend == "sem":
            problems = self._make_rig().back_to_internal()
        elif self.twin.real_mode and self.twin.real is not None and self.rig_factory is None:
            # connected to the real microscope with the twin as scan hardware (e.g. after a restart mid external
            # scan): SmartSEM and the NI fast blanker still have to be given back
            from .extscan_hw import HardwareRig
            problems = HardwareRig(tuple(AI_DETECTORS), log=self.twin._log, api=self.twin.real.raw_api()).back_to_internal()
        else:
            tw = self.twin
            tw.Set("DP_EXT_SCAN_CONTROL", "Off")
            self.set_fast_blanker(False)
            tw.Set("DP_BEAM_BLANKED", "No")
            tw.Execute("CMD_UNFREEZE_ALL")
            problems = []
        return "back to internal scan: " + "; ".join(problems) if problems else None

    # ------------------------------------------------------------------ for the page
    def status(self):
        st = self.twin.st
        d = self.derived()
        real = self.backend == "sem"
        mirrored = self.twin.real_mode                 # then st.ext_scan is the microscope's own state
        q = box_params(self.params)
        two = self.view == "both"                      # where the scanned area sits on the page's 4:3 picture
        size = PANEL if two else SINGLE
        f = size / float(max(self.params["nx"], self.params["ny"]))
        w, h = self.params["nx"] * f, self.params["ny"] * f
        left = [GAP + k * (PANEL + GAP) for k in range(2)] if two else [(CANVAS_W - size) // 2]
        top = (CANVAS_H - size) // 2
        return {"box": {"on": bool(self.params["box_on"]), "x0": q["x0"], "y0": q["y0"], "nx": q["nx"], "ny": q["ny"],
                        "frame_time_s": q["ny"] * (q["nx"] + q["flyback_nx"]) * q["dwell_s"]},
                "area": [{"x": (x0 + (size - w) / 2) / CANVAS_W, "y": (top + (size - h) / 2) / CANVAS_H,
                          "w": w / CANVAS_W, "h": h / CANVAS_H} for x0 in left],
                "on": bool(st.ext_scan) or (real and not mirrored and (self.running or bool(self.frames))) or
                      (mirrored and self.running), "select": st.ext_select,
                "beam_blanked": bool(st.beam_blanked), "backend": self.backend, "real": real,
                "hw_field_known": bool(self.hw_field),
                "fast_blanked": self.fast_blanked, "running": self.running, "error": self.error,
                "frames": self.frame_count, "params": dict(self.params), "channels": dict(AI_DETECTORS),
                "last": {k: v for k, v in self.frame_info.items()},
                "ai_rate": d["ai_rate"], "aggregate_rate": d["aggregate_rate"], "samples": d["samples"],
                "frame_time_s": d["frame_time_s"], "pixel_nm": d["pixel_m"] * 1e9, "field_um": d["field_m"] * 1e6,
                "volts_y": d["volts_y"], "volts_x": d["volts_x"], "ai_max_aggregate": AI_MAX_AGGREGATE,
                "view": self.view, "views": ["both"] + list(AI_DETECTORS.values()),
                "paused": self.paused, "notice": self.notice, "hold": self.hold,
                "panel_fraction": (PANEL if self.view == "both" else SINGLE) / float(CANVAS_W)}

    def live_jpeg(self, width=768, quality=80):
        """Both detector images side by side on a 4:3 picture (the page's screen)."""
        with self.twin.lock:
            frames, info = dict(self.frames), dict(self.frame_info)
        canvas = np.zeros((CANVAS_H, CANVAS_W), np.uint8)
        names = list(AI_DETECTORS.values()) if self.view == "both" else [self.view]
        size = PANEL if len(names) == 2 else SINGLE          # two panels side by side, or one large image
        y0 = (CANVAS_H - size) // 2
        for k, name in enumerate(names):
            x0 = GAP + k * (PANEL + GAP) if len(names) == 2 else (CANVAS_W - size) // 2
            img = frames.get(name)
            if img is None:
                panel = np.full((size, size), 18, np.uint8)
                cv2.putText(panel, "no external scan yet", (70, size // 2), cv2.FONT_HERSHEY_SIMPLEX, 0.9, 150, 2)
            else:
                h, w = img.shape
                f = min(size / w, size / h)
                small = cv2.resize(img, (max(1, int(round(w * f))), max(1, int(round(h * f)))),
                                   interpolation=cv2.INTER_AREA if f < 1 else cv2.INTER_NEAREST)
                panel = np.zeros((size, size), np.uint8)
                oy, ox = (size - small.shape[0]) // 2, (size - small.shape[1]) // 2
                panel[oy:oy + small.shape[0], ox:ox + small.shape[1]] = small
            canvas[y0:y0 + size, x0:x0 + size] = panel
            if len(names) == 2:
                cv2.putText(canvas, name, (x0 + 4, y0 - 12), cv2.FONT_HERSHEY_SIMPLEX, 0.8, 230, 2)
            else:                                    # one image: the page's own read-out sits at the top left
                cv2.putText(canvas, name, (x0 + size - 110, y0 - 10), cv2.FONT_HERSHEY_SIMPLEX, 0.8, 230, 2)
        note = ("external scan" if info.get("external", True) else "EXTERNAL SCAN IS OFF: this is the internal scan's signal")
        if self.backend == "sem":
            note = "REAL MICROSCOPE: NI card + SmartSEM" + ("" if self.running else "  |  stopped, last frame")
        if info.get("blanked"):
            note += "  |  beam blanked"
        cv2.putText(canvas, note, (GAP, min(y0 + size + 28, CANVAS_H - 6)), cv2.FONT_HERSHEY_SIMPLEX, 0.6, 170, 2)
        if width != CANVAS_W:
            canvas = cv2.resize(canvas, (width, int(round(width * CANVAS_H / CANVAS_W))), interpolation=cv2.INTER_AREA)
        ok, buf = cv2.imencode(".jpg", canvas, [cv2.IMWRITE_JPEG_QUALITY, quality])
        return buf.tobytes()


CANVAS_W, CANVAS_H, GAP = 1024, 768, 8
PANEL = (CANVAS_W - 3 * GAP) // 2                   # two square panels side by side
SINGLE = CANVAS_H - 72                              # one detector: a single square image, label above, note below
