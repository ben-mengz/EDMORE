"""
The SEM twin calibrated to a real SEM.

The instrument profile names a calibration file (instruments/geminisem_500.yaml: `calibration: ...`). That file is
written by calibration/sem/semcal_analyze.py (repository root) from the bundle that calibration/sem/sem_calibration.ipynb
measured on the microscope; every number in it names the measurement it comes from. SEM_TWIN_CALIBRATION=off, or a
profile without `calibration:`, gives the twin as it was.

The file has three parts:

    profile:   keys of the instrument profile, replaced (EHT and magnification ranges, apertures, store resolutions,
               scan-rate dwell times, detectors, stage ranges and speeds, z_top_mm, ...)
    api:       how the SmartSEM Remote API answers where the twin answered differently (units such as AP_FRAME_TIME in
               ms, state texts such as "Idle", names the twin did not know, limits, magnification range against WD)
    response:  what the controls do to the picture (beam shift, stigmator, aperture and stigmator centring, scan and
               stage rotation, stage errors, brightness / contrast, detector signal, drift, probe current, focus)

A part, or a key inside `response`, can be switched off with `enabled: false`.
"""

import copy
import math
import os
from pathlib import Path

import yaml

OFF = ("off", "0", "none", "false", "no")


def disabled():
    return os.environ.get("SEM_TWIN_CALIBRATION", "").strip().lower() in OFF


def file_for(profile):
    """Path of the calibration file a profile names (None: none, missing, or switched off)."""
    if disabled():
        return None
    name = profile.get("calibration")
    if not name:
        return None
    p = Path(str(name)).expanduser()
    if not p.is_absolute():
        p = Path(profile.get("_file", ".")).resolve().parent / p
    return p if p.exists() else None


def load(path):
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    cal = dict(raw.get("calibration") or {})
    for part in ("profile", "api", "response"):
        v = cal.get(part)
        if isinstance(v, dict) and v.get("enabled") is False:
            cal[part] = {}
    resp = dict(cal.get("response") or {})
    cal["response"] = {k: v for k, v in resp.items() if not (isinstance(v, dict) and v.get("enabled") is False)}
    cal["file"] = str(path)
    return cal


def merge(base, over):
    """base with every key of over replaced (dicts merged key by key)."""
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def apply(profile):
    """The profile with its calibration applied; profile['_calibration'] holds the file's api / response parts."""
    p = file_for(profile)
    if p is None:
        profile["_calibration"] = {}
        return profile
    cal = load(p)
    over = {k: v for k, v in (cal.get("profile") or {}).items() if k != "enabled"}
    out = merge(profile, over)
    _start_in_focus(out, over)
    out["_calibration"] = cal
    return out


def _start_in_focus(out, over):
    """A measured z_top_mm moves the specimen's focus: without this the twin would start at the profile's WD with the
    specimen far out of focus (GeminiSEM 500: z_top 47.3 mm and home z 35 mm put focus at 12.3 mm, the WD stays 5 mm).
    Unless the calibration sets them itself, put the home z where the profile's WD is in focus (inside the stage's z
    range) and start at the WD that is then in focus."""
    st, ob = out.get("stage") or {}, out.get("objective") or {}
    if "z_top_mm" not in (over.get("stage") or {}) or "z_mm" in ((over.get("stage") or {}).get("home") or {}):
        return
    if "default_wd_mm" in (over.get("objective") or {}) or "home" not in st or "default_wd_mm" not in ob:
        return
    lo, hi = (st.get("z_mm") or [-1e9, 1e9])[:2]
    z = min(max(float(st["z_top_mm"]) - float(ob["default_wd_mm"]), float(lo)), float(hi))
    st["home"] = dict(st["home"], z_mm=round(z, 4))
    ob["default_wd_mm"] = round(float(st["z_top_mm"]) - z, 4)


def interp(x, xs, ys):
    """Piecewise-linear interpolation, held constant outside."""
    pts = sorted(zip((float(a) for a in xs), (float(b) for b in ys)))
    if not pts:
        return None
    if x <= pts[0][0]:
        return pts[0][1]
    if x >= pts[-1][0]:
        return pts[-1][1]
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        if x0 <= x <= x1:
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0) if x1 > x0 else y0
    return pts[-1][1]


def mat(v, default):
    """A 2 x 2 matrix from the file (or the default)."""
    if v is None:
        return default
    return [[float(v[0][0]), float(v[0][1])], [float(v[1][0]), float(v[1][1])]]


def summary(profile):
    cal = profile.get("_calibration") or {}
    if not cal:
        return {"active": False, "why": "SEM_TWIN_CALIBRATION=off" if disabled() else
                "the instrument profile names no calibration file (or it is missing)"}
    out = {k: v for k, v in cal.items()}
    out["active"] = True
    return out
