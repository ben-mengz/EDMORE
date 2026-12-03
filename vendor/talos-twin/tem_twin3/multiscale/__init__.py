"""
Multiscale specimens for the TEM twin: arbitrary composite samples that look like a complete 3 mm TEM specimen
(grid, support, particles, crystals, polycrystals, amorphous films, defects) while atomic-resolution wave functions
are only computed for a window of 1.3 × the current field of view.

    from tem_twin3 import multiscale as ms
    sp = ms.build("MgO_cubes_on_lacey")              # or a spec dict, see ms.EXAMPLES and specimen.py
    tem = ms.VirtualTEM(sp)                          # stand-alone microscope (no twin page needed)
    tem.move_to(10_000, 2_000); tem.field_nm = 100
    img = tem.image(n=1024, defocus_nm=-50)["image"]

    ms.activate(sp)                                  # the running twin (AutoScript, workbench, MCP) now images sp
    ms.deactivate()

Revisiting a position always gives the same specimen: everything is derived from the seed and the position.
"""
from .materials import material, builtin_cifs, fetch_cod, search_cod, AMORPHOUS
from .specimen import Specimen, build, EXAMPLES
from .engine import Engine
from .virtual import VirtualTEM
from .wave import default_optics, scherzer_nm
from .twin_bridge import activate, deactivate, active, current, status

__all__ = ["material", "builtin_cifs", "fetch_cod", "search_cod", "AMORPHOUS", "Specimen", "build", "EXAMPLES", "Engine",
           "VirtualTEM", "default_optics", "scherzer_nm", "activate", "deactivate", "active", "current", "status"]
