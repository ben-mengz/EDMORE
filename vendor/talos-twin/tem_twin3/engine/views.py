"""Twin pages as views of the Python engine.

With `python -m tem_twin3 --engine python` the microscope is computed in this process (EngineLink). ViewHub opens the
twin page link port so that any number of twin pages (and the skins inside them) show that one microscope:

  server -> page   {"type": "view"}                  first message: the page switches to view mode
                   {"type": "frame", ...}            ~8 per second: the noise-free detector frame (float32, base64),
                                                     the controls S, the hidden column state the page's overlays use
                                                     (H, drift, hysteresis, vacuum), and "ack", the last control
                                                     change of this page the frame includes
                   {"type": "calib", "patch": ...}   the calibration the engine was given (the page's overlays use it)
                   {"type": "reply", "id", ...}      answer to a command
                   {"type": "freelens", ...}         free lens control (column_mode.py) on/off, the lens and deflector
                                                     values the user set and each new camera image; while it is on the
                                                     page shows that image in its live view and locks its controls
                   any other {"type": ...}           events, as TwinLink.send_event sends them to a page
  page -> server   {"type": "set", "seq", "patch"}   control changes (a diff of S)
                   {"type": "cmd", "id", "cmd", "args"}  an engine command (holder, misalign, camera_detail, ...)
                   {"type": "tick"}                  push a frame now (the page waits for a frame after a change)
                   other {"type": ...}               the page's own requests (CIF, exit waves, NeXus ...): on_event

No page computes physics in view mode: the page draws the engine's frame with its own display code (SmartCam, Ceta
contrast, overlays) and sends what the operator does. AutoScript, MCP and the Workbench drive the same engine.
"""

import asyncio
import base64
import json
import logging
import threading
import time

import numpy as np
import websockets
from websockets.exceptions import ConnectionClosed

from . import core as _core
from .jsmath import plain
from .link import finite

log = logging.getLogger("tem_twin.views")

FREE_LENS_LOCKED = "free lens control is on: stop it (twin.column={\"stop\": true}) to use the twin"
LOCKED_COMMANDS = ("set", "holder", "misalign", "randomize", "calibrate", "sample", "normalize", "drift", "stem_set", "auto")   # page commands that change the twin
NO_VIEW_EVENTS = ("msmap", "msimg", "mstilt", "mserr")     # answers to the engine's own multiscale requests


def merge_patch(dst, src):
    """Two diffs of S as one: nested objects merge, anything else (numbers, arrays, null) the newer value."""
    for k, v in src.items():
        if isinstance(v, dict) and isinstance(dst.get(k), dict):
            merge_patch(dst[k], v)
        else:
            dst[k] = json.loads(json.dumps(v)) if isinstance(v, (dict, list)) else v
    return dst


class ViewHub:
    def __init__(self, link, host="127.0.0.1", port=8777, rate=8.0):
        self.link, self.engine = link, link.engine
        self.host, self.port, self.period = host, port, 1.0 / rate
        self.on_event = None                      # the server's handler for page requests (CIF, exit waves, ...)
        self.error = None
        self._views = {}                          # ws -> {"ack": last control change applied}
        self._loop = asyncio.new_event_loop()
        self._serving = threading.Event()
        self._kick = None
        self._stem_key = {}                       # ws -> key of the STEM live signals it has
        self._pending, self._pending_acks = None, {}     # control changes not applied yet (merged), ws -> their seq
        self._applier = None                      # the task applying them
        link.views = self
        from .. import column_mode                # free lens control: its state and images go to every page
        column_mode.listen(self.broadcast)
        threading.Thread(target=self._run, daemon=True, name="twin-views").start()

    # ------------------------------------------------------------------ thread-safe
    def wait_serving(self, timeout=5.0):
        self._serving.wait(timeout)
        return self._serving.is_set() and self.error is None

    @property
    def count(self):
        return len(self._views)

    def broadcast(self, msg):
        """An event for every page (TwinLink.send_event sends it to the one page)."""
        if self._views and msg.get("type") not in NO_VIEW_EVENTS:
            data = json.dumps(finite(plain(msg)))
            asyncio.run_coroutine_threadsafe(self._send_all(data), self._loop)

    # ------------------------------------------------------------------ event loop
    def _run(self):
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_until_complete(self._serve())
        except OSError as ex:
            self.error = str(ex)
            self._serving.set()

    async def _serve(self):
        self._kick = asyncio.Event()
        # no per-message compression: the pages are on this machine, and deflating the frames (5 MB at 1024 px)
        # took longer than computing them
        async with websockets.serve(self._on_client, self.host, self.port, max_size=64 * 2**20, compression=None):
            log.info("Twin pages can view the engine on ws://%s:%d", self.host, self.port)
            self._serving.set()
            await self._frames()

    async def _send_all(self, data):
        for ws in list(self._views):
            try:
                await ws.send(data)
            except Exception:                     # noqa: BLE001 - a closing page
                pass

    async def _frames(self):
        last = 0.0
        while True:
            try:
                await asyncio.wait_for(self._kick.wait(), timeout=self.period)
            except asyncio.TimeoutError:
                pass
            self._kick.clear()
            if not self._views:
                continue
            now = time.monotonic()
            if now - last < 0.02:                 # several ticks at once: one frame
                await asyncio.sleep(0.02)
            last = time.monotonic()
            acks = {ws: v["ack"] for ws, v in self._views.items()}
            try:
                frame = await self._loop.run_in_executor(None, self._render)
            except Exception:                     # noqa: BLE001 - keep serving the views
                log.exception("view frame failed")
                continue
            sends = []
            for ws, ack in acks.items():
                if ws not in self._views:
                    continue
                msg = dict(frame, ack=ack)
                stem = msg.pop("_stem", None)
                if stem and self._stem_key.get(ws) != stem["key"]:
                    msg["stem"] = stem
                    self._stem_key[ws] = stem["key"]
                sends.append(self._send_one(ws, json.dumps(msg)))
            # all views at once: a slow one (a hidden tab) must not hold back the others; frames of 1024 px are 5 MB
            await asyncio.gather(*sends)

    @staticmethod
    async def _send_one(ws, data):
        try:
            await ws.send(data)
        except Exception:                         # noqa: BLE001
            pass

    def _render(self):
        eng = self.engine
        with eng.lock:
            eng.col.vac_watch()
            eng.frame()
            col, img = eng.col, eng.img
            snap = col.snapshot()
            on = img.beam_on()
            out = {"type": "frame", "n": _core.N, "clean": base64.b64encode(np.ascontiguousarray(img.clean, dtype=np.float32).tobytes()).decode("ascii"),
                   "current": img.screenCurrent if on else 0, "S": snap["S"], "H": snap["H"], "seed": snap["seed"],
                   "drift": snap["drift"], "hyst": snap["hyst"], "therm": snap["therm"], "mis": snap["mis"],
                   "vacuum": snap["vacuum"], "airlock": col.VAC.airlock, "sample": snap["sample"], "t": eng.now()}
            if col.SAMPLE.server:                 # the multiscale badge on the view: coarse / computing / computed / tilt
                mu = eng.spec.multi
                im, tn = mu.img, mu.tiltNear
                out["ms"] = {"state": mu.state, "lod": im.lod if im else None, "seconds": im.seconds if im else None,
                             "tilt": [tn.a, tn.b] if tn is not None else None}
            SL = img.stem.SL
            if col.S.stem.on and SL.E:
                out["_stem"] = {"key": SL.key, "chans": list(SL.chans), "I": float(SL.P.I) if SL.P else 0,
                                "E": {k: base64.b64encode(np.ascontiguousarray(v, dtype=np.float32).tobytes()).decode("ascii")
                                      for k, v in SL.E.items()}}
        return finite(plain(out))

    async def _on_client(self, ws, *_):
        self._views[ws] = {"ack": 0}
        log.info("Twin page connected as a view of the engine (%d open)", len(self._views))
        try:
            await ws.send(json.dumps({"type": "view", "engine": "python"}))
            await self._column(ws)
            from .. import column_mode
            if column_mode.active():
                await ws.send(json.dumps(finite(plain(column_mode.view_message()))))
            self._kick.set()
            async for raw in ws:
                try:
                    msg = json.loads(raw)
                except ValueError:
                    continue
                kind = msg.get("type")
                if kind == "set":
                    self._queue_set(ws, msg.get("patch") or {}, int(msg.get("seq") or 0))
                elif kind == "tick":
                    self._kick.set()
                elif kind == "cmd":
                    await self._flush_sets()              # the page's changes before the command, as it sent them
                    reply = await self._loop.run_in_executor(None, self._command, msg)
                    await ws.send(json.dumps(reply))
                    self._kick.set()
                elif kind == "instrument":            # this page's own copy of the profile: the engine has it already
                    await self._column(ws)
                elif kind and self.on_event:
                    self._loop.run_in_executor(None, self.on_event, msg)
        except ConnectionClosed:
            pass
        finally:
            self._views.pop(ws, None)
            self._stem_key.pop(ws, None)
            log.info("Twin page view closed (%d open)", len(self._views))

    async def _column(self, ws):
        """The instrument profile and the calibration the engine has, in that order: the page's overlays and
        readouts use the same column tables (apertures, magnifications, lens constants) as the engine."""
        prof = self.engine.col.INSTR
        if prof:
            await ws.send(json.dumps({"type": "instrument", "profile": finite(plain(prof))}))
        cal = getattr(self.link, "calibration", None)
        if cal:
            await ws.send(json.dumps({"type": "calib", "patch": cal}))

    # Control changes. A focus knob or slider sends a change per step (up to ~60 per second). Applying them one by one,
    # each with its own frame, queued them behind each other: the live view showed the focus seconds late at high
    # magnification. Changes that arrive while one is applied are merged and applied at once, without a frame of their
    # own; the next view frame shows them (and acks every page's last change in it).
    def _queue_set(self, ws, patch, seq):
        self._pending = merge_patch(self._pending or {}, patch)
        self._pending_acks[ws] = max(seq, self._pending_acks.get(ws, 0))
        if self._applier is None or self._applier.done():
            self._applier = asyncio.ensure_future(self._apply_sets())

    async def _apply_sets(self):
        while self._pending is not None:
            patch, acks = self._pending, self._pending_acks
            self._pending, self._pending_acks = None, {}
            await self._loop.run_in_executor(None, self._set, patch)
            for ws, seq in acks.items():
                if ws in self._views:
                    self._views[ws]["ack"] = max(seq, self._views[ws]["ack"])
            self._kick.set()

    async def _flush_sets(self):
        while self._applier is not None and not self._applier.done():
            await asyncio.shield(self._applier)

    def _set(self, patch):
        from .. import column_mode
        if column_mode.active():                  # free lens control: the twin's controls are locked
            log.info("view control change refused: free lens control is on")
            return
        eng = self.engine
        try:
            with eng.lock:                        # the "set" command without its frame: the view frame follows
                eng.col.vac_watch()
                eng.col.set(patch)
                eng.notify()
        except Exception as ex:                   # noqa: BLE001
            log.warning("view control change refused: %s", ex)

    def _command(self, msg):
        from .. import column_mode
        if column_mode.active() and str(msg.get("cmd")) in LOCKED_COMMANDS:
            return {"type": "reply", "id": msg.get("id"), "ok": False, "error": FREE_LENS_LOCKED}
        try:
            return {"type": "reply", "id": msg.get("id"), "ok": True,
                    "result": self.link.call(str(msg.get("cmd")), **(msg.get("args") or {}))}
        except Exception as ex:                   # noqa: BLE001
            return {"type": "reply", "id": msg.get("id"), "ok": False, "error": str(ex)}
