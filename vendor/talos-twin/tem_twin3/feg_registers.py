"""
FEG registers: the preliminary alignment of the gun and condenser (HT, spot size, intensity, gun tilt, gun shift,
C2 aperture size / insertion / centring, condenser stigmator, beam shift), saved once and recalled, as on the
microscope. One register can be recalled automatically when the twin starts.

Stored in ~/tem_twin_data/feg_registers.json in the twin page's own units (the page applies them directly).
"""

import json
import time
from pathlib import Path

PATH = Path.home() / "tem_twin_data" / "feg_registers.json"


def _read():
    try:
        d = json.loads(PATH.read_text())
    except Exception:
        d = {}
    d.setdefault("registers", {})
    d.setdefault("startup", "")
    return d


def _write(d):
    PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1))
    tmp.replace(PATH)


def listing():
    d = _read()
    regs = [{"name": k, "t": v.get("t"), "seed": v.get("seed")} for k, v in sorted(d["registers"].items())]
    return {"registers": regs, "startup": d["startup"] if d["startup"] in d["registers"] else ""}


def save(name, state, seed=None):
    name = str(name).strip()[:80]
    if not name:
        raise ValueError("register name is empty")
    d = _read()
    d["registers"][name] = {"state": state, "seed": seed, "t": time.strftime("%Y-%m-%d %H:%M:%S")}
    _write(d)
    return listing()


def get(name):
    d = _read()
    if name not in d["registers"]:
        raise KeyError("no FEG register %r" % name)
    return d["registers"][name]


def delete(name):
    d = _read()
    d["registers"].pop(name, None)
    if d["startup"] == name:
        d["startup"] = ""
    _write(d)
    return listing()


def set_startup(name):
    d = _read()
    if name and name not in d["registers"]:
        raise KeyError("no FEG register %r" % name)
    d["startup"] = name or ""
    _write(d)
    return listing()


def startup():
    """(name, register) recalled at start-up, or None."""
    d = _read()
    n = d["startup"]
    return (n, d["registers"][n]) if n and n in d["registers"] else None
