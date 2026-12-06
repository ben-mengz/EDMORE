"""
SEM Workbench: a browser GUI in which every microscope function is a Python script you can read, edit and run.

    python -m sem_twin.workbench                              # the twin on this computer (EM API port 8300)
    python -m sem_twin.workbench --host 10.0.0.5 --port 8300  # a twin on another computer
    python -m sem_twin.workbench --microscope                 # the GeminiSEM: CZ.EMApiCtrl.1 on this PC

The workbench is an ordinary SmartSEM Remote API client: every function controls the microscope through
Get / Set / Execute / Grab / MoveStage, so the same scripts run on the twin and on the instrument.
`python -m sem_twin` starts it automatically next to the twin (http://127.0.0.1:8320).
"""

import argparse
import base64
import itertools
import json
import logging
import threading
import time
import traceback
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .context import Context, Stopped, _jsonable, grab_frame, to_png
from . import mcp_tools
from .registry import Registry, new_plugin, plugin_dirs, user_dir

log = logging.getLogger("sem_twin.workbench")
PAGE = Path(__file__).resolve().parent / "web" / "workbench.html"
MCP_ORIGINAL = Path(__file__).resolve().parent.parent / "mcp_server.py"   # the twin's own MCP tools
MCP_EDIT_ENV, MCP_URL_ENV = "SEM_TWIN_MCP_EDIT", "SEM_TWIN_MCP_URL"    # set by the app: the edited copy and the MCP server's URL


# ----------------------------------------------------------------------------- microscope connection
class Scope:
    """One shared API control; calls are serialised with a lock (a job holds it while it runs)."""

    def __init__(self, host, port, microscope=False, page_url=None):
        self.host, self.port, self.microscope, self.page_url = host, port, microscope, page_url
        self.lock = threading.RLock()
        self._m = None
        self._twin = None

    def client(self):
        if self._m is not None:
            return self._m
        if self.microscope:
            # Microscopy Hackathon app: the digital twin only (PROVENANCE.md).
            raise RuntimeError("This app has only the SEM digital twin.")
        from sem_twin.client import EmApiCtrl
        m = EmApiCtrl(self.host, self.port)
        code = m.InitialiseRemoting()
        if code != 0:
            raise ConnectionError("InitialiseRemoting returned %s" % code)
        self._m, self._twin = m, None
        return m

    def drop(self):
        m, self._m = self._m, None
        if m is not None:
            try:
                m.ClosingControl()
            except Exception:
                pass

    def is_twin(self):
        if self._twin is None:
            try:
                self.client().TwinStatus()
                self._twin = True
            except Exception:
                self._twin = False
        return self._twin

    @property
    def label(self):
        return "CZ.EMApiCtrl.1 (this PC)" if self.microscope else "%s:%d" % (self.host, self.port)


# ----------------------------------------------------------------------------- jobs
class Job:
    _ids = itertools.count(1)

    def __init__(self, fid, params):
        self.id = next(self._ids)
        self.fid, self.params = fid, params
        self.state = "queued"
        self.items = []
        self.error = None
        self.stop = False
        self.progress = None
        self.t0 = time.time()
        self.t1 = None

    def add(self, item):
        item["t"] = round(time.time() - self.t0, 2)
        self.items.append(item)

    def view(self, since=0):
        return {"id": self.id, "function": self.fid, "state": self.state, "items": self.items[since:],
                "n": len(self.items), "error": self.error, "progress": self.progress,
                "seconds": round((self.t1 or time.time()) - self.t0, 1)}


def _coerce(p, v):
    if v is None or v == "":
        return None if p["kind"] not in ("str", "text") else ""
    k = p["kind"]
    if k == "bool":
        return v if isinstance(v, bool) else str(v).lower() in ("1", "true", "yes", "on")
    if k == "int":
        return int(float(v))
    if k == "float":
        return float(v)
    if k == "choice":
        for c in (p.get("choices") or []):
            if str(c) == str(v):
                return c
        return v
    return str(v)


class Workbench:
    def __init__(self, host="127.0.0.1", port=8300, web_port=8320, microscope=False, page_url=None):
        self.port = web_port
        self.scope = Scope(host, port, microscope, page_url)
        self.registry = Registry().load()
        self.jobs = {}
        self.status_cache = {"connected": False}

    def tree(self):
        ctx = None
        if self.scope.lock.acquire(blocking=False):
            try:
                ctx = Context(Job("-", {}), self.scope, self.registry)
                ctx.m
            except Exception:
                ctx = None
            finally:
                self.scope.lock.release()
        tree, ids = self.registry.tree(ctx), mcp_tools.read_exposed()
        for c in tree:                                   # "Expose to MCP": ticked here or @function(..., mcp=True)
            for fn in c["functions"]:
                fn["exposed"] = bool(fn.get("mcp")) or fn["id"] in ids
                fn["tool"] = mcp_tools.tool_name(fn["id"])
        return {"tree": tree, "errors": self.registry.errors, "dirs": [str(d) for d in plugin_dirs()],
                "user_dir": str(user_dir()), "mcp_url": mcp_tools.mcp_url(MCP_URL_ENV)}

    def run(self, fid, params):
        info = self.registry.functions.get(fid)
        if info is None:
            raise KeyError("no function %s" % fid)
        kw = {}
        for p in info.params:
            if p["name"] in params:
                kw[p["name"]] = _coerce(p, params[p["name"]])
        job = Job(fid, kw)
        self.jobs[job.id] = job
        for old in sorted(self.jobs)[:-30]:
            if self.jobs[old].state not in ("running", "queued"):
                del self.jobs[old]

        def work():
            with self.scope.lock:
                job.state = "running"
                job.t0 = time.time()
                ctx = Context(job, self.scope, self.registry)
                try:
                    if info.twin_only and not self.scope.is_twin():
                        raise RuntimeError("This function needs the digital twin; the connected control is a real microscope.")
                    r = info.fn(ctx, **kw)
                    ctx.emit_result(r)
                    job.state = "done"
                except Stopped as ex:
                    job.state, job.error = "stopped", str(ex)
                except ConnectionError as ex:
                    self.scope.drop()
                    job.state, job.error = "error", "connection lost: %s" % ex
                except Exception as ex:
                    job.state = "error"
                    tb = traceback.extract_tb(ex.__traceback__)
                    where = [f for f in tb if f.filename == str(info.file) or "plugins" in f.filename]
                    loc = (" (%s, line %d)" % (Path(where[-1].filename).name, where[-1].lineno)) if where else ""
                    job.error = "%s: %s%s" % (type(ex).__name__, ex, loc)
                    job.add({"type": "traceback", "text": traceback.format_exc(limit=-6)})
                finally:
                    job.t1 = time.time()
        threading.Thread(target=work, daemon=True).start()
        return job

    def status(self):
        if not self.scope.lock.acquire(blocking=False):
            return dict(self.status_cache, busy=True)
        try:
            m = self.scope.client()
            st = {"connected": True, "busy": False, "host": self.scope.label, "twin": self.scope.is_twin(),
                  "page": self.scope.page_url}

            def g(n):
                code, v = m.Get(n, 0)
                return v if code == 0 else None
            st["kv"] = round(float(g("AP_MANUALKV") or 0) / 1e3, 3)
            st["runup"] = g("DP_RUNUPSTATE")
            st["mag"] = round(float(g("AP_MAG") or 0))
            st["wd_mm"] = round(float(g("AP_WD") or 0) * 1e3, 4)
            st["iprobe_pa"] = round(float(g("AP_IPROBE") or 0) * 1e12, 1)
            st["aperture_um"] = round(float(g("AP_APERTURESIZE") or 0) * 1e6, 1)
            st["detector"] = g("DP_DETECTOR_TYPE")
            st["stig"] = [round(float(g("AP_STIG_X") or 0), 2), round(float(g("AP_STIG_Y") or 0), 2)]
            p = m.GetStagePosition()
            st["stage"] = {"x_mm": round(p[1] * 1e3, 4), "y_mm": round(p[2] * 1e3, 4), "z_mm": round(p[3] * 1e3, 3),
                           "t": round(p[4], 1)}
            st["frozen"] = g("DP_FROZEN")
            self.status_cache = st
            return st
        except Exception as ex:
            self.scope.drop()
            self.status_cache = {"connected": False, "error": str(ex), "host": self.scope.label}
            return self.status_cache
        finally:
            self.scope.lock.release()

    def with_scope(self, fn, blocking=True, timeout=30):
        if not self.scope.lock.acquire(blocking=blocking, timeout=timeout if blocking else -1):
            return None
        try:
            return fn(self.scope.client())
        except ConnectionError:
            self.scope.drop()
            raise
        finally:
            self.scope.lock.release()

    def live(self, width=512):
        """Live frame as PNG: the twin's fast view, or a fast frame through Grab on the microscope."""
        if not self.scope.lock.acquire(blocking=False):
            return None
        try:
            m = self.scope.client()
            if self.scope.is_twin():
                return base64.b64decode(m.TwinAcquire(int(width))["png_b64"])
            img, _ = grab_frame(m, scan_rate=2, store=1)
            return to_png(img, raw8=True)
        except Exception:
            self.scope.drop()
            return None
        finally:
            self.scope.lock.release()


# ----------------------------------------------------------------------------- HTTP
def make_handler(wb):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, body, ctype="application/json"):
            if not isinstance(body, (bytes, bytearray)):
                body = json.dumps(_jsonable(body)).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _local_origin(self):
            o = self.headers.get("Origin")
            if not o or o == "null":
                return True
            origin = urlparse(o)
            if origin.netloc == self.headers.get("Host"):
                return True
            return (origin.hostname or "") in ("127.0.0.1", "localhost", "::1")

        def _body(self):
            n = int(self.headers.get("Content-Length") or 0)
            return json.loads(self.rfile.read(n) or b"{}")

        def do_GET(self):
            u = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            try:
                if u.path in ("/", "/index.html"):
                    return self._send(200, PAGE.read_bytes(), "text/html; charset=utf-8")
                if u.path in ("/twin", "/twin/") and wb.scope.page_url:
                    self.send_response(302)
                    self.send_header("Location", wb.scope.page_url)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if u.path.startswith("/vendor/"):
                    f = (PAGE.parent / "vendor" / Path(u.path).name)
                    if f.is_file():
                        ctype = {".js": "text/javascript", ".css": "text/css"}.get(f.suffix, "text/plain")
                        return self._send(200, f.read_bytes(), ctype + "; charset=utf-8")
                if u.path == "/api/mcp/source":           # the MCP tools tab: the code the MCP server runs
                    return self._send(200, mcp_tools.source(MCP_ORIGINAL, MCP_EDIT_ENV))
                if u.path == "/api/mcp/log":
                    return self._send(200, mcp_tools.server_log(MCP_EDIT_ENV))
                if u.path == "/api/mcp/tools":
                    return self._send(200, mcp_tools.list_tools(MCP_URL_ENV))
                if u.path == "/api/functions":
                    if q.get("reload"):
                        wb.registry.load()
                    return self._send(200, wb.tree())
                if u.path == "/api/file":
                    p = Path(q["path"]).resolve()
                    return self._send(200, {"path": str(p).replace("\\", "/"), "text": p.read_text(encoding="utf-8"),
                                            "editable": wb.registry.editable(p), "mtime": p.stat().st_mtime})
                if u.path == "/api/job":
                    j = wb.jobs.get(int(q["id"]))
                    return self._send(200, j.view(int(q.get("since", 0))) if j else {"error": "no such job"})
                if u.path == "/api/status":
                    return self._send(200, wb.status())
                if u.path == "/api/align/steps":
                    from .alignment_tabs import step_tabs
                    return self._send(200, {"steps": step_tabs()})
                if u.path == "/api/align/values":
                    from .alignment_tabs import read_values
                    keys = [k for k in q.get("keys", "").split(",") if k] or None
                    v = wb.with_scope(lambda m: read_values(m, keys), blocking=False)
                    return self._send(200, {"busy": v is None, "values": v or {}})
                if u.path == "/api/align/saved":
                    from .. import alignment_store as store
                    return self._send(200, {"saved": store.list_saved(), "dir": str(store.ALIGN_DIR),
                                            "groups": list(store.GROUPS)})
                if u.path == "/api/live":
                    r = wb.live(int(float(q.get("width", 512))))
                    return self._send(200, r, "image/png") if r else self._send(204, b"", "image/png")
                return self._send(404, {"error": "not found"})
            except Exception as ex:
                return self._send(500, {"error": "%s: %s" % (type(ex).__name__, ex)})

        def do_POST(self):
            u = urlparse(self.path)
            if not self._local_origin():
                return self._send(403, {"error": "requests from other web sites are refused"})
            try:
                b = self._body()
                if u.path == "/api/mcp/expose":
                    if b.get("id") not in wb.registry.functions:
                        return self._send(400, {"error": "no such function"})
                    mcp_tools.set_exposed(b["id"], bool(b.get("on")))
                    return self._send(200, {"ok": True, "tool": mcp_tools.tool_name(b["id"])})
                if u.path == "/api/mcp/source":
                    return self._send(200, mcp_tools.save(b.get("source"), MCP_EDIT_ENV))
                if u.path == "/api/mcp/reset":
                    return self._send(200, mcp_tools.reset(MCP_EDIT_ENV))
                if u.path == "/api/mcp/call":
                    return self._send(200, mcp_tools.call_tool(MCP_URL_ENV, b.get("tool"), b.get("args", {})))
                if u.path == "/api/run":
                    job = wb.run(b["id"], b.get("params", {}))
                    return self._send(200, {"job": job.id})
                if u.path == "/api/stop":
                    j = wb.jobs.get(int(b["job"]))
                    if j:
                        j.stop = True
                    return self._send(200, {"ok": True})
                if u.path == "/api/file":
                    p = Path(b["path"]).resolve()
                    if not wb.registry.editable(p):
                        return self._send(403, {"error": "This file is not a workbench script and cannot be edited here."})
                    try:
                        compile(b["text"], str(p), "exec")
                    except SyntaxError as ex:
                        return self._send(200, {"ok": False, "error": "Syntax error, line %s: %s" % (ex.lineno, ex.msg),
                                                "line": ex.lineno})
                    p.write_text(b["text"], encoding="utf-8")
                    wb.registry.load()
                    return self._send(200, {"ok": True, "errors": wb.registry.errors})
                if u.path == "/api/new":
                    path, fid = new_plugin(b.get("title") or "My function", b.get("category") or "Analysis",
                                           b.get("kind", "function"))
                    wb.registry.load()
                    return self._send(200, {"path": str(path).replace("\\", "/"), "id": fid})
                if u.path.startswith("/api/align/"):
                    from .. import alignment_store as store
                    from .alignment_tabs import nudge
                    act = u.path.rsplit("/", 1)[1]
                    if act == "nudge":
                        v = wb.with_scope(lambda m: nudge(m, b["key"], float(b.get("dx", 0)), float(b.get("dy", 0)),
                                                          bool(b.get("absolute"))))
                        return self._send(200, {"value": v})
                    if act == "save":
                        path, d = wb.with_scope(lambda m: store.save(m, b["name"], b.get("note", ""),
                                                                     bool(b.get("include_z", True)), b.get("results")))
                        return self._send(200, {"ok": True, "file": path})
                    if act == "load":
                        logs = []
                        try:
                            done, warn = wb.with_scope(lambda m: store.load(m, b["name"], b.get("groups") or None,
                                                                            logs.append, bool(b.get("force"))))
                        except RuntimeError as ex:
                            return self._send(200, {"ok": False, "error": str(ex)})
                        return self._send(200, {"ok": True, "loaded": done, "warning": warn})
                    if act == "startup":
                        store.set_startup(b.get("name"))
                        return self._send(200, {"ok": True})
                    if act == "delete":
                        store.delete(b["name"])
                        return self._send(200, {"ok": True})
                if u.path == "/api/connect":
                    wb.scope.drop()
                    wb.scope.host, wb.scope.port = b.get("host", wb.scope.host), int(b.get("port", wb.scope.port))
                    return self._send(200, wb.status())
                return self._send(404, {"error": "not found"})
            except Exception as ex:
                return self._send(500, {"error": "%s: %s" % (type(ex).__name__, ex)})
    return H


def serve(host="127.0.0.1", port=8320, scope_host="127.0.0.1", scope_port=8300, open_browser=True, microscope=False,
          page_url=None):
    wb = Workbench(scope_host, scope_port, port, microscope, page_url)
    httpd = ThreadingHTTPServer((host, port), make_handler(wb))
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    url = "http://%s:%d/" % ("127.0.0.1" if host in ("0.0.0.0", "") else host, port)
    log.info("Workbench: %s (%d functions; %s)", url, len(wb.registry.functions), wb.scope.label)
    for e in wb.registry.errors:
        log.warning("Workbench plugin error in %s:\n%s", e["file"], e["error"])
    if open_browser:
        webbrowser.open(url)
    return wb, httpd, url


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m sem_twin.workbench", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="127.0.0.1", help="twin EM API server")
    ap.add_argument("--port", type=int, default=8300, help="twin EM API port")
    ap.add_argument("--microscope", action="store_true", help="use CZ.EMApiCtrl.1 on this PC (the GeminiSEM)")
    ap.add_argument("--web-host", default="127.0.0.1", help="workbench interface; 0.0.0.0 exposes Python execution")
    ap.add_argument("--web-port", type=int, default=8320)
    ap.add_argument("--no-browser", action="store_true")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s", datefmt="%H:%M:%S")
    serve(host=a.web_host, port=a.web_port, scope_host=a.host, scope_port=a.port, open_browser=not a.no_browser,
          microscope=a.microscope)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
