"""
Free lens control of the TEM twin: the column oracle (challenge 2.4) behind AutoScript.

AutoScript has no call for single lens currents. The twin therefore offers them through its configuration key, like
its other extras (``twin.fullsim``, ``twin.sample``):

    cfg = microscope.service.autoscript.server.configuration
    cfg.get_value("twin.column")                                  # status; the calls below
    cfg.get_value('twin.column={"start": {"level": "L1", "seed": 3}}')
    cfg.get_value('twin.column={"lens": {"projector_lens_1": 1.02}, "deflector": {"image_deflector_upper": [2, 0]}}')
    cfg.get_value('twin.column={"specimen": true, "ht_offset": 5}')
    cfg.get_value('twin.column={"call": "elements"}')            # any oracle method, with "args": {...}
    cfg.get_value('twin.column={"stop": true}')                   # back to the normal twin

While free lens control is on, ``microscope.acquisition.acquire_camera_image(CameraType.BM_CETA, size, exposure)``
returns the camera image of the hidden column instead of the twin's page. size is 4096 / binning (256, 512, 1024, 2048
or 4096). The image comes from emtwin ray tracing (tem_twin3/column_oracle). The twin's own optics are untouched; ``{"stop": true}`` hands the camera back to them.

While it is on, the twin is locked (handlers.py refuses AutoScript calls that change it, the pages' control changes are
refused) and every twin page of the Python engine shows a banner with the values set and each new camera image in its
live view (listen / view_message, engine/views.py). The pages never get the hidden column's parameters.

Every answer is JSON. An image from ``{"call": "acquire", "args": {...}}`` is saved as .npy, and its path is
returned (``image_npy``); add ``"inline": true`` for base64 of zlib-compressed little-endian uint32 as well.
"""
from __future__ import annotations

import base64
import json
import os
import tempfile
import threading
import time
import zlib

import numpy as np

_lock = threading.RLock()
_service = None
_out_dir = None
_last_image = None                 # the last camera image as the twin pages show it (view_image)
_listeners = []                    # callables(msg): the twin pages' views (engine/views.py)
BINNINGS = (1, 2, 4, 8, 16)
VIEW_PX = 512                      # the image a page shows is binned down to at most this size


def listen(fn):
    """Call fn(msg) with a "freelens" message whenever free lens control starts, stops, changes or takes an image."""
    if fn not in _listeners:
        _listeners.append(fn)


def view_message(with_image=True):
    """What a twin page shows of free lens control: only what the user set and the images (never the hidden column)."""
    if _service is None:
        return {"type": "freelens", "active": False}
    st = _service.oracle.state()
    msg = {"type": "freelens", "active": True, "level": st["level"], "seed": st["seed"], "lens": st["lens"],
           "deflector": st["deflector"], "specimen_in": st["specimen_in"], "ht_offset_V": st["ht_offset_V"],
           "acquisitions": st["acquisitions"]}
    if with_image and _last_image is not None:
        msg["image"] = _last_image
    return msg


def _notify(image=None):
    global _last_image
    if image is not None:
        _last_image = image
    msg = view_message(with_image=image is not None)
    for fn in list(_listeners):
        try:
            fn(msg)
        except Exception:          # noqa: BLE001 - a view must not break AutoScript
            pass


def _bin(a, f):
    if f <= 1:
        return a
    h, w = a.shape[0] // f * f, a.shape[1] // f * f
    return a[:h, :w].reshape(h // f, f, w // f, f).mean(axis=(1, 3))


def spot_box(a):
    """(x0, y0, side) of a square around the illuminated part of the image, with a margin; the whole field when
    nothing stands out of the background."""
    n = a.shape[0]
    f = max(1, n // 256)
    small = _bin(a, f)
    bg, ref = float(np.median(small)), float(np.percentile(small, 99.9))
    if ref <= bg * 1.5 + 1:
        return 0, 0, n
    ys, xs = np.nonzero(small > bg + 0.15 * (ref - bg))
    if len(ys) < 4:
        return 0, 0, n
    y0, y1 = np.percentile(ys, (0.2, 99.8))
    x0, x1 = np.percentile(xs, (0.2, 99.8))
    side = int(min(n, max(n // 16, 1.3 * f * (max(y1 - y0, x1 - x0) + 1))))
    cx, cy = f * (x0 + x1 + 1) / 2, f * (y0 + y1 + 1) / 2
    x = int(np.clip(round(cx - side / 2), 0, n - side))
    y = int(np.clip(round(cy - side / 2), 0, n - side))
    return x, y, side


def view_image(img, r):
    """The camera image for the twin pages: cropped to the illuminated spot (spot_box), binned to <= VIEW_PX,
    0.5-99.5 % contrast, 8 bit, base64. crop gives the part of the n x n camera image it shows."""
    a = np.asarray(img, np.float32)
    n = a.shape[0]
    x, y, side = spot_box(a)
    a = _bin(a[y:y + side, x:x + side], -(-side // VIEW_PX))
    lo, hi = np.percentile(a, (0.5, 99.5))
    u8 = np.clip((a - lo) * (255.0 / max(hi - lo, 1e-9)), 0, 255).astype(np.uint8)
    return {"w": int(u8.shape[1]), "h": int(u8.shape[0]), "b64": base64.b64encode(u8.tobytes()).decode("ascii"),
            "size": int(n), "crop": {"x": x, "y": y, "size": int(side)},
            "binning": int(r.get("binning", 0) or 0), "pixel_size_m": float(r.get("pixel_size_m", 0)),
            "exposure_s": float(r.get("exposure_s", 0) or 0), "max_counts": float(np.max(img)),
            "mean_counts": float(np.mean(img)), "t": time.strftime("%H:%M:%S")}


def active():
    return _service is not None


def _dir():
    global _out_dir
    if _out_dir is None:
        _out_dir = os.path.join(tempfile.gettempdir(), "tem_twin_column")
        os.makedirs(_out_dir, exist_ok=True)
    return _out_dir


def _status():
    if _service is None:
        return {"active": False, "levels": _levels(),
                "usage": 'twin.column={"start": {"level": "L1", "seed": 3}} turns free lens control on'}
    o = _service.oracle
    return dict(active=True, **_service.call("info", {}), hidden=o.hidden_parameters(), state=o.state())


def _levels():
    from .column_oracle import LEVELS
    return {k: v["description"] for k, v in LEVELS.items()}


def _acquire_result(r, inline=False):
    img = np.ascontiguousarray(r.pop("image"), "<u4")
    path = os.path.join(_dir(), "column_%s_%d.npy" % (time.strftime("%Y%m%d_%H%M%S"), time.time_ns() % 10 ** 6))
    np.save(path, img)
    r.update(image_npy=path, shape=list(img.shape))
    if inline:
        r["image_b64"] = base64.b64encode(zlib.compress(img.tobytes(), 3)).decode()
    return r


def configure(key):
    """Answer a "twin.column[=<json>]" configuration call (JSON text)."""
    global _service, _last_image
    arg = key.split("=", 1)[1] if "=" in key else ""
    with _lock:
        if not arg.strip():
            return json.dumps(_status())
        a = json.loads(arg)
        if a.get("stop"):
            _service = None
            _notify()
            return json.dumps(_status())
        if "start" in a:
            from .column_oracle.server import Service
            s = a["start"] or {}
            _service = Service(str(s.get("level", "L1")).upper(), int(s.get("seed", 3)), budget=s.get("budget"),
                               allow_truth=False)
            _last_image = None
            _notify()
            return json.dumps(_status())
        if _service is None:
            raise RuntimeError('free lens control is off: twin.column={"start": {"level": "L1", "seed": 3}}')
        out = {}
        for name, exc in (a.get("lens") or {}).items():
            _service.call("set_lens", {"name": name, "excitation": float(exc)})
        for name, xy in (a.get("deflector") or {}).items():
            _service.call("set_deflector", {"name": name, "x": float(xy[0]), "y": float(xy[1])})
        if "specimen" in a:
            _service.call("set_specimen", {"inserted": bool(a["specimen"])})
        if "ht_offset" in a:
            _service.call("set_ht_offset", {"volts": float(a["ht_offset"])})
        if "call" in a:
            method, args = a["call"], dict(a.get("args") or {})
            if method == "acquire":
                o = _service.oracle
                if _service.budget is not None and o.acquisitions >= _service.budget:
                    raise RuntimeError("acquisition budget of %d used up" % _service.budget)
                r = o.acquire(**args)
                r.setdefault("exposure_s", args.get("exposure_s", 0.01))
                shown = view_image(r["image"], r)
                out = _acquire_result(r, bool(a.get("inline")))
                _notify(shown)
                return json.dumps(out, default=lambda v: v.tolist() if hasattr(v, "tolist") else str(v))
            else:
                out = _service.call(method, args)
        elif not out:
            out = _service.oracle.state()
        _notify()
        return json.dumps(out, default=lambda v: v.tolist() if hasattr(v, "tolist") else str(v))


def camera_image(size, exposure):
    """(image uint32, pixel size m, binning, result) for acquire_camera_image while free lens control is on."""
    size = int(size) or 1024
    if 4096 % size or 4096 // size not in BINNINGS:
        raise ValueError("free lens control: camera size must be 256, 512, 1024, 2048 or 4096 px")
    with _lock:
        o = _service.oracle
        if _service.budget is not None and o.acquisitions >= _service.budget:
            raise RuntimeError("acquisition budget of %d used up" % _service.budget)
        r = o.acquire(exposure_s=float(exposure), binning=4096 // size)
        r.setdefault("exposure_s", float(exposure))
        _notify(view_image(r["image"], r))
    return np.asarray(r["image"], np.uint32), r["pixel_size_m"], r["binning"], r
