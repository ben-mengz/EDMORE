"""
AutoScript auto functions (the microscope's own routines, called through AutoScript).

The hackathon app keeps only the autofocus (Meng 2026-12-04): eucentric height, auto-stigmator and the centring
functions are alignment routines and are not offered here.
"""
from autoscript_tem_microscope_client.structures import RunBeamTiltAutoFocusSettings

from tem_twin3 import autoscript_compat as compat
from tem_twin3.workbench import function, Param


def _result(ctx, r, how=None):
    out = {"defocus (nm)": round(float(compat.get_defocus(ctx.m)) * 1e9, 2),
           "stage z (µm)": round(ctx.m.specimen.stage.position.z * 1e6, 4)}
    for k in ("quality", "message", "astigmatism", "is_reliable", "defocus"):
        if hasattr(r, k):
            v = getattr(r, k)
            out["result " + k] = v if isinstance(v, (bool, int, float, str)) or v is None else str(v)
    if how:
        out["ran"] = how
    return out


@function("Auto functions", "Beam-tilt autofocus",
          target_nm=Param(0.0, -5000, 5000, unit="nm", help="iterate to this defocus"))
def autofocus(ctx, target_nm=0.0):
    """AutoScript beam-tilt autofocus: image shift under +/- beam tilt is proportional to defocus."""
    s = RunBeamTiltAutoFocusSettings(camera_detector=ctx.camera, iterate_to_defocus=target_nm * 1e-9)
    return _result(ctx, ctx.m.auto_functions.run_beam_tilt_auto_focus(s))
