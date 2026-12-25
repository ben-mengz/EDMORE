"""What voice control shows on the screen: a drop that moves with the voice, a pill with Stop, and a glow at the pointer."""
from __future__ import annotations

import asyncio
import queue
import threading
import time
from typing import Any

FRAME_S = 1 / 30
CALM_FRAME_S = 1 / 15  # while nobody speaks and nothing happens
ERROR_SHOWN_S = 8.0


class VoiceOverlay:
    """Runs on the main thread. Others put (kind, text) into `updates` and set `level`, the loudness from 0 to 1."""

    def __init__(self, commands: "queue.Queue[str]") -> None:
        from .look import Drop, Halo
        from .screen import open_screen

        self.commands = commands
        self.updates: queue.Queue[tuple[str, str]] = queue.Queue()
        self.level = 0.0
        self.aside = False
        self._is_aside = False
        self.screen = open_screen()
        self.drop = Drop(self.screen.scale)
        self.halo = Halo(self.screen.scale)
        area = self.screen.area
        self.x = area[0] + (area[2] - self.drop.width) / 2
        self.y = area[1] + area[3] - self.drop.height
        self.bar = self.screen.window(self.drop.width, self.drop.height, clickable=True)
        self.glow = self.screen.window(self.halo.size, self.halo.size, clickable=False)

    async def step_aside(self, aside: bool) -> None:
        """The agent's own clicks go through the pill and the drop, to what is below them."""
        self.aside = aside
        for _ in range(100):
            if self._is_aside == aside:
                return
            await asyncio.sleep(0.01)
        if aside:
            self.aside = False
            raise TimeoutError("Overlay did not move out of the way. Action cancelled.")

    def show(self, worker: threading.Thread) -> None:
        ends: float | None = None
        grabbed: tuple[float, float] | None = None
        try:
            while True:
                now = time.monotonic()
                while not self.updates.empty():
                    kind, text = self.updates.get_nowait()
                    self.drop.tell(kind, text, now)
                    self.halo.tell(kind, text, now)
                    # State messages may be queued before a newer step_aside request.
                    # Only the action callback may release an active click barrier.
                self.drop.level = self.level
                aside = self.aside
                if not worker.is_alive() and ends is None:  # an error that ended it stays readable for a moment
                    ends = now + (ERROR_SHOWN_S if self.drop.mode == "error" else 0)
                if ends is not None and now >= ends:
                    self.drop.leave(now)
                    if self.drop.gone(now):
                        return
                for what, x, y in self.screen.events(self.bar):
                    if what == "down":
                        button = self.drop.button(x - self.x, y - self.y)
                        if button:
                            self.commands.put(button)
                            if ends is not None:
                                ends = now
                        else:
                            grabbed = (x - self.x, y - self.y)
                    elif what == "move" and grabbed:
                        self.x, self.y = x - grabbed[0], y - grabbed[1]
                    elif what == "up":
                        grabbed = None
                self.bar.draw(self.drop.frame(now), self.x, self.y, [] if aside else self.drop.solid())
                self._is_aside = aside
                picture = self.halo.frame(now, self.screen.pointer())
                if picture is None:
                    self.glow.hide()
                else:
                    half = self.halo.size / 2
                    self.glow.draw(picture, self.halo.x - half, self.halo.y - half, [])
                calm = picture is None and not grabbed and not aside and self.drop.calm(now)
                time.sleep(max(0.002, (CALM_FRAME_S if calm else FRAME_S) - (time.monotonic() - now)))
        finally:
            self.screen.close()


__all__ = ["VoiceOverlay"]
