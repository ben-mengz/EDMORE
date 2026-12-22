"""
Write openscript/_api.py: the interface tables (object ids, call names, parameter names, structure fields, enumeration
values) of an installed AutoScript TEM client.

    python openscript/tools/scan_api.py            # needs autoscript_tem_microscope_client installed

Only names and signatures are read (inspect.signature, dir); no code of the client is copied. The tables let
openscript offer the same Python names, so a script written for the AutoScript TEM API runs unchanged against the twin.
The call list is tem_twin3/catalog.py (object id, call name, return type, Python name).
"""
import importlib
import inspect
import pkgutil
import pprint
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PKG = HERE.parent
sys.path.insert(0, str(PKG.parent))

import autoscript_tem_microscope_client as tfs                       # noqa: E402
from autoscript_tem_microscope_client import TemMicroscopeClient     # noqa: E402
import autoscript_tem_microscope_client.enumerations as tfs_en       # noqa: E402
import autoscript_tem_microscope_client.structures as tfs_st         # noqa: E402
import autoscript_tem_microscope_client._structures_metadata as tfs_md   # noqa: E402
from tem_twin3.catalog import CALLS                                  # noqa: E402

ROOT_ATTRS = ["acquisition", "analysis", "auto_functions", "detectors", "optics", "service", "source", "specimen",
              "state", "vacuum"]


def norm(s):
    return s.replace("_", "").lower()


def ann_name(a):
    """'StagePosition' for StagePosition / 'StagePosition' / Union[StagePosition, list, tuple]; 'list' for List[...]."""
    if a is inspect.Parameter.empty:
        return None
    s = a if isinstance(a, str) else getattr(a, "__name__", None) or str(a)
    s = str(s).replace("typing.", "")
    if s.startswith("List[") or s.startswith("list["):
        inner = ann_name(s[5:-1])
        return "List[%s]" % inner
    if s.startswith("Union["):
        s = s[6:-1].split(",")[0].strip()
    if s.startswith("Optional["):
        s = s[9:-1]
    return s.split(".")[-1].strip("'\"")


def params(fn):
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return None
    out = []
    for p in list(sig.parameters.values()):
        if p.name == "self":
            continue
        if p.kind in (p.VAR_POSITIONAL, p.VAR_KEYWORD):
            out.append(("*" if p.kind == p.VAR_POSITIONAL else "**") + p.name)
            continue
        out.append((p.name, ann_name(p.annotation), p.default is not inspect.Parameter.empty))
    return out


def repr_order(cls, fields):
    """Field order of the client's printed form (e.g. MagnificationData(label=..., nominal=...)), so openscript prints
    structures the same way. Fields the printout leaves out keep their constructor order at the end."""
    sample = {"float": 1.5, "Real": 1.5, "int": 2, "Integral": 2, "bool": True, "str": "s"}
    try:
        inst = cls(**{f: sample[t] for f, t, _o in fields if t in sample})
        text = repr(inst)
    except Exception:                                             # noqa: BLE001
        return [f for f, _t, _o in fields]
    pos = {f: text.find(f + "=") for f, _t, _o in fields}
    shown = sorted((p, f) for f, p in pos.items() if p >= 0 and (p == 0 or not text[p - 1].isalnum() and text[p - 1] != "_"))
    names = [f for _p, f in shown]
    return names + [f for f, _t, _o in fields if f not in names]


def main():
    m = TemMicroscopeClient()
    # ---------------------------------------------------------------- static objects: id -> Python path
    static_ids = sorted({o for o, *_ in CALLS if not o.startswith("DynamicObjects.")})
    all_ids = set()
    for o in static_ids:
        parts = o.split(".")
        for i in range(1, len(parts) + 1):
            all_ids.add(".".join(parts[:i]))
    static = {}
    objects = {}
    for oid in sorted(all_ids, key=lambda s: (s.count("."), s)):
        parts = oid.split(".")
        parent = m if len(parts) == 1 else objects[".".join(parts[:-1])]
        names = [a for a in dir(parent) if not a.startswith("_")]
        hit = [a for a in names if norm(a) == norm(parts[-1])]
        if not hit:
            print("no attribute for", oid, file=sys.stderr)
            continue
        static[oid] = hit[0]
        objects[oid] = getattr(parent, hit[0])
    # ---------------------------------------------------------------- dynamic object classes
    dyn = {}
    mod = importlib.import_module("autoscript_tem_microscope_client._dynamic_object_proxies")
    for o in sorted({o for o, *_ in CALLS if o.startswith("DynamicObjects.")}):
        cls = getattr(mod, o.split(".", 1)[1], None)
        if cls is None:
            print("no class for", o, file=sys.stderr)
        dyn[o] = cls
    # ---------------------------------------------------------------- calls with their Python parameters
    calls = []
    for oid, method, rt, py in CALLS:
        cls = dyn.get(oid) or type(objects.get(oid, object()))
        attr = inspect.getattr_static(cls, py, None)
        if method.endswith("_GET"):
            kind, ps = "get", []
        elif method.endswith("_SET"):
            kind = "set"
            ps = params(attr.fset) if isinstance(attr, property) and attr.fset else [("value", None, False)]
        else:
            kind = "call"
            fn = attr.__func__ if isinstance(attr, (staticmethod, classmethod)) else attr
            ps = params(fn) if fn is not None else None
            if ps is None:
                print("no signature for", oid, py, file=sys.stderr)
                ps = ["*args"]
        calls.append((oid, method, py, kind, ps, rt))
    # ---------------------------------------------------------------- structures and enumerations
    structs = {}
    for modname, module in (("structures", tfs_st), ("metadata", tfs_md)):
        for n, c in inspect.getmembers(module, inspect.isclass):
            if n.startswith("_") or n in structs or not hasattr(c, "__init__"):
                continue
            if module is tfs_md and not n.startswith("AdornedImageMetadata"):
                continue
            ps = params(c.__init__) or []
            fields = []
            try:
                inst = c()
                items = list(getattr(inst, "_items", {}).values())
            except Exception:                                     # noqa: BLE001
                items = []
            plain = [p for p in ps if isinstance(p, tuple)]
            for k, p in enumerate(plain):
                opt = items[k].is_optional if len(items) == len(plain) else True
                fields.append((p[0], p[1], bool(opt)))
            structs[n] = (modname, fields, repr_order(c, fields))
    enums = {}
    for n, c in inspect.getmembers(tfs_en, inspect.isclass):
        if n.startswith("_"):
            continue
        enums[n] = [(k, getattr(c, k)) for k in dir(c) if not k.startswith("_") and isinstance(getattr(c, k), (str, int))]

    out = PKG / "_api.py"
    with open(out, "w", encoding="utf-8", newline="\n") as f:
        f.write('"""\nInterface tables of the AutoScript TEM API %s: names and signatures only, no implementation.\n'
                'Written by openscript/tools/scan_api.py; do not edit by hand.\n"""\n\n' % tfs.__version__ if hasattr(tfs, "__version__")
                else '"""\nInterface tables of the AutoScript TEM API 1.17: names and signatures only, no implementation.\n'
                'Written by openscript/tools/scan_api.py; do not edit by hand.\n"""\n\n')
        f.write("# static object id -> Python attribute name on its parent\nSTATIC = ")
        f.write(pprint.pformat(static, width=120, sort_dicts=True) + "\n\n")
        f.write("# (object id, call name, Python name, get|set|call, [(parameter, type, has default)], return type)\nCALLS = [\n")
        for c in calls:
            f.write("    %r,\n" % (c,))
        f.write("]\n\n# structure -> (module, [(field, type, optional)], printed field order)\nSTRUCTURES = ")
        f.write(pprint.pformat(structs, width=120, sort_dicts=True) + "\n\n")
        f.write("# enumeration -> [(member, value)]\nENUMERATIONS = ")
        f.write(pprint.pformat(enums, width=120, sort_dicts=True) + "\n")
    print("wrote", out, len(static), "objects,", len(calls), "calls,", len(structs), "structures,", len(enums), "enumerations")


if __name__ == "__main__":
    main()
