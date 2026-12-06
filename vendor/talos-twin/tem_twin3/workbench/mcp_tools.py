"""
Workbench functions as MCP tools, and the twin's MCP tool code edited in the Workbench.

The same file is in tem_twin3/workbench and sem_twin/workbench; it only uses this package's own modules.

Expose a function to MCP
    Tick "Expose to MCP" on a function in the Workbench (saved in <your functions folder>/mcp_tools.json), or register
    it with @function(..., mcp=True). The twin's MCP server then offers it as its own tool, named wb_<function id>,
    with the function's parameters and description. The server re-reads the functions whenever a client lists or
    calls tools, so a tick, an edit or a new function needs no restart of the server. A client that has already
    listed the tools (the assistant lists them when it starts) sees the change when it lists them again.

The MCP tools tab
    The MCP server runs the twin's mcp_server.py, or the person's edited copy of it (the app sets
    <TWIN>_MCP_EDIT to that copy's path). The Workbench reads and saves that copy; the app sees the new file and
    restarts the MCP server, and writes how that went next to the copy (<copy>.status.json).
"""

import ast
import contextlib
import inspect
import json
import os
import re
import time
from pathlib import Path
from typing import Annotated, Optional

from .registry import user_dir

PREFIX = "wb_"
EXPOSED_FILE = "mcp_tools.json"
KINDS = {"bool": bool, "int": int, "float": float}


# ----------------------------------------------------------------------------- which functions are exposed
def exposed_path():
    return user_dir() / EXPOSED_FILE


def read_exposed():
    """Ids ticked in the Workbench."""
    try:
        data = json.loads(exposed_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    return {str(x) for x in (data.get("expose") or [])} if isinstance(data, dict) else set()


def set_exposed(fid, on):
    ids = read_exposed()
    (ids.add if on else ids.discard)(str(fid))
    path = exposed_path()
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"expose": sorted(ids)}, indent=1) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    return ids


def is_exposed(info, ids=None):
    return bool(getattr(info, "mcp", False)) or info.id in (read_exposed() if ids is None else ids)


def tool_name(fid):
    return (PREFIX + re.sub(r"[^A-Za-z0-9_]", "_", fid))[:64]


# ----------------------------------------------------------------------------- running a function for MCP
def run(registry, info, params, scope, lock, quiet=contextlib.nullcontext, writable=lambda: None):
    """Run one Workbench function like the Workbench does and return its output for an MCP client: tables, text,
    log, plots and image summaries, and under "_pictures" the images as PNG (base64), which as_mcp() turns into MCP
    image blocks (so they reach the assistant's Data panel). scope has client() and is_twin()."""
    from .context import Context
    from .server import Job, _coerce
    params = params or {}
    if info.category not in ("Analysis", "Detectors") or info.danger:     # read-only servers: analysis only
        writable()
    kw = {p["name"]: _coerce(p, params[p["name"]]) for p in info.params if params.get(p["name"]) is not None}
    job = Job(info.id, kw)
    with lock, quiet():
        ctx = Context(job, scope, registry)
        if info.twin_only and not scope.is_twin():
            raise RuntimeError("This function needs the digital twin.")
        ctx.emit_result(info.fn(ctx, **kw))
    out = {"function": info.name, "log": [], "tables": [], "text": [], "images": [], "plots": [], "_pictures": []}
    for it in job.items:
        kind = it["type"]
        if kind == "log":
            out["log"].append(it["text"])
        elif kind == "table":
            out["tables"].append({"title": it["title"], "rows": it["rows"]})
        elif kind == "text":
            out["text"].append(it["text"])
        elif kind == "image":
            out["images"].append({"title": it["title"], **it.get("info", {})})
            if it.get("png"):
                out["_pictures"].append(it["png"])
        elif kind == "plot":
            out["plots"].append({"title": it["title"], "x": it["x"][:200],
                                 "series": [{"label": s["label"], "y": s["y"][:200]} for s in it["series"]]})
    return out


def as_mcp(out):
    """A run() result as an MCP tool result: the JSON, then every image as an image block. Every picture a
    Workbench function makes goes out as an image block: the assistant's workspace keeps image blocks in its
    Data panel, so no image of a Workbench tool is left out of it."""
    pictures = out.pop("_pictures", [])
    if not pictures:
        return out
    import base64
    from fastmcp.utilities.types import Image
    return [json.dumps(out, default=str)] + [Image(data=base64.b64decode(p), format="png") for p in pictures]


# ----------------------------------------------------------------------------- exposed functions as tools
def _annotation(p):
    from pydantic import Field
    base = KINDS.get(p["kind"], str)
    choices = p.get("choices")
    help_ = " ".join(x for x in (p.get("help") or "", ("unit: " + p["unit"]) if p.get("unit") else "",
                                 ("one of: " + ", ".join(map(str, choices))) if isinstance(choices, (list, tuple)) else "") if x)
    return Annotated[Optional[base], Field(description=help_ or p.get("label") or p["name"])]


def _default(p):
    d = p.get("default")
    return d if d is None or isinstance(d, (bool, int, float, str)) else None


def make_tool(info, call):
    """A FastMCP tool for one Workbench function; call(fid, params) runs it."""
    from fastmcp.tools import Tool
    params = [inspect.Parameter(p["name"], inspect.Parameter.KEYWORD_ONLY, default=_default(p), annotation=_annotation(p))
              for p in info.params if p["name"].isidentifier()]

    def fn(**kw):
        return as_mcp(call(info.id, kw))
    fn.__name__ = tool_name(info.id)
    fn.__signature__ = inspect.Signature(params)                  # a dict, or [JSON, images...]
    fn.__annotations__ = {p.name: p.annotation for p in params}
    doc = (info.doc or info.name).strip()
    description = "Workbench function %r (%s, id %s). %s" % (info.name, info.category, info.id, doc)
    read_only = info.category in ("Analysis", "Detectors") and not info.danger
    return Tool.from_function(fn, name=tool_name(info.id), description=description[:2000],
                              annotations={"readOnlyHint": read_only, "destructiveHint": bool(info.danger)})


def _fingerprint(info):
    return json.dumps([info.name, info.category, info.doc, info.danger,
                       [[p["name"], p["kind"], _default(p), p.get("help"), p.get("unit"),
                         p.get("choices") if isinstance(p.get("choices"), (list, tuple)) else None] for p in info.params]],
                      default=str, sort_keys=True)


class Exposer:
    """Keeps the MCP server's wb_* tools in step with the exposed Workbench functions."""

    def __init__(self, mcp, registry, call):
        self.mcp, self.registry, self.call = mcp, registry, call   # registry() returns a freshly loaded Registry
        self.current = {}                                           # tool name -> fingerprint
        self.errors = []

    def sync(self):
        reg = self.registry()
        ids = read_exposed()
        want = {tool_name(i.id): i for i in reg.functions.values() if is_exposed(i, ids)}
        provider = self.mcp.local_provider
        for name in [n for n in self.current if n not in want or self.current[n] != _fingerprint(want[n])]:
            with contextlib.suppress(Exception):
                provider.remove_tool(name)
            del self.current[name]
        self.errors = []
        for name, info in want.items():
            if name in self.current:
                continue
            try:
                provider.add_tool(make_tool(info, self.call))
                self.current[name] = _fingerprint(info)
            except Exception as ex:                     # one function that cannot be a tool does not stop the rest
                self.errors.append({"id": info.id, "error": str(ex)})
        return sorted(self.current)

    def middleware(self):
        from fastmcp.server.middleware import Middleware
        exposer = self

        class SyncWorkbenchTools(Middleware):
            async def on_list_tools(self, context, call_next):
                with contextlib.suppress(Exception):
                    exposer.sync()
                return await call_next(context)

            async def on_call_tool(self, context, call_next):
                name = getattr(context.message, "name", "")
                if name.startswith(PREFIX):
                    with contextlib.suppress(Exception):
                        exposer.sync()
                return await call_next(context)
        return SyncWorkbenchTools()


# ----------------------------------------------------------------------------- the MCP tools tab
def edit_path(env):
    p = os.environ.get(env, "").strip()
    return Path(p) if p else None


def status_path(path):
    return path.with_name(path.name + ".status.json")


def source(original, env):
    """The code the MCP server runs: the edited copy if there is one, else the twin's own mcp_server.py."""
    path = edit_path(env)
    edited = bool(path and path.is_file())
    use = path if edited else Path(original)
    return {"source": use.read_text(encoding="utf-8"), "edited": edited, "path": str(use), "original": str(original),
            "editable": path is not None, "status": read_status(path)}


def read_status(path):
    if not path:
        return None
    try:
        return json.loads(status_path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def server_log(env, limit=20000):
    """The MCP server's output (print(), errors), which the app writes next to the copy."""
    path = edit_path(env)
    try:
        return {"log": path.with_name(path.name + ".log").read_text(encoding="utf-8", errors="replace")[-limit:]} if path else {"log": ""}
    except OSError:
        return {"log": ""}


def save(text, env):
    path = edit_path(env)
    if path is None:
        return {"saved": False, "error": "Only the app can save MCP tool code (it restarts the MCP server)."}
    if not isinstance(text, str) or not text.strip() or len(text) > 2_000_000:
        return {"saved": False, "error": "The code is empty or too large."}
    try:
        ast.parse(text)
    except SyntaxError as e:
        return {"saved": False, "error": "Syntax error, not saved. Line %s: %s\n%s" % (e.lineno, e.msg, (e.text or "").rstrip())}
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)
    return {"saved": True, "path": str(path), "time": time.time()}


def reset(env):
    path = edit_path(env)
    if path is None:
        return {"saved": False, "error": "Only the app can reset the MCP tool code."}
    with contextlib.suppress(FileNotFoundError):
        path.unlink()
    return {"saved": True, "time": time.time()}


def mcp_url(env):
    return os.environ.get(env, "").strip()


def _client_call(url, op, tool=None, args=None, timeout=900):
    import asyncio
    from fastmcp import Client

    async def go():
        async with Client(url, timeout=timeout) as c:
            if op == "list":
                return [{"name": t.name, "description": t.description or "",
                         "schema": getattr(t, "input_schema", None) or t.inputSchema, "workbench": t.name.startswith(PREFIX)} for t in await c.list_tools()]
            r = await c.call_tool(tool, args or {}, raise_on_error=False)
            parts = []
            for b in r.content or []:
                parts.append({"type": "text", "text": b.text} if getattr(b, "type", "") == "text"
                             else {"type": getattr(b, "type", "?"), "mime": getattr(b, "mimeType", "")})
            return {"ok": not r.is_error, "content": parts, "data": _plain(r.structured_content)}
    return asyncio.run(go())


def _plain(x):
    try:
        json.dumps(x)
        return x
    except TypeError:
        return str(x)


def list_tools(env):
    url = mcp_url(env)
    if not url:
        return {"ok": False, "error": "No MCP server is known to this Workbench (start it from the app)."}
    try:
        return {"ok": True, "url": url, "tools": _client_call(url, "list")}
    except Exception as ex:
        return {"ok": False, "url": url, "error": "The MCP server does not answer: %s" % ex}


def call_tool(env, tool, args):
    url = mcp_url(env)
    if not url:
        return {"ok": False, "error": "No MCP server is known to this Workbench."}
    if not isinstance(tool, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", tool):
        return {"ok": False, "error": "Choose a tool."}
    if not isinstance(args, dict):
        return {"ok": False, "error": "Arguments must be a JSON object."}
    try:
        return _client_call(url, "call", tool, args)
    except Exception as ex:
        return {"ok": False, "error": str(ex)}
