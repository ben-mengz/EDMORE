"""
TEM Workbench: a browser GUI in which every microscope function is a Python script you can read, edit and run.

    python -m tem_twin3.workbench                          # connect to the twin on this computer (port 7524)
    python -m tem_twin3.workbench --host 10.0.0.5 --port 7521    # an AutoScript server on a real microscope PC

The workbench is an ordinary AutoScript client: every function controls the microscope through
TemMicroscopeClient calls, so the same scripts run on the twin and on the instrument. `python -m tem_twin3`
starts it automatically next to the twin (http://127.0.0.1:8780).
"""

import os
import argparse
import base64
import contextlib
import io
import itertools
import json
import logging
import math
import threading
import time
import traceback
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlencode, parse_qs, urlparse

import numpy as np

from .context import Context, Stopped, to_png, _jsonable
from . import mcp_tools
from .registry import Registry, new_plugin, plugin_dirs, user_dir

log = logging.getLogger("tem_twin.workbench")
PAGE = Path(__file__).resolve().parent / "web" / "workbench.html"
MCP_ORIGINAL = Path(__file__).resolve().parent.parent / "mcp_server.py"   # the twin's own MCP tools
MCP_EDIT_ENV, MCP_URL_ENV = "TEM_TWIN_MCP_EDIT", "TEM_TWIN_MCP_URL"    # set by the app: the edited copy and the MCP server's URL
TWIN_WEB = Path(__file__).resolve().parent.parent / "web"
TWIN_ASSETS = {"controls.js": "text/javascript", "controls.css": "text/css", "skins.js": "text/javascript",
               "uikit.js": "text/javascript", "uikit.css": "text/css"}
TWIN_ASSET_TYPES = {".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml"}


# ----------------------------------------------------------------------------- microscope connection
class Scope:
    """One shared AutoScript client; calls are serialised with a lock (a job holds it while it runs)."""

    def __init__(self, host, port):
        self.host, self.port = host, port
        self.lock = threading.RLock()
        self._m = None
        self._twin = None

    def client(self):
        from autoscript_tem_microscope_client import TemMicroscopeClient
        if self._m is not None:
            return self._m
        m = TemMicroscopeClient()
        with contextlib.redirect_stdout(io.StringIO()):
            m.connect(self.host, self.port)
        self._m, self._twin = m, None
        return m

    def drop(self):
        m, self._m = self._m, None
        if m is not None:
            try:
                m.disconnect()
            except Exception:
                pass

    def is_twin(self):
        if self._twin is None:
            try:
                self.client().service.autoscript.server.configuration.get_value("twin.metrics")
                self._twin = True
            except Exception:
                self._twin = False
        return self._twin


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
    def __init__(self, host="127.0.0.1", port=7524, web_port=8780):
        self.port = web_port
        self.scope = Scope(host, port)
        self.registry = Registry().load()
        self.jobs = {}
        self.status_cache = {"connected": False}
        self._ctx0 = None

    # ------------------------------------------------------------- functions
    def tree(self):
        ctx = None
        if self.scope.lock.acquire(blocking=False):          # choices that need the microscope (e.g. magnifications)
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
        for old in sorted(self.jobs)[:-30]:                 # keep the last 30 jobs
            if self.jobs[old].state not in ("running", "queued"):
                del self.jobs[old]

        def work():
            with self.scope.lock:
                job.state = "running"
                job.t0 = time.time()
                ctx = Context(job, self.scope, self.registry)
                try:
                    if info.twin_only and not self.scope.is_twin():
                        raise RuntimeError("This function needs the digital twin; the connected server is a real microscope.")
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
                    if "connect" in str(ex).lower() or "socket" in str(ex).lower():
                        self.scope.drop()
                finally:
                    job.t1 = time.time()
        threading.Thread(target=work, daemon=True).start()
        return job

    # ------------------------------------------------------------- live status
    def status(self):
        if not self.scope.lock.acquire(blocking=False):
            return dict(self.status_cache, busy=True)
        try:
            m = self.scope.client()
            o = m.optics
            st = {"connected": True, "busy": False, "host": "%s:%d" % (self.scope.host, self.scope.port),
                  "twin": self.scope.is_twin()}
            if not st["twin"]:
                try:
                    m.service.autoscript.server.configuration.get_value("twin.metrics")
                except Exception as ex:
                    if "page is not connected" in str(ex):
                        self.scope._twin = None
                        return dict(st, twin=True, page=False,
                                    error="The twin page is not open. Open http://127.0.0.1:%d/twin" % self.port)

            def get(key, fn):
                try:
                    st[key] = fn()
                except Exception:
                    st[key] = None
            get("ht_kv", lambda: round(float(m.source.acceleration_voltage.value) / 1e3))
            get("mode", lambda: str(o.projector_mode))
            get("mag", lambda: o.magnification.value.label)
            get("range", lambda: o.magnification.value.magnification_sub_mode)
            get("spot", lambda: int(o.spot_size_index))
            get("intensity", lambda: round(float(o.intensity), 4))
            get("beam_um", lambda: round(float(o.beam_diameter) * 1e6, 3))
            get("defocus_nm", lambda: round(float(o.defocus) * 1e9, 1))
            get("blanked", lambda: bool(o.is_beam_blanked))
            get("valves", lambda: str(m.vacuum.column_valves.state))

            def stage():
                p = m.specimen.stage.position
                return {"x_um": round(p.x * 1e6, 3), "y_um": round(p.y * 1e6, 3), "z_um": round(p.z * 1e6, 3),
                        "a_deg": round(math.degrees(p.a or 0), 2)}
            get("stage", stage)
            get("current_na", lambda: round(float(m.detectors.screen.measure_current()) * 1e9, 4))

            def aps():
                out = {}
                for k, attr in (("C2", "C2"), ("Obj", "objective"), ("SA", "SA")):
                    a = getattr(o.aperture_mechanisms, attr)
                    out[k] = (a.aperture.name if str(a.insertion_state) == "Inserted" else "out")
                return out
            get("apertures", aps)
            if st["twin"]:
                get("sample", lambda: json.loads(m.service.autoscript.server.configuration.get_value("twin.sample")).get("name"))
            self.status_cache = st
            return st
        except Exception as ex:
            self.scope.drop()
            self.status_cache = {"connected": False, "error": str(ex), "host": "%s:%d" % (self.scope.host, self.scope.port)}
            return self.status_cache
        finally:
            self.scope.lock.release()

    def with_scope(self, fn, blocking=True, timeout=30):
        """Run fn(m) holding the microscope lock; None if busy (non-blocking)."""
        if not self.scope.lock.acquire(blocking=blocking, timeout=timeout if blocking else -1):
            return None
        try:
            return fn(self.scope.client())
        except ConnectionError:
            self.scope.drop()
            raise
        finally:
            self.scope.lock.release()

    def live(self, exposure, log_scale, seg_method=None):
        """Live frame as PNG; with seg_method the segmentation classes are overlaid and (png, info) is returned."""
        if not self.scope.lock.acquire(blocking=False):
            return None
        try:
            ctx = Context(Job("live", {}), self.scope, self.registry)
            a, px = ctx.acquire(exposure=exposure)
            if not seg_method:
                return to_png(a, log=log_scale)
        except Exception:
            self.scope.drop()
            return None
        finally:
            self.scope.lock.release()
        from .. import segmentation as seg
        info = {"method": seg_method}
        t0 = time.perf_counter()
        try:
            if seg_method == "truth":
                with self.scope.lock:
                    lab = seg.ground_truth(self.scope.client(), a.shape[0])
                if lab is None:
                    raise RuntimeError("ground truth needs the digital twin")
            else:
                lab = seg.segment(a, seg_method)
        except Exception as ex:
            info["error"] = "%s: %s" % (type(ex).__name__, ex)
            return to_png(a, log=log_scale), info
        info["ms"] = (time.perf_counter() - t0) * 1e3
        info["fractions"] = seg.fractions(lab)
        if seg_method != "truth" and self.scope.is_twin():   # live accuracy against the twin's labels
            with self.scope.lock:
                gt = seg.ground_truth(self.scope.client(), a.shape[0])
            if gt is not None:
                info["accuracy"] = float((gt == lab).mean())
        return to_png(seg.overlay(a, lab, log=log_scale)), info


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
            if self._local_origin():                  # the twin page (file:// or another local port) may read replies
                self.send_header("Access-Control-Allow-Origin", self.headers.get("Origin"))
            for k, v in (getattr(self, "_extra_headers", None) or {}).items():
                self.send_header(k, v)
            self._extra_headers = None
            self.end_headers()
            self.wfile.write(body)

        def _local_origin(self):
            """Allow same-host pages, local desktop pages, and file pages (Origin "null")."""
            o = self.headers.get("Origin")
            if not o:
                return False
            if o == "null":
                return True
            origin = urlparse(o)
            if origin.scheme in ("http", "https") and origin.netloc == self.headers.get("Host"):
                return True
            h = urlparse(o).hostname or ""
            return h in ("127.0.0.1", "localhost", "::1")

        def _body(self):
            n = int(self.headers.get("Content-Length") or 0)
            return json.loads(self.rfile.read(n) or b"{}")

        def do_GET(self):
            u = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            try:
                if u.path in ("/", "/index.html"):
                    return self._send(200, PAGE.read_bytes(), "text/html; charset=utf-8")
                if u.path in ("/twin", "/twin/"):          # the twin page itself, for browsers that cannot open file://
                    mode, lport = os.environ.get("TEM_TWIN_MODE"), os.environ.get("TEM_TWIN_LINK")
                    if lport and "link" not in q:      # this server's page link: a page opened here shows its microscope
                        q2 = dict(q, link=lport, **({"mode": mode} if mode and "mode" not in q else {}))
                        self.send_response(302)
                        self.send_header("Location", "/twin?" + urlencode(q2))
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    twin = Path(__file__).resolve().parent.parent / "web" / "tem-alignment-twin.html"
                    return self._send(200, twin.read_bytes(), "text/html; charset=utf-8")
                if u.path.startswith("/vendor/"):
                    f = (PAGE.parent / "vendor" / Path(u.path).name)
                    if f.is_file():
                        ctype = {".js": "text/javascript", ".css": "text/css"}.get(f.suffix, "text/plain")
                        return self._send(200, f.read_bytes(), ctype + "; charset=utf-8")
                asset_name = u.path.removeprefix("/twin/").removeprefix("/")
                asset, ctype = TWIN_WEB / asset_name, TWIN_ASSETS.get(asset_name)
                if asset_name.startswith("controllers/"):
                    asset = asset.resolve()
                    if asset.is_relative_to(TWIN_WEB / "controllers"):
                        ctype = TWIN_ASSET_TYPES.get(asset.suffix)
                if ctype and asset.is_file():
                    return self._send(200, asset.read_bytes(), ctype + "; charset=utf-8")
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
                    return self._send(200, {"path": str(p), "text": p.read_text(), "editable": wb.registry.editable(p),
                                            "mtime": p.stat().st_mtime})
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
                if u.path == "/api/feg":
                    from .. import feg_registers as feg
                    return self._send(200, feg.listing())
                if u.path == "/api/live":
                    r = wb.live(float(q.get("exposure", 0.1)), q.get("log") == "1", q.get("seg") or None)
                    if isinstance(r, tuple):                 # segmentation overlay: classes and timing in a header
                        self._extra_headers = {"X-Segmentation": json.dumps(_jsonable(r[1]))}
                        r = r[0]
                    return self._send(200, r, "image/png") if r else self._send(204, b"", "image/png")
                return self._send(404, {"error": "not found"})
            except Exception as ex:
                return self._send(500, {"error": "%s: %s" % (type(ex).__name__, ex)})

        def do_POST(self):
            u = urlparse(self.path)
            if self.headers.get("Origin") and not self._local_origin():
                return self._send(403, {"error": "requests from other web sites are refused"})
            try:
                b = self._body()
                if u.path == "/api/feg":                # FEG registers of the twin page
                    from .. import feg_registers as feg
                    act, name = b.get("action"), b.get("name", "")
                    try:
                        if act == "save":
                            return self._send(200, feg.save(name, b["state"], b.get("seed")))
                        if act == "get":
                            return self._send(200, feg.get(name))
                        if act == "delete":
                            return self._send(200, feg.delete(name))
                        if act == "startup":
                            return self._send(200, feg.set_startup(name))
                    except (KeyError, ValueError) as ex:
                        return self._send(200, {"error": str(ex).strip("'\"")})
                    return self._send(200, {"error": "unknown action %r" % act})
                if u.path == "/api/segment":          # live segmentation for the twin page (no microscope call)
                    from .. import segmentation as seg, camera as ceta
                    n = int(b["n"])
                    rate = np.frombuffer(base64.b64decode(b["rate"]), np.float32).reshape(n, n).astype(np.float64)
                    img, _ = ceta.expose(rate, float(b.get("exposure", 0.2)), ceta.binning_for(n, "Full"), 1, True, None)
                    t0 = time.perf_counter()
                    try:
                        lab = seg.segment(img, b.get("method", "otsu"))
                    except Exception as ex:
                        return self._send(200, {"error": "%s: %s" % (type(ex).__name__, ex)})
                    return self._send(200, {"n": n, "labels": base64.b64encode(lab.astype(np.uint8).tobytes()).decode(),
                                            "ms": (time.perf_counter() - t0) * 1e3, "fractions": seg.fractions(lab)})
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
                    p.write_text(b["text"])
                    wb.registry.load()
                    return self._send(200, {"ok": True, "errors": wb.registry.errors})
                if u.path == "/api/new":
                    path, fid = new_plugin(b.get("title") or "My function", b.get("category") or "Analysis", b.get("kind", "function"))
                    wb.registry.load()
                    return self._send(200, {"path": str(path), "id": fid})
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


def serve(host="127.0.0.1", port=8780, scope_host="127.0.0.1", scope_port=7524, open_browser=True):
    wb = Workbench(scope_host, scope_port, port)
    httpd = ThreadingHTTPServer((host, port), make_handler(wb))
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    url = "http://%s:%d/" % ("127.0.0.1" if host in ("0.0.0.0", "") else host, port)
    n = len(wb.registry.functions)
    log.info("Workbench: %s (%d functions; AutoScript %s:%d)", url, n, scope_host, scope_port)
    for e in wb.registry.errors:
        log.warning("Workbench plugin error in %s:\n%s", e["file"], e["error"])
    if open_browser:
        webbrowser.open(url)
    return wb, httpd, url


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m tem_twin3.workbench", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="127.0.0.1", help="AutoScript server (twin or microscope PC)")
    ap.add_argument("--web-host", default="127.0.0.1", help="workbench listening interface; "
                    "0.0.0.0 exposes Python execution to the network")
    ap.add_argument("--port", type=int, default=7524, help="AutoScript port (twin 3: 7524; microscope: 7521)")
    ap.add_argument("--web-port", type=int, default=8780, help="port of the workbench page")
    ap.add_argument("--no-browser", action="store_true")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s", datefmt="%H:%M:%S")
    serve(host=a.web_host, port=a.web_port, scope_host=a.host, scope_port=a.port, open_browser=not a.no_browser)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
