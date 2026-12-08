"""
Twin settings from a YAML file (twin_settings.yaml in the twin_3 folder, or --settings <file>).

Order of precedence: command-line options > the settings file > the defaults below. A missing file, or a missing
key in it, means the default. PyYAML is needed only when a file is present.

    from tem_twin3 import settings
    s = settings.get()                       # merged settings (dict)
    s["auto_align"]["beam_camera"]
"""

import copy
import logging
import os
from pathlib import Path

log = logging.getLogger("tem_twin.settings")

FILE_NAME = "twin_settings.yaml"
ENV = "TEM_TWIN_SETTINGS"                    # path of the settings file (set by --settings, read by every process)

DEFAULTS = {
    "server": {
        "host": "127.0.0.1",                 # 0.0.0.0 lets other computers connect
        "web_host": "127.0.0.1",             # workbench + WebSocket; separate opt-in for network access
        "autoscript_port": 7524,
        "link_port": 8777,
        "workbench": True,
        "workbench_port": 8780,
        "window": "browser",                 # browser | headless | none
        "mode": "both",                      # both | tem | stem
        "skin": "twin",                      # twin | jeol | hitachi | zeiss | tfs | nion | random (UI layout of the page)
        "minsize": "",                       # WxH: the page keeps this size (GUI-agent tests)
        "instrument": "talos_f200x",         # instrument profile in twin_3/instruments (name or path)
        "log_level": "info",                 # info | debug
        "beam_diameter_call": True,          # False: refuse optics.beam_diameter like a two-condenser server (Talos F200X)
        "licence_profile": "open",           # open: answer the JPD-licensed calls | real_talos: refuse them as the Talos
    },
    "startup": {
        "high_tension_kv": 200,              # 0, 120 or 200; 0 leaves the gun off
        "seed": 20260925,                    # hidden misalignment; "random" for a new column every start
        "drift": True,                       # specimen drift and lens hysteresis
        "projector_distortion": True,        # image rotation per magnification, barrel / spiral distortion
        "intensity_beam_shift_nm": 2000.0,   # beam displacement at the specimen per unit of intensity (0: none; auto: from the misalignment)
        "alignment_level": None,             # perfect | slight | realistic | poor | severe (None: the calibrated start)
        "column_stability": "slight",        # drift only, the misalignment stays: perfect | slight | realistic | poor | severe | start
        "misalignment": {},                  # overrides of the level's numbers (f, tau, bs, z0, ap, cax, creep, walk, therm, hyst, htDrift, gunDrift)
        "insert_holder": False,              # through the airlock, as the Specimen tab button
        "open_column_valves": False,         # waits for the column vacuum (Ready), needs the holder in
        "beam_on": False,                    # unblank after the valves are open
        "specimen": "default",               # "default" (Au on holey carbon) or a specimen as in twin.sample
    },
    "auto_align": {
        "camera": "BM-Ceta",                 # specimen images
        "beam_camera": "Flucam",             # focused spot, spread beam, diffraction central beam
        "cs_mm": 1.2,                        # objective spherical aberration
        "spot_exposure_s": 0.005,
        "spread_exposure_s": 0.02,
        "image_exposure_s": 0.2,
        "beam_size": "auto",                 # auto | diameter (optics.beam_diameter) | intensity (C2, two condensers)
        "pivot_parameters": "auto",          # auto (from get_available_parameters) or {x: [[el, par], [el, par]], y: ...}
        "apertures": {                       # µm, "none" or "as is"; used when a run is given no aperture plan
            "c2": "as is",
            "objective": "as is",
            "sa": "as is",
            "objective_at_high_mag": False,
        },
    },
    "exit_waves": {                          # exit-wave library (tem_twin3/exitwave.py)
        "hrtem_calc_path": "",               # folder with Prof. Koch's hrtem_calc.py (exercise1), if not importable
        "library": "",                       # stored waves; default: ~/tem_twin_data/exitwaves
    },
    "full_simulation": {                     # optional emtwin simulation (tem_twin3/fullsim.py); off unless asked for
        "emtwin_path": "",                   # empty: EDMORE's own emtwin (vendor/emtwin); else a development copy
        "configs_dir": "",                   # NeXus YAML files; default: twin_3/nexus
        "output_dir": "",                    # NeXus results; default: ~/tem_twin_data/fullsim
        "camera_size": 512,                  # BM-Ceta readout of the simulated frame (pixels)
        "coherence_modes": 5,                # energies of the partially coherent sum
        "specimen_extent_nm": 8.0,           # simulated specimen patch (MoS2 monolayer)
    },
}

_cache = {}


def default_path():
    """twin_3/twin_settings.yaml (the folder that holds the tem_twin3 package)."""
    return Path(__file__).resolve().parent.parent / FILE_NAME


def _merge(base, over, where=""):
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if k not in base:
            log.warning("settings: unknown key '%s%s' ignored", where, k)
            continue
        if isinstance(base[k], dict) and k not in ("specimen", "misalignment"):
            if not isinstance(v, dict):
                log.warning("settings: '%s%s' must be a section, ignored", where, k)
                continue
            out[k] = _merge(base[k], v, where + k + ".")
        else:
            out[k] = v
    return out


def load(path=None):
    """Settings from path (default: $TEM_TWIN_SETTINGS, else twin_3/twin_settings.yaml) merged onto DEFAULTS."""
    p = Path(path or os.environ.get(ENV) or default_path())
    if not p.is_file():
        if path or os.environ.get(ENV):
            log.warning("settings file %s not found: defaults used", p)
        return copy.deepcopy(DEFAULTS), None
    try:
        import yaml
    except ImportError:
        log.warning("settings file %s not read: PyYAML is not installed (pip install pyyaml); defaults used", p)
        return copy.deepcopy(DEFAULTS), None
    try:
        data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    except Exception as ex:
        log.warning("settings file %s not read (%s): defaults used", p, ex)
        return copy.deepcopy(DEFAULTS), None
    if not isinstance(data, dict):
        log.warning("settings file %s has no sections: defaults used", p)
        return copy.deepcopy(DEFAULTS), None
    return _merge(DEFAULTS, data), p


def get(reload=False):
    if reload or "s" not in _cache:
        _cache["s"], _cache["path"] = load()
    return _cache["s"]


def path():
    get()
    return _cache.get("path")


def aligner_defaults():
    """Keyword defaults for AutoAligner from the auto_align section."""
    a = get()["auto_align"]
    cs = float(a["cs_mm"]) * 1e-3
    try:                                            # in the twin's server: the instrument's column (NeXus) Cs
        from . import instrument
        col = instrument.current().get("column") or {}
        if col.get("cs_mm") is not None:
            cs = float(col["cs_mm"]) * 1e-3
    except Exception:
        pass
    return {"camera": a["camera"], "beam_camera": a["beam_camera"], "cs": cs,
            "spot_exposure": float(a["spot_exposure_s"]), "spread_exposure": float(a["spread_exposure_s"]),
            "image_exposure": float(a["image_exposure_s"]), "beam_size": str(a.get("beam_size") or "auto"),
            "pivot_parameters": a.get("pivot_parameters") or "auto"}


def aperture_choice():
    """The auto_align.apertures section, or None when every aperture is 'as is'."""
    ap = get()["auto_align"]["apertures"]
    if all(str(ap.get(k, "as is")).strip().lower() == "as is" for k in ("c2", "objective", "sa")) \
            and not ap.get("objective_at_high_mag"):
        return None
    return ap


if __name__ == "__main__":                   # python -m tem_twin3.settings [file]: the settings the twin would use
    import json
    import sys
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    s, p = load(sys.argv[1] if len(sys.argv) > 1 else None)
    print("Settings file:", p or "none (defaults)")
    print(json.dumps(s, indent=2))
