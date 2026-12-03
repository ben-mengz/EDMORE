"""Find emtwin (the ray tracer of the Koch group) without making it a hard install requirement of EDMORE.

Search order: an installed ``emtwin`` package, the folder in the ``EMTWIN_PATH`` environment variable, then the
``emtwin_koch`` folder of the ``vendor/tem-alignment-twin`` submodule of this repository.
"""
from __future__ import annotations

import importlib
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]


def load():
    try:
        return importlib.import_module("emtwin")
    except ImportError:
        pass
    candidates = [os.environ.get("EMTWIN_PATH"), REPO / "vendor" / "tem-alignment-twin" / "emtwin_koch"]
    for c in candidates:
        if c and (Path(c) / "emtwin" / "__init__.py").is_file():
            sys.path.insert(0, str(c))
            return importlib.import_module("emtwin")
    raise ImportError(
        "emtwin not found. Install it, set EMTWIN_PATH to the folder that contains the 'emtwin' package, "
        "or check out the vendor/tem-alignment-twin submodule (git submodule update --init).")
