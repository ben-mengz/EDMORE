"""
Instrument profile: which microscope the twin stands for and what it can do.

One YAML file per instrument in twin_3/instruments/ (e.g. talos_f200x.yaml). twin_settings.yaml chooses it
(`instrument: talos_f200x`, a file name or a path; command line: python -m tem_twin3 --instrument talos_l120c).
The twin then offers only the operation modes, high-tension values and detectors listed there: on the twin page
(tabs and buttons hidden), over AutoScript (a call to a missing mode is refused, as on an instrument without that
option) and in the workbench (function groups hidden).

    operation_modes   tem_imaging, tem_diffraction, stem, eds   (what the twin can model)
    high_tension_kv   any values from 20 to 400 kV (the wavelength follows; e.g. [60, 80, 120, 200, 300])
    detectors         cameras, scanning (HAADF, BF, DF2, DF4, BF-S, DF-S), eds (Super-X or none)
    optics            the twin's lens tables: magnification steps per range (LM, Mi, SA, Mh), STEM magnifications,
                      TEM and STEM camera lengths, probe convergence per µm of C2 aperture, gun name
    nexus             the column files (Cs, C5, Cc, energy spread, apertures, camera, stage limits: nexus_params.py)
    column            the same column values written directly in the profile (they override the NeXus file):
                      cs_mm, c5_mm, cc_mm, energy_spread_ev, probe_cs_mm, probe_c5_mm, apertures_um {c2, objective,
                      sa}, camera {pixels, pixel_um}, screen_pixel_um, stage_limits {x_um, y_um, z_um, alpha_deg,
                      beta_deg}
    autoscript.server how the instrument's AutoScript server answers: refused calls, error texts, data shapes
                      (tem_twin3/server_profile.py; measured on the instrument with talos/notebooks 00-03)
    column_geometry   optional mechanical layout (components, axial positions and pole-piece gap)

Everything not given keeps the twin's Talos F200X value, so a profile only needs what differs. Read it with
    microscope.service.autoscript.server.configuration.get_value("twin.instrument")
    python -m tem_twin3.instrument [name]          # prints the profile and what the twin will offer
"""
import copy
import json
import math
import os
from pathlib import Path

INSTRUMENTS_DIR = Path(__file__).resolve().parent.parent / "instruments"
DEFAULT = "talos_f200x"

MODES = {                                    # operation modes the twin can model
    "tem_imaging": "TEM imaging (parallel beam, BM-Ceta / screen)",
    "tem_diffraction": "Selected-area electron diffraction",
    "stem": "STEM (nanoprobe, scanning detectors)",
    "eds": "EDS (Super-X)",
}
KNOWN_MODES = {                              # names an instrument may list that the twin does not model (yet)
    "eels": "EELS / energy filter", "4d_stem": "4D-STEM (pixelated detector)", "lorentz": "Lorentz mode",
    "tomography": "tomography", "cryo": "cryo holder", "holography": "electron holography", "dpc": "DPC",
}
HT_RANGE_KV = (20, 400)                      # high tensions the twin's optics model accepts (wavelength, sigma, dE/E)
SCANNING = ("HAADF", "BF", "DF2", "DF4", "BF-S", "DF-S")

_FULL = {
    "id": "talos_f200x", "name": "Talos F200X", "vendor": "Thermo Fisher Scientific",
    "description": "200 kV X-FEG, S-TWIN objective (Cs 1.2 mm), BM-Ceta, FluCam, HAADF / BF / DF2 / DF4, Super-X EDS",
    "location": "", "high_tension_kv": [120, 200],
    "operation_modes": ["tem_imaging", "tem_diffraction", "stem", "eds"],
    "detectors": {"cameras": ["BM-Ceta", "Flucam"], "scanning": ["HAADF", "BF", "DF2", "DF4", "BF-S", "DF-S"],
                  "eds": "Super-X"},
    "autoscript": {"host": "", "port": 7521},
    "nexus": {},
    "optics": {},                            # filled from TALOS_OPTICS: keys a profile leaves out keep these values
}

# The twin's built-in lens tables (Talos F200X; Talos Basic General Information pp. 69-71, 137-140). A profile's
# optics: section replaces any of them; the twin page and the AutoScript server both use the result.
TALOS_OPTICS = {
    "gun": "X-FEG",
    "magnifications": {                      # TEM imaging steps per range; half field on the camera = 50 mm / mag
        "LM": [25, 34, 46, 62, 84, 115, 155, 210, 280, 380, 520, 700, 940, 1250, 1700, 2300],
        "Mi": [2600, 3400, 4400, 5700, 7300, 9500],
        "SA": [11500, 14500, 20000, 25500, 33000, 43000, 57000, 74000, 97000, 125000, 160000, 205000, 260000,
               330000, 400000],
        "Mh": [520000, 650000, 790000, 1050000, 1300000, 1500000],
    },
    "stem_magnifications": [1000, 1500, 2000, 3000, 4500, 6500, 9100, 13000, 18500, 26000, 38000, 54000, 77000,
                            110000, 160000, 225000, 320000, 450000, 640000, 910000, 1.3e6, 1.8e6, 2.55e6, 3.6e6,
                            5.1e6, 7.2e6, 10.5e6, 14.5e6, 20.5e6],
    "camera_lengths_mm": [27, 34, 44, 55, 70, 98, 125, 160, 205, 260, 330, 420, 520, 660, 820, 1050],
    "tem_camera_lengths_mm": [250],
    "preserve_magnification_order": False,
    "stem_convergence_mrad_per_um": 0.15,   # probe semi-angle per µm of C2 diameter (50/70/150 µm -> 7.5/10.5/22.5)
}
RANGES = ("LM", "Mi", "SA", "Mh")
COLUMN_NUMBERS = ("cs_mm", "c5_mm", "cc_mm", "energy_spread_ev", "probe_cs_mm", "probe_c5_mm", "screen_pixel_um")
STAGE_AXES = {"x_um": ("x", 1e-6), "y_um": ("y", 1e-6), "z_um": ("z", 1e-6), "alpha_deg": ("a", 0.017453292519943295),
              "beta_deg": ("b", 0.017453292519943295)}


def _column(given, warn):
    """The profile's column: section in nexus_params.read() form (SI stage limits); {} when there is none."""
    out = {}
    for k, v in (given or {}).items():
        try:
            if k in COLUMN_NUMBERS:
                out[k] = float(v)
            elif k == "apertures_um":
                ap = {}
                for name, sizes in (v or {}).items():
                    if name not in ("c2", "objective", "sa"):
                        raise ValueError("aperture %r (c2, objective, sa)" % name)
                    ap[name] = sorted(float(x) for x in sizes)
                out[k] = ap
            elif k == "camera":
                out[k] = {kk: (int(vv) if kk == "pixels" else float(vv)) for kk, vv in (v or {}).items()
                          if kk in ("pixels", "pixel_um")}
            elif k == "stage_limits":
                lim = {}
                for ax, rng in (v or {}).items():
                    if ax not in STAGE_AXES:
                        raise ValueError("stage axis %r (%s)" % (ax, ", ".join(STAGE_AXES)))
                    key, f = STAGE_AXES[ax]
                    lo, hi = (float(x) * f for x in rng)
                    lim[key] = [min(lo, hi), max(lo, hi)]
                out[k] = lim
            else:
                warn.append("column: unknown key %r (known: %s, apertures_um, camera, stage_limits)" % (
                    k, ", ".join(COLUMN_NUMBERS)))
        except (TypeError, ValueError) as ex:
            warn.append("column.%s not used (%s)" % (k, ex))
    return out


def _optics(given, warn):
    """The profile's optics: section merged over TALOS_OPTICS and checked (bad entries keep the Talos value)."""
    o = copy.deepcopy(TALOS_OPTICS)
    given = given or {}
    preserve = given.get("preserve_magnification_order", False)
    if not isinstance(preserve, bool):
        warn.append("optics.preserve_magnification_order: expected true or false")
        preserve = False
    o["preserve_magnification_order"] = preserve
    for k, v in given.items():
        if k == "preserve_magnification_order":
            continue
        if k not in o:
            warn.append("optics: unknown key %r (known: %s)" % (k, ", ".join(o)))
            continue
        try:
            if k == "magnifications":
                for r, steps in (v or {}).items():
                    if r not in RANGES:
                        warn.append("optics.magnifications: unknown range %r (ranges: %s)" % (r, ", ".join(RANGES)))
                        continue
                    steps = [float(x) for x in steps]
                    if any(not math.isfinite(x) or x <= 0 for x in steps):
                        raise ValueError("%s: positive values needed" % r)
                    if not preserve:
                        steps.sort()
                    o[k][r] = [int(x) if x == int(x) else x for x in steps]
            elif k in ("stem_magnifications", "camera_lengths_mm", "tem_camera_lengths_mm"):
                vals = sorted(float(x) for x in v)
                if not vals or any(not math.isfinite(x) or x <= 0 for x in vals):
                    raise ValueError("positive values needed")
                o[k] = [int(x) if x == int(x) else x for x in vals]
            elif k == "stem_convergence_mrad_per_um":
                if not 0 < float(v) < 10:
                    raise ValueError("0 < value < 10")
                o[k] = float(v)
            else:
                o[k] = str(v)
        except (TypeError, ValueError) as ex:
            warn.append("optics.%s not used (%s); the Talos value is kept" % (k, ex))
    if not any(o["magnifications"].values()):
        warn.append("optics.magnifications: no steps available; the Talos values are kept")
        o["magnifications"] = copy.deepcopy(TALOS_OPTICS["magnifications"])
    return o


def _column_geometry(given, warn):
    """Optional mechanical layout in mm, specimen at zero and positive z towards the source."""
    if given is None:
        return None
    try:
        if not isinstance(given, dict):
            raise ValueError("expected a mapping")
        elements = given.get("elements")
        if not isinstance(elements, list) or not elements:
            raise ValueError("elements must be a non-empty list")
        checked = []
        seen = set()
        for item in elements:
            if not isinstance(item, dict):
                raise ValueError("each element must be a mapping")
            name, kind = item.get("id"), item.get("kind")
            if not isinstance(name, str) or not name.strip() or name in seen:
                raise ValueError("element ids must be non-empty and unique")
            if kind not in ("lens", "aperture", "deflector", "stigmator", "blanker", "specimen", "screen", "detector"):
                raise ValueError("unknown kind for %s" % name)
            z = float(item["z_mm"])
            if not math.isfinite(z) or (kind == "specimen" and z != 0):
                raise ValueError("%s needs a finite z_mm (zero for the specimen)" % name)
            entry = {"id": name, "kind": kind, "z_mm": z, "label": str(item.get("label", name))}
            if "note" in item:
                entry["note"] = str(item["note"])
            if "diameters_um" in item:
                diameters = item["diameters_um"]
                if kind != "aperture" or not isinstance(diameters, list) or not diameters:
                    raise ValueError("%s: diameters_um needs a list of aperture diameters" % name)
                diameters = sorted(float(d) for d in diameters)
                if any(not math.isfinite(d) or d <= 0 for d in diameters):
                    raise ValueError("%s: aperture diameters must be positive and finite" % name)
                entry["diameters_um"] = diameters
            checked.append(entry)
            seen.add(name)
        out = {"elements": sorted(checked, key=lambda e: -e["z_mm"])}
        if "pole_piece_gap_mm" in given:
            gap = float(given["pole_piece_gap_mm"])
            if not math.isfinite(gap) or gap <= 0:
                raise ValueError("pole_piece_gap_mm must be positive and finite")
            out["pole_piece_gap_mm"] = gap
        if "source" in given:
            out["source"] = str(given["source"])
        return out
    except (KeyError, TypeError, ValueError, OverflowError) as ex:
        warn.append("column_geometry not used (%s)" % ex)
        return None


_current = None


def path_of(name=None):
    """A profile file from a name ('talos_l120c'), a file name or a path."""
    name = str(name or os.environ.get("TEM_TWIN_INSTRUMENT") or DEFAULT)
    p = Path(name).expanduser()
    if p.suffix.lower() in (".yaml", ".yml") and p.exists():
        return p
    for cand in (INSTRUMENTS_DIR / name, INSTRUMENTS_DIR / (name + ".yaml"), INSTRUMENTS_DIR / (name + ".yml")):
        if cand.exists():
            return cand
    raise FileNotFoundError("instrument profile %r not found (available: %s)" % (name, ", ".join(available())))


def available():
    return sorted(p.stem for p in INSTRUMENTS_DIR.glob("*.yaml") if not p.stem.startswith("_")) \
        if INSTRUMENTS_DIR.is_dir() else []


def load(name=None):
    """Read and check a profile. Returns (profile, warnings)."""
    import yaml
    p = path_of(name)
    raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    d = raw.get("instrument", raw)
    out = copy.deepcopy(_FULL)
    out.update({"name": p.stem, "vendor": "", "model": "", "description": "", "location": "", "nexus": {}})
    optics, column = d.get("optics"), d.get("column")
    for k, v in d.items():
        if k in ("optics", "column", "column_geometry"):
            continue
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k].update(v)
        else:
            out[k] = v
    out["file"] = str(p)
    out.setdefault("id", p.stem)
    warn = []
    out["optics"] = _optics(optics, warn)
    out["column_profile"] = _column(column, warn)
    geometry = _column_geometry(d.get("column_geometry"), warn)
    if geometry is not None:
        out["column_geometry"] = geometry
    modes = [str(m).lower() for m in (out.get("operation_modes") or [])]
    out["not_modelled"] = [m for m in modes if m not in MODES]
    for m in out["not_modelled"]:
        warn.append("operation mode %r is listed but not modelled by the twin%s" % (
            m, " (%s)" % KNOWN_MODES[m] if m in KNOWN_MODES else ""))
    out["operation_modes"] = [m for m in modes if m in MODES]
    if "tem_imaging" not in out["operation_modes"]:
        warn.append("tem_imaging is always available in the twin (alignment, camera); added")
        out["operation_modes"].insert(0, "tem_imaging")
    ht = sorted({int(round(float(v))) for v in (out.get("high_tension_kv") or [])})
    bad = [v for v in ht if not HT_RANGE_KV[0] <= v <= HT_RANGE_KV[1]]
    if bad:
        warn.append("high tension %s kV outside %d-%d kV; left out" % (bad, *HT_RANGE_KV))
    out["high_tension_kv"] = [v for v in ht if v not in bad] or [200]
    det = out.get("detectors") or {}
    scan = [str(s) for s in (det.get("scanning") or [])]
    det["scanning"] = [s for s in scan if s in SCANNING]
    if "stem" in out["operation_modes"] and not det["scanning"]:
        warn.append("STEM without scanning detectors: HAADF added")
        det["scanning"] = ["HAADF"]
    if not det.get("eds") and "eds" in out["operation_modes"]:
        det["eds"] = "Super-X"
    if det.get("eds") and "eds" not in out["operation_modes"]:
        det["eds"] = None
    out["detectors"] = det
    out["warnings"] = warn
    return out, warn


def current():
    """The profile the twin runs with (loaded once; the default profile when nothing was chosen)."""
    global _current
    if _current is None:
        try:
            _current, _ = load()
        except Exception as ex:                     # no profile files: everything the twin models
            _current = dict(copy.deepcopy(_FULL), file=None, warnings=["no instrument profile (%s)" % ex],
                            not_modelled=[], optics=copy.deepcopy(TALOS_OPTICS))
    return _current


def column_parameters(prof=None):
    """Resolve the NeXus column and the instrument profile's overrides."""
    prof = current() if prof is None else prof
    if "column" in prof:
        return prof["column"]
    from . import nexus_params
    col = nexus_params.for_profile(prof)
    over = prof.get("column_profile") or {}
    if over:                                        # the profile's own column values win over the NeXus file
        if col.get("error"):
            col = {"nexus_error": col["error"], "nexus_file": col.get("file")}
        for k, v in over.items():
            if isinstance(v, dict) and isinstance(col.get(k), dict):
                col[k] = dict(col[k], **v)
            else:
                col[k] = v
        col["from_profile"] = sorted(over)
    return col


def use(name):
    """Choose the profile for this process (the server sets TEM_TWIN_INSTRUMENT so the workbench sees the same)."""
    global _current
    prof, warn = load(name)
    prof["column"] = column_parameters(prof)
    os.environ["TEM_TWIN_INSTRUMENT"] = prof["file"]
    _current = prof
    from . import server_profile
    server_profile.reset()                          # the server answers as the new profile's autoscript.server says
    from . import calibration
    calibration.reset()                             # the calibration file the new profile names (or none)
    apply_optics(prof)
    return prof, warn


def apply_optics(prof=None):
    """Set the AutoScript side's lens tables (handlers.MAG_TABLE / MAGS) from the profile; the page gets the same
    tables with the profile (applyInstrument)."""
    from . import handlers
    o = (prof or current())["optics"]
    for r in RANGES:
        handlers.MAG_TABLE[r] = list(o["magnifications"][r])
    from . import calibration
    handlers.MAGS[:] = [(mag, sub, "LM" if sub == "LM" else "HM", calibration.half_field_nm(mag) or 5e7 / mag)
                        for sub in RANGES for mag in handlers.MAG_TABLE[sub]]


def tem_camera_length(state, prof=None):
    """Selected nominal TEM camera length in mm, shared by live and full simulation."""
    lengths = (prof or current())["optics"]["tem_camera_lengths_mm"]
    selected = state.get("tem_cl_mm")
    return selected if selected in lengths else min(lengths, key=lambda mm: abs(math.log(mm / 250)))


def ht_nearest(volts, prof=None):
    """The instrument's high tension (kV) nearest to `volts`; 0 (off) below half the lowest one."""
    kv = (prof or current())["high_tension_kv"]
    v = float(volts) / 1e3
    if v < 0.5 * min(kv):
        return 0
    return min(kv, key=lambda k: abs(k - v))


def has(mode):
    return mode in current()["operation_modes"]


def require(mode, what=None):
    """Raise when the instrument does not offer `mode` (message as a microscope without that option would give)."""
    if not has(mode):
        from .handlers import TwinApiError
        p = current()
        raise TwinApiError("%s is not available on %s (this instrument offers: %s)" % (
            what or MODES.get(mode, mode), p["name"], ", ".join(MODES[m] for m in p["operation_modes"])))


def summary(p=None):
    p = p or current()
    keep = ("id", "name", "vendor", "model", "description", "location", "high_tension_kv", "operation_modes",
            "not_modelled", "detectors", "optics", "autoscript", "nexus", "column", "file", "warnings", "calibration",
            "column_geometry")
    return {k: p.get(k) for k in keep if k in p}


def workbench_hidden():
    """Workbench categories and function ids that need a mode the instrument does not offer."""
    cats, ids = set(), set()
    if not has("stem"):
        cats.add("STEM")
    if not has("tem_diffraction"):
        cats.add("Diffraction")
        ids.update({"85_analysis.ring_analysis", "60_detectors.diffraction_pattern", "40_imaging.diffraction_stigmator",
                    "align.proj", "align.objap", "align.objap_example"})
    if not has("eds"):
        ids.update({"64_stem.eds_spectrum", "64_stem.eds_map"})
    return {"categories": cats, "ids": ids}


if __name__ == "__main__":
    import sys
    try:
        prof, warn = load(sys.argv[1] if len(sys.argv) > 1 else None)
    except Exception as ex:
        sys.exit(str(ex))
    print(json.dumps(summary(prof), indent=2, ensure_ascii=False))
    print("\nAvailable profiles:", ", ".join(available()))
