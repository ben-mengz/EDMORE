"""Auto functions: the SmartSEM commands, run and waited for."""
from sem_twin.workbench import function, Param


def _run(ctx, cmd):
    wd0, sx0, sy0 = ctx.get("AP_WD"), ctx.get("AP_STIG_X"), ctx.get("AP_STIG_Y")
    ctx.execute(cmd)
    ctx.sleep(0.3)
    ctx.wait("DP_AUTO_FN_STATUS", "Busy", timeout=600)
    r = {"command": cmd, "WD (mm)": "%.4f -> %.4f" % (wd0 * 1e3, ctx.get("AP_WD") * 1e3),
         "stig X": "%.2f -> %.2f" % (sx0, ctx.get("AP_STIG_X")), "stig Y": "%.2f -> %.2f" % (sy0, ctx.get("AP_STIG_Y"))}
    if ctx.is_twin:
        t = ctx.truth()
        r["twin: residual defocus (um)"] = round(t["defocus_m"] * 1e6, 3)
        r["twin: residual astigmatism (%)"] = [round(v, 2) for v in t["residual_stig"]]
    return r


@function("Auto functions", "Auto focus", coarse=Param(False, help="CMD_AUTO_FOCUS_COARSE (larger range)"))
def auto_focus(ctx, coarse=False):
    return _run(ctx, "CMD_AUTO_FOCUS_COARSE" if coarse else "CMD_AUTO_FOCUS_FINE")


@function("Auto functions", "Auto stigmation")
def auto_stig(ctx):
    return _run(ctx, "CMD_AUTO_STIG")


@function("Auto functions", "Auto focus + stigmation")
def focus_stig(ctx):
    return _run(ctx, "CMD_FOCUS_STIG")


@function("Auto functions", "Auto brightness / contrast")
def auto_bc(ctx):
    from sem_twin.autoalign import AutoAligner
    return dict(AutoAligner(ctx.m, log=ctx.log, stop=lambda: ctx.stopped).step_bc(True))
