"""
HTTP server for the column oracle: the only door to the hidden column during the challenge.

    python -m tem_twin3.column_oracle.server --level L1 --seed 3            # http://127.0.0.1:8790
    python -m tem_twin3.column_oracle.server --level L2 --seed 123456 --budget 3000 --time-limit 5400 --host 0.0.0.0

Every request is a POST of JSON {"method": ..., "args": {...}} to /call; the answer is JSON {"ok": true,
"result": ...} or {"ok": false, "error": ...}. Images come back as base64 of zlib-compressed little-endian uint32
with their shape (tem_twin3.column_oracle.client decodes them). ``truth`` answers only for practice seeds (< 1000) unless the
server is started with --allow-truth (organisers).
"""
from __future__ import annotations

import argparse
import base64
import json
import threading
import time
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np

from .oracle import ColumnOracle

PUBLIC = {"info", "elements", "state", "set_lens", "set_deflector", "set_specimen", "set_ht_offset", "reset",
          "acquire", "hidden_parameters", "nominal", "truth"}


class Service:
    def __init__(self, level, seed, budget=None, allow_truth=False, column=None, time_limit_s=None):
        self.oracle = ColumnOracle(level, seed, column=column)
        self.budget, self.allow_truth = budget, allow_truth
        self.time_limit_s, self.t_start = time_limit_s, None      # wall clock, from the first call
        self.lock = threading.Lock()

    def call(self, method, args):
        o = self.oracle
        if method not in PUBLIC:
            raise ValueError("unknown method %r" % method)
        if self.t_start is None:
            self.t_start = time.time()
        elapsed = time.time() - self.t_start
        if self.time_limit_s is not None and elapsed > self.time_limit_s and method != "info":
            raise RuntimeError("time limit of %.0f s per seed reached (%.0f s since the first call)"
                               % (self.time_limit_s, elapsed))
        if method == "info":
            return dict(level=o.level, seed=o.seed, budget=self.budget, acquisitions=o.acquisitions,
                        time_limit_s=self.time_limit_s, elapsed_s=round(elapsed, 1),
                        budget_used=round(o.budget_used, 6),
                        cost_rule="max(1, floor(exposure_s / 5)) / sqrt(binning) full acquisitions per image",
                        nominal_column=o.column_file.name, camera="bm_ceta, 4096 x 4096 px of 14 um")
        if method == "nominal":
            return o.public_nominal
        if method == "truth":
            return o.truth(allow=self.allow_truth)
        if method == "acquire":
            o.check_budget(self.budget, args.get("exposure_s", 0.01), args.get("binning", 8))
            r = o.acquire(**args)
            img = np.ascontiguousarray(r.pop("image"), "<u4")
            r["image_b64"] = base64.b64encode(zlib.compress(img.tobytes(), 3)).decode()
            r["shape"] = list(img.shape)
            return r
        return getattr(o, method)(**args)


def make_handler(service):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, payload):
            body = json.dumps(payload).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path.rstrip("/") in ("", "/info"):
                with service.lock:
                    self._send(200, {"ok": True, "result": service.call("info", {})})
            else:
                self._send(404, {"ok": False, "error": "POST /call"})

        def do_POST(self):
            if self.path != "/call":
                return self._send(404, {"ok": False, "error": "POST /call"})
            try:
                req = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
                with service.lock:
                    res = service.call(req.get("method"), req.get("args") or {})
                self._send(200, {"ok": True, "result": res})
            except Exception as ex:                      # report every error to the caller
                self._send(200, {"ok": False, "error": "%s: %s" % (type(ex).__name__, ex)})
    return Handler


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--level", default="L1", choices=["L1", "L2", "L3"])
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8790)
    ap.add_argument("--budget", type=float, default=None,
                    help="acquisition budget in full acquisitions (final runs: 3000); an image costs "
                         "max(1, floor(exposure_s / 5)) / sqrt(binning)")
    ap.add_argument("--time-limit", type=float, default=None,
                    help="wall-clock limit per seed in s, from the first call (final runs: 5400 = 1.5 h)")
    ap.add_argument("--allow-truth", action="store_true", help="answer 'truth' for any seed (organisers only)")
    ap.add_argument("--column", default=None, help="another nominal NeXus column (default: Titan 300 TEM)")
    a = ap.parse_args(argv)
    service = Service(a.level, a.seed, a.budget, a.allow_truth, a.column, time_limit_s=a.time_limit)
    srv = ThreadingHTTPServer((a.host, a.port), make_handler(service))
    print("column oracle %s seed %d on http://%s:%d" % (a.level, a.seed, a.host, a.port), flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
