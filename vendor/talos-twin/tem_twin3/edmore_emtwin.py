"""EDMORE's own emtwin (vendor/emtwin), for the TEM twin: ``edmore_emtwin.load()`` returns the package."""
import importlib.util
from pathlib import Path

_LOADER = Path(__file__).resolve().parents[2] / "emtwin" / "edmore_emtwin.py"   # vendor/emtwin/edmore_emtwin.py


def load():
    spec = importlib.util.spec_from_file_location("_edmore_emtwin_loader", _LOADER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.load()
