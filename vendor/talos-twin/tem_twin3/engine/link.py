"""The Python engine behind the interface the twin server already uses to talk to the page.

tem_twin3.twin_link.TwinLink forwards commands ("state", "set", "acquire", ...) over a WebSocket to the twin page,
where bridgeCommand() executes them. EngineLink has the same methods and answers the same commands with the same
result shapes from tem_twin3.engine, so handlers.py, the MCP server and the Workbench work unchanged, with no page.

    link = EngineLink()            # instead of TwinLink(host, port)
    link.call("set", patch={"ht": 200})
    data, info = link.frame()

One Engine is one microscope; any number of clients may share it (calls are serialised).
"""

import base64
import logging
import math
import os
import threading
import time

import numpy as np

from .auto import Routines
from .column import ColumnDiagram
from . import core as _core
from .core import Column, E_PER_NA
from .imaging import Imaging
from .jsmath import O, plain
from .specimen import Specimen
from .stem import to_precision

log = logging.getLogger("tem_twin.engine")


try:                                                         # the error type the AutoScript handlers already turn into API errors
    from ..orc_server import TwinApiError as _Base
except Exception:                                            # noqa: BLE001 - the engine also runs without the AutoScript wheels
    _Base = RuntimeError


class EngineError(_Base):
    pass


def finite(v):
    """A result as it arrives from the page over JSON: numbers that are not finite become None (null)."""
    if isinstance(v, float):
        return v if math.isfinite(v) else None
    if isinstance(v, dict):
        return {k: finite(x) for k, x in v.items()}
    if isinstance(v, list):
        return [finite(x) for x in v]
    return v


def b64(a):
    return base64.b64encode(np.ascontiguousarray(a).tobytes()).decode("ascii")


class Engine:
    """Column + specimen + image formation, started as the page starts (seed 20260925, controls reset)."""

    def __init__(self, seed=20260925, clock=None):
        t0 = time.monotonic()
        self.col = Column(seed=seed)
        self.now = clock or (lambda: (time.monotonic() - t0) * 1000.0 + 1.0)      # ms since start, as performance.now()
        self.spec = Specimen(self.col)
        self.img = Imaging(self.col, self.spec)
        self.auto = Routines(self)
        self.diagram = ColumnDiagram(self.col, self.img.on_screen)
        self.lock = threading.RLock()
        self.listeners = []                                  # callables(dict): state pushes for subscribed views
        self.reset_controls()
        self.col.sync()

    def reset_controls(self):
        col = self.col
        S = col.S
        S.stem.on = False
        S.update(spot=3, bright=75, mode="img", mag=col.MI.start, dfc=0, dfLM=0, wob="off", fft=False, stop=False)
        for k in ("bs", "c2stig", "objstig", "dstig", "gun", "gshift", "btilt", "proj", "ppx", "ppy"):
            S[k] = O(x=0, y=0)
        S.c2, S.obj, S.sa = O({"in": False, "size": 1, "x": 0, "y": 0}), O({"in": False, "size": 2, "x": 0, "y": 0}), O({"in": False, "size": 1, "x": 0, "y": 0})
        st = self.spec.find_site()
        S.stage = O(x=st.x, y=st.y, z=0, a=0, b=0)

    def frame(self):
        """One frame now: the page's `await frame()`."""
        return self.img.render(self.now())

    def set_screen(self, n):
        """The live frame's resolution (256, 512 or 1024 px over the same field). Shared by every view and client."""
        with self.lock:
            if _core.set_screen(n):
                img, N = self.img, _core.N
                img.raw = np.zeros((N, N), dtype=np.float32)
                img.clean = np.zeros((N, N), dtype=np.float32)
                img.lastObs = None
                SL = img.stem.SL
                SL.E, SL.key, SL.kNP = None, "", ""
                self.col.clear_caches()
                self.col.log("Screen resolution %d x %d px" % (N, N))
                self.frame()
            return {"n": _core.N, "sizes": list(_core.SCREEN_SIZES)}

    def notify(self):
        if self.listeners:
            snap = self.col.snapshot()
            for fn in list(self.listeners):
                try:
                    fn(snap)
                except Exception:                            # noqa: BLE001 - a broken view must not stop the microscope
                    log.exception("state listener failed")

    # ------------------------------------------------------------------ the page's bridgeCommand
    def command(self, cmd, a):
        if cmd in ("acquire", "camera_detail", "acquire_hr"):     # an acquisition waits for the specimen map
            mu = self.spec.multi
            mu.blocking = True
            try:
                return self._command(cmd, a)
            finally:
                mu.blocking = False
        return self._command(cmd, a)

    def _command(self, cmd, a):
        col, img, S = self.col, self.img, self.col.S
        stem, on = img.stem, img.beam_on
        if cmd == "state":
            self.frame()
            m = col.model()
            return {"S": col.get(), "current": img.screenCurrent if on() else 0, "illum": m.illum, "observe": img.observe(),
                    "lens": {"xo": col.XO, "kc2": col.LENS.Kc2 * (col.LENS.lmIllum ** 2 if m.lm else 1), "alpha": m.alpha,
                             "rprobe": m.rp, "rill": m.Rill, "ibeam": m.Ibeam, "R": m.R}}
        if cmd == "set":
            col.set(a.get("patch") or {})
            self.frame()
            return col.get()
        if cmd == "mags":
            return col.mags()
        if cmd == "screen":                                  # live-frame resolution; no n: the current one
            return self.set_screen(a["n"]) if a.get("n") else {"n": _core.N, "sizes": list(_core.SCREEN_SIZES)}
        if cmd == "acquire":
            prev = S.screen
            if (prev != "in") if a.get("flucam") else (prev == "in"):
                S.screen = "in" if a.get("flucam") else "out"
                col.sync()
            self.frame()
            self.frame()
            # electrons per second per pixel without shot noise; the server draws the counts for the exposure time
            data = (img.clean.astype(np.float64) * col.pix_area() * E_PER_NA).astype(np.float32)
            if S.screen != prev and not a.get("keep"):
                S.screen = prev
                col.sync()
            m = col.model()
            return {"w": _core.N, "h": _core.N, "data": b64(data), "S": col.get(), "current": img.screenCurrent if on() else 0, "illum": m.illum}
        if cmd in ("camera_detail", "acquire_hr"):
            n = int(a.get("n") or 0)
            hr_only = cmd == "acquire_hr"
            det = None if (hr_only and not col.MAGS[S.mag].hr) else img.camera_detail(n, 1 if hr_only else float(a.get("frac") or 1))
            return {"n": n, "data": b64(det)} if det is not None else {"n": 0}
        if cmd == "truth":
            return img.truth_map(max(8, int(a.get("n") or 0) or 512), float(a.get("frac") or 1),
                                 "stem" if a.get("kind") == "stem" else "tem")
        if cmd == "metrics":
            return img.metrics()
        if cmd == "classmap":
            self.frame()
            return img.class_map(int(a.get("n") or 0))
        if cmd == "vacuum":
            col.vac_watch()
            return col.vacuum()
        if cmd == "feg":
            if a.get("state"):
                col.feg_apply(a["state"], a.get("name") or "start-up")
            return {"seed": col.seed, "state": col.feg_snap()}
        if cmd == "holder":
            if bool(a.get("in")) != S.spec and col.VAC.airlock is None:
                col.holder_toggle()
            return col.vacuum()
        if cmd == "optics":
            return img.twin_optics()
        if cmd == "normalize":
            col.reset_hyst()
            col.sync()
            self.frame()
            return {"normalized": True}
        if cmd == "sample":
            spec = a.get("spec")
            if spec is not None:
                col.set_sample(None if spec == "default" else spec)
                col.sync()
                self.frame()
            return plain(col.SAMPLE)
        if cmd == "drift":                                   # the page's "Simulate drift": the column drifts, controls stay
            col.simulate_drift()
            return {"H": plain(col.H)}
        if cmd == "randomize":
            r = col.randomize(a.get("seed"))
            col.sync()
            return r
        if cmd == "calibrate":
            return col.apply_calibration(a)
        if cmd == "misalign":
            return col.apply_level(a.get("level"), a.get("params") or {})
        if cmd == "misstate":
            return col.mis_state()
        if cmd == "stem_set":                                # STEM-only controls that need the twin's own logic
            if "on" in a:
                col.stem_set_on(bool(a["on"]))
            if "fov_nm" in a:
                v = float(a["fov_nm"])
                S.stem.mag = min(range(len(col.STEM_MAGS)), key=lambda i: (abs(math.log(1e8 / col.STEM_MAGS[i] / v)), i))
                S.stem.fov = v
            if "mag" in a:
                S.stem.mag = min(range(len(col.STEM_MAGS)), key=lambda i: (abs(math.log(col.STEM_MAGS[i] / a["mag"])), i))
                S.stem.fov = 0
            col.sync()
            self.frame()
            return {"S": col.get(), "fov_nm": col.stem_fov(), "probe": stem.probe_info(), "mags": list(col.STEM_MAGS),
                    "cls": list(col.CLS), "cl_rot": [col.cl_rot(i) for i in range(len(col.CLS))],
                    "screen_half_mrad": col.stem_screen_half(), "dets": stem.detectors()}
        if cmd == "stem_signals":
            # expected fraction of the probe current on each channel for an n x n scan (the server adds the counting noise)
            if not S.stem.on:
                raise EngineError("the microscope is in TEM mode; set optics.optical_mode = OpticalMode.STEM first")
            n, dwell = max(8, int(a.get("size") or 0) or 512), float(a.get("dwell") or 0) or 1e-5
            sig = stem.acquire({"size": n, "dwell": dwell}, a.get("chans") or None, a.get("region") or None)
            if a.get("gallery") is not False:
                col.log(f"AutoScript STEM: {', '.join(sig.chans)} · {n}² @ {to_precision(dwell * 1e6, 3)} µs")
            return {"n": sig.n, "E": {k: b64(v) for k, v in sig.E.items()}, "I_nA": sig.P.I, "fov_nm": sig.fov, "cl_mm": sig.cl,
                    "rot_deg": sig.rot, "alpha_mrad": sig.P.alpha, "angles": sig.angles, "blocked": sig.blocked,
                    "probe": stem.probe_info(sig.P), "defocus_nm": sig.P.df, "go": {ch: stem.det_go(ch) for ch in sig.chans},
                    "S": col.get()}
        if cmd == "stem_eds":
            m = col.model()
            disp, bins = float(a.get("disp") or 0) or S.stem.eds.disp, int(a.get("bins") or 0) or S.stem.eds.bins
            prof = stem.eds_profiles(disp, bins)
            if not (a.get("n") or 0) > 0:
                ar = stem.eds_areal()
                return {"areal": ar, "profiles": {e: b64(prof[e]) for e in ar if e in prof}, "I_nA": stem.probe(m).I,
                        "disp": disp, "bins": bins, "S": col.get()}
            if not S.stem.on:
                raise EngineError("spectrum imaging needs STEM mode")
            n, f, c, r = int(a["n"]), col.stem_fov(), stem.centre(m), S.stem.rot * math.pi / 180
            g = (np.arange(n) + 0.5) / n - 0.5
            x, y = (g * f)[None, :], (-g * f)[:, None]
            maps = {e: v.astype(np.float32) for e, v in stem.areal_map(c.x + x * math.cos(r) - y * math.sin(r),
                                                                      c.y + x * math.sin(r) + y * math.cos(r), f / n).items() if e in prof}
            chans = [ch for ch in (a.get("chans") or ["HAADF"]) if stem.stem_usable(ch.split("/")[0])]
            sig = stem.acquire({"size": n, "dwell": float(a.get("dwell") or 0) or 1e-5}, chans) if chans else None
            return {"n": n, "maps": {e: b64(v) for e, v in maps.items()}, "profiles": {e: b64(prof[e]) for e in maps},
                    "I_nA": stem.probe(m).I, "fov_nm": f, "disp": disp, "bins": bins,
                    "images": {k: b64(v) for k, v in sig.E.items()} if sig else {}, "angles": sig.angles if sig else {},
                    "go": {ch: stem.det_go(ch) for ch in chans}, "S": col.get()}
        if cmd == "auto":
            return self.auto.run(a.get("name"))
        if cmd == "column":
            return self.diagram.report(a)
        raise EngineError("unknown command " + str(cmd))


class EngineLink:
    """Drop-in for TwinLink: same methods, the engine in this process instead of a page."""

    def __init__(self, engine=None, host=None, port=None):
        self.engine = engine or Engine()
        self.host, self.port = host, port
        self.on_event = None
        self.error = None
        self.views = None                                    # ViewHub: twin pages that show this engine
        self.calibration = None                              # the last calibration patch (views apply it too)
        self.engine.col.on_log = lambda text: log.info("%s", text)
        self.engine.col.APP_MODE = os.environ.get("TEM_TWIN_MODE", "")   # --mode tem / stem: the page's ?mode=
        self.engine.spec.waves.fetch = self._fetch_tilt
        multi = self.engine.spec.multi                       # multiscale specimens ask the server as the page does
        multi.now, multi.optics = self.engine.now, self.engine.img.twin_optics
        multi.send = lambda msg: self.on_event(msg) if self.on_event else None

    @staticmethod
    def _fetch_tilt(k):
        """Another tilt of the selected abTEM wave, straight from the library (the page asks the server for it)."""
        from .. import exitwave
        return exitwave.tilt_payload(int(k))

    def wait_serving(self, timeout=5.0):
        return True

    @property
    def connected(self):
        return True

    def wait_connected(self, timeout=None):
        return True

    def call(self, cmd, timeout=60.0, **args):
        eng = self.engine
        with eng.lock:
            eng.col.vac_watch()                              # the airlock and the interlock follow the clock
            try:
                out = finite(plain(eng.command(cmd, args)))
                if cmd == "calibrate":
                    self.calibration = finite(plain(args))
                    if self.views:
                        self.views.broadcast({"type": "calib", "patch": self.calibration})
            except (ValueError, NotImplementedError) as ex:
                raise EngineError("Twin: " + str(ex)) from ex
            eng.notify()
            return out

    def send_event(self, **msg):
        """Messages the server pushes to the page: the engine takes the ones that change the microscope; twin pages
        viewing the engine get them too."""
        kind = msg.get("type")
        if self.views:
            self.views.broadcast(msg)
        if kind in ("msmap", "msimg", "mstilt", "mserr"):    # answers to the engine's own requests: no engine lock, a
            self.engine.spec.multi.event(msg)                # frame that waits for its map holds it
            return
        with self.engine.lock:
            if kind == "instrument":
                self.engine.col.apply_instrument(msg.get("profile"))
                self.engine.notify()
            elif kind == "log":
                self.engine.col.log(str(msg.get("text")))
            elif kind == "exitwave":                         # an abTEM wave selected (or switched off) as the crystal
                self.engine.spec.waves.set(msg)
                self.engine.notify()
            elif kind == "exitwave_tilt":
                self.engine.spec.waves.store_tilt(msg)

    def state(self):
        return self.call("state")

    def set(self, **patch):
        return self.call("set", patch=patch)

    def frame(self):
        """Fresh N x N detector frame (core.N: 256, 512 or 1024) (float32) plus the imaging conditions it was taken under."""
        r = self.call("acquire")
        data = np.frombuffer(base64.b64decode(r["data"]), dtype=np.float32).reshape(r["h"], r["w"]).copy()
        return data, r
