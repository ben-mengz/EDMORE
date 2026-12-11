"""
Acquired images as NeXus files (NXem, https://manual.nexusformat.org/classes/applications/NXem.html) that the
pynxtools / pynxtools-em tool chain and NOMAD accept, and upload of a set of them to NOMAD.

The twin page sends an acquired image (raw counts and its metadata, the optics and probe / stage state at the time
of the acquisition); this module adds what the server knows (instrument profile, the specimen currently in the
twin, the session metadata the user gave once) and writes one NXem file per image:

    /entry1                        NXentry      definition = NXem, start / end time, experiment alias, program
      user1                        NXuser       name, affiliation, email, ORCID, role (session metadata)
      sample                       NXsample     the twin's current specimen: is_simulation = true, name, atom types,
                                                description (the full specimen spec), preparation date = when it was
                                                loaded into the twin
      consistent_rotations, sample_reference_frame, processing_reference_frame   (conventions, as pynxtools-em)
      measurement                  NXem_measurement
        instrument                 NXem_instrument    name, location, type, fabrication (vendor, model, serial),
                                                       program, ebeam_column, detector
        event1                     NXem_event_data    start / end time, the state during this acquisition:
          instrument               NXem_instrument
            ebeam_column           operation mode, electron source voltage, scan controller (STEM), probe NXbeam
                                   with its position (NXtransformations, in the sample reference frame)
            optics                 NXem_optical_system   magnification / camera length, defocus, convergence,
                                                          field of view, rotation, probe current
            stage                  NXmanipulator   position (x, y, z), tilt1 (alpha), tilt2 (beta), rotation
            detector1              NXdetector      operation mode
          image1                   NXimage
            image_2d               NXdata          real (counts) with axis_j, axis_i in specimen coordinates
          twin                     NXcollection    every twin parameter of the acquisition (JSON)

Writing and validation use pynxtools (``pip install pynxtools pynxtools-em``, the ``nexus`` extra of tem_twin3);
without it the same tree is written with h5py and not validated.

Session metadata (user, experiment, instrument location) is kept in ~/.tem_twin3/nexus_metadata.json and reused
in later sessions; image-specific values are never stored there.
"""
import base64
import datetime as dt
import io
import json
import logging
import math
import os
import re
import threading
import time
import uuid
import zipfile
from pathlib import Path

import numpy as np

log = logging.getLogger("tem_twin.nexus")

PROGRAM = "TEM Alignment Twin 3"
STORE = Path(os.environ.get("TEM_TWIN_HOME", Path.home() / ".tem_twin3"))
META_FILE = STORE / "nexus_metadata.json"
SESSION_DIR = STORE / "nexus_session"

# session (not image-specific) metadata the user gives once; "required" ones open the dialog when missing
FIELDS = [
    # key, label, required, help
    ("user.name", "Your name", True, "NXuser name (data owner in NOMAD)"),
    ("user.affiliation", "Affiliation", True, "NXuser affiliation"),
    ("user.email", "E-mail", True, "NXuser email"),
    ("user.orcid", "ORCID", False, "0000-0000-0000-0000 (NXuser identifier, type ORCID)"),
    ("user.role", "Role", False, "e.g. PhD student, operator, principal investigator"),
    ("experiment.alias", "Experiment / session name", True, "NXentry experiment_alias"),
    ("experiment.description", "Experiment description", False, "NXentry experiment_description"),
    ("instrument.location", "Instrument location", True, "NXem_instrument location (lab, building, institution)"),
    ("instrument.serial_number", "Instrument serial number", False, "NXfabrication serial_number"),
]
_lock = threading.Lock()
_sample_loaded = {"key": None, "time": None}
_chunks = {}


# ----------------------------------------------------------------------------- session metadata
def load_metadata():
    try:
        return json.loads(META_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_metadata(md):
    keep = {k: v for k, v in _flatten(md).items() if k in {f[0] for f in FIELDS}}
    STORE.mkdir(parents=True, exist_ok=True)
    META_FILE.write_text(json.dumps(_unflatten(keep), indent=1, ensure_ascii=False), encoding="utf-8")
    return _unflatten(keep)


def missing(md):
    f = _flatten(md)
    return [k for k, _, req, _ in FIELDS if req and not str(f.get(k, "") or "").strip()]


def _flatten(d, p=""):
    out = {}
    for k, v in (d or {}).items():
        if isinstance(v, dict):
            out.update(_flatten(v, p + k + "."))
        else:
            out[p + k] = v
    return out


def _unflatten(f):
    out = {}
    for k, v in f.items():
        cur = out
        ks = k.split(".")
        for q in ks[:-1]:
            cur = cur.setdefault(q, {})
        cur[ks[-1]] = v
    return out


# ----------------------------------------------------------------------------- instrument and specimen
def instrument_info():
    from . import instrument
    p = instrument.current()
    return {"name": p.get("name") or "", "vendor": p.get("vendor") or "", "model": p.get("model") or p.get("name") or "",
            "description": p.get("description") or "", "location": p.get("location") or "",
            "serial_number": str(p.get("serial_number") or ""), "id": p.get("id") or p.get("file") or ""}


_EL = re.compile(r"([A-Z][a-z]?)")
_KNOWN = {"amorphous carbon": ["C"], "carbon": ["C"], "holey carbon": ["C"], "lacey carbon": ["C"], "graphene": ["C"],
          "silicon": ["Si"], "silicon nitride": ["Si", "N"], "gold": ["Au"], "copper": ["Cu"], "vacuum": []}
_SYMBOLS = None


def _symbols():
    global _SYMBOLS
    if _SYMBOLS is None:
        try:
            from .crystal import ZNUM
            _SYMBOLS = set(ZNUM)
        except Exception:
            _SYMBOLS = set("H He Li Be B C N O F Ne Na Mg Al Si P S Cl Ar K Ca Ti V Cr Mn Fe Co Ni Cu Zn Ga Ge As Se "
                           "Br Kr Rb Sr Y Zr Nb Mo Ru Rh Pd Ag Cd In Sn Sb Te I Xe Cs Ba La Ce Hf Ta W Re Os Ir Pt Au "
                           "Hg Tl Pb Bi".split())
    return _SYMBOLS


def _elements_of_name(name):
    if not name:
        return []
    n = str(name).strip()
    low = n.lower()
    for k, v in _KNOWN.items():
        if k in low:
            return list(v)
    els = [e for e in _EL.findall(n.split()[0]) if e in _symbols()]
    if els and "".join(_EL.findall(n.split()[0])) and re.fullmatch(r"([A-Z][a-z]?\d*(\.\d+)?)+", n.split()[0]):
        return els
    return []


def _walk_compositions(x, out):
    if isinstance(x, dict):
        comp = x.get("composition")
        if isinstance(comp, dict):
            out.update(k for k in comp if k in _symbols())
        for k in ("material", "name"):
            v = x.get(k)
            if isinstance(v, str):
                out.update(_material_elements(v) if k == "material" else [])
        for v in x.values():
            _walk_compositions(v, out)
    elif isinstance(x, (list, tuple)):
        for v in x:
            _walk_compositions(v, out)


def _material_elements(name):
    try:
        from .multiscale import materials
        m = materials.material(name)
        comp = m.composition() if callable(getattr(m, "composition", None)) else {}
        if comp:
            return [e for e in comp if e in _symbols()]
    except Exception:
        pass
    return _elements_of_name(name)


def sample_info(page_sample=None):
    """The specimen currently in the twin (multiscale specimen, CIF crystal or the page's own specimen)."""
    info = {"is_simulation": True}
    els = set()
    desc = None
    try:
        from .multiscale import twin_bridge
        sp = twin_bridge.current() if twin_bridge.active() else None
    except Exception:
        sp = None
    if sp is not None:
        d = sp.describe()
        info["name"] = sp.name
        desc = {"source": "tem_twin3.multiscale", "spec": d.get("spec"), "components": d.get("components")}
        _walk_compositions(d, els)
        info["physical_form"] = {"particles_on_support": "nanoparticles on a support film", "powder": "powder on a support film",
                                 "polycrystal": "polycrystalline thin specimen", "single_crystal": "single-crystal thin specimen",
                                 "bicrystal": "bicrystal thin specimen", "film_on_grid": "thin film on a grid"}.get(
                                     (d.get("spec") or {}).get("type"), "thin specimen")
    else:
        try:
            from . import cif_service
            cif = cif_service.current()
        except Exception:
            cif = None
        ps = page_sample or {}
        info["name"] = ps.get("name") or (cif or {}).get("name") or "specimen"
        nm = str(ps.get("name") or "")
        cif_shown = bool(cif) and (not ps or any(str(x) and str(x) in nm for x in
                                                  (cif.get("name"), cif.get("summary", {}).get("formula"),
                                                   cif.get("summary", {}).get("name"))))
        if cif_shown:                                  # the page shows the crystal loaded from a CIF
            els.update(cif["summary"].get("composition", {}).keys())
            desc = {"source": "CIF", "crystal": cif, "specimen": ps}
        film, parts = ps.get("film") or {}, ps.get("particles") or {}
        for nm in (film.get("name"), parts.get("name")):
            els.update(_elements_of_name(nm))
        if ps.get("grid"):
            els.add("Cu")
        if cif and not els:
            els.update(cif["summary"].get("composition", {}).keys())
        if desc is None:
            desc = {"source": "twin page", "specimen": ps}
        info["physical_form"] = "nanoparticles on a support film" if parts else ("thin film" if film else "specimen")
        if film.get("thickness_nm"):
            info["thickness_nm"] = float(film["thickness_nm"])
    key = json.dumps(desc, sort_keys=True, default=str)[:4000]
    with _lock:
        if _sample_loaded["key"] != key:
            _sample_loaded.update(key=key, time=_now())
    info["preparation_date"] = _sample_loaded["time"]
    info["atom_types"] = ", ".join(sorted(els)) if els else ""
    info["description"] = json.dumps(desc, default=str, ensure_ascii=False)
    return info


def _now():
    return dt.datetime.now(dt.timezone.utc).astimezone().isoformat(timespec="seconds")


def _iso(t):
    if not t:
        return _now()
    try:
        return dt.datetime.fromisoformat(str(t).replace("Z", "+00:00")).astimezone().isoformat(timespec="seconds")
    except Exception:
        return _now()


# ----------------------------------------------------------------------------- the NXem template
def _num(v):
    try:
        f = float(v)
        return f if math.isfinite(f) else None
    except (TypeError, ValueError):
        return None


def template(data, meta, state, md, sample, instr, image_id=1):
    """pynxtools template (concept paths) of one image.  data: 2-D array of counts; meta: the image's metadata from
    the page; state: optics / probe / stage at the acquisition (page twinOptics() + stage + beam)."""
    E = "/ENTRY[entry1]"
    t = {}
    start = _iso(meta.get("acquired"))
    exp_s = _num(meta.get("exposure_s")) or 0.0
    try:
        end = (dt.datetime.fromisoformat(start) + dt.timedelta(seconds=exp_s)).isoformat(timespec="seconds")
    except Exception:
        end = start
    f = _flatten(md)
    t[f"{E}/definition"] = "NXem"
    t[f"{E}/start_time"] = start
    t[f"{E}/end_time"] = end
    if f.get("experiment.alias"):
        t[f"{E}/experiment_alias"] = str(f["experiment.alias"])
    if f.get("experiment.description"):
        t[f"{E}/experiment_description"] = str(f["experiment.description"])
    t[f"{E}/identifier_experiment"] = str(state.get("session") or "")
    t[f"{E}/profiling/programID[program1]/program"] = PROGRAM
    t[f"{E}/profiling/programID[program1]/program/@version"] = _version()
    # user
    U = f"{E}/userID[user1]"
    for k in ("name", "affiliation", "email", "role"):
        if f.get("user." + k):
            t[f"{U}/{k}"] = str(f["user." + k])
    if f.get("user.orcid"):
        t[f"{U}/identifierNAME[identifier_orcid]"] = str(f["user.orcid"])
        t[f"{U}/identifierNAME[identifier_orcid]/@type"] = "ORCID"
    # sample
    S = f"{E}/sampleID[sample]"
    t[f"{S}/is_simulation"] = True
    t[f"{S}/name"] = str(sample.get("name") or "specimen")
    t[f"{S}/atom_types"] = sample.get("atom_types") or "unknown"
    t[f"{S}/preparation_date"] = sample.get("preparation_date") or start
    t[f"{S}/physical_form"] = _physical_form(sample.get("physical_form"))
    t[f"{S}/description"] = sample.get("description") or ""
    if sample.get("thickness_nm"):
        t[f"{S}/thickness"] = float(sample["thickness_nm"])
        t[f"{S}/thickness/@units"] = "nm"
    # conventions and reference frames (as pynxtools-em writes them)
    C = f"{E}/consistent_rotations"
    t[f"{C}/rotation_handedness"] = "counter_clockwise"
    t[f"{C}/rotation_convention"] = "passive"
    t[f"{C}/euler_angle_convention"] = "zxz"
    t[f"{C}/axis_angle_convention"] = "rotation_angle_on_interval_zero_to_pi"
    t[f"{C}/sign_convention"] = "p_minus_one"
    for fr, alias, origin in (("sample_reference_frame", "specimen (stage) coordinates",
                               "the eucentric point of the stage at zero stage position"),
                              ("processing_reference_frame", "image coordinates",
                               "the image centre; x right, y up on the specimen")):
        R = f"{E}/{fr}"
        t[f"{R}/type"] = "cartesian"
        t[f"{R}/alias"] = alias
        t[f"{R}/origin"] = origin
        t[f"{R}/origin/@custom"] = True                 # not one of the enumerated corners of a box
        for ax, d in (("x", [1.0, 0.0, 0.0]), ("y", [0.0, 1.0, 0.0]), ("z", [0.0, 0.0, 1.0])):
            t[f"{R}/{ax}"] = np.array(d)
            t[f"{R}/{ax}/@units"] = "m"
            t[f"{R}/{ax}_direction"] = {"x": "east", "y": "north", "z": "in"}[ax]      # z: along the beam
    # static instrument
    I = f"{E}/measurement/instrument"
    t[f"{I}/name"] = instr.get("name") or "TEM"
    t[f"{I}/location"] = str(f.get("instrument.location") or instr.get("location") or "")
    t[f"{I}/type"] = "tem"
    t[f"{I}/fabrication/vendor"] = instr.get("vendor") or "unknown"
    t[f"{I}/fabrication/model"] = instr.get("model") or instr.get("name") or "unknown"
    if f.get("instrument.serial_number") or instr.get("serial_number"):
        t[f"{I}/fabrication/serial_number"] = str(f.get("instrument.serial_number") or instr.get("serial_number"))
    t[f"{I}/programID[program1]/program"] = PROGRAM + " (digital twin of the " + (instr.get("name") or "microscope") + ")"
    t[f"{I}/programID[program1]/program/@version"] = _version()
    t[f"{I}/ebeam_column/electron_source/emitter_type"] = "field_emission"
    det = str(meta.get("detector") or meta.get("camera") or "detector")
    t[f"{I}/detectorID[detector1]/name"] = det
    # event: this acquisition
    V = f"{E}/measurement/eventID[event1]"
    t[f"{V}/start_time"] = start
    t[f"{V}/end_time"] = end
    t[f"{V}/identifier_sample"] = str(sample.get("name") or "specimen")
    VI = f"{V}/instrument"
    stem = bool((state.get("optics") or {}).get("stem", {}).get("on")) or str(meta.get("mode")) == "STEM"
    diff = str(meta.get("projector", "")).lower().startswith("diff") or meta.get("pixel_unit") in ("mrad", "1/nm")
    t[f"{VI}/ebeam_column/operation_mode"] = "stem" if stem else ("tem_diffraction" if diff else "tem_imaging")
    o = state.get("optics") or {}
    kv = _num(meta.get("high_tension_kV")) or _num(o.get("ht_kv")) or 200.0
    t[f"{VI}/ebeam_column/electron_source/voltage"] = kv * 1e3
    t[f"{VI}/ebeam_column/electron_source/voltage/@units"] = "V"
    if stem:
        t[f"{VI}/ebeam_column/scan_controller/scan_schema"] = "raster"
        dw = _num(meta.get("dwell_us"))
        t[f"{VI}/ebeam_column/scan_controller/dwell_time"] = dw if dw is not None else 0.0
        t[f"{VI}/ebeam_column/scan_controller/dwell_time/@units"] = "µs"
    # probe: energy, size, divergence and its position on the specimen
    B = f"{VI}/ebeam_column/beamID[beam_probe]"
    pr = state.get("probe") or {}
    t[f"{B}/incident_energy"] = kv
    t[f"{B}/incident_energy/@units"] = "keV"
    if _num(pr.get("diameter_nm")) is not None:
        t[f"{B}/extent"] = float(pr["diameter_nm"])
        t[f"{B}/extent/@units"] = "nm"
    if _num(pr.get("semi_angle_mrad")) is not None:
        t[f"{B}/incident_beam_divergence"] = float(pr["semi_angle_mrad"])
        t[f"{B}/incident_beam_divergence/@units"] = "mrad"
    px_, py_ = (_num(pr.get("x_nm")) or 0.0), (_num(pr.get("y_nm")) or 0.0)
    t[f"{B}/depends_on"] = "transformations/probe_x"
    T = f"{B}/TRANSFORMATIONS[transformations]"
    t[f"{T}/AXISNAME[probe_x]"] = px_
    t[f"{T}/AXISNAME[probe_x]/@units"] = "nm"
    t[f"{T}/AXISNAME[probe_x]/@transformation_type"] = "translation"
    t[f"{T}/AXISNAME[probe_x]/@vector"] = np.array([1.0, 0.0, 0.0])
    t[f"{T}/AXISNAME[probe_x]/@depends_on"] = "probe_y"
    t[f"{T}/AXISNAME[probe_y]"] = py_
    t[f"{T}/AXISNAME[probe_y]/@units"] = "nm"
    t[f"{T}/AXISNAME[probe_y]/@transformation_type"] = "translation"
    t[f"{T}/AXISNAME[probe_y]/@vector"] = np.array([0.0, 1.0, 0.0])
    t[f"{T}/AXISNAME[probe_y]/@depends_on"] = "/entry1/sample_reference_frame"
    # optics
    OP = f"{VI}/optics"
    mag = _mag_number(meta.get("magnification"))
    if mag and not diff:
        t[f"{OP}/magnification"] = mag
    if diff:
        cl = _num(meta.get("camera_length_mm")) or _cl_number(meta.get("magnification"))
        if cl:
            t[f"{OP}/camera_length"] = cl
            t[f"{OP}/camera_length/@units"] = "mm"
    df = _num(meta.get("defocus_nm"))
    if df is None:
        df = _num(o.get("df_nm"))
    if df is not None:
        t[f"{OP}/defocus"] = df
        t[f"{OP}/defocus/@units"] = "nm"
    if _num(pr.get("semi_angle_mrad")) is not None:
        t[f"{OP}/semi_convergence_angle"] = float(pr["semi_angle_mrad"])
        t[f"{OP}/semi_convergence_angle/@units"] = "mrad"
    fov = _num(meta.get("field"))
    if fov and meta.get("pixel_unit", "nm") == "nm":
        t[f"{OP}/field_of_view"] = fov
        t[f"{OP}/field_of_view/@units"] = "nm"
    if _num(meta.get("scan_rotation_deg")) is not None:
        t[f"{OP}/rotation"] = float(meta["scan_rotation_deg"])
        t[f"{OP}/rotation/@units"] = "°"
    if _num(meta.get("probe_current_pA")) is not None:
        t[f"{OP}/probe_current"] = float(meta["probe_current_pA"])
        t[f"{OP}/probe_current/@units"] = "pA"
    if _num(meta.get("dose_e_per_A2")) is not None and exp_s > 0:
        t[f"{OP}/dose_rate"] = float(meta["dose_e_per_A2"]) / exp_s
        t[f"{OP}/dose_rate/@units"] = "1/(angstrom^2*s)"
    # stage
    st = state.get("stage") or {}
    G = f"{VI}/stageID[stage]"
    t[f"{G}/design"] = "side_entry"
    t[f"{G}/position"] = np.array([_num(st.get("x_nm")) or 0.0, _num(st.get("y_nm")) or 0.0, _num(st.get("z_nm")) or 0.0])
    t[f"{G}/position/@units"] = "nm"
    t[f"{G}/tilt1"] = _num(st.get("alpha_deg")) or 0.0
    t[f"{G}/tilt1/@units"] = "°"
    t[f"{G}/tilt2"] = _num(st.get("beta_deg")) or 0.0
    t[f"{G}/tilt2/@units"] = "°"
    t[f"{G}/rotation"] = 0.0
    t[f"{G}/rotation/@units"] = "°"
    t[f"{VI}/detectorID[detector1]/operation_mode"] = str(meta.get("mode") or meta.get("readout_area") or "acquire")
    # the image
    D = f"{V}/imageID[image{image_id}]/image_2d"
    arr = np.asarray(data)
    n_j, n_i = arr.shape
    pxs = _num(meta.get("pixel_size")) or _num(meta.get("pixel_size_nm")) or 1.0
    unit = meta.get("pixel_unit") or "nm"
    ci = _num((state.get("image_centre") or {}).get("x")) or 0.0
    cj = _num((state.get("image_centre") or {}).get("y")) or 0.0
    title = f"{det} · {meta.get('magnification', '')} · {sample.get('name', '')}"
    t[f"{D}/title"] = title
    t[f"{D}/@signal"] = "real"
    t[f"{D}/@axes"] = ["axis_j", "axis_i"]
    t[f"{D}/@AXISNAME_indices[axis_j_indices]"] = np.uint32(0)
    t[f"{D}/@AXISNAME_indices[axis_i_indices]"] = np.uint32(1)
    t[f"{D}/real"] = {"compress": arr, "strength": 4}
    t[f"{D}/real/@long_name"] = "Intensity (counts)"
    xi = (np.arange(n_i) - (n_i - 1) / 2) * pxs + (ci if unit == "nm" else 0.0)
    yj = ((n_j - 1) / 2 - np.arange(n_j)) * pxs + (cj if unit == "nm" else 0.0)      # rows run downwards, y up
    ulab = unit if unit in ("nm", "1/nm") else "mrad"
    pos = {"nm": "specimen x", "1/nm": "spatial frequency x"}.get(unit, "scattering angle x")
    t[f"{D}/AXISNAME[axis_i]"] = {"compress": xi.astype(np.float64), "strength": 4}
    t[f"{D}/AXISNAME[axis_i]/@long_name"] = f"{pos} ({ulab})"
    t[f"{D}/AXISNAME[axis_i]/@units"] = ulab
    t[f"{D}/AXISNAME[axis_j]"] = {"compress": yj.astype(np.float64), "strength": 4}
    t[f"{D}/AXISNAME[axis_j]/@long_name"] = f"{pos.replace(' x', ' y')} ({ulab})"
    t[f"{D}/AXISNAME[axis_j]/@units"] = ulab
    # everything else of the twin, for reproducibility
    t[f"{V}/COLLECTION[twin]/image_metadata"] = json.dumps(meta, default=str, ensure_ascii=False)
    t[f"{V}/COLLECTION[twin]/state"] = json.dumps(state, default=str, ensure_ascii=False)
    t[f"{E}/@default"] = "measurement"
    return t


def _physical_form(form):
    """NXsample physical_form, one of NXem's enumerated values (the full description is in sample/description)."""
    f = str(form or "").lower()
    if "powder" in f or "particle" in f:
        return "powder"
    if "bulk" in f:
        return "bulk"
    if "foil" in f:
        return "foil"
    return "thin_film"


def _mag_number(label):
    if label is None:
        return None
    s = str(label).strip().lower().replace(" ", "").replace("\u202f", "").replace(",", "").replace("×", "").replace("x", "")
    m = re.search(r"([\d.]+)(k|m)?", s)
    if not m:
        return None
    v = float(m.group(1)) * {"k": 1e3, "m": 1e6, None: 1.0}[m.group(2)]
    return v if v > 0 else None


def _cl_number(label):
    m = re.search(r"([\d.]+)\s*mm", str(label or ""))
    return float(m.group(1)) if m else None


def _version():
    try:
        from importlib.metadata import version
        return version("tem_twin3")
    except Exception:
        return "3"


# ----------------------------------------------------------------------------- writing
def write(tmpl, path):
    """Write the template as NXem: pynxtools (validated) when installed, else plain h5py.  Returns
    {"path", "validated": bool | None, "problems": [...]}"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        from pynxtools.dataconverter.writer import Writer
        from pynxtools.dataconverter.helpers import get_nxdl_root_and_path
    except Exception:
        _write_h5py(tmpl, path)
        return {"path": str(path), "validated": None, "problems": ["pynxtools not installed: written without validation"]}
    problems = _validate(tmpl)
    _, nxdl = get_nxdl_root_and_path("NXem")
    Writer(data=_pyn_template(tmpl), nxdl_f_path=nxdl, output_path=str(path)).write()
    return {"path": str(path), "validated": not problems, "problems": problems}


def _pyn_template(tmpl):
    from pynxtools.dataconverter.template import Template
    t = Template()
    for k, v in tmpl.items():
        t[k] = v
    return t


class _Grab(logging.Handler):
    def __init__(self):
        super().__init__(logging.WARNING)
        self.msgs = []

    def emit(self, rec):
        self.msgs.append(rec.getMessage())


def _validate(tmpl):
    from pynxtools.dataconverter.validation import validate_dict_against
    h = _Grab()
    lg = logging.getLogger("pynxtools")
    lg.addHandler(h)
    try:
        ok = validate_dict_against("NXem", _pyn_template(tmpl), ignore_undocumented=False)
    finally:
        lg.removeHandler(h)
    probs = [m for m in h.msgs if "has no documentation" not in m and "is not documented" not in m]
    if not ok and not probs:
        probs = ["validation failed (see the server log)"]
    return probs


_CONCEPT = re.compile(r"^([A-Za-z_]+)\[([^\]]+)\]$")
_NXCLASS = {"ENTRY": "NXentry", "userID": "NXuser", "sampleID": "NXsample", "measurement": "NXem_measurement",
            "instrument": "NXem_instrument", "eventID": "NXem_event_data", "imageID": "NXimage", "image_2d": "NXdata",
            "programID": "NXprogram", "profiling": "NXcs_profiling", "consistent_rotations": "NXparameters",
            "sample_reference_frame": "NXcoordinate_system", "processing_reference_frame": "NXcoordinate_system",
            "fabrication": "NXfabrication", "ebeam_column": "NXebeam_column", "electron_source": "NXsource",
            "scan_controller": "NXscan_controller", "beamID": "NXbeam", "TRANSFORMATIONS": "NXtransformations",
            "optics": "NXem_optical_system", "stageID": "NXmanipulator", "detectorID": "NXdetector", "COLLECTION": "NXcollection"}


def _write_h5py(tmpl, path):
    import h5py
    with h5py.File(path, "w") as h:
        h.attrs["default"] = "entry1"
        for key in sorted(tmpl, key=lambda k: ("@" in k.split("/")[-1], k)):
            v = tmpl[key]
            parts = key.strip("/").split("/")
            g = h
            for p in parts[:-1]:
                m = _CONCEPT.match(p)
                concept, name = (m.group(1), m.group(2)) if m else (p, p)
                if name not in g:
                    g = g.create_group(name)
                    cls = _NXCLASS.get(concept)
                    if cls:
                        g.attrs["NX_class"] = cls
                else:
                    g = g[name]
            last = parts[-1]
            if isinstance(v, dict) and "compress" in v:
                v = v["compress"]
            if last.startswith("@"):
                m = _CONCEPT.match(last[1:])
                aname = m.group(2) if m else last[1:]
                g.attrs[aname] = v
                continue
            m = _CONCEPT.match(last)
            name = m.group(2) if m else last
            if name.startswith("@"):
                continue
            if isinstance(v, np.ndarray) and v.ndim >= 2:
                g.create_dataset(name, data=v, compression="gzip", compression_opts=4)
            elif isinstance(v, str):
                g.create_dataset(name, data=v)
            else:
                g.create_dataset(name, data=v)
        # attributes on fields (field/@attr keys)
        for key, v in tmpl.items():
            parts = key.strip("/").split("/")
            if len(parts) >= 2 and parts[-1].startswith("@") and not parts[-2].startswith("@"):
                pass


# ----------------------------------------------------------------------------- page protocol
def handle(link, msg):
    """Events from the twin page: nxs_meta (get / set session metadata), nxs_chunk (image data in pieces),
    nxs_save (write one image; reply nxs_file with the file), nomad_upload (zip the given images and upload)."""
    kind = msg.get("type")
    if kind == "nxs_meta":
        md = load_metadata()
        if msg.get("set") is not None:
            md = save_metadata(msg["set"])
        smp = sample_info(_page_sample(link))
        link.send_event(type="nxs_meta", id=msg.get("id"), metadata=md, missing=missing(md),
                        fields=[{"key": k, "label": l, "required": r, "help": h} for k, l, r, h in FIELDS],
                        instrument=instrument_info(), sample={k: smp.get(k) for k in ("name", "atom_types", "physical_form",
                                                                                        "preparation_date")},
                        pynxtools=_have_pynxtools(), store=str(META_FILE))
        return
    if kind == "nxs_chunk":
        with _lock:
            _chunks.setdefault(msg["id"], {})[int(msg["k"])] = msg["data"]
        return
    if kind == "nxs_save":
        try:
            r = save_image(link, msg)
            out = {"type": "nxs_file", "id": msg.get("id"), "name": r["name"], "validated": r["validated"],
                   "problems": r["problems"][:20], "path": r["path"]}
            if msg.get("download", True):
                out["data"] = base64.b64encode(Path(r["path"]).read_bytes()).decode()
            link.send_event(**out)
        except Exception as ex:
            log.exception("NeXus export failed")
            link.send_event(type="nxs_file", id=msg.get("id"), error=str(ex))
        return
    if kind == "nomad_upload":
        try:
            r = nomad_upload(msg)
            link.send_event(type="nomad_status", id=msg.get("id"), ok=True, **r)
        except Exception as ex:
            log.warning("NOMAD upload failed: %s", ex)
            link.send_event(type="nomad_status", id=msg.get("id"), ok=False, error=str(ex))


def _have_pynxtools():
    try:
        import pynxtools  # noqa: F401
        return True
    except Exception:
        return False


def _page_sample(link):
    try:
        return link.call("sample", spec=None, timeout=10)
    except Exception:
        return None


def save_image(link, msg):
    with _lock:
        parts = _chunks.pop(msg["id"], {})
    if len(parts) != int(msg["chunks"]):
        raise ValueError("image data incomplete (%d of %d parts)" % (len(parts), int(msg["chunks"])))
    raw = base64.b64decode("".join(parts[k] for k in sorted(parts)))
    dtype = {"uint16": np.uint16, "int32": np.int32, "float32": np.float32, "uint32": np.uint32}[msg.get("dtype", "uint16")]
    n = int(msg["n"])
    data = np.frombuffer(raw, dtype=dtype).reshape(n, n)
    meta = msg.get("meta") or {}
    state = dict(msg.get("state") or {}, session=_session_id())
    md = load_metadata()
    if missing(md):
        raise ValueError("NeXus metadata missing: " + ", ".join(missing(md)))
    sample = sample_info(_page_sample(link))
    if msg.get("sample_name"):
        sample["name"] = sample.get("name") or msg["sample_name"]
    tm = template(data, meta, state, md, sample, instrument_info())
    name = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(msg.get("name") or "image")) + ".nxs"
    path = SESSION_DIR / _session_id() / name
    r = write(tm, path)
    r["name"] = name
    if r["problems"]:
        log.warning("NeXus %s: %s", name, "; ".join(r["problems"][:5]))
    else:
        log.info("NeXus %s written (NXem, validated)", path)
    return r


_SESSION = {"id": None}


def _session_id():
    if _SESSION["id"] is None:
        _SESSION["id"] = dt.datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:6]
    return _SESSION["id"]


# ----------------------------------------------------------------------------- NOMAD
NOMAD_URLS = {"production": "https://nomad-lab.eu/prod/v1/api/v1", "test": "https://nomad-lab.eu/prod/v1/test/api/v1"}


def nomad_upload(msg, opener=None):
    """Zip the named .nxs files of this session and put them into a NOMAD upload.

    msg: url (API base, e.g. https://nomad-lab.eu/prod/v1/api/v1 or an Oasis), token (personal access token / app
    token with uploads:write), upload_id (an existing upload of the project; empty: a new upload named upload_name),
    folder (subfolder inside the upload), files (names returned by nxs_save)."""
    import urllib.parse
    import urllib.request
    url = str(msg.get("url") or NOMAD_URLS["production"]).rstrip("/")
    url = NOMAD_URLS.get(url, url)
    token = str(msg.get("token") or "").strip()
    if not token:
        raise ValueError("a NOMAD API token is needed")
    files = [str(f) for f in (msg.get("files") or [])]
    if not files:
        raise ValueError("no images to upload")
    folder = str(msg.get("folder") or "").strip().strip("/")
    if ".." in folder.split("/"):
        raise ValueError("invalid subfolder")
    base = SESSION_DIR / _session_id()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for fn in files:
            p = base / Path(fn).name
            if not p.is_file():
                raise ValueError("not saved in this session: " + fn)
            z.write(p, p.name)
    body = buf.getvalue()
    hdr = {"Authorization": "Bearer " + token, "Accept": "application/json", "Content-Type": "application/octet-stream"}
    zipname = "tem_twin_%s.zip" % dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    upload_id = str(msg.get("upload_id") or "").strip()
    op = opener or urllib.request.urlopen
    if upload_id:
        q = urllib.parse.urlencode({"file_name": zipname})
        target = "%s/uploads/%s/raw/%s?%s" % (url, urllib.parse.quote(upload_id), urllib.parse.quote(folder), q)
        req = urllib.request.Request(target, data=body, headers=hdr, method="PUT")
    else:
        params = {"file_name": zipname}
        if msg.get("upload_name"):
            params["upload_name"] = str(msg["upload_name"])
        if folder:                                   # a new upload: put the files into the subfolder of the zip
            body = _rezip_into(body, folder)
        req = urllib.request.Request("%s/uploads?%s" % (url, urllib.parse.urlencode(params)), data=body, headers=hdr,
                                     method="POST")
    try:
        with op(req, timeout=120) as r:
            res = json.loads(r.read().decode() or "{}")
    except Exception as ex:
        code = getattr(ex, "code", None)
        detail = ""
        try:
            detail = ex.read().decode()[:300]
        except Exception:
            pass
        if code in (401, 403):
            raise ValueError("NOMAD refused the token (%s): check it and its permissions (uploads:write) %s" % (code, detail))
        raise ValueError("NOMAD upload failed: %s %s" % (ex, detail))
    uid = res.get("upload_id") or (res.get("data") or {}).get("upload_id") or upload_id
    gui = url.replace("/api/v1", "/gui/user/uploads/upload/id/" + uid) if uid else None
    log.info("NOMAD: %d file(s) uploaded to %s (%s)", len(files), uid, folder or "/")
    return {"upload_id": uid, "folder": folder, "files": len(files), "gui_url": gui}


def _rezip_into(body, folder):
    src = zipfile.ZipFile(io.BytesIO(body))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for it in src.infolist():
            z.writestr(folder + "/" + it.filename, src.read(it))
    return out.getvalue()
