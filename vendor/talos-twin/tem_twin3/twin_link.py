"""
Link between the Python server and the digital-twin page running in a browser.

The twin page (tem-alignment-twin.html opened as a local file) connects to ws://127.0.0.1:8777
and executes commands it receives: read or change the column state, grab a camera frame, run an
alignment routine. All physics stays in the page; this module just forwards requests and waits
for the answers.
"""

import asyncio
import base64
import itertools
import json
import logging
import threading

import numpy as np
import websockets
from websockets.exceptions import ConnectionClosed

from .orc_server import TwinApiError

log = logging.getLogger("tem_twin.link")


class TwinLink:
    def __init__(self, host="127.0.0.1", port=8777):
        self.host, self.port = host, port
        self._loop = asyncio.new_event_loop()
        self._ws = None
        self._pending = {}
        self._ids = itertools.count(1)
        self._connected = threading.Event()
        self.on_event = None          # callable(dict) for requests initiated by the page (e.g. Auto align)
        self.error = None
        self._serving = threading.Event()
        threading.Thread(target=self._run, daemon=True).start()

    def wait_serving(self, timeout=5.0):
        """True once the WebSocket port is open; False if it could not be opened (self.error says why)."""
        self._serving.wait(timeout)
        return self._serving.is_set() and self.error is None

    # ---------------------------------------------------------------- event loop thread
    def _run(self):
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_until_complete(self._serve())
        except OSError as ex:                         # port taken: reported by the caller (wait_serving)
            self.error = str(ex)
            self._serving.set()

    async def _serve(self):
        async with websockets.serve(self._on_client, self.host, self.port, max_size=64 * 2**20):
            log.info("Waiting for the twin page on ws://%s:%d", self.host, self.port)
            self._serving.set()
            await asyncio.Future()

    async def _tell(self, ws, kind):
        try:
            await ws.send(json.dumps({"type": kind}))
        except Exception:
            pass

    async def _on_client(self, ws, *_):
        pages = self.__dict__.setdefault("_pages", [])
        if self._ws is not None:
            log.warning("Another twin page connected: AutoScript now drives the newest page; the older one is on standby")
            await self._tell(self._ws, "standby")       # the older tab shows that it no longer answers AutoScript
        pages.append(ws)
        self._ws = ws
        self._connected.set()
        log.info("Twin page connected")
        try:
            async for raw in ws:
                msg = json.loads(raw)
                if "type" in msg:                         # request from the page, handled off the event loop
                    if self.on_event:
                        self._loop.run_in_executor(None, self.on_event, msg)
                    continue
                fut = self._pending.pop(msg.get("id"), None)
                if fut and not fut.done():
                    fut.set_result(msg)
        except ConnectionClosed as ex:
            log.info("Twin page connection closed: %s", ex)
        finally:
            if ws in pages:
                pages.remove(ws)
            if self._ws is ws:
                if pages:                                  # the next newest open page takes over
                    self._ws = pages[-1]
                    await self._tell(self._ws, "active")
                    log.info("Twin page closed; the previous twin page answers AutoScript again")
                else:
                    self._ws = None
                    self._connected.clear()
                    log.info("Twin page disconnected")
            for fut in list(self._pending.values()):
                if not fut.done():
                    fut.set_exception(TwinApiError("The twin page disconnected during the call."))

    async def _call(self, cmd, args, timeout):
        ws = self._ws
        if ws is None:
            raise TwinApiError("Digital twin page is not connected. Open tem-alignment-twin.html in a browser "
                               "on this computer; it connects to the server automatically.")
        mid = next(self._ids)
        fut = self._loop.create_future()
        self._pending[mid] = fut
        await ws.send(json.dumps({"id": mid, "cmd": cmd, "args": args}))
        msg = await asyncio.wait_for(fut, timeout)
        if not msg.get("ok"):
            raise TwinApiError("Twin: " + str(msg.get("error")))
        return msg.get("result")

    # ---------------------------------------------------------------- public, thread-safe
    @property
    def connected(self):
        return self._connected.is_set()

    def wait_connected(self, timeout=None):
        return self._connected.wait(timeout)

    def call(self, cmd, timeout=60.0, **args):
        fut = asyncio.run_coroutine_threadsafe(self._call(cmd, args, timeout), self._loop)
        return fut.result(timeout + 5)

    def send_event(self, **msg):
        """Push a message to the page (progress of a page-initiated request)."""
        ws = self._ws
        if ws is not None:
            asyncio.run_coroutine_threadsafe(ws.send(json.dumps(msg)), self._loop)

    # convenience wrappers
    def state(self):
        return self.call("state")

    def set(self, **patch):
        return self.call("set", patch=patch)

    def frame(self):
        """Fresh 256×256 detector frame (float32) plus the imaging conditions it was taken under."""
        r = self.call("acquire")
        data = np.frombuffer(base64.b64decode(r["data"]), dtype=np.float32).reshape(r["h"], r["w"]).copy()
        return data, r
