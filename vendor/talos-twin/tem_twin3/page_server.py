"""The twin page on its own port (like the SEM twin's page): http://127.0.0.1:<page port>/ shows the twin.

    python -m tem_twin3 --engine python --page-port 8770

A page opened here is a view of this twin's microscope: "/" redirects to "/?link=<link port>&wb=<workbench port>",
so the page connects to the engine's views (or the page link) and finds the Workbench for its Python functions. The
Workbench keeps serving the same page at /twin.
"""

import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

log = logging.getLogger("tem_twin.page")
WEB = Path(__file__).resolve().parent / "web"
PAGE = WEB / "tem-alignment-twin.html"
TYPES = {".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml", ".html": "text/html"}


def asset(path):
    """The file under web/ a request path names, or None (no way out of web/)."""
    name = path.lstrip("/").removeprefix("twin/")
    if not name:
        return None
    f = (WEB / name).resolve()
    return f if f.is_relative_to(WEB) and f.is_file() and f.suffix in TYPES else None


def make_handler(link_port, workbench_port, extra=None):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _send(self, code, body, ctype):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            u = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            if u.path in ("/", "/index.html", "/twin", "/twin/"):
                want = dict(extra or {}, link=str(link_port), **({"wb": str(workbench_port)} if workbench_port else {}))
                if any(k not in q for k in want):          # this twin's link and workbench, unless the address names others
                    self.send_response(302)
                    self.send_header("Location", "/?" + urlencode(dict(want, **q)))
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                return self._send(200, PAGE.read_bytes(), "text/html; charset=utf-8")
            f = asset(u.path)
            if f is None:
                return self._send(404, b"not found", "text/plain")
            return self._send(200, f.read_bytes(), TYPES[f.suffix] + "; charset=utf-8")
    return Handler


def serve(host, port, link_port, workbench_port=None, extra=None):
    """Serve the twin page on host:port in a daemon thread; returns the server."""
    httpd = ThreadingHTTPServer((host, port), make_handler(link_port, workbench_port, extra))
    threading.Thread(target=httpd.serve_forever, daemon=True, name="twin-page").start()
    log.info("Twin page: http://%s:%d/", "127.0.0.1" if host in ("0.0.0.0", "") else host, port)
    return httpd
