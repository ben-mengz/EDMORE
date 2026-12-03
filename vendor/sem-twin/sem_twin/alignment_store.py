"""
Saved alignments: the settings an alignment produces, stored as JSON and loaded again through the SmartSEM API
(works on the twin and on the microscope).  Files: ~/sem_twin_data/alignments/<name>.json
"""

import json
import re
import time
from pathlib import Path

ALIGN_DIR = Path.home() / "sem_twin_data" / "alignments"
STARTUP = ALIGN_DIR / "_startup.txt"
GROUPS = {
    "stigmator": ["AP_STIG_X", "AP_STIG_Y", "AP_STIG_ALIGN_X", "AP_STIG_ALIGN_Y"],
    "aperture": ["AP_APERTURE_ALIGN_X", "AP_APERTURE_ALIGN_Y"],
    "focus": ["AP_WD"],
    "image": ["AP_BRIGHTNESS", "AP_CONTRAST"],
}


def _file(name):
    return ALIGN_DIR / (re.sub(r"[^\w\- .]+", "_", name).strip() + ".json")


def save(m, name, note="", include_focus=True, results=None):
    ALIGN_DIR.mkdir(parents=True, exist_ok=True)
    vals = {}
    for g, keys in GROUPS.items():
        if g == "focus" and not include_focus:
            continue
        for k in keys:
            code, v = m.Get(k, 0)
            if code == 0:
                vals[k] = float(v)
    meta = {"kV": round(float(m.Get("AP_MANUALKV", 0)[1]) / 1e3, 3), "aperture": m.Get("DP_APERTURE", 0)[1],
            "aperture_um": round(float(m.Get("AP_APERTURESIZE", 0)[1]) * 1e6, 2)}
    try:
        meta["twin_seed"] = m.TwinStatus()["seed"]
    except Exception:
        meta["twin_seed"] = None
    d = {"name": name, "note": note, "saved": time.strftime("%Y-%m-%d %H:%M"), "meta": meta, "values": vals,
         "results": results}
    f = _file(name)
    f.write_text(json.dumps(d, indent=1), encoding="utf-8")
    return str(f), d


def list_saved():
    start = get_startup()
    out = []
    for f in sorted(ALIGN_DIR.glob("*.json")) if ALIGN_DIR.is_dir() else []:
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        out.append({"name": d["name"], "saved": d.get("saved"), "kV": d.get("meta", {}).get("kV"),
                    "twin_seed": d.get("meta", {}).get("twin_seed"), "note": d.get("note", ""),
                    "startup": d["name"] == start})
    return out


def load(m, name, groups=None, log=print, force=False):
    d = json.loads(_file(name).read_text(encoding="utf-8"))
    meta, warn = d.get("meta", {}), None
    kv = round(float(m.Get("AP_MANUALKV", 0)[1]) / 1e3, 3)
    ap = m.Get("DP_APERTURE", 0)[1]
    if (meta.get("kV") != kv or str(meta.get("aperture")) != str(ap)) and not force:
        raise RuntimeError("Not loaded: saved at %s kV, aperture %s; the column is at %s kV, aperture %s. The "
                           "stigmator and aperture alignment depend on both." % (meta.get("kV"), meta.get("aperture"), kv, ap))
    if force and meta.get("kV") != kv:
        warn = "loaded although the EHT differs"
    keys = [k for g, ks in GROUPS.items() if not groups or g in groups for k in ks]
    done = []
    for k, v in d["values"].items():
        if k in keys:
            code = m.Set(k, v)[0]
            if code == 0:
                done.append(k)
            else:
                log("%s not set (error %s)" % (k, code))
    return done, warn


def delete(name):
    f = _file(name)
    if f.exists():
        f.unlink()
    if get_startup() == name:
        set_startup(None)


def set_startup(name):
    ALIGN_DIR.mkdir(parents=True, exist_ok=True)
    if name:
        STARTUP.write_text(name, encoding="utf-8")
    elif STARTUP.exists():
        STARTUP.unlink()


def get_startup():
    try:
        n = STARTUP.read_text(encoding="utf-8").strip()
        return n if _file(n).exists() else None
    except OSError:
        return None
