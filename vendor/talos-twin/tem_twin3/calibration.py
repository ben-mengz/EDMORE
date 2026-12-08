"""
The twin calibrated to a real instrument: the numbers in instruments/<name>_calibration.yaml (each with the run it was
measured in) set the twin's beam current and spread, camera field and counts, stage errors, move_to_pixel, image
rotation, image shift and objective-stigmator response. The instrument profile names the file (calibration: ...);
TEM_TWIN_CALIBRATION=off, or a profile without it, gives the twin as it was.

    page_patch()        what the twin page gets with the bridge command "calibrate" (applyCalibration in the page)
    half_field_nm(mag)  the half field of view at the camera of a page magnification step (handlers.MAGS)
    stage               the stage model: backlash on reversal, hidden scale error per move (handlers._stage_move)
    move_to_pixel       Stage / Optics / Any gains and turns (handlers, Specimen.Stage.MoveToPixel)
    stigmator_matrix()  nm of two-fold astigmatism per objective-stigmator unit (2 x 2), or None
    summary()           every value with its source (configuration key "twin.calibration")
"""
import copy
import math
import os
import random
from pathlib import Path

_cal = None
_rng = None
OFF = ("off", "0", "none", "false", "no")


def _file():
    if os.environ.get("TEM_TWIN_CALIBRATION", "").strip().lower() in OFF:
        return None
    from . import instrument
    name = instrument.current().get("calibration")
    if not name:
        return None
    p = Path(str(name)).expanduser()
    if not p.is_absolute():
        p = instrument.INSTRUMENTS_DIR / p
    return p if p.exists() else None


def load():
    """The calibration section ({} = uncalibrated twin), read once per profile."""
    global _cal, _rng
    if _cal is None:
        p, c = _file(), {}
        if p is not None:
            import yaml
            raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
            c = dict(raw.get("calibration") or {})
            c = {k: v for k, v in c.items() if not (isinstance(v, dict) and v.get("enabled") is False)}
            c["file"] = str(p)
        _cal = c
        _rng = random.Random(int((c.get("stage") or {}).get("seed", 20261126)))
    return _cal


def reset():
    global _cal, _rng
    _cal, _rng = None, None
    stage.reset()


def active():
    return bool(load())


def section(name):
    return dict(load().get(name) or {})


def rng():
    load()
    return _rng


# ------------------------------------------------------------------ magnification steps
def _table():
    """The measured magnification table: autoscript.server.magnification.table (the server reports these steps), or
    calibration_table (another instrument's measured steps, used only for the calibration: Titan with the Talos values)."""
    from . import instrument
    mg = ((instrument.current().get("autoscript") or {}).get("server") or {}).get("magnification", {})
    return mg.get("table") or mg.get("calibration_table") or []


def _row(mag):
    """The measured table row (label, olm, nominal, calibrated, rotation) nearest to a page step (its label value)."""
    rows = _table()
    if not rows:
        return None
    return min(rows, key=lambda r: abs(math.log(float(r[2]) / float(mag))))


def half_field_nm(mag):
    """Half the BM-Ceta field at a page step: ceta_field_mm / calibrated magnification / 2 (None: the twin's own)."""
    mm = section("camera").get("ceta_field_mm")
    r = _row(mag) if mm else None
    if not r:
        return None
    calibrated = float(r[3])
    if abs(math.log(float(mag) / float(r[2]))) > 0.02:     # a step the table does not have (another instrument's
        calibrated *= float(mag) / float(r[2])             # table): the nearest row's calibrated / nominal ratio
    return float(mm) * 1e6 / calibrated / 2.0


def rotation_deg(mag):
    """The image rotation of a page step: 180 deg - the table's rotation (with that, a stage map on the twin turns
    like the Talos maps of talos_05: about -94 deg in SA, -90 deg from SA 310 kx)."""
    if not section("optics").get("image_rotation_from_table"):
        return None
    r = _row(mag)
    return 180.0 - math.degrees(float(r[4])) if r and r[4] is not None else None


# ------------------------------------------------------------------ the page
def lens():
    """Condenser constants of the page (LENS) that give the measured screen currents."""
    b, start = section("beam"), section("start")
    if not b:
        return {}
    k = float(b.get("spot_step_factor", 0.55))
    d = float(start.get("c2_aperture_um", 150))
    # twin_peak_correction: the beam current the twin needs for the measured peak on its screen (twin only)
    peak = float(b["peak_current_spot3_pA"]) * float(b.get("twin_peak_correction", 1.0))
    i150 = peak * 1e-3 / k ** 2 / (d / 150.0) ** 2     # nA at spot 1, 150 um C2
    out = {"I150": i150, "spotI": k}
    law, at = b.get("spread_law_pA"), b.get("spread_law_at")
    if law and at:
        # beam larger than the screen: I = Ibeam (R / (alpha Kc2 di))^2, so alpha Kc2 = R sqrt(Ibeam / law)
        mag = _label_mag(at)
        R = half_field_nm(mag) if mag else None
        if R:
            alpha = 1.6e-3 * d / 50.0                         # page LENS.alpha50 scaled to the aperture
            out["Kc2"] = R * math.sqrt(peak / float(law)) / alpha
            out["Kc2"] *= float(b.get("twin_spread_correction", 1.0))
    return out


def _label_mag(label):
    """The page step (label value) of a magnification label such as 'SA 190 kx'."""
    from . import instrument
    rows = [r for r in _table() if str(r[0]) == str(label)]
    if not rows:
        return None
    nominal = float(rows[0][2])
    steps = [m for r in instrument.RANGES for m in instrument.current()["optics"]["magnifications"][r]]
    return min(steps, key=lambda m: abs(math.log(float(m) / nominal))) if steps else None


def page_patch(extra=None):
    c = load()
    if not c:
        return {}
    from . import instrument
    steps = [m for r in instrument.RANGES for m in instrument.current()["optics"]["magnifications"][r]]
    o, b, st, start = section("optics"), section("beam"), section("stage"), section("start")
    p = {"name": Path(c["file"]).stem}
    hf = {str(m): half_field_nm(m) for m in steps if half_field_nm(m)}
    if hf:
        p["half_field_nm"] = hf
    rot = {str(m): rotation_deg(m) for m in steps if rotation_deg(m) is not None}
    if rot:
        p["rotation_deg"] = rot
    if "image_shift_moves_picture" in o:
        p["image_shift_moves_picture"] = bool(o["image_shift_moves_picture"])
        p["image_shift_gain"] = float(o.get("image_shift_gain", 1.0))
        p["image_shift_rotation_deg"] = float(o.get("image_shift_rotation_deg", 0.0))
    if st.get("z_couple"):
        p["z_couple"] = [float(v) for v in st["z_couple"]]
    if b:
        p["lens"] = lens()
        p["xo"] = float(b["crossover_intensity"]) * 100.0
    if start.get("aligned_residual") is not None:
        p["aligned"] = float(start["aligned_residual"])
    if start.get("eucentric_residual") is not None:              # 0: the specimen is sharp at Z = 0 at the start
        p["eucentric"] = float(start["eucentric_residual"])
    m = stigmator_matrix()
    if m is not None and start.get("objective_stigmator"):
        s = [float(v) for v in start["objective_stigmator"]]
        p["stig_start_nm"] = [m[0][0] * s[0] + m[0][1] * s[1], m[1][0] * s[0] + m[1][1] * s[1]]
    p.update(extra or {})
    return p


def stigmator_matrix():
    v = section("optics").get("objective_stigmator_nm_per_unit")
    return [[float(x) for x in row] for row in v] if v else None


def no_licence_calls():
    return [str(x) for x in (section("autoscript").get("no_licence_calls") or [])]


# ------------------------------------------------------------------ the stage
class Stage:
    """x, y moves as the Talos stage made them: an axis that reverses loses 7-17 nm (backlash, in the position read
    back, as talos_04 D read it); the picture moves only a part of the move (scale ~0.84, hidden: the stage reads as
    asked). The hidden part is the page's S.calStage (nm), added to the view origin."""

    def __init__(self):
        self.reset()

    # goniometer tilts: an axis that reverses loses 0.02-0.08 deg (gear backlash); TEM_TWIN_TILT_BACKLASH="lo,hi" in
    # degrees changes it, "0" switches it off
    TILT_BACKLASH_DEG = (0.02, 0.08)

    def reset(self):
        self.last = {"x": 0, "y": 0, "a": 0, "b": 0}

    def tilt(self, axis, delta_deg):
        """Tilt actually made (deg) for an asked alpha ("a") or beta ("b") change: backlash on reversal."""
        import os
        if abs(delta_deg) < 1e-9:
            return delta_deg
        env = os.environ.get("TEM_TWIN_TILT_BACKLASH")
        lo, hi = ([float(v) for v in env.split(",")] + [0.0])[:2] if env else self.TILT_BACKLASH_DEG
        if env and len(env.split(",")) == 1:
            lo = hi = float(env)
        sign = 1 if delta_deg > 0 else -1
        real = delta_deg
        if self.last.get(axis) and sign != self.last[axis] and hi > 0:
            real = delta_deg - sign * min(abs(delta_deg), rng().uniform(lo, hi))
        self.last[axis] = sign
        return real

    def move(self, axis, delta_nm, backlash=True):
        """(read-back delta, hidden delta) in nm for an asked x or y delta. backlash=False: a move that approaches
        from a fixed side (the server's move_to_pixel: talos_04 E01 moved the picture 0.40 of the way, never 0)."""
        st = section("stage")
        if not st or abs(delta_nm) < 1e-9:
            return delta_nm, 0.0
        sign = 1 if delta_nm > 0 else -1
        real = delta_nm
        lo, hi = (st.get("backlash_nm") or [0, 0])[:2]
        if backlash and self.last[axis] and sign != self.last[axis] and hi > 0:
            lost = min(abs(delta_nm), rng().uniform(float(lo), float(hi)))
            real = delta_nm - sign * lost
        self.last[axis] = sign
        scale = float(st.get("scale_mean", 1.0))
        sigma = float(st.get("scale_sigma", 0.0))
        if sigma:
            scale = min(1.2, max(0.3, rng().gauss(scale, sigma)))
        return real, (scale - 1.0) * real


stage = Stage()


def move_to_pixel():
    return section("move_to_pixel")


def summary():
    c = load()
    if not c:
        return {"active": False, "why": "TEM_TWIN_CALIBRATION=off" if os.environ.get("TEM_TWIN_CALIBRATION", "").strip().lower()
                in OFF else "the instrument profile names no calibration file"}
    out = copy.deepcopy(c)
    out["active"] = True
    out["page"] = {k: v for k, v in page_patch().items() if k not in ("half_field_nm", "rotation_deg")}
    return out
