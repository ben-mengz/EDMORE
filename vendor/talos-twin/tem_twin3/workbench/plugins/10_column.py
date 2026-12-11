"""
Column: specimen holder, high tension, beam blanker, column valves, viewing screen.
Every function uses AutoScript TEM calls only (ctx.m = TemMicroscopeClient), so it runs on the twin and on a
microscope with an AutoScript server.
"""
import math

from tem_twin3 import autoscript_compat as compat
from tem_twin3.workbench import function, Param


@function("Column", "Microscope status")
def status(ctx):
    """Read the main column settings (no changes)."""
    m, o = ctx.m, ctx.m.optics
    p = m.specimen.stage.position
    return {
        "high tension (kV)": float(m.source.acceleration_voltage.value) / 1e3,
        "column valves": str(m.vacuum.column_valves.state),
        "beam blanked": bool(o.is_beam_blanked),
        "projector mode": str(o.projector_mode),
        **({"camera length": o.camera_length.value.label} if "diff" in str(o.projector_mode).lower()
           else {"magnification": o.magnification.value.label}),     # diffraction: the projector sets a camera length
        "spot size": int(o.spot_size_index),
        "intensity (C2)": round(float(o.intensity), 4),
        "beam diameter (µm)": compat.beam_diameter_um(m),           # None on two-condenser columns (Talos)
        "defocus (nm)": round(float(o.defocus) * 1e9, 1),
        "stage x, y, z (µm)": [round(p.x * 1e6, 3), round(p.y * 1e6, 3), round(p.z * 1e6, 3)],
        "stage alpha (deg)": round(math.degrees(p.a or 0), 2),
        "screen current (nA)": round(float(m.detectors.screen.measure_current()) * 1e9, 4),
    }


@function("Column", "Specimen holder",
          inserted=Param(True, help="insert (true) or remove (false) the holder"))
def specimen_holder(ctx, inserted=True):
    """Insert or remove the specimen holder. On the twin it goes through the airlock (pre-pump, then the column
    pumps down: wait for the vacuum before opening the valves); otherwise AutoScript's simulator call. On a real
    microscope the holder is loaded by hand."""
    if ctx.is_twin:
        ctx.twin("holder=" + ("in" if inserted else "out"))
        return vacuum_status(ctx)
    ctx.m.service.simulator.set_specimen_holder("SingleTilt" if inserted else "None")
    return {"holder": "inserted" if inserted else "removed"}


def _ht_choices():
    """The instrument's high tensions (instruments/*.yaml: high_tension_kv); Talos 120 / 200 kV without a profile."""
    try:
        from tem_twin3 import instrument
        return [int(v) for v in instrument.current()["high_tension_kv"]]
    except Exception:
        return [120, 200]


@function("Column", "High tension", danger=True,
          kv=Param(max(_ht_choices()), choices=[0] + _ht_choices(), unit="kV", help="0 switches the high tension off"))
def high_tension(ctx, kv=200):
    """Set the acceleration voltage: one of the instrument's high tensions (electron wavelength, interaction
    constant and focal spread follow)."""
    ctx.m.source.acceleration_voltage.value = float(kv) * 1e3
    return {"high tension (kV)": float(ctx.m.source.acceleration_voltage.value) / 1e3}


@function("Column", "Beam on / off (blanker)",
          beam_on=Param(True, help="unblank (true) or blank (false) the beam"))
def beam_blanker(ctx, beam_on=True):
    """Blank or unblank the electron beam."""
    (ctx.m.optics.unblank if beam_on else ctx.m.optics.blank)()
    return {"beam blanked": bool(ctx.m.optics.is_beam_blanked)}


@function("Column", "Column valves", open_valves=Param(True, label="open"))
def column_valves(ctx, open_valves=True):
    """Open or close the column valves (between gun and column)."""
    v = ctx.m.vacuum.column_valves
    (v.open if open_valves else v.close)()
    return {"column valves": str(v.state)}


@function("Column", "Viewing screen", inserted=Param(False, help="insert the fluorescent screen (camera blocked)"))
def viewing_screen(ctx, inserted=False):
    """Insert or lift the fluorescent viewing screen. While it is in, the camera sees nothing."""
    s = ctx.m.detectors.screen
    (s.insert if inserted else s.retract)()
    return {"screen": str(s.position)}


@function("Column", "Vacuum")
def vacuum_status(ctx):
    """Vacuum state (Ready / Busy) and the column-valve state. On the twin also the gauge pressures, the specimen
    airlock and the holder. The column valves can only be opened while the vacuum is Ready."""
    m = ctx.m
    out = {"vacuum": str(m.vacuum.state), "column valves": str(m.vacuum.column_valves.state)}
    if ctx.is_twin:
        v = ctx.twin("vacuum")
        out.update({"gun (Pa)": "%.1e" % v["gun_Pa"], "column (Pa)": "%.1e" % v["column_Pa"],
                    "projection (Pa)": "%.1e" % v["projection_Pa"], "column ready below (Pa)": "%.0e" % v["ready_below_Pa"],
                    "holder": v["holder"]})
    return out


@function("Column", "Prepare column", timeout_s=Param(120.0, 10, 1200, unit="s", help="maximum wait for the vacuum"),
          insert_holder=Param(True, help="twin: insert the specimen holder first"), beam_on=Param(True))
def prepare_column(ctx, timeout_s=120.0, insert_holder=True, beam_on=True):
    """Start-up sequence: (twin) insert the specimen holder, wait until the vacuum is Ready, open the column valves,
    switch the beam on. The valves are never opened without vacuum."""
    import time
    m = ctx.m
    if insert_holder and ctx.is_twin:
        ctx.twin("holder=in")
        ctx.log("holder: airlock pre-pump, then insertion")
    t0 = time.time()
    while True:
        ctx.check()
        state = str(m.vacuum.state)
        holder = ctx.twin("vacuum")["holder"] if ctx.is_twin else "in"
        if state == "Ready" and holder == "in":
            break
        if time.time() - t0 > timeout_s:
            raise RuntimeError("vacuum not ready after %.0f s (state %s)" % (timeout_s, state))
        if ctx.is_twin:
            v = ctx.twin("vacuum")
            ctx.progress(min(0.95, (time.time() - t0) / 40), "holder %s, column %.1e Pa" % (v["holder"], v["column_Pa"]))
        ctx.sleep(1.0)
    ctx.log("vacuum Ready after %.0f s" % (time.time() - t0))
    m.vacuum.column_valves.open()
    if beam_on:
        m.optics.unblank()
    return vacuum_status(ctx)
