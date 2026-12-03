"""
AutoScript auto functions (the microscope's own routines, called through AutoScript).

run_rotation_center_alignment, run_beam_centering and run_aperture_centering are undocumented in the 1.17 client and
may be missing on a microscope's server: if the server refuses one, the matching AutoAligner step (documented calls
only) runs instead and the result says so.
"""
from autoscript_tem_microscope_client.enumerations import ApertureMechanismType, FocusMethod
from autoscript_tem_microscope_client.structures import (RunApertureCenteringSettings, RunBeamTiltAutoFocusSettings,
                                                         RunObjectiveAutoStigmatorSettings)

from tem_twin3 import autoscript_compat as compat
from tem_twin3.workbench import function, Param


def _result(ctx, r, how=None):
    out = {"defocus (nm)": round(float(compat.get_defocus(ctx.m)) * 1e9, 2),
           "stage z (µm)": round(ctx.m.specimen.stage.position.z * 1e6, 4)}
    for k in ("quality", "message", "astigmatism", "is_reliable", "defocus"):
        if hasattr(r, k):
            v = getattr(r, k)
            out["result " + k] = v if isinstance(v, (bool, int, float, str)) or v is None else str(v)
    if isinstance(r, dict):                     # an AutoAligner fallback: {step: (status, text)}
        out.update({"step " + k: "%s: %s" % v for k, v in r.items()})
    if how:
        out["ran"] = how
    return out


def _fallback(ctx, step):
    from tem_twin3.autoalign import AutoAligner
    return lambda: AutoAligner(ctx.m, camera=ctx.camera).run(fix=True, steps=[step])


@function("Auto functions", "Beam-tilt autofocus",
          target_nm=Param(0.0, -5000, 5000, unit="nm", help="iterate to this defocus"))
def autofocus(ctx, target_nm=0.0):
    """AutoScript beam-tilt autofocus: image shift under +/- beam tilt is proportional to defocus."""
    s = RunBeamTiltAutoFocusSettings(camera_detector=ctx.camera, iterate_to_defocus=target_nm * 1e-9)
    return _result(ctx, ctx.m.auto_functions.run_beam_tilt_auto_focus(s))


@function("Auto functions", "Eucentric height (stage Z)")
def eucentric_height(ctx):
    """Objective at eucentric focus, then beam-tilt autofocus with the stage Z as the focus actuator."""
    compat.set_focus(ctx.m, 0.0)
    s = RunBeamTiltAutoFocusSettings(camera_detector=ctx.camera, focus_method=FocusMethod.STAGE_Z, maximum_iterations=6)
    return _result(ctx, ctx.m.auto_functions.run_beam_tilt_auto_focus(s))


@function("Auto functions", "Objective auto-stigmator")
def auto_stigmator(ctx):
    """AutoScript objective stigmator (needs amorphous material in view at high magnification)."""
    s = RunObjectiveAutoStigmatorSettings(camera_detector=ctx.camera)
    return _result(ctx, ctx.m.auto_functions.run_objective_auto_stigmator(s))


@function("Auto functions", "Rotation centre (AutoScript)")
def rotation_center(ctx):
    """AutoScript rotation-centre alignment (beam tilt onto the current-centre axis)."""
    r, how = compat.run_auto_function(lambda: ctx.m.auto_functions.run_rotation_center_alignment(),
                                      _fallback(ctx, "rot"), "run_rotation_center_alignment")
    return _result(ctx, r, how)


@function("Auto functions", "C2 aperture centring (AutoScript)")
def c2_centering(ctx):
    """AutoScript C2 aperture centring."""
    ctx.m.optics.aperture_mechanisms.C2.insert()
    s = RunApertureCenteringSettings(aperture_mechanism_type=ApertureMechanismType.C2)
    r, how = compat.run_auto_function(lambda: ctx.m.auto_functions.run_aperture_centering(s),
                                      _fallback(ctx, "beam"), "run_aperture_centering")
    return _result(ctx, r, how)


@function("Auto functions", "Beam centring (AutoScript)")
def beam_centering(ctx):
    """AutoScript beam centring."""
    r, how = compat.run_auto_function(lambda: ctx.m.auto_functions.run_beam_centering(),
                                      _fallback(ctx, "beam"), "run_beam_centering")
    return _result(ctx, r, how)
