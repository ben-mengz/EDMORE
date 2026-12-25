"""Runs a platform reader on its own thread (COM and AX handles stay on one thread) and fails soft."""
from __future__ import annotations

import asyncio
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Protocol

from ..types import ScreenFrame
from .table import Control, ControlTable, RawWindow, RefBook, Rect, build_table


class ControlReader(Protocol):
    def read_window(self, deadline: float) -> RawWindow | None: ...
    def rect(self, handle: Any) -> Rect | None: ...
    def value(self, handle: Any) -> str | None: ...
    def scroll_into_view(self, handle: Any) -> bool: ...
    def close(self) -> None: ...


class ControlProvider:
    """One task at a time: `begin_task` restarts the numbering, `snapshot` reads the current window."""

    def __init__(
        self,
        factory: Callable[[], ControlReader],
        screen_bounds: Callable[[], Rect],
        *,
        read_timeout_s: float = 0.9,
    ) -> None:
        self._factory = factory
        self._screen_bounds = screen_bounds
        self._screen: Rect = (0.0, 0.0, 1.0, 1.0)
        self._reader: ControlReader | None = None
        self._timeout_s = read_timeout_s
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="control-table")
        self._book = RefBook()
        self.latest: ControlTable | None = None
        self.last_error = ""

    def begin_task(self) -> None:
        self._book = RefBook()
        self.latest = None

    async def _call(self, fn: Callable[[ControlReader], Any], default: Any = None, *, timeout: float = 2.0) -> Any:
        def run() -> Any:
            if self._reader is None:
                self._reader = self._factory()
            return fn(self._reader)

        try:
            return await asyncio.wait_for(asyncio.get_running_loop().run_in_executor(self._pool, run), timeout)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            msg = f"{type(exc).__name__}: {exc}"
            if msg != self.last_error:
                self.last_error = msg
                print(f"[CONTROLS] {msg}", flush=True)
            return default

    async def snapshot(self) -> ControlTable | None:
        t0 = time.perf_counter()
        book = self._book

        def read(r: ControlReader) -> tuple[RawWindow | None, Rect]:
            return r.read_window(time.monotonic() + self._timeout_s), self._screen_bounds()

        # The first read also starts the accessibility library.
        raw, screen = await self._call(read, (None, self._screen), timeout=self._timeout_s + (1.0 if self._reader else 4.0))
        self._screen = screen
        table = None
        if raw is not None and raw.controls:
            table = build_table(raw, book, screen=screen, elapsed_ms=(time.perf_counter() - t0) * 1000.0)
        if book is self._book:
            self.latest = table
        return table

    def to_model(self, x: float, y: float, *, coord_space: str, frame: ScreenFrame | None) -> tuple[float, float]:
        """Pointer coordinates -> the grid the model uses (the inverse of the executors' mapping)."""
        ox, oy, w, h = self._screen
        fx, fy = (x - ox) / max(1.0, w), (y - oy) / max(1.0, h)
        if coord_space != "pixel":
            return fx * 1000.0, fy * 1000.0
        return (fx * frame.width, fy * frame.height) if frame is not None else (x - ox, y - oy)

    async def rect(self, c: Control) -> Rect | None:
        return await self._call(lambda r: r.rect(c.handle))

    async def value(self, c: Control) -> str | None:
        return None if c.secure else await self._call(lambda r: r.value(c.handle))

    async def scroll_into_view(self, c: Control) -> bool:
        return bool(await self._call(lambda r: r.scroll_into_view(c.handle), False))

    async def press(self, c: Control) -> bool:
        """Choose an entry of an open list without the mouse, where the reader can."""
        press = getattr(self._reader, "press", None)
        return bool(press and c.role == "menuitem" and await self._call(lambda r: press(c.handle), False))

    async def aclose(self) -> None:
        if self._reader is not None:
            await self._call(lambda r: r.close())
        self._pool.shutdown(wait=False, cancel_futures=True)


def make_control_provider(target: str) -> ControlProvider | None:
    """The reader for this computer, or None when the target is another device or has no reader."""
    if target == "macos" and sys.platform == "darwin":
        from ..actions.executor import get_macos_logical_bounds as bounds
        from .macos import MacReader as reader
    elif target == "windows" and sys.platform == "win32":
        from ..actions.windows_executor import get_windows_primary_bounds as bounds
        from .windows import WindowsReader as reader
    elif target == "linux" and sys.platform.startswith("linux"):
        from ..actions.linux_executor import get_linux_primary_bounds as bounds
        from .linux import LinuxReader as reader
    else:
        return None
    return ControlProvider(reader, bounds)
