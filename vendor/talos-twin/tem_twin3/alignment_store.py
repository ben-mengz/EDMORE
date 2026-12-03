"""
Saved alignments: read every alignment setting of the column through AutoScript, store it as a JSON file and write
it back later, so a column that was aligned once does not have to be aligned again (like the microscope's alignment
files).

    from tem_twin3.alignment_store import read_alignment, write_alignment, save, load
    save(microscope, "talos-200kV")          # ~/tem_twin_data/alignments/talos-200kV.json
    load(microscope, "talos-200kV")          # writes the values back

What is stored (AutoScript units): gun tilt, gun shift, beam shift, beam tilt, image/diffraction shift; condenser,
objective and diffraction stigmators; beam-tilt pivot points X and Y; C2, objective and SA aperture size, insertion
and position; optionally the stage height Z (eucentric height of the loaded specimen).

On the twin, a saved alignment matches the misalignment it was made for (the twin's seed is stored with it); after
"New misalignment" the old file no longer fits and loading it says so.
"""

import json
import math
import time
from pathlib import Path

ALIGN_DIR = Path.home() / "tem_twin_data" / "alignments"
STARTUP = ALIGN_DIR / "_startup.txt"

DEFLECTORS = ["gun_tilt", "gun_shift", "beam_shift", "beam_tilt", "image_shift"]
STIGMATORS = ["condenser_stigmator", "objective_stigmator", "diffraction_stigmator"]
PIVOTS = ["BeamTiltPivotPointX", "BeamTiltPivotPointY"]
APERTURES = {"C2": "C2", "Objective": "objective", "SA": "SA"}

# groups that can be loaded separately: group -> keys
GROUPS = {
    "gun": ["deflectors.gun_tilt", "deflectors.gun_shift"],
    "beam": ["deflectors.beam_shift", "apertures.C2"],
    "condenser stigmator": ["stigmators.condenser_stigmator"],
    "pivot points": ["pivots.BeamTiltPivotPointX", "pivots.BeamTiltPivotPointY"],
    "rotation centre / coma-free": ["deflectors.beam_tilt"],
    "diffraction centring": ["deflectors.image_shift", "stigmators.diffraction_stigmator"],
    "objective stigmator": ["stigmators.objective_stigmator"],
    "objective aperture": ["apertures.Objective"],
    "SA aperture": ["apertures.SA"],
    "stage Z": ["stage.z"],
}


def _pt(p):
    return [float(p.x), float(p.y)]


def _param(axis, comp):
    from autoscript_tem_microscope_client.structures import OpticsAlignmentParameter
    return OpticsAlignmentParameter(axis, comp)


def _is_twin(m):
    try:
        return json.loads(m.service.autoscript.server.configuration.get_value("twin.metrics"))
    except Exception:
        return None


def _in_mode(o, stig, fn):
    """The AutoScript TEM server gives the diffraction stigmator only in diffraction mode: switch there briefly."""
    if stig != "diffraction_stigmator":
        return fn()
    try:
        return fn()
    except Exception:
        mode = o.projector_mode
        o.projector_mode = "Diffraction"
        try:
            return fn()
        finally:
            o.projector_mode = mode


def read_alignment(m, include_z=True):
    """Current alignment of the column as a JSON-serialisable dict."""
    o = m.optics
    d = {"deflectors": {}, "stigmators": {}, "pivots": {}, "apertures": {}}
    for k in DEFLECTORS:
        d["deflectors"][k] = _pt(getattr(o.deflectors, k))
    for k in STIGMATORS:
        try:
            d["stigmators"][k] = _pt(_in_mode(o, k, lambda: getattr(o.stigmators, k)))
        except Exception:
            pass
    for k in PIVOTS:
        try:
            d["pivots"][k] = [float(o.alignments.read_parameter(_param(k, c)).value_double) for c in ("X", "Y")]
        except Exception:
            pass
    for name, attr in APERTURES.items():
        a = getattr(o.aperture_mechanisms, attr)
        d["apertures"][name] = {"inserted": str(a.insertion_state) == "Inserted", "aperture": a.aperture.name,
                                "position": _pt(a.position)}
    if include_z:
        d["stage"] = {"z": float(m.specimen.stage.position.z)}
    meta = {"saved": time.strftime("%Y-%m-%d %H:%M:%S"), "high_tension_V": float(m.source.acceleration_voltage.value)}
    truth = _is_twin(m)
    if truth is not None:
        meta["twin_seed"] = truth.get("seed")
    d["meta"] = meta
    return d


def _selected(key, groups):
    if not groups:
        return True
    return any(key in GROUPS.get(g, []) for g in groups)


def write_alignment(m, d, groups=None, log=print):
    """Write a stored alignment back to the column (all groups, or only the named ones in GROUPS)."""
    from autoscript_tem_microscope_client.structures import Point, StagePosition, Variant
    o = m.optics
    done = []
    for k, v in d.get("deflectors", {}).items():
        if _selected("deflectors." + k, groups):
            setattr(o.deflectors, k, Point(*v)); done.append(k)
    for k, v in d.get("stigmators", {}).items():
        if _selected("stigmators." + k, groups):
            _in_mode(o, k, lambda: setattr(o.stigmators, k, Point(*v))); done.append(k)
    for k, v in d.get("pivots", {}).items():
        if _selected("pivots." + k, groups):
            for c, val in zip(("X", "Y"), v):
                o.alignments.write_parameter(_param(k, c), Variant(value_double=float(val)))
            done.append(k)
    for name, a in d.get("apertures", {}).items():
        if not _selected("apertures." + name, groups):
            continue
        mech = getattr(o.aperture_mechanisms, APERTURES[name])
        for ap in mech.apertures:
            if ap.name == a["aperture"]:
                mech.aperture = ap
        (mech.insert if a["inserted"] else mech.retract)()
        mech.position = Point(*a["position"])
        done.append(name + " aperture")
    if "stage" in d and _selected("stage.z", groups):
        m.specimen.stage.absolute_move(StagePosition(z=d["stage"]["z"]))
        done.append("stage Z")
    log("loaded: " + ", ".join(done))
    return done


def check_fits(m, d):
    """Warning text if the file does not belong to this column state (twin seed or high tension), else ''."""
    msgs = []
    meta = d.get("meta", {})
    truth = _is_twin(m)
    if truth is not None and meta.get("twin_seed") is not None and truth.get("seed") != meta["twin_seed"]:
        msgs.append("saved for twin misalignment %s, the twin now has %s (after 'New misalignment' the old alignment "
                    "does not fit; align again and save)" % (meta["twin_seed"], truth.get("seed")))
    try:
        ht = float(m.source.acceleration_voltage.value)
        if meta.get("high_tension_V") and abs(ht - meta["high_tension_V"]) > 1e3:
            msgs.append("saved at %.0f kV, column is at %.0f kV" % (meta["high_tension_V"] / 1e3, ht / 1e3))
    except Exception:
        pass
    return "; ".join(msgs)


# ----------------------------------------------------------------------------- files
def _path(name):
    safe = "".join(c if c.isalnum() or c in "-_ ." else "_" for c in name).strip() or "alignment"
    return ALIGN_DIR / (safe + ".json")


def save(m, name, note="", include_z=True, results=None):
    ALIGN_DIR.mkdir(parents=True, exist_ok=True)
    d = read_alignment(m, include_z)
    d["meta"]["name"] = name
    d["meta"]["note"] = note
    if results:
        d["meta"]["results"] = results
    p = _path(name)
    p.write_text(json.dumps(d, indent=2))
    return str(p), d


def load(m, name, groups=None, log=print, force=False):
    d = json.loads(_path(name).read_text()) if not str(name).endswith(".json") else json.loads(Path(name).read_text())
    warn = check_fits(m, d)
    if warn and not force:
        raise RuntimeError("Not loaded: " + warn + ". Use force to load anyway.")
    if warn:
        log("warning: " + warn)
    return write_alignment(m, d, groups, log), warn


def list_saved():
    ALIGN_DIR.mkdir(parents=True, exist_ok=True)
    out = []
    startup = get_startup()
    for p in sorted(ALIGN_DIR.glob("*.json"), key=lambda q: -q.stat().st_mtime):
        try:
            meta = json.loads(p.read_text()).get("meta", {})
        except Exception:
            meta = {}
        out.append({"name": p.stem, "file": str(p), "saved": meta.get("saved"), "note": meta.get("note", ""),
                    "twin_seed": meta.get("twin_seed"), "kV": round(meta.get("high_tension_V", 0) / 1e3),
                    "startup": p.stem == startup})
    return out


def delete(name):
    p = _path(name)
    if p.exists():
        p.unlink()
    if get_startup() == name:
        set_startup(None)


def get_startup():
    try:
        return STARTUP.read_text().strip() or None
    except OSError:
        return None


def set_startup(name):
    ALIGN_DIR.mkdir(parents=True, exist_ok=True)
    STARTUP.write_text(name or "")
