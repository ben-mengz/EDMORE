"""
AutoScript call handlers for the TEM Alignment Twin.

Every AutoScript TEM client call arrives as (object id, method name, arguments). Calls that have a
physical counterpart in the twin are mapped onto it here, converting between AutoScript's SI units
and the twin's internal units. Every other call (STEM, EDS, EELS, energy filter, ...) is answered by
a typed state store: setters are remembered, getters return the remembered or a default value of the
correct type, and methods succeed without effect. A log line marks these as "not modelled".

Unit conventions (AutoScript side -> twin side):
    beam shift            m        2.5 µm = 1 twin unit (one screen radius at 20 kx, where the beam is aligned)
    image shift           m        2.5 µm = 1 projector-alignment unit
    beam tilt             rad      1 mrad = 1 twin unit
    gun tilt              logical  1      = 1 twin unit
    condenser stigmator   logical  1      = 1 twin unit
    objective stigmator   logical  1      = 100 nm two-fold astigmatism
    C2 aperture position  m        20 µm  = 1 twin unit
    obj. aperture pos.    m        2 µm   = 1 mrad
    defocus               m        twin objective focus offset in nm
    focus                 -1 .. 1  ±30 µm objective focus range
    intensity             0 .. 1   brightness slider / 100
    stage x, y, z         m        twin stage x, y in nm, z in µm
"""

import base64
import logging
import math
import time

import cv2
import numpy as np
from .api_backend import DT, DTD, DynamicObjectHandle, st, md_mod

from .catalog import CALLS
from .api_errors import TwinApiError
from . import server_profile
from . import calibration
from . import autofunctions
from . import camera as ceta

log = logging.getLogger("tem_twin.handlers")

_ENV = {"DataType": DT, "DataTypeDefinition": DTD}
RETURN_TYPE = {(o, m): (eval(r, _ENV) if r else None) for o, m, r, _py in CALLS}

# ------------------------------------------------------------------ twin calibration
BS_M, PROJ_M, BT_RAD, OBJSTIG_NM = 2.5e-6, 2.5e-6, 1e-3, 100.0
C2_M, OBJ_M = 20e-6, 2e-6
FOCUS_RANGE_NM = 30000.0
XO = 45.0                                     # brightness at crossover
C2_SIZES_UM = [50, 70, 150]                  # Talos condenser apertures
OBJ_SIZES_UM = [10, 20, 40]
SA_SIZES_UM = [10, 40, 100, 200]
SA_M = 10e-6                                  # SA aperture position: 10 µm per twin unit
SPOT_MAX = 9                                  # spot sizes modelled by the twin (Talos has 1-11)
# Magnification steps, identical to the table in the twin page: the four Talos ranges LM (objective lens nearly
# off), Mi, SA (up to ~400 kx) and Mh (up to 1.5 Mx) - Talos Basic General Information pp. 69-71, 137-140
RANGES = ("LM", "Mi", "SA", "Mh")
MAG_TABLE = {                                 # Talos values; the instrument profile's optics: replaces them at start
    "LM": [25, 34, 46, 62, 84, 115, 155, 210, 280, 380, 520, 700, 940, 1250, 1700, 2300],
    "Mi": [2600, 3400, 4400, 5700, 7300, 9500],
    "SA": [11500, 14500, 20000, 25500, 33000, 43000, 57000, 74000, 97000, 125000, 160000, 205000, 260000, 330000,
           400000],
    "Mh": [520000, 650000, 790000, 1050000, 1300000, 1500000],
}
MAGS = [(mag, sub, "LM" if sub == "LM" else "HM", 5e7 / mag)   # nominal, sub-mode, objective lens mode, half FOV (nm)
        for sub in RANGES for mag in MAG_TABLE[sub]]


def mag_index(nominal, objective_mode=None):
    indices = [i for i, mag in enumerate(MAGS) if objective_mode is None or mag[2] == objective_mode]
    if not indices:
        raise TwinApiError("Objective lens mode %s is not available on this instrument" % objective_mode)
    return min(indices, key=lambda i: abs(math.log(MAGS[i][0] / nominal)))
STEM_SCREEN_MM = 6.0                                          # screen field radius in camera-plane units (page STEM.screenR)
CAMERA = "BM-Ceta"
CAMERA_PIXEL_M = 14e-6
# Camera model: tem_twin3/camera.py (BM-Ceta / Ceta 16M); its parameters live in the page state S.cam.model.
COUNTS_PER_S = 4000.0

_handlers = {}


def on(obj, *methods):
    def deco(fn):
        for m in methods:
            _handlers[(obj, m)] = fn
        return fn
    return deco


# While free lens control is on (column_mode.py) the twin's own controls are locked: reads, acquisitions and the
# configuration call (twin.column) keep working, every call that changes the twin is refused.
_FREE_LENS_OPEN = ("Acquisition", "Service.AutoScript", "Service.System", "DynamicObjects.CameraDetector")
_FREE_LENS_READS = ("Get", "Read", "Is", "Measure")


def _free_lens_locked(key):
    obj, method = key
    if method.endswith("_GET") or method.startswith(_FREE_LENS_READS):
        return False
    if obj.startswith(_FREE_LENS_OPEN) or (obj == "Detectors" and method.startswith("Get")):
        return False
    from . import column_mode
    return column_mode.active()


def hid(v):
    return getattr(v, "id", v)


def P(x, y):
    return st.Point(float(x), float(y))


def _multiscale():
    """The multiscale-specimen bridge when a multiscale specimen is active (tem_twin3/multiscale), else None."""
    try:
        from .multiscale import twin_bridge
    except Exception as ex:                                    # pragma: no cover - optional module
        log.debug("multiscale module not available: %s", ex)
        return None
    return twin_bridge if twin_bridge.active() else None


class TwinMicroscope:
    """Dispatcher: (object id, method, args) -> (return type, value)."""

    def __init__(self, link):
        self.link = link
        self.store = {}
        self.defocus_ref_nm = 0.0
        self.tilt = {"a": 0.0, "b": 0.0}          # unused: the tilt now lives in the page (stage.a, stage.b)
        self.unmodelled = set()

    # -------------------------------------------------------------- dispatch
    def __call__(self, object_id, method, args):
        key = ("" if object_id == "TemMicroscope" else object_id.replace("TemMicroscope.", "", 1), method)
        if key not in RETURN_TYPE and key not in _handlers:
            raise TwinApiError("Unknown AutoScript call %s.%s" % key)
        rt = RETURN_TYPE.get(key)
        if _free_lens_locked(key):
            raise TwinApiError("Free lens control is on: the twin's optics, stage and vacuum are locked. Stop it with "
                               'configuration.get_value(\'twin.column={"stop": true}\') to use the twin again')
        handled, value = server_profile.intercept(self, key, args)   # the instrument's server refuses / answers
        if not handled:
            fn = _handlers.get(key)
            value = fn(self, *args) if fn else self._fallback(key, rt, args)
            value = server_profile.after(self, key, args, value)
        if rt is None:
            return DT.VOID, None
        return rt, value

    def _fallback(self, key, rt, args):
        obj, method = key
        handle = hid(args[0]) if args and hasattr(args[0], "id") else None
        if key not in self.unmodelled:
            self.unmodelled.add(key)
            log.info("not modelled in the twin, answered from the state store: %s.%s", obj, method)
        if method.endswith("_SET"):
            self.store[(obj, handle, method[:-4])] = args[-1]
            return None
        if method.endswith("_GET"):
            k = (obj, handle, method[:-4])
            return self.store[k] if k in self.store else default_value(rt)
        return default_value(rt)

    # -------------------------------------------------------------- twin state helpers
    def state(self):
        return self.link.state()

    def S(self):
        return self.state()["S"]

    def set(self, **patch):
        return self.link.set(**patch)

    def half_fov_nm(self, S=None):
        S = S or self.S()
        return MAGS[S["mag"]][3]



def default_value(dtd):
    if dtd is None or dtd == DT.VOID:
        return None
    if dtd == DT.DOUBLE:
        return 0.0
    if dtd in (DT.INT32, DT.INT64):
        return 0
    if dtd == DT.BOOL:
        return False
    if dtd == DT.STRING:
        return ""
    if dtd == DT.BYTE_ARRAY:
        return b""
    if dtd.primary_id == DT.LIST_PRIMARY_ID:
        return []
    if dtd.primary_id == DT.STRUCTURE_PRIMARY_ID:
        return build_structure(dtd.secondary_id)
    if dtd.primary_id == DT.DYNAMIC_OBJECT_HANDLE_PRIMARY_ID:
        return DynamicObjectHandle(dtd.secondary_id)
    return None


def build_structure(name):
    cls = getattr(st, name, None) or getattr(md_mod, name, None)
    if cls is None:
        raise TwinApiError("Structure %s is not available" % name)
    inst = cls()
    fill_all = name in ("Limits", "Point")          # the real server always fills these (0.0, not None)
    for item in getattr(inst, "_items", {}).values():
        if item.value is None and (fill_all or not item.is_optional):
            item.set_value(default_value(item.dtd))
    for fname, ftype, optional in getattr(inst, "_fields", ()):      # openscript structures (no AutoScript wheels)
        if getattr(inst, fname) is None and (fill_all or not optional):
            if ftype in _PRIMITIVE:
                setattr(inst, fname, _PRIMITIVE[ftype])
            elif ftype and ftype.startswith("List["):
                setattr(inst, fname, [])
            elif ftype and (getattr(st, ftype, None) is not None):
                setattr(inst, fname, build_structure(ftype))
    return inst


_PRIMITIVE = {"float": 0.0, "Real": 0.0, "int": 0, "Integral": 0, "bool": False, "str": ""}


# ====================================================================== service / system
@on("Service.System", "Name_GET")
def _(t): return "TEM Alignment Twin"
@on("Service.System", "SerialNumber_GET")
def _(t): return "TWIN-0001"
@on("Service.System", "Version_GET")
def _(t): return "tem-alignment-twin 1.0"
@on("Service.AutoScript.Server", "Version_GET")
def _(t): return "1.17.0 (TEM Alignment Twin server)"
@on("Service.AutoScript.Server", "IsOffline_GET")
def _(t): return False
@on("Service.AutoScript.Server.Configuration", "GetValue")
def _(t, key):
    """Twin extras through AutoScript's configuration call (for benchmarking and ML):
    "twin.metrics" -> hidden misalignments as JSON; "twin.randomize=<seed>" -> new misaligned column;
    "twin.sample[=<json>|default]" -> read or replace the specimen; "twin.column[=<json>]" -> free lens control
    of a hidden as-built column (column_mode.py)."""
    import json
    if key.startswith("twin.camlog"):              # exposure log of the BM-Ceta (over-exposure, camera safety)
        if key.endswith("=reset"):
            CAMLOG.clear()
        return json.dumps({"limits": camera_limits(), "frames": CAMLOG[-2000:]})
    if key.startswith(("twin.msample", "twin.mexamples", "twin.mtruth", "twin.mdescribe")):   # multiscale specimens
        from .multiscale import twin_bridge
        return twin_bridge.configuration(t, key)
    if key.startswith("twin.lod"):                 # "twin.lod[=auto|meso]": meso = never atoms, every frame fast
        from .multiscale import twin_bridge
        return twin_bridge.configuration(t, key)
    if key.startswith("twin.diffraction"):         # "twin.diffraction[=progressive|meso|dynamical]": nano-beam patterns, two-beam at once, dynamical when ready
        from .multiscale import twin_bridge
        return twin_bridge.configuration(t, key)
    if key.startswith("twin.classmap") and _multiscale() is not None:
        n = key.split("=", 1)[1] if "=" in key else "256"
        return json.dumps(_multiscale().classmap(t, int(n)))
    if key == "twin.metrics":
        return json.dumps(t.link.call("metrics"))
    if key.startswith("twin.column"):              # free lens control of a hidden as-built column (column_mode.py)
        from . import column_mode
        try:
            return column_mode.configure(key)
        except (ValueError, KeyError, TypeError, RuntimeError, PermissionError) as ex:
            raise TwinApiError("twin.column: %s" % ex)
    if key.startswith("twin.sample"):              # "twin.sample" -> current sample; "twin.sample=<json>|default" -> replace it
        arg = key.split("=", 1)[1] if "=" in key else None
        spec = None if arg is None else ("default" if arg.strip() == "default" else json.loads(arg))
        if spec is not None and _multiscale() is not None:  # the page's own specimen replaces a multiscale one
            _multiscale().deactivate(restore=False)
        return json.dumps(t.link.call("sample", spec=spec))
    if key == "twin.vacuum":                       # gauges (Pa), state, airlock, valves
        return json.dumps(_vac(t))
    if key.startswith("twin.holdertype"):          # "twin.holdertype=DoubleTilt|SingleTilt": which holder is loaded
        import os
        if "=" in key:
            v = key.split("=", 1)[1].strip()
            if v not in ("SingleTilt", "DoubleTilt"):
                raise TwinApiError("twin.holdertype: SingleTilt or DoubleTilt")
            os.environ["TEM_TWIN_HOLDER"] = v
        return os.environ.get("TEM_TWIN_HOLDER") or "profile default"
    if key.startswith("twin.holder="):             # "twin.holder=in|out": specimen holder through the airlock
        return json.dumps(t.link.call("holder", **{"in": key.split("=", 1)[1].strip().lower() == "in"}))
    if key.startswith("twin.classmap"):            # "twin.classmap[=<n>]" -> ground-truth region labels (base64 uint8, n×n)
        n = key.split("=", 1)[1] if "=" in key else "256"
        return json.dumps(t.link.call("classmap", n=int(n)))
    if key == "twin.normalize":                    # lens normalisation: clears the hysteresis offsets
        return json.dumps(t.link.call("normalize"))
    if key.startswith("twin.fullsim"):
        # optional full simulation with emtwin (Runge-Kutta ray tracing, rays -> wave, abTEM, NeXus file):
        # "twin.fullsim?" -> available or not; "twin.fullsim[=tem|diffraction|stem][,<camera size>]" -> run on
        # the current state (mode: the twin's own if omitted); returns file, image (.npy), seconds, applied state
        from . import fullsim
        if key == "twin.fullsim?":
            ok, why = fullsim.available()
            return json.dumps({"available": ok, "info": why})
        ok, why = fullsim.available()
        if not ok:
            raise TwinApiError(why)
        arg = key.split("=", 1)[1] if "=" in key else ""
        parts = [a.strip() for a in arg.split(",") if a.strip()]
        mode = next((a for a in parts if a in fullsim.CONFIGS), None)
        size = next((int(a) for a in parts if a.isdigit()), None)
        r = fullsim.run(fullsim.twin_state_from_server(t), mode=mode, size=size, log=log.info)
        npy = r["file"][:-4] + ".npy"
        np.save(npy, r["image"].astype(np.float32))
        return json.dumps({"file": r["file"], "image_npy": npy, "shape": list(r["image"].shape),
                           "pixel_size_m": r["pixel_size_m"], "mode": r["mode"], "seconds": round(r["seconds"], 1),
                           "configuration": r["config"], "event": r["event"], "applied": r["applied"]})
    if key.startswith("twin.camera") or key.startswith("twin.detector"):
        # "twin.camera" -> BM-Ceta model and settings; "twin.camera=<json>" -> change the model (counts_per_e,
        # full_well, read_noise, bias, dqe0, mtf_f0, gain_sigma, enabled) or the page settings (frames, correction)
        arg = key.split("=", 1)[1] if "=" in key else None
        cam = _cam(t)
        if arg:
            d = json.loads(arg)
            patch = {k: d.pop(k) for k in ("frames", "correction", "in") if k in d}
            if d:
                patch["model"] = dict(cam["model"], **d)
            t.set(cam=patch)
            cam = _cam(t)
        return json.dumps(cam)
    if key.startswith("twin.exitwave"):            # exit-wave library: list / compute / import / use / image
        from . import exitwave
        a = json.loads(key.split("=", 1)[1]) if "=" in key else {}
        if "compute" in a:
            c = a["compute"]
            return json.dumps(exitwave.compute(c["cif"], zone=c.get("zone", [0, 0, 1]), thickness_nm=c.get("thickness_nm", 5),
                                               kv=c.get("kv") or t.S()["ht"] or 200, fov_nm=c.get("fov_nm", 4.0),
                                               phonons=c.get("phonons", 0), name=c.get("name")))
        if "series" in a:                          # thickness series (exit-wave specimen: films and particles)
            c = a["series"]
            return json.dumps(exitwave.compute_series(c["cif"], zone=c.get("zone", [0, 0, 1]),
                                                      max_thickness_nm=c.get("max_thickness_nm", 20), step_nm=c.get("step_nm", 2),
                                                      kv=c.get("kv") or t.S()["ht"] or 200, fov_nm=c.get("fov_nm", 4.0),
                                                      phonons=c.get("phonons", 0), name=c.get("name")))
        if "tilt_series" in a:                     # background job: thickness series on a grid of tilts
            c = a["tilt_series"]
            return json.dumps(exitwave.start_job("tilt_series", cif=c["cif"], zone=c.get("zone", [0, 0, 1]),
                                                 max_thickness_nm=c.get("max_thickness_nm", 20), step_nm=c.get("step_nm", 2),
                                                 tilt_max_deg=c.get("tilt_max_deg", 2), tilt_step_deg=c.get("tilt_step_deg", 0.5),
                                                 kv=c.get("kv") or t.S()["ht"] or 200, fov_nm=c.get("fov_nm", 4.0), name=c.get("name")))
        if "tilt_dataset" in a:                    # background job: square tilt grid, one file per tilt, resumable
            c = a["tilt_dataset"]
            return json.dumps(exitwave.start_job("tilt_dataset", cif=c["cif"], zone=c.get("zone", [0, 0, 1]),
                                                 max_thickness_nm=c.get("max_thickness_nm", 20), step_nm=c.get("step_nm", 2),
                                                 tilt_max_deg=c.get("tilt_max_deg", 10), tilt_step_deg=c.get("tilt_step_deg", 1),
                                                 kv=c.get("kv") or t.S()["ht"] or 200, fov_nm=c.get("fov_nm", 4.0), name=c.get("name")))
        if "job" in a:
            return json.dumps(exitwave.job(a["job"], stop=bool(a.get("stop"))))
        if "import" in a:
            return json.dumps(exitwave.import_nxs(a["import"], kv=a.get("kv") or t.S()["ht"] or 200))
        if "use" in a:
            return json.dumps(exitwave.use(a["use"]))
        if "image" in a:
            o = t.link.call("optics")
            r = exitwave.image(o, n_out=int(a["image"].get("n", 512)), field_nm=a["image"].get("field_nm"),
                               thickness_nm=a["image"].get("thickness_nm"))
            img = r.pop("image")
            return json.dumps(dict(r, n=img.shape[0], data=base64.b64encode(img.astype(np.float32).tobytes()).decode()))
        return json.dumps(dict(exitwave.status(), waves=exitwave.library()))
    if key == "twin.calibration":                 # the calibration to the real instrument: every value with its source
        return json.dumps(calibration.summary(), default=str)
    if key.startswith("twin.scenario"):            # "twin.scenario={"beam_offset_nm": {"<mag>": [x, y]}}" (replays)
        arg = json.loads(key.split("=", 1)[1]) if "=" in key else {}
        return json.dumps(t.link.call("calibrate", **{k: v for k, v in arg.items() if k in ("beam_offset_nm",)}))
    if key == "twin.instrument":                  # instrument profile: name, operation modes, high tension, detectors
        from . import instrument
        return json.dumps(instrument.summary())
    if key.startswith("twin.cif"):                 # "twin.cif={"path"|"text": ..., "form", "zone", ...}" -> load a CIF crystal
        from . import cif_service
        arg = key.split("=", 1)[1] if "=" in key else None
        return json.dumps(cif_service.load(t.link, json.loads(arg)) if arg else cif_service.current())
    if key.startswith("twin.simulate"):            # "twin.simulate={"mode", "engine", "thickness_nm", ...}" -> images (base64 float32)
        from . import cif_service
        arg = key.split("=", 1)[1] if "=" in key else "{}"
        return json.dumps(cif_service.simulate(t.link, json.loads(arg)))
    if key.startswith("twin.column"):              # ray diagram of the column: {svg, png (base64), planes, mode}
        arg = key.split("=", 1)[1] if "=" in key else None
        return json.dumps(t.link.call("column", **(json.loads(arg) if arg else {})))
    if key.startswith("twin.truth"):                # ground-truth labels of the current view: {"kind": "tem"|"stem", "n", "frac"}
        arg = json.loads(key.split("=", 1)[1]) if "=" in key else {}
        return json.dumps(t.link.call("truth", timeout=600.0, kind=arg.get("kind", "tem"), n=int(arg.get("n", 512)),
                                      frac=float(arg.get("frac", 1.0))))
    if key.startswith("twin.state"):                # "twin.state={...}": change twin-only settings, e.g. {"drift": false}
        arg = json.loads(key.split("=", 1)[1]) if "=" in key else {}
        # ishift: nm per unit of intensity (null: from the misalignment); calign: condenser alignment (C2 lens centre)
        # calStage: the hidden stage-calibration offset (nm) the stage builds up move by move; {"x": 0, "y": 0}
        # clears it (benchmarks reset it so every seed starts alike, MLM3 3.13)
        # betaZ_um: the beta-tilt axis this far above the alpha eucentric height (0: both axes eucentric together)
        # stageErrors: false makes stage moves exact (no backlash, no hidden scale of x/y moves, no tilt backlash);
        # true / unset: as the Talos stage moved (calibration.Stage)
        allowed = {k: v for k, v in arg.items()
                   if k in ("drift", "projector", "ishift", "calign", "calStage", "betaZ_um", "stageErrors")}
        if "licence" in arg or "license" in arg:     # "open": the twin answers every call; "real_talos": refuses as the Talos
            server_profile.set_licence_profile(arg.get("licence", arg.get("license")))
        if allowed:
            t.set(**allowed)
        if "calStage" in allowed:                    # and the stage's backlash memory (last move direction per axis)
            calibration.stage.reset()
        if arg.get("level") or arg.get("mis"):       # misalignment and drift level (perfect / slight / realistic / poor / severe)
            t.link.call("misalign", level=arg.get("level") or "custom", params=arg.get("mis") or {})
        S = t.S()
        out = {k: S.get(k) for k in ("drift", "projector", "ishift", "calign", "calStage", "betaZ_um")}
        out["stageErrors"] = S.get("stageErrors") is not False
        out["licence"] = server_profile.licence_profile()
        out["misalignment"] = t.link.call("misstate")
        return json.dumps(out)
    if key.startswith("twin.randomize"):
        seed = key.split("=", 1)[1] if "=" in key else None
        return str(t.link.call("randomize", seed=int(seed) if seed else None))
    return ""
@on("Service.Simulator", "SetSpecimenHolder")
def _(t, holder):                                   # through the airlock, as the page's Insert holder button
    t.link.call("holder", **{"in": str(holder).lower() not in ("", "none")})
@on("Service.Simulator", "SetAcceleratorOn")
def _(t):
    from . import instrument
    t.set(ht=max(instrument.current()["high_tension_kv"]))
@on("Service.Simulator", "SetAcceleratorOff")
def _(t): t.set(ht=0)


# ====================================================================== vacuum
# The page models the gauges, the specimen airlock and the interlock (vacuum(): state Ready/Busy, column pressure);
# the column valves open only when the column vacuum is ready (otherwise column_valves.state is "NotAllowed").
def _vac(t):
    try:
        return t.link.call("vacuum")
    except TwinApiError as ex:
        if "unknown command" in str(ex):              # an older twin page without the vacuum model
            return {"state": "Ready", "ready": True, "valves": "Opened" if t.S().get("valves") else "Closed"}
        raise


@on("Vacuum", "State_GET")
def _(t): return _vac(t)["state"]
@on("Vacuum.ColumnValves", "Open")
def _(t):
    v = _vac(t)
    if not v["ready"]:
        raise TwinApiError("Column valves cannot be opened: the column vacuum is not ready (%s Pa, needs < %s Pa%s). "
                           "Wait until microscope.vacuum.state is Ready." % (
                               "%.1e" % v.get("column_Pa", float("nan")), "%.0e" % v.get("ready_below_Pa", 5e-5),
                               ", specimen airlock pre-pumping" if v.get("airlock") else ""))
    t.set(valves=True)
@on("Vacuum.ColumnValves", "Close")
def _(t): t.set(valves=False)
@on("Vacuum.ColumnValves", "State_GET")
def _(t): return _vac(t)["valves"]


# ====================================================================== source / high tension
def _ht_get(t):
    return float(t.S()["ht"]) * 1e3


def _ht_set(t, volts):
    from . import instrument
    v = float(volts)
    kv = instrument.ht_nearest(v)                    # the instrument's value nearest to v (0: off)
    allowed = instrument.current()["high_tension_kv"]
    if kv and kv not in allowed:
        raise TwinApiError("%.0f kV is not available on %s (high tension: %s kV)" % (
            v / 1e3, instrument.current()["name"], ", ".join(str(k) for k in allowed)))
    t.set(ht=kv)


def _ht_limits(t):
    from . import instrument
    kv = instrument.current()["high_tension_kv"]
    return st.Limits(min(kv) * 1e3, max(kv) * 1e3)


for _o in ("Source.AccelerationVoltage", "Optics.AccelerationVoltage"):
    on(_o, "Value_GET")(_ht_get)
    on(_o, "Value_SET")(_ht_set)
    on(_o, "Limits_GET")(_ht_limits)
on("Source", "IsAcceleratorOn_GET")(lambda t: t.S()["ht"] > 0)
on("Optics", "IsAcceleratorOn_GET")(lambda t: t.S()["ht"] > 0)
on("Source", "Type_GET")(lambda t: "SFEG")


# ====================================================================== beam blanking
@on("Optics", "Blank")
@on("Optics.Blanker", "Blank")
def _(t): t.set(beam=False)
@on("Optics", "Unblank")
@on("Optics.Blanker", "Unblank")
def _(t): t.set(beam=True)
@on("Optics", "IsBeamBlanked_GET")
@on("Optics.Blanker", "IsBeamBlanked_GET")
def _(t): return not t.S()["beam"]


# ====================================================================== optical modes
@on("Optics", "OpticalMode_GET")
def _(t): return "Tem"
@on("Optics", "OpticalMode_SET")
def _(t, mode):
    if mode != "Tem":
        raise TwinApiError("Only TEM mode is modelled in the twin; STEM is not available yet.")
@on("Optics", "ProjectorMode_GET")
def _(t): return "Imaging" if t.S()["mode"] == "img" else "Diffraction"
@on("Optics", "ProjectorMode_SET")
def _(t, mode):
    if mode != "Imaging":
        from . import instrument
        instrument.require("tem_diffraction", "Diffraction mode")
    t.set(mode="img" if mode == "Imaging" else "diff")
@on("Optics", "ObjectiveLensMode_GET")
def _(t): return MAGS[t.S()["mag"]][2]
@on("Optics", "ObjectiveLensMode_SET")
def _(t, mode):
    S = t.S()
    lm = MAGS[S["mag"]][2] == "LM"
    if mode == "LM" and not lm:
        t.set(mag=mag_index(1700, "LM"))
    elif mode == "HM" and lm:
        t.set(mag=mag_index(20000, "HM"))
    elif mode not in ("LM", "HM"):
        raise TwinApiError("Objective lens mode %s is not modelled" % mode)
@on("Optics", "IlluminationMode_GET")
def _(t): return "Parallel"
@on("Optics", "ProbeMode_GET")
def _(t): return "MicroProbe"


# ====================================================================== intensity, spot, beam size
@on("Optics", "Intensity_GET")
def _(t): return t.S()["bright"] / 100.0
@on("Optics", "Intensity_SET")
def _(t, v): t.set(bright=float(np.clip(v, 0, 1)) * 100.0)
@on("Optics", "SpotSizeIndex_GET")
def _(t): return int(t.S()["spot"])
@on("Optics", "SpotSizeIndex_SET")
def _(t, v):
    if not 1 <= int(v) <= 11:
        raise TwinApiError("Spot size index must be between 1 and 11")
    t.set(spot=int(min(v, SPOT_MAX)))
# Illuminated diameter from the twin's condenser model (crossover position x cone angle, source image size)
def _beam_diameter_call():
    """False when the twin answers like a two-condenser AutoScript server, which has no beam diameter control."""
    import os
    if os.environ.get("TEM_TWIN_NO_BEAM_DIAMETER", "").strip() not in ("", "0"):
        return False
    from . import settings
    return bool(settings.get()["server"].get("beam_diameter_call", True))


def _no_beam_diameter():
    if not _beam_diameter_call():
        raise server_profile.server_error("BeamDiameter is only available on systems with three condenser lenses.")


@on("Optics", "BeamDiameter_GET")
def _(t):
    _no_beam_diameter()
    return 2 * float(t.state()["lens"]["rill"]) * 1e-9
@on("Optics", "BeamDiameter_SET")
def _(t, d):
    _no_beam_diameter()
    L = t.state()["lens"]
    r = float(d) / 2 / 1e-9
    z = np.sqrt(max(r * r - L["rprobe"] ** 2, 0.0)) / (L["alpha"] * L["kc2"])
    t.set(bright=float(np.clip(L["xo"] + z * 100.0, 0, 100)))     # over-focus side of crossover
@on("Optics", "ConvergenceAngle_GET")
def _(t): return float(t.state()["illum"])


# ====================================================================== focus
# The focus calls act on the lens that focuses the image: the objective in HM, the diffraction lens in LM
# (Talos guide Table 7)
def _lm(S): return MAGS[S["mag"]][2] == "LM"
def _defocus_get(t):
    S = t.S()
    return (S["dfLM"] if _lm(S) else S["dfc"] - t.defocus_ref_nm) * 1e-9
def _defocus_set(t, v):
    if _lm(t.S()):
        t.set(dfLM=float(v) / 1e-9)
    else:
        t.set(dfc=float(v) / 1e-9 + t.defocus_ref_nm)
def _focus_get(t):
    S = t.S()
    return S["dfLM"] / (100 * FOCUS_RANGE_NM) if _lm(S) else S["dfc"] / FOCUS_RANGE_NM
def _focus_set(t, v):
    v = float(np.clip(v, -1, 1))
    if _lm(t.S()):
        t.set(dfLM=v * 100 * FOCUS_RANGE_NM)
    else:
        t.set(dfc=v * FOCUS_RANGE_NM)
def _reset_defocus(t):
    if not _lm(t.S()):
        t.defocus_ref_nm = t.S()["dfc"]


for _o in ("Optics", "Optics.Focusing.Tem"):
    on(_o, "Defocus_GET")(_defocus_get)
    on(_o, "Defocus_SET")(_defocus_set)
    on(_o, "Focus_GET")(_focus_get)
    on(_o, "Focus_SET")(_focus_set)
    on(_o, "ResetDefocus")(_reset_defocus)


# ====================================================================== magnification / camera length
def _mag_data(i):
    nom, sub, olm, _R = MAGS[i]
    label = "%s %s x" % (sub, np.format_float_positional(nom, trim="-"))
    return st.MagnificationData(float(nom), float(nom) * 0.98, 0.0, label, sub, olm)


@on("Optics.Magnification", "AvailableValues_GET")
def _(t): return [_mag_data(i) for i in range(len(MAGS))]
@on("Optics.Magnification", "Value_GET")
def _(t): return _mag_data(t.S()["mag"])
@on("Optics.Magnification", "Value_SET")
def _(t, v):
    nominal = float(v.nominal)
    if not math.isfinite(nominal) or nominal <= 0:
        raise TwinApiError("Magnification %g is not available; use magnification.available_values" % v.nominal)
    sub_mode = getattr(v, "magnification_sub_mode", None)
    log_nominal = math.log(nominal)
    i = min(range(len(MAGS)), key=lambda k: (abs(log_nominal - math.log(MAGS[k][0])), MAGS[k][1] != sub_mode))
    if abs(MAGS[i][0] - nominal) / MAGS[i][0] > 0.05:
        raise TwinApiError("Magnification %g is not available; use magnification.available_values" % v.nominal)
    t.set(mag=i)
@on("Optics.Magnification", "Increase")
def _(t, steps):
    i = int(np.clip(t.S()["mag"] + int(steps), 0, len(MAGS) - 1))
    t.set(mag=i)
    return _mag_data(i)


def tem_camera_lengths():
    from . import instrument
    return instrument.current()["optics"]["tem_camera_lengths_mm"]


def tem_camera_length(S):
    from . import instrument
    return instrument.tem_camera_length(S)


def _cl_data(mm):
    return st.CameraLengthData(mm * 1e-3, mm * 1e-3, 0.0, "%g mm" % mm, "HM")


@on("Optics.CameraLength", "AvailableValues_GET")
def _(t):
    return [_cl_data(mm) for mm in tem_camera_lengths()]


@on("Optics.CameraLength", "Value_GET")
def _(t):
    return _cl_data(tem_camera_length(t.S()))


@on("Optics.CameraLength", "Value_SET")
def _(t, v):
    lengths = tem_camera_lengths()
    if len(lengths) == 1:                       # legacy profiles have a fixed camera length
        return
    wanted = float(v.nominal) * 1e3
    mm = min(lengths, key=lambda x: abs(x - wanted))
    if abs(mm - wanted) / mm > 0.05:
        raise TwinApiError("Camera length %g m is not available; see optics.camera_length.available_values" % v.nominal)
    t.set(tem_cl_mm=mm)


@on("Optics.CameraLength", "Increase")
def _(t, steps):
    lengths = tem_camera_lengths()
    i = lengths.index(tem_camera_length(t.S()))
    mm = lengths[max(0, min(len(lengths) - 1, i + int(steps)))]
    if len(lengths) > 1:
        t.set(tem_cl_mm=mm)
    return _cl_data(mm)


# ====================================================================== deflectors
def _pt(key, scale):
    def get(t):
        v = t.S()[key]
        return P(v["x"] * scale, v["y"] * scale)

    def set_(t, p):
        cur = t.S()[key]
        t.set(**{key: {"x": cur["x"] if p.x is None else p.x / scale, "y": cur["y"] if p.y is None else p.y / scale}})
    return get, set_


DEFLECTORS = {"GunTilt": ("gun", 1.0), "GunShift": ("gshift", 1.0), "BeamShift": ("bs", BS_M), "BeamTilt": ("btilt", BT_RAD),
              "ImageShift": ("proj", PROJ_M)}
for _name, (_key, _scale) in DEFLECTORS.items():
    _g, _s = _pt(_key, _scale)
    on("Optics.Deflectors", _name + "_GET")(_g)
    on("Optics.Deflectors", _name + "_SET")(_s)


@on("Optics.Deflectors", "GetAvailableDeflectors")
def _(t): return ["GunTilt", "GunShift", "BeamTilt", "BeamShift", "ImageTilt", "ImageShift"]
@on("Optics.Deflectors", "GetDeflectorValue")
def _(t, name):
    if name in DEFLECTORS:
        return _pt(*DEFLECTORS[name])[0](t)
    return t.store.get(("Optics.Deflectors", None, name), P(0, 0))
@on("Optics.Deflectors", "SetDeflectorValue")
def _(t, name, p):
    if name in DEFLECTORS:
        return _pt(*DEFLECTORS[name])[1](t, p)
    t.store[("Optics.Deflectors", None, name)] = p


# ====================================================================== stigmators
for _name, (_key, _scale) in {"CondenserStigmator": ("c2stig", 1.0), "ObjectiveStigmator": ("objstig", 1.0 / OBJSTIG_NM),
                               "DiffractionStigmator": ("dstig", 1.0)}.items():
    _g, _s = _pt(_key, _scale)
    if _name == "DiffractionStigmator":               # as on the AutoScript TEM server: diffraction mode only
        def _need_diff(f):
            def w(t, *a):
                S = t.S()
                if S["mode"] == "img" and not (S.get("stem") or {}).get("on"):
                    raise server_profile.server_error("Diffraction stigmator is unavailable. Projector mode must be diffraction.")
                return f(t, *a)
            return w
        _g, _s = _need_diff(_g), _need_diff(_s)
    on("Optics.Stigmators", _name + "_GET")(_g)
    on("Optics.Stigmators", _name + "_SET")(_s)


def _objstig_get(t):
    """Objective stigmator in AutoScript units. Calibrated twin: the page's two-fold astigmatism (nm) is M s with the
    Talos response M (talos-stig-ml, Mh 650 kx); else 1 unit = OBJSTIG_NM nm on each axis."""
    v, M = t.S()["objstig"], calibration.stigmator_matrix()
    if M is None:
        return P(v["x"] / OBJSTIG_NM, v["y"] / OBJSTIG_NM)
    s = np.linalg.solve(np.array(M), np.array([v["x"], v["y"]]))
    return P(s[0], s[1])


def _objstig_set(t, p):
    M = calibration.stigmator_matrix()
    if M is None:
        cur = t.S()["objstig"]
        return t.set(objstig={"x": cur["x"] if p.x is None else p.x * OBJSTIG_NM, "y": cur["y"] if p.y is None else p.y * OBJSTIG_NM})
    cur = _objstig_get(t)
    s = np.array([cur.x if p.x is None else p.x, cur.y if p.y is None else p.y])
    a = np.array(M) @ s
    t.set(objstig={"x": float(a[0]), "y": float(a[1])})


on("Optics.Stigmators", "ObjectiveStigmator_GET")(_objstig_get)
on("Optics.Stigmators", "ObjectiveStigmator_SET")(_objstig_set)


# ====================================================================== apertures
APERTURES = {
    "C2": dict(key="c2", scale=C2_M, sizes=C2_SIZES_UM),
    "Objective": dict(key="obj", scale=OBJ_M, sizes=OBJ_SIZES_UM),
    "SA": dict(key="sa", scale=SA_M, sizes=SA_SIZES_UM),
}


# ====================================================================== alignment parameters (pivot points)
# AutoScript's generic alignment-parameter calls; the twin exposes the beam-tilt pivot points as elements
# "BeamTiltPivotPointX" and "BeamTiltPivotPointY", each with parameters "X" and "Y" (logical units).
# Also the condenser lens centre (C2: the beam no longer moves with the intensity once it is centred; the twin's
# S.calign against its hidden H.cax), the rotation centre (beam tilt) and the gun shift / tilt, so that the JPD-licensed
# calls the Talos refuses correct the twin's misalignment when the licence profile is "open" (server_profile).
PIVOTS = {"BeamTiltPivotPointX": "ppx", "BeamTiltPivotPointY": "ppy", "CondenserLensCenter": "calign",
          "RotationCenter": "btilt", "GunShift": "gshift", "GunTilt": "gun"}
@on("Optics.Alignments", "GetAvailableParameters")
def _(t): return [st.OpticsAlignmentParameter(e, a) for e in PIVOTS for a in ("X", "Y")]
@on("Optics.Alignments", "ReadParameter")
def _(t, prm):
    key = PIVOTS.get(prm.element)
    if key is None or prm.parameter not in ("X", "Y"):
        raise TwinApiError("Alignment parameter %s.%s is not modelled; see get_available_parameters()" % (prm.element, prm.parameter))
    return st.Variant(value_double=float(t.S()[key][prm.parameter.lower()]))
@on("Optics.Alignments", "WriteParameter")
def _(t, prm, value):
    key = PIVOTS.get(prm.element)
    if key is None or prm.parameter not in ("X", "Y"):
        raise TwinApiError("Alignment parameter %s.%s is not modelled; see get_available_parameters()" % (prm.element, prm.parameter))
    t.set(**{key: {prm.parameter.lower(): float(value.value_double)}})


@on("Optics.ApertureMechanisms", "GetAvailable")
def _(t): return ["C1", "C2", "Objective", "SA"]
@on("Optics.ApertureMechanisms", "GetMechanism")
def _(t, name):
    if name not in ("C1", "C2", "Objective", "SA"):
        raise TwinApiError("Aperture mechanism %s is not present on this column" % name)
    return DynamicObjectHandle(name)
for _n in ("C1", "C2", "SA"):
    on("Optics.ApertureMechanisms", _n + "_GET")(lambda t, _n=_n: DynamicObjectHandle(_n))
on("Optics.ApertureMechanisms", "Objective_GET")(lambda t: DynamicObjectHandle("Objective"))
@on("Optics.ApertureMechanisms", "C3_GET")
def _(t): raise TwinApiError("This column has no C3 aperture (two-condenser system)")


def _ap(handle):
    return APERTURES.get(hid(handle))


def _ap_struct(name, um):
    return st.Aperture("%d um" % um, "Circular", um * 1e-6)


def _ap_method(name, real):
    def fn(t, handle, *args):
        a = _ap(handle)
        if a is None:
            return t._fallback(("DynamicObjects.ApertureMechanism", name), RETURN_TYPE[("DynamicObjects.ApertureMechanism", name)], [handle, *args])
        return real(t, a, *args)
    on("DynamicObjects.ApertureMechanism", name)(fn)


_ap_method("Insert", lambda t, a: t.set(**{a["key"]: {"in": True}}))
_ap_method("Retract", lambda t, a: t.set(**{a["key"]: {"in": False}}))
_ap_method("InsertionState_GET", lambda t, a: "Inserted" if t.S()[a["key"]]["in"] else "Retracted")
_ap_method("IsRetractable_GET", lambda t, a: True)
_ap_method("IsEnabled_GET", lambda t, a: True)
_ap_method("Enable", lambda t, a: None)
_ap_method("Disable", lambda t, a: None)
_ap_method("ResetPositions", lambda t, a: None)
_ap_method("Position_GET", lambda t, a: P(t.S()[a["key"]]["x"] * a["scale"], t.S()[a["key"]]["y"] * a["scale"]))
_ap_method("Position_SET", lambda t, a, p: t.set(**{a["key"]: {"x": p.x / a["scale"], "y": p.y / a["scale"]}}))
_ap_method("Apertures_GET", lambda t, a: [_ap_struct(a["key"], um) for um in a["sizes"]])
_ap_method("Aperture_GET", lambda t, a: _ap_struct(a["key"], a["sizes"][t.S()[a["key"]]["size"]]))


def _ap_set(t, a, aperture):
    sizes = a["sizes"]
    if aperture.diameter:                           # metres (twin) or µm (Talos server: diameter=150)
        d = float(aperture.diameter) * (1e-6 if float(aperture.diameter) >= 0.5 else 1.0)
        i = int(np.argmin([abs(u * 1e-6 - d) for u in sizes]))
    else:
        names = ["%d um" % u for u in sizes]
        numbers = ["%g" % u for u in sizes]
        if aperture.name not in names + numbers:
            raise TwinApiError("Aperture %s not available; choose from %s" % (aperture.name, numbers))
        i = (names + numbers).index(aperture.name) % len(sizes)
    t.set(**{a["key"]: {"size": i}})


_ap_method("Aperture_SET", _ap_set)


# ====================================================================== beam stopper, screen
@on("Optics.BeamStopper", "Insert", "HalfInsert")
def _(t): t.set(stop=True)
@on("Optics.BeamStopper", "Retract")
def _(t): t.set(stop=False)
@on("Optics.BeamStopper", "InsertionState_GET")
def _(t): return "Inserted" if t.S()["stop"] else "Retracted"
def _screen_in(S):
    return S.get("screen", "in" if S.get("display") == "screen" else "out") == "in"


@on("Detectors.Screen", "Insert")
def _(t): t.set(screen="in", cam={"live": "off"})            # the SmartCam (FluCam) sees the screen; the Ceta stops
@on("Detectors.Screen", "Retract")
def _(t): t.set(screen="out")                                 # beam on the BM-Ceta
@on("Detectors.Screen", "Position_GET")
def _(t): return "Inserted" if _screen_in(t.S()) else "Retracted"
@on("Detectors.Screen", "MeasureCurrent")
def _(t): return float(t.state()["current"]) * 1e-9


# ====================================================================== lenses
LENSES = ["C1", "C2", "OBJECTIVE", "DIFFRACTION", "INTERMEDIATE", "P1", "P2"]
on("Optics.Lenses", "GetAvailable")(lambda t: LENSES)


@on("Optics.Lenses", "GetLens")
def _(t, name):
    if name not in LENSES:
        raise TwinApiError("Lens %s is not present; available: %s" % (name, LENSES))
    return DynamicObjectHandle(name)
@on("DynamicObjects.Lens", "Name_GET")
def _(t, h): return hid(h)
@on("DynamicObjects.Lens", "Value_GET")
def _(t, h):
    n = hid(h)
    if n == "C2":
        return t.S()["bright"] / 100.0
    if n == "OBJECTIVE":
        return _focus_get(t)
    return t.store.get(("Lens", n), 0.0)
@on("DynamicObjects.Lens", "Value_SET")
def _(t, h, v):
    n = hid(h)
    if n == "C2":
        return t.set(bright=float(np.clip(v, 0, 1)) * 100)
    if n == "OBJECTIVE":
        return _focus_set(t, v)
    t.store[("Lens", n)] = float(v)


# ====================================================================== stage
def _stage_pos(t):
    s = t.S()["stage"]
    return st.StagePosition(s["x"] * 1e-9, s["y"] * 1e-9, s["z"] * 1e-6, math.radians(s.get("a", 0.0)),
                            math.radians(s.get("b", 0.0)))


STAGE_LIMITS = {"x": (-1e-3, 1e-3), "y": (-1e-3, 1e-3), "z": (-375e-6, 375e-6),          # (min, max) in m / rad;
                "a": (math.radians(-70), math.radians(70)), "b": (math.radians(-30), math.radians(30))}  # NeXus stage
                                                                                          # positioners can set them


def _stage_move(t, p, relative, backlash=True):
    """x, y in m (twin nm), z in m (twin µm), alpha/beta in rad (twin degrees). A target outside the axis limits is
    refused (nothing moves), as on the instrument."""
    S0 = t.S()
    s = S0["stage"]
    new = dict(s)
    cur = {"x": s["x"] * 1e-9, "y": s["y"] * 1e-9, "z": s["z"] * 1e-6, "a": math.radians(s.get("a", 0.0)),
           "b": math.radians(s.get("b", 0.0))}
    for ax in ("x", "y", "z", "a", "b"):
        v = getattr(p, ax)
        if v is None:
            continue
        goal = (cur[ax] if relative else 0.0) + float(v)
        lo, hi = STAGE_LIMITS[ax]
        if not lo - 1e-12 <= goal <= hi + 1e-12:
            unit = (lambda x: "%.4g µm" % (x * 1e6)) if ax in "xyz" else (lambda x: "%.4g°" % math.degrees(x))
            raise TwinApiError("Stage %s target %s is outside the axis limits (%s .. %s); the stage did not move. "
                               "Units are metres and radians: 10 µm = 10e-6." % (ax, unit(goal), unit(lo), unit(hi)))
        new[ax] = goal * 1e9 if ax in "xy" else (goal * 1e6 if ax == "z" else math.degrees(goal))
    errors = S0.get("stageErrors") is not False      # twin.state {"stageErrors": false}: exact moves
    for ax in ("a", "b"):                            # goniometer backlash on tilt reversal (calibration.Stage.tilt)
        if errors and new[ax] != s.get(ax, 0.0):
            new[ax] = s.get(ax, 0.0) + calibration.stage.tilt(ax, new[ax] - s.get(ax, 0.0))
    hidden = dict(S0.get("calStage") or {"x": 0.0, "y": 0.0})
    if errors and calibration.section("stage"):      # as the Talos stage moved (calibration.Stage): backlash, scale
        for ax in ("x", "y"):
            d = new[ax] - s[ax]
            real, lost = calibration.stage.move(ax, d, backlash)
            new[ax] = s[ax] + real
            hidden[ax] = float(hidden.get(ax, 0.0)) + lost
        t.set(stage=new, calStage=hidden)
    else:
        t.set(stage=new)


on("Specimen.Stage", "Position_GET")(_stage_pos)
on("Specimen.Stage", "AbsoluteMove", "AbsoluteMoveSafe")(lambda t, p: _stage_move(t, p, False))
on("Specimen.Stage", "RelativeMove", "RelativeMoveSafe")(lambda t, p, *rest: _stage_move(t, p, True))
on("Specimen.Stage", "IsMoving_GET")(lambda t: False)


# ====================================================================== move_to_pixel
MOVE_TO_PIXEL_METHODS = ("Stage", "Optics", "Any")


@on("Specimen.Stage", "MoveToPixel")
def _(t, point, detector, settings=None):
    """Bring a pixel of a camera frame (square, origin top left) to the centre, as the Talos did (talos_04 E01-E03):
    Optics and Any by the image shift, as asked; Stage by the stage, only about half of the way and turned (the
    calibration's move_to_pixel section; ideal without one)."""
    S = t.S()
    if S["mode"] != "img" or (S.get("stem") or {}).get("on"):
        raise server_profile.server_error(server_profile.UNEXPECTED + " Move to pixel is only available in TEM imaging.")
    method = str(getattr(settings, "method", None) or "Stage")
    if method not in MOVE_TO_PIXEL_METHODS:
        raise TwinApiError("Unknown move to pixel method %s (%s)" % (method, ", ".join(MOVE_TO_PIXEL_METHODS)))
    size = int(getattr(settings, "image_size", None) or (512 if str(detector) == FLUCAM else 4096))
    area = getattr(settings, "fixed_readout_area", None)
    f = ceta.AREAS[ceta.area_name(area)] if str(detector) != FLUCAM else 1.0
    px = 2 * t.half_fov_nm(S) * f / size                      # nm per pixel of that frame
    right, down = (float(point.x) - size / 2.0) * px, (float(point.y) - size / 2.0) * px
    cal = calibration.move_to_pixel()
    rnd = calibration.rng()
    if method in ("Optics", "Any"):
        # the picture content has to move by (-right, +down) on the screen (y up); image shift = that / gain, turned back
        o = calibration.section("optics")
        g, r = float(o.get("image_shift_gain", 1.0)), math.radians(float(o.get("image_shift_rotation_deg", 0.0)))
        if not o.get("image_shift_moves_picture"):
            g, r = 1.0, 0.0
        e = 1.0 + (rnd.gauss(0.0, float(cal.get("optics_gain_sigma", 0.0))) if cal else 0.0)
        mx, my = -right * e, down * e
        ix, iy = (mx * math.cos(-r) - my * math.sin(-r)) / g, (mx * math.sin(-r) + my * math.cos(-r)) / g
        cur = S["proj"]
        t.set(proj={"x": cur["x"] + ix / (PROJ_M * 1e9), "y": cur["y"] + iy / (PROJ_M * 1e9)})
        if not o.get("image_shift_moves_picture"):
            log.info("move_to_pixel %s: the image shift was set, but this twin's image shift does not move the picture "
                     "(calibration optics.image_shift_moves_picture)", method)
        return None
    # Stage: the specimen point under the pixel, turned and scaled as the Talos stage did
    geo = t.link.call("optics")
    rot = float(geo.get("proj_rot_rad", 0.0))
    sx, sy = right, -down                                      # screen offset of the point (nm, y up)
    wx, wy = sx * math.cos(rot) - sy * math.sin(rot), sx * math.sin(rot) + sy * math.cos(rot)
    gain, turn = 1.0, 0.0
    if cal:
        gain, turn = float(cal.get("stage_gain", 1.0)), math.radians(float(cal.get("stage_turn_deg", 0.0)))
    dx = gain * (wx * math.cos(turn) - wy * math.sin(turn))
    dy = gain * (wx * math.sin(turn) + wy * math.cos(turn))
    _stage_move(t, st.StagePosition(x=dx * 1e-9, y=dy * 1e-9), True, backlash=False)
    return None
on("Specimen.Stage", "IsEnabled_GET")(lambda t: True)
on("Specimen.Stage", "GetHolderType")(lambda t: "DoubleTilt")


@on("Specimen.Stage", "GetAxisLimits")
def _(t, axis):
    lo, hi = STAGE_LIMITS[str(axis).lower()]
    return st.Limits(lo, hi)


# ====================================================================== detectors and acquisition
FLUCAM = "Flucam"                  # SmartCam: a camera looking at the fluorescent screen (only while the screen is in)
on("Detectors", "CameraDetectors_GET")(lambda t: [CAMERA, FLUCAM])
on("Detectors", "ScanningDetectors_GET")(lambda t: [])
on("Detectors", "EdsDetectors_GET")(lambda t: [])
on("Detectors", "EelsDetectors_GET")(lambda t: [])


@on("Detectors", "GetCameraDetector")
def _(t, name):
    if name not in (CAMERA, FLUCAM):
        raise TwinApiError("Camera %s is not present; available: %s" % (name, [CAMERA, FLUCAM]))
    return DynamicObjectHandle(name)


def _is_flu(h):
    return hid(h) == FLUCAM


for _m, _f in {
    "Name_GET": lambda t, h: FLUCAM if _is_flu(h) else CAMERA,
    "DisplayName_GET": lambda t, h: "SmartCam (twin)" if _is_flu(h) else ceta.DISPLAY,
    "IsInsertable_GET": lambda t, h: not _is_flu(h), "IsDoseSensitive_GET": lambda t, h: False, "IsOperational_GET": lambda t, h: True,
    "PixelSize_GET": lambda t, h: P(FLU_PIXEL_M, FLU_PIXEL_M) if _is_flu(h) else P(ceta.PIXEL_M, ceta.PIXEL_M),
    "ExposureTimeLimits_GET": lambda t, h: st.Limits(0.001, 2.0) if _is_flu(h) else st.Limits(*ceta.EXPOSURE_LIMITS),
    "InsertionState_GET": lambda t, h: ("Inserted" if _screen_in(t.S()) else "Retracted") if _is_flu(h)
                                       else ("Inserted" if _cam(t)["in"] else "Retracted"),
    "GetSupportedImageSizes": lambda t, h: [st.CameraImageSize(s, "Full") for s in (256, 512, 1024)] if _is_flu(h)
                                           else [st.CameraImageSize(s, a) for s, a in ceta.supported_sizes()],
}.items():
    on("DynamicObjects.CameraDetector", _m)(_f)
@on("DynamicObjects.CameraDetector", "Insert")
def _(t, h): t.set(screen="in", cam={"live": "off"}) if _is_flu(h) else t.set(cam={"in": True})
@on("DynamicObjects.CameraDetector", "Retract")
def _(t, h): t.set(screen="out") if _is_flu(h) else t.set(cam={"in": False})


FLU_PIXEL_M = 60e-6                  # twin value: SmartCam pixel projected on the screen


def acquire_flucam(t, size, exposure):
    """SmartCam image of the fluorescent screen (the screen must be inserted): phosphor blur, one count per ~20
    electrons, 16-bit; only the round screen is seen."""
    if not _screen_in(t.S()):
        raise TwinApiError("The fluorescent screen is lifted, so the SmartCam (Flucam) sees nothing. Insert the screen "
                           "(detectors.screen.insert()) or use the BM-Ceta.")
    size = server_profile.camera_request_size(FLUCAM, int(size) or 512)
    if size not in (256, 512, 1024):
        raise TwinApiError("Flucam sizes: 256, 512, 1024")
    r = t.link.call("acquire", flucam=True)
    frame = np.frombuffer(base64.b64decode(r["data"]), dtype=np.float32).reshape(r["h"], r["w"]).astype(np.float32)
    rate = cv2.resize(np.clip(frame, 0, None), (size, size), interpolation=cv2.INTER_LINEAR) * (frame.shape[0] / size) ** 2
    ms = _multiscale()
    if ms is not None:
        rate = ms.camera_rate(t.link, rate, r, 1.0, size, MAGS[r["S"]["mag"]][3])
    e = np.random.poisson(rate * float(exposure)).astype(np.float64) / 20.0
    e = cv2.GaussianBlur(e, (0, 0), 1.2 * size / 256)
    yy, xx = np.mgrid[:size, :size]
    e[(xx - size / 2 + 0.5) ** 2 + (yy - size / 2 + 0.5) ** 2 > (size / 2) ** 2] = 0
    img = np.clip(np.round(e + np.random.normal(0, 2.0, e.shape)), 0, 65535).astype(np.uint16)
    S = r["S"]
    px_m = (2 * MAGS[S["mag"]][3] * 1e-9 if S["mode"] == "img" else _per_m(20 / tem_camera_length(S), S)) / size
    meta = st.AdornedImageMetadata()
    meta.binary_result = md_mod.AdornedImageMetadataBinaryResult(pixel_size=P(px_m, px_m), bits_per_pixel=16, detector=FLUCAM,
                                                                 image_size=P(size, size))
    meta.imaging_detectors = [md_mod.AdornedImageMetadataImagingDetector(detector_name=FLUCAM, detector_type="Camera",
                                                                        exposure_time=float(exposure), inserted=True)]
    return st.AdornedImage(img, meta)


def _per_m(field_rad, S):
    """Diffraction pixel calibration as a real camera reports it: reciprocal space in 1/m (scattering angle divided by
    the electron wavelength), so pixel_size is never a length in diffraction (1e-9 x value = 1/nm)."""
    from .engine.core import lambda_nm
    return field_rad / (lambda_nm(S["ht"]) * 1e-9)


def _cam(t, S=None):
    """Camera state of the page (insertion, frames summed, correction, model), with defaults for older pages."""
    c = dict((S or t.S()).get("cam") or {})
    c.setdefault("in", True)
    c.setdefault("frames", 1)
    c.setdefault("correction", "default")
    c["model"] = dict(ceta.MODEL, **(c.get("model") or {}))
    return c


def acquire_image(t, camera, size, exposure, readout=None, frames=None):
    """BM-Ceta acquisition: readout area (Full/Half/Quarter, centred), binning = area / size, frames summed (AutoScript
    frame_combining; default: the page's Frames summed setting), image correction from the page (dark + gain or
    unprocessed). Fine detail beyond the live frame (256, 512 or 1024 px) comes from the page (camera_detail)."""
    if camera == FLUCAM:
        return acquire_flucam(t, size, exposure)
    if camera != CAMERA:
        raise TwinApiError("Camera %s is not present; available: %s" % (camera, [CAMERA, FLUCAM]))
    from . import column_mode
    if column_mode.active():                         # free lens control: the hidden column's camera image
        return _column_camera_image(t, size, exposure)
    size = server_profile.camera_request_size(CAMERA, size)     # Talos: never below 512 px
    from . import instrument
    profile = instrument.current()
    S0 = t.S()
    cam = _cam(t, S0)
    if _screen_in(S0):                               # the Ceta sits below the screen: lift it, as the camera software does
        t.set(screen="out")
        log.info("fluorescent screen lifted for the BM-Ceta acquisition")
    if not cam["in"]:
        raise TwinApiError("Camera is retracted (insert it with detectors.get_camera_detector(CameraType.BM_CETA).insert())")
    lo, hi = ceta.EXPOSURE_LIMITS
    if not lo <= float(exposure) <= hi:
        raise TwinApiError("Exposure time %g s is outside the camera limits %g-%g s" % (exposure, lo, hi))
    size = int(size) or 1024
    try:
        area = ceta.area_name(readout)
        b = ceta.binning_for(size, area)
    except ValueError as ex:
        raise TwinApiError(str(ex))
    frames = int(frames or cam["frames"] or 1)
    f = ceta.AREAS[area]
    frame, info = t.link.frame()                     # electrons per second per live-frame pixel (n x n, full field)
    nf = frame.shape[0]                              # the screen resolution the user chose (256, 512 or 1024)
    c = int(round(nf * f)); c0 = (nf - c) // 2
    crop = np.clip(frame[c0:c0 + c, c0:c0 + c], 0, None).astype(np.float32)
    rate = cv2.resize(crop, (size, size), interpolation=cv2.INTER_LINEAR if size >= c else cv2.INTER_AREA) * (c / size) ** 2
    nd = min(size, 2048)
    ms = _multiscale()
    if ms is not None:                               # multiscale specimen: the page frame is the illumination only
        rate = ms.camera_rate(t.link, rate, info, f, size, MAGS[S0["mag"]][3]).astype(np.float32)
    elif nd >= 2 * c and nd % 256 == 0:                # fine detail: HRTEM tiles or mass-thickness at the camera pixel
        try:
            r = t.link.call("camera_detail", n=nd, frac=f, timeout=180.0)
            if r.get("n"):
                d = np.frombuffer(base64.b64decode(r["data"]), dtype=np.float32).reshape(nd, nd).astype(np.float64)
                k = nd // c
                coarse = d.reshape(c, k, c, k).mean(axis=(1, 3))
                ratio = d / np.maximum(np.repeat(np.repeat(coarse, k, 0), k, 1), 1e-12)
                if nd != size:
                    ratio = cv2.resize(ratio.astype(np.float32), (size, size), interpolation=cv2.INTER_LINEAR)
                rate = rate * ratio
        except Exception as ex:
            log.debug("fine detail not available: %s", ex)
    from . import exitwave                           # a selected exit wave is already in the page's detail tiles
    ew = exitwave.status()["entry"]
    model = cam["model"]
    corrected = cam["correction"] != "unprocessed"
    if model.get("enabled", True):
        img, stats = ceta.expose(rate.astype(np.float64), float(exposure), b, frames, corrected, model)
    else:                                            # ideal camera: expected counts, no noise
        dt = ceta.output_dtype(model, b, frames)
        img = np.clip(np.round(rate * float(exposure) * model["counts_per_e"]), 0, np.iinfo(dt).max).astype(dt)
        stats = {"saturated_pixels": 0, "clipped": 0, "bits": 8 * np.dtype(dt).itemsize}
    S = info["S"]
    cl_mm = None
    if S["mode"] == "img":
        px_m = 2 * MAGS[S["mag"]][3] * 1e-9 * f / size
    elif (S.get("stem") or {}).get("on"):             # STEM: Ronchigram / CBED field set by the camera length
        cl_mm = profile["optics"]["camera_lengths_mm"][S["stem"]["cl"]]
        px_m = _per_m(2 * STEM_SCREEN_MM / cl_mm, S) * f / size
    else:
        cl_mm = tem_camera_length(S)
        px_m = _per_m(20 / cl_mm, S) * f / size       # diffraction: 10 mm effective half field on the camera
    side = ceta.NATIVE * f
    meta = st.AdornedImageMetadata()
    meta.binary_result = md_mod.AdornedImageMetadataBinaryResult(
        pixel_size=P(px_m, px_m), bits_per_pixel=stats["bits"], detector=CAMERA, image_size=P(size, size),
        pixel_value_minimum=float(img.min()), pixel_value_maximum=float(img.max()), pixel_value_mean=float(img.mean()),
        pixel_value_standard_deviation=float(img.std()))
    meta.imaging_detectors = [md_mod.AdornedImageMetadataImagingDetector(
        detector_name=CAMERA, detector_type="Camera", enabled=True, inserted=True, exposure_mode="None",
        gain=float(model["counts_per_e"]), binning=P(b, b), exposure_time=float(exposure),
        readout_area=st.Rectangle((ceta.NATIVE - side) / 2, (ceta.NATIVE - side) / 2, side, side),
        dark_gain_correction_type="Dark and gain" if corrected else "None",
        scintillator_pixel_size=P(ceta.PIXEL_M, ceta.PIXEL_M),
        custom_properties=None)]
    meta.optics = md_mod.AdornedImageMetadataOptics(
        acceleration_voltage=S["ht"] * 1e3, defocus=(S["dfc"] - t.defocus_ref_nm) * 1e-9,
        nominal_magnification=float(MAGS[S["mag"]][0]), spot_index=int(S["spot"]),
        projector_mode="Imaging" if S["mode"] == "img" else "Diffraction", optical_mode="Stem" if (S.get("stem") or {}).get("on") else "Tem",
        beam_shift=P(S["bs"]["x"] * BS_M, S["bs"]["y"] * BS_M), beam_tilt=P(S["btilt"]["x"] * BT_RAD, S["btilt"]["y"] * BT_RAD),
        illumination_intensity_normalized=S["bright"] / 100.0, screen_current=float(info["current"]) * 1e-9,
        spherical_aberration=(profile.get("column") or {}).get("cs_mm", 1.2) * 1e-3,
        camera_length=cl_mm * 1e-3 if cl_mm is not None else None)
    meta.acquisition = md_mod.AdornedImageMetadataAcquisition(acquisition_date_time=time.strftime("%Y-%m-%dT%H:%M:%S"))
    t.last_camera = {"size": size, "readout_area": area, "binning": b, "exposure_time": float(exposure), "frames": frames,
                     "correction": "Dark and gain" if corrected else "Unprocessed",
                     "exit_wave": (ew["name"] if ew else None), **stats}
    _log_exposure(S, rate, float(exposure), b, frames, model, stats, cl_mm)
    return st.AdornedImage(img, meta)


CAMLOG = []                         # every BM-Ceta acquisition: dose and over-exposure (twin.camlog)
DAMAGE_E_PER_PX_S = 1.0e5           # twin value: dose rate per native pixel above which the scintillator is at risk


_CAM_MODEL = {}


def camera_limits():
    m = dict(ceta.MODEL, **_CAM_MODEL)
    return {"full_well_e_per_native_px_frame": m["full_well"] / m["counts_per_e"],
            "damage_e_per_native_px_s": DAMAGE_E_PER_PX_S,
            "note": "over-exposed: some pixel above the full well in a frame (saturated); damage risk: a dose rate "
                    "above damage_e_per_native_px_s anywhere on the camera (twin values)"}


def _log_exposure(S, rate, exposure, b, frames, model, stats, cl_mm):
    """Record one BM-Ceta acquisition: peak dose per native pixel and frame against the full well, peak dose rate."""
    _CAM_MODEL.update(model)
    rmax = float(np.max(rate)) if rate.size else 0.0             # electrons / s per output pixel
    native = float(b * b)
    well = model["full_well"] / model["counts_per_e"]           # electrons per native pixel and frame
    peak = rmax * exposure / max(frames, 1) / native
    rate_px = rmax / native
    CAMLOG.append({"time": round(time.time(), 2), "mode": "diffraction" if S["mode"] != "img" else "imaging",
                   "stem": bool((S.get("stem") or {}).get("on")), "magnification": None if S["mode"] != "img" else float(MAGS[S["mag"]][0]),
                   "camera_length_mm": cl_mm, "exposure_s": exposure, "frames": int(frames), "binning": int(b),
                   "peak_e_per_native_px_frame": round(peak, 3), "full_well_fraction": round(peak / well, 4),
                   "peak_rate_e_per_native_px_s": round(rate_px, 2), "saturated_pixels": int(stats.get("saturated_pixels", 0)),
                   "overexposed": bool(stats.get("saturated_pixels", 0) > 0 or peak > well),
                   "damage_risk": bool(rate_px > DAMAGE_E_PER_PX_S)})
    del CAMLOG[:-5000]


def _column_camera_image(t, size, exposure):
    """BM-Ceta image of the column oracle (twin.column), with the camera metadata of a real acquisition."""
    from . import column_mode
    try:
        img, px_m, b, r = column_mode.camera_image(size, exposure)
    except (ValueError, RuntimeError) as ex:
        raise TwinApiError(str(ex))
    img = np.minimum(img, np.iinfo(np.int32).max).astype(np.int32)
    n = img.shape[0]
    meta = st.AdornedImageMetadata()
    meta.binary_result = md_mod.AdornedImageMetadataBinaryResult(
        pixel_size=P(px_m, px_m), bits_per_pixel=32, detector=CAMERA, image_size=P(n, n),
        pixel_value_minimum=float(img.min()), pixel_value_maximum=float(img.max()), pixel_value_mean=float(img.mean()),
        pixel_value_standard_deviation=float(img.std()))
    meta.imaging_detectors = [md_mod.AdornedImageMetadataImagingDetector(
        detector_name=CAMERA, detector_type="Camera", enabled=True, inserted=True, exposure_mode="None", gain=1.0,
        binning=P(b, b), exposure_time=float(exposure), readout_area=st.Rectangle(0, 0, 4096, 4096),
        dark_gain_correction_type="None", scintillator_pixel_size=P(14e-6, 14e-6), custom_properties=None)]
    meta.acquisition = md_mod.AdornedImageMetadataAcquisition(acquisition_date_time=time.strftime("%Y-%m-%dT%H:%M:%S"))
    t.last_camera = {"size": n, "binning": b, "exposure_time": float(exposure), "frames": 1, "column_mode": True,
                     "electrons": r.get("electrons"), "beam_current_A": r.get("beam_current_A")}
    return st.AdornedImage(img, meta)


on("Acquisition", "AcquireCameraImage")(acquire_image)
on("Acquisition", "AcquireCameraImageAdvanced")(lambda t, s: acquire_image(t, s.camera_detector, s.size, s.exposure_time,
                                                                       s.fixed_readout_area, s.frame_combining))


@on("Acquisition", "AcquireCameraSeries")
def _(t, camera, size, exposure, count, *rest):
    return [acquire_image(t, camera, size, exposure) for _ in range(int(count))]


@on("Acquisition", "AcquireCameraSeriesAdvanced")
def _(t, s, count, *rest):
    return [acquire_image(t, s.camera_detector, s.size, s.exposure_time, s.fixed_readout_area, s.frame_combining)
            for _ in range(int(count))]


def _stem_unavailable(t, *a):
    raise TwinApiError("STEM, EDS and EELS acquisition are not modelled in the twin yet.")


_stem_unavailable.unavailable = True


for _m in ("AcquireStemImage", "AcquireStemImages", "AcquireStemImagesAdvanced", "AcquireStemSegmentImages",
           "StartAcquireStemImagesAdvanced", "AcquireStemData", "AcquireStemDataAdvanced"):
    on("Acquisition", _m)(_stem_unavailable)
for _o, _m in (("Analysis.Eds", "AcquireSpectrum"), ("Analysis.Eds", "AcquireSpectrumImage"),
               ("Analysis.Eels", "AcquireSpectra"), ("Analysis.Eels", "AcquireSpectrumImage")):
    on(_o, _m)(_stem_unavailable)


# ====================================================================== auto functions
def _centering(t, settings, routine, timeout):
    """Run a page routine as AutoScript does: check_only_mode measures and leaves the column as it was;
    beam_diameter_change_allowed=False keeps the C2 lens (intensity) as it was."""
    S0 = t.S()
    keep = {"bs": dict(S0["bs"]), "c2": {k: S0["c2"][k] for k in ("in", "size", "x", "y")},
            "bright": S0["bright"], "mag": S0["mag"]}
    r = t.link.call("auto", name=routine, timeout=timeout)
    if settings is not None and settings.check_only_mode:
        t.set(**keep)
    elif settings is not None and settings.beam_diameter_change_allowed is False:
        t.set(bright=keep["bright"])
    return r


@on("AutoFunctions", "RunBeamCentering")
def _(t, *settings):
    s = settings[0] if settings else None
    r = _centering(t, s, "beamshift", 120)
    d = float(r["offset"]) * t.half_fov_nm() * 1e-9
    return st.RunBeamCenteringResults("Good" if r["ok"] else "Improved", d, r.get("log", ""))


@on("AutoFunctions", "RunApertureCentering")
def _(t, settings):
    kind = settings.aperture_mechanism_type
    if kind != "C2":
        return st.RunApertureCenteringResults("Bad", [], "Only the C2 aperture can be centred automatically in the twin.")
    r = _centering(t, settings, "beam", 180)
    d = float(r["offset"]) * t.half_fov_nm() * 1e-9
    return st.RunApertureCenteringResults("Good" if r["ok"] else "Improved", [st.CenteringResult("C2", d)], r.get("log", ""))


@on("AutoFunctions", "RunBeamTiltAutoFocus")
def _(t, settings):
    return autofunctions.beam_tilt_autofocus(t, settings)


@on("AutoFunctions", "RunRotationCenterAlignment")
def _(t, *settings):
    return autofunctions.rotation_center(t, settings[0] if settings else None)


@on("AutoFunctions", "RunObjectiveAutoStigmator")
def _(t, settings):
    return autofunctions.objective_autostigmator(t, settings)


def _auto_unavailable(name, result):
    def fn(t, *a):
        r = build_structure(result)
        if hasattr(r, "quality"):
            r.quality = "Bad"
        if hasattr(r, "message"):
            r.message = "%s is not modelled in the twin." % name
        return r
    fn.unavailable = True
    return fn


for _m, _r in (("RunStemAutoFocus", "RunStemAutoFocusResults"), ("RunAutoComaCorrection", "RunAutoComaCorrectionResults"),
               ("RunOptiStem", "RunOptiStemResults"), ("RunImageCorrectorAutoTuning", "RunImageCorrectorResults"),
               ("RunProbeCorrectorAutoTuning", "RunProbeCorrectorResults")):
    on("AutoFunctions", _m)(_auto_unavailable(_m, _r))


def implemented_calls():
    """Calls that act on the twin's physics."""
    return sorted(k for k, f in _handlers.items() if k in RETURN_TYPE and not getattr(f, "unavailable", False))


def unavailable_calls():
    """Calls answered with an explicit 'not modelled' error or result."""
    return sorted(k for k, f in _handlers.items() if k in RETURN_TYPE and getattr(f, "unavailable", False))


# STEM, scanning detectors, Super-X EDS (registered last: they replace the TEM-only answers above)
from . import stem_handlers  # noqa: E402,F401
