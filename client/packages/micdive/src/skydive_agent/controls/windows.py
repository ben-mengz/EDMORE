"""Windows reader: UI Automation controls of the window in front.

Reads through the UI Automation library of Windows-MCP (`_vendor/windows_uia`); the choice of properties
follows that project's `tree/cache_utils.py` (MIT, Copyright (c) 2025 Jeomon George). Its tree walk makes one
call into the app per node; here one cached query returns the whole window.
"""
from __future__ import annotations

import ctypes
import time
from ctypes import wintypes
from typing import Any

from .ownership import own_process_ids
from .table import RawControl, RawWindow, Rect, TextLabel

MAX_ITEMS = 2500
_SKIP_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"}


class WindowsReader:
    def __init__(self) -> None:
        from ..actions.windows_executor import enable_windows_dpi_awareness

        enable_windows_dpi_awareness()  # rectangles in the same physical pixels as the pointer
        _accept_full_handles()
        from comtypes import COMError

        from .._vendor import windows_uia as uia

        self.uia = uia
        self.com_error = COMError
        T, P = uia.ControlType, uia.PropertyId
        self.roles = {
            T.ButtonControl: "button",
            T.SplitButtonControl: "button",
            T.CheckBoxControl: "checkbox",
            T.ComboBoxControl: "combobox",
            T.EditControl: "field",
            T.SpinnerControl: "field",
            T.HyperlinkControl: "link",
            T.ListItemControl: "option",
            T.MenuItemControl: "menuitem",
            T.RadioButtonControl: "radio",
            T.SliderControl: "slider",
            T.TabItemControl: "tab",
            T.TreeItemControl: "row",
            T.DataItemControl: "row",
        }
        self.value_props = (P.ValueValueProperty, P.RangeValueValueProperty, P.LegacyIAccessibleValueProperty)
        self.cache = uia.CreateCacheRequest()
        for prop in (
            P.NameProperty, P.AutomationIdProperty, P.ControlTypeProperty, P.IsEnabledProperty,
            P.IsOffscreenProperty, P.HasKeyboardFocusProperty, P.IsPasswordProperty, P.BoundingRectangleProperty,
            P.HelpTextProperty, P.ExpandCollapseExpandCollapseStateProperty, P.SelectionItemIsSelectedProperty,
            P.ToggleToggleStateProperty, *self.value_props,
        ):
            self.cache.AddProperty(prop)
        wanted = None
        for control_type in (*self.roles, T.TextControl):
            one = uia.CreatePropertyCondition(P.ControlTypeProperty, control_type)
            wanted = one if wanted is None else uia.CreateOrCondition(wanted, one)
        self.condition = uia.CreateAndCondition(wanted, uia.CreatePropertyCondition(P.IsControlElementProperty, True))
        self._own = own_process_ids()

    # --------------------------------------------------------------- window
    def _windows(self) -> list[tuple[int, int, str]]:
        """Visible top-level windows, front to back: (handle, process, title)."""
        user32 = ctypes.windll.user32
        out: list[tuple[int, int, str]] = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def visit(hwnd: int, _l: int) -> bool:
            if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
                return True
            if user32.GetWindowLongW(hwnd, -20) & 0x20:  # WS_EX_TRANSPARENT: clicks go through it
                return True
            cloaked = ctypes.c_int(0)
            ctypes.windll.dwmapi.DwmGetWindowAttribute(wintypes.HWND(hwnd), 14, ctypes.byref(cloaked), 4)
            cls = ctypes.create_unicode_buffer(128)
            user32.GetClassNameW(hwnd, cls, 128)
            r = wintypes.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(r))
            if cloaked.value or cls.value in _SKIP_CLASSES or r.right - r.left < 8 or r.bottom - r.top < 8:
                return True
            pid = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            title = ctypes.create_unicode_buffer(300)
            user32.GetWindowTextW(hwnd, title, 300)
            if pid.value not in self._own and "miniskydive" not in title.value.lower():
                out.append((int(hwnd), int(pid.value), title.value))
            return True

        user32.EnumWindows(visit, 0)
        return out

    def _current(self) -> list[tuple[int, int, str]]:
        """The window in front, then the menus and lists its app has opened above it."""
        windows = self._windows()
        if not windows:
            return []
        front = int(ctypes.windll.user32.GetForegroundWindow() or 0)
        main = next((w for w in windows if w[0] == front), None)
        if main is None:
            main = next((w for w in windows if w[2]), windows[0])
        above = windows[: windows.index(main)]
        return [main, *(w for w in above if w[1] == main[1])]

    def read_window(self, deadline: float) -> RawWindow | None:
        current = self._current()
        if not current:
            return None
        controls: list[RawControl] = []
        labels: list[TextLabel] = []
        complete = True
        for hwnd, _pid, _title in current:
            window = self.uia.ControlFromHandle(hwnd)
            if window is None:
                continue
            # The library's own FindAllBuildCache asks the app once more for every element it returns.
            found = window.Element.FindAllBuildCache(
                self.uia.TreeScope.TreeScope_Descendants, self.condition, self.cache.check_request
            )
            n = found.Length if found else 0
            for i in range(min(n, MAX_ITEMS)):
                if time.monotonic() > deadline:
                    complete = False
                    break
                try:
                    control = self.uia.Control.CreateControlFromElement(found.GetElement(i), useCache=True)
                    if control is not None:
                        self._add(control, controls, labels)
                except self.com_error:
                    continue  # the app removed this element while it was read (a reading that is redrawn): no cache
            complete = complete and n <= MAX_ITEMS
        _hwnd, pid, title = current[0]
        return RawWindow(app=title, title=title, controls=controls, labels=labels, pid=pid, complete=complete)

    def _add(self, c: Any, controls: list[RawControl], labels: list[TextLabel]) -> None:
        P, T = self.uia.PropertyId, self.uia.ControlType

        def get(prop: int) -> Any:
            # With "ignore default" an unsupported property reads as a non-value instead of a default.
            v = c.GetCachedPropertyValueEx(prop, 1)
            return v if isinstance(v, (str, int, float)) else None

        rect = _rect(c.CachedBoundingRectangle)
        control_type = c.CachedControlType
        name = c.CachedName or ""
        offscreen = bool(c.CachedIsOffscreen)
        if control_type == T.TextControl:
            if name.strip() and not offscreen:
                labels.append(TextLabel(name.strip(), rect))
            return
        role = self.roles[control_type]
        secure = bool(c.CachedIsPassword)
        value: str | None = None
        if role in ("field", "combobox", "slider") and not secure:
            value = _text(next((v for v in map(get, self.value_props) if v is not None), ""))
        toggle = get(P.ToggleToggleStateProperty)
        state = ""
        if role in ("button", "checkbox", "menuitem") and toggle is not None:
            state = {0: "off", 1: "on"}.get(int(toggle), "mixed")
        elif role in ("radio", "tab", "option", "row") and get(P.SelectionItemIsSelectedProperty):
            state = "selected"
        elif role in ("combobox", "menuitem", "button") and get(P.ExpandCollapseExpandCollapseStateProperty) == 1:
            state = "expanded"
        controls.append(
            RawControl(
                role=role, name=name or c.CachedHelpText or "", rect=rect, handle=c, value=value,
                enabled=bool(c.CachedIsEnabled), focused=bool(c.CachedHasKeyboardFocus), secure=secure,
                state=state, onscreen=not offscreen, auto_id=c.CachedAutomationId or "",
            )
        )

    # --------------------------------------------------------- one control
    def rect(self, handle: Any) -> Rect | None:
        return _rect(handle.BoundingRectangle)

    def value(self, handle: Any) -> str | None:
        if handle.IsPassword:
            return None
        for prop in self.value_props:
            v = handle.GetPropertyValueEx(prop, 1)
            if isinstance(v, (str, int, float)):
                return _text(v)
        return None

    def scroll_into_view(self, handle: Any) -> bool:
        pattern = handle.GetPattern(self.uia.PatternId.ScrollItemPattern)
        return bool(pattern and pattern.ScrollIntoView(waitTime=0))

    def close(self) -> None:
        pass


def _accept_full_handles() -> None:
    """`_vendor/windows_uia` makes the shared GetDC, CreateCompatibleDC and SelectObject return 64-bit handles.
    MiniSkydive's own GDI screenshot passes these on without argument types, and ctypes then refuses large ones
    ("int too long to convert"). Declared before that library is loaded, because screenshots run at the same time."""
    gdi32, user32 = ctypes.windll.gdi32, ctypes.windll.user32
    handle, c_int = ctypes.c_void_p, ctypes.c_int
    gdi32.CreateCompatibleDC.argtypes = [handle]
    gdi32.CreateDIBSection.argtypes = [handle, handle, ctypes.c_uint, handle, handle, wintypes.DWORD]
    gdi32.SelectObject.argtypes = [handle, handle]
    gdi32.BitBlt.argtypes = [handle, c_int, c_int, c_int, c_int, handle, c_int, c_int, wintypes.DWORD]
    gdi32.DeleteObject.argtypes = [handle]
    gdi32.DeleteDC.argtypes = [handle]
    user32.ReleaseDC.argtypes = [handle, handle]


def _text(v: Any) -> str:
    return f"{v:g}" if isinstance(v, float) else str(v)


def _rect(r: Any) -> Rect:
    return (float(r.left), float(r.top), float(r.right - r.left), float(r.bottom - r.top))
