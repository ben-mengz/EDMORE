"""
MicroscopeBuilder - read an electron-microscope configuration (YAML / JSON / HDF5-NeXus)
=========================================================================================

The configuration is a *NeXus tree* that follows the NXem application
definition and the EM base classes of the NeXus definitions
(https://manual.nexusformat.org/classes/base_classes/em-structure.html,
NXDL v2026.01)::

    /ENTRY (NXentry, definition = NXem)
        column_reference_frame (NXcoordinate_system)
        measurement (NXem_measurement)
            instrument (NXem_instrument: name, location, type = sem | tem)
                fabrication (NXfabrication)
                ebeam_column (NXebeam_column)
                    electron_source (NXsource)
                    <lens> (NXelectromagnetic_lens) ...
                    <deflector> (NXdeflector) ...
                    <aperture> (NXaperture) ...
                    <monochromator> (NXmonochromator: type wien | gatan_imaging, exit_slit NXaperture)
                    <corrector> (NXcorrector_cs: hexapoles, transfer lenses, tableau NXprocess)
                optics (NXem_optical_system)
                <detector> (NXdetector)
                stage (NXmanipulator)
        sample (NXsample)
        simulation (NXem_simulation)          <- written by StoreTwin

**One structure, three syntaxes.**  The nested structure is identical in
YAML, JSON and HDF5:

* a *group* is a mapping with the key ``"@NX_class"``;
* a *field* is either a plain value (number, string, list) or - when it
  carries attributes (units, transformation vectors, ...) - a mapping
  ``{value: ..., "@units": "mm", ...}``;
* every other key beginning with ``@`` is an *attribute* of the enclosing
  group or field.

In HDF5 groups are HDF5 groups (``NX_class`` attribute), fields are datasets
and ``@key`` entries are HDF5 attributes, so ``load_tree`` / ``save_tree``
convert between the formats loss-free.

**Position and orientation** of every element use the standard NeXus
mechanism: ``depends_on`` points into an ``NXtransformations`` group whose
fields (``@transformation_type`` translation | rotation, ``@vector``,
``@offset``, ``@depends_on``) form a chain that maps local element
coordinates into the column reference frame (origin = virtual electron
source, +z = direction of electron travel, i.e. downwards in the column).
Tilts and lateral offsets of lenses are simply rotations / translations in
this chain.

**Extensions (not covered by NeXus) - added inside each element group:**

* ``optics_model`` (NXparameters): the field model used by RaySim, e.g.
  ``model: glaser`` + ``half_width`` + ``peak_field``; ``einzel``;
  ``electrostatic_steps``; ``multipole`` (order, pole_field, reference_radius,
  azimuth, length, fringe); ``wien_filter``; ``thin_prism`` (dispersion,
  focal_length); ``ideal_lens``.  Its sub-group ``excitation`` (NXparameters)
  states how the excitation is obtained: ``mode`` = fixed | focus | crossover
  | parallel | focal_length, ``target`` (z or element name), ``rays`` =
  illumination | imaging, ``search_range``.
* ``geometry`` (NXparameters): bore_radius, outer_radius, height, gap ... used
  for drawing (DisplayConfig) and documentation.
* ``drawing`` hints (``label``, ``color``) are allowed inside ``geometry``.

``Microscope`` is the parsed, SI-unit object model used by the other
modules; ``Microscope.update_tree`` writes solved excitations back into the
tree so that the stored configuration is always self-consistent.
"""
from __future__ import annotations

import copy
import json
import math
import os
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

__all__ = ["load_tree", "save_tree", "to_si", "from_si", "Microscope", "Element", "Source", "Sample",
           "Detector", "build", "validate_tree", "field_value", "set_field", "get_path", "iter_groups"]

# =============================================================================
# units
# =============================================================================
_PREFIX = {"Y": 1e24, "Z": 1e21, "E": 1e18, "P": 1e15, "T": 1e12, "G": 1e9, "M": 1e6, "k": 1e3, "h": 1e2,
           "": 1.0, "d": 1e-1, "c": 1e-2, "m": 1e-3, "u": 1e-6, "µ": 1e-6, "μ": 1e-6, "n": 1e-9, "p": 1e-12,
           "f": 1e-15}
# base units (SI, except eV which is kept as the energy unit)
_BASE = {"m": 1.0, "T": 1.0, "V": 1.0, "A": 1.0, "eV": 1.0, "rad": 1.0, "s": 1.0, "W": 1.0, "Hz": 1.0,
         "K": 1.0, "Pa": 1.0, "sr": 1.0, "C": 1.0, "Ohm": 1.0}
_SPECIAL = {"deg": math.pi / 180, "degree": math.pi / 180, "°": math.pi / 180, "angstrom": 1e-10,
            "Å": 1e-10, "Angstrom": 1e-10, "micron": 1e-6, "G": 1e-4, "Gauss": 1e-4, "min": 60.0, "h": 3600.0,
            "1": 1.0, "": 1.0, "%": 0.01, "NX_UNITLESS": 1.0, "NX_DIMENSIONLESS": 1.0, "counts": 1.0,
            "A-turns": 1.0, "At": 1.0, "e": 1.0, "electrons": 1.0, "pixel": 1.0, "px": 1.0}


def _unit_factor_single(u: str) -> float:
    u = u.strip()
    if u in _SPECIAL:
        return _SPECIAL[u]
    m = re.fullmatch(r"([A-Za-zµμ°Å%]+)(\^?(-?\d+))?", u)
    if not m:
        raise ValueError(f"unknown unit '{u}'")
    name, _, exp = m.groups()
    exp = int(exp) if exp else 1
    if name in _SPECIAL:
        return _SPECIAL[name] ** exp
    if name in _BASE:
        return _BASE[name] ** exp
    for p, f in _PREFIX.items():
        if p and name.startswith(p) and name[len(p):] in _BASE:
            return f ** exp
    raise ValueError(f"unknown unit '{u}'")


def unit_factor(units: Optional[str]) -> float:
    """Factor converting a value in ``units`` into SI (energies in eV).
    Supports prefixes, products ('*' or ' '), quotients ('/') and powers ('m^2', 'm2')."""
    if units is None:
        return 1.0
    u = str(units).replace("**", "^").strip()
    if u in _SPECIAL:
        return _SPECIAL[u]
    num, *dens = u.split("/")
    f = 1.0
    for part in re.split(r"[ *·]+", num):
        if part and part != "1":
            f *= _unit_factor_single(re.sub(r"(?<=[A-Za-z])(\d)$", r"^\1", part))
    for d in dens:
        for part in re.split(r"[ *·]+", d):
            if part:
                f /= _unit_factor_single(re.sub(r"(?<=[A-Za-z])(\d)$", r"^\1", part))
    return f


def to_si(value, units: Optional[str]):
    f = unit_factor(units)
    if isinstance(value, (list, tuple, np.ndarray)):
        return np.asarray(value, float) * f
    return float(value) * f


def from_si(value, units: Optional[str]):
    f = unit_factor(units)
    if isinstance(value, (list, tuple, np.ndarray)):
        return np.asarray(value, float) / f
    return float(value) / f


# =============================================================================
# tree helpers
# =============================================================================
def is_group(node) -> bool:
    return isinstance(node, dict) and "@NX_class" in node


def is_field_dict(node) -> bool:
    return isinstance(node, dict) and "@NX_class" not in node and "value" in node


def field_value(node, units_out: Optional[str] = None, default=None, si: bool = True):
    """Value of a field node.  With ``si=True`` the value is converted to SI
    using its ``@units`` attribute (strings are returned unchanged)."""
    if node is None:
        return default
    if is_field_dict(node):
        v, u = node["value"], node.get("@units")
    else:
        v, u = node, None
    if isinstance(v, str) or isinstance(v, bool) or v is None:
        return v
    if isinstance(v, (list, tuple)) and v and isinstance(v[0], str):
        return list(v)
    if si:
        v = to_si(v, u)
        if units_out is not None:
            v = from_si(v, units_out)
    return v


def set_field(group: Dict, key: str, value_si, units: Optional[str] = None, **attrs):
    """Set field ``key`` of ``group`` from an SI value; keeps the existing unit
    of the field if present (so a value given in mm stays in mm)."""
    old = group.get(key)
    if units is None and is_field_dict(old):
        units = old.get("@units")
    if isinstance(value_si, (np.ndarray, list, tuple)):
        v = from_si(value_si, units).tolist() if units else np.asarray(value_si).tolist()
    elif isinstance(value_si, (str, bool)) or value_si is None:
        v = value_si
    else:
        v = float(from_si(value_si, units)) if units else float(value_si)
        v = float(f"{v:.10g}")
    if units is None and not attrs and not is_field_dict(old):
        group[key] = v
        return
    node = dict(old) if is_field_dict(old) else {}
    node["value"] = v
    if units is not None:
        node["@units"] = units
    for k, a in attrs.items():
        node["@" + k] = a
    group[key] = node


def get_path(tree: Dict, path: str):
    node = tree
    for part in [p for p in path.strip("/").split("/") if p]:
        node = node[part]
    return node


def iter_groups(node: Dict, path: str = ""):
    """Yield (path, group) for every group below ``node`` (depth first, in insertion order)."""
    for k, v in node.items():
        if is_group(v):
            p = f"{path}/{k}"
            yield p, v
            yield from iter_groups(v, p)


def find_groups(node: Dict, nx_class: str, path: str = ""):
    return [(p, g) for p, g in iter_groups(node, path) if g.get("@NX_class") == nx_class]


# =============================================================================
# file I/O (YAML, JSON, HDF5) with one common tree structure
# =============================================================================
def _plain(obj):
    """numpy -> python (for YAML/JSON)."""
    if isinstance(obj, dict):
        return {k: _plain(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_plain(v) for v in obj]
    if isinstance(obj, np.ndarray):
        if np.iscomplexobj(obj):
            return {"real": obj.real.tolist(), "imag": obj.imag.tolist()}
        return obj.tolist()
    if isinstance(obj, (np.floating,)):
        return float(obj)
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (np.bool_,)):
        return bool(obj)
    if isinstance(obj, bytes):
        return obj.decode("utf-8", "replace")
    return obj


def _h5_read(h5obj) -> Dict:
    import h5py
    out = {}
    for k, v in h5obj.attrs.items():
        out["@" + k] = _h5_attr(v)
    for k, v in h5obj.items():
        if isinstance(v, h5py.Group):
            out[k] = _h5_read(v)
        else:
            val = v[()]
            if isinstance(val, bytes):
                val = val.decode("utf-8")
            elif isinstance(val, np.ndarray) and val.dtype.kind in ("O", "S"):
                val = [x.decode("utf-8") if isinstance(x, bytes) else x for x in val.ravel().tolist()]
            elif isinstance(val, np.generic):
                val = val.item()
            if v.attrs:
                node = {"value": val}
                for ak, av in v.attrs.items():
                    node["@" + ak] = _h5_attr(av)
                out[k] = node
            else:
                out[k] = val
    return out


def _h5_attr(v):
    if isinstance(v, bytes):
        return v.decode("utf-8")
    if isinstance(v, np.ndarray):
        if v.dtype.kind in ("O", "S"):
            return [x.decode() if isinstance(x, bytes) else x for x in v.tolist()]
        return v.tolist()
    if isinstance(v, np.generic):
        return v.item()
    return v


def _h5_value(v):
    import h5py
    if isinstance(v, str):
        return v
    if isinstance(v, bool):
        return np.bool_(v)
    if isinstance(v, (list, tuple)) and len(v) and all(isinstance(x, str) for x in v):
        return np.array(v, dtype=h5py.string_dtype())
    if isinstance(v, dict) and set(v) == {"real", "imag"}:
        return np.asarray(v["real"]) + 1j * np.asarray(v["imag"])
    return np.asarray(v)


def _h5_write(h5obj, node: Dict, compression: Optional[str] = "gzip"):
    for k, v in node.items():
        if k.startswith("@"):
            h5obj.attrs[k[1:]] = _h5_value(v)
            continue
        if is_group(v):
            g = h5obj.require_group(k)
            _h5_write(g, v, compression)
            continue
        if is_field_dict(v):
            val, attrs = v["value"], {a: b for a, b in v.items() if a.startswith("@")}
        else:
            val, attrs = v, {}
        if isinstance(val, dict):                       # plain dict without NX_class -> NXcollection
            g = h5obj.require_group(k)
            g.attrs["NX_class"] = "NXcollection"
            _h5_write(g, val, compression)
            continue
        if val is None:
            continue
        arr = _h5_value(val)
        if k in h5obj:
            del h5obj[k]
        if isinstance(arr, np.ndarray) and arr.size > 64 and arr.dtype.kind in "fciub":
            ds = h5obj.create_dataset(k, data=arr, compression=compression)
        else:
            ds = h5obj.create_dataset(k, data=arr)
        for a, b in attrs.items():
            ds.attrs[a[1:]] = _h5_value(b)


def dump_yaml(tree: Dict) -> str:
    """Compact YAML: fields with attributes ({value, @units, ...}) and short
    lists in flow style, groups in block style."""
    import yaml

    class _Flow(dict):
        pass

    class _FlowList(list):
        pass

    class _Dumper(yaml.SafeDumper):
        pass

    _Dumper.add_representer(_Flow, lambda d, v: d.represent_mapping("tag:yaml.org,2002:map", v.items(),
                                                                     flow_style=True))
    _Dumper.add_representer(_FlowList, lambda d, v: d.represent_sequence("tag:yaml.org,2002:seq", v,
                                                                         flow_style=True))

    def conv(node):
        if isinstance(node, dict):
            out = {k: conv(v) for k, v in node.items()}
            if is_field_dict(node) and not isinstance(node.get("value"), dict):
                return _Flow(out)
            return out
        if isinstance(node, list):
            items = [conv(v) for v in node]
            if all(not isinstance(v, (dict, list)) or isinstance(v, _FlowList) for v in items) and len(str(items)) < 400:
                return _FlowList(items)
            return items
        return node

    return yaml.dump(conv(_plain(tree)), Dumper=_Dumper, sort_keys=False, allow_unicode=True, width=120)


def load_tree(path: str) -> Dict:
    """Read a configuration (``.yaml``/``.yml``, ``.json``, ``.h5``/``.hdf5``/``.nxs``)
    into the common nested-dict structure."""
    ext = os.path.splitext(path)[1].lower()
    if ext in (".yaml", ".yml"):
        import yaml
        with open(path) as f:
            tree = yaml.safe_load(f)
    elif ext == ".json":
        with open(path) as f:
            tree = json.load(f)
    elif ext in (".h5", ".hdf5", ".nxs", ".nx"):
        import h5py
        with h5py.File(path, "r") as f:
            tree = _h5_read(f)
    else:
        raise ValueError(f"unsupported configuration format '{ext}'")
    if "@NX_class" not in tree:
        tree["@NX_class"] = "NXroot"
    return tree


def save_tree(tree: Dict, path: str, mode: str = "w"):
    """Write the tree as YAML, JSON or HDF5/NeXus (by extension)."""
    ext = os.path.splitext(path)[1].lower()
    if ext in (".yaml", ".yml"):
        with open(path, "w") as f:
            f.write(dump_yaml(tree))
    elif ext == ".json":
        with open(path, "w") as f:
            json.dump(_plain(tree), f, indent=1, ensure_ascii=False)
    elif ext in (".h5", ".hdf5", ".nxs", ".nx"):
        import h5py
        with h5py.File(path, mode) as f:
            _h5_write(f, tree)
    else:
        raise ValueError(f"unsupported configuration format '{ext}'")
    return path


# =============================================================================
# NeXus transformations
# =============================================================================
def _rot_matrix(axis, angle):
    a = np.asarray(axis, float)
    a = a / np.linalg.norm(a)
    K = np.array([[0, -a[2], a[1]], [a[2], 0, -a[0]], [-a[1], a[0], 0]])
    return np.eye(3) + math.sin(angle) * K + (1 - math.cos(angle)) * K @ K


def _resolve_ref(tree: Dict, group_path: str, ref: str, current_dir: str) -> Optional[str]:
    """Resolve a depends_on reference to an absolute tree path of a field.
    Accepts absolute paths, paths relative to the element group, and names
    relative to the NXtransformations group of the previous transformation."""
    if ref in (None, ".", ""):
        return None
    if ref.startswith("/"):
        return ref
    for base in (current_dir, group_path):
        if base is None:
            continue
        p = f"{base}/{ref}"
        try:
            get_path(tree, p)
            return p
        except (KeyError, TypeError):
            pass
    raise KeyError(f"cannot resolve depends_on '{ref}' from {group_path}")


def transformation_chain(tree: Dict, group_path: str) -> Tuple[np.ndarray, List[str]]:
    """4x4 homogeneous matrix (local -> column frame, SI units) of the group at
    ``group_path`` following its ``depends_on`` chain.  Returns (T, chain)."""
    g = get_path(tree, group_path)
    ref = field_value(g.get("depends_on"))
    T = np.eye(4)
    chain = []
    cur = _resolve_ref(tree, group_path, ref, None)
    guard = 0
    while cur is not None:
        guard += 1
        if guard > 64:
            raise RuntimeError(f"depends_on loop at {group_path}")
        node = get_path(tree, cur)
        if is_group(node):                       # depends_on may end at a coordinate system
            break
        chain.append(cur)
        val = field_value(node)
        val = float(np.ravel(val)[0]) if not isinstance(val, float) else val
        ttype = node.get("@transformation_type", "translation") if isinstance(node, dict) else "translation"
        vec = np.asarray(node.get("@vector", [0, 0, 1]) if isinstance(node, dict) else [0, 0, 1], float)
        off = np.asarray(node.get("@offset", [0, 0, 0]) if isinstance(node, dict) else [0, 0, 0], float)
        if isinstance(node, dict) and "@offset_units" in node:
            off = off * unit_factor(node["@offset_units"])
        else:
            off = off * (unit_factor(node.get("@units")) if (isinstance(node, dict) and ttype == "translation") else 1.0)
        M = np.eye(4)
        if ttype == "translation":
            M[:3, 3] = vec / np.linalg.norm(vec) * val + off
        elif ttype == "rotation":
            M[:3, :3] = _rot_matrix(vec, val)
            M[:3, 3] = off
        else:
            raise ValueError(f"unknown transformation_type {ttype}")
        T = M @ T                                # this transformation is applied after the previous ones
        nxt = node.get("@depends_on") if isinstance(node, dict) else None
        cur = _resolve_ref(tree, group_path, nxt, cur.rsplit("/", 1)[0])
    return T, chain


# =============================================================================
# object model
# =============================================================================
STRENGTH_KEY = {"glaser": "peak_field", "einzel": "voltage", "multipole": "pole_field",
                "wien_filter": "magnetic_field", "thin_prism": "focal_length", "ideal_lens": "focal_length",
                "electrostatic_steps": None, "drift": None}


@dataclass
class Element:
    """One electron-optical element of the column (SI units)."""
    name: str
    path: str
    nx_class: str
    model: str                       # glaser | einzel | electrostatic_steps | multipole | wien_filter |
    #                                  thin_prism | ideal_lens | aperture | slit
    z: float                         # position of the element centre on the column axis [m]
    center: np.ndarray               # (3,) centre in the column frame [m]
    R: np.ndarray                    # (3,3) local -> column rotation (R[:, 2] = element axis)
    params: Dict[str, Any]           # model parameters (SI)
    excitation: Dict[str, Any] = field(default_factory=dict)
    geometry: Dict[str, Any] = field(default_factory=dict)
    label: str = ""
    parent: str = ""                 # e.g. name of the enclosing corrector / monochromator
    role: str = ""                   # condenser | objective | projector | corrector | ... (free text)

    @property
    def strength_key(self):
        return STRENGTH_KEY.get(self.model)

    @property
    def strength(self):
        k = self.strength_key
        return None if k is None else self.params.get(k)

    @strength.setter
    def strength(self, v):
        self.params[self.strength_key] = float(v)

    @property
    def tilted(self) -> bool:
        return bool(np.linalg.norm(self.R - np.eye(3)) > 1e-12 or
                    np.hypot(self.center[0], self.center[1]) > 0)

    def __repr__(self):
        s = self.strength
        st = f", {self.strength_key}={s:.6g}" if s is not None else ""
        return f"Element({self.name!r}, {self.model}, z={self.z * 1e3:.3f} mm{st})"


@dataclass
class Source:
    name: str
    path: str
    z: float
    start_potential: float           # kinetic potential of the electrons at the virtual source [V]
    beam_energy: float               # nominal energy at the specimen [eV] (NXsource voltage)
    energy_spread: float             # FWHM [eV]
    virtual_source_size: float       # FWHM [m]
    emitter: str = ""
    brightness: Optional[float] = None
    center: np.ndarray = field(default_factory=lambda: np.zeros(3))


@dataclass
class Sample:
    name: str
    path: str
    z: float
    params: Dict[str, Any]
    center: np.ndarray = field(default_factory=lambda: np.zeros(3))
    R: np.ndarray = field(default_factory=lambda: np.eye(3))


@dataclass
class Detector:
    name: str
    path: str
    z: float
    pixel_size: np.ndarray           # (2,) [m]
    npix: Tuple[int, int]
    params: Dict[str, Any]
    center: np.ndarray = field(default_factory=lambda: np.zeros(3))
    R: np.ndarray = field(default_factory=lambda: np.eye(3))


OPTICAL_CLASSES = ("NXelectromagnetic_lens", "NXdeflector", "NXaperture", "NXmonochromator",
                   "NXcorrector_cs", "NXcomponent", "NXoptical_lens", "NXbeam")


def _params_si(g: Dict) -> Dict:
    """Fields of an NXparameters group -> SI dict (sub-groups recursively)."""
    out = {}
    if g is None:
        return out
    for k, v in g.items():
        if k.startswith("@"):
            continue
        if is_group(v):
            out[k] = _params_si(v)
        else:
            out[k] = field_value(v)
    return out


class Microscope:
    """Parsed microscope configuration (all quantities in SI units, energies in eV).

    Attributes: ``name``, ``kind`` ('sem' | 'tem'), ``tree`` (the NeXus tree),
    ``elements`` (sorted by z), ``source``, ``sample``, ``detectors``,
    ``optics`` (NXem_optical_system values) and ``entry`` (entry name)."""

    def __init__(self, tree: Dict, source_file: Optional[str] = None):
        self.tree = tree
        self.source_file = source_file
        entries = [k for k, v in tree.items() if is_group(v) and v["@NX_class"] == "NXentry"]
        if not entries:
            raise ValueError("no NXentry in configuration")
        self.entry = entries[0]
        e = tree[self.entry]
        if field_value(e.get("definition")) != "NXem":
            print(f"warning: {self.entry}/definition is not 'NXem'")
        self.ipath = f"/{self.entry}/measurement/instrument"
        inst = get_path(tree, self.ipath)
        self.name = field_value(inst.get("name"), default="microscope")
        self.kind = str(field_value(inst.get("type"), default="tem")).lower()
        self.elements: List[Element] = []
        self.detectors: List[Detector] = []
        self.source: Optional[Source] = None
        self.sample: Optional[Sample] = None
        self.optics: Dict[str, Any] = {}
        self._parse()

    # ------------------------------------------------------------------------------
    def _pose(self, path):
        T, _ = transformation_chain(self.tree, path)
        return T[:3, 3].copy(), T[:3, :3].copy()

    def _parse(self):
        tree = self.tree
        col_path = None
        for p, g in iter_groups(get_path(tree, self.ipath), self.ipath):
            if g["@NX_class"] == "NXebeam_column":
                col_path = p
                break
        if col_path is None:
            raise ValueError("no NXebeam_column in instrument")
        self.column_path = col_path
        col = get_path(tree, col_path)
        # --- source
        for k, g in col.items():
            if is_group(g) and g["@NX_class"] == "NXsource":
                p = f"{col_path}/{k}"
                c, R = self._pose(p) if "depends_on" in g else (np.zeros(3), np.eye(3))
                om = _params_si(g.get("optics_model"))
                E = field_value(g.get("voltage"), default=0.0)       # accelerating voltage -> eV
                self.source = Source(
                    name=k, path=p, z=float(c[2]),
                    start_potential=float(om.get("start_potential", E)),
                    beam_energy=float(E),
                    energy_spread=float(om.get("energy_spread", field_value(g.get("energy_spread"), default=0.7))),
                    virtual_source_size=float(om.get("virtual_source_size", 20e-9)),
                    emitter=str(field_value(g.get("emitter_type"), default="")),
                    brightness=om.get("brightness"), center=c)
                break
        if self.source is None:
            raise ValueError("no NXsource (electron_source) in the ebeam column")
        # --- optical elements (recursively, so that corrector / monochromator members are found)
        self._collect(col, col_path, parent="")
        # element names are the group names; duplicates (e.g. the standard 'exit_slit' of two
        # NXmonochromator groups) are made unique as '<parent>.<name>'
        names = [e.name for e in self.elements]
        for e in self.elements:
            if names.count(e.name) > 1 and e.parent:
                e.name = f"{e.parent}.{e.name}"
        self.elements.sort(key=lambda e: e.z)
        # --- optical system
        for k, g in get_path(tree, self.ipath).items():
            if is_group(g) and g["@NX_class"] == "NXem_optical_system":
                self.optics = _params_si(g)
                self.optics_path = f"{self.ipath}/{k}"
        # --- detectors
        for k, g in get_path(tree, self.ipath).items():
            if is_group(g) and g["@NX_class"] == "NXdetector" and "depends_on" in g:
                p = f"{self.ipath}/{k}"
                c, R = self._pose(p)
                px = np.array([field_value(g.get("x_pixel_size"), default=55e-6),
                               field_value(g.get("y_pixel_size"), default=55e-6)], float)
                npx = g.get("number_of_pixels", [256, 256])
                npx = field_value(npx) if is_field_dict(npx) else npx
                prm = {kk: field_value(v) for kk, v in g.items() if not kk.startswith("@") and not is_group(v)}
                self.detectors.append(Detector(k, p, float(c[2]), px, (int(npx[0]), int(npx[1])), prm, c, R))
        self.detectors.sort(key=lambda d: d.z)
        # --- sample
        e = tree[self.entry]
        for k, g in e.items():
            if is_group(g) and g["@NX_class"] == "NXsample":
                p = f"/{self.entry}/{k}"
                c, R = self._pose(p) if "depends_on" in g else (np.zeros(3), np.eye(3))
                prm = {kk: (field_value(v) if not is_group(v) else _params_si(v))
                       for kk, v in g.items() if not kk.startswith("@") and kk != "transformations"}
                self.sample = Sample(k, p, float(c[2]), prm, c, R)
                break

    def _collect(self, node, path, parent):
        for k, g in node.items():
            if not is_group(g) or g["@NX_class"] not in OPTICAL_CLASSES:
                continue
            p = f"{path}/{k}"
            cls = g["@NX_class"]
            has_model = is_group(g.get("optics_model"))
            if cls == "NXaperture" and "depends_on" in g:
                c, R = self._pose(p)
                shape = str(field_value(g.get("shape"), default="circle"))
                size = field_value(g.get("size"), default=None)
                prm = dict(shape=shape)
                prm.update(_params_si(g.get("optics_model")))
                if shape in ("straight slit", "slit", "rectangle", "square"):
                    model = "slit"
                    if size is not None:
                        s = np.ravel(size)
                        prm.setdefault("width", float(s[0]))
                        prm.setdefault("length", float(s[1]) if len(s) > 1 else 1.0)
                else:
                    model = "aperture"
                    if size is not None:
                        prm.setdefault("diameter", float(np.ravel(size)[0]))
                self.elements.append(Element(k, p, cls, model, float(c[2]), c, R, prm,
                                             geometry=_params_si(g.get("geometry")),
                                             label=str(field_value(g.get("description"), default=k))[:40],
                                             parent=parent))
            elif has_model and "depends_on" in g:
                c, R = self._pose(p)
                om = _params_si(g["optics_model"])
                exc = om.pop("excitation", {}) if isinstance(om.get("excitation"), dict) else {}
                model = om.pop("model")
                geo = _params_si(g.get("geometry"))
                lab = geo.get("label", k)
                role = str(field_value(g.get("mode"), default="")) if cls == "NXelectromagnetic_lens" else ""
                self.elements.append(Element(k, p, cls, model, float(c[2]), c, R, om, exc, geo,
                                             label=str(lab), parent=parent, role=om.get("role", role)))
            # recurse (corrector members, monochromator slits, ...)
            self._collect(g, p, parent=k if cls in ("NXcorrector_cs", "NXmonochromator") else parent)

    # ------------------------------------------------------------------------------
    def element(self, name: str) -> Element:
        for e in self.elements:
            if e.name == name:
                return e
        raise KeyError(name)

    def detector(self, name: Optional[str] = None) -> Detector:
        if name is None:
            return self.detectors[-1]
        for d in self.detectors:
            if d.name == name:
                return d
        raise KeyError(name)

    def z_of(self, target) -> float:
        """z of a target given as number (m) or as name of element / sample / detector / source."""
        if target is None:
            return None
        if isinstance(target, (int, float, np.floating)):
            return float(target)
        if self.sample is not None and target in ("sample", self.sample.name):
            return self.sample.z
        if target in ("source", self.source.name):
            return self.source.z
        for d in self.detectors:
            if d.name == target:
                return d.z
        return self.element(target).z

    @property
    def beam_energy(self) -> float:
        return self.source.beam_energy

    def summary(self) -> str:
        lines = [f"{self.name} ({self.kind.upper()}), configuration: {self.source_file or '-'}",
                 f"  source '{self.source.name}': z = {self.source.z * 1e3:.2f} mm, E = {self.source.beam_energy / 1e3:g} keV, "
                 f"start potential {self.source.start_potential:g} V, dE = {self.source.energy_spread:g} eV FWHM"]
        lines.append(f"  {'element':22s} {'class':24s} {'model':20s} {'z [mm]':>10s}  strength / excitation")
        for e in self.elements:
            s = e.strength
            k = e.strength_key
            sv = "" if s is None else f"{k} = {s:.5g}"
            if e.model in ("aperture",):
                sv = f"diameter = {e.params.get('diameter', 0) * 1e6:.4g} um"
            if e.model == "slit":
                sv = f"width = {e.params.get('width', 0) * 1e6:.4g} um"
            mode = e.excitation.get("mode", "")
            if mode and mode != "fixed":
                sv += f"   [{mode} -> {e.excitation.get('target', '')}]"
            tilt = " (shifted/tilted)" if e.tilted else ""
            lines.append(f"  {e.name:22s} {e.nx_class:24s} {e.model:20s} {e.z * 1e3:10.3f}  {sv}{tilt}")
        if self.sample:
            lines.append(f"  sample '{self.sample.name}': z = {self.sample.z * 1e3:.3f} mm "
                         f"({self.sample.params.get('chemical_formula', '')})")
        for d in self.detectors:
            lines.append(f"  detector '{d.name}': z = {d.z * 1e3:.2f} mm, {d.npix[0]}x{d.npix[1]} px of "
                         f"{d.pixel_size[0] * 1e6:g} um")
        return "\n".join(lines)

    def __repr__(self):
        return self.summary()

    # ------------------------------------------------------------------------------
    def update_tree(self):
        """Write the (solved) element strengths back into the NeXus tree,
        including the corresponding standard fields where they exist."""
        for e in self.elements:
            k = e.strength_key
            if k is None or e.strength is None:
                continue
            g = get_path(self.tree, e.path)
            om = g["optics_model"]
            set_field(om, k, e.strength)
            # standard NeXus fields
            if e.model == "multipole" and "azimuth" in e.params:
                set_field(om, "azimuth", e.params["azimuth"], om.get("azimuth", {}).get("@units", "deg")
                          if isinstance(om.get("azimuth"), dict) else "deg")
            if e.model == "einzel" and "voltage" in g:
                set_field(g, "voltage", e.strength)
            if e.model == "glaser":
                # ampere-turns of a Glaser lens: integral B dz = pi a B0 = mu0 N I
                NI = math.pi * e.params["half_width"] * e.strength / (4e-7 * math.pi)
                set_field(om, "ampere_turns", NI, "A")
        return self.tree

    def copy(self) -> "Microscope":
        m = Microscope(copy.deepcopy(self.tree), self.source_file)
        for e_new, e_old in zip(m.elements, self.elements):
            e_new.params = copy.deepcopy(e_old.params)
        return m

    def save(self, path: str):
        """Save the (updated) configuration as YAML / JSON / HDF5."""
        self.update_tree()
        return save_tree(self.tree, path)


def build(path_or_tree) -> Microscope:
    """Read a YAML / JSON / HDF5-NeXus configuration file (or a tree) and
    return the ``Microscope`` object model."""
    if isinstance(path_or_tree, dict):
        return Microscope(path_or_tree)
    return Microscope(load_tree(path_or_tree), source_file=os.path.basename(path_or_tree))


# =============================================================================
# light-weight validation against the NeXus base classes
# =============================================================================
# fields defined by the NXDL base classes used here (definitions v2026.01);
# everything else found in a group is reported as an *extension*.
NX_FIELDS = {
    "NXentry": {"definition", "title", "start_time", "end_time", "identifier_experiment", "experiment_alias",
                "experiment_description", "program_name"},
    "NXem_instrument": {"name", "location", "type"},
    "NXfabrication": {"vendor", "model", "identifier", "serial_number", "construction_year", "capability"},
    "NXebeam_column": {"operation_mode", "applied", "name", "description", "depends_on"},
    "NXsource": {"name", "type", "probe", "voltage", "extraction_voltage", "emission_current",
                 "filament_current", "emitter_type", "emitter_material", "lifetime", "depends_on", "energy",
                 "current", "flux", "power", "brightness", "frequency", "mode", "distance"},
    "NXelectromagnetic_lens": {"name", "description", "power_setting", "mode", "voltage", "current", "type",
                               "number_of_poles", "depends_on", "applied"},
    "NXdeflector": {"type", "name", "description", "voltage", "current", "offset_x", "offset_y", "depends_on"},
    "NXaperture": {"depends_on", "shape", "size", "material", "description", "name"},
    "NXmonochromator": {"wavelength", "wavelength_errors", "energy", "energy_error", "energy_errors",
                        "energy_dispersion", "depends_on", "type", "applied", "dispersion", "voltage"},
    "NXcorrector_cs": {"applied", "name", "description", "depends_on", "type"},
    "NXem_optical_system": {"camera_length", "magnification", "defocus", "semi_convergence_angle",
                            "field_of_view", "working_distance", "probe", "probe_current", "dose_rate",
                            "rotation", "focal_length", "tilt_correction", "dynamic_focus_correction"},
    "NXdetector": {"depends_on", "x_pixel_size", "y_pixel_size", "type", "description", "local_name",
                   "distance", "detector_number", "layout", "count_time", "sensor_material",
                   "sensor_thickness", "bit_depth_readout", "frame_time", "detector_readout_time"},
    "NXsample": {"name", "is_simulation", "physical_form", "identifier_sample", "atom_types", "thickness",
                 "density", "description", "chemical_formula", "depends_on", "preparation_date",
                 "temperature", "type", "unit_cell_abc", "unit_cell_alphabetagamma", "situation"},
    "NXmanipulator": {"design", "alias", "tilt1", "tilt2", "rotation", "position", "name", "description",
                      "type", "depends_on"},
    "NXcoordinate_system": {"alias", "type", "origin", "x", "x_direction", "y", "y_direction", "z",
                            "z_direction", "handedness", "depends_on"},
}
EXTENSION_GROUPS = {"optics_model", "geometry"}


def validate_tree(tree: Dict, nxdl_dir: Optional[str] = None, verbose: bool = True) -> Dict[str, List[str]]:
    """Check NX_class names and field names against the base classes.

    If ``nxdl_dir`` (a checkout of github.com/nexusformat/definitions) is
    given, the field lists are taken from the NXDL XML files; otherwise the
    built-in lists above are used.  Returns a dict with lists of messages:
    ``extensions`` (non-standard fields/groups, expected for optics_model and
    geometry) and ``unknown_classes``."""
    fields = dict(NX_FIELDS)
    known_classes = set(fields) | {"NXroot", "NXem_measurement", "NXtransformations", "NXparameters",
                                   "NXprocess", "NXdata", "NXem_simulation", "NXprogram", "NXnote",
                                   "NXcollection", "NXaberration", "NXuser", "NXcite", "NXimage",
                                   "NXcomponent", "NXbeam", "NXsensor", "NXactuator", "NXscan_controller",
                                   "NXcs_profiling", "NXoff_geometry", "NXpositioner", "NXoptical_lens"}
    if nxdl_dir:
        import glob
        import xml.etree.ElementTree as ET
        for f in glob.glob(os.path.join(nxdl_dir, "*", "NX*.nxdl.xml")):
            root = ET.parse(f).getroot()
            name = root.get("name")
            known_classes.add(name)
            fs = {c.get("name") for c in root if c.tag.endswith("field")}
            if name in fields:
                fields[name] = fields[name] | fs
    msgs = {"extensions": [], "unknown_classes": []}
    for p, g in iter_groups(tree):
        cls = g["@NX_class"]
        if cls not in known_classes:
            msgs["unknown_classes"].append(f"{p}: {cls}")
        if cls in fields:
            for k, v in g.items():
                if k.startswith("@"):
                    continue
                if is_group(v):
                    if k in EXTENSION_GROUPS:
                        msgs["extensions"].append(f"{p}/{k} ({v['@NX_class']}, emtwin extension)")
                    continue
                base = re.sub(r"\d+$", "", k)
                if k not in fields[cls] and base not in fields[cls]:
                    msgs["extensions"].append(f"{p}/{k} (field not in {cls})")
    if verbose:
        print(f"NeXus check: {len(msgs['unknown_classes'])} unknown classes, "
              f"{len(msgs['extensions'])} extension fields/groups")
        for m in msgs["unknown_classes"]:
            print("  unknown class:", m)
    return msgs
