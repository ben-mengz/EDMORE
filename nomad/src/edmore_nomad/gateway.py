# SPDX-License-Identifier: BSD-3-Clause
"""EDMORE gateway: the two digital twins of EDMORE behind one port and path, for NOMAD's NORTH.

In the EDMORE NORTH container, jupyter-server-proxy serves this app at ``<server>/edmore/`` (see
:func:`setup_jupyter_server_proxy`). It

* starts the TEM twin (``tem_twin3``, Python engine: no browser needed) and the SEM twin (``sem_twin``) of the EDMORE
  sources in ``EDMORE_HOME`` (default ``/opt/edmore``), on 127.0.0.1 only;
* forwards ``/p/<port>/<path>`` (HTTP and WebSocket) to the twin server on that port, for the ports of the twins only;
* rewrites the root-absolute URLs of the twins' pages (server side for markup and CSS, in the browser through
  ``shim.js`` for the URLs scripts build), since the pages assume they own a host;
* serves a landing page at ``/`` with the twins' pages, workbenches and how to script them from JupyterLab.

Run it by hand: ``python -m edmore_nomad.gateway --port 8888`` (then http://127.0.0.1:8888/).
"""
from __future__ import annotations

import argparse
import asyncio
import html
import json
import logging
import os
import re
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

log = logging.getLogger("edmore_nomad.gateway")

HERE = Path(__file__).resolve().parent
EDMORE_HOME = Path(os.environ.get("EDMORE_HOME", "/opt/edmore"))
LOG_DIR = Path(os.environ.get("EDMORE_LOG_DIR", str(Path.home() / ".edmore" / "logs")))

TEM_PORTS = {"api": 7524, "link": 8777, "workbench": 8780}
SEM_PORTS = {"api": 8300, "page": 8310, "workbench": 8320}
# the ports the gateway forwards to (HTTP / WebSocket servers of the twins; the TEM API 7524 is plain TCP)
FORWARD = (TEM_PORTS["link"], TEM_PORTS["workbench"], SEM_PORTS["api"], SEM_PORTS["page"], SEM_PORTS["workbench"])

HOP_BY_HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailers",
              "transfer-encoding", "upgrade", "host", "content-length", "content-encoding"}
_SHIM = (HERE / "shim.js").read_text()


# ---------------------------------------------------------------------------------------------------- twins
def port_open(port, host="127.0.0.1", timeout=0.3):
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


class Twin:
    """One twin server as a child process."""

    def __init__(self, name, module, folder, args, ready_port):
        self.name, self.module, self.folder, self.args, self.ready_port = name, module, folder, args, ready_port
        self.proc = None
        self.started = None

    def command(self):
        return [sys.executable, "-m", self.module, *self.args]

    def env(self):
        env = dict(os.environ)
        paths = [str(EDMORE_HOME / "vendor" / "emtwin"), str(EDMORE_HOME / "vendor" / self.folder)]
        env["PYTHONPATH"] = os.pathsep.join(paths + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else []))
        env.setdefault("TEM_TWIN_WAVE_CACHE", "1")
        # the twin serves only openscript's protocol, unless another TEM client was chosen (edmore_nomad.tem)
        from .tem import DEFAULT_CLIENT, client_name
        env.setdefault("TEM_TWIN_OPENSCRIPT_ONLY", "1" if client_name() == DEFAULT_CLIENT else "0")
        return env

    def start(self):
        if self.running():
            return self
        if port_open(self.ready_port):               # already served (e.g. started by hand): use it
            log.info("%s: port %d already answers, not starting another", self.name, self.ready_port)
            return self
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        out = open(LOG_DIR / ("%s.log" % self.name), "ab")
        self.proc = subprocess.Popen(self.command(), cwd=str(EDMORE_HOME / "vendor" / self.folder), env=self.env(),
                                     stdout=out, stderr=subprocess.STDOUT, start_new_session=True)
        self.started = time.time()
        log.info("%s started (pid %d): %s", self.name, self.proc.pid, " ".join(self.command()))
        return self

    def running(self):
        return self.proc is not None and self.proc.poll() is None

    def ready(self):
        return port_open(self.ready_port)

    def state(self):
        if self.ready():
            return "running"
        if self.running():
            return "starting"
        if self.proc is not None:
            return "stopped (exit code %s)" % self.proc.returncode
        return "not started"

    def stop(self):
        if self.running():
            import signal
            try:
                os.killpg(self.proc.pid, signal.SIGTERM)
                self.proc.wait(10)
            except Exception:  # noqa: BLE001
                try:
                    os.killpg(self.proc.pid, signal.SIGKILL)
                except Exception:  # noqa: BLE001
                    pass

    def log_tail(self, n=40):
        p = LOG_DIR / ("%s.log" % self.name)
        try:
            return "\n".join(p.read_text(errors="replace").splitlines()[-n:])
        except OSError:
            return ""


def make_twins():
    tem = Twin("tem", "tem_twin3", "talos-twin",
               ["--engine", "python", "--no-browser", "--host", "127.0.0.1", "--web-host", "127.0.0.1",
                "--port", str(TEM_PORTS["api"]), "--link-port", str(TEM_PORTS["link"]),
                "--workbench-port", str(TEM_PORTS["workbench"])], TEM_PORTS["workbench"])
    sem = Twin("sem", "sem_twin", "sem-twin",
               ["--no-browser", "--host", "127.0.0.1", "--api-port", str(SEM_PORTS["api"]),
                "--page-port", str(SEM_PORTS["page"]), "--workbench-port", str(SEM_PORTS["workbench"])],
               SEM_PORTS["page"])
    return {"tem": tem, "sem": sem}


# ---------------------------------------------------------------------------------------------------- rewriting
def _relative_root(sub):
    """From a document at /p/<port>/<sub>, the relative prefix that leads to /p/<port>/."""
    depth = sub.count("/")
    return "../" * depth if depth else "./"


_ATTR = re.compile(r"""(\s(?:src|href|action|poster)\s*=\s*["'])/(?!/)""", re.I)
_CSS_URL = re.compile(r"""(url\(\s*["']?)/(?!/)""", re.I)


def rewrite_html(text, port, sub):
    """Root-absolute src / href / action of the markup made relative, and the shim inserted first in <head>."""
    rel = _relative_root(sub)
    text = _ATTR.sub(lambda m: m.group(1) + rel, text)
    text = _CSS_URL.sub(lambda m: m.group(1) + rel, text)
    shim = (_SHIM.replace("__EDMORE_RECV__", json.dumps("/p/%d/%s" % (port, sub)))
                 .replace("__EDMORE_PORT__", json.dumps(str(port)))
                 .replace("__EDMORE_PORTS__", json.dumps([str(p) for p in FORWARD])))
    tag = "<script>/* edmore gateway */\n%s</script>" % shim
    m = re.search(r"<head[^>]*>", text, re.I)
    if m:
        return text[:m.end()] + tag + text[m.end():]
    m = re.search(r"<html[^>]*>", text, re.I)
    if m:
        return text[:m.end()] + tag + text[m.end():]
    return tag + text


def rewrite_css(text, port, sub):
    rel = _relative_root(sub)
    return _CSS_URL.sub(lambda m: m.group(1) + rel, text)


def rewrite_location(value, port, sub):
    """A redirect of a twin server (Location: /twin, or http://127.0.0.1:8780/twin) kept inside the gateway."""
    m = re.match(r"^(?:https?://(?:127\.0\.0\.1|localhost|0\.0\.0\.0)(?::(\d+))?)?(/.*)$", value or "")
    if not m:
        return value
    p = int(m.group(1)) if m.group(1) else port
    if p not in FORWARD:
        return value
    up = _relative_root(sub) + ("" if p == port else "../%d/" % p)
    return up + m.group(2).lstrip("/")


# ---------------------------------------------------------------------------------------------------- app
LANDING = """<!doctype html><html><head><meta charset="utf-8"><title>EDMORE digital twins</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
 body{font:15px/1.45 system-ui,-apple-system,Segoe UI,sans-serif;margin:0;background:#f6f7f9;color:#1d2330}
 main{max-width:980px;margin:0 auto;padding:28px 24px}
 h1{font-size:24px;margin:0 0 4px} p.lead{margin:0 0 22px;color:#4a5263}
 .grid{display:grid;grid-template-columns:1fr 1fr;gap:18px}
 .card{background:#fff;border:1px solid #dde1e8;border-radius:10px;padding:18px 20px}
 .card h2{font-size:17px;margin:0 0 6px;display:flex;align-items:center;gap:10px}
 .st{font-size:12px;padding:2px 8px;border-radius:10px;background:#eef0f4;color:#4a5263;font-weight:500}
 .st.running{background:#dff3e6;color:#1d6b3a}.st.starting{background:#fff3d6;color:#7a5600}
 .links{display:flex;flex-wrap:wrap;gap:8px;margin:12px 0 8px}
 a.btn{display:inline-block;padding:7px 12px;border-radius:7px;background:#2554c7;color:#fff;text-decoration:none;font-weight:500}
 a.btn.sec{background:#eef2fb;color:#2554c7}
 code,pre{font:13px/1.4 ui-monospace,SFMono-Regular,Menlo,monospace} pre{background:#f1f3f7;border-radius:7px;padding:10px 12px;overflow:auto;margin:8px 0 0}
 details{margin-top:8px} summary{cursor:pointer;color:#4a5263}
 .foot{margin-top:22px;color:#6a7282;font-size:13px}
 @media (max-width:760px){.grid{grid-template-columns:1fr}}
</style></head><body><main>
<h1>EDMORE digital twins</h1>
<p class="lead">A simulated Thermo Fisher Talos / Titan TEM and a simulated ZEISS GeminiSEM 500, running in your own
NOMAD container. Use their pages, click through every function in the workbenches, or script them from JupyterLab.</p>
<div class="grid">
 <section class="card"><h2>TEM twin <span class="st" id="st-tem">…</span></h2>
  <div>Titan 300 / Talos F200X, scripted from Python with EDMORE's openscript client.</div>
  <div class="links"><a class="btn" href="p/%(tem_wb)d/twin" target="_blank">Twin page</a>
   <a class="btn sec" href="p/%(tem_wb)d/" target="_blank">Python workbench</a></div>
  <details><summary>Script it from JupyterLab</summary><pre>from edmore_nomad.tem import connect, twin_setting
microscope = connect("localhost", %(tem_as)d)
twin_setting(microscope, "twin.holder=in")</pre></details>
  <details><summary>Log</summary><pre id="log-tem"></pre></details>
 </section>
 <section class="card"><h2>SEM twin <span class="st" id="st-sem">…</span></h2>
  <div>GeminiSEM 500, driven through the SmartSEM Remote API.</div>
  <div class="links"><a class="btn" href="p/%(sem_page)d/" target="_blank">Twin page</a>
   <a class="btn sec" href="p/%(sem_wb)d/" target="_blank">Python workbench</a></div>
  <details><summary>Script it from JupyterLab</summary><pre>from sem_twin.client import Dispatch
sem = Dispatch("CZ.EMApiCtrl.1")
sem.InitialiseRemoting()</pre></details>
  <details><summary>Log</summary><pre id="log-sem"></pre></details>
 </section>
</div>
<div class="links" style="margin-top:20px"><a class="btn sec" href="../lab/tree/edmore-examples" target="_blank">JupyterLab with the examples</a>
 <a class="btn sec" href="restart" id="restart">Restart the twins</a></div>
<p class="foot">Your NOMAD uploads are in <code>~/uploads</code> in JupyterLab: save images and data there to keep them in
NOMAD. EDMORE: Meng Zhao, Manish Kumar, Tolga Wagner, Hüseyin Çelik, Anton Gladyshev, Sherjeel Shabih,
Christoph T. Koch.</p>
</main><script>
async function poll(){
  try{
    const s = await (await fetch("status", {cache:"no-store"})).json();
    for (const k of ["tem","sem"]) {
      const e = document.getElementById("st-"+k); e.textContent = s[k].state;
      e.className = "st " + s[k].state.split(" ")[0];
      document.getElementById("log-"+k).textContent = s[k].log || "";
    }
  } catch(e) {}
  setTimeout(poll, 3000);
}
document.getElementById("restart").onclick = async (ev) => { ev.preventDefault(); await fetch("restart", {method:"POST"}); };
poll();
</script></body></html>"""


def create_app(twins=None, start=True):
    import httpx
    from starlette.applications import Starlette
    from starlette.requests import Request
    from starlette.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response, \
        StreamingResponse
    from starlette.routing import Route, WebSocketRoute
    from starlette.websockets import WebSocket, WebSocketDisconnect

    twins = make_twins() if twins is None else twins
    client = httpx.AsyncClient(timeout=httpx.Timeout(300.0, connect=10.0), follow_redirects=False)

    async def landing(request: Request):
        return HTMLResponse(LANDING % {"tem_wb": TEM_PORTS["workbench"], "tem_as": TEM_PORTS["api"],
                                       "sem_page": SEM_PORTS["page"], "sem_wb": SEM_PORTS["workbench"]})

    async def status(request: Request):
        return JSONResponse({k: {"state": t.state(), "log": t.log_tail(15)} for k, t in twins.items()})

    async def restart(request: Request):
        for t in twins.values():
            t.stop()
        for t in twins.values():
            t.start()
        return JSONResponse({k: t.state() for k, t in twins.items()})

    def _target(request):
        port = int(request.path_params["port"])
        if port not in FORWARD:
            return None, None, None
        sub = request.path_params.get("path", "")
        return port, sub, "http://127.0.0.1:%d/%s" % (port, sub)

    async def forward(request: Request):
        port, sub, url = _target(request)
        if port is None:
            return PlainTextResponse("not a twin port", status_code=404)
        if request.url.path.endswith("/p/%d" % port):
            return RedirectResponse("%d/" % port, status_code=307)
        headers = {k: v for k, v in request.headers.items() if k.lower() not in HOP_BY_HOP}
        headers["accept-encoding"] = "identity"
        body = await request.body()
        try:
            up = await client.send(client.build_request(request.method, url, params=request.query_params,
                                                        headers=headers, content=body), stream=True)
        except httpx.HTTPError as ex:
            name = next((k for k, t in twins.items() if port in (TEM_PORTS if k == "tem" else SEM_PORTS).values()),
                        "twin")
            return PlainTextResponse("The %s twin does not answer on port %d yet (%s). It may still be starting: "
                                     "reload in a few seconds." % (name.upper(), port, type(ex).__name__),
                                     status_code=502)
        out_headers = {k: v for k, v in up.headers.items() if k.lower() not in HOP_BY_HOP}
        if "location" in up.headers:
            out_headers["location"] = rewrite_location(up.headers["location"], port, sub)
        ctype = up.headers.get("content-type", "")
        if ctype.startswith("text/html") or ctype.startswith("text/css"):
            raw = await up.aread()
            await up.aclose()
            enc = up.encoding or "utf-8"
            text = raw.decode(enc, errors="replace")
            text = rewrite_html(text, port, sub) if ctype.startswith("text/html") else rewrite_css(text, port, sub)
            out_headers.pop("content-security-policy", None)
            return Response(text.encode(enc), status_code=up.status_code, headers=out_headers, media_type=ctype)

        async def stream():
            try:
                async for chunk in up.aiter_raw():
                    yield chunk
            finally:
                await up.aclose()

        return StreamingResponse(stream(), status_code=up.status_code, headers=out_headers)

    async def forward_ws(ws: WebSocket):
        import websockets
        port = int(ws.path_params["port"])
        if port not in FORWARD:
            await ws.close(code=1008)
            return
        sub = ws.path_params.get("path", "")
        q = ws.url.query
        url = "ws://127.0.0.1:%d/%s%s" % (port, sub, ("?" + q) if q else "")
        protos = [p.strip() for p in ws.headers.get("sec-websocket-protocol", "").split(",") if p.strip()]
        try:
            up = await websockets.connect(url, subprotocols=protos or None, max_size=None, open_timeout=10)
        except Exception:  # noqa: BLE001
            await ws.close(code=1011)
            return
        await ws.accept(subprotocol=getattr(up, "subprotocol", None))

        async def to_up():
            try:
                while True:
                    m = await ws.receive()
                    if m["type"] == "websocket.disconnect":
                        break
                    if m.get("text") is not None:
                        await up.send(m["text"])
                    elif m.get("bytes") is not None:
                        await up.send(m["bytes"])
            except (WebSocketDisconnect, Exception):  # noqa: BLE001
                pass
            finally:
                await up.close()

        async def to_client():
            try:
                async for m in up:
                    if isinstance(m, (bytes, bytearray)):
                        await ws.send_bytes(bytes(m))
                    else:
                        await ws.send_text(m)
            except Exception:  # noqa: BLE001
                pass
            finally:
                try:
                    await ws.close()
                except Exception:  # noqa: BLE001
                    pass

        await asyncio.gather(to_up(), to_client())

    async def on_start():
        copy_examples()
        if start:
            for t in twins.values():
                t.start()

    async def on_stop():
        for t in twins.values():
            t.stop()
        await client.aclose()

    methods = ["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"]
    routes = [Route("/", landing), Route("/status", status), Route("/restart", restart, methods=["POST"]),
              Route("/p/{port:int}", forward, methods=methods),
              Route("/p/{port:int}/{path:path}", forward, methods=methods),
              WebSocketRoute("/p/{port:int}/{path:path}", forward_ws),
              WebSocketRoute("/p/{port:int}", forward_ws)]
    import contextlib

    @contextlib.asynccontextmanager
    async def lifespan(app):
        await on_start()
        try:
            yield
        finally:
            await on_stop()

    app = Starlette(routes=routes, lifespan=lifespan)
    app.state.twins = twins
    return app


def copy_examples():
    """The example notebooks into ~/edmore-examples (once; the user's copies are kept)."""
    src = HERE / "examples"
    dst = Path.home() / "edmore-examples"
    if src.is_dir() and not dst.exists():
        try:
            shutil.copytree(src, dst)
        except OSError as ex:
            log.warning("examples not copied: %s", ex)


# ---------------------------------------------------------------------------------------------------- entry points
def setup_jupyter_server_proxy():
    """jupyter-server-proxy: the gateway at <server>/edmore/ (entry point ``jupyter_serverproxy_servers``)."""
    return {
        "command": [sys.executable, "-m", "edmore_nomad.gateway", "--port", "{port}"],
        "timeout": 120,
        "absolute_url": False,
        "launcher_entry": {"title": "EDMORE twins", "path_info": "edmore/"},
        "new_browser_tab": False,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--port", type=int, default=8888)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--no-twins", action="store_true", help="do not start the twins (use running ones)")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s", datefmt="%H:%M:%S")
    import uvicorn
    uvicorn.run(create_app(start=not a.no_twins), host=a.host, port=a.port, log_level="warning", ws="websockets")


if __name__ == "__main__":
    main()
