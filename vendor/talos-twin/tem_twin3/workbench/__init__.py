"""TEM Workbench: every microscope function as an editable Python script (see server.py and registry.py)."""
from .registry import function, Param
from .context import Context, Stopped

__all__ = ["function", "Param", "Context", "Stopped"]
