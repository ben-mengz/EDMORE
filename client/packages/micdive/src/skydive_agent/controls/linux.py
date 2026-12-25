"""Linux reader: AT-SPI tree of the active window (needs python3-gi and the Atspi typelib)."""
from __future__ import annotations

import time
from typing import Any

from .ownership import own_process_ids
from .table import RawControl, RawWindow, Rect, TextLabel

ROLES = {
    "push button": "button",
    "button": "button",
    "toggle button": "button",
    "entry": "field",
    "password text": "field",
    "spin button": "field",
    "combo box": "combobox",
    "check box": "checkbox",
    "radio button": "radio",
    "slider": "slider",
    "link": "link",
    "page tab": "tab",
    "menu item": "menuitem",
    "check menu item": "menuitem",
    "radio menu item": "menuitem",
    "list item": "option",
}
MAX_NODES = 4000


class LinuxReader:
    def __init__(self) -> None:
        import gi

        gi.require_version("Atspi", "2.0")
        from gi.repository import Atspi

        self.A = Atspi
        Atspi.init()
        Atspi.set_timeout(400, 2000)
        self._own = own_process_ids()

    def _extents(self, acc: Any) -> Rect | None:
        try:
            e = acc.get_component_iface().get_extents(self.A.CoordType.SCREEN)
        except Exception:
            return None
        return (float(e.x), float(e.y), float(e.width), float(e.height))

    def _window(self) -> tuple[Any, Any] | None:
        S = self.A.StateType
        fallback = None
        desktop = self.A.get_desktop(0)
        for i in range(desktop.get_child_count()):
            app = desktop.get_child_at_index(i)
            if app is None or app.get_process_id() in self._own or "skydive" in (app.get_name() or "").lower():
                continue
            for j in range(app.get_child_count()):
                w = app.get_child_at_index(j)
                if w is None:
                    continue
                st = w.get_state_set()
                if st.contains(S.ACTIVE):
                    return app, w
                if fallback is None and st.contains(S.SHOWING):
                    fallback = (app, w)
        return fallback

    def read_window(self, deadline: float) -> RawWindow | None:
        found = self._window()
        if found is None:
            return None
        app, window = found
        controls: list[RawControl] = []
        labels: list[TextLabel] = []
        complete = True
        S = self.A.StateType
        stack: list[tuple[Any, bool]] = [(window, False)]
        seen = 0
        while stack:
            if seen >= MAX_NODES or time.monotonic() > deadline:
                complete = False
                break
            acc, in_popup = stack.pop()
            seen += 1
            try:
                ax_role = acc.get_role_name()
                st = acc.get_state_set()
                if not st.contains(S.VISIBLE):
                    continue
                role = ROLES.get(ax_role)
                onscreen = st.contains(S.SHOWING)
                if ax_role in ("label", "static", "text"):
                    text = acc.get_name() or ""
                    rect = self._extents(acc)
                    if onscreen and text.strip() and rect:
                        labels.append(TextLabel(text.strip(), rect))
                if role is not None and (role != "option" or in_popup):
                    rect = self._extents(acc)
                    if rect is not None:
                        controls.append(self._control(acc, ax_role, role, rect, st, onscreen))
                if role in ("button", "link", "checkbox", "radio", "slider", "tab"):
                    continue
                if role == "combobox":
                    if not st.contains(S.EXPANDED):
                        continue  # a closed list has no real positions
                    in_popup = True
                for i in reversed(range(min(acc.get_child_count(), 1000))):
                    child = acc.get_child_at_index(i)
                    if child is not None:
                        stack.append((child, in_popup))
            except Exception:
                continue  # the element went away while it was read
        return RawWindow(app=app.get_name() or "", title=window.get_name() or "", controls=controls,
                         labels=labels, pid=app.get_process_id(), complete=complete)

    def _control(self, acc: Any, ax_role: str, role: str, rect: Rect, st: Any, onscreen: bool) -> RawControl:
        S = self.A.StateType
        secure = ax_role == "password text"
        state = ""
        if ax_role in ("toggle button", "check box", "check menu item"):
            state = "on" if st.contains(S.PRESSED) or st.contains(S.CHECKED) else "off"
        elif role in ("radio", "tab", "option") and (st.contains(S.SELECTED) or st.contains(S.CHECKED)):
            state = "selected"
        elif role == "combobox" and st.contains(S.EXPANDED):
            state = "expanded"
        return RawControl(
            role=role, name=acc.get_name() or "", rect=rect, handle=acc,
            value=self.value(acc) if role in ("field", "combobox", "slider") and not secure else None,
            enabled=st.contains(S.ENABLED) or st.contains(S.SENSITIVE), focused=st.contains(S.FOCUSED),
            secure=secure, state=state, onscreen=onscreen, auto_id=(acc.get_attributes() or {}).get("id", ""),
        )

    def rect(self, handle: Any) -> Rect | None:
        return self._extents(handle)

    def value(self, handle: Any) -> str | None:
        role = handle.get_role_name()
        if role == "combo box":
            return self._selected_option(handle)
        if role == "slider":
            v = handle.get_value_iface()
            return f"{v.get_current_value():g}" if v is not None else None
        return self.A.Text.get_text(handle, 0, -1)

    def _selected_option(self, combo: Any) -> str:
        S = self.A.StateType
        stack = [combo]
        for _ in range(200):
            if not stack:
                break
            acc = stack.pop()
            if acc is not combo and acc.get_state_set().contains(S.SELECTED):
                return acc.get_name() or ""
            stack.extend(c for i in range(min(acc.get_child_count(), 100)) if (c := acc.get_child_at_index(i)))
        return ""

    def scroll_into_view(self, handle: Any) -> bool:
        return bool(handle.get_component_iface().scroll_to(self.A.ScrollType.ANYWHERE))

    def close(self) -> None:
        pass
