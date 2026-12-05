"""
How the instrument's AutoScript server answers: the calls it refuses, its error messages and the shape of its data.

The twin models the column; this module makes its AutoScript server answer like the real instrument's server, so that
code tested on the twin meets the same refusals on the microscope. The instrument profile describes it under
autoscript.server (instruments/talos_f200x.yaml holds what notebooks 00-03 measured on the Talos F200X). A profile
without that section, or TEM_TWIN_SERVER_PROFILE=off, gives the twin's full server (every call answered).

    condenser_lenses        2: beam_diameter and illumination_mode are refused (three-condenser systems only)
    convergence_angle_tem   false: optics.convergence_angle is refused outside STEM
    licenses                e.g. [jpd]. Without "jpd" (Joint Prototype Development) the alignment-parameter calls
                            and the beam / aperture centering auto functions are refused
    configuration_keys      "twin_only": configuration.get_value() refuses every key except the twin's own twin.*
    apertures               fixed (not retractable) mechanisms, diameter unit (um or m), names, list order, fixed
                            mechanisms the twin does not model (C1), and whether a retracted mechanism answers
    cameras                 per camera: exposure_time_limits ("refuse" or [min, max] s), pixel_size_m,
                            supported_sizes [[size, area], ...], min_frame_px (smaller requests give this size)
    holder                  SingleTilt: no beta axis (position.b is None; the B axis is refused)
    magnification           submode_names {twin name: server name}; available_values "same_lens_mode" (only the
                            values of the current objective lens mode, LM or HM)

Refusals are raised as the server raises them: ApplicationServerException with the server's own text.
"""
import math
import os
import re

from .orc_server import TwinApiError

APP_SERVER_ERROR = 0x0208              # autoscript_core ApiErrorCode.APPLICATION_SERVER_ERROR -> ApplicationServerException
UNEXPECTED = "An unexpected error occurred in the application server."
JPD = UNEXPECTED + "\nValid Joint Prototype Development license is needed for this functionality."
JPD_CALLS = {("AutoFunctions", "RunBeamCentering"), ("AutoFunctions", "RunApertureCentering")}
JPD_OBJECTS = ("Optics.Alignments",)

_profile = None


def server_error(text):
    """A refusal as the AutoScript server sends it (the client raises ApplicationServerException)."""
    return TwinApiError(text, APP_SERVER_ERROR)


def profile():
    """The autoscript.server section of the instrument profile ({} = the twin's full server)."""
    global _profile
    if _profile is None:
        p = {}
        if os.environ.get("TEM_TWIN_SERVER_PROFILE", "").strip().lower() not in ("off", "0", "none", "false"):
            try:
                from . import instrument
                p = dict((instrument.current().get("autoscript") or {}).get("server") or {})
            except Exception:                        # noqa: BLE001 - no profile: full server
                p = {}
        _profile = p
    return _profile


def reset():
    global _profile
    _profile = None


def active():
    return bool(profile())


def condenser_lenses():
    return int(profile().get("condenser_lenses", 3))


# Licence profile (Meng 2026-11-28): the twin answers the calls the real Talos refuses for want of a licence (JPD:
# optics.alignments.*, run_beam_centering, run_aperture_centering, run_rotation_center_alignment), and they really
# correct the simulated misalignment. "real_talos" refuses them as the microscope does (the licences of the instrument
# profile, autoscript.server.licenses, and the calibration's no_licence_calls), for replays and benchmarks that need the
# real behaviour. Set by server.licence_profile in twin_settings.yaml, TEM_TWIN_LICENCE, or twin.state {"licence": ...}.
LICENCE_PROFILES = ("open", "real_talos")
_licence = None


def licence_profile():
    global _licence
    if _licence is None:
        v = os.environ.get("TEM_TWIN_LICENCE", "").strip().lower()
        if not v:
            try:
                from . import settings
                v = str((settings.get().get("server") or {}).get("licence_profile") or "open").strip().lower()
            except Exception:                        # noqa: BLE001 - no settings: the default
                v = "open"
        _licence = v if v in LICENCE_PROFILES else "open"
    return _licence


def set_licence_profile(name):
    global _licence
    v = str(name or "open").strip().lower().replace("-", "_").replace(" ", "_")
    if v not in LICENCE_PROFILES:
        raise ValueError("licence profile %r: one of %s" % (name, ", ".join(LICENCE_PROFILES)))
    _licence = v
    return _licence


def has_license(name):
    if licence_profile() == "open":
        return True
    lic = profile().get("licenses")
    return lic is None or name.lower() in [str(x).lower() for x in lic]


def _ap():
    return profile().get("apertures") or {}


def _cam(name):
    return (profile().get("cameras") or {}).get(str(name)) or {}


def is_fixed(mechanism):
    return str(mechanism) in [str(x) for x in (_ap().get("fixed") or [])]


def _hid(args):
    from .handlers import hid
    return hid(args[0]) if args and hasattr(args[0], "id") else None


def _is_stem(t):
    S = t.S()
    return bool((S.get("stem") or {}).get("on"))


# ------------------------------------------------------------------ before the twin answers
def intercept(t, key, args):
    """Raise the server's refusal for this call, or return (True, value) when the profile answers it itself;
    (False, None) lets the twin answer."""
    p = profile()
    if not p:
        return False, None
    obj, method = key
    name = method[:-4] if method.endswith(("_GET", "_SET")) else method

    if obj == "Optics" and name in ("BeamDiameter", "IlluminationMode") and condenser_lenses() < 3:
        raise server_error("%s is only available on systems with three condenser lenses." % name)
    if obj == "Optics" and method == "ConvergenceAngle_GET" and p.get("convergence_angle_tem") is False \
            and not _is_stem(t):
        raise server_error(UNEXPECTED + " BeamConvergence failed: Function is not supported")
    if not has_license("jpd") and (key in JPD_CALLS or obj in JPD_OBJECTS or _calibrated_jpd(key)):
        raise server_error(JPD)
    if obj == "Service.AutoScript.Server.Configuration" and method == "GetValue" \
            and p.get("configuration_keys") == "twin_only" and not str(args[0]).startswith("twin."):
        raise server_error(UNEXPECTED + "\nConfiguration key '%s' is not supported." % args[0])

    if obj == "DynamicObjects.ApertureMechanism":
        mech = _hid(args)
        ap = _ap()
        if is_fixed(mech):
            _keep_inserted(t, mech)
        if method == "IsRetractable_GET" and ap.get("fixed") is not None:
            return True, not is_fixed(mech)
        if method == "Retract" and is_fixed(mech):
            # CHECK on the Talos: retracting C2 was not tried; the text is a guess
            raise server_error("Aperture mechanism %s is not retractable." % mech)
        static = (ap.get("static") or {}).get(str(mech))
        if static:                                   # a fixed mechanism the twin does not model (C1)
            return True, _static_aperture(method, static)
        if ap.get("retracted_access") == "refuse" and method in ("Aperture_GET", "Aperture_SET", "Position_GET",
                                                                  "Position_SET"):
            from .handlers import APERTURES
            a = APERTURES.get(str(mech))
            if a is not None and not t.S()[a["key"]]["in"]:
                raise server_error("Aperture mechanism is retracted.")

    if obj == "DynamicObjects.CameraDetector" and method == "ExposureTimeLimits_GET":
        lim = _cam(_hid(args)).get("exposure_time_limits")
        if lim == "refuse":
            raise server_error(UNEXPECTED + " Camera %s doesn't support exposure_time_limits." % _hid(args))
        if lim:
            from autoscript_tem_microscope_client import structures as st
            return True, st.Limits(float(lim[0]), float(lim[1]))
    if obj == "DynamicObjects.CameraDetector" and method == "PixelSize_GET" and _cam(_hid(args)).get("pixel_size_m"):
        from .handlers import P
        v = float(_cam(_hid(args))["pixel_size_m"])
        return True, P(v, v)
    if obj == "DynamicObjects.CameraDetector" and method == "GetSupportedImageSizes" \
            and _cam(_hid(args)).get("supported_sizes"):
        from autoscript_tem_microscope_client import structures as st
        return True, [st.CameraImageSize(int(s), str(a)) for s, a in _cam(_hid(args))["supported_sizes"]]

    import os
    holder = os.environ.get("TEM_TWIN_HOLDER") or p.get("holder")   # TEM_TWIN_HOLDER / twin.holdertype=DoubleTilt
    if obj == "Specimen.Stage" and holder:
        if method == "GetHolderType":
            return True, holder
        if holder == "SingleTilt" and method == "GetAxisLimits" and str(args[0]).lower() == "b":
            raise server_error("Selected specimen holder doesn't have B axis.")
        if holder == "SingleTilt" and method in ("AbsoluteMove", "AbsoluteMoveSafe", "RelativeMove", "RelativeMoveSafe") \
                and args and getattr(args[0], "b", None) not in (None, 0, 0.0):
            # CHECK on the Talos: a beta move with the single-tilt holder was not tried; the text is a guess
            raise server_error("Selected specimen holder doesn't have B axis.")
    return False, None


def _calibrated_jpd(key):
    """Auto functions the calibration found refused on the instrument for the licence (talos_04 H02:
    RunRotationCenterAlignment)."""
    from . import calibration
    return key[0] == "AutoFunctions" and key[1] in calibration.no_licence_calls()


def _keep_inserted(t, mech):
    """A fixed mechanism is always in the beam on the instrument; the twin page may have it out (start-up state)."""
    from .handlers import APERTURES, log
    a = APERTURES.get(str(mech))
    if a is not None and not t.S()[a["key"]]["in"]:
        log.info("%s aperture inserted: it is fixed (not retractable) on this instrument", mech)
        t.set(**{a["key"]: {"in": True}})


def _static_aperture(method, d):
    from autoscript_tem_microscope_client import structures as st
    from .handlers import P
    um = float(d.get("diameter_um", 0))
    ap = _aperture(um)
    pos = d.get("position_m") or [0.0, 0.0]
    listed = [_aperture(float(u)) for u in (d.get("apertures_um") or [um])]
    return {"Aperture_GET": ap, "Apertures_GET": listed, "Position_GET": P(float(pos[0]), float(pos[1])),
            "InsertionState_GET": "Inserted", "IsRetractable_GET": False, "IsEnabled_GET": True}.get(method)


def _aperture(um):
    """An Aperture struct as the server reports it (diameter unit and name from the profile)."""
    from autoscript_tem_microscope_client import structures as st
    ap = _ap()
    d = um if ap.get("diameter_unit") == "um" else um * 1e-6
    name = ("%g" % um) if ap.get("names") == "number" else "%d um" % um
    return st.Aperture(name, "Circular", d)


# ------------------------------------------------------------------ after the twin answered
def after(t, key, args, value):
    """Reshape the twin's answer as the server gives it."""
    p = profile()
    if not p:
        return value
    obj, method = key
    if obj == "DynamicObjects.ApertureMechanism" and method in ("Apertures_GET", "Aperture_GET") and _ap():
        from .handlers import APERTURES
        a = APERTURES.get(str(_hid(args)))
        if a is not None:
            if method == "Aperture_GET":
                return _aperture(a["sizes"][t.S()[a["key"]]["size"]])
            sizes = list(a["sizes"])
            if _ap().get("order") == "descending":
                sizes = sorted(sizes, reverse=True)
            return [_aperture(u) for u in sizes]
    import os
    if obj == "Specimen.Stage" and method == "Position_GET" and value is not None \
            and (os.environ.get("TEM_TWIN_HOLDER") or p.get("holder")) == "SingleTilt":
        value.b = None
    if obj == "Optics.Magnification" and not _is_stem(t):
        mg = p.get("magnification") or {}
        names = mg.get("submode_names") or {}
        if method == "AvailableValues_GET" and mg.get("available_values") == "same_lens_mode":
            from .handlers import MAGS
            olm = MAGS[t.S()["mag"]][2]
            value = [v for v in value if v.objective_lens_mode == olm]
        table = mg.get("table")
        if table and method in ("AvailableValues_GET", "Value_GET", "Increase"):
            value = [_measured_mag(table, v) for v in value] if isinstance(value, list) else _measured_mag(table, value)
        elif names and method in ("AvailableValues_GET", "Value_GET", "Increase"):
            from autoscript_tem_microscope_client import structures as st

            def rename(v):
                sub = names.get(v.magnification_sub_mode)
                if not sub:
                    return v
                label = re.sub(r"^%s\b" % re.escape(v.magnification_sub_mode), sub, v.label)
                return st.MagnificationData(v.nominal, v.calibrated, v.rotation, label, sub, v.objective_lens_mode)
            value = [rename(v) for v in value] if isinstance(value, list) else rename(value)
    if obj == "Optics.CameraLength" and method in ("AvailableValues_GET", "Value_GET", "Increase"):
        table = (p.get("camera_length") or {}).get("table")
        if table:
            value = [_measured_cl(table, v) for v in value] if isinstance(value, list) else _measured_cl(table, value)
    return value


def _nearest(table, olm, nominal):
    rows = [r for r in table if str(r[1]) == str(olm)] or table
    return min(rows, key=lambda r: abs(math.log(float(r[2]) / max(float(nominal), 1e-12))))


def _measured_mag(table, v):
    """The twin's magnification step as the Talos reports it: label, sub-mode, nominal, calibrated, rotation."""
    from autoscript_tem_microscope_client import structures as st
    label, olm, nom, cal, rot = _nearest(table, v.objective_lens_mode, v.nominal)[:5]
    sub = str(label).split()[0]
    return st.MagnificationData(float(nom), float(cal), float(rot), str(label), None if sub == "LM" else sub, str(olm))


def _measured_cl(table, v):
    from autoscript_tem_microscope_client import structures as st
    label, olm, nom, cal, rot = _nearest(table, v.objective_lens_mode or "HM", v.nominal)[:5]
    f = lambda x: float("nan") if x is None else float(x)        # the Talos gives nan for the LAD lengths
    return st.CameraLengthData(float(nom), f(cal), f(rot), str(label), str(olm))


def camera_request_size(camera, size):
    """The frame size the server returns for a requested size (the Talos FluCam gives 512 px for 256)."""
    lo = _cam(camera).get("min_frame_px") if active() else None
    return max(int(size or 0), int(lo)) if lo and int(size or 0) else size


def summary():
    """What the server profile changes (for the twin's start-up log and configuration 'twin.instrument')."""
    p = profile()
    if not p:
        return "full twin server (no autoscript.server in the instrument profile)"
    out = []
    if condenser_lenses() < 3:
        out.append("%d condenser lenses (no beam_diameter / illumination_mode)" % condenser_lenses())
    if not has_license("jpd"):
        out.append("no JPD license (no optics.alignments, beam / aperture centering)")
    if p.get("convergence_angle_tem") is False:
        out.append("convergence_angle only in STEM")
    if _ap().get("fixed"):
        out.append("fixed apertures %s" % "/".join(_ap()["fixed"]))
    if p.get("holder"):
        out.append("holder %s" % p["holder"])
    return "; ".join(out) + (" (measured %s)" % p["measured"] if p.get("measured") else "")
