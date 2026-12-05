"""Import EDMORE's own copy of emtwin (vendor/emtwin/emtwin), without installing it.

    import edmore_emtwin; emtwin = edmore_emtwin.load()

The twins find this file through their own location (vendor/<twin>/.. /emtwin). A pip-installed emtwin is used
instead only if the environment variable EDMORE_EMTWIN=installed is set.
"""
import importlib
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def load():
    """The emtwin package (EDMORE's copy unless EDMORE_EMTWIN=installed)."""
    if os.environ.get("EDMORE_EMTWIN", "").lower() != "installed":
        mod = sys.modules.get("emtwin")
        if mod is not None and Path(mod.__file__).resolve().parent.parent != HERE:
            raise ImportError("another emtwin (%s) is already imported; EDMORE uses its own copy in %s"
                              % (mod.__file__, HERE))
        if str(HERE) not in sys.path:
            sys.path.insert(0, str(HERE))
    return importlib.import_module("emtwin")


def path():
    return str(HERE)
