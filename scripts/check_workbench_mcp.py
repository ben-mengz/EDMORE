"""Check that Workbench functions become MCP tools, and the MCP tools tab's save and reset, for both twins (no twin needed).

    python scripts/check_workbench_mcp.py

Run it with the app's Python (it needs fastmcp). For tem_twin3 and sem_twin it loads a small plugin into an MCP server
built like the twin's (tem_twin3/workbench/mcp_tools.py, sem_twin/workbench/mcp_tools.py) and checks:
  - a function ticked "Expose to MCP" appears as wb_<id> with its parameters, runs, and goes when unticked
  - @function(..., mcp=True) exposes a function without the tick
  - a changed parameter changes the tool; a function whose file is deleted loses its tool
  - a function's images come back as MCP image blocks (the assistant's Data panel keeps image blocks)
  - the MCP tools tab: save refuses a syntax error, saves good code to <TWIN>_MCP_EDIT, reset deletes the copy
Prints PASS or FAIL per line and exits 1 on any failure.
"""
import asyncio
import importlib
import json
import os
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACKAGES = {"tem_twin3": ROOT / "vendor" / "talos-twin", "sem_twin": ROOT / "vendor" / "sem-twin"}
failures = []


def check(name, ok, detail=""):
    print(("PASS  " if ok else "FAIL  ") + name + (": " + str(detail) if detail and not ok else ""))
    if not ok:
        failures.append(name)


PLUGIN = '''from {pkg}.workbench import function, Param


@function("Analysis", "Add numbers", a=Param(1.5, help="first"), b=Param(2, unit="nm"))
def add(ctx, a=1.5, b=2):
    """Add two numbers."""
    return {{"sum": a + b}}


@function("Analysis", "Exposed in code", mcp=True)
def coded(ctx):
    return {{"ok": True}}


@function("Analysis", "Two pictures")
def pic(ctx):
    import numpy as np
    ctx.image(np.arange(64.0).reshape(8, 8), "ramp")
    ctx.image(np.eye(8), "diagonal")
    return {{"n": 2}}
'''


def run_package(pkg, src):
    from fastmcp import Client, FastMCP
    with tempfile.TemporaryDirectory() as tmp:
        plugins, tools = Path(tmp) / "plugins", Path(tmp) / "tools"
        plugins.mkdir()
        os.environ["TEM_TWIN_PLUGINS" if pkg == "tem_twin3" else "SEM_TWIN_PLUGINS"] = str(plugins)
        (plugins / "demo.py").write_text(PLUGIN.format(pkg=pkg))
        mcp_tools = importlib.import_module(pkg + ".workbench.mcp_tools")
        Registry = importlib.import_module(pkg + ".workbench.registry").Registry
        reg = Registry()

        class Scope:
            def client(self):
                raise RuntimeError("no microscope in this check")

            def is_twin(self):
                return True

        def call(fid, params):
            r = reg.load()
            return mcp_tools.run(r, r.functions[fid], params, Scope(), threading.RLock())

        server = FastMCP("check")
        server.add_middleware(mcp_tools.Exposer(server, reg.load, call).middleware())

        async def go():
            async with Client(server) as c:
                names = lambda ts: sorted(t.name for t in ts if t.name.startswith("wb_"))
                check(pkg + ": mcp=True exposes without a tick", names(await c.list_tools()) == ["wb_demo_coded"], names(await c.list_tools()))
                mcp_tools.set_exposed("demo.add", True)
                ts = {t.name: t for t in await c.list_tools()}
                check(pkg + ": a ticked function becomes wb_demo_add", "wb_demo_add" in ts, sorted(ts))
                props = (ts.get("wb_demo_add").inputSchema if "wb_demo_add" in ts else {}).get("properties", {})
                check(pkg + ": its parameters, defaults and help", props.get("a", {}).get("default") == 1.5 and
                      props.get("a", {}).get("description") == "first" and "nm" in props.get("b", {}).get("description", ""), props)
                r = await c.call_tool("wb_demo_add", {"a": 3, "b": 4})
                data = r.structured_content or json.loads(next(b.text for b in r.content if getattr(b, "type", "") == "text"))
                rows = data.get("tables", [{}])[0].get("rows", [])
                check(pkg + ": calling it runs the function", rows == [{"name": "sum", "value": 7.0}], r.structured_content)
                (plugins / "demo.py").write_text(PLUGIN.format(pkg=pkg).replace("a=Param(1.5", "a=Param(9.5"))
                ts = {t.name: t for t in await c.list_tools()}
                check(pkg + ": an edited parameter changes the tool", ts["wb_demo_add"].inputSchema["properties"]["a"]["default"] == 9.5)
                mcp_tools.set_exposed("demo.pic", True)
                r = await c.call_tool("wb_demo_pic", {})
                kinds = [getattr(b, "type", "") for b in r.content]
                check(pkg + ": a function's images come back as image blocks", kinds.count("image") == 2 and kinds[0] == "text", kinds)
                mcp_tools.set_exposed("demo.pic", False)
                mcp_tools.set_exposed("demo.add", False)
                check(pkg + ": unticked, the tool goes", names(await c.list_tools()) == ["wb_demo_coded"], names(await c.list_tools()))
                (plugins / "demo.py").unlink()
                check(pkg + ": a deleted function loses its tool", names(await c.list_tools()) == [], names(await c.list_tools()))
        asyncio.run(go())

        env = pkg.upper().replace("TEM_TWIN3", "TEM_TWIN") + "_MCP_EDIT"
        copy = tools / (pkg + "_mcp_server.py")
        os.environ[env] = str(copy)
        original = src / pkg / "mcp_server.py"
        s = mcp_tools.source(original, env)
        check(pkg + ": the tab shows the twin's own code first", not s["edited"] and s["source"] == original.read_text())
        bad = mcp_tools.save("def broken(:\n", env)
        check(pkg + ": a syntax error is not saved", not bad["saved"] and "Line 1" in bad["error"] and not copy.exists(), bad)
        good = mcp_tools.save("x = 1\n", env)
        check(pkg + ": good code is saved as the copy", good["saved"] and copy.read_text() == "x = 1\n", good)
        check(pkg + ": the tab then shows the copy", mcp_tools.source(original, env)["edited"])
        mcp_tools.reset(env)
        check(pkg + ": reset deletes the copy", not copy.exists())
        del os.environ[env]
        check(pkg + ": without the app nothing is saved", not mcp_tools.save("x = 2\n", env)["saved"])


def main():
    for pkg, src in PACKAGES.items():
        sys.path.insert(0, str(src))
        try:
            run_package(pkg, src)
        except Exception as ex:
            import traceback
            traceback.print_exc()
            check(pkg + ": ran", False, ex)
    print("%d failed" % len(failures) if failures else "all passed")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
