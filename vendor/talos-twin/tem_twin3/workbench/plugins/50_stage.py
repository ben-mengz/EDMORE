"""
Stage: position read-out, absolute and relative moves, tilt, and a raster search.
"""
import math

from autoscript_tem_microscope_client.structures import StagePosition

from tem_twin3.workbench import function, Param


def _pos(st):
    p = st.position
    return {"x (µm)": round(p.x * 1e6, 4), "y (µm)": round(p.y * 1e6, 4), "z (µm)": round(p.z * 1e6, 4),
            "alpha (deg)": round(math.degrees(p.a or 0), 3), "beta (deg)": round(math.degrees(p.b or 0), 3)}


@function("Stage", "Stage position")
def stage_position(ctx):
    """Read the stage position."""
    return _pos(ctx.m.specimen.stage)


@function("Stage", "Move stage",
          x_um=Param(0.0, unit="µm"), y_um=Param(0.0, unit="µm"), z_um=Param(0.0, unit="µm"),
          relative=Param(True, help="move by (true) or move to (false)"))
def move_stage(ctx, x_um=0.0, y_um=0.0, z_um=0.0, relative=True):
    """Move the stage in x, y (specimen plane) and z (height; eucentric height is where tilting does not move the image)."""
    st = ctx.m.specimen.stage
    p = StagePosition(x=x_um * 1e-6, y=y_um * 1e-6, z=z_um * 1e-6)
    (st.relative_move if relative else st.absolute_move)(p)
    return _pos(st)


@function("Stage", "Tilt stage",
          alpha_deg=Param(0.0, -70, 70, unit="deg"), beta_deg=Param(0.0, -30, 30, unit="deg"),
          relative=Param(False))
def tilt_stage(ctx, alpha_deg=0.0, beta_deg=0.0, relative=False):
    """Tilt the specimen (alpha: holder axis, beta: double-tilt holders)."""
    st = ctx.m.specimen.stage
    p = StagePosition(a=math.radians(alpha_deg), b=math.radians(beta_deg))
    (st.relative_move if relative else st.absolute_move)(p)
    return _pos(st)


@function("Stage", "Raster search",
          step_um=Param(2.0, 0.05, 100, unit="µm"), nx=Param(3, 1, 9), ny=Param(3, 1, 9),
          exposure=Param(0.1, 0.005, 2, unit="s"))
def raster_search(ctx, step_um=2.0, nx=3, ny=3, exposure=0.1):
    """Acquire an nx x ny grid of images around the current position (e.g. to look for particles or holes),
    then return to the start. Mean counts per tile are tabulated."""
    import numpy as np
    st = ctx.m.specimen.stage
    p0 = st.position
    rows = []
    try:
        for j in range(ny):
            for i in range(nx):
                ctx.check()
                dx, dy = (i - (nx - 1) / 2) * step_um, (j - (ny - 1) / 2) * step_um
                st.absolute_move(StagePosition(x=p0.x + dx * 1e-6, y=p0.y + dy * 1e-6))
                a, px = ctx.acquire(exposure=exposure)
                ctx.image(a, "x %+.2f µm, y %+.2f µm" % (dx, dy), pixel_size=px)
                rows.append({"dx (µm)": dx, "dy (µm)": dy, "mean counts": float(a.mean()), "std": float(a.std())})
                ctx.progress((j * nx + i + 1) / (nx * ny))
    finally:
        st.absolute_move(StagePosition(x=p0.x, y=p0.y))
    return rows
