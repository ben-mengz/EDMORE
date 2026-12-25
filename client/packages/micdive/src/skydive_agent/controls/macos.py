"""macOS reader: the Accessibility (AX) tree of the front window. Needs the Accessibility permission.

Reads through the AX library of MacOS-MCP (`_vendor/macos_ax`). The walk is adapted from that project's
tree service (`src/macos_mcp/tree/service.py`, MIT, Copyright (c) 2026 Jeomon George). Changed here: controls
without a name and controls scrolled out of view are kept, text is collected as labels, and the element is kept
so that its position and value can be read again.
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from ..actions.macos_desktop import require_desktop
from .ownership import own_process_ids
from .table import RawControl, RawWindow, Rect, TextLabel

ROLES = {
    "AXButton": "button",
    "AXMenuButton": "button",
    "AXDisclosureTriangle": "button",
    "AXColorWell": "button",
    "AXPopUpButton": "combobox",
    "AXComboBox": "combobox",
    "AXTextField": "field",
    "AXTextArea": "field",
    "AXIncrementor": "field",
    "AXCheckBox": "checkbox",
    "AXSwitch": "switch",
    "AXToggle": "switch",
    "AXRadioButton": "radio",
    "AXSlider": "slider",
    "AXLink": "link",
    "AXTab": "tab",
    "AXMenuItem": "menuitem",
    "AXMenuBarItem": "menu",
}
LEAF_ROLES = frozenset({"button", "link", "checkbox", "switch", "radio", "slider", "tab", "combobox"})
# From MacOS-MCP: subtrees that never hold a control.
PRUNABLE_ROLES = frozenset({
    "AXScrollBar", "AXGrowArea", "AXUnknown", "AXValueIndicator", "AXLevelIndicator", "AXProgressIndicator",
    "AXSeparator", "AXSplitter", "AXHandle", "AXRuler", "AXRulerMarker", "AXBusyIndicator",
    "AXRelevanceIndicator", "AXSizeHandle", "AXResizeIndicator",
})
# From MacOS-MCP: window buttons have no title of their own.
WINDOW_CONTROL_SUBROLES = {
    "AXCloseButton": "Close Button",
    "AXMinimizeButton": "Minimize Button",
    "AXZoomButton": "Zoom Button",
    "AXFullScreenButton": "Full Screen Button",
}
MAX_NODES = 4000
POPUP_LAYER = 101  # kCGPopUpMenuWindowLevel: open lists and menus have a window of their own
# Chromium publishes a page about 2 s after it was asked. The provider allows the first read of all to take longer;
# a later read (another app came to the front) has to return sooner and is marked incomplete until the page is there.
WEB_WAIT_S = 3.0
WEB_WAIT_LATER_S = 0.8
EVERYWHERE: Rect = (-1e6, -1e6, 2e6, 2e6)


class MacReader:
    def __init__(self) -> None:
        from .._vendor import macos_ax as ax

        self.ax = ax
        self._own = own_process_ids()
        self._web_asked: dict[int, tuple[Any, str]] = {}  # apps asked to publish the controls of their web view
        self._web_due: dict[int, float] = {}  # asked, page not seen yet: when to stop waiting for it
        self._first_read = True
        self._desktop_context = None

    def _front_window(self) -> Any:
        for w in self.ax.GetOnScreenWindows():  # front to back
            if w.layer != 0 or w.pid in self._own or "skydive" in w.owner_name.lower():
                continue
            if w.bounds.width >= 60 and w.bounds.height >= 40:
                return w
        return None

    def _ax_window(self, app: Any, bounds: Rect) -> Any:
        """The accessibility element of the window at `bounds`: its dialog if one blocks it."""
        if (dialog := app.Dialog) is not None:
            return dialog.window
        best = None
        for w in [*app.Windows, app.MainWindow]:
            rect = _rect(w.BoundingRectangle) if w is not None else None
            if rect is None:
                continue
            miss = sum(abs(a - b) for a, b in zip(rect, bounds))
            if best is None or miss < best[0]:
                best = (miss, w)
        return best[1] if best else None

    def _ask_for_web_controls(self, pid: int, element: Any) -> None:
        """Chromium and Electron apps publish a page's controls only when asked."""
        if pid in self._web_asked:
            return
        self._web_asked[pid] = (element, "")
        for name in ("AXManualAccessibility", "AXEnhancedUserInterface"):
            if self.ax.GetAttribute(element, name):
                return  # already on: leave it to whoever switched it on
            # Chrome obeys but answers "not implemented" (-25208), so read the setting back as well.
            if self.ax.SetAttribute(element, name, True) or self.ax.GetAttribute(element, name):
                self._web_asked[pid] = (element, name)
                if _is_chromium(pid):
                    self._web_due[pid] = time.monotonic() + WEB_WAIT_S
                return

    def _wait_for_page(self, pid: int, window: Any) -> bool:
        """Wait until the page of an app that was just asked is published. False when it is still missing."""
        due = self._web_due.get(pid)
        if due is None:
            return True
        until = min(due, time.monotonic() + (WEB_WAIT_S if self._first_read else WEB_WAIT_LATER_S))
        while not self._has_page(window):
            if time.monotonic() >= until:
                if time.monotonic() >= due:
                    del self._web_due[pid]  # a window without a page: do not wait again
                return False
            time.sleep(0.05)
        del self._web_due[pid]
        return True

    def _has_page(self, root: Any) -> bool:
        stack, visited = [root], set()
        while stack and len(visited) < MAX_NODES:
            element = stack.pop()
            if element in visited:
                continue
            visited.add(element)
            early = self.ax.GetEarlyTraversalBatch(element)
            if early["role"] == "AXWebArea":
                return True
            stack.extend(early["children"])
        return False

    def read_window(self, deadline: float) -> RawWindow | None:
        context = require_desktop()
        self._desktop_context = None
        ax = self.ax
        if not ax.IsAccessibilityEnabled():
            raise PermissionError("macOS Accessibility permission is off, so no control table")
        front = self._front_window()
        if front is None or front.pid != context[0] or front.window_id != context[3]:
            return None
        app = ax.ApplicationControl(element=ax.ControlFromPID(front.pid))
        ax.SetMessagingTimeout(app.Element, 0.4)
        self._ask_for_web_controls(front.pid, app.Element)
        window = self._ax_window(app, _rect(front.bounds) or EVERYWHERE)
        if window is None:
            return None
        t0 = time.monotonic()
        page_ready = self._wait_for_page(front.pid, window.Element)
        self._first_read = False
        deadline += time.monotonic() - t0
        focused = ax.GetAttribute(app.Element, "AXFocusedUIElement")
        clip = _rect(window.BoundingRectangle) or EVERYWHERE
        controls: list[RawControl] = []
        labels: list[TextLabel] = []
        complete = self._walk(window.Element, clip, controls, labels, deadline, focused) and page_ready
        if app.MenuBar is not None:
            self._menu_bar(app.MenuBar.Element, controls, deadline)
        require_desktop(context)
        self._desktop_context = context
        return RawWindow(app=front.owner_name, title=front.title or window.Name or "", controls=controls,
                         labels=labels, pid=front.pid, complete=complete)

    def _walk(self, root: Any, clip: Rect, controls: list[RawControl], labels: list[TextLabel],
              deadline: float, focused: Any = None) -> bool:
        # Depth first in reading order; `clip` is the visible part of the enclosing scroll areas.
        stack: list[tuple[Any, Rect]] = [(root, clip)]
        visited: set[Any] = set()  # an app can report itself among its own children
        while stack:
            if len(visited) >= MAX_NODES or time.monotonic() > deadline:
                return False
            element, clip = stack.pop()
            if element in visited:
                continue
            visited.add(element)
            early = self.ax.GetEarlyTraversalBatch(element)
            ax_role = early["role"]
            if early["hidden"] or ax_role in PRUNABLE_ROLES:
                continue
            rect = _rect(early["rect"])
            if ax_role == "AXStaticText":
                if rect is not None and _mostly_inside(rect, clip):
                    text = self.ax.GetLateTraversalBatch(element, ax_role)["label"]
                    if text.strip():
                        labels.append(TextLabel(text.strip(), rect))
                continue
            if ax_role == "AXMenu" and (rect is None or rect[2] < 2 or rect[3] < 2):
                continue  # a closed menu reports an empty box for everything in it
            role = ROLES.get(ax_role)
            if role is not None and rect is not None:
                controls.append(self._control(element, role, rect, clip, early, element == focused))
            if role in LEAF_ROLES:
                continue  # nothing inside is a separate target
            if ax_role in ("AXScrollArea", "AXWebArea") and rect is not None:
                clip = _intersect(clip, rect)
            if ax_role == "AXMenu" and early["children"]:
                clip = self._visible_part(rect, early["children"], clip)
            for child in reversed(early["children"]):
                stack.append((child, clip))
        return True

    def _visible_part(self, menu: Rect, entries: list[Any], clip: Rect) -> Rect:
        """The part of an open list that shows entries. macOS opens a list with the current entry over the field; near
        an edge of the screen the rest is scrolled out, and an arrow covers the first or last visible line. The box of
        the list is its visible part, the boxes of its entries go on beyond it."""
        if not any(w.layer == POPUP_LAYER and _inside(menu, _rect(w.bounds)) for w in self.ax.GetOnScreenWindows()):
            menu = _intersect(menu, clip)  # drawn by a web page, so it ends where the page does
        x, y, w, h = menu
        top, bottom = y, y + h
        first, last = _rect(self.ax.GetRect(entries[0])), _rect(self.ax.GetRect(entries[-1]))
        if first is not None and first[1] < y - 2:
            top += first[3]
        if last is not None and last[1] + last[3] > y + h + 2:
            bottom -= last[3]
        return (x, top, w, max(0.0, bottom - top))

    def _control(self, element: Any, role: str, rect: Rect, clip: Rect, early: dict[str, Any],
                 focused: bool) -> RawControl:
        late = self.ax.GetLateTraversalBatch(element, early["role"])
        subrole = early["subrole"]
        secure = subrole == "AXSecureTextField"
        name = late["title"] or late["description"] or WINDOW_CONTROL_SUBROLES.get(subrole, "")
        if not name and early["title_ui_element"] is not None:
            linked = self.ax.GetLateTraversalBatch(early["title_ui_element"])
            name = linked["title"] or str(linked["value"] or "") or linked["description"]
        name = name or late["placeholder"] or early["help"]
        raw = late["value"]
        value: str | None = None
        state = ""
        if subrole == "AXTabButton":
            role = "tab"
        if role in ("checkbox", "switch"):
            state = {"0": "off", "1": "on", "2": "mixed"}.get(_text(raw) or "0", "")
        elif role in ("radio", "tab"):
            state = "selected" if _text(raw) == "1" else ""
        elif role in ("field", "combobox", "slider") and not secure:
            value = _text(raw) or ""
        if role in ("combobox", "button") and late["expanded"]:
            state = "expanded"
        in_view = _inside if early["role"] == "AXMenuItem" else _mostly_inside
        return RawControl(
            role=role, name=name, rect=rect, handle=element, value=value, secure=secure, state=state,
            enabled=early["enabled"], focused=focused, onscreen=in_view(rect, clip) and not _cut_off(rect),
            auto_id=late["identifier"],
        )

    def _menu_bar(self, bar: Any, controls: list[RawControl], deadline: float) -> None:
        for item in self.ax.GetChildren(bar)[1:]:  # the first one is the Apple menu
            if time.monotonic() > deadline:
                return
            rect = _rect(self.ax.GetRect(item))
            title = str(self.ax.GetAttribute(item, "AXTitle") or "")
            if rect is None or not title:
                continue
            is_open = bool(self.ax.GetAttribute(item, "AXSelected"))
            controls.append(RawControl(role="menu", name=title, rect=rect, handle=item,
                                       state="expanded" if is_open else ""))
            if is_open:
                for menu in self.ax.GetChildren(item):
                    self._walk(menu, EVERYWHERE, controls, [], deadline)

    # --------------------------------------------------------- one control
    def rect(self, handle: Any) -> Rect | None:
        if self._desktop_context is None:
            raise RuntimeError("No verified macOS control window; observe again")
        require_desktop(self._desktop_context)
        return _rect(self.ax.GetRect(handle))

    def value(self, handle: Any) -> str | None:
        if self._desktop_context is None:
            raise RuntimeError("No verified macOS control window; observe again")
        require_desktop(self._desktop_context)
        return _text(self.ax.GetAttribute(handle, "AXValue"))

    def scroll_into_view(self, handle: Any) -> bool:
        if self._desktop_context is None:
            raise RuntimeError("No verified macOS control window; observe again")
        require_desktop(self._desktop_context)
        return self.ax.PerformAction(handle, "AXScrollToVisible")

    def press(self, handle: Any) -> bool:
        if self._desktop_context is None:
            raise RuntimeError("No verified macOS control window; observe again")
        require_desktop(self._desktop_context)
        return self.ax.PerformAction(handle, "AXPress")

    def close(self) -> None:
        for element, name in self._web_asked.values():
            if name:
                self.ax.SetAttribute(element, name, False)
        self._web_asked.clear()


def _is_chromium(pid: int) -> bool:
    """Chrome, Edge, Electron and other Chromium apps carry a renderer helper inside their bundle."""
    from AppKit import NSRunningApplication

    app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
    if app is None or app.bundleURL() is None:
        return False
    frameworks = Path(str(app.bundleURL().path())) / "Contents" / "Frameworks"
    helper = "*Helper (Renderer).app"
    return any(frameworks.glob(helper)) or any(frameworks.glob(f"*.framework/Versions/*/Helpers/{helper}"))


def _text(v: Any) -> str | None:
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, (int, float)):
        return f"{v:g}"
    return str(v) if isinstance(v, str) else None


def _rect(r: Any) -> Rect | None:
    return None if r is None else (float(r.left), float(r.top), float(r.right - r.left), float(r.bottom - r.top))


def _intersect(a: Rect, b: Rect) -> Rect:
    x, y = max(a[0], b[0]), max(a[1], b[1])
    return (x, y, max(0.0, min(a[0] + a[2], b[0] + b[2]) - x), max(0.0, min(a[1] + a[3], b[1] + b[3]) - y))


def _cut_off(rect: Rect) -> bool:
    """Chromium cuts a control that is scrolled out of view down to a 1 px strip at the edge of its scroll area."""
    return min(rect[2], rect[3]) < 3 <= max(rect[2], rect[3])


def _inside(rect: Rect, clip: Rect) -> bool:
    """All of it, give or take 2 points: a partly covered line of a list may belong to the scroll arrow."""
    return (rect[0] >= clip[0] - 2 and rect[1] >= clip[1] - 2 and rect[0] + rect[2] <= clip[0] + clip[2] + 2
            and rect[1] + rect[3] <= clip[1] + clip[3] + 2)


def _mostly_inside(rect: Rect, clip: Rect) -> bool:
    cx, cy = rect[0] + rect[2] / 2, rect[1] + rect[3] / 2
    return clip[0] <= cx <= clip[0] + clip[2] and clip[1] <= cy <= clip[1] + clip[3]
