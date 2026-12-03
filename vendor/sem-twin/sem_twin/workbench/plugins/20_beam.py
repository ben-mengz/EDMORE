"""Beam: EHT, aperture, probe current."""
from sem_twin.workbench import function, Param


@function("Beam", "Set EHT", kv=Param(5.0, 0.02, 30, unit="kV"))
def set_eht(ctx, kv=5.0, wait=True):
    """AP_MANUALKV in volts. With the beam on, the EHT follows."""
    ctx.set("AP_MANUALKV", kv * 1000)
    if wait:
        ctx.sleep(0.5)
    return {"AP_MANUALKV (kV)": ctx.get("AP_MANUALKV") / 1e3, "AP_ACTUALKV (kV)": ctx.get("AP_ACTUALKV") / 1e3}


@function("Beam", "Choose aperture", index=Param(4, 0, 6, help="DP_APERTURE index; GeminiSEM 500: 7.5, 10, 15, 20, 30, 60, 120 um"))
def set_aperture(ctx, index=4):
    ctx.set("DP_APERTURE", index)
    lo, hi = ctx.m.GetLimits("AP_IPROBE")[1:]
    return {"aperture (um)": ctx.get("AP_APERTURESIZE") * 1e6, "probe current (pA)": ctx.get("AP_IPROBE") * 1e12,
            "current range (pA)": "%.1f - %.1f" % (lo * 1e12, hi * 1e12)}


@function("Beam", "Set probe current", pA=Param(100.0, 3, 20000, unit="pA"), high_current=Param(False))
def set_current(ctx, pA=100.0, high_current=False):
    """AP_IPROBE in amperes. The aperture limits the current: read it back."""
    ctx.set("DP_HIGH_CURRENT", 1 if high_current else 0)
    ctx.m.Set("AP_IPROBE", pA * 1e-12)
    got = ctx.get("AP_IPROBE") * 1e12
    if abs(got - pA) > 0.01 * pA:
        ctx.log("limited by the aperture: %.1f pA (choose a larger aperture or high current)" % got)
    return {"requested (pA)": pA, "probe current (pA)": got, "aperture (um)": ctx.get("AP_APERTURESIZE") * 1e6}


@function("Beam", "Current range of every aperture")
def current_table(ctx):
    """Go through the apertures and read the probe-current limits (GetLimits). Restores the aperture."""
    ap0 = int(ctx.get("DP_APERTURE"))
    rows = []
    try:
        for i in range(16):
            if ctx.m.Set("DP_APERTURE", i)[0] != 0:
                break
            lo, hi = ctx.m.GetLimits("AP_IPROBE")[1:]
            rows.append({"index": i, "aperture (um)": ctx.get("AP_APERTURESIZE") * 1e6,
                         "min (pA)": lo * 1e12, "max (pA)": hi * 1e12})
    finally:
        ctx.set("DP_APERTURE", ap0)
    return rows
