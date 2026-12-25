"""Conservative local macOS desktop checks; never drive a login/security screen.

CGSSessionScreenIsLocked is an implementation-provided indication (absent on
some unlocked sessions), not a universal lock detector. The public console and
login flags and frontmost application/window are independent checks.
"""
from __future__ import annotations

from typing import Any

BLOCKED = "macOS desktop blocked: "
SECURE_APPS = frozenset({
    "com.apple.loginwindow", "com.apple.securityagent", "com.apple.authorizationhost",
    "com.apple.screensaver.engine", "com.apple.screensaver",
})


class DesktopBlocked(RuntimeError):
    """The user must attend to the desktop; do not send synthetic input."""


def desktop_context(session: Any, pid: int, bundle: str, display: int, window: int | None) -> tuple[int, str, int, int]:
    """Pure classifier for mocked tests; reject unavailable session/target evidence."""
    def blocked(reason: str) -> None:
        raise DesktopBlocked(BLOCKED + reason + ". Unlock or restore the intended window yourself, then observe again.")

    if session is None:
        blocked("interactive session could not be verified")
    if session.get("CGSSessionScreenIsLocked", False):
        blocked("screen is locked")
    if not session.get("kCGSSessionOnConsoleKey") or not session.get("kCGSessionLoginDoneKey"):
        blocked("console session is inactive or login is incomplete")
    if bundle.lower() in SECURE_APPS:
        blocked("login or security interface is in front")
    if pid <= 0 or not bundle or display <= 0 or not window:
        blocked("foreground window could not be verified")
    return pid, bundle, display, window


def intersects_display(bounds: Any, display: Any) -> bool:
    """Only trust windows actually on the display being captured."""
    try:
        x, y = float(bounds["X"]), float(bounds["Y"])
        w, h = float(bounds["Width"]), float(bounds["Height"])
        dx, dy = float(display.origin.x), float(display.origin.y)
        dw, dh = float(display.size.width), float(display.size.height)
        return w > 0 and h > 0 and x < dx + dw and x + w > dx and y < dy + dh and y + h > dy
    except (AttributeError, KeyError, TypeError, ValueError):
        return False


def read_desktop_context() -> tuple[int, str, int, int]:
    try:
        import Quartz
        from AppKit import NSWorkspace

        from .executor import _active_macos_display_id

        session = Quartz.CGSessionCopyCurrentDictionary()
        front = NSWorkspace.sharedWorkspace().frontmostApplication()
        pid = int(front.processIdentifier()) if front is not None else 0
        bundle = str(front.bundleIdentifier() or "") if front is not None else ""
        display = _active_macos_display_id()
        display_bounds = Quartz.CGDisplayBounds(display)
        # Ignore overlays, menu bar, etc. Window number distinguishes two
        # ordinary windows of the same process, e.g. assistant and SEM twin.
        window = next((
            int(w[Quartz.kCGWindowNumber])
            for w in Quartz.CGWindowListCopyWindowInfo(
                Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements,
                Quartz.kCGNullWindowID,
            ) or []
            if int(w.get(Quartz.kCGWindowOwnerPID, -1)) == pid
            and int(w.get(Quartz.kCGWindowLayer, -1)) == 0
            and float(w.get(Quartz.kCGWindowAlpha, 1.0)) > 0
            and intersects_display(w.get(Quartz.kCGWindowBounds), display_bounds)
        ), None)
        return desktop_context(session, pid, bundle, display, window)
    except DesktopBlocked:
        raise
    except Exception as exc:
        raise DesktopBlocked(BLOCKED + "interactive desktop state unavailable. Ask the user to restore the intended window.") from exc


def require_desktop(expected: tuple[int, str, int, int] | None = None) -> tuple[int, str, int, int]:
    actual = read_desktop_context()
    if expected is not None and actual != expected:
        raise DesktopBlocked(BLOCKED + "foreground window or display changed since observation. Observe the intended window again before acting.")
    return actual
