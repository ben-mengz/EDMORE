"""Focus knob on a view of the engine: a burst of control changes (a slider or knob sends one per step, up to ~60 per
second) is merged, not queued one by one with a frame each. Before (2026-12-10) the live view showed the focus up to
10 s late at high magnification.

    python -m pytest engine_check/view_focus_check.py -q
"""
import asyncio
import json
import socket
import time

import websockets

from tem_twin3.engine.link import EngineLink
from tem_twin3.engine.views import ViewHub, merge_patch

from engine_check.link_check import ready


def test_merge_patch_keeps_the_newest_values():
    p = merge_patch({}, {"dfc": 10, "bs": {"x": 1}})
    p = merge_patch(p, {"dfc": 20, "bs": {"y": 2}, "c2": {"in": True}})
    assert p == {"dfc": 20, "bs": {"x": 1, "y": 2}, "c2": {"in": True}}


def _port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_focus_burst_reaches_the_view_quickly():
    link = EngineLink()
    eng = ready(link)
    link.set(screen="out", mag=30)                       # high resolution: a frame takes tens of ms
    port = _port()
    hub = ViewHub(link, port=port)
    assert hub.wait_serving()
    applied = []
    real_set = hub._set
    hub._set = lambda patch: (applied.append(patch), real_set(patch))
    n = 60

    async def run():
        async with websockets.connect(f"ws://127.0.0.1:{port}", max_size=2**26) as ws:
            frames = []

            async def rx():
                async for raw in ws:
                    m = json.loads(raw)
                    if m.get("type") == "frame":
                        frames.append(m)
            task = asyncio.create_task(rx())
            await asyncio.sleep(0.5)
            for i in range(1, n + 1):                     # 60 focus steps in one second
                await ws.send(json.dumps({"type": "set", "seq": i, "patch": {"dfc": 50 * i}}))
                await asyncio.sleep(1 / 60)
            t_end = time.monotonic()
            while not frames or frames[-1]["ack"] < n:
                assert time.monotonic() - t_end < 5, "the last focus step never reached the view"
                await asyncio.sleep(0.005)
            task.cancel()
            return time.monotonic() - t_end, frames[-1]

    lag, last = asyncio.run(run())
    assert last["S"]["dfc"] == 50 * n                     # the last change is in the frame that acks it
    assert eng.col.S.dfc == 50 * n
    assert len(applied) < n                              # merged while the engine was busy
    assert lag < 2.0, f"focus shown {lag:.2f} s after the last step"
