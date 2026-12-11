"""
Connection of multiscale specimens to the running twin (AutoScript server, workbench, MCP).

The twin page keeps doing everything it does (column, illumination, apertures, alignments, camera, detectors).
While a multiscale specimen is active, the page's own specimen is set to vacuum, so that its frames contain only the
illumination (beam shape, intensity, apertures, alignment state).  The AutoScript server then multiplies each camera
frame by the specimen image computed here for exactly the same field of view, optics and stage position:

    camera image   = page frame (vacuum: electrons per pixel)  ×  engine.image(...)          (TEM imaging)
    diffraction    = page frame (vacuum: the transmitted disc) ⊛ spots / halos of the specimen (TEM diffraction):
                     two-beam (mesoscale) at once; for a nano-beam (illuminated disc up to 100 nm radius) the dynamical
                     multislice pattern is computed in the background and replaces it when ready (twin.diffraction)
    STEM signals   = engine.stem(...) for the page's probe, scan field and detector angles     (STEM)

Hooks (three short calls in handlers.py / stem_handlers.py): camera_rate(), stem_signals(), configuration().
Everything is also usable without the twin through VirtualTEM.
"""

import base64
import json
import logging
import math
import threading

import numpy as np

from .context import Cancelled, cancel_check
from .engine import Engine
from .specimen import EXAMPLES, Specimen, build

log = logging.getLogger("tem_twin.multiscale")

VACUUM = {"name": "multiscale specimen (computed by the server)", "grid": False, "server": True,
          "film": {"type": "none", "name": "vacuum", "thickness_nm": 0, "V0": 0, "absorb_per_nm": 0, "holes": 0, "fringes": []},
          "particles": None}
SA_SIZES_UM = [10, 40, 100, 200]
MOBJ = 25.0

_state = {"specimen": None, "engine": None, "saved_sample": None, "last": None, "enabled": True}


def _env_fast():
    import os
    return os.environ.get("TEM_TWIN_FAST", "").strip().lower() in ("1", "true", "yes", "on")


# levels of detail: lod "auto" (atoms from 660 kx on) or "meso" (never atoms: images, diffraction and STEM stay with
# the fast mesoscale models); diffraction "progressive" (two-beam now, dynamical when ready), "meso" or "dynamical"
_mode = {"lod": "meso" if _env_fast() else "auto", "diffraction": "progressive"}
_dyn = {"cache": None, "todo": None, "busy": None, "thread": None, "engine": None, "spec_key": None, "done": 0, "failed": 0}
_dyn_cv = threading.Condition()
DYN_CACHE = 24
_lock = threading.Lock()
_engine_lock = threading.RLock()        # one computation at a time (AutoScript acquisitions and live-view requests)


def active():
    return _state["specimen"] is not None and _state["enabled"]


def current():
    return _state["specimen"]


def status():
    sp = _state["specimen"]
    return {"active": active(), "name": sp.name if sp else None, "spec": sp.spec if sp else None,
            "last": _state.get("last")}


def fast_only():
    """True when every computation is limited to the mesoscale models (twin.lod=meso or TEM_TWIN_FAST=1)."""
    return _mode["lod"] == "meso"


def diffraction_mode():
    return "meso" if fast_only() else _mode["diffraction"]


def activate(spec, link=None, **engine_kw):
    """Make `spec` (Specimen, spec dict, JSON string or name of an example) the twin's specimen.  With a link to the
    twin page, the page's own specimen is replaced by vacuum (and restored by deactivate())."""
    sp = spec if isinstance(spec, Specimen) else build(spec)
    _prefetch.update(tkey=None, todo=[], done=set())
    _dyn_reset()
    with _lock:
        _state["specimen"] = sp
        _state["engine"] = Engine(sp, **engine_kw)
        _state["enabled"] = True
    if link is not None:
        try:
            if _state["saved_sample"] is None:
                _state["saved_sample"] = link.call("sample", spec=None)
            link.call("sample", spec=dict(VACUUM, name="multiscale: " + sp.name))
        except Exception as ex:                       # the server can run without a page (tests)
            log.warning("could not set the page specimen to vacuum: %s", ex)
    log.info("multiscale specimen active: %s", sp.name)
    return sp


def deactivate(link=None, restore=True):
    """Switch the multiscale specimen off.  restore: put the page's previous specimen back (False when the page has
    just loaded a specimen of its own)."""
    _prefetch.update(tkey=None, todo=[], done=set())
    with _lock:
        _state["specimen"] = None
        _state["engine"] = None
    if not restore:
        _state["saved_sample"] = None
        return
    if link is not None:
        saved = _state.pop("saved_sample", None)
        _state["saved_sample"] = None
        try:
            link.call("sample", spec=saved if saved else "default")
        except Exception as ex:
            log.warning("could not restore the page specimen: %s", ex)


# ---------------------------------------------------------------------------------------------- geometry from the page
def _geometry(o, S):
    vo = list(o.get("view_origin_nm") or [S["stage"]["x"], S["stage"]["y"]])
    # off the rotation centre the image walks with focus (beam tilt τ): the page images the point VO + Δf·τ
    tau = o.get("tau_mrad") or (0.0, 0.0)
    df = float(o.get("df_nm", 0.0))
    vo = [vo[0] + df * float(tau[0]) * 1e-3, vo[1] + df * float(tau[1]) * 1e-3]
    stage = o.get("stage_deg") or [S["stage"].get("a", 0.0), S["stage"].get("b", 0.0)]
    return (float(vo[0]), float(vo[1])), (float(stage[0]), float(stage[1])), float(o.get("proj_rot_rad", 0.0)), \
        float(o.get("proj_k3", 0.0)), float(o.get("proj_ks", 0.0))


def camera_rate(link, rate, info, frac, size, half_fov_nm):
    """Camera hook: rate (electrons/s per output pixel of the vacuum page frame, size × size, readout fraction frac)
    -> the same with the specimen.  info: the page's acquire() answer (contains S)."""
    if not active():
        return rate
    S = info["S"]
    o = link.call("optics")
    eng = _state["engine"]
    centre, stage, rot, k3, ks = _geometry(o, S)
    spec_in = bool(o.get("spec_in", S.get("spec", True)))
    if not spec_in:
        return rate
    _preempt()                                         # an acquisition does not wait for the live view
    if S["mode"] == "img":
        field = 2 * half_fov_nm * frac
        with _engine_lock:
            r = eng.image(o, centre, field, size, rot_rad=rot, k3=k3, ks=ks, stage_deg=stage, truth=True,
                          keep_wave=not _lean(), **({"lod": "meso"} if fast_only() else {}))
        _state["last"] = {"kind": "image", "field_nm": field, "n": size, "centre_nm": centre, "lod": r["lod"],
                          "px_nm": r["px_nm"], "seconds": r["seconds"], "objects": r.get("objects")}
        _state["last_maps"] = {k: r[k] for k in ("labels", "instance", "thickness_nm") if k in r}
        return rate * r["image"]
    # diffraction: the vacuum frame is the transmitted disc; every reflection is a copy of it
    sa = o.get("sel_area") or {}
    radius = float(sa.get("r_nm") or 1000.0)
    c = (float(sa.get("x_nm", centre[0])), float(sa.get("y_nm", centre[1])))
    from .. import instrument
    field_mrad = 2e4 / float(instrument.tem_camera_length(S)) * frac     # the page's field: 2 × 10 mm / camera length
    # the beam stop shadows the page frame (× 0.01): the beam shape without it, the shadow on the pattern afterwards
    stop = _stop_factor(size, frac) if S.get("stop") else None
    if stop is not None:
        rate = rate / stop
    tot = float(rate.sum())
    if tot <= 0:
        return rate
    mode = diffraction_mode()
    key = _dyn_key(o, c, radius, stage, size, field_mrad)
    d, pending = None, False
    if mode != "meso" and radius <= _nano_nm():
        hit = _dyn_get(key)
        if hit is None and mode == "dynamical":
            with _engine_lock:
                hit = eng.diffraction_dynamical(o, c, radius, size, field_mrad, stage)
            if hit is not None:
                _dyn_put(key, hit)
        if hit is not None:
            d = dict(hit, pattern=_convolve_beam(hit["pattern"], rate, size))
        elif mode == "progressive":
            pending = _dyn_submit(key, (dict(o), c, radius, size, field_mrad, stage))
    if d is None:
        with _engine_lock:
            d = eng.diffraction(o, c, radius, size, field_mrad, stage, psf=rate)
    _state["last"] = {"kind": "diffraction", "radius_nm": radius, "centre_nm": c, "transmitted": d["transmitted"],
                      "spots": d.get("spots"), "model": d.get("model"), "dynamical_pending": pending,
                      "diffraction_mode": mode}
    P = np.clip(d["pattern"], 0, None) * tot
    return P * stop if stop is not None else P


def _stop_mask(n, frac):
    """The beam stop's shadow on an n × n camera frame covering frac of the screen (the page's stopHit: a rod from the
    bottom edge with a round tip at the centre; screen units of 1/40 of the screen radius)."""
    c = (np.arange(n) - n / 2 + 0.5) / (n / 2) * frac * 40
    U, V = np.meshgrid(c, c)
    px, py = U, -V
    return ((np.abs(px) < 1.3) & (py < 0)) | (np.hypot(px, py) < 2.6)


def _stop_factor(size, frac):
    """The beam stop's transmission on the camera frame exactly as the page frame has it: on the 256-px live frame
    (× 0.01 in the shadow), cropped to the readout area and resized like the frame itself (handlers.acquire_image)."""
    import cv2
    m = np.where(_stop_mask(256, 1.0), 0.01, 1.0).astype(np.float32)
    c = int(round(256 * frac)); c0 = (256 - c) // 2
    crop = m[c0:c0 + c, c0:c0 + c]
    f = cv2.resize(crop, (size, size), interpolation=cv2.INTER_LINEAR if size >= c else cv2.INTER_AREA)
    return np.clip(f, 0.01, 1.0).astype(np.float64)


def _nano_nm():
    from .engine import NANO_BEAM_NM
    return NANO_BEAM_NM


def _convolve_beam(P, rate, n):
    from .engine import _beam_kernel
    ker, h = _beam_kernel(rate, n)
    if ker is None:
        return P
    from scipy.signal import fftconvolve
    return np.clip(fftconvolve(P, ker, mode="same"), 0, None)


def _dyn_key(o, c, radius, stage, size, field_mrad):
    tau = o.get("tau_mrad") or (0.0, 0.0)
    return (float(c[0]), float(c[1]), float(radius), float(stage[0]), float(stage[1]), int(size), float(field_mrad),
            float(o.get("ht_kv", 200)), float(tau[0]), float(tau[1]))


def _same(a, b):
    """Two nano-beam settings give the same pattern: same camera grid and high tension, beam within a tenth of its
    radius (at least 0.5 nm: specimen drift), radius within 5 %, tilt within 0.02 deg, beam tilt within 0.05 mrad."""
    if a is None or b is None or a[5:8] != b[5:8]:
        return False
    tol = max(0.5, 0.1 * a[2])
    return (math.hypot(a[0] - b[0], a[1] - b[1]) <= tol and abs(a[2] - b[2]) <= 0.05 * a[2]
            and abs(a[3] - b[3]) <= 0.02 and abs(a[4] - b[4]) <= 0.02 and abs(a[8] - b[8]) <= 0.05 and abs(a[9] - b[9]) <= 0.05)


def _dyn_reset():
    with _dyn_cv:
        from collections import OrderedDict
        _dyn.update(cache=OrderedDict(), todo=None, engine=None, spec_key=None)


def _dyn_get(key):
    with _dyn_cv:
        c = _dyn["cache"]
        if not c:
            return None
        k = next((k for k in reversed(c) if _same(key, k)), None)
        if k is None:
            return None
        c.move_to_end(k)
        return c[k]


def _dyn_put(key, d):
    with _dyn_cv:
        if _dyn["cache"] is None:
            _dyn_reset()
        _dyn["cache"][key] = d
        while len(_dyn["cache"]) > DYN_CACHE:
            _dyn["cache"].popitem(last=False)


def _dyn_submit(key, job):
    """Queue the dynamical pattern of the latest nano-beam setting (only the latest: older requests are dropped)."""
    with _dyn_cv:
        if _same(_dyn["busy"], key):
            return True
        _dyn["todo"] = (key, job, _state["specimen"])
        _dyn_cv.notify()
        if _dyn["thread"] is None or not _dyn["thread"].is_alive():
            _dyn["thread"] = threading.Thread(target=_dyn_work, daemon=True, name="multiscale-dynamical-diffraction")
            _dyn["thread"].start()
    return True


def _dyn_work():
    """Background worker: its own engine on its own copy of the specimen, so that acquisitions are never blocked."""
    while True:
        with _dyn_cv:
            while _dyn["todo"] is None:
                _dyn_cv.wait()
            key, job, sp = _dyn["todo"]
            _dyn["todo"] = None
            _dyn["busy"] = key
        try:
            if sp is not None and sp is _state["specimen"] and not fast_only():
                if _dyn["spec_key"] is not sp:
                    _dyn["engine"] = Engine(build(sp.spec))
                    _dyn["spec_key"] = sp
                o, c, radius, size, field_mrad, stage = job
                d = _dyn["engine"].diffraction_dynamical(o, c, radius, size, field_mrad, stage)
                if d is not None and sp is _state["specimen"]:
                    _dyn_put(key, d)
                    _dyn["done"] += 1
        except Exception as ex:                       # never let the worker die
            _dyn["failed"] += 1
            log.warning("dynamical diffraction failed: %s", ex)
        finally:
            with _dyn_cv:
                _dyn["busy"] = None


def dynamical_status():
    with _dyn_cv:
        return {"mode": diffraction_mode(), "lod": _mode["lod"], "cached": len(_dyn["cache"] or {}),
                "busy": _dyn["busy"] is not None, "queued": _dyn["todo"] is not None, "done": _dyn["done"],
                "failed": _dyn["failed"]}


def stem_signals(link, r, channels, region=None):
    """STEM hook: replace the page's expected detector fractions r["E"] (base64 float32, n × n) by those of the
    multiscale specimen."""
    if not active():
        return r
    S = r["S"]
    o = link.call("optics")
    eng = _state["engine"]
    centre, stage, _, _, _ = _geometry(o, S)
    sc = o.get("stem_centre_nm") or list(centre)
    rot = math.radians(float(r.get("rot_deg", 0.0)))
    fov = float(r["fov_nm"])
    if region:
        rx, ry, rw = region
        full = fov / rw
        x, y = (rx + rw / 2 - 0.5) * full, -(ry + rw / 2 - 0.5) * full
        sc = [sc[0] + x * math.cos(rot) - y * math.sin(rot), sc[1] + x * math.sin(rot) + y * math.cos(rot)]
    n = int(r["n"])
    o = dict(o)
    st = dict(o.get("stem") or {})
    st.update(alpha_mrad=float(r.get("alpha_mrad", st.get("alpha_mrad", 10.0))), df_nm=float(r.get("defocus_nm", st.get("df_nm", 0.0))))
    o["stem"] = st
    dets = {ch: tuple(r["angles"].get(ch, (0.0, 0.0))) for ch in channels}
    _preempt()
    with _engine_lock:
        res = eng.stem(o, (float(sc[0]), float(sc[1])), fov, n, rot, stage, dets, **({"lod": "meso"} if fast_only() else {}))
    E = dict(r["E"])
    for ch in channels:
        a = res["E"].get(ch)
        if a is not None:
            if r.get("blocked", {}).get(ch):
                a = np.zeros_like(a)
            E[ch] = base64.b64encode(np.ascontiguousarray(a, dtype=np.float32).tobytes()).decode()
    r = dict(r)
    r["E"] = E
    _state["last"] = {"kind": "stem", "fov_nm": fov, "centre_nm": sc, "n": n, "lod": res["lod"]}
    return r


# ---------------------------------------------------------------------------------------------- configuration keys
def configuration(t, key):
    """AutoScript configuration keys (microscope.service.autoscript.server.configuration.get_value):

    twin.msample                 status of the multiscale specimen (JSON)
    twin.msample=<name|json>     activate an example (see twin.mexamples) or a spec dict
    twin.msample=off             back to the page's own specimen
    twin.mexamples               names and descriptions of the example specimens
    twin.mtruth[=<json>]         ground truth: {"region_nm": [x0, y0, x1, y1]} for a region, otherwise the current
                                 field of view (objects + labels of the last image, base64 uint8)
    twin.mdescribe               full description of the active specimen
    twin.lod[=auto|meso]         level of detail: auto (atoms from 660 kx on) or meso (never atoms: every image,
                                 diffraction pattern and STEM frame from the fast mesoscale models; also
                                 TEM_TWIN_FAST=1 at start)
    twin.diffraction[=progressive|meso|dynamical]
                                 nano-beam diffraction (illuminated disc up to 100 nm radius): progressive (default:
                                 two-beam at once, the dynamical multislice pattern from the background as soon as it
                                 is ready, for the same beam, position and tilt), meso (two-beam only) or dynamical
                                 (wait for the multislice pattern); answers the mode and the background status
    Returns None for other keys (the caller continues with its own keys)."""
    if key.startswith("twin.lod"):
        if "=" in key:
            v = key.split("=", 1)[1].strip().lower()
            if v not in ("auto", "meso"):
                raise ValueError("twin.lod=auto|meso")
            _mode["lod"] = v
        return json.dumps(dynamical_status())
    if key.startswith("twin.diffraction"):
        if "=" in key:
            v = key.split("=", 1)[1].strip().lower()
            if v not in ("progressive", "meso", "dynamical"):
                raise ValueError("twin.diffraction=progressive|meso|dynamical")
            _mode["diffraction"] = v
        return json.dumps(dynamical_status())
    if key == "twin.mexamples":
        return json.dumps({k: v.get("name", k) for k, v in EXAMPLES.items()})
    if key == "twin.mdescribe":
        sp = current()
        return json.dumps(sp.describe() if sp else None, default=_json_default)
    if key.startswith("twin.msample"):
        arg = key.split("=", 1)[1].strip() if "=" in key else None
        if arg is None:
            return json.dumps(status(), default=_json_default)
        if arg.lower() in ("off", "none", "default", ""):
            deactivate(t.link)
            return json.dumps(status())
        spec = arg if arg in EXAMPLES else json.loads(arg)
        activate(spec, t.link)
        return json.dumps(status(), default=_json_default)
    if key.startswith("twin.mtruth"):
        arg = json.loads(key.split("=", 1)[1]) if "=" in key else {}
        sp = current()
        if sp is None:
            return json.dumps(None)
        if "region_nm" in arg:
            return json.dumps(sp.truth(*arg["region_nm"]), default=_json_default)
        last = _state.get("last") or {}
        out = {"last": last}
        maps = _state.get("last_maps") or {}
        if "labels" in maps:
            lab = maps["labels"]
            out.update(n=int(lab.shape[0]), labels=base64.b64encode(np.ascontiguousarray(lab, np.uint8).tobytes()).decode(),
                       instance=base64.b64encode(np.ascontiguousarray(maps["instance"], np.int32).tobytes()).decode(),
                       thickness=base64.b64encode(np.ascontiguousarray(maps["thickness_nm"], np.float32).tobytes()).decode(),
                       names={"0": "vacuum / hole", "1": "support film", "2": "particle", "3": "grid", "4": "crystal",
                              "5": "interface / glue", "6": "grain boundary", "7": "defect"})
        return json.dumps(out, default=_json_default)
    return None


def alignment_spot(x_nm, y_nm, search_um=40.0, disc_nm=600.0):
    """A place near (x, y) where the alignments find what they need: support film (amorphous) over a whole disc of
    disc_nm around it, away from the grid bars.  On lacey carbon that is a membrane-filled cell, on holey carbon the
    film between the holes.  None when the specimen has no support film or the area already qualifies."""
    sp = current()
    if sp is None:
        return None
    from . import components as C
    geoms = [c.geom for c in sp.components if isinstance(c, C.AmorphousLayer) and getattr(c, "geom", None) is not None
             and hasattr(c.geom, "parts")]
    if not geoms:
        return None
    geom = geoms[0]
    grid = next((c.grid for c in sp.components if isinstance(c, C.GridBars)), None)
    ring = [(0.0, 0.0)] + [(disc_nm * f * math.cos(a), disc_nm * f * math.sin(a))
                           for f in (0.5, 1.0) for a in np.linspace(0, 2 * math.pi, 8, endpoint=False)]
    ox = np.array([o[0] for o in ring])
    oy = np.array([o[1] for o in ring])

    def good(X, Y):
        P = geom.parts(X[:, None] + ox, Y[:, None] + oy)[0]
        ok = P.min(axis=1) > 0
        if grid is not None:
            ok &= grid.opening_sd(X, Y) > 2000.0
        return ok
    if good(np.array([x_nm]), np.array([y_nm]))[0]:
        return None
    step = 250.0
    for r in np.arange(step, search_um * 1000 + step, 2000.0):      # rings of candidates, nearest first
        g = np.arange(-r, r + step, step)
        X, Y = np.meshgrid(g, g)
        sel = (np.maximum(np.abs(X), np.abs(Y)) > r - 2000.0)
        X, Y = X[sel] + x_nm, Y[sel] + y_nm
        ok = good(X, Y)
        if ok.any():
            d = np.hypot(X[ok] - x_nm, Y[ok] - y_nm)
            k = int(np.argmin(d))
            return float(X[ok][k]), float(Y[ok][k])
    return None


def classmap(t, n):
    """twin.classmap while a multiscale specimen is active: labels in the page's codes (0 unlit, 1 hole, 2 film,
    3 particle, 4 grid) for the current field, from a fresh n × n computation."""
    o = t.link.call("optics")
    S = t.S()
    centre, stage, rot, k3, ks = _geometry(o, S)
    from ..handlers import MAGS
    field = 2 * MAGS[S["mag"]][3]
    with _engine_lock:
        r = _state["engine"].image(o, centre, field, int(n), rot_rad=rot, k3=k3, ks=ks, stage_deg=stage, truth=True)
    lab = r["labels"]
    page = np.choose(np.clip(lab, 0, 7), [1, 2, 3, 4, 2, 2, 2, 2]).astype(np.uint8)
    return {"n": int(n), "data": base64.b64encode(page.tobytes()).decode(), "names": ["unlit", "hole", "film", "particle", "grid"],
            "px_nm": field / n, "origin_nm": {"x": centre[0], "y": centre[1]}, "multiscale": True}


# ---------------------------------------------------------------------------------------------- live view of the page
# The page asks for (1) coarse specimen maps around the field of view ("msmap"), which its own world() samples, so its
# live view, FFT, STEM live scan and segmentation follow the specimen at once, and (2) once the controls have been
# still for a moment, the properly computed image of the current field ("msimg"), which replaces the live frame
# until something changes.  The newest request of each kind wins; older ones still waiting are dropped, and a new view
# (msimg / msmap) or an AutoScript acquisition cancels the live image or tilt prefetch being computed: a computation
# for a view that is gone must never hold the twin (Christoph Koch, 2026-12-07).
_requests = {}
_req_cv = threading.Condition()
_cancel = threading.Event()
_running = {"kind": None}
# tilt prefetch: after the computed image of the current field, the images of the neighbouring stage tilts on a grid
# (step tilt_step°, `ring` steps around) are computed while the page is idle and sent ahead ("mstilt"); while the
# stage is being tilted the page shows the nearest of them at once, until the exact tilt is computed.
_prefetch = {"tkey": None, "todo": [], "done": set(), "link": None, "msg": None}
_worker = {"thread": None}
CLS_PAGE = ["hole (vacuum)", "support film", "particle", "Cu grid bar", "crystal", "interface / glue", "grain boundary", "defect"]


def _preempt():
    """Cancel the live image or tilt prefetch being computed (the next check() inside the computation raises)."""
    if _running["kind"] in ("msimg", "tilt"):
        _cancel.set()


def page_request(link, msg):
    kind = msg.get("type")
    with _req_cv:
        _requests[kind if kind != "msimg" or not msg.get("roi") else "msroi"] = (link, msg)
        if kind == "msmap" or (kind == "msimg" and not msg.get("roi")):
            _prefetch["todo"] = []                     # the tilts around the old view are of no use any more
            _preempt()
        _req_cv.notify()
        if _worker["thread"] is None or not _worker["thread"].is_alive():
            _worker["thread"] = threading.Thread(target=_work, daemon=True, name="multiscale-live")
            _worker["thread"].start()


def _work():
    cancel_check(_cancel.is_set)                       # only this thread's computations can be cancelled
    while True:
        with _req_cv:
            while not _requests:
                if _prefetch["todo"]:
                    break
                _req_cv.wait()
            if not _requests:
                job = _prefetch["todo"].pop(0)
                link, msg = _prefetch["link"], _prefetch["msg"]
                _start("tilt")
            else:
                job = None
        if job is not None:
            try:
                if active():
                    link.send_event(**_tilt_image(msg, job))
            except Cancelled:
                pass
            except Exception as ex:
                log.warning("tilt prefetch failed: %s", ex)
                _prefetch["todo"] = []
            finally:
                _running["kind"] = None
            continue
        with _req_cv:
            kind = next(k for k in ("msmap", "msimg", "msroi") if k in _requests) if any(k in _requests for k in ("msmap", "msimg", "msroi")) \
                else next(iter(_requests))
            link, msg = _requests.pop(kind)
            _start(kind)
        try:
            if not active():
                continue
            if kind == "msmap":
                link.send_event(**_page_map(msg))
            else:
                link.send_event(**_page_image(msg))
                if kind == "msimg":
                    _plan_prefetch(link, msg)
        except Cancelled:                             # a newer view asked: the page is told, quietly
            link.send_event(type="mserr", kind=kind, key=msg.get("key"), error="", cancelled=True)
        except Exception as ex:                       # never let the live view kill the worker
            log.warning("live-view request %s failed: %s", kind, ex)
            link.send_event(type="mserr", kind=kind, key=msg.get("key"), error=str(ex))
        finally:
            _running["kind"] = None


def _start(kind):
    """Called with _req_cv held, as the job is taken: a request arriving from now on can cancel it."""
    _cancel.clear()
    _running["kind"] = "msimg" if kind == "msroi" else kind


def _b64(a, dtype):
    return base64.b64encode(np.ascontiguousarray(a, dtype=dtype).tobytes()).decode()


def _page_map(msg):
    """Specimen map on a specimen-frame grid (rows downwards) for the page's world(): intensity transmission
    (with the diffraction / mass-thickness contrast of the current aperture and tilt), phase σ·V_proj, thickness,
    class and instance."""
    from .context import LOD_MESO, RenderContext
    from .engine import _bilinear
    from .wave import Window
    o = dict(msg["optics"])
    n = int(msg.get("n", 384))
    field = float(msg["field"])
    cx, cy = (float(v) for v in msg["centre"])
    stage = o.get("stage_deg") or [0.0, 0.0]
    px = field / n
    eng = _state["engine"]
    nw = n + 8
    win = Window(0.0, 0.0, nw, px)
    with _engine_lock:
        ctx = RenderContext(o, (cx, cy), win, px, LOD_MESO, stage, seed=eng.specimen.seed, truth=True, atom_budget=eng.atom_budget)
        ctx.want_stem = True
        r = eng.specimen.render_window(ctx)
    psi = r["psi"]
    t = np.abs(psi) ** 2 + (0 if r["inc"] is None else r["inc"])
    vp = r["maps"].get("_vproj")
    ph = ctx.sigma * np.asarray(vp, float) * np.ones(t.shape) if vp is not None else np.angle(psi)
    c = (np.arange(n) - (n - 1) / 2) * px
    XS, YS = np.meshgrid(cx + c, cy - c)
    xb, yb, _ = ctx.spec_to_beam(XS, YS, 0.0)
    x0 = -(nw - 1) / 2 * px
    u, v = (xb - x0) / px, (yb - x0) / px
    out = {"type": "msmap", "k": msg.get("k"), "n": n, "px": px, "cx": cx, "cy": cy,
           "t": _b64(_bilinear(t.astype(np.float32), u, v), np.float32),
           "ph": _b64(_bilinear(ph.astype(np.float32), u, v), np.float32),
           "thick": _b64(_bilinear(r["thick"], u, v), np.float32),
           "cls": _b64(_bilinear(r["cls"], u, v, order=0), np.uint8),
           "names": CLS_PAGE}
    return out


def _lean():
    """TEM_TWIN_LEAN=1 (small machines): the page's live view never computes atoms and no tilt images are prefetched;
    camera acquisitions (AutoScript) still give the full level of detail."""
    import os
    return os.environ.get("TEM_TWIN_LEAN", "").strip().lower() in ("1", "true", "yes", "on")


def _page_image(msg):
    """The properly computed specimen image (relative to vacuum) of the page's current field, screen pixels."""
    o = dict(msg["optics"])
    n = int(msg.get("n", 256))
    eng = _state["engine"]
    cx, cy = (float(v) for v in msg["centre"])
    rot = float(o.get("proj_rot_rad", 0.0))
    k3, ks = (0.0, 0.0) if msg.get("roi") else (float(o.get("proj_k3", 0.0)), float(o.get("proj_ks", 0.0)))
    with _engine_lock:
        r = eng.image(o, (cx, cy), float(msg["field"]), n, rot_rad=rot, k3=k3, ks=ks, stage_deg=o.get("stage_deg") or (0, 0),
                      truth=False, **({"lod": "meso"} if _lean() or fast_only() else {}))
    st = o.get("stage_deg") or (0, 0)
    return {"type": "msimg", "key": msg.get("key"), "tkey": msg.get("tkey"), "a": round(float(st[0]), 6), "b": round(float(st[1]), 6),
            "roi": bool(msg.get("roi")), "n": n, "lod": r["lod"],
            "seconds": r["seconds"], "data": _b64(r["image"], np.float32)}


def _plan_prefetch(link, msg):
    """Queue the grid tilts around the stage tilt of an msimg request (nearest first)."""
    step = float(msg.get("tilt_step", 0) or 0)
    ring = int(msg.get("tilt_ring", 1) or 0)
    tkey = msg.get("tkey")
    if step <= 0 or ring <= 0 or not tkey or _lean() or fast_only():
        _prefetch["todo"] = []
        return
    a, b = (float(v) for v in (msg["optics"].get("stage_deg") or (0.0, 0.0)))
    if tkey != _prefetch["tkey"]:
        _prefetch.update(tkey=tkey, done=set())
    a0, b0 = round(a / step), round(b / step)
    cand = []
    for i in range(-ring, ring + 1):
        for j in range(-ring, ring + 1):
            ta, tb = round((a0 + i) * step, 6), round((b0 + j) * step, 6)
            if abs(ta) > 70 or abs(tb) > 70 or (ta, tb) in _prefetch["done"]:
                continue
            if abs(ta - a) < 1e-6 and abs(tb - b) < 1e-6:
                continue                                      # that is the image just computed
            cand.append((math.hypot(ta - a, tb - b), ta, tb))
    with _req_cv:
        _prefetch.update(link=link, msg=msg, todo=[(ta, tb) for _, ta, tb in sorted(cand)])


def _tilt_image(msg, tilt):
    """Image of the page's field at another stage tilt (prefetch), sent as "mstilt"."""
    ta, tb = tilt
    _prefetch["done"].add((ta, tb))
    o = dict(msg["optics"], stage_deg=[ta, tb])
    n = int(msg.get("n", 256))
    eng = _state["engine"]
    cx, cy = (float(v) for v in msg["centre"])
    # off the eucentric height the page's view origin moves with the tilt by z·sin(tilt) (viewOrigin())
    a, b = (math.radians(float(v)) for v in (msg["optics"].get("stage_deg") or (0.0, 0.0)))
    ze = float(msg.get("ze_nm", 0.0) or 0.0)
    cx += ze * (math.sin(math.radians(tb)) - math.sin(b))
    cy += ze * (math.sin(math.radians(ta)) - math.sin(a))
    with _engine_lock:
        r = eng.image(o, (cx, cy), float(msg["field"]), n, rot_rad=float(o.get("proj_rot_rad", 0.0)),
                      k3=float(o.get("proj_k3", 0.0)), ks=float(o.get("proj_ks", 0.0)), stage_deg=(ta, tb), truth=False,
                      keep_wave=False)
    return {"type": "mstilt", "tkey": msg.get("tkey"), "a": ta, "b": tb, "n": n, "lod": r["lod"], "seconds": r["seconds"],
            "data": _b64(r["image"], np.float32)}


def page_command(link, msg):
    """Specimen-tab commands of the twin page: msload {spec: example name or spec dict}, msoff [keep_page],
    msstate.  Answers with an "msstate" event (status, the example list, or the error)."""
    kind = msg.get("type")
    out = {}
    try:
        if kind == "msload":
            activate(msg["spec"], link)
        elif kind == "msoff":
            deactivate(link, restore=not msg.get("keep_page"))
        if msg.get("example"):
            if msg["example"] not in EXAMPLES:
                raise ValueError("unknown example %r" % msg["example"])
            out["example_spec"] = EXAMPLES[msg["example"]]
    except Exception as ex:
        log.warning("%s failed: %s", kind, ex)
        out["error"] = str(ex)
    st = status()
    if st["active"] and kind == "msload" and isinstance(st["spec"], dict):
        out["spec"] = st["spec"]
    if kind == "msstate" and not msg.get("example"):
        from .materials import SEARCH_DIRS
        out["materials"] = sorted({q.stem for d in SEARCH_DIRS if d.is_dir() for q in d.glob("*.cif")})
    link.send_event(type="msstate", active=st["active"], name=st["name"],
                    examples={k: v.get("name", k) for k, v in EXAMPLES.items()}, **out)


def _json_default(o):
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.floating,)):
        return float(o)
    if isinstance(o, np.ndarray):
        return o.tolist()
    return str(o)
