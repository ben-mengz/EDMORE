"""Column: state, vacuum, EHT, blanking."""
from sem_twin.workbench import function, Param

STATUS_KEYS = ["DP_RUNUPSTATE", "AP_MANUALKV", "AP_ACTUALKV", "DP_VACUUM", "DP_VAC_MODE", "AP_CHAMBER_PRESSURE",
               "AP_IPROBE", "DP_APERTURE", "AP_APERTURESIZE", "DP_HIGH_CURRENT", "AP_MAG", "AP_WD", "AP_PIXEL_SIZE",
               "AP_STIG_X", "AP_STIG_Y", "AP_APERTURE_ALIGN_X", "AP_APERTURE_ALIGN_Y", "DP_DETECTOR_TYPE",
               "AP_BRIGHTNESS", "AP_CONTRAST", "DP_SCANRATE", "DP_IMAGE_STORE", "DP_FROZEN", "DP_BEAM_BLANKING",
               "DP_STAGE_IS", "DP_AUTO_FN_STATUS"]


@function("Column", "Microscope status")
def status(ctx):
    """Read the main parameters with Get (a code other than 0 means the name is not known to this SmartSEM)."""
    rows = []
    for k in STATUS_KEYS:
        code, v = ctx.m.Get(k, 0)
        rows.append({"parameter": k, "value": v if code == 0 else "-", "code": code})
    x, y, z, t, r, m = ctx.stage()
    rows.append({"parameter": "GetStagePosition", "value": "x %.4f y %.4f z %.4f mm, t %.1f r %.1f deg"
                 % (x * 1e3, y * 1e3, z * 1e3, t, r), "code": 0})
    return rows


@function("Column", "EHT on")
def eht_on(ctx, wait=True):
    """CMD_BEAM_ON, then wait for DP_RUNUPSTATE = Beam On."""
    if ctx.get("DP_VACUUM") not in ("Vac OK", None):
        raise RuntimeError("Vacuum is %s: EHT needs Vac OK" % ctx.get("DP_VACUUM"))
    ctx.execute("CMD_BEAM_ON")
    if wait:
        ctx.sleep(0.2)
        ctx.wait("DP_RUNUPSTATE", "Running Up", timeout=300)
    return {"DP_RUNUPSTATE": ctx.get("DP_RUNUPSTATE"), "EHT (kV)": ctx.get("AP_ACTUALKV") / 1e3}


@function("Column", "EHT off", danger=True)
def eht_off(ctx):
    ctx.execute("CMD_EHT_OFF")
    return {"DP_RUNUPSTATE": ctx.get("DP_RUNUPSTATE")}


@function("Column", "Beam blanking", blank=Param(True, help="blank (True) or unblank"))
def blank(ctx, blank=True):
    ctx.set("DP_BEAM_BLANKING", 1 if blank else 0)
    return {"DP_BEAM_BLANKING": ctx.get("DP_BEAM_BLANKING")}


@function("Column", "Pump the chamber")
def pump(ctx, wait=True):
    ctx.execute("CMD_PUMP")
    if wait:
        ctx.sleep(0.2)
        ctx.wait("DP_VACUUM", "Pumping", timeout=1800)
    return {"DP_VACUUM": ctx.get("DP_VACUUM"), "pressure (mbar)": ctx.get("AP_CHAMBER_PRESSURE")}


@function("Column", "Vent the chamber", danger=True)
def vent(ctx):
    """Switches EHT off and vents. On the microscope: only with the stage lowered and nothing near the pole piece."""
    ctx.execute("CMD_VENT")
    return {"DP_VACUUM": ctx.get("DP_VACUUM")}
