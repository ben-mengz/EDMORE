"""
Context passed to every workbench function as its first argument (ctx).

    ctx.m                    the SmartSEM Remote API control (the twin, or CZ.EMApiCtrl.1 on the microscope PC)
    ctx.get(name)            value of an AP_ / DP_ parameter (raises ApiCallError on a non-zero code)
    ctx.set(name, value)     set it (raises on a non-zero code)
    ctx.execute(cmd)         CMD_... (raises on a non-zero code)
    ctx.wait(name, busy, timeout)    poll a state until it is no longer `busy` (e.g. "DP_STAGE_IS", "Busy")
    ctx.acquire(scan_rate=None, store=None)   one frame (freeze at end of frame + Grab) -> (array, pixel size m)
    ctx.stage()              (x, y, z, t, r, m) in m / degrees
    ctx.move_stage(x, y, z, t, r, m, wait=True)
    ctx.image(a, title, pixel_size=None, log=False, cmap="gray")   show an image (numpy 2-D array)
    ctx.plot(x, ys, title, xlabel, ylabel, labels)                 show a line plot
    ctx.table(rows, title)   show a table (dict, or list of dicts)
    ctx.log(*args)           write to the output console
    ctx.progress(fraction, text)
    ctx.check()              raise if the user pressed Stop (call it in long loops); ctx.stopped is the flag
    ctx.sleep(seconds)       sleep, but stop when asked
    ctx.run(function_id, **params)   call another workbench function
    ctx.is_twin              True when connected to the digital twin
    ctx.twin(key, value)     twin-only switch (wobble, drift, specimen_seed, time_scale)
    ctx.truth()              twin-only ground truth
    ctx.data_dir             folder for saved data (Path)
    ctx.save(a, name)        save an array as .npy (and .png for 2-D) in data_dir, returns the path
"""

import base64
import json
import math
import os
import struct
import tempfile
import time
import zlib
from pathlib import Path

import numpy as np


class Stopped(Exception):
    pass


class ApiCallError(RuntimeError):
    def __init__(self, call, code):
        from sem_twin import catalog
        super().__init__("%s -> error %s (%s)" % (call, code, catalog.ERROR_TEXT.get(code, "see the SmartSEM manual")))
        self.code = code


# ----------------------------------------------------------------------------- images
_CMAPS = {
    "inferno": [(0, 0, 0, 4), (.25, 87, 16, 110), (.5, 188, 55, 84), (.75, 249, 142, 9), (1, 252, 255, 164)],
    "viridis": [(0, 68, 1, 84), (.25, 59, 82, 139), (.5, 33, 145, 140), (.75, 94, 201, 98), (1, 253, 231, 37)],
    "rdbu": [(0, 33, 102, 172), (.5, 247, 247, 247), (1, 178, 24, 43)],
}


def _png(rgb_or_gray):
    a = np.ascontiguousarray(rgb_or_gray, dtype=np.uint8)
    h, w = a.shape[:2]
    color = 2 if a.ndim == 3 else 0
    raw = b"".join(b"\x00" + a[j].tobytes() for j in range(h))

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xffffffff)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, color, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))


def to_png(a, log=False, cmap="gray", lo_pct=0.5, hi_pct=99.5, symmetric=False, raw8=False):
    a = np.asarray(a)
    if raw8 and a.dtype == np.uint8 and a.ndim == 2:
        return _png(a)
    a = a.astype(np.float64)
    if a.ndim == 3 and a.shape[2] in (3, 4):
        return _png(np.clip(a[..., :3], 0, 255))
    a = np.nan_to_num(a)
    if log:
        a = np.log1p(np.clip(a - a.min(), 0, None))
    if symmetric:
        m = np.percentile(np.abs(a), hi_pct) or 1.0
        lo, hi = -m, m
    else:
        lo, hi = np.percentile(a, lo_pct), np.percentile(a, hi_pct)
        if hi <= lo:
            hi = lo + 1e-12
    t = np.clip((a - lo) / (hi - lo), 0, 1)
    if cmap == "gray" or cmap not in _CMAPS:
        return _png(t * 255)
    stops = _CMAPS[cmap]
    xs = [s[0] for s in stops]
    rgb = np.stack([np.interp(t, xs, [s[k] for s in stops]) for k in (1, 2, 3)], axis=-1)
    return _png(rgb)


def _jsonable(v):
    if isinstance(v, (np.floating, float)):
        f = float(v)
        return f if math.isfinite(f) else str(f)
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (np.bool_,)):
        return bool(v)
    if isinstance(v, np.ndarray):
        return v.tolist() if v.size <= 64 else "array %s %s" % (v.shape, v.dtype)
    if isinstance(v, (list, tuple)):
        return [_jsonable(x) for x in v]
    if isinstance(v, dict):
        return {str(k): _jsonable(x) for k, x in v.items()}
    if v is None or isinstance(v, (str, int, bool)):
        return v
    return str(v)


def grab_frame(m, scan_rate=None, store=None, timeout=300, restore=True):
    """One frame through the SmartSEM API: freeze at end of frame, wait, Grab to a temporary PNG, read it.
    Works on the twin and on the microscope.  Returns (uint8 array, pixel size m)."""
    import cv2
    old = {}
    if scan_rate is not None:
        old["rate"] = m.Get("DP_SCANRATE", 0)[1]
        m.Execute("CMD_SCANRATE%d" % int(scan_rate))
    if store is not None:
        old["store"] = m.Get("DP_IMAGE_STORE", 0)[1]
        m.Set("DP_IMAGE_STORE", store)
    try:
        m.Set("DP_FREEZE_ON", 2)
        m.Execute("CMD_UNFREEZE_ALL")
        m.Execute("CMD_FREEZE_ALL")
        t0 = time.time()
        time.sleep(0.05)
        while m.Get("DP_FROZEN", 0)[1] == "Live":
            if time.time() - t0 > timeout:
                raise TimeoutError("frame not frozen after %d s" % timeout)
            time.sleep(0.05)
        fd, path = tempfile.mkstemp(suffix=".png", prefix="semwb_")
        os.close(fd)
        try:
            code = m.Grab(0, 0, 1024, 768, 0, path)
            if code != 0:
                raise ApiCallError("Grab", code)
            img = cv2.imread(path, cv2.IMREAD_GRAYSCALE)
        finally:
            try:
                os.remove(path)
            except OSError:
                pass
        width = img.shape[1]
        try:
            px = float(m.Get("AP_PIXEL_SIZE", 0)[1])
            if not px:
                raise ValueError
            px *= int(str(m.Get("DP_IMAGE_STORE", 0)[1]).split("*")[0]) / width
        except Exception:
            px = 0.114 / float(m.Get("AP_MAG", 0)[1]) / width     # SmartSEM reference width 114 mm
        return img, px
    finally:
        m.Execute("CMD_UNFREEZE_ALL")
        if restore and "rate" in old:
            m.Execute("CMD_SCANRATE%s" % old["rate"])
        if restore and "store" in old:
            stores = None
            try:                                       # Set takes the index; find it from the twin's / profile list
                from sem_twin.instrument import load_profile
                stores = load_profile()["store_resolutions"]
            except Exception:
                pass
            if stores and old["store"] in stores:
                m.Set("DP_IMAGE_STORE", stores.index(old["store"]))


class Context:
    def __init__(self, job, scope, registry):
        self._job, self._scope, self._registry = job, scope, registry

    # ------------------------------------------------------------- microscope
    @property
    def m(self):
        return self._scope.client()

    @property
    def is_twin(self):
        return self._scope.is_twin()

    def get(self, name):
        code, v = self.m.Get(name, 0)
        if code != 0:
            raise ApiCallError('Get("%s")' % name, code)
        return v

    def set(self, name, value):
        code = self.m.Set(name, value)[0]
        if code != 0:
            raise ApiCallError('Set("%s", %r)' % (name, value), code)
        return value

    def execute(self, cmd):
        code = self.m.Execute(cmd)
        if code != 0:
            raise ApiCallError('Execute("%s")' % cmd, code)

    def wait(self, name, busy, timeout=120.0, poll=0.1):
        t0 = time.time()
        while self.get(name) == busy:
            self.check()
            if time.time() - t0 > timeout:
                raise TimeoutError("%s still %s after %.0f s" % (name, busy, timeout))
            time.sleep(poll)

    def acquire(self, scan_rate=None, store=None):
        """One frame at the current (or given) scan rate / store index: (float array, pixel size in m)."""
        self.check()
        img, px = grab_frame(self.m, scan_rate, store)
        return img.astype(np.float64), px

    def stage(self):
        r = self.m.GetStagePosition()
        if r[0] != 0:
            raise ApiCallError("GetStagePosition", r[0])
        return tuple(r[1:7])

    def move_stage(self, x, y, z, t, r, m=0.0, wait=True):
        code = self.m.MoveStage(x, y, z, t, r, m)
        if code != 0:
            raise ApiCallError("MoveStage", code)
        if wait:
            time.sleep(0.05)
            self.wait("DP_STAGE_IS", "Busy", timeout=600)

    def twin(self, key, value):
        if not self.is_twin:
            raise RuntimeError("Only available on the digital twin (the connected control is a real microscope).")
        return self.m.TwinSet(key, value)

    def truth(self):
        if not self.is_twin:
            raise RuntimeError("Only available on the digital twin.")
        t = self.m.TwinTruth()
        return json.loads(t) if isinstance(t, str) else t

    def run(self, function_id, **params):
        info = self._registry.functions[function_id]
        return info.fn(self, **params)

    # ------------------------------------------------------------- output
    def log(self, *args):
        self._job.add({"type": "log", "text": " ".join(str(a) for a in args)})

    def progress(self, fraction, text=None):
        self._job.progress = (float(fraction), text)

    def image(self, a, title="", pixel_size=None, log=False, cmap="gray", symmetric=False):
        a = np.asarray(a)
        png = base64.b64encode(to_png(a, log=log, cmap=cmap, symmetric=symmetric)).decode()
        info = {"shape": list(a.shape)}
        if a.ndim == 2:
            info.update(min=float(np.nanmin(a)), max=float(np.nanmax(a)), mean=float(np.nanmean(a)))
        if pixel_size:
            info["pixel_size_nm"] = float(pixel_size) * 1e9
        self._job.add({"type": "image", "title": title, "png": png, "info": info})

    def plot(self, x, ys, title="", xlabel="", ylabel="", labels=None, log_y=False):
        ys = np.atleast_2d(np.asarray(ys, dtype=float))
        x = np.asarray(x, dtype=float)
        labels = labels or ["" for _ in ys]
        self._job.add({"type": "plot", "title": title, "xlabel": xlabel, "ylabel": ylabel, "log_y": bool(log_y),
                       "x": _jsonable(np.nan_to_num(x).tolist()),
                       "series": [{"label": l, "y": _jsonable(np.nan_to_num(y).tolist())} for l, y in zip(labels, ys)]})

    def table(self, rows, title=""):
        if isinstance(rows, dict):
            rows = [{"name": k, "value": v} for k, v in rows.items()]
        self._job.add({"type": "table", "title": title, "rows": _jsonable(list(rows))})

    def text(self, s, title=""):
        self._job.add({"type": "text", "title": title, "text": str(s)})

    # ------------------------------------------------------------- control
    @property
    def stopped(self):
        return self._job.stop

    def check(self):
        if self._job.stop:
            raise Stopped("stopped by the user")

    def sleep(self, seconds):
        t_end = time.time() + seconds
        while time.time() < t_end:
            self.check()
            time.sleep(min(0.05, max(0.0, t_end - time.time())))

    # ------------------------------------------------------------- data
    @property
    def data_dir(self):
        d = Path.home() / "sem_twin_data"
        d.mkdir(exist_ok=True)
        return d

    def save(self, a, name):
        stem = self.data_dir / ("%s_%s" % (time.strftime("%Y%m%d-%H%M%S"), name))
        a = np.asarray(a)
        np.save(str(stem) + ".npy", a)
        if a.ndim == 2:
            Path(str(stem) + ".png").write_bytes(to_png(a))
        self.log("saved", str(stem) + ".npy")
        return str(stem) + ".npy"

    # ------------------------------------------------------------- results
    def emit_result(self, r):
        """Show a function's return value: dict/list -> table, 2-D array -> image, str -> text."""
        if r is None:
            return
        if isinstance(r, tuple):
            for x in r:
                self.emit_result(x)
            return
        if isinstance(r, np.ndarray) and r.ndim >= 2:
            self.image(r, "result")
        elif isinstance(r, dict):
            self.table(r, "result")
        elif isinstance(r, list) and r and isinstance(r[0], dict):
            self.table(r, "result")
        else:
            self.text(_jsonable(r) if not isinstance(r, str) else r, "result")
