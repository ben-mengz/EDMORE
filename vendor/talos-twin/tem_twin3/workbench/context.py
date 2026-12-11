"""
Context passed to every workbench function as its first argument (ctx).

    ctx.m                    AutoScript TemMicroscopeClient (the twin, or a real microscope)
    ctx.acquire(exposure, size)      camera frame -> (numpy array of counts, pixel size in m)
    ctx.image(a, title, pixel_size=None, log=False, cmap="gray", calibration=None)   show an image (numpy 2-D array;
                             calibration = camera.pixel_info(img): nm, or 1/nm + mrad for a diffraction pattern)
    ctx.plot(x, ys, title, xlabel, ylabel, labels)                 show a line plot
    ctx.table(rows, title)   show a table (dict, or list of dicts)
    ctx.log(*args)           write to the output console
    ctx.progress(fraction, text)
    ctx.check()              raise if the user pressed Stop (call it in long loops); ctx.stopped is the flag
    ctx.aligner(**kw)        AutoAligner on this microscope (alignment steps, beam measurement helpers)
    ctx.run(function_id, **params)   call another workbench function
    ctx.is_twin              True when connected to the digital twin
    ctx.twin(key, value)     twin-only configuration call ("metrics", "randomize", "sample")
    ctx.twin_sample(spec)    replace the twin's specimen (dict), returns the new sample
    ctx.data_dir             folder for saved data (Path)
    ctx.save(a, name)        save an array as .npy (and .png for 2-D) in data_dir, returns the path
"""

import base64
import json
import math
import struct
import time
import zlib
from pathlib import Path

import numpy as np


class Stopped(Exception):
    pass


# ----------------------------------------------------------------------------- images
_CMAPS = {
    # piecewise-linear colour maps: (position, r, g, b)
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


def to_png(a, log=False, cmap="gray", lo_pct=0.5, hi_pct=99.5, symmetric=False):
    a = np.asarray(a, dtype=np.float64)
    if np.iscomplexobj(a):
        a = np.abs(a)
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


class Context:
    def __init__(self, job, scope, registry):
        self._job, self._scope, self._registry = job, scope, registry
        self._aligners = []
        self.camera = None
        try:
            from autoscript_tem_microscope_client.enumerations import CameraType
            self.camera = CameraType.BM_CETA
        except Exception:
            pass

    # ------------------------------------------------------------- microscope
    @property
    def m(self):
        return self._scope.client()

    @property
    def is_twin(self):
        return self._scope.is_twin()

    def acquire(self, exposure=0.2, size=512):            # the Talos gives no frame smaller than 512 px
        """Camera frame: (numpy float array of counts, pixel size in m)."""
        self.check()
        img = self.m.acquisition.acquire_camera_image(self.camera, size, exposure)
        try:
            px = float(img.metadata.binary_result.pixel_size.x)
        except Exception:
            px = float("nan")
        return img.data.astype(np.float64), px

    def aligner(self, **kw):
        from tem_twin3.autoalign import AutoAligner
        kw.setdefault("log", self.log)
        al = AutoAligner(self.m, **kw)
        self._aligners.append(al)
        return al

    def twin(self, key, value=None):
        if not self.is_twin:
            raise RuntimeError("Only available on the digital twin (the connected server is a real microscope).")
        k = "twin." + key + ("" if value is None else "=" + (value if isinstance(value, str) else json.dumps(value)))
        r = self.m.service.autoscript.server.configuration.get_value(k)
        try:
            return json.loads(r)
        except Exception:
            return r

    def twin_sample(self, spec=None):
        """Replace the twin's specimen with spec (dict, or "default"); returns the sample now loaded."""
        return self.twin("sample", spec)

    def run(self, function_id, **params):
        info = self._registry.functions[function_id]
        return info.fn(self, **params)

    # ------------------------------------------------------------- output
    def log(self, *args):
        self._job.add({"type": "log", "text": " ".join(str(a) for a in args)})

    def progress(self, fraction, text=None):
        self._job.progress = (float(fraction), text)

    def image(self, a, title="", pixel_size=None, log=False, cmap="gray", symmetric=False, calibration=None):
        a = np.asarray(a)
        png = base64.b64encode(to_png(a, log=log, cmap=cmap, symmetric=symmetric)).decode()
        info = {"shape": list(a.shape)}
        if a.ndim == 2 and not np.iscomplexobj(a):
            info.update(min=float(np.nanmin(a)), max=float(np.nanmax(a)), mean=float(np.nanmean(a)))
        if pixel_size:
            info["pixel_size_nm"] = float(pixel_size) * 1e9
        if calibration:                              # camera.pixel_info: nm in imaging, 1/nm + mrad in diffraction
            info.update({k: v for k, v in calibration.items() if v is not None})
            if calibration.get("projector_mode") == "Diffraction":
                info.pop("pixel_size_nm", None)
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
            for al in self._aligners:
                al.stop_requested = True
            raise Stopped("stopped by the user")

    def sleep(self, seconds):
        t_end = time.time() + seconds
        while time.time() < t_end:
            self.check()
            time.sleep(min(0.05, max(0.0, t_end - time.time())))

    # ------------------------------------------------------------- data
    @property
    def data_dir(self):
        d = Path.home() / "tem_twin_data"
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
