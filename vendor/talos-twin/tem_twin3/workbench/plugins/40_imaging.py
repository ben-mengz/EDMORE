"""
Imaging and diffraction: projector mode, magnification, objective focus, image/diffraction shift,
objective and diffraction stigmators, beam stop, camera length.
"""
import math

from autoscript_tem_microscope_client.structures import Point

from tem_twin3.workbench import function, Param


def _mags(ctx):
    return [v.label for v in ctx.m.optics.magnification.available_values]


def _mag(v):
    return {"magnification": v.label, "nominal": float(v.nominal), "range": v.magnification_sub_mode,
            "objective lens mode": v.objective_lens_mode}


@function("Imaging", "Projector mode", mode=Param("Imaging", choices=["Imaging", "Diffraction"]))
def projector_mode(ctx, mode="Imaging"):
    """Switch between imaging (image plane on the camera) and diffraction (back focal plane on the camera)."""
    ctx.m.optics.projector_mode = mode
    return {"projector mode": str(ctx.m.optics.projector_mode)}


@function("Imaging", "Magnification", label=Param("20 kx", choices=_mags, help="Talos ranges LM, Mi, SA, Mh"))
def magnification(ctx, label="20 kx"):
    """Select a magnification step from the microscope's table."""
    o = ctx.m.optics
    vals = list(o.magnification.available_values)
    pick = [v for v in vals if v.label == label]
    if not pick:                                        # older labels such as "20 kx": nearest nominal value
        import math, re
        m = re.match(r"\s*(?:[A-Za-z]+\s+)?([\d.]+)\s*(k|M)?x", label.replace(" x", "x"))
        if m:
            nom = float(m.group(1)) * {"k": 1e3, "M": 1e6}.get(m.group(2) or "", 1.0)
            pick = [min(vals, key=lambda v: abs(math.log(v.nominal / nom)))]
    if not pick:
        raise ValueError("%s is not available; choose from %s" % (label, [v.label for v in vals]))
    o.magnification.value = pick[0]
    return _mag(o.magnification.value)


@function("Imaging", "Magnification by value", nominal=Param(20000.0, 25, 2e6, help="nearest step is used"))
def magnification_nominal(ctx, nominal=20000.0):
    """Go to the magnification step closest to a nominal value (logarithmic distance)."""
    o = ctx.m.optics
    vals = list(o.magnification.available_values)
    o.magnification.value = min(vals, key=lambda v: abs(math.log(v.nominal / max(nominal, 1))))
    return _mag(o.magnification.value)


@function("Imaging", "Magnification step", clicks=Param(1, -20, 20, step=1, help="+ up, - down (knob clicks)"))
def magnification_step(ctx, clicks=1):
    """Turn the magnification knob by a number of clicks."""
    ctx.m.optics.magnification.increase(int(clicks))
    return _mag(ctx.m.optics.magnification.value)


@function("Imaging", "Defocus",
          defocus_nm=Param(0.0, -50000, 50000, step=10, unit="nm", help="negative = underfocus"),
          relative=Param(False))
def defocus(ctx, defocus_nm=0.0, relative=False):
    """Set (or change) the objective defocus relative to the defocus-zero reference."""
    o = ctx.m.optics
    o.defocus = (o.defocus if relative else 0.0) + defocus_nm * 1e-9
    return {"defocus (nm)": round(float(o.defocus) * 1e9, 2)}


@function("Imaging", "Eucentric focus")
def eucentric_focus(ctx):
    """Set the objective lens to its eucentric-focus excitation (focus = 0)."""
    ctx.m.optics.focus = 0.0
    return {"focus": float(ctx.m.optics.focus), "defocus (nm)": round(float(ctx.m.optics.defocus) * 1e9, 2)}


@function("Imaging", "Reset defocus")
def reset_defocus(ctx):
    """Define the current objective focus as defocus 0 (like the Reset defocus button)."""
    ctx.m.optics.reset_defocus()
    return {"defocus (nm)": round(float(ctx.m.optics.defocus) * 1e9, 2)}


@function("Imaging", "Image shift", x=Param(0.0, unit="nm"), y=Param(0.0, unit="nm"), relative=Param(True))
def image_shift(ctx, x=0.0, y=0.0, relative=True):
    """Image shift below the specimen (in diffraction mode it moves the pattern: diffraction shift)."""
    d = ctx.m.optics.deflectors
    p = d.image_shift
    d.image_shift = Point(p.x + x * 1e-9, p.y + y * 1e-9) if relative else Point(x * 1e-9, y * 1e-9)
    p = d.image_shift
    return {"x (nm)": round(p.x * 1e9, 3), "y (nm)": round(p.y * 1e9, 3)}


@function("Imaging", "Objective stigmator", x=Param(0.0, step=0.005), y=Param(0.0, step=0.005), relative=Param(True))
def objective_stigmator(ctx, x=0.0, y=0.0, relative=True):
    """Objective stigmator (logical units; on the twin 0.01 = 1 nm two-fold astigmatism)."""
    s = ctx.m.optics.stigmators
    p = s.objective_stigmator
    s.objective_stigmator = Point(p.x + x, p.y + y) if relative else Point(x, y)
    p = s.objective_stigmator
    return {"x": round(p.x, 5), "y": round(p.y, 5)}


@function("Diffraction", "Diffraction stigmator", x=Param(0.0, step=0.005), y=Param(0.0, step=0.005), relative=Param(True))
def diffraction_stigmator(ctx, x=0.0, y=0.0, relative=True):
    """Diffraction stigmator: makes the pattern round in HM diffraction; corrects the image in LM (Talos)."""
    s = ctx.m.optics.stigmators
    p = s.diffraction_stigmator
    s.diffraction_stigmator = Point(p.x + x, p.y + y) if relative else Point(x, y)
    p = s.diffraction_stigmator
    return {"x": round(p.x, 5), "y": round(p.y, 5)}


@function("Diffraction", "Beam stop", inserted=Param(True))
def beam_stop(ctx, inserted=True):
    """Insert the beam stop (protects the camera from the central beam in diffraction) or retract it."""
    b = ctx.m.optics.beam_stopper
    (b.insert if inserted else b.retract)()
    return {"beam stop": str(b.insertion_state)}


@function("Diffraction", "Camera length")
def camera_length(ctx):
    """Current and available camera lengths (the twin has one, 250 mm)."""
    cl = ctx.m.optics.camera_length
    return {"camera length": cl.value.label, "available": [v.label for v in cl.available_values]}
