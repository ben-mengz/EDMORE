"""
semcal: measurements for calibrating the SEM digital twin (vendor/sem-twin) against a real ZEISS SEM.

Used by sem_calibration.ipynb. It only COLLECTS: every image, every read-back, every API answer goes into one bundle
(a folder and a .zip of it). semcal_analyze.py turns a bundle into the twin's calibration file. Nothing is fitted on
the microscope PC, so a run never has to be repeated because an analysis changed.

Needs numpy and Pillow; on the microscope PC also pywin32 (the SmartSEM Remote API is the COM control CZ.EMApiCtrl.1).

Safety: every write goes through Session.set / Session.move / Session.execute, which refuse anything outside the
windows in Session.cfg (relative to the state at the start) and anything whose switch is off. Each section restores
what it changed when it ends (also after an error), and Session.restore_all() puts everything back at the end.
Never sent: vent / pump / vacuum mode, EHT on / off, stage tilt, stage moves towards the pole piece.
"""

import datetime as _dt
import io
import json
import math
import os
import platform
import socket
import time
import traceback
import zipfile
from pathlib import Path

import numpy as np
from PIL import Image

VERSION = "2026-12-03-extscan"
AXES = ("x", "y", "z", "t", "r", "m")

# ---------------------------------------------------------------------------------------------- external scan
# Images are taken the way the SEM version of EDMORE takes them (plugin-sem/twin/sem_twin/extscan.py + extscan_hw.py):
# SmartSEM hands the scan over (DP_EXT_SCAN_CONTROL On, DP_EXT_SCAN_SELECT "Ext 1"), the NI card (Dev1, PCIe-6363)
# drives the beam with ao0 = Y / ao1 = X and reads ai0 = InLens / ai1 = SE2; the fast blanker (ctr2 -> PFI14, HIGH =
# blanked) is open only during a frame. Same pixel <-> volt mapping, raster and reconstruction as that twin, so the
# numbers measured here are in the units of the EDMORE-sem twin's external scan. SmartSEM's Grab is NOT used, and no
# CMD_FREEZE_ALL is ever sent in this mode (on this GeminiSEM a freeze after an external scan could not be undone).
EXT_NPX_Y, EXT_NPX_X = 768, 1024
EXT_V_SCALE_Y, EXT_V_SCALE_X = 166.0 / 172.0, 495.0 / 506.0
EXT_PX_OFFSET_Y, EXT_PX_OFFSET_X = 384.0 - 372.0, 512.0 - 501.0
EXT_MAXV_Y, EXT_MAXV_X = 7.5, 10.0
EXT_INTERFACE = 0.8
EXT_INPUTS = ("ai0", "ai1")                     # ai0 = InLens, ai1 = SE2
EXT_DETECTORS = {"ai0": "InLens", "ai1": "SE2"}
EXT_AI_RANGE = 2.5                              # V
EXT_AI_MAX_AGGREGATE = 1.0e6                    # PCIe-6363: 1 MS/s over all inputs
EXT_AO_MAX = 10.0
EXT_NI_DEV = "Dev1"
EXT_MIN_DWELL_S = 8e-6                          # 4 samples per pixel (1 discarded) as EDMORE's default
EXT_STORE_POINTS = {"512*384": 256, "1024*768": 512, "2048*1536": 1024}
EXT_PNG_SCALE = 65535.0 / (2 * EXT_AI_RANGE)    # 16-bit PNG: value = (volts + 2.5) * EXT_PNG_SCALE


def ext_px_to_volt(row, col):
    y = EXT_INTERFACE * EXT_V_SCALE_Y * ((np.asarray(row) + EXT_PX_OFFSET_Y) * 2 * EXT_MAXV_Y / EXT_NPX_Y - EXT_MAXV_Y)
    x = EXT_INTERFACE * EXT_V_SCALE_X * ((np.asarray(col) + EXT_PX_OFFSET_X) * 2 * EXT_MAXV_X / EXT_NPX_X - EXT_MAXV_X)
    return y, x


def ext_scan_pixels(p):
    """Frame pixel (row, col) of every scan position, shape (ny, nx + flyback_nx); as extscan.scan_pixels."""
    step = p["fov_fraction"] * EXT_NPX_Y / p["ny"]
    rows = EXT_NPX_Y / 2 + (np.arange(p["ny"]) - p["ny"] / 2) * step
    cols = EXT_NPX_X / 2 + (np.arange(p["nx"]) - p["nx"] / 2) * step
    cols = np.concatenate([np.full(p["flyback_nx"], cols[0]), cols])
    return np.meshgrid(rows, cols, indexing="ij")


def ext_scan_voltages(p):
    r, c = ext_scan_pixels(p)
    vy, vx = ext_px_to_volt(r, c)
    return np.repeat(np.vstack([vy.ravel(), vx.ravel()]), p["samples_per_pixel"], axis=1)


def ext_to_images(data, p):
    d = np.asarray(data, np.float64).reshape(data.shape[0], p["ny"], p["nx"] + p["flyback_nx"], p["samples_per_pixel"])
    return d[:, :, p["flyback_nx"]:, p["discard_samples"]:].mean(axis=-1)


def ext_params(n=256, dwell_s=EXT_MIN_DWELL_S, fov_fraction=1.0):
    """Scan settings in the EDMORE-sem twin's names: n x n points over fov_fraction of the 768-px frame height."""
    dwell_s = max(float(dwell_s), 2.0 / EXT_AI_MAX_AGGREGATE)
    spp = int(max(1, min(4, math.floor(dwell_s * EXT_AI_MAX_AGGREGATE / len(EXT_INPUTS) + 1e-9))))
    return {"nx": int(n), "ny": int(n), "dwell_s": dwell_s, "samples_per_pixel": spp, "discard_samples": 1 if spp > 1 else 0,
            "flyback_nx": 4, "fov_fraction": float(fov_fraction), "rotation_deg": 0.0}

ERR = {1000: "GET_TRANSLATE_FAIL", 1001: "GET_AP_FAIL", 1002: "GET_DP_FAIL", 1003: "GET_BAD_PARAMETER",
       1004: "SET_TRANSLATE_FAIL", 1005: "SET_STATE_FAIL", 1006: "SET_FLOAT_FAIL", 1007: "SET_FLOAT_LIMIT_LOW",
       1008: "SET_FLOAT_LIMIT_HIGH", 1009: "SET_BAD_VALUE", 1010: "SET_BAD_PARAMETER", 1011: "EXEC_TRANSLATE_FAIL",
       1012: "EXEC_CMD_FAIL", 1015: "EXEC_BAD_COMMAND", 1016: "GRAB_FAIL", 1017: "GET_STAGE_FAIL",
       1018: "MOVE_STAGE_FAIL", 1019: "NOT_INITIALISED", 1022: "GET_LIMITS_FAIL", 1025: "NOT_LICENSED",
       1026: "NOT_IMPLEMENTED", 1032: "PARAMETER_IS_DISABLED", 2027: "REMOTING_NOT_CONFIGURED",
       2028: "REMOTING_CONNECT_ERROR", 2029: "REMOTING_CONNECT_ERROR", 2030: "REMOTING_EMSERVER_NOT_RUNNING",
       2031: "REMOTING_NO_USER_LOGGED_IN"}

# Every name the twin knows (sem_twin/catalog.py) and the ones the GeminiSEM answered on 2026-11-18 or that are worth
# asking about. Reading a name the SEM does not know only returns an error code.
AP_NAMES = ["AP_MAG", "AP_WD", "AP_MANUALKV", "AP_ACTUALKV", "AP_IPROBE", "AP_APERTURESIZE", "AP_STIG_X", "AP_STIG_Y",
            "AP_SCANROTATION", "AP_CHAMBER_PRESSURE", "AP_HP_TARGET", "AP_CC_PRESSURE", "AP_PIXEL_SIZE", "AP_WIDTH",
            "AP_HEIGHT", "AP_BRIGHTNESS", "AP_CONTRAST", "AP_BEAMSHIFT_X", "AP_BEAMSHIFT_Y", "AP_APERTURE_ALIGN_X",
            "AP_APERTURE_ALIGN_Y", "AP_STIG_ALIGN_X", "AP_STIG_ALIGN_Y", "AP_STAGE_AT_X", "AP_STAGE_AT_Y",
            "AP_STAGE_AT_Z", "AP_STAGE_AT_T", "AP_STAGE_AT_R", "AP_STAGE_AT_M", "AP_FRAME_TIME", "AP_LINE_TIME",
            "AP_PIXEL_DWELL", "AP_PROBE_SIZE", "AP_SYSTEM_VAC", "AP_COLUMN_VAC", "AP_FILAMENT_AGE", "AP_EXTCURRENT",
            "AP_GUNALIGN_X", "AP_GUNALIGN_Y", "AP_BEAM_OFFSET_X", "AP_BEAM_OFFSET_Y", "AP_TILT_ANGLE",
            "AP_SPOT", "AP_SCM", "AP_SPECIMEN_CURRENT", "AP_FOCUS", "AP_ZOOM_FACTOR", "AP_RED_RASTER_POSN_X",
            "AP_RED_RASTER_POSN_Y", "AP_RED_RASTER_W", "AP_RED_RASTER_H", "AP_NOISE_REDUCTION", "AP_FRAME_AVERAGE_COUNT",
            "AP_LINE_INT_COUNT", "AP_STAGE_LOW_X", "AP_STAGE_HIGH_X", "AP_STAGE_LOW_Y", "AP_STAGE_HIGH_Y",
            "AP_STAGE_LOW_Z", "AP_STAGE_HIGH_Z", "AP_STAGE_LOW_T", "AP_STAGE_HIGH_T", "AP_STAGE_LOW_R",
            "AP_STAGE_HIGH_R", "AP_STAGE_LOW_M", "AP_STAGE_HIGH_M", "AP_HIGHCURRENT"]
DP_NAMES = ["DP_RUNUPSTATE", "DP_VACUUM", "DP_VACSTATUS", "DP_VAC_MODE", "DP_VP_SYSTEM", "DP_CAPCC_FITTED",
            "DP_CC_STATUS", "DP_HIGH_CURRENT", "DP_APERTURE", "DP_IMAGE_STORE", "DP_FREEZE_ON", "DP_FROZEN",
            "DP_SCANRATE", "DP_SCAN_ROT", "DP_BEAM_BLANKING", "DP_BEAM_BLANKED", "DP_EXT_SCAN_CONTROL",
            "DP_EXT_SCAN_SELECT", "DP_AUTO_FUNCTION", "DP_AUTO_FN_STATUS", "DP_STAGE_IS", "DP_DETECTOR_TYPE",
            "DP_DETECTOR_CHANNEL", "DP_STAGE_INIT", "DP_STAGE_TOUCH", "DP_COLUMN_TYPE", "DP_OPERATING_MODE",
            "DP_X_LIMIT_HIT", "DP_Y_LIMIT_HIT", "DP_Z_LIMIT_HIT", "DP_T_LIMIT_HIT", "DP_R_LIMIT_HIT", "DP_M_LIMIT_HIT",
            "DP_EHT_VAC_READY", "DP_AUTO_VIDEO", "DP_WOBBLE", "DP_WOBBLE_SPEED", "DP_SCAN_MODE", "DP_NOISE_REDUCTION",
            "DP_ZOOM", "DP_DISPLAY_MODE", "DP_MAG_TABLE", "DP_TILTED", "DP_TILT_CORRECTION", "DP_DYNAMIC_FOCUS",
            "DP_STAGE_TYPE", "DP_HV_STATE", "DP_GUN_TYPE", "DP_OPTICAL_MODE", "DP_SCAN_SPEED", "DP_STIG_ALIGN",
            "DP_BEAM_BOOSTER"]
SV_NAMES = ["SV_VERSION", "SV_SERIAL_NUMBER", "SV_USER_NAME", "SV_IMAGE_PATH", "SV_INSTRUMENT_ID"]
LIMIT_NAMES = ["AP_MAG", "AP_WD", "AP_MANUALKV", "AP_IPROBE", "AP_STIG_X", "AP_STIG_Y", "AP_SCANROTATION",
               "AP_BRIGHTNESS", "AP_CONTRAST", "AP_BEAMSHIFT_X", "AP_BEAMSHIFT_Y", "AP_APERTURE_ALIGN_X",
               "AP_APERTURE_ALIGN_Y", "AP_STIG_ALIGN_X", "AP_STIG_ALIGN_Y", "AP_HP_TARGET", "AP_CC_PRESSURE",
               "AP_SPOT", "AP_ZOOM_FACTOR"]
# read with every image
SNAP_AP = ["AP_MAG", "AP_WD", "AP_MANUALKV", "AP_ACTUALKV", "AP_IPROBE", "AP_APERTURESIZE", "AP_STIG_X", "AP_STIG_Y",
           "AP_SCANROTATION", "AP_BRIGHTNESS", "AP_CONTRAST", "AP_BEAMSHIFT_X", "AP_BEAMSHIFT_Y",
           "AP_APERTURE_ALIGN_X", "AP_APERTURE_ALIGN_Y", "AP_STIG_ALIGN_X", "AP_STIG_ALIGN_Y", "AP_WIDTH",
           "AP_PIXEL_SIZE", "AP_FRAME_TIME", "AP_LINE_TIME"]
SNAP_DP = ["DP_SCAN_ROT", "DP_SCANRATE", "DP_IMAGE_STORE", "DP_DETECTOR_TYPE", "DP_APERTURE", "DP_HIGH_CURRENT",
           "DP_BEAM_BLANKING", "DP_FREEZE_ON"]
DETECTOR_CANDIDATES = ["InLens", "SE2", "ESB", "AsB", "HDAsB", "BSD", "aBSD", "HDBSD", "STEM", "aSTEM", "SE1", "VPSE",
                       "C2D", "CL", "EsB"]

# Windows every write is checked against. Relative ones are +- around the value at the start of the run.
DEFAULT_CONFIG = {
    "wd_rel_m": 0.6e-3,             # focus changes: start +- 0.6 mm
    "wd_min_m": 1.0e-3,             # never below 1 mm
    "mag_max": 2.0e6,
    "stig_abs_pct": 40.0,
    "align_rel_pct": 25.0,          # aperture / stigmator centring: start +- 25 %
    "beamshift_abs_pct": 40.0,
    "stage_xy_rel_m": 1.5e-3,       # x / y: start +- 1.5 mm
    "stage_z_down_m": 0.5e-3,       # z: only DOWN (away from the lens), at most 0.5 mm
    "stage_r_rel_deg": 10.0,
    "kv_min": 500.0, "kv_max": 30000.0,
    "max_frame_s": 25.0,            # never wait for a frame longer than this (scan rate tests stop there)
}


def code_text(code):
    return "OK" if code == 0 else "%s API_E_%s" % (code, ERR.get(code, "?"))


def _unpack(result):
    if isinstance(result, (tuple, list)):
        return result[0], tuple(result[1:])
    return result, ()


def _plain(v):
    if hasattr(v, "item") and not isinstance(v, (str, bytes)):
        try:
            return v.item()
        except Exception:
            return v
    return v


def _jsonable(v):
    if isinstance(v, dict):
        return {str(k): _jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_jsonable(x) for x in v]
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (np.floating,)):
        return float(v)
    if isinstance(v, np.ndarray):
        return v.tolist()
    if isinstance(v, float) and not math.isfinite(v):
        return None
    if v is None or isinstance(v, (str, int, float, bool)):
        return v
    return repr(v)


class TwinControl:
    """Minimal client of the SEM twin's EM API (JSON lines over TCP), so this file needs nothing from the repository."""

    def __init__(self, host="127.0.0.1", port=8300, timeout=300.0):
        self._sock = socket.create_connection((host, int(port)), timeout=timeout)
        self._file = self._sock.makefile("rwb")
        self._id = 0

    def _call(self, method, *args):
        self._id += 1
        self._file.write((json.dumps({"id": self._id, "method": method, "args": list(args)}) + "\n").encode())
        self._file.flush()
        res = json.loads(self._file.readline())
        if "error" in res:
            raise RuntimeError(res["error"])
        r = res["result"]
        return tuple(r) if isinstance(r, list) else r

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        return lambda *a: self._call(name, *a)


class Refused(Exception):
    """A write this notebook does not send (outside its window, or its switch is off)."""


class Session:
    def __init__(self, target, out_dir, allow, cfg=None, twin_host="127.0.0.1", twin_port=8300, keep_tif=False,
                 log=print, acquire="external"):
        if acquire not in ("external", "grab"):
            raise ValueError("acquire must be 'external' (NI card, as EDMORE-sem) or 'grab' (SmartSEM Grab)")
        self.acquire = acquire
        self.ext = ext_params()           # current external-scan settings (set by imaging())
        self.ext_open_now = False
        self.ext_original = {}            # SmartSEM state before the first hand-over
        self.target = target
        self.is_twin = target == "twin"
        self.allow = dict(allow)
        self.cfg = dict(DEFAULT_CONFIG, **(cfg or {}))
        self.keep_tif = keep_tif
        self.log = log
        stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        self.name = "semcal_%s_%s" % ("twin" if self.is_twin else "sem", stamp)
        self.dir = Path(out_dir).resolve() / self.name
        self.img_dir = self.dir / "images"
        self.img_dir.mkdir(parents=True, exist_ok=True)
        self.calls = []
        self.images = []
        self.sections = {}
        self.errors = []
        self.original = {}          # name -> value before this run first wrote it
        self.missing = set()        # names this SEM does not know
        self._shape = {}            # method -> argument shape that works
        self._n = 0
        self.frame_time_unit = None
        self.store_names = None     # index -> "W*H" text, from section stores_rates
        if self.is_twin:
            self.control = TwinControl(twin_host, twin_port)
        elif target == "microscope":
            import pythoncom
            import win32com.client
            pythoncom.CoInitialize()
            self._pythoncom, self._win32 = pythoncom, win32com.client
            self.control = win32com.client.Dispatch("CZ.EMApiCtrl.1")
        else:
            raise ValueError("target must be 'twin' or 'microscope'")
        code = self._call("InitialiseRemoting")
        if code not in (0, None):
            raise RuntimeError("InitialiseRemoting -> %s (SmartSEM running, user logged in?)" % code_text(code))
        self.meta = {"semcal_version": VERSION, "target": target, "started": stamp, "host": platform.node(),
                     "python": platform.python_version(), "numpy": np.__version__, "allow": self.allow, "cfg": self.cfg,
                     "acquire": acquire}
        if acquire == "external":
            self.meta["ext_calibration"] = {
                "npx": [EXT_NPX_Y, EXT_NPX_X], "v_scale": [EXT_V_SCALE_Y, EXT_V_SCALE_X],
                "px_offset": [EXT_PX_OFFSET_Y, EXT_PX_OFFSET_X], "maxv": [EXT_MAXV_Y, EXT_MAXV_X],
                "interface": EXT_INTERFACE, "inputs": EXT_DETECTORS, "ai_range_v": EXT_AI_RANGE,
                "png": "16-bit PNG, volts = value / %.6f - %g" % (EXT_PNG_SCALE, EXT_AI_RANGE),
                "source": "EDMORE-sem plugin-sem/twin/sem_twin/extscan.py, extscan_hw.py"}
        self.start = {}

    # ------------------------------------------------------------------ raw calls (all logged)
    def _call(self, method, *args):
        t = time.time()
        try:
            r = getattr(self.control, method)(*args)
        except Exception as ex:
            self.calls.append({"t": t, "m": method, "a": [_plain(a) for a in args], "exc": str(ex)[:300]})
            raise
        code, rest = _unpack(r)
        rest = [_plain(x) for x in rest]
        self.calls.append({"t": t, "dt": round(time.time() - t, 4), "m": method,
                           "a": [_jsonable(_plain(getattr(a, "value", a))) for a in args], "code": _plain(code),
                           "r": _jsonable(rest)})
        return r

    def _read(self, method, *shapes):
        """READ calls: the argument shape the control wants differs (Get(name) / Get(name, 0)); keep the one that works."""
        order = list(shapes)
        if method in self._shape:
            order.sort(key=lambda s: len(s) != self._shape[method])
        last = None
        for args in order:
            try:
                code, rest = _unpack(self._call(method, *args))
                self._shape[method] = len(args)
                return code, rest
            except Exception as ex:
                last = ex
        raise last

    def raw_get(self, name):
        code, rest = self._read("Get", (name, 0), (name,)) if self.is_twin else self._read("Get", (name,), (name, 0))
        return int(code), (_plain(rest[0]) if rest else None)

    def get(self, name):
        code, v = self.raw_get(name)
        if code:
            raise RuntimeError("Get %s: %s" % (name, code_text(code)))
        return v

    def fget(self, name):
        return float(self.get(name))

    def try_get(self, name):
        if name in self.missing:
            return None
        try:
            code, v = self.raw_get(name)
        except Exception:
            self.missing.add(name)
            return None
        if code:
            self.missing.add(name)
            return None
        return v

    def limits(self, name):
        try:
            code, rest = self._read("GetLimits", (name,), (name, 0, 0))
        except Exception:
            return None
        if code or len(rest) < 2:
            return None
        return float(rest[0]), float(rest[1])

    def stage(self):
        code, rest = self._read("GetStagePosition", (), (0, 0, 0, 0, 0, 0))
        if code:
            raise RuntimeError("GetStagePosition: %s" % code_text(code))
        return dict(zip(AXES, (float(v) for v in rest)))

    # ------------------------------------------------------------------ writes (checked)
    def _window(self, name):
        c, s = self.cfg, self.start
        if name == "AP_WD":
            w0 = s.get("AP_WD", 5e-3)
            return max(c["wd_min_m"], w0 - c["wd_rel_m"]), w0 + c["wd_rel_m"]
        if name == "AP_MAG":
            return 1.0, c["mag_max"]
        if name in ("AP_STIG_X", "AP_STIG_Y"):
            return -c["stig_abs_pct"], c["stig_abs_pct"]
        if name in ("AP_APERTURE_ALIGN_X", "AP_APERTURE_ALIGN_Y", "AP_STIG_ALIGN_X", "AP_STIG_ALIGN_Y"):
            v0 = float(s.get(name) or 0.0)
            return v0 - c["align_rel_pct"], v0 + c["align_rel_pct"]
        if name in ("AP_BEAMSHIFT_X", "AP_BEAMSHIFT_Y"):
            return -c["beamshift_abs_pct"], c["beamshift_abs_pct"]
        if name in ("AP_BRIGHTNESS", "AP_CONTRAST"):
            return 0.0, 100.0
        if name == "AP_SCANROTATION":
            return -10.0, 370.0
        if name == "AP_MANUALKV":
            return c["kv_min"], c["kv_max"]
        return None

    SWITCH = {"AP_MANUALKV": "kv", "DP_APERTURE": "aperture", "DP_HIGH_CURRENT": "aperture",
              "AP_APERTURE_ALIGN_X": "alignment", "AP_APERTURE_ALIGN_Y": "alignment",
              "AP_STIG_ALIGN_X": "alignment", "AP_STIG_ALIGN_Y": "alignment",
              "AP_BEAMSHIFT_X": "beam_shift", "AP_BEAMSHIFT_Y": "beam_shift", "DP_DETECTOR_TYPE": "detector"}
    WRITABLE = {"AP_MAG", "AP_WD", "AP_STIG_X", "AP_STIG_Y", "AP_SCANROTATION", "AP_BRIGHTNESS", "AP_CONTRAST",
                "DP_SCAN_ROT", "DP_IMAGE_STORE", "DP_FREEZE_ON", "DP_BEAM_BLANKING"} | set(SWITCH)

    def _send1(self, name, value):
        if not self.is_twin and isinstance(value, (int, float)) and not isinstance(value, bool):
            value = self._win32.VARIANT(self._pythoncom.VT_R4, float(value))      # SI value as a 4-byte float
        return int(_unpack(self._call("Set", name, value))[0])

    def _send(self, name, value):
        """Set; a state given as text ('On', '1') that is refused is tried once more as its number."""
        code = self._send1(name, value)
        if code and isinstance(value, str):
            alt = {"off": 0, "on": 1, "no": 0, "yes": 1}.get(value.strip().lower())
            if alt is None:
                alt = _float(value)
            if alt is not None:
                code = self._send1(name, float(alt))
        return code

    def set(self, name, value, check=True):
        """Write one parameter; returns the value read back. Refused (not sent) outside the window / switch."""
        if name not in self.WRITABLE:
            raise Refused("%s is not on this notebook's write list" % name)
        sw = self.SWITCH.get(name, "writes")
        if not self.allow.get(sw, False) or not self.allow.get("writes", False):
            raise Refused("%s: switch ALLOW[%r] is off" % (name, sw))
        if isinstance(value, (int, float)) and not isinstance(value, bool) and name.startswith("AP_"):
            value = float(value)
            win, api = self._window(name), self.limits(name)
            for lo_hi in (win, api):
                if lo_hi and not (lo_hi[0] - 1e-9 * max(1, abs(lo_hi[0])) <= value <= lo_hi[1] + 1e-9 * max(1, abs(lo_hi[1]))):
                    raise Refused("%s = %g outside %s" % (name, value, lo_hi))
        if name not in self.original:
            code, before = self.raw_get(name)
            if code == 0:
                self.original[name] = before
        code = self._send(name, value)
        if code:
            raise RuntimeError("Set %s = %r -> %s" % (name, value, code_text(code)))
        return self.try_get(name)

    def try_set(self, name, value):
        try:
            return self.set(name, value), None
        except Refused as ex:
            return None, "refused: %s" % ex
        except Exception as ex:
            return None, str(ex)

    def execute(self, cmd):
        low = {"CMD_FREEZE_ALL", "CMD_UNFREEZE_ALL", "CMD_MODE_NORMAL", "CMD_AUTO_FOCUS_FINE", "CMD_ABORT_AUTO",
               "CMD_STAGE_ABORT"} | {"CMD_SCANRATE%d" % i for i in range(16)}
        if cmd not in low:
            raise Refused("%s is not on this notebook's command list" % cmd)
        if cmd.startswith("CMD_SCANRATE") or cmd == "CMD_AUTO_FOCUS_FINE":
            if not self.allow.get("writes"):
                raise Refused("%s: ALLOW['writes'] is off" % cmd)
            if cmd.startswith("CMD_SCANRATE") and "DP_SCANRATE" not in self.original:
                self.original["DP_SCANRATE"] = self.try_get("DP_SCANRATE")
        code = int(_unpack(self._call("Execute", cmd))[0])
        if code:
            raise RuntimeError("Execute %s -> %s" % (cmd, code_text(code)))
        return code

    def scanrate(self, i):
        self.execute("CMD_SCANRATE%d" % int(i))

    def stage_idle(self):
        v = str(self.try_get("DP_STAGE_IS")).strip().lower()
        return v in ("idle", "0", "0.0", "none")

    def move(self, timeout=180.0, **axes):
        """Absolute stage move of some axes (metres, degrees). Returns (position after, seconds)."""
        if not self.allow.get("stage"):
            raise Refused("stage: ALLOW['stage'] is off")
        pos, s0, c = self.stage(), self.start["stage"], self.cfg
        goal = dict(pos)
        for a, v in axes.items():
            v = float(v)
            if a in ("x", "y") and abs(v - s0[a]) > c["stage_xy_rel_m"] + 1e-12:
                raise Refused("stage %s = %.6f m: more than %.1f mm from the start" % (a, v, c["stage_xy_rel_m"] * 1e3))
            if a == "z":
                if not self.allow.get("stage_z"):
                    raise Refused("stage z: ALLOW['stage_z'] is off")
                if v > s0["z"] + 1e-9 or v < s0["z"] - c["stage_z_down_m"] - 1e-9:
                    raise Refused("stage z = %.6f m: only down from the start, at most %.2f mm"
                                  % (v, c["stage_z_down_m"] * 1e3))
            if a == "r":
                if not self.allow.get("stage_r"):
                    raise Refused("stage r: ALLOW['stage_r'] is off")
                if abs(v - s0["r"]) > c["stage_r_rel_deg"]:
                    raise Refused("stage r = %.2f deg: more than %.0f deg from the start" % (v, c["stage_r_rel_deg"]))
            if a in ("t", "m"):
                raise Refused("stage %s is never moved by this notebook" % a)
            goal[a] = v
        if not self.stage_idle():
            raise Refused("stage busy")
        t0 = time.time()
        code = int(_unpack(self._call("MoveStage", *(goal[a] for a in AXES)))[0])
        if code:
            raise RuntimeError("MoveStage -> %s" % code_text(code))
        time.sleep(0.15)
        while not self.stage_idle():
            if str(self.try_get("DP_STAGE_TOUCH")).strip().lower() in ("yes", "1", "1.0"):
                self.execute("CMD_STAGE_ABORT")
                raise RuntimeError("stage touch alarm: stopped")
            if time.time() - t0 > timeout:
                self.execute("CMD_STAGE_ABORT")
                raise RuntimeError("stage move timed out: stopped")
            time.sleep(0.05)
        return self.stage(), time.time() - t0

    # ------------------------------------------------------------------ frames
    def frame_time_s(self):
        v = self.try_get("AP_FRAME_TIME")
        if v is None:
            return None
        return float(v) * (1e-3 if self.frame_time_unit == "ms" else 1.0)

    def detect_frame_time_unit(self):
        """SmartSEM gives AP_FRAME_TIME in ms (2026-11-18), the uncalibrated twin in s: time one frame to tell."""
        v = float(self.get("AP_FRAME_TIME"))
        self.set("DP_FREEZE_ON", 2)                       # End Frame
        self.execute("CMD_UNFREEZE_ALL")
        t0 = time.time()
        time.sleep(0.05)
        self.execute("CMD_FREEZE_ALL")
        while str(self.get("DP_FROZEN")).lower() != "frozen" and time.time() - t0 < 40:
            time.sleep(0.02)
        e = time.time() - t0
        self.frame_time_unit = "ms" if v > 5 * e + 3 else "s"
        self.log("AP_FRAME_TIME = %g, one frame took %.2f s -> unit %s" % (v, e, self.frame_time_unit))
        return {"AP_FRAME_TIME": v, "wall_s": e, "unit": self.frame_time_unit}

    def fresh_frame(self):
        """A complete frame taken after the last change: unfreeze, let one full frame pass, freeze at end of frame."""
        ft = self.frame_time_s() or 1.0
        if ft > self.cfg["max_frame_s"]:
            raise Refused("frame time %.1f s above max_frame_s" % ft)
        self.execute("CMD_UNFREEZE_ALL")
        t0 = time.time()
        time.sleep(ft * 1.05 + 0.15)
        self.execute("CMD_FREEZE_ALL")
        while str(self.get("DP_FROZEN")).strip().lower() != "frozen":
            if time.time() - t0 > 3 * ft + 15:
                raise RuntimeError("the scan did not freeze")
            time.sleep(0.03)
        return time.time() - t0

    def snapshot(self):
        snap = {}
        for n in SNAP_AP + SNAP_DP:
            v = self.try_get(n)
            if v is not None:
                snap[n] = _jsonable(v)
        try:
            snap["stage"] = self.stage()
        except Exception:
            pass
        return snap

    # ------------------------------------------------------------------ external scan (as EDMORE-sem)
    def _ni_blanker(self, blanked):
        """Fast blanker on the NI card: ctr2 -> PFI14, HIGH = blanked (extscan_hw.set_fast_blanker)."""
        if self.is_twin:
            self.control._call("TwinDaqBlanker", bool(blanked))
            return
        import nidaqmx
        from nidaqmx.constants import AcquisitionType, Level
        with nidaqmx.Task() as t:
            ch = t.co_channels.add_co_pulse_chan_time("%s/ctr2" % EXT_NI_DEV,
                                                      idle_state=Level.HIGH if blanked else Level.LOW,
                                                      initial_delay=0.0, low_time=1e-4, high_time=1e-4)
            ch.co_pulse_term = "/%s/PFI14" % EXT_NI_DEV
            t.timing.cfg_implicit_timing(sample_mode=AcquisitionType.FINITE, samps_per_chan=1)
            t.start()
            t.wait_until_done(timeout=3)
            t.stop()

    def _ni_park(self, vy, vx):
        if self.is_twin:
            try:
                self.control._call("TwinDaqPark", float(vy), float(vx))
            except Exception:
                pass
            return
        import nidaqmx
        with nidaqmx.Task() as t:
            t.ao_channels.add_ao_voltage_chan("%s/ao0:1" % EXT_NI_DEV, min_val=-EXT_AO_MAX, max_val=EXT_AO_MAX)
            t.write([float(vy), float(vx)])

    def _ni_scan(self, volts, rate):
        """One frame: (2, N) volts out (y, x), (2, N) volts back from ai0 / ai1 (extscan_hw.HardwareRig.scan)."""
        v = np.ascontiguousarray(volts, dtype=np.float64)
        n = v.shape[1]
        if np.abs(v).max() > EXT_AO_MAX or rate * len(EXT_INPUTS) > EXT_AI_MAX_AGGREGATE * 1.0001:
            raise Refused("external scan outside the card's limits")
        if self.is_twin:
            import base64
            blob = base64.b64encode(np.ascontiguousarray(v, dtype=np.float32).tobytes()).decode()
            res = self.control._call("TwinDaqScan", blob, float(rate), list(EXT_INPUTS))
            return np.frombuffer(base64.b64decode(res["data_b64"]), dtype=np.float32).reshape(res["shape"]).astype(np.float64)
        import nidaqmx
        from nidaqmx.constants import AcquisitionType
        from nidaqmx.stream_readers import AnalogMultiChannelReader
        self._ni_park(v[0, 0], v[1, 0])
        time.sleep(1e-3)
        data = np.zeros((len(EXT_INPUTS), n))
        with nidaqmx.Task() as ai, nidaqmx.Task() as ao:
            ai.ai_channels.add_ai_voltage_chan(",".join("%s/%s" % (EXT_NI_DEV, k) for k in EXT_INPUTS),
                                               min_val=-EXT_AI_RANGE, max_val=EXT_AI_RANGE)
            ai.timing.cfg_samp_clk_timing(rate, sample_mode=AcquisitionType.FINITE, samps_per_chan=n)
            ao.ao_channels.add_ao_voltage_chan("%s/ao0:1" % EXT_NI_DEV, min_val=-EXT_AO_MAX, max_val=EXT_AO_MAX)
            ao.timing.cfg_samp_clk_timing(rate, source="/%s/ai/SampleClock" % EXT_NI_DEV,
                                          sample_mode=AcquisitionType.FINITE, samps_per_chan=n)
            ao.write(v, auto_start=False)
            ao.start()                                   # waits for the AI sample clock
            self._ni_blanker(False)
            try:
                ai.start()
                AnalogMultiChannelReader(ai.in_stream).read_many_sample(data, number_of_samples_per_channel=n,
                                                                        timeout=n / rate + 5)
                ao.wait_until_done(timeout=5)
            finally:
                self._ni_blanker(True)
        return data

    def ext_open(self):
        """Hand the scan to the external input (extscan_hw.HardwareRig.start): fast blanker closed, external scan
        on, Ext 1, unfreeze, slow blanker open. Not tracked by restore_all (that would switch it off after every
        section); ext_close() / finish() give SmartSEM its own scan back."""
        if self.ext_open_now:
            return
        if not self.allow.get("grab", False):
            raise Refused("image acquisition: ALLOW['grab'] is off")
        if not self.is_twin:
            import nidaqmx  # noqa: F401  (missing package: fail here, before SmartSEM is touched)
        if not self.ext_original:
            self.ext_original = {n: self.try_get(n) for n in ("DP_EXT_SCAN_CONTROL", "DP_EXT_SCAN_SELECT",
                                                              "DP_BEAM_BLANKED", "DP_FROZEN")}
            self.meta["ext_original"] = _jsonable(self.ext_original)
        self._ni_blanker(True)
        self.ext_open_now = True
        self._send("DP_EXT_SCAN_CONTROL", "On")
        self._send("DP_EXT_SCAN_SELECT", "Ext 1")
        self._call("Execute", "CMD_UNFREEZE_ALL")
        self._send("DP_BEAM_BLANKED", "No")
        self.log("  external scan on (NI card %s), slow blanker open, fast blanker closed between frames"
                 % ("twin" if self.is_twin else EXT_NI_DEV))

    def ext_close(self):
        """SmartSEM's own scan back, live (extscan_hw._hand_back): fast blanker released, beam parked at the centre,
        external scan off, slow blanker open, unfreeze; each value read back and tried again. No CMD_FREEZE_ALL."""
        if not self.ext_open_now:
            return []
        problems = []
        for name, fn in (("park", lambda: self._ni_park(*ext_px_to_volt(EXT_NPX_Y / 2, EXT_NPX_X / 2))),
                         ("fast blanker", lambda: self._ni_blanker(False))):
            try:
                fn()
            except Exception as ex:
                problems.append("%s: %s" % (name, str(ex).splitlines()[0]))
        want = (("DP_EXT_SCAN_CONTROL", "off", lambda: self._send("DP_EXT_SCAN_CONTROL", "Off")),
                ("DP_BEAM_BLANKED", "no", lambda: self._send("DP_BEAM_BLANKED", "No")),
                ("DP_FROZEN", "live", lambda: self._call("Execute", "CMD_UNFREEZE_ALL")))
        for attempt in range(4):
            todo = [w for w in want if str(self.try_get(w[0])).strip().lower() != w[1]]
            if not todo:
                break
            for name, _, fn in todo:
                try:
                    fn()
                except Exception as ex:
                    problems.append("%s: %s" % (name, str(ex).splitlines()[0]))
                time.sleep(0.3)
            time.sleep(0.5 * (attempt + 1))
        self.missing.discard("DP_FROZEN")
        left = ["%s is %s" % (n, self.try_get(n)) for n, v, _ in want if str(self.try_get(n)).strip().lower() != v]
        if left:
            problems.append("SmartSEM did not take: " + ", ".join(left))
        self.ext_open_now = False
        self.log("  external scan off, SmartSEM's own scan live" + (" (problems: %s)" % problems if problems else ""))
        return problems

    def ext_grab(self, label, section, extra=None, blanked=False):
        """One external-scan frame with self.ext; both detectors saved as 16-bit PNG (fixed volt scale).
        Returns (InLens image in volts, record)."""
        self.ext_open()
        p = dict(self.ext)
        r, c = ext_scan_pixels(p)
        if r.min() < -0.5 or r.max() > EXT_NPX_Y + 0.5 or c.min() < -0.5 or c.max() > EXT_NPX_X + 0.5:
            raise Refused("external scan leaves the frame")
        rate = p["samples_per_pixel"] / p["dwell_s"]
        volts = ext_scan_voltages(p)
        frame_s = volts.shape[1] / rate
        if frame_s > self.cfg["max_frame_s"]:
            raise Refused("external frame %.1f s above max_frame_s" % frame_s)
        self._n += 1
        base = "%04d_%s" % (self._n, label)
        field = _float(self.try_get("AP_WIDTH"))
        if blanked:
            self._send("DP_BEAM_BLANKED", "Yes")
        t0 = time.time()
        try:
            data = self._ni_scan(volts, rate)
        finally:
            if blanked:
                self._send("DP_BEAM_BLANKED", "No")
        scan_s = time.time() - t0
        images = ext_to_images(data, p)
        files, stats = {}, {}
        for k, key in enumerate(EXT_INPUTS):
            det = EXT_DETECTORS[key]
            img16 = np.clip((images[k] + EXT_AI_RANGE) * EXT_PNG_SCALE + 0.5, 0, 65535).astype(np.uint16)
            name = base + ("" if k == 0 else "_" + det) + ".png"
            Image.fromarray(img16).save(self.img_dir / name, optimize=False, compress_level=6)
            files[det] = "images/" + name
            stats[det] = {"mean": float(images[k].mean()), "std": float(images[k].std()),
                          "min": float(images[k].min()), "max": float(images[k].max())}
        arr = images[0]
        pixel_m = field / EXT_NPX_X * p["fov_fraction"] * EXT_NPX_Y / p["ny"] if field else None
        rec = {"file": files["InLens"], "files": files, "label": label, "section": section, "t": t0, "grab_s": scan_s,
               "frame_wait_s": None, "shape": list(arr.shape), "dtype": "volts (png uint16)",
               "mean": stats["InLens"]["mean"], "std": stats["InLens"]["std"], "stats": stats,
               "ext": {"params": p, "rate_hz": rate, "frame_s": frame_s, "field_m": field, "pixel_m": pixel_m,
                       "blanked": bool(blanked), "volts_y": [float(volts[0].min()), float(volts[0].max())],
                       "volts_x": [float(volts[1].min()), float(volts[1].max())]},
               "state": self.snapshot(), "extra": _jsonable(extra or {})}
        self.images.append(rec)
        return arr, rec

    def grab(self, label, section, extra=None, fresh=True, region=(0, 0, 1024, 768, 0)):
        """One image: a fresh frame, Grab to a file in the bundle, the state read back. Returns (array, record).
        With acquire='external' (default) the frame comes from the external scan (ext_grab), not from Grab."""
        if self.acquire == "external":
            return self.ext_grab(label, section, extra)
        if not self.allow.get("grab"):
            raise Refused("Grab: ALLOW['grab'] is off")
        self._n += 1
        base = "%04d_%s" % (self._n, label)
        tif = self.img_dir / (base + ".tif")
        t_frame = self.fresh_frame() if fresh else None
        t0 = time.time()
        code = int(_unpack(self._call("Grab", *region[:5], str(tif)))[0])
        if code:
            raise RuntimeError("Grab -> %s" % code_text(code))
        for _ in range(100):
            if tif.exists() and tif.stat().st_size > 0:
                break
            time.sleep(0.05)
        pic = Image.open(tif)
        zeiss = None
        try:
            tag = pic.tag_v2.get(34118)                    # SmartSEM writes all its parameters into this TIFF tag
            zeiss = tag if isinstance(tag, str) else (tag.decode("latin-1", "replace") if tag else None)
        except Exception:
            pass
        arr = np.array(pic)
        if arr.ndim == 3:
            arr = arr[..., 0]
        if arr.dtype == np.uint8:
            out = self.img_dir / (base + ".png")
            Image.fromarray(arr).save(out, optimize=False, compress_level=6)
        else:
            out = self.img_dir / (base + ".npy")
            np.save(out, arr)
        if not self.keep_tif:
            try:
                pic.close()
                tif.unlink()
            except Exception:
                pass
        rec = {"file": "images/" + out.name, "label": label, "section": section, "t": t0, "grab_s": time.time() - t0,
               "frame_wait_s": t_frame, "shape": list(arr.shape), "dtype": str(arr.dtype),
               "mean": float(arr.mean()), "std": float(arr.std()), "region": list(region),
               "state": self.snapshot(), "extra": _jsonable(extra or {})}
        if zeiss:
            rec["zeiss_tag"] = zeiss
        self.images.append(rec)
        return arr, rec

    # ------------------------------------------------------------------ store / rate helpers
    def store_index(self, text):
        """Index of a store resolution such as '512*384' (from the table section stores_rates read)."""
        key = text.replace(" ", "")
        for i, s in (self.store_names or {}).items():
            if str(s).replace(" ", "") == key:
                return int(i)
        return None

    def use_store(self, text):
        i = self.store_index(text)
        if i is None:
            raise RuntimeError("store %s not known on this SEM" % text)
        self.set("DP_IMAGE_STORE", i)

    def rate_for(self, frame_s, store=None):
        """The scan rate whose frame time is closest to frame_s (seconds) at the current store."""
        table = self.sections.get("stores_rates", {}).get("data", {}).get("frame_time", {})
        cur = str(store or self.get("DP_IMAGE_STORE")).replace(" ", "")
        best = None
        for row in table.get(cur, []):
            ft = row.get("frame_s")
            if ft and (best is None or abs(math.log(ft / frame_s)) < abs(math.log(best[1] / frame_s))):
                best = (row["rate"], ft)
        return best[0] if best else None

    # ------------------------------------------------------------------ sections
    def begin(self):
        """Read the start state (every window is relative to it) and switch freeze to End Frame."""
        st = {}
        for n in AP_NAMES + DP_NAMES:
            v = self.try_get(n)
            if v is not None:
                st[n] = _jsonable(v)
        st["stage"] = self.stage()
        self.start = st
        self.meta["sv"] = {n: _jsonable(self.try_get(n)) for n in SV_NAMES}
        self.meta["start"] = st
        if not self.is_twin:
            for n in ("SV_USER_NAME",):
                self.meta["sv"][n] = "(not stored)"
        if self.acquire == "external":
            # no freeze test: freezing after an external scan could not be undone on this SEM (2026-11-18).
            # SmartSEM gives AP_FRAME_TIME in ms (seen 2026-11-18); the twin in s.
            self.frame_time_unit = "s" if self.is_twin else "ms"
            self.meta["frame_time_unit"] = {"unit": self.frame_time_unit, "from": "known (no freeze in external mode)"}
        elif self.allow.get("writes"):
            self.meta["frame_time_unit"] = self.detect_frame_time_unit()     # before any frame is waited for
        self.log("start: %s kV, mag %s, WD %.3f mm, %s, store %s, scan rate %s" % (
            _fmt(float(st.get("AP_MANUALKV", 0)) / 1e3), _fmt(st.get("AP_MAG")), float(st.get("AP_WD", 0)) * 1e3,
            st.get("DP_DETECTOR_TYPE"), st.get("DP_IMAGE_STORE"), st.get("DP_SCANRATE")))
        return st

    def run(self, name, fn, *args, **kw):
        """Run one section: its data and errors go into the bundle; what it changed is restored afterwards."""
        t0 = time.time()
        self.log("=== %s" % name)
        sec = {"started": t0, "data": {}, "notes": []}
        self.sections[name] = sec
        try:
            fn(self, sec["data"], sec["notes"], *args, **kw)
            sec["ok"] = True
        except Refused as ex:
            sec["ok"] = False
            sec["refused"] = str(ex)
            self.log("  refused: %s" % ex)
        except KeyboardInterrupt:
            sec["ok"] = False
            sec["error"] = "interrupted"
            self.log("  interrupted - restoring")
            self.ext_close()
            self.restore_all(stage=True)
            self.save()
            raise
        except Exception as ex:
            sec["ok"] = False
            sec["error"] = "%s: %s" % (type(ex).__name__, ex)
            sec["traceback"] = traceback.format_exc()
            self.errors.append({"section": name, "error": sec["error"]})
            self.log("  ERROR %s (the section's changes are restored; the run goes on)" % sec["error"])
        finally:
            try:
                self.restore_all(stage=kw.get("restore_stage", True), quiet=True)
            except Exception as ex:
                sec.setdefault("notes", []).append("restore after section: %s" % ex)
                self.log("  restore problem: %s" % ex)
            sec["seconds"] = time.time() - t0
            self.save()
        self.log("    %s in %.0f s, %d images so far" % ("ok" if sec.get("ok") else "not complete", sec["seconds"],
                                                         len(self.images)))
        return sec

    ORDER = ["DP_HIGH_CURRENT", "DP_APERTURE", "AP_MANUALKV", "DP_DETECTOR_TYPE", "DP_IMAGE_STORE", "DP_SCANRATE",
             "AP_MAG", "AP_WD", "AP_STIG_X", "AP_STIG_Y", "AP_APERTURE_ALIGN_X", "AP_APERTURE_ALIGN_Y",
             "AP_STIG_ALIGN_X", "AP_STIG_ALIGN_Y", "AP_BEAMSHIFT_X", "AP_BEAMSHIFT_Y", "DP_SCAN_ROT", "AP_SCANROTATION",
             "AP_BRIGHTNESS", "AP_CONTRAST", "DP_BEAM_BLANKING", "DP_FREEZE_ON"]

    def restore_all(self, stage=True, quiet=False):
        """Everything this run changed back to its value at the first write (and the stage to the start)."""
        problems = []
        for name in self.ORDER + sorted(set(self.original) - set(self.ORDER)):
            if name not in self.original or self.original[name] is None:
                continue
            v0 = self.original[name]
            try:
                now = self.try_get(name)
                if name == "DP_SCANRATE":
                    if str(now) != str(v0):
                        self.execute("CMD_SCANRATE%d" % int(float(v0)))
                    continue
                if name == "DP_IMAGE_STORE":
                    i = self.store_index(str(v0))
                    if i is not None and str(now).replace(" ", "") != str(v0).replace(" ", ""):
                        self._send(name, i)
                    continue
                if name == "DP_FREEZE_ON":
                    continue                      # left at End Frame until the end (restored by finish())
                if isinstance(v0, (int, float)) and not isinstance(v0, bool):
                    if now is None or not math.isclose(float(now), float(v0), rel_tol=1e-6, abs_tol=1e-12):
                        self._send(name, float(v0))
                        if name == "AP_MANUALKV":
                            self._wait_kv(float(v0))
                elif str(now) != str(v0):
                    self._send(name, str(v0))
            except Exception as ex:
                problems.append("%s: %s" % (name, ex))
        if stage and "stage" in self.start:
            try:
                pos, s0 = self.stage(), self.start["stage"]
                if any(abs(pos[a] - s0[a]) > (1e-7 if a in "xyz" else 0.01) for a in ("x", "y", "z", "r")):
                    # z first back up only when it went down (it never goes above the start)
                    self.move(**{a: s0[a] for a in ("x", "y", "z", "r") if abs(pos[a] - s0[a]) > (1e-7 if a in "xyz" else 0.01)})
            except Exception as ex:
                problems.append("stage: %s" % ex)
        if problems and not quiet:
            self.log("restore problems: %s" % problems)
        return problems

    def _wait_kv(self, target, timeout=60.0):
        t0, series = time.time(), []
        while time.time() - t0 < timeout:
            v = self.try_get("AP_ACTUALKV")
            series.append((round(time.time() - t0, 3), _jsonable(v)))
            if v is not None and abs(float(v) - target) < max(5.0, 0.002 * target):
                break
            time.sleep(0.1)
        time.sleep(0.5)
        return series

    def finish(self):
        """Restore everything, put freeze-on back, unfreeze, save and zip the bundle. Returns the zip path."""
        problems = self.ext_close()
        if problems:
            self.meta["ext_close_problems"] = problems
        self.restore_all(stage=True)
        if "DP_FREEZE_ON" in self.original:
            try:
                v0 = self.original["DP_FREEZE_ON"]
                self._send("DP_FREEZE_ON", {"command": 0, "end line": 1, "end frame": 2}.get(str(v0).strip().lower(), v0))
            except Exception as ex:
                self.log("DP_FREEZE_ON not restored: %s" % ex)
        try:
            self.execute("CMD_UNFREEZE_ALL")
        except Exception:
            pass
        end = {n: _jsonable(self.try_get(n)) for n in SNAP_AP + SNAP_DP}
        end["stage"] = self.stage()
        self.meta["end"] = end
        self.meta["finished"] = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        diffs = []
        for n, v in end.items():
            v0 = self.start.get(n)
            if n == "stage" or v0 is None or v is None:
                continue
            if isinstance(v, float) and isinstance(v0, (int, float)):
                if not math.isclose(v, float(v0), rel_tol=1e-4, abs_tol=1e-9):
                    diffs.append((n, v0, v))
            elif str(v) != str(v0):
                diffs.append((n, v0, v))
        self.meta["end_differs_from_start"] = _jsonable(diffs)
        self.save()
        return self.zip(), diffs

    def save(self):
        doc = {"meta": self.meta, "sections": self.sections, "images": self.images, "errors": self.errors,
               "missing_names": sorted(self.missing), "original": self.original, "frame_time_unit": self.frame_time_unit,
               "store_names": self.store_names}
        tmp = self.dir / "bundle.json.tmp"
        tmp.write_text(json.dumps(_jsonable(doc), indent=1), encoding="utf-8")
        os.replace(tmp, self.dir / "bundle.json")
        with open(self.dir / "calls.jsonl", "w", encoding="utf-8") as f:
            for c in self.calls:
                f.write(json.dumps(_jsonable(c)) + "\n")

    def zip(self):
        z = self.dir.with_suffix(".zip")
        with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as zf:
            for p in sorted(self.dir.rglob("*")):
                if p.is_file():
                    zf.write(p, Path(self.name) / p.relative_to(self.dir))
        return z


def _fmt(v):
    try:
        return "%.6g" % float(v)
    except Exception:
        return str(v)


# ====================================================================== image measures (numpy only)
def sharpness(img):
    """Isotropic focus measure: the weakest of four directional gradient energies of a lightly smoothed image."""
    f = np.asarray(img, np.float64)
    f = (f[:-2, :-2] + f[1:-1, :-2] + f[2:, :-2] + f[:-2, 1:-1] + f[1:-1, 1:-1] + f[2:, 1:-1] + f[:-2, 2:]
         + f[1:-1, 2:] + f[2:, 2:]) / 9.0
    e = [((f[:, 1:] - f[:, :-1]) ** 2).mean(), ((f[1:, :] - f[:-1, :]) ** 2).mean(),
         ((f[1:, 1:] - f[:-1, :-1]) ** 2).mean() / 2, ((f[1:, :-1] - f[:-1, 1:]) ** 2).mean() / 2]
    return float(min(e))


def phase_shift(a, b, upsample=True):
    """Shift (dx, dy) in pixels that moves image a onto image b (content moved right / down = positive), and the
    correlation peak height (0..1, a confidence)."""
    a = np.asarray(a, np.float64)
    b = np.asarray(b, np.float64)
    h, w = min(a.shape[0], b.shape[0]), min(a.shape[1], b.shape[1])
    a, b = a[:h, :w], b[:h, :w]
    win = np.outer(np.hanning(h), np.hanning(w))
    A = np.fft.fft2((a - a.mean()) * win)
    B = np.fft.fft2((b - b.mean()) * win)
    R = B * np.conj(A)
    R /= np.abs(R) + 1e-12
    r = np.real(np.fft.ifft2(R))
    iy, ix = np.unravel_index(int(np.argmax(r)), r.shape)
    peak = float(r[iy, ix])

    def sub(c, m, n):
        if not upsample:
            return 0.0
        y0, y1, y2 = m
        d = y0 - 2 * y1 + y2
        return 0.5 * (y0 - y2) / d if d < 0 else 0.0

    dy = sub(iy, (r[(iy - 1) % h, ix], r[iy, ix], r[(iy + 1) % h, ix]), h)
    dx = sub(ix, (r[iy, (ix - 1) % w], r[iy, ix], r[iy, (ix + 1) % w]), w)
    sy = iy + dy
    sx = ix + dx
    if sy > h / 2:
        sy -= h
    if sx > w / 2:
        sx -= w
    return float(sx), float(sy), peak


_WEDGES = {}


def dir_energy(img, half_deg=12.0, band=(0.04, 0.3)):
    """Gradient energy of the frequencies within +-half_deg of 0, 45, 90, 135 deg (pixel frame: x right, y DOWN, as
    the twin's blur). Frequencies along one direction see only the blur along it, so each peaks through focus where
    the probe is narrowest in that direction (a line focus)."""
    f = img.astype(np.float64)
    h, w = f.shape
    key = (h, w, half_deg, band)
    if key not in _WEDGES:
        fy = np.fft.fftfreq(h)[:, None]
        fx = np.fft.fftfreq(w)[None, :]
        r = np.hypot(fx, fy)
        ang = np.degrees(np.arctan2(fy, fx)) % 180.0
        masks = []
        for t in (0.0, 45.0, 90.0, 135.0):
            d = np.abs((ang - t + 90.0) % 180.0 - 90.0)
            masks.append((d <= half_deg) & (r >= band[0]) & (r <= band[1]))
        win = np.outer(np.hanning(h), np.hanning(w))
        _WEDGES[key] = (masks, r ** 2, win)
    masks, r2, win = _WEDGES[key]
    P = np.abs(np.fft.fft2((f - f.mean()) * win)) ** 2
    hi = (r2 > 0.4 ** 2)
    noise = float(P[hi].mean())                       # white noise floor, removed so it does not flatten the peaks
    return [float(((P[m] - noise) * r2[m]).sum()) for m in masks]


def peak(xs, ys):
    """Position of the maximum of ys(xs): Gaussian (parabola in log) through the best point and its neighbours."""
    xs, ys = np.asarray(xs, float), np.asarray(ys, float)
    i = int(np.argmax(ys))
    if 0 < i < len(xs) - 1:
        l = np.log(np.maximum(ys[i - 1:i + 2], 1e-12))
        den = l[0] - 2 * l[1] + l[2]
        if den < 0:
            step = (xs[i + 1] - xs[i - 1]) / 2.0
            return float(xs[i] + step * 0.5 * (l[0] - l[2]) / den)
    return float(xs[i])


def thumbnail_png(arr, width=256):
    a = np.asarray(arr)
    if a.dtype != np.uint8:                 # 16-bit / volts: stretch for display only
        lo, hi = np.percentile(a, (0.5, 99.5))
        a = np.clip((a.astype(np.float64) - lo) / max(hi - lo, 1e-12) * 255.0 + 0.5, 0, 255).astype(np.uint8)
    im = Image.fromarray(a)
    im = im.resize((width, max(1, round(width * im.height / im.width))))
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


# ====================================================================== the measurement sections
# Each takes (session, data, notes, **options), puts everything it reads into `data` and is run by Session.run,
# which restores what it changed. They are run in the order of SECTIONS by the notebook.

def _float(v, default=None):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def imaging(s, store="1024*768", frame_s=1.0):
    """Store resolution and the scan rate with a frame time close to frame_s. In external mode it sets the external
    scan instead: n x n points (256 for 512*384, 512 for 1024*768) and the dwell that gives about frame_s."""
    if s.acquire == "external":
        n = EXT_STORE_POINTS.get(store.replace(" ", ""), 256)
        s.ext = ext_params(n, max(EXT_MIN_DWELL_S, frame_s / float(n * (n + 4))))
        return
    if s.store_index(store) is not None:
        s.use_store(store)
    r = s.rate_for(frame_s, store)
    if r is not None:
        s.scanrate(r)


def set_field(s, field_um):
    """Magnification for a field width of field_um (from SmartSEM's own AP_WIDTH x AP_MAG)."""
    ref = s.fget("AP_WIDTH") * s.fget("AP_MAG")
    mag = ref / (field_um * 1e-6)
    lim = s.limits("AP_MAG")
    if lim:
        mag = min(max(mag, lim[0]), lim[1])
    s.set("AP_MAG", mag)
    return mag


def focus_sweep(s, section, centre, half, n, label, store="512*384", frame_s=0.5, extra=None):
    """Images at n working distances centre +- half; returns (best WD by sharpness, rows)."""
    imaging(s, store, frame_s)
    lo_w, hi_w = s._window("AP_WD")
    rows = []
    for wd in np.linspace(centre - half, centre + half, n):
        wd = float(min(max(wd, lo_w), hi_w))
        s.set("AP_WD", wd)
        arr, rec = s.grab(label, section, dict(extra or {}, sweep=label, wd_set=wd))
        rows.append((wd, sharpness(arr), rec["file"]))
    v = np.array([(r[0], r[1]) for r in rows])
    i = int(np.argmax(v[:, 1]))
    best = float(v[i, 0])
    if 0 < i < len(v) - 1:
        (x0, y0), (x1, y1), (x2, y2) = v[i - 1], v[i], v[i + 1]
        den = y0 - 2 * y1 + y2
        if den < 0:
            best = float(min(max(x1 + 0.5 * (x2 - x1) * (y0 - y2) / den, x0), x2))
    contrast = (v[:, 1].max() - v[:, 1].min()) / max(v[:, 1].mean(), 1e-12)
    return best, rows, float(contrast), i in (0, len(v) - 1)


def find_focus(s, section, half, label, store="512*384", frame_s=0.5):
    """Coarse then fine own focus search around the current WD; leaves the WD at the best focus."""
    wd = s.fget("AP_WD")
    best, rows, c, edge = focus_sweep(s, section, wd, half, 11, label + "_coarse", store, frame_s)
    if edge:
        best, rows, c, edge = focus_sweep(s, section, best, half, 11, label + "_coarse2", store, frame_s)
    best2, rows2, c2, _ = focus_sweep(s, section, best, half / 4.0, 9, label + "_fine", store, frame_s)
    s.set("AP_WD", best2)
    return best2, {"coarse": best, "fine": best2, "contrast": c2, "half_width": _half_width(rows + rows2, best2)}


def _half_width(rows, centre):
    """Distance from the best focus at which the sharpness falls half way to its lowest value (None if it never does)."""
    v = sorted((abs(r[0] - centre), r[1]) for r in rows)
    if len(v) < 5:
        return None
    top, low = max(x[1] for x in v), min(x[1] for x in v)
    if top <= low:
        return None
    for dist, sh in v:
        if sh < low + 0.5 * (top - low) and dist > 0:
            return float(dist)
    return None


def sec_inventory(s, d, notes):
    d["get"] = {}
    for n in AP_NAMES + DP_NAMES + SV_NAMES:
        try:
            code, v = s.raw_get(n)
            d["get"][n] = [code, _jsonable(v) if not (n == "SV_USER_NAME" and not s.is_twin) else "(not stored)"]
        except Exception as ex:
            d["get"][n] = [None, "exception: %s" % ex]
    d["limits"] = {n: s.limits(n) for n in LIMIT_NAMES}
    d["stage"] = s.stage()
    d["frame_time_unit"] = s.meta.get("frame_time_unit") or (None if s.acquire == "external" else s.detect_frame_time_unit())
    known = sum(1 for v in d["get"].values() if v[0] == 0)
    s.log("  %d of %d names known; frame time unit %s" % (known, len(d["get"]), s.frame_time_unit))


def sec_stores_rates(s, d, notes, max_index=12, wall_max_s=6.0):
    stores, prev, fails = {}, None, 0
    for i in range(max_index):
        v, err = s.try_set("DP_IMAGE_STORE", i)
        if err or v is None:
            fails += 1
            d.setdefault("store_errors", {})[i] = err
            if fails >= 2:
                break
            continue
        if prev is not None and str(v) == str(prev) and i > 0 and str(v) == stores.get(i - 1):
            d.setdefault("store_errors", {})[i] = "read back unchanged: %s" % v
            fails += 1
            if fails >= 2:
                break
            continue
        stores[i] = str(v)
        prev = v
    s.store_names = stores
    d["stores"] = stores
    s.log("  stores: %s" % ", ".join("%d %s" % kv for kv in stores.items()))
    d["frame_time"] = {}
    for i, text in stores.items():
        s._send("DP_IMAGE_STORE", i)
        rows = []
        for r in range(16):
            try:
                s.scanrate(r)
            except Exception as ex:
                rows.append({"rate": r, "error": str(ex)})
                break
            row = {"rate": r, "readback": _jsonable(s.try_get("DP_SCANRATE"))}
            for n in ("AP_FRAME_TIME", "AP_LINE_TIME", "AP_PIXEL_SIZE", "AP_PIXEL_DWELL", "AP_WIDTH"):
                row[n] = _jsonable(s.try_get(n))
            row["frame_s"] = s.frame_time_s()
            rows.append(row)
        d["frame_time"][text.replace(" ", "")] = rows
    if s.acquire == "external":
        # no freeze timing and no Grab in external mode; instead: external frame time against dwell (one frame each)
        notes.append("external mode: SmartSEM frame timing and Grab regions not measured")
        rows = []
        for n, dwell in ((256, 8e-6), (256, 20e-6), (512, 8e-6)):
            s.ext = ext_params(n, dwell)
            arr, rec = s.grab("ext_%d_%gus" % (n, dwell * 1e6), "stores_rates", {"n": n, "dwell_s": dwell})
            rows.append({"n": n, "dwell_s": dwell, "frame_s": rec["ext"]["frame_s"], "wall_s": rec["grab_s"],
                         "file": rec["file"]})
        d["ext_frames"] = rows
        return
    # wall clock of a frame (unfreeze -> frozen at end of frame) at the first store, fast rates
    first = stores.get(0)
    if first is not None:
        s._send("DP_IMAGE_STORE", 0)
        s.set("DP_FREEZE_ON", 2)
        wall = []
        for row in d["frame_time"][first.replace(" ", "")]:
            if row.get("frame_s") and row["frame_s"] <= wall_max_s:
                s.scanrate(row["rate"])
                s.execute("CMD_UNFREEZE_ALL")
                time.sleep(0.05)
                s.execute("CMD_FREEZE_ALL")
                while str(s.get("DP_FROZEN")).lower() != "frozen":
                    time.sleep(0.01)
                times = []
                for _ in range(2):
                    t0 = time.time()
                    s.execute("CMD_UNFREEZE_ALL")
                    s.execute("CMD_FREEZE_ALL")
                    while str(s.get("DP_FROZEN")).lower() != "frozen" and time.time() - t0 < 3 * row["frame_s"] + 10:
                        time.sleep(0.005)
                    times.append(time.time() - t0)
                wall.append({"rate": row["rate"], "frame_s": row["frame_s"], "wall_s": times})
        d["wall"] = wall
    # how Grab's region is read at other store resolutions
    shapes = []
    for text in ("1024*768", "512*384", "2048*1536"):
        i = s.store_index(text)
        if i is None:
            continue
        s._send("DP_IMAGE_STORE", i)
        r = s.rate_for(1.0, text)
        if r is not None:
            s.scanrate(r)
        for region in ((0, 0, 1024, 768, 0), (0, 0, 512, 384, 0), (0, 0, 1024, 768, 1)):
            try:
                arr, rec = s.grab("grabregion_%s" % text.replace("*", "x"), "stores_rates", {"store": text}, region=region)
                shapes.append({"store": text, "region": list(region), "shape": list(arr.shape)})
            except Exception as ex:
                shapes.append({"store": text, "region": list(region), "error": str(ex)})
    d["grab_shapes"] = shapes


def sec_magnification(s, d, notes, n_mags=24):
    lim = s.limits("AP_MAG")
    d["mag_limits_start"] = lim
    lo = max(lim[0] if lim else 50.0, 10.0)
    hi = min(lim[1] if lim else 1e6, s.cfg["mag_max"])
    rows = []
    for m in np.geomspace(lo, hi, n_mags):
        v, err = s.try_set("AP_MAG", float(m))
        row = {"mag_set": float(m), "error": err}
        for n in ("AP_MAG", "AP_WIDTH", "AP_HEIGHT", "AP_PIXEL_SIZE"):
            row[n] = _jsonable(s.try_get(n))
        rows.append(row)
    d["mag_sweep"] = rows
    # limits and field width against the working distance (focus only, nothing moves)
    s.set("AP_MAG", float(s.start.get("AP_MAG", 1000.0)))
    wd0 = float(s.start["AP_WD"])
    wrows = []
    for dw in (-0.5e-3, -0.25e-3, 0.0, 0.25e-3, 0.5e-3):
        v, err = s.try_set("AP_WD", wd0 + dw)
        wrows.append({"wd_set": wd0 + dw, "error": err, "AP_WD": _jsonable(s.try_get("AP_WD")),
                      "AP_MAG": _jsonable(s.try_get("AP_MAG")), "AP_WIDTH": _jsonable(s.try_get("AP_WIDTH")),
                      "mag_limits": s.limits("AP_MAG"), "wd_limits": s.limits("AP_WD")})
    d["wd_sweep"] = wrows


def sec_focus_stig(s, d, notes, field_um=5.0, half_um=None, steps=15, stig_pcts=(2.5, 5.0), frame_s=0.5):
    set_field(s, field_um)
    half = (half_um if half_um else 3.0 * field_um) * 1e-6
    best, info = find_focus(s, "focus_stig", 2 * half, "focus", "512*384", frame_s)
    d["focus"] = info
    s.best_wd = best
    if not half_um:
        # depth of field decides the range: the sharpness of the coarse sweep halves at +-hw; go to about 2 hw
        hw = info.get("half_width")
        if hw:
            half = float(min(max(2.0 * hw, 0.5 * half), 8.0 * half))
    d["half_m"] = half
    sx0, sy0 = s.fget("AP_STIG_X"), s.fget("AP_STIG_Y")
    d["stig_start"] = [sx0, sy0]
    d["sweeps"] = []

    def sweep(dx, dy):
        s.set("AP_STIG_X", sx0 + dx)
        s.set("AP_STIG_Y", sy0 + dy)
        b, rows, c, edge = focus_sweep(s, "focus_stig", best, half, steps, "thru_%+g_%+g" % (dx, dy), "512*384", frame_s,
                                       extra={"stig_delta": [dx, dy]})
        wd = [r[0] for r in rows]
        E = np.array([dir_energy(np.array(Image.open(s.dir / r[2]))) for r in rows])
        p = [peak(wd, E[:, k]) for k in range(4)]
        v = [-(p[0] - p[2]) * 1e6, -(p[1] - p[3]) * 1e6]          # line-focus separation (um), see semcal_analyze
        d["sweeps"].append({"stig_delta": [dx, dy], "best_wd": b, "contrast": c, "edge": edge, "v_um": v,
                            "rows": [[r[0], r[1], r[2]] for r in rows]})
        s.log("    stig %+5.1f %+5.1f %%: sharpest at WD %.4f mm, astigmatism (%.2f, %.2f) um" % (dx, dy, b * 1e3, v[0], v[1]))
        return np.array(v)

    p1 = float(stig_pcts[0])
    sweep(0.0, 0.0)
    vx = sweep(p1, 0.0) - sweep(-p1, 0.0)
    vy = sweep(0.0, p1) - sweep(0.0, -p1)
    # second, larger step: big enough that the astigmatism it makes is about the depth of focus (measured above)
    sens = (np.linalg.norm(vx) + np.linalg.norm(vy)) / (4.0 * p1)           # um per %
    room = s.cfg["stig_abs_pct"] - max(abs(sx0), abs(sy0)) - 0.5
    p2 = float(stig_pcts[1]) if len(stig_pcts) > 1 else 2 * p1
    if sens > 0 and info.get("half_width"):
        p2 = max(p2, min(1.5 * info["half_width"] * 1e6 / sens, 6.0 * p1))
    p2 = float(max(min(p2, room), p1))
    d["sensitivity_um_per_pct"], d["p2"] = float(sens), p2
    for dx, dy in ((p2, 0.0), (-p2, 0.0), (0.0, p2), (0.0, -p2)):
        sweep(dx, dy)
    s.set("AP_STIG_X", sx0)
    s.set("AP_STIG_Y", sy0)
    s.set("AP_WD", best)


def _best_wd(s, field_um=5.0, frame_s=0.5):
    wd = getattr(s, "best_wd", None)
    if wd is None:
        set_field(s, field_um)
        wd, _ = find_focus(s, "focus", 3 * field_um * 1e-6 * 2, "focus", "512*384", frame_s)
        s.best_wd = wd
    return wd


def sec_aperture_wobble(s, d, notes, field_um=5.0, wobble_um=None, step_pct=5.0, frame_s=0.5):
    set_field(s, field_um)
    wd0 = _best_wd(s, field_um, frame_s)
    w = (wobble_um if wobble_um else 3.0 * field_um) * 1e-6
    imaging(s, "512*384", frame_s)
    ax0, ay0 = s.fget("AP_APERTURE_ALIGN_X"), s.fget("AP_APERTURE_ALIGN_Y")
    d["align_start"] = [ax0, ay0]
    d["wobble_m"] = w
    d["frames"] = []
    for dx, dy in ((0, 0), (step_pct, 0), (-step_pct, 0), (0, step_pct), (0, -step_pct)):
        s.set("AP_APERTURE_ALIGN_X", ax0 + dx)
        s.set("AP_APERTURE_ALIGN_Y", ay0 + dy)
        recs = []
        for k in (-1, 0, 1):
            s.set("AP_WD", wd0 + k * w)
            arr, rec = s.grab("wobble_%+g_%+g_%+d" % (dx, dy, k), "aperture_wobble", {"align_delta": [dx, dy], "wd_offset": k * w})
            recs.append(rec["file"])
        a = np.array(Image.open(s.dir / recs[0]))
        b = np.array(Image.open(s.dir / recs[2]))
        sx, sy, pk = phase_shift(a, b)
        d["frames"].append({"align_delta": [dx, dy], "files": recs, "shift_px_minus_to_plus": [sx, sy, pk]})
        s.log("    align %+g %+g %%: image moves (%.1f, %.1f) px for WD -+%.0f um" % (dx, dy, sx, sy, w * 1e6))
    s.set("AP_WD", wd0)


def sec_stig_centring(s, d, notes, field_um=5.0, step_pct=10.0, stig_pct=3.0, frame_s=0.5):
    if s.try_get("AP_STIG_ALIGN_X") is None:
        notes.append("AP_STIG_ALIGN_X not known on this SEM: stigmator centring not measured")
        s.log("  AP_STIG_ALIGN_X not known here: skipped")
        return
    set_field(s, field_um)
    wd0 = _best_wd(s, field_um, frame_s)
    s.set("AP_WD", wd0)
    imaging(s, "512*384", frame_s)
    qx0, qy0 = s.fget("AP_STIG_ALIGN_X"), s.fget("AP_STIG_ALIGN_Y")
    sx0, sy0 = s.fget("AP_STIG_X"), s.fget("AP_STIG_Y")
    d["start"] = {"stig_align": [qx0, qy0], "stig": [sx0, sy0]}
    d["frames"] = []
    for qx, qy in ((0, 0), (step_pct, 0), (-step_pct, 0), (0, step_pct), (0, -step_pct)):
        s.set("AP_STIG_ALIGN_X", qx0 + qx)
        s.set("AP_STIG_ALIGN_Y", qy0 + qy)
        files = {}
        for name, (dx, dy) in (("x+", (stig_pct, 0)), ("x-", (-stig_pct, 0)), ("y+", (0, stig_pct)), ("y-", (0, -stig_pct))):
            s.set("AP_STIG_X", sx0 + dx)
            s.set("AP_STIG_Y", sy0 + dy)
            arr, rec = s.grab("stigc_%+g_%+g_%s" % (qx, qy, name), "stig_centring",
                              {"stig_align_delta": [qx, qy], "stig_delta": [dx, dy]})
            files[name] = rec["file"]
        d["frames"].append({"stig_align_delta": [qx, qy], "files": files})
    s.set("AP_STIG_X", sx0)
    s.set("AP_STIG_Y", sy0)


def sec_beam_shift(s, d, notes, fields_um=(20.0, 5.0), steps=(-10.0, -5.0, 0.0, 5.0, 10.0), frame_s=0.6):
    imaging(s, "512*384", frame_s)
    bx0, by0 = s.fget("AP_BEAMSHIFT_X"), s.fget("AP_BEAMSHIFT_Y")
    d["start"] = [bx0, by0]
    d["series"] = []
    for f in fields_um:
        set_field(s, f)
        for axis in ("X", "Y"):
            rows = []
            for st in steps:
                s.set("AP_BEAMSHIFT_X", bx0 + (st if axis == "X" else 0.0))
                s.set("AP_BEAMSHIFT_Y", by0 + (st if axis == "Y" else 0.0))
                arr, rec = s.grab("bshift_%gum_%s%+g" % (f, axis, st), "beam_shift", {"field_um": f, "axis": axis, "step": st})
                rows.append({"step": st, "file": rec["file"], "pixel_m": rec["state"].get("AP_PIXEL_SIZE")})
            s.set("AP_BEAMSHIFT_X", bx0)
            s.set("AP_BEAMSHIFT_Y", by0)
            d["series"].append({"field_um": f, "axis": axis, "rows": rows})
            a = np.array(Image.open(s.dir / rows[0]["file"]))
            b = np.array(Image.open(s.dir / rows[-1]["file"]))
            sx, sy, pk = phase_shift(a, b)
            s.log("    field %g um, beam shift %s %g -> %g %%: image moves (%.1f, %.1f) px" % (f, axis, steps[0], steps[-1], sx, sy))


def sec_scan_rotation(s, d, notes, field_um=20.0, angles=(0.0, 10.0, 30.0, 90.0, 350.0), frame_s=1.0):
    set_field(s, field_um)
    imaging(s, "1024*768", frame_s)
    d["start"] = {"DP_SCAN_ROT": s.try_get("DP_SCAN_ROT"), "AP_SCANROTATION": s.try_get("AP_SCANROTATION")}
    d["frames"] = []
    v, err = s.try_set("DP_SCAN_ROT", "Off")
    arr, rec = s.grab("scanrot_off", "scan_rotation", {"scan_rot": "Off"})
    d["frames"].append({"scan_rot": "Off", "file": rec["file"], "readback": v, "error": err})
    v, err = s.try_set("DP_SCAN_ROT", "On")
    d["on_readback"] = [v, err]
    for a in angles:
        v, err = s.try_set("AP_SCANROTATION", a)
        arr, rec = s.grab("scanrot_%g" % a, "scan_rotation", {"scan_rot": "On", "angle": a})
        d["frames"].append({"scan_rot": "On", "angle": a, "readback": v, "error": err, "file": rec["file"]})


def sec_stage_xy(s, d, notes, field_um=20.0, step_frac=1.0 / 6.0, frame_s=0.6, long_mm=(0.1, 0.5, 1.0)):
    set_field(s, field_um)
    imaging(s, "1024*768", frame_s)
    p0 = s.stage()
    step = field_um * 1e-6 * step_frac
    d["step_m"] = step
    d["moves"] = []
    arr, rec = s.grab("stage_ref", "stage_xy", {"move": "ref"})
    last = rec["file"]
    pos = dict(p0)
    for axis in ("x", "y"):
        for sign in (+1, +1, -1, -1, -1, +1, +1):
            target = pos[axis] + sign * step
            after, secs = s.move(**{axis: target})
            arr, rec = s.grab("stage_%s%+d" % (axis, sign), "stage_xy", {"axis": axis, "asked_m": sign * step})
            d["moves"].append({"axis": axis, "asked_m": sign * step, "target": target, "before": pos, "after": after,
                               "seconds": secs, "file_before": last, "file_after": rec["file"]})
            pos, last = after, rec["file"]
        after, secs = s.move(x=p0["x"], y=p0["y"])
        pos = after
        arr, rec = s.grab("stage_back_%s" % axis, "stage_xy", {"move": "back"})
        d["moves"].append({"axis": "back", "after": after, "seconds": secs, "file_after": rec["file"], "file_before": last})
        last = rec["file"]
    # the same +x move with scan rotation on at 30 deg: the direction it turns gives the sign of the scan rotation
    v, err = s.try_set("DP_SCAN_ROT", "On")
    d["rot_test"] = []
    for ang in (0.0, 30.0):
        v2, err2 = s.try_set("AP_SCANROTATION", ang)
        arr, rec = s.grab("stage_rot%g_ref" % ang, "stage_xy", {"scan_rot_deg": ang})
        after, secs = s.move(x=p0["x"] + step)
        arr2, rec2 = s.grab("stage_rot%g_x+" % ang, "stage_xy", {"scan_rot_deg": ang, "axis": "x", "asked_m": step})
        s.move(x=p0["x"])
        d["rot_test"].append({"scan_rot_deg": ang, "on": [v, err], "set": [v2, err2], "file_before": rec["file"],
                              "file_after": rec2["file"], "asked_m": step})
    for n in ("AP_SCANROTATION", "DP_SCAN_ROT"):
        if s.original.get(n) is not None:
            s._send(n, s.original[n] if n == "DP_SCAN_ROT" else float(s.original[n]))
    # speed: longer moves (no images in between), then back
    d["long"] = []
    for mm in long_mm:
        for axis in ("x", "y"):
            a1, t1 = s.move(**{axis: p0[axis] + mm * 1e-3})
            a2, t2 = s.move(**{axis: p0[axis]})
            d["long"].append({"axis": axis, "mm": mm, "out_s": t1, "back_s": t2, "after_out": a1, "after_back": a2})
    arr, rec = s.grab("stage_after_long", "stage_xy", {"move": "after long moves"})
    d["after_long_file"] = rec["file"]
    d["ref_file"] = d["moves"][0]["file_before"]


def sec_stage_r(s, d, notes, field_um=200.0, deg=3.0, frame_s=1.0):
    set_field(s, field_um)
    imaging(s, "1024*768", frame_s)
    p0 = s.stage()
    d["frames"] = []
    for dr in (0.0, deg, -deg, 0.0):
        after, secs = s.move(r=p0["r"] + dr)
        arr, rec = s.grab("stage_r%+g" % dr, "stage_r", {"dr_deg": dr})
        d["frames"].append({"dr_deg": dr, "after": after, "seconds": secs, "file": rec["file"]})


def sec_stage_z(s, d, notes, field_um=20.0, dz_mm=(0.1, 0.2), frame_s=0.5):
    set_field(s, field_um)
    p0 = s.stage()
    rows = []
    best0, info = find_focus(s, "stage_z", 150e-6, "z0", "512*384", frame_s)
    rows.append({"dz_m": 0.0, "z": p0["z"], "best_wd": best0, "info": info})
    s.log("    z %.4f mm: focus at WD %.4f mm" % (p0["z"] * 1e3, best0 * 1e3))
    for dz in dz_mm:
        after, secs = s.move(z=p0["z"] - dz * 1e-3)
        s.set("AP_WD", min(best0 + dz * 1e-3, s._window("AP_WD")[1]))
        b, info = find_focus(s, "stage_z", 100e-6 + 0.3 * dz * 1e-3, "z-%g" % dz, "512*384", frame_s)
        rows.append({"dz_m": -dz * 1e-3, "z": after["z"], "seconds": secs, "best_wd": b, "info": info})
        s.log("    z %.4f mm: focus at WD %.4f mm" % (after["z"] * 1e3, b * 1e3))
        if b < best0 + 0.3 * dz * 1e-3:
            notes.append("WD did not grow when z went down: stopped (z direction differs from the expected)")
            break
    d["rows"] = rows
    s.move(z=p0["z"])
    s.set("AP_WD", best0)


def sec_brightness_contrast(s, d, notes, field_um=20.0, deltas=(-15, -10, -5, 0, 5, 10, 15), frame_s=1.0):
    set_field(s, field_um)
    imaging(s, "1024*768", frame_s)
    b0, c0 = s.fget("AP_BRIGHTNESS"), s.fget("AP_CONTRAST")
    d["start"] = [b0, c0]
    d["b_sweep"], d["c_sweep"], d["blanked"] = [], [], []
    for db in deltas:
        b = min(max(b0 + db, 0.0), 100.0)
        s.set("AP_BRIGHTNESS", b)
        arr, rec = s.grab("bright_%g" % b, "brightness_contrast", {"B": b, "C": c0})
        d["b_sweep"].append({"B": b, "C": c0, "file": rec["file"], "mean": rec["mean"], "std": rec["std"]})
    s.set("AP_BRIGHTNESS", b0)
    for dc in deltas:
        c = min(max(c0 + dc, 0.0), 100.0)
        s.set("AP_CONTRAST", c)
        arr, rec = s.grab("contrast_%g" % c, "brightness_contrast", {"B": b0, "C": c})
        d["c_sweep"].append({"B": b0, "C": c, "file": rec["file"], "mean": rec["mean"], "std": rec["std"]})
    s.set("AP_CONTRAST", c0)
    if s.acquire == "external":                      # black level: slow blanker closed during the frame
        d["blank_set"] = ["DP_BEAM_BLANKED Yes during the frame", None]
        for db in (-10, 0, 10):
            s.set("AP_BRIGHTNESS", min(max(b0 + db, 0.0), 100.0))
            arr, rec = s.ext_grab("blanked_B%+d" % db, "brightness_contrast", {"blanked": True, "B": b0 + db, "C": c0},
                                  blanked=True)
            d["blanked"].append({"B": b0 + db, "C": c0, "file": rec["file"], "mean": rec["mean"], "std": rec["std"]})
        s.set("AP_BRIGHTNESS", b0)
        return
    v, err = s.try_set("DP_BEAM_BLANKING", "On")
    d["blank_set"] = [v, err]
    if err is None:
        for db in (-10, 0, 10):
            s.set("AP_BRIGHTNESS", min(max(b0 + db, 0.0), 100.0))
            arr, rec = s.grab("blanked_B%+d" % db, "brightness_contrast", {"blanked": True, "B": b0 + db, "C": c0})
            d["blanked"].append({"B": b0 + db, "C": c0, "file": rec["file"], "mean": rec["mean"], "std": rec["std"]})
        s.set("AP_BRIGHTNESS", b0)
        s.set("DP_BEAM_BLANKING", "Off")


def sec_noise_dwell(s, d, notes, field_um=20.0, max_frame_s=12.0,
                    ext_dwells_us=(2.0, 4.0, 8.0, 16.0, 32.0, 64.0, 128.0), ext_n=256):
    set_field(s, field_um)
    if s.acquire == "external":                      # noise against the external scan's dwell, 2 frames each
        rows = []
        for us in ext_dwells_us:
            s.ext = ext_params(ext_n, us * 1e-6)
            files = []
            for k in range(2):
                arr, rec = s.grab("noise_%gus_%d" % (us, k), "noise_dwell", {"dwell_us": us, "repeat": k})
                files.append(rec["file"])
            rows.append({"dwell_s": s.ext["dwell_s"], "samples_per_pixel": s.ext["samples_per_pixel"],
                         "discard_samples": s.ext["discard_samples"], "frame_s": rec["ext"]["frame_s"], "files": files,
                         "iprobe": _jsonable(s.try_get("AP_IPROBE"))})
        d["rows"] = rows
        d["blanked"] = []
        for us in (ext_dwells_us[0], ext_dwells_us[-1]):
            s.ext = ext_params(ext_n, us * 1e-6)
            arr, rec = s.ext_grab("noise_blanked_%gus" % us, "noise_dwell", {"dwell_us": us, "blanked": True}, blanked=True)
            d["blanked"].append({"dwell_s": s.ext["dwell_s"], "file": rec["file"], "mean": rec["mean"], "std": rec["std"]})
        return
    s.use_store("1024*768")
    rows = []
    table = s.sections["stores_rates"]["data"]["frame_time"].get("1024*768", [])
    for row in table:
        ft = row.get("frame_s")
        if not ft or ft > max_frame_s:
            continue
        s.scanrate(row["rate"])
        files = []
        for k in range(2):
            arr, rec = s.grab("noise_rate%d_%d" % (row["rate"], k), "noise_dwell", {"rate": row["rate"], "repeat": k})
            files.append(rec["file"])
        rows.append({"rate": row["rate"], "frame_s": ft, "files": files, "iprobe": _jsonable(s.try_get("AP_IPROBE"))})
    d["rows"] = rows
    v, err = s.try_set("DP_BEAM_BLANKING", "On")
    d["blanked"] = []
    if err is None:
        for row in (rows[0], rows[-1]) if rows else ():
            s.scanrate(row["rate"])
            arr, rec = s.grab("noise_blanked_rate%d" % row["rate"], "noise_dwell", {"rate": row["rate"], "blanked": True})
            d["blanked"].append({"rate": row["rate"], "file": rec["file"], "mean": rec["mean"], "std": rec["std"]})
        s.set("DP_BEAM_BLANKING", "Off")


def sec_detectors(s, d, notes, field_um=20.0, frame_s=1.0, index_range=12):
    set_field(s, field_um)
    imaging(s, "1024*768", frame_s)
    d0 = s.get("DP_DETECTOR_TYPE")
    d["start"] = d0
    d["names"] = []
    for cand in DETECTOR_CANDIDATES:
        v, err = s.try_set("DP_DETECTOR_TYPE", cand)
        ok = v is not None and str(v).strip().lower() == cand.lower()
        row = {"asked": cand, "readback": _jsonable(v), "error": err, "accepted": ok}
        if ok:
            arr, rec = s.grab("det_%s" % cand, "detectors", {"detector": cand})
            row.update(file=rec["file"], mean=rec["mean"], std=rec["std"],
                       brightness=s.try_get("AP_BRIGHTNESS"), contrast=s.try_get("AP_CONTRAST"))
        d["names"].append(row)
        s._send("DP_DETECTOR_TYPE", str(d0))
    d["index"] = []
    for i in range(index_range):
        v, err = s.try_set("DP_DETECTOR_TYPE", i)
        d["index"].append({"index": i, "readback": _jsonable(v), "error": err})
        s._send("DP_DETECTOR_TYPE", str(d0))
    s.log("  accepted: %s" % [r["asked"] for r in d["names"] if r["accepted"]])


def sec_drift(s, d, notes, field_um=3.0, minutes=3.0, interval_s=10.0, kick_um=20.0, frame_s=0.6):
    set_field(s, field_um)
    imaging(s, "512*384", frame_s)
    p0 = s.stage()
    d["kick_m"] = kick_um * 1e-6
    if kick_um and s.allow.get("stage"):
        s.move(x=p0["x"] + kick_um * 1e-6)
        s.move(x=p0["x"])
    t_end = time.time() + minutes * 60.0
    t_kick = time.time()
    d["frames"] = []
    while time.time() < t_end:
        t0 = time.time()
        arr, rec = s.grab("drift", "drift", {"since_move_s": t0 - t_kick})
        d["frames"].append({"t": rec["t"], "since_move_s": rec["t"] - t_kick, "file": rec["file"]})
        time.sleep(max(0.0, interval_s - (time.time() - t0)))


def sec_resolution(s, d, notes, fields_um=(1.0, 0.5), frame_s=5.0):
    set_field(s, 2.0)
    best, info = find_focus(s, "resolution", 6e-6, "res_focus", "512*384", 0.5)
    d["own_focus"] = info
    # SmartSEM's own auto focus: how long it takes and where it ends (for the twin's auto focus)
    try:
        if s.acquire == "external":
            s.ext_close()                            # SmartSEM's auto focus needs its own scan, live
            s.acquire = "grab"                       # so imaging() sets SmartSEM's store and rate
            try:
                imaging(s, "1024*768", 0.5)
            finally:
                s.acquire = "external"
        else:
            imaging(s, "1024*768", 0.5)
        t0 = time.time()
        s.execute("CMD_AUTO_FOCUS_FINE")
        time.sleep(0.5)
        while str(s.try_get("DP_AUTO_FUNCTION")).strip().lower() not in ("off", "idle", "none"):
            if time.time() - t0 > 120:
                s.execute("CMD_ABORT_AUTO")
                break
            time.sleep(0.2)
        d["smartsem_autofocus"] = {"seconds": time.time() - t0, "wd_after": s.try_get("AP_WD"), "wd_own": best}
        s.log("    SmartSEM auto focus: %.1f s, WD %.4f mm (own search %.4f mm)" % (
            time.time() - t0, float(s.try_get("AP_WD") or 0) * 1e3, best * 1e3))
    except Exception as ex:
        d["smartsem_autofocus"] = {"error": str(ex)}
    s.set("AP_WD", best)
    d["frames"] = []
    for f in fields_um:
        set_field(s, f)
        imaging(s, "1024*768", frame_s)
        arr, rec = s.grab("res_%gum" % f, "resolution", {"field_um": f})
        d["frames"].append({"field_um": f, "file": rec["file"]})


def sec_current_table(s, d, notes, kvs=(1.0, 2.0, 3.0, 5.0, 10.0, 15.0, 20.0, 30.0), max_apertures=10):
    kv0 = s.fget("AP_MANUALKV")
    ap0 = s.get("DP_APERTURE")
    hc0 = s.get("DP_HIGH_CURRENT")
    d["start"] = {"kv": kv0, "aperture": _jsonable(ap0), "high_current": _jsonable(hc0)}
    # which aperture indices exist (at the start EHT)
    apertures = []
    for i in range(max_apertures):
        v, err = s.try_set("DP_APERTURE", i)
        size = s.try_get("AP_APERTURESIZE")
        if err or v is None:
            d.setdefault("aperture_errors", {})[i] = err
            if i > 0:
                break
            continue
        apertures.append({"index": i, "readback": _jsonable(v), "size_m": _jsonable(size)})
    d["apertures"] = apertures
    s.log("  apertures: %s" % ", ".join("%s: %.1f um" % (a["index"], float(a["size_m"] or 0) * 1e6) for a in apertures))
    hc_values = []
    for hv in ("Off", "On"):
        v, err = s.try_set("DP_HIGH_CURRENT", hv)
        hc_values.append({"asked": hv, "readback": _jsonable(v), "error": err})
    d["hc_values"] = hc_values
    rows, ramps = [], []
    for kv in kvs:
        if not s.cfg["kv_min"] <= kv * 1e3 <= s.cfg["kv_max"]:
            continue
        v, err = s.try_set("AP_MANUALKV", kv * 1e3)
        if err:
            rows.append({"kv": kv, "error": err})
            continue
        ramps.append({"kv": kv, "series": s._wait_kv(kv * 1e3)})
        for a in apertures:
            s.try_set("DP_APERTURE", a["index"])
            for hv in ("Off", "On"):
                vv, e2 = s.try_set("DP_HIGH_CURRENT", hv)
                time.sleep(0.3)
                rows.append({"kv": kv, "aperture": a["index"], "hc": hv, "hc_readback": _jsonable(vv), "error": e2,
                             "AP_IPROBE": _jsonable(s.try_get("AP_IPROBE")),
                             "AP_APERTURESIZE": _jsonable(s.try_get("AP_APERTURESIZE")),
                             "AP_ACTUALKV": _jsonable(s.try_get("AP_ACTUALKV")),
                             "iprobe_limits": s.limits("AP_IPROBE"), "mag_limits": s.limits("AP_MAG"),
                             "AP_WD": _jsonable(s.try_get("AP_WD"))})
        s.log("    %g kV done" % kv)
    d["rows"] = rows
    d["ramps"] = ramps


SECTIONS = [
    ("inventory", sec_inventory),
    ("stores_rates", sec_stores_rates),
    ("magnification", sec_magnification),
    ("focus_stig", sec_focus_stig),
    ("aperture_wobble", sec_aperture_wobble),
    ("stig_centring", sec_stig_centring),
    ("beam_shift", sec_beam_shift),
    ("scan_rotation", sec_scan_rotation),
    ("stage_xy", sec_stage_xy),
    ("stage_r", sec_stage_r),
    ("stage_z", sec_stage_z),
    ("brightness_contrast", sec_brightness_contrast),
    ("noise_dwell", sec_noise_dwell),
    ("detectors", sec_detectors),
    ("drift", sec_drift),
    ("resolution", sec_resolution),
    ("current_table", sec_current_table),
]
