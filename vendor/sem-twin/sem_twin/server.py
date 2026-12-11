"""
Network front end of the twin.

1. EM API server (TCP, default port 8300): one JSON object per line

       -> {"id": 7, "method": "Get", "args": ["AP_MAG", 0]}
       <- {"id": 7, "result": [0, 1000.0]}

   The drop-in client (sem_twin.client.EmApiCtrl) and the COM shim (sem_twin.com_server) speak it, so scripts see
   the same return values as from win32com.client.Dispatch("CZ.EMApiCtrl.1") on the microscope PC.

2. Twin page (HTTP, default port 8310): live image, controls, status bar and the API call log.  The page itself
   is just another API client: every control is a Set / Execute call, shown in the log as a script would write it.
"""

import json
import logging
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import catalog as C

log = logging.getLogger("sem_twin.server")
PAGE = Path(__file__).resolve().parent / "web" / "sem-twin.html"
IMAGES = Path(__file__).resolve().parent.parent / "images"          # page acquisitions (Grab to images/...)


def _jsonable(v):
    if isinstance(v, tuple):
        return [_jsonable(x) for x in v]
    if isinstance(v, dict):
        return {k: _jsonable(x) for k, x in v.items()}
    if hasattr(v, "item"):                       # numpy scalars
        return v.item()
    return v


HUB_IDLE_REFUSED = frozenset(("TwinExtScan", "TwinAuto", "TwinExtFrame", "TwinWobble", "TwinAcquire", "TwinDaqScan",
                              "TwinDaqBlanker", "TwinDaqPark", "TwinRandomize", "TwinSet", "TwinSaveState"))


def dispatch(twin, method, args, client="local"):
    if method not in C.PUBLIC_METHODS and not method.startswith("Twin"):
        raise AttributeError("no API method %r" % method)
    fn = getattr(twin, method)
    if method in ("InitialiseRemoting", "ClosingControl"):
        return fn(client)
    page = client == "twin page"
    if not page:
        # Only the person at the twin's page chooses the microscope and lets the assistant onto the real one.
        if method == "TwinAgentAccess" and args and args[0] is not None:
            raise RuntimeError("assistant access is switched at the twin page, not through the API")
        if method == "TwinMode" and args and args[0] is not None:
            raise RuntimeError("the microscope (twin or real) is chosen at the twin page, not through the API")
        if method == "TwinExtScan" and args and args[0] == "backend":
            raise RuntimeError("the scan hardware is chosen at the twin page, not through the API")
    if getattr(twin, "hub", False) and not getattr(twin, "real_mode", False):
        # The SEM device's hub is never a simulation: while it is not connected, only status and connecting work.
        acting = method in C.PUBLIC_METHODS or (method in HUB_IDLE_REFUSED and not (
            method in ("TwinExtScan", "TwinAuto", "TwinWobble") and (not args or args[0] in (None, "status"))))
        if acting:
            raise RuntimeError("the SEM device is not connected to the microscope: connect it at its page")
    if getattr(twin, "real_mode", False):
        # real-microscope mode: the page's calls go to SmartSEM. Other API clients (the assistant's device service)
        # reach the real instrument only while the page has switched assistant access on; reporting stays open.
        if not page and method not in ("TwinStatus", "TwinAgentAccess", "TwinMode") and not getattr(twin, "agent_access", False):
            raise RuntimeError("the twin is connected to the REAL microscope and assistant access is off: "
                               "switch it on at the twin page (Column tab) to let the assistant control the microscope")
        if method in C.PUBLIC_METHODS:
            if twin.real is None:
                raise RuntimeError("the connection to the microscope is not open")
            return getattr(twin.real, method)(*args)
    return fn(*args)


class ApiServer:
    def __init__(self, twin, host="127.0.0.1", port=8300):
        self.twin, self.host, self.port = twin, host, port
        self._sock = None

    def start(self):
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.bind((self.host, self.port))
        self._sock.listen(8)
        threading.Thread(target=self._accept, daemon=True).start()
        log.info("EM API twin server on %s:%d", self.host, self.port)

    def stop(self):
        if self._sock:
            self._sock.close()

    def _accept(self):
        while True:
            try:
                conn, addr = self._sock.accept()
            except OSError:
                return
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            threading.Thread(target=self._serve, args=(conn, addr), daemon=True).start()

    def _serve(self, conn, addr):
        client = "%s:%d" % addr
        log.info("client %s connected", client)
        f = conn.makefile("rwb")
        try:
            for line in f:
                if not line.strip():
                    continue
                req = {}
                try:
                    req = json.loads(line)
                    res = dispatch(self.twin, req["method"], req.get("args") or [], client)
                    out = {"id": req.get("id"), "result": _jsonable(res)}
                except Exception as ex:
                    out = {"id": req.get("id"), "error": "%s: %s" % (type(ex).__name__, ex)}
                f.write((json.dumps(out) + "\n").encode())
                f.flush()
        except (ConnectionError, OSError):
            pass
        finally:
            self.twin.clients.discard(client)
            log.info("client %s disconnected", client)
            try:
                conn.close()
            except OSError:
                pass


class _Http(BaseHTTPRequestHandler):
    twin = None
    extra = {}                                   # added to /status (ports, workbench address)

    def log_message(self, *a):
        pass

    def _send(self, body, ctype="application/json", code=200, headers=None):
        if isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        try:
            if u.path in ("/", "/index.html", "/sem-twin.html"):
                self._send(PAGE.read_bytes(), "text/html; charset=utf-8")
            elif u.path == "/layout-table.html":                        # every control in each layout (cookbook 10)
                self._send((PAGE.parent / "layout-table.html").read_bytes(), "text/html; charset=utf-8")
            elif u.path in ("/skins.js", "/uikit.js", "/uikit.css"):     # UI layouts of the page (uikit.js)
                self._send((PAGE.parent / u.path[1:]).read_bytes(),
                           "text/css" if u.path.endswith(".css") else "text/javascript")
            elif u.path == "/live.jpg":
                w = min(max(int(q.get("w", ["768"])[0]), 128), 1536)
                full = q.get("full", ["0"])[0] == "1"
                if hasattr(self.twin, "live_jpeg_info"):
                    body, info = self.twin.live_jpeg_info(w, preview=not full)
                else:
                    body, info = self.twin.live_jpeg(w), {}
                self._send(body, "image/jpeg", headers={"X-Live-Mode": info.get("mode", "full"),
                                                        "X-Live-Seconds": str(info.get("seconds", 0.0)),
                                                        "X-Live-Busy": str(info.get("busy", 0.0))})
            elif u.path == "/status":
                st = self.twin.TwinStatus()
                st.update(self.extra)
                self._send(json.dumps(_jsonable(st)))
            elif u.path == "/images":
                d = IMAGES
                names = sorted((p.name for p in d.glob("*") if p.suffix.lower() in (".png", ".tif", ".tiff", ".jpg", ".bmp")),
                               reverse=True) if d.is_dir() else []
                self._send(json.dumps(names))
            elif u.path.startswith("/images/"):
                p = (IMAGES / Path(u.path).name).resolve()
                if p.parent != IMAGES.resolve() or not p.is_file():
                    return self._send("not found", "text/plain", 404)
                ctype = {".png": "image/png", ".jpg": "image/jpeg", ".bmp": "image/bmp"}.get(p.suffix.lower())
                if ctype is None:                       # TIFF: browsers cannot show it - send a PNG of it
                    import cv2
                    ok, buf = cv2.imencode(".png", cv2.imread(str(p), cv2.IMREAD_GRAYSCALE))
                    return self._send(buf.tobytes(), "image/png")
                self._send(p.read_bytes(), ctype)
            elif u.path == "/truth":
                self._send(json.dumps(_jsonable(self.twin.TwinTruth())))
            elif u.path == "/catalog":
                self._send(json.dumps(C.describe()))
            else:
                self._send("not found", "text/plain", 404)
        except Exception as ex:
            self._send(json.dumps({"error": str(ex)}), code=500)

    def do_POST(self):
        if urlparse(self.path).path != "/api":
            return self._send("not found", "text/plain", 404)
        try:
            n = int(self.headers.get("Content-Length", "0"))
            req = json.loads(self.rfile.read(n) or b"{}")
            res = dispatch(self.twin, req["method"], req.get("args") or [], "twin page")
            self._send(json.dumps({"result": _jsonable(res)}))
        except Exception as ex:
            self._send(json.dumps({"error": "%s: %s" % (type(ex).__name__, ex)}), code=400)


def serve_page(twin, host="127.0.0.1", port=8310, extra=None):
    handler = type("Handler", (_Http,), {"twin": twin, "extra": dict(extra or {})})
    httpd = ThreadingHTTPServer((host, port), handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    log.info("Twin page on http://%s:%d", "127.0.0.1" if host in ("", "0.0.0.0") else host, port)
    return httpd
