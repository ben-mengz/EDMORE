"""Check that the SEM Workbench's "Go to stub" and the MCP tool go_to_stub offer every stub of the specimen holder.

    python scripts/check_sem_stubs.py        (the app's Python)

The Workbench plugin once had its own list without "paper". Prints PASS or FAIL per line and exits 1 on any failure.
"""
import importlib.util
import sys
import typing
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "vendor" / "sem-twin"))
from sem_twin import specimen  # noqa: E402

stubs = {name: (x * 1e-3, y * 1e-3) for name, x, y, _r in specimen.STUBS}
spec = importlib.util.spec_from_file_location("sem_plugin_90", ROOT / "vendor/sem-twin/sem_twin/workbench/plugins/90_twin.py")
plugin = importlib.util.module_from_spec(spec)
spec.loader.exec_module(plugin)
from sem_twin import mcp_server  # noqa: E402
fn = getattr(mcp_server.go_to_stub, "fn", mcp_server.go_to_stub)
mcp_choices = set(typing.get_args(typing.get_type_hints(fn)["stub"]))

failures = 0
for name, ok in [("the holder has a paper stub", "paper" in stubs),
                 ("the holder has the 3-D stubs", {"spheres", "cubes", "fracture", "pollen"} <= set(stubs)),
                 ("Workbench Go to stub offers every stub at its x, y", plugin.STUBS == stubs),
                 ("MCP go_to_stub offers every stub", mcp_choices == set(stubs))]:
    print(("PASS  " if ok else "FAIL  ") + name)
    failures += not ok
sys.exit(1 if failures else 0)
