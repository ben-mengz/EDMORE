"""
Client for the column oracle server (standard library + numpy only).

    from tem_twin3.column_oracle.client import ColumnClient
    col = ColumnClient()                               # http://127.0.0.1:8790
    col.set_lens("intermediate_lens", 0.95)
    col.set_deflector("image_deflector_lower", 2.0, 0.0)
    shot = col.acquire(exposure_s=0.01, binning=4)     # shot["image"]: numpy uint32, shot["pixel_size_m"]

For quick local work the same methods exist on ``tem_twin3.column_oracle.ColumnOracle`` itself (no server).
"""
from __future__ import annotations

import base64
import json
import urllib.request
import zlib

import numpy as np


class ColumnClient:
    def __init__(self, host: str = "127.0.0.1", port: int = 8790, timeout: float = 120.0):
        self.url = "http://%s:%d/call" % (host, port)
        self.timeout = timeout

    def call(self, method, **args):
        req = urllib.request.Request(self.url, data=json.dumps({"method": method, "args": args}).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            out = json.loads(r.read())
        if not out.get("ok"):
            raise RuntimeError(out.get("error"))
        return out["result"]

    def info(self):
        return self.call("info")

    def elements(self):
        return self.call("elements")

    def nominal(self):
        return self.call("nominal")

    def state(self):
        return self.call("state")

    def hidden_parameters(self):
        return self.call("hidden_parameters")

    def set_lens(self, name, excitation):
        return self.call("set_lens", name=name, excitation=excitation)

    def set_deflector(self, name, x, y):
        return self.call("set_deflector", name=name, x=x, y=y)

    def set_specimen(self, inserted):
        return self.call("set_specimen", inserted=inserted)

    def set_ht_offset(self, volts):
        return self.call("set_ht_offset", volts=volts)

    def reset(self):
        return self.call("reset")

    def truth(self):
        return self.call("truth")

    def acquire(self, exposure_s=0.01, binning=8):
        r = self.call("acquire", exposure_s=exposure_s, binning=binning)
        raw = zlib.decompress(base64.b64decode(r.pop("image_b64")))
        r["image"] = np.frombuffer(raw, "<u4").reshape(r.pop("shape"))
        return r
