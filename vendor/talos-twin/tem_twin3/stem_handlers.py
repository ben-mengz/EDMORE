"""
AutoScript STEM calls on the twin: optical mode, scan field / rotation / paused beam position, camera length,
scanning detectors (HAADF, BF, DF2, DF4, Panther BF-S / DF-S) with segments, gain and offset, STEM image acquisition
(single, multiple, segments, advanced with reduced area, continuous), STEM focus, STEM auto focus, and the Super-X
EDS detector (spectrum, spectrum image saved as EMD).

Units on the AutoScript side: scan field of view in m, scan rotation in rad, camera length in m, collection angles and
convergence angle in rad, dwell time in s, gain in dB (0-80), offset in % (-100..100), paused beam position as a
fraction of the field (0..1, origin top left).
"""

import base64
import itertools
import logging
import math
import os
import time

import numpy as np
from autoscript_core.serialization import DynamicObjectHandle
from autoscript_tem_microscope_client import structures as st
import autoscript_tem_microscope_client._structures_metadata as md_mod
from . import server_profile

from . import stem as stm
from .handlers import on, hid, P, MAGS, XO, TwinApiError, build_structure, BS_M, BT_RAD, _screen_in

log = logging.getLogger("tem_twin.stem")
STEM_KI = 200.0          # nm of probe defocus per % of Intensity (twin page, STEM.kI)
_ids = itertools.count(1)
_continuous = {}         # handle id -> ContinuousScan
_spectrum_images = {}    # handle id -> (bytes, start time)
PART = 4 * 2 ** 20


def _st(t, S=None):
    return (S or t.S()).get("stem") or {}


def _is_stem(S):
    return bool((S.get("stem") or {}).get("on"))


def _need_stem(t):
    S = t.S()
    if not _is_stem(S):
        raise TwinApiError("The microscope is in TEM mode; set microscope.optics.optical_mode = OpticalMode.STEM first.")
    return S


def _info(t):
    """Current STEM tables and probe from the page."""
    return t.link.call("stem_set")


def _f32(b64, n):
    return np.frombuffer(base64.b64decode(b64), dtype=np.float32).reshape(n, n).astype(np.float64)


# ====================================================================== optical mode, probe
@on("Optics", "OpticalMode_GET")
def _(t): return "Stem" if _is_stem(t.S()) else "Tem"


@on("Optics", "OpticalMode_SET")
def _(t, mode):
    if mode not in ("Tem", "Stem"):
        raise TwinApiError("Optical mode must be OpticalMode.TEM or OpticalMode.STEM")
    if mode == "Stem":
        from . import instrument
        instrument.require("stem", "STEM")
    app = os.environ.get("TEM_TWIN_MODE", "")
    if app and app != mode.lower():
        raise TwinApiError("This twin is the %s application (AutoScript port %s); %s runs in the %s application"
                           % (app.upper(), os.environ.get("TEM_TWIN_PORT", "?"), mode.upper(), mode.upper()))
    t.link.call("stem_set", on=(mode == "Stem"))
    log.info("optical mode: %s", mode)


@on("Optics", "ProbeMode_GET")
def _(t): return "NanoProbe" if _is_stem(t.S()) else "MicroProbe"


@on("Optics", "ProbeMode_SET")
def _(t, mode):
    if mode not in ("MicroProbe", "NanoProbe"):
        raise TwinApiError("Probe mode must be ProbeMode.MICRO_PROBE or ProbeMode.NANO_PROBE")
    if (mode == "NanoProbe") != _is_stem(t.S()):
        log.info("probe mode %s: the twin uses microprobe for TEM and nanoprobe for STEM", mode)


@on("Optics", "IlluminationMode_GET")
def _(t): return "Probe" if _is_stem(t.S()) else "Parallel"


@on("Optics", "ConvergenceAngle_GET")
def _(t):
    if _is_stem(t.S()):
        return float(_info(t)["probe"]["alpha_mrad"]) * 1e-3
    return float(t.state()["illum"])


@on("Optics", "BeamDiameter_GET")
def _(t):
    from .handlers import _no_beam_diameter
    _no_beam_diameter()                                              # two-condenser server: no beam diameter
    if _is_stem(t.S()):
        return float(_info(t)["probe"]["fwhm_nm"]) * 1e-9          # probe FWHM
    return 2 * float(t.state()["lens"]["rill"]) * 1e-9


# ====================================================================== scan field, rotation, beam position
def _stem_only(t, what):
    if not _is_stem(t.S()):
        raise server_profile.server_error("%s is only available in STEM mode." % what)


@on("Optics", "ScanFieldOfView_GET")
def _(t):
    _stem_only(t, "ScanFieldOfView")
    return float(_info(t)["fov_nm"]) * 1e-9


@on("Optics", "ScanFieldOfView_SET")
def _(t, v):
    _stem_only(t, "ScanFieldOfView")
    v = float(v)
    if not 1e-9 <= v <= 2e-4:
        raise TwinApiError("Scan field of view must be between 1 nm and 200 µm")
    t.link.call("stem_set", fov_nm=v * 1e9)


@on("Optics", "ScanRotation_GET")
def _(t):
    _stem_only(t, "ScanRotation")
    return math.radians(float(_st(t).get("rot", 0.0)))


@on("Optics", "ScanRotation_SET")
def _(t, v):
    _stem_only(t, "ScanRotation")
    d = (math.degrees(float(v)) + 180.0) % 360.0 - 180.0
    t.set(stem={"rot": d})


@on("Optics", "PausedScanBeamPosition_GET")
def _(t):
    p = _st(t).get("pos") or {"x": 0.5, "y": 0.5}
    return P(p["x"], p["y"])


@on("Optics", "PausedScanBeamPosition_SET")
def _(t, p):
    x, y = float(p.x), float(p.y)
    if not (0 <= x <= 1 and 0 <= y <= 1):
        raise TwinApiError("Paused scan beam position is a fraction of the scan field (0..1)")
    t.set(stem={"pos": {"x": x, "y": y}, "scan": "off"})          # scan stopped, beam parked there


# ====================================================================== STEM focus (objective and C2 intensity)
def _obj_get(t): return (t.S()["dfc"] - t.defocus_ref_nm) * 1e-9
def _obj_set(t, v): t.set(dfc=float(v) / 1e-9 + t.defocus_ref_nm)
def _int_get(t): return STEM_KI * (t.S()["bright"] - XO) * 1e-9
def _int_set(t, v): t.set(bright=float(np.clip(XO + float(v) / 1e-9 / STEM_KI, 0, 100)))


on("Optics.Focusing.Stem.Objective", "Defocus_GET")(_obj_get)
on("Optics.Focusing.Stem.Objective", "Defocus_SET")(_obj_set)
on("Optics.Focusing.Stem.Objective", "Focus_GET")(lambda t: t.S()["dfc"] / 30000.0)
on("Optics.Focusing.Stem.Objective", "Focus_SET")(lambda t, v: t.set(dfc=float(np.clip(v, -1, 1)) * 30000.0))
on("Optics.Focusing.Stem.Objective", "ResetDefocus")(lambda t: setattr(t, "defocus_ref_nm", t.S()["dfc"]))
on("Optics.Focusing.Stem.Intensity", "Defocus_GET")(_int_get)
on("Optics.Focusing.Stem.Intensity", "Defocus_SET")(_int_set)
on("Optics.Focusing.Stem.Intensity", "Focus_GET")(lambda t: (t.S()["bright"] - XO) / 100.0)
on("Optics.Focusing.Stem.Intensity", "Focus_SET")(lambda t, v: t.set(bright=float(np.clip(XO + 100.0 * float(v), 0, 100))))
on("Optics.Focusing.Stem.Intensity", "ResetDefocus")(lambda t: t.set(bright=XO))


# ====================================================================== magnification and camera length in STEM
def _stem_mag(m):
    label = ("%g Mx" % (m / 1e6)) if m >= 1e6 else ("%g kx" % (m / 1e3))
    return st.MagnificationData(float(m), float(m), 0.0, label, "STEM", "HM")


from . import handlers as _h          # noqa: E402  (TEM handlers to fall back on)
_tem_mag = {k: _h._handlers[("Optics.Magnification", k)] for k in ("AvailableValues_GET", "Value_GET", "Value_SET", "Increase")}


@on("Optics.Magnification", "AvailableValues_GET")
def _(t):
    if not _is_stem(t.S()):
        return _tem_mag["AvailableValues_GET"](t)
    return [_stem_mag(m) for m in _info(t)["mags"]]


@on("Optics.Magnification", "Value_GET")
def _(t):
    S = t.S()
    if not _is_stem(S):
        return _tem_mag["Value_GET"](t)
    i = _info(t)
    return _stem_mag(1e8 / i["fov_nm"])


@on("Optics.Magnification", "Value_SET")
def _(t, v):
    if not _is_stem(t.S()):
        return _tem_mag["Value_SET"](t, v)
    t.link.call("stem_set", mag=float(v.nominal))


@on("Optics.Magnification", "Increase")
def _(t, steps):
    S = t.S()
    if not _is_stem(S):
        return _tem_mag["Increase"](t, steps)
    i = _info(t)
    k = int(np.clip(_st(t, S)["mag"] + int(steps), 0, len(i["mags"]) - 1))
    t.link.call("stem_set", mag=i["mags"][k])
    return _stem_mag(i["mags"][k])


def _cl_data(mm, i_rot):
    return st.CameraLengthData(mm * 1e-3, mm * 1e-3 * 0.985, math.radians(i_rot), "%g mm" % mm, "HM")


_tem_cl = {k: _h._handlers[("Optics.CameraLength", k)] for k in ("AvailableValues_GET", "Value_GET", "Value_SET", "Increase")}


@on("Optics.CameraLength", "AvailableValues_GET")
def _(t):
    if not _is_stem(t.S()):
        return _tem_cl["AvailableValues_GET"](t)
    i = _info(t)
    return [_cl_data(c, r) for c, r in zip(i["cls"], i["cl_rot"])]


def _need_diffraction(S):
    if S.get("mode") == "img":                          # as on the AutoScript TEM server
        raise server_profile.server_error("Camera length is only available in diffraction mode.")


@on("Optics.CameraLength", "Value_GET")
def _(t):
    S = t.S()
    if not _is_stem(S):
        _need_diffraction(S)
        return _tem_cl["Value_GET"](t)
    i = _info(t)
    k = _st(t, S)["cl"]
    return _cl_data(i["cls"][k], i["cl_rot"][k])


@on("Optics.CameraLength", "Value_SET")
def _(t, v):
    if not _is_stem(t.S()):
        _need_diffraction(t.S())
        return _tem_cl["Value_SET"](t, v)
    cls = _info(t)["cls"]
    k = int(np.argmin([abs(math.log(max(v.nominal, 1e-4) * 1e3 / c)) for c in cls]))
    if abs(cls[k] - v.nominal * 1e3) / cls[k] > 0.05:
        raise TwinApiError("Camera length %g m is not available; see optics.camera_length.available_values" % v.nominal)
    t.set(stem={"cl": k})


@on("Optics.CameraLength", "Increase")
def _(t, steps):
    S = t.S()
    if not _is_stem(S):
        return _tem_cl["Increase"](t, steps)
    i = _info(t)
    k = int(np.clip(_st(t, S)["cl"] + int(steps), 0, len(i["cls"]) - 1))
    t.set(stem={"cl": k})
    return _cl_data(i["cls"][k], i["cl_rot"][k])


# ====================================================================== scanning detectors
def _present(t, S=None):
    from . import instrument
    s = _st(t, S)
    fitted = instrument.current()["detectors"].get("scanning") or []
    return [d for d in stm.DETECTORS if d in fitted and (s.get("panther", True) or d not in ("BF-S", "DF-S"))]


def _eds_present():
    from . import instrument
    return [stm.EDS_NAME] if instrument.has("eds") else []


@on("Detectors", "ScanningDetectors_GET")
def _(t): return _present(t)


@on("Detectors", "GetScanningDetector")
def _(t, name):
    if name not in _present(t):
        raise TwinApiError("Scanning detector %s is not present; available: %s" % (name, _present(t)))
    return DynamicObjectHandle(name)


def _det(t, h):
    d = hid(h)
    if d not in stm.DETECTORS:
        raise TwinApiError("Unknown scanning detector %s" % d)
    return d, _st(t)["det"][d]


def _angles(t, d):
    info = _info(t)
    for x in info["dets"]:
        if x["name"] == d:
            return x["angles_mrad"]
    return [0, 0]


def _seg_list(d, names):
    names = [names] if isinstance(names, str) else list(names)
    ok = stm.SEGMENTS[d] + stm.VIRTUAL_SEGMENTS.get(d, []) + ["All"]
    for n in names:
        if n not in ok:
            raise TwinApiError("%s has no segment %s; segments: %s" % (d, n, stm.SEGMENTS[d]))
    out = []
    for n in names:
        out += stm.SEGMENTS[d] if n == "All" else ([s for s in stm.SEGMENTS[d] if s.startswith(n[:5])] if n in ("InnerRing", "OuterRing") else [n])
    return list(dict.fromkeys(out))


def _set_det(t, d, **kw):
    t.set(stem={"det": {d: kw}})


for _m, _f in {
    "Name_GET": lambda t, h: hid(h),
    "DisplayName_GET": lambda t, h: stm.DISPLAY[hid(h)],
    "InsertionState_GET": lambda t, h: "Inserted" if _det(t, h)[1]["in"] else "Retracted",
    "IsInsertable_GET": lambda t, h: True,
    "Gain_GET": lambda t, h: float(_det(t, h)[1]["gain"]),
    "GainLimits_GET": lambda t, h: st.Limits(*stm.GAIN_LIMITS),
    "RelativeGain_GET": lambda t, h: (float(_det(t, h)[1]["gain"]) - stm.GAIN_LIMITS[0]) / (stm.GAIN_LIMITS[1] - stm.GAIN_LIMITS[0]),
    "Offset_GET": lambda t, h: float(_det(t, h)[1]["offset"]),
    "OffsetLimits_GET": lambda t, h: st.Limits(*stm.OFFSET_LIMITS),
    "RelativeOffset_GET": lambda t, h: (float(_det(t, h)[1]["offset"]) - stm.OFFSET_LIMITS[0]) / (stm.OFFSET_LIMITS[1] - stm.OFFSET_LIMITS[0]),
    "CollectionAngleLimits_GET": lambda t, h: st.Limits(*(a * 1e-3 for a in _angles(t, hid(h)))),
}.items():
    on("DynamicObjects.ScanningDetector", _m)(_f)


def _lim(v, lo, hi, what):
    v = float(v)
    if not lo <= v <= hi:
        raise TwinApiError("%s %g is outside %g..%g" % (what, v, lo, hi))
    return v


on("DynamicObjects.ScanningDetector", "Insert")(lambda t, h: _set_det(t, _det(t, h)[0], **{"in": True}))
on("DynamicObjects.ScanningDetector", "Retract")(lambda t, h: _set_det(t, _det(t, h)[0], **{"in": False}))
on("DynamicObjects.ScanningDetector", "Gain_SET")(lambda t, h, v: _set_det(t, hid(h), gain=_lim(v, *stm.GAIN_LIMITS, "Gain")))
on("DynamicObjects.ScanningDetector", "Offset_SET")(lambda t, h, v: _set_det(t, hid(h), offset=_lim(v, *stm.OFFSET_LIMITS, "Offset")))
on("DynamicObjects.ScanningDetector", "RelativeGain_SET")(
    lambda t, h, v: _set_det(t, hid(h), gain=stm.GAIN_LIMITS[0] + _lim(v, 0, 1, "Relative gain") * (stm.GAIN_LIMITS[1] - stm.GAIN_LIMITS[0])))
on("DynamicObjects.ScanningDetector", "RelativeOffset_SET")(
    lambda t, h, v: _set_det(t, hid(h), offset=stm.OFFSET_LIMITS[0] + _lim(v, 0, 1, "Relative offset") * (stm.OFFSET_LIMITS[1] - stm.OFFSET_LIMITS[0])))


@on("DynamicObjects.ScanningDetector", "GetSegment")
def _(t, h, name):
    d = hid(h)
    _seg_list(d, name)
    return DynamicObjectHandle("%s/%s" % (d, name))


@on("DynamicObjects.ScanningDetector", "GetSegments")
def _(t, h, names=None):
    d = hid(h)
    segs = stm.SEGMENTS[d] if names is None else _seg_list(d, names)
    return [DynamicObjectHandle("%s/%s" % (d, s)) for s in segs]


@on("DynamicObjects.ScanningDetector", "GetEnabledSegments")
def _(t, h):
    d, D = _det(t, h)
    return [DynamicObjectHandle("%s/%s" % (d, s)) for s in D.get("segs", stm.SEGMENTS[d])]


@on("DynamicObjects.ScanningDetector", "SetEnabledSegments")
def _(t, h, names):
    d = hid(h)
    _set_det(t, d, segs=_seg_list(d, names))


@on("DynamicObjects.ScanningDetector", "ResetSegments")
def _(t, h):
    d = hid(h)
    _set_det(t, d, segs=list(stm.SEGMENTS[d]), sg={s: {} for s in stm.SEGMENTS[d]})


def _seg_set(key, lims):
    def fn(t, h, names, v):
        d = hid(h)
        v = _lim(v, *lims, key.capitalize())
        _set_det(t, d, sg={s: {key: v} for s in _seg_list(d, names)})
    return fn


on("DynamicObjects.ScanningDetector", "SetSegmentGain")(_seg_set("gain", stm.GAIN_LIMITS))
on("DynamicObjects.ScanningDetector", "SetSegmentOffset")(_seg_set("offset", stm.OFFSET_LIMITS))


def _seg(t, h):
    d, s = hid(h).split("/", 1)
    return d, s, _st(t)["det"][d]


def _seg_go(t, h, key):
    d, s, D = _seg(t, h)
    return float(((D.get("sg") or {}).get(s) or {}).get(key, D[key]))


for _m, _f in {
    "Name_GET": lambda t, h: _seg(t, h)[1],
    "DetectorName_GET": lambda t, h: _seg(t, h)[0],
    "IsEnabled_GET": lambda t, h: _seg(t, h)[1] in _seg(t, h)[2].get("segs", []),
    "Gain_GET": lambda t, h: _seg_go(t, h, "gain"),
    "Offset_GET": lambda t, h: _seg_go(t, h, "offset"),
}.items():
    on("DynamicObjects.DetectorSegment", _m)(_f)


@on("DynamicObjects.DetectorSegment", "IsEnabled_SET")
def _(t, h, v):
    d, s, D = _seg(t, h)
    segs = [x for x in D.get("segs", []) if x != s] + ([s] if v else [])
    _set_det(t, d, segs=[x for x in stm.SEGMENTS[d] if x in segs])


on("DynamicObjects.DetectorSegment", "Gain_SET")(lambda t, h, v: _set_det(t, _seg(t, h)[0], sg={_seg(t, h)[1]: {"gain": _lim(v, *stm.GAIN_LIMITS, "Gain")}}))
on("DynamicObjects.DetectorSegment", "Offset_SET")(lambda t, h, v: _set_det(t, _seg(t, h)[0], sg={_seg(t, h)[1]: {"offset": _lim(v, *stm.OFFSET_LIMITS, "Offset")}}))


# ====================================================================== STEM acquisition
def _region(region, size):
    """AutoScript Region (pixels or relative) -> [x, y, w] relative to the full field and the output size."""
    if region is None:
        return None, size
    r = region.rectangle
    vals = [float(r.left), float(r.top), float(r.width), float(r.height)]
    if (region.coordinate_system or "Relative") == "Pixels":
        vals = [v / size for v in vals]
    x, y, w, h = vals
    w = max(w, h)
    if not (0 <= x and 0 <= y and w > 0 and x + w <= 1.0001 and y + w <= 1.0001):
        raise TwinApiError("Region must lie inside the scan field")
    return [x, y, w], max(8, int(round(w * size)))


def acquire_stem(t, channels, size, dwell, region=None, record=True):
    """STEM images for a list of channels ("HAADF", "DF4/Segment1", ...), one AdornedImage per channel."""
    S = _need_stem(t)
    size, dwell = int(size), float(dwell)
    if size < 8 or size > 4096:
        raise TwinApiError("Scan size must be 8..4096 pixels (ImageSize presets 128..4096)")
    lo, hi = stm.DWELL_LIMITS
    if not lo <= dwell <= hi:
        raise TwinApiError("Dwell time %g s is outside %g..%g s" % (dwell, lo, hi))
    if not channels:
        raise TwinApiError("No scanning detector given")
    s = _st(t, S)
    for ch in channels:
        d = stm.detector_of(ch)
        if d not in _present(t, S):
            raise TwinApiError("Scanning detector %s is not present; available: %s" % (d, _present(t, S)))
        if not s["det"][d]["in"]:
            raise TwinApiError("Detector %s is retracted (detectors.get_scanning_detector('%s').insert())" % (d, d))
    if _screen_in(S) and any(stm.detector_of(c) not in stm.UPPER for c in channels):
        t.set(screen="out")                       # BF / DF detectors sit below the fluorescent screen
        log.info("fluorescent screen lifted for the BF/DF detectors")
    rel, n_out = _region(region, size)
    t0 = time.time()
    r = t.link.call("stem_signals", size=min(n_out, 2048), dwell=dwell, chans=list(channels), region=rel, timeout=900.0)
    from .handlers import _multiscale
    ms = _multiscale()
    if ms is not None:                            # multiscale specimen: signals from tem_twin3/multiscale
        r = ms.stem_signals(t.link, r, list(channels), rel)
    n = r["n"]
    rng = np.random.default_rng()
    I = float(r["I_nA"])
    frame_time = size * size * dwell + size * 20e-6
    out = []
    for ch in channels:
        E = _f32(r["E"][ch], n)
        if n_out != n:
            E = stm.upsample(E, n_out)
        go = r["go"][ch]
        img = stm.detector_output(E, I, dwell, go["gain"], go["offset"], rng)
        out.append(st.AdornedImage(img, _metadata(t, r, ch, img, n_out, size, dwell, frame_time, rel)))
    t.last_stem = {"channels": list(channels), "size": n_out, "dwell_time": dwell, "frame_time": frame_time,
                   "probe_current_pA": I * 1000, "computed_in_s": round(time.time() - t0, 2)}
    return out


def _metadata(t, r, ch, img, n, size, dwell, frame_time, rel):
    S = r["S"]
    s = S["stem"]
    fov = r["fov_nm"] * 1e-9
    px = fov / n
    d = stm.detector_of(ch)
    a1, a2 = r["angles"].get(ch, [0, 0])
    meta = st.AdornedImageMetadata()
    meta.binary_result = md_mod.AdornedImageMetadataBinaryResult(
        pixel_size=P(px, px), bits_per_pixel=16, detector=ch, image_size=P(n, n),
        pixel_value_minimum=float(img.min()), pixel_value_maximum=float(img.max()), pixel_value_mean=float(img.mean()),
        pixel_value_standard_deviation=float(img.std()))
    meta.scan_settings = md_mod.AdornedImageMetadataScanSettings(
        scan_rotation=math.radians(s["rot"]), scan_size=P(n, n), dwell_time=dwell, frame_time=frame_time, line_time=n * dwell + 20e-6,
        acquisition_time=frame_time, line_integration_count=1, line_interlacing=1, mains_lock_on=False,
        scan_area=st.Rectangle(*(rel[0], rel[1], rel[2], rel[2]) if rel else (0.0, 0.0, 1.0, 1.0)))
    seg = ch.split("/")[1] if "/" in ch else ",".join(s["det"][d].get("segs", []))
    meta.scanning_detectors = [md_mod.AdornedImageMetadataScanningDetector(
        detector_name=ch, detector_type="ScanningDetector", enabled=True, inserted=True, signal=d, segments=seg,
        gain=float(r["go"][ch]["gain"]), offset=float(r["go"][ch]["offset"]), collection_angle_range=st.Limits(a1 * 1e-3, a2 * 1e-3))]
    meta.optics = md_mod.AdornedImageMetadataOptics(
        acceleration_voltage=S["ht"] * 1e3, optical_mode="Stem", probe_mode="NanoProbe", illumination_mode="Probe",
        projector_mode="Diffraction" if S["mode"] == "diff" else "Imaging",
        camera_length=r["cl_mm"] * 1e-3, beam_convergence=r["alpha_mrad"] * 1e-3, beam_current=r["I_nA"] * 1e-9,
        beam_diameter=r["probe"]["fwhm_nm"] * 1e-9, scan_field_of_view=P(fov, fov), full_scan_field_of_view=P(fov / (rel[2] if rel else 1), fov / (rel[2] if rel else 1)),
        nominal_magnification=1e8 / (r["fov_nm"] / (rel[2] if rel else 1)), spot_index=int(S["spot"]),
        stem_focus=r["defocus_nm"] * 1e-9, defocus=(S["dfc"] - t.defocus_ref_nm) * 1e-9, spherical_aberration=1.2e-3,
        beam_shift=P(S["bs"]["x"] * BS_M, S["bs"]["y"] * BS_M), beam_tilt=P(S["btilt"]["x"] * BT_RAD, S["btilt"]["y"] * BT_RAD),
        illumination_intensity_normalized=S["bright"] / 100.0)
    meta.acquisition = md_mod.AdornedImageMetadataAcquisition(acquisition_date_time=time.strftime("%Y-%m-%dT%H:%M:%S"))
    return meta


def _seg_channels(segs):
    return [hid(x) for x in segs]


@on("Acquisition", "AcquireStemImage")
def _(t, detector, size, dwell):
    return acquire_stem(t, [detector], size, dwell)[0]


@on("Acquisition", "AcquireStemImages")
def _(t, detectors, size, dwell):
    return acquire_stem(t, list(detectors), size, dwell)


@on("Acquisition", "AcquireStemSegmentImages")
def _(t, segments, size, dwell):
    return acquire_stem(t, _seg_channels(segments), size, dwell)


def _adv_channels(s):
    ch = list(s.detector_types or []) + _seg_channels(s.detector_segments or [])
    if not ch:
        raise TwinApiError("StemAcquisitionSettings: give detector_types or detector_segments")
    return ch


def _adv(t, s):
    imgs = acquire_stem(t, _adv_channels(s), s.size or 1024, s.dwell_time, s.region)
    if s.auto_beam_blank:
        t.set(beam=False)
    return imgs


on("Acquisition", "AcquireStemImagesAdvanced")(_adv)


@on("Acquisition", "StartAcquireStemImagesAdvanced")
def _(t, s, cont=None):
    _need_stem(t)
    ch = _adv_channels(s)
    hid_ = "cstem-%d" % next(_ids)
    _continuous[hid_] = stm.ContinuousScan(t, s, lambda: acquire_stem(t, ch, s.size or 512, s.dwell_time, s.region),
                                           getattr(cont, "buffer_size", None) if cont else None)
    _continuous[hid_].channels = ch
    _continuous[hid_].next()
    return DynamicObjectHandle(hid_)


def _cont(h):
    c = _continuous.get(hid(h))
    if c is None:
        raise TwinApiError("Unknown continuous STEM acquisition")
    return c


def _pick(c, imgs, detector=None, segment=None):
    if detector is None:
        return imgs[0]
    key = detector + ("/" + segment if segment else "")
    if key not in c.channels:
        raise TwinApiError("%s is not part of this acquisition (%s)" % (key, c.channels))
    return imgs[c.channels.index(key)]


on("DynamicObjects.ContinuousStemAcquisition", "GetImage")(lambda t, h, d=None, sg=None: _pick(_cont(h), _cont(h).frames[-1], d, sg))
on("DynamicObjects.ContinuousStemAcquisition", "WaitForNextFrame")(lambda t, h, d=None, sg=None: _pick(_cont(h), _cont(h).next(), d, sg))
on("DynamicObjects.ContinuousStemAcquisition", "GetAllImages")(lambda t, h: _cont(h).frames[-1])
on("DynamicObjects.ContinuousStemAcquisition", "State_GET")(lambda t, h: _cont(h).state)
on("DynamicObjects.ContinuousStemAcquisition", "StopAcquisition")(lambda t, h: setattr(_cont(h), "state", "Stopped"))
on("DynamicObjects.ContinuousStemAcquisition", "ContinueAcquisition")(lambda t, h: setattr(_cont(h), "state", "Running"))
on("Acquisition", "ContinuousStemAcquisitions_GET")(lambda t: [DynamicObjectHandle(k) for k, c in _continuous.items() if c.state == "Running"])


def _stem_data(t, camera, size, dwell):
    raise TwinApiError("4D-STEM (scan-synchronised camera data) is not modelled in the twin; use the scanning "
                       "detectors, or park the beam (optics.paused_scan_beam_position) and acquire the Ronchigram "
                       "with the camera.")


_stem_data.unavailable = True
on("Acquisition", "AcquireStemData")(_stem_data)
on("Acquisition", "AcquireStemDataAdvanced")(lambda t, s: _stem_data(t, None, 0, 0))
_h._handlers[("Acquisition", "AcquireStemDataAdvanced")].unavailable = True


# ====================================================================== STEM auto focus
@on("AutoFunctions", "RunStemAutoFocus")
def _(t, settings=None):
    """Focus (and, if asked, condenser stigmation) by maximising the high-frequency power of small STEM images."""
    S = _need_stem(t)
    det = (settings and settings.scanning_detector) or ("HAADF" if _st(t, S)["det"]["HAADF"]["in"] else None)
    if not det:
        raise TwinApiError("RunStemAutoFocus: give settings.scanning_detector (an inserted detector)")
    size = int((settings and settings.size) or 256)
    dwell = float((settings and settings.dwell_time) or 2e-6)
    acc = (settings and settings.accuracy_level) or "Fine"
    fov = float(_info(t)["fov_nm"])

    def sharp():
        img = acquire_stem(t, [det], size, dwell)[0].data.astype(np.float64)
        # signal power at mid frequencies above the white-noise floor (estimated near Nyquist)
        F = np.abs(np.fft.fft2(img - img.mean())) ** 2
        k = np.hypot(*np.meshgrid(np.fft.fftfreq(size), np.fft.fftfreq(size)))
        noise = float(F[k > 0.42].mean())
        band = (k > 0.03) & (k < 0.3)
        return float((F[band] - noise).sum())

    probe = acquire_stem(t, [det], size, dwell)[0].data
    if (probe >= 65535).mean() > 0.2 or (probe == 0).mean() > 0.2 or probe.std() < 2:
        raise TwinApiError("RunStemAutoFocus: the %s image is saturated or has no contrast; set the detector gain and "
                           "offset (or move to an area with specimen) first" % det)
    d0 = t.S()["dfc"]
    span = max(30.0, min(4000.0, fov * 3.0))                 # nm: search range grows with the field
    steps = {"Coarse": 9, "Fine": 13, "UltraFine": 17}.get(acc, 13)
    best = (sharp(), d0)
    for _ in range(3):
        for z in np.linspace(best[1] - span, best[1] + span, steps):
            t.set(dfc=float(z))
            v = sharp()
            if v > best[0]:
                best = (v, float(z))
        span /= 4.0
    t.set(dfc=best[1])
    ast = 0.0
    if settings and settings.auto_stigmate:
        s0 = dict(t.S()["c2stig"])
        cur = (sharp(), s0["x"], s0["y"])
        for step in (0.05, 0.015, 0.005):
            for _ in range(4):
                moved = False
                for dx, dy in ((step, 0), (-step, 0), (0, step), (0, -step)):
                    t.set(c2stig={"x": cur[1] + dx, "y": cur[2] + dy})
                    v = sharp()
                    if v > cur[0]:
                        cur, moved = (v, cur[1] + dx, cur[2] + dy), True
                if not moved:
                    break
        t.set(c2stig={"x": cur[1], "y": cur[2]})
        ast = math.hypot(cur[1] - s0["x"], cur[2] - s0["y"]) * 100e-9
    if settings and settings.reset_beam_blanker_afterwards:
        t.set(beam=False)
    return st.RunStemAutoFocusResults(ast, (best[1] - d0) * 1e-9)


def _sharpness(img, k_hi=0.3):
    """Signal power between 0.03 cycles/px and k_hi above the white-noise floor (estimated near Nyquist)."""
    n = img.shape[0]
    w = np.hanning(n)
    F = np.abs(np.fft.fft2((img - img.mean()) * w[:, None] * w[None, :])) ** 2
    k = np.hypot(*np.meshgrid(np.fft.fftfreq(n), np.fft.fftfreq(n)))
    noise = float(F[k > 0.42].mean())
    return float((F[(k > 0.03) & (k < k_hi)] - noise).sum())


def _parabola_step(get, put, h, measure):
    """Sample x0 + (-2..2)·h, fit a parabola and move to its maximum (at most 2.5 h away) or to the best sample."""
    x0 = get()
    ks = np.arange(-2, 3, dtype=float)
    ys = []
    for k in ks:
        put(x0 + k * h)
        ys.append(measure())
    a, b, _ = np.polyfit(ks, ys, 2)
    kb = float(np.clip(-b / (2 * a), -2.5, 2.5)) if a < 0 else float(ks[int(np.argmax(ys))])
    put(x0 + kb * h)
    return kb * h


@on("AutoFunctions", "RunOptiStem")
def _(t, settings=None):
    """OptiStem on an uncorrected Talos: C1 (probe focus) or C1A1 (focus and condenser two-fold astigmatism), by
    maximising the image power up to the cut-off frequency in 256² HAADF (or first inserted detector) scans. B2A2
    (axial coma and two-fold from a probe corrector) needs a corrector, which the twin does not have."""
    S = _need_stem(t)
    method = (settings and settings.method) or "C1A1"
    if method not in ("C1", "C1A1", "B2A2"):
        raise TwinApiError("RunOptiStem: method must be C1, C1A1 or B2A2")
    if method == "B2A2":
        raise TwinApiError("RunOptiStem B2A2 needs a probe corrector; the twin models an uncorrected Talos")
    sst = _st(t, S)
    det = next((d for d in ("HAADF", "DF4", "DF2", "BF") if sst["det"].get(d, {}).get("in")), None)
    if not det:
        raise TwinApiError("RunOptiStem: insert a scanning detector (HAADF) first")
    dwell = float((settings and settings.dwell_time) or 16e-6)
    size = 256
    info = _info(t)
    px_m = float(info["fov_nm"]) * 1e-9 / size
    alpha = float(info["probe"]["alpha_mrad"]) * 1e-3
    k_hi = 0.3
    if settings and settings.cutoff_in_pixels:
        k_hi = 1.0 / float(settings.cutoff_in_pixels)
    elif settings and settings.cutoff_spatial_frequency:
        k_hi = float(settings.cutoff_spatial_frequency) * px_m
    k_hi = float(np.clip(k_hi, 0.06, 0.45))

    def measure():
        return np.mean([_sharpness(acquire_stem(t, [det], size, dwell, record=False)[0].data.astype(np.float64), k_hi) for _ in range(2)])

    img = acquire_stem(t, [det], size, dwell, record=False)[0].data
    if (img >= 65535).mean() > 0.2 or (img == 0).mean() > 0.2 or img.std() < 12:
        raise TwinApiError("RunOptiStem: the %s image is saturated or has no contrast; run Auto C/B or move to specimen" % det)
    v0 = measure()
    h_f = float(np.clip(3 * px_m * 1e9 / alpha, 3.0, 2000.0))   # nm: the probe blur 2·α·Δf spans a few pixels
    get_f = lambda: t.S()["dfc"]
    put_f = lambda v: t.set(dfc=float(v))
    _parabola_step(get_f, put_f, h_f, measure)
    if method == "C1A1":
        for h in (0.15, 0.06, 0.025, 0.012):
            for ax in ("x", "y"):
                _parabola_step(lambda ax=ax: t.S()["c2stig"][ax], lambda v, ax=ax: t.set(c2stig={ax: float(v)}), h, measure)
            _parabola_step(get_f, put_f, h * 150, measure)
    else:
        for h in (h_f / 3, h_f / 8):
            _parabola_step(get_f, put_f, h, measure)
    v1 = measure()
    # sharpness of 2-frame scans scatters by ~10 % (shot noise, drift): Improved / Good (unchanged within noise) / Bad
    q = "Bad" if v1 <= 0 else ("Improved" if v1 > 1.1 * v0 else ("Good" if v1 >= 0.8 * v0 else "Bad"))
    log.info("RunOptiStem %s: sharpness %.3g -> %.3g (%s)", method, v0, v1, q)
    return st.RunOptiStemResults(q)


# ====================================================================== Super-X EDS
@on("Detectors", "EdsDetectors_GET")
def _(t): return _eds_present()


@on("Detectors", "GetEdsDetector")
def _(t, name):
    if name not in _eds_present():
        raise TwinApiError("EDS detector %s is not present; available: %s" % (name, _eds_present()))
    return DynamicObjectHandle(name)


def _eds(t):
    return _st(t).get("eds") or {"in": True, "segs": [1, 2, 3, 4]}


for _m, _f in {
    "Name_GET": lambda t, h: stm.EDS_NAME,
    "DisplayName_GET": lambda t, h: "Super-X (twin)",
    "InsertionState_GET": lambda t, h: "Inserted" if _eds(t)["in"] else "Retracted",
    "IsInsertable_GET": lambda t, h: True,
    "BinCounts_GET": lambda t, h: list(stm.EDS_BIN_COUNTS),
    "Dispersions_GET": lambda t, h: list(stm.EDS_DISPERSIONS),
    "ShapingTimes_GET": lambda t, h: list(stm.EDS_SHAPING_TIMES),
    "GetSegments": lambda t, h: [DynamicObjectHandle("SuperX/" + s) for s in stm.EDS_SEGMENTS],
    "GetEnabledSegments": lambda t, h: [DynamicObjectHandle("SuperX/Segment%d" % k) for k in _eds(t)["segs"]],
}.items():
    on("DynamicObjects.EdsDetector", _m)(_f)
on("DynamicObjects.EdsDetector", "Insert")(lambda t, h: t.set(stem={"eds": {"in": True}}))
on("DynamicObjects.EdsDetector", "Retract")(lambda t, h: t.set(stem={"eds": {"in": False}}))
on("DynamicObjects.EdsDetector", "ResetSegments")(lambda t, h: t.set(stem={"eds": {"segs": [1, 2, 3, 4]}}))


def _eds_segnums(names):
    names = [names] if isinstance(names, str) else [hid(n) if not isinstance(n, str) else n for n in names]
    out = []
    for n in names:
        n = n.split("/")[-1]
        if n == "All":
            return [1, 2, 3, 4]
        if n not in stm.EDS_SEGMENTS:
            raise TwinApiError("Super-X has segments %s" % stm.EDS_SEGMENTS)
        out.append(int(n[-1]))
    return sorted(set(out))


on("DynamicObjects.EdsDetector", "GetSegment")(lambda t, h, n: DynamicObjectHandle("SuperX/" + "Segment%d" % _eds_segnums(n)[0]))
on("DynamicObjects.EdsDetector", "SetEnabledSegments")(lambda t, h, n: t.set(stem={"eds": {"segs": _eds_segnums(n)}}))
on("DynamicObjects.EdsDetectorSegment", "Name_GET")(lambda t, h: hid(h).split("/")[-1])
on("DynamicObjects.EdsDetectorSegment", "DetectorName_GET")(lambda t, h: stm.EDS_NAME)
on("DynamicObjects.EdsDetectorSegment", "IsEnabled_GET")(lambda t, h: int(hid(h)[-1]) in _eds(t)["segs"])
on("DynamicObjects.EdsDetectorSegment", "IsEnabled_SET")(
    lambda t, h, v: t.set(stem={"eds": {"segs": sorted(set([s for s in _eds(t)["segs"] if s != int(hid(h)[-1])] + ([int(hid(h)[-1])] if v else [])))}}))
on("DynamicObjects.EdsDetectorSegment", "DeadTimeFraction_GET")(lambda t, h: float((getattr(t, "last_eds", None) or {}).get("dead", 0.0)))
on("DynamicObjects.EdsDetectorSegment", "InputCountRate_GET")(lambda t, h: int((getattr(t, "last_eds", None) or {}).get("icr", 0) / 4))
on("DynamicObjects.EdsDetectorSegment", "OutputCountRate_GET")(lambda t, h: int((getattr(t, "last_eds", None) or {}).get("ocr", 0) / 4))


def _eds_check(t, s):
    from . import instrument
    instrument.require("eds", "EDS")
    if not _eds(t)["in"]:
        raise TwinApiError("The Super-X detector is retracted (detectors.get_eds_detector(EdsDetectorType.SUPER_X).insert())")
    if s.eds_detector not in (None, "", stm.EDS_NAME):
        raise TwinApiError("EDS detector %s is not present; available: %s" % (s.eds_detector, [stm.EDS_NAME]))
    disp = float(s.dispersion or 10.0)
    if disp not in stm.EDS_DISPERSIONS:
        raise TwinApiError("Dispersion must be one of %s eV" % (stm.EDS_DISPERSIONS,))
    shaping = float(s.shaping_time or 1e-6)
    segs = _eds_segnums(s.detector_segments) if getattr(s, "detector_segments", None) else _eds(t)["segs"]
    return disp, shaping, segs


@on("Analysis.Eds", "AcquireSpectrum")
def _(t, s):
    disp, shaping, segs = _eds_check(t, s)
    bins = 4096 if disp <= 10 else 2048
    T = float(s.exposure_time or 10.0)
    r = t.link.call("stem_eds", disp=disp, bins=bins, timeout=120.0)
    prof = {e: np.frombuffer(base64.b64decode(v), dtype=np.float32).astype(np.float64) for e, v in r["profiles"].items()}
    lam = stm.spectrum_expected(r["areal"], prof, float(r["I_nA"]), 1.0, len(segs))
    if lam is None:
        lam = np.zeros(bins)
    icr = float(lam.sum())
    log.info("EDS: probe %.4g nA, atoms/nm² %s, %.4g counts/s", float(r["I_nA"]), {k: round(v, 2) for k, v in r["areal"].items()}, icr)
    dead = stm.eds_dead_time(icr, len(segs), shaping)
    live = T if (s.exposure_time_type or "LiveTime") == "LiveTime" else T * (1 - dead)
    counts = np.random.default_rng().poisson(lam * live).astype(np.uint32)
    real = live / (1 - dead) if dead < 1 else live
    t.last_eds = {"icr": icr, "ocr": icr * (1 - dead), "dead": dead, "live": live, "real": real, "areal": r["areal"]}
    try:                                       # show it on the page too (EDS panel and the acquired-images list)
        t.link.send_event(type="eds_show", counts=base64.b64encode(counts.astype("<u4").tobytes()).decode("ascii"),
                          disp=disp, live_s=live, real_s=real, icr=icr, ocr=icr * (1 - dead), dead=dead, areal=r["areal"])
    except Exception as ex:                    # no page: the spectrum still goes back to the caller
        log.debug("eds_show: %s", ex)
    meta = st.AdornedImageMetadata()
    meta.analytical_detectors = [md_mod.AdornedImageMetadataAnalyticalDetector(
        detector_name=stm.EDS_NAME, detector_type="EDS", enabled=True, inserted=True, dispersion=disp, offset_energy=0.0,
        live_time=live, real_time=real, input_count_rate=icr, output_count_rate=icr * (1 - dead), pulse_process_time=shaping,
        collection_angle=0.9 * len(segs) / 4.0, elevation_angle=math.radians(18.0))]
    meta.optics = md_mod.AdornedImageMetadataOptics(acceleration_voltage=r["S"]["ht"] * 1e3, beam_current=r["I_nA"] * 1e-9,
                                                    optical_mode="Stem" if _is_stem(r["S"]) else "Tem")
    meta.acquisition = md_mod.AdornedImageMetadataAcquisition(acquisition_date_time=time.strftime("%Y-%m-%dT%H:%M:%S"))
    return st.AdornedSpectrum(counts, meta)


def _spectrum_image(t, s, internal=None):
    disp, shaping, segs = _eds_check(t, s)
    _need_stem(t)
    n = int(s.size or 128)
    if not 8 <= n <= 512:
        raise TwinApiError("Spectrum-image size must be 8..512 pixels in the twin")
    dwell = float(s.dwell_time or 2e-5)
    frames = int(getattr(internal, "number_of_frames", None) or 1)
    bins = 2048 if disp >= 10 else 4096
    chans = list(s.scanning_detectors or []) + _seg_channels(s.scanning_detector_segments or [])
    chans = [c for c in chans if _st(t)["det"][stm.detector_of(c)]["in"]] or (["HAADF"] if _st(t)["det"]["HAADF"]["in"] else [])
    r = t.link.call("stem_eds", n=n, disp=disp, bins=bins, chans=chans, dwell=dwell * frames, timeout=900.0)
    maps = {e: _f32(v, n) for e, v in r["maps"].items()}
    prof = {e: np.frombuffer(base64.b64decode(v), dtype=np.float32).astype(np.float64) for e, v in r["profiles"].items()}
    cube = stm.spectrum_image(maps, prof, float(r["I_nA"]), dwell, frames, len(segs))
    rng = np.random.default_rng()
    images = {}
    for ch, b in r["images"].items():
        go = r["go"][ch]
        images[ch] = stm.detector_output(_f32(b, n), float(r["I_nA"]), dwell * frames, go["gain"], go["offset"], rng)
    meta = {"twin": "TEM digital twin", "detector": stm.EDS_NAME, "high_tension_kV": r["S"]["ht"], "probe_current_pA": r["I_nA"] * 1000,
            "dwell_time_s": dwell, "frames": frames, "pixel_size_nm": r["fov_nm"] / n, "field_nm": r["fov_nm"], "segments": segs,
            "elements_atoms_per_nm2": {e: float(m.mean()) for e, m in maps.items()}, "acquired": time.strftime("%Y-%m-%dT%H:%M:%S")}
    data = stm.write_emd(cube, disp, images, meta)
    hid_ = "si-%d" % next(_ids)
    _spectrum_images[hid_] = (data, time.strftime("%Y-%m-%dT%H:%M:%S"))
    t.last_spectrum_image = {"size": n, "channels": int(cube.shape[-1]), "dispersion_eV": disp, "bytes": len(data),
                             "total_counts": int(cube.sum())}
    log.info("spectrum image %dx%d x %d channels, %d counts", n, n, cube.shape[-1], int(cube.sum()))
    return DynamicObjectHandle(hid_)


on("Analysis.Eds", "AcquireSpectrumImage")(lambda t, s: _spectrum_image(t, s))
on("Analysis.Eds", "AcquireSpectrumImageInternal")(lambda t, s, i: _spectrum_image(t, s, i))


def _si(h):
    v = _spectrum_images.get(hid(h))
    if v is None:
        raise TwinApiError("Unknown spectrum image")
    return v


on("DynamicObjects.AdornedSpectrumImage", "GetNumberOfFileParts")(lambda t, h: max(1, math.ceil(len(_si(h)[0]) / PART)))
on("DynamicObjects.AdornedSpectrumImage", "GetFilePart")(lambda t, h, k: _si(h)[0][int(k) * PART:(int(k) + 1) * PART])
on("DynamicObjects.AdornedSpectrumImage", "AcquisitionStartDateTime_GET")(lambda t, h: _si(h)[1])
on("Analysis", "SpectrumImageHistory_GET")(lambda t: [DynamicObjectHandle(k) for k in _spectrum_images])
