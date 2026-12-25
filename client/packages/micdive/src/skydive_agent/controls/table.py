"""Platform-independent part of the control table: stable numbers, labels, text form, changes."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

Rect = tuple[float, float, float, float]  # x, y, width, height in the coordinates the pointer uses

# Controls whose value matters even when the app gives them no name.
VALUE_ROLES = frozenset({"field", "combobox", "slider", "checkbox", "radio", "switch"})
TEXT_ROLES = frozenset({"field", "combobox"})
MAX_NAME_CHARS = 60
MAX_VALUE_CHARS = 60
_NUMBER_RE = re.compile(r"[-+]?\d[\d,]*(?:\.\d+)?(?:[eE][-+]?\d+)?")


@dataclass
class RawControl:
    """One control as a platform reader returns it."""

    role: str
    name: str
    rect: Rect
    handle: Any = None
    value: str | None = None
    enabled: bool = True
    focused: bool = False
    secure: bool = False  # password field: its value is never read
    state: str = ""  # "on", "off", "selected", "expanded"
    onscreen: bool = True
    auto_id: str = ""


@dataclass
class TextLabel:
    text: str
    rect: Rect


@dataclass
class RawWindow:
    app: str
    title: str
    controls: list[RawControl]
    labels: list[TextLabel] = field(default_factory=list)
    pid: int = 0
    complete: bool = True  # False when the time or node limit cut the read short


@dataclass
class Control:
    ref: int
    role: str
    name: str
    rect: Rect
    value: str | None
    enabled: bool
    focused: bool
    secure: bool
    state: str
    onscreen: bool
    handle: Any = field(default=None, repr=False)

    @property
    def center(self) -> tuple[float, float]:
        x, y, w, h = self.rect
        return (x + w / 2.0, y + h / 2.0)

    def label(self) -> str:
        return f'#{self.ref} {self.role} "{self.name}"' if self.name else f"#{self.ref} {self.role}"


@dataclass
class ControlTable:
    app: str
    title: str
    pid: int
    controls: list[Control]
    complete: bool = True
    elapsed_ms: float = 0.0

    def get(self, ref: int) -> Control | None:
        return next((c for c in self.controls if c.ref == ref), None)


def clean(text: Any, limit: int) -> str:
    s = " ".join(str(text or "").split()).replace('"', "'")
    return s if len(s) <= limit else s[: limit - 1] + "…"


def _nearest_label(rect: Rect, labels: list[TextLabel]) -> str:
    """The text left of a control on its line, else the text just above it."""
    x, y, w, h = rect
    best: tuple[float, str] | None = None
    for lab in labels:
        lx, ly, lw, lh = lab.rect
        overlap = min(y + h, ly + lh) - max(y, ly)
        if overlap >= 0.5 * min(h, lh) and lx + lw <= x + 2:
            gap = x - (lx + lw)
            if gap <= 160 and (best is None or gap < best[0]):
                best = (gap, lab.text)
    if best is not None:
        return best[1]
    for lab in labels:
        lx, ly, lw, lh = lab.rect
        gap = y - (ly + lh)
        if -2 <= gap <= 24 and lx < x + w and lx + lw > x and (best is None or gap < best[0]):
            best = (gap, lab.text)
    return best[1] if best else ""


class RefBook:
    """Gives a control the same number in every table of one task."""

    def __init__(self) -> None:
        self._refs: dict[tuple[Any, ...], int] = {}

    def number(self, key: tuple[Any, ...]) -> int:
        return self._refs.setdefault(key, len(self._refs) + 1)


def _identity_name(name: str) -> str:
    # Some apps put a live reading into the name ("Temperature (C) 5.00 C actual"): it must not change the number.
    return _NUMBER_RE.sub("0", name)


def _center_inside(rect: Rect, area: Rect) -> bool:
    cx, cy = rect[0] + rect[2] / 2, rect[1] + rect[3] / 2
    return area[0] <= cx <= area[0] + area[2] and area[1] <= cy <= area[1] + area[3]


def build_table(raw: RawWindow, book: RefBook, *, screen: Rect | None = None, elapsed_ms: float = 0.0) -> ControlTable:
    """`screen` is the display on the screenshot: controls on another display are left out."""
    seen: dict[tuple[Any, ...], int] = {}
    controls: list[Control] = []
    for rc in raw.controls:
        if rc.onscreen and (rc.rect[2] < 3 or rc.rect[3] < 3):
            continue
        if rc.onscreen and screen is not None and not _center_inside(rc.rect, screen):
            continue
        name = clean(rc.name, MAX_NAME_CHARS)
        if not name and rc.role in VALUE_ROLES:
            name = clean(_nearest_label(rc.rect, raw.labels), MAX_NAME_CHARS)
        if not name and rc.role not in VALUE_ROLES:
            continue  # an unnamed icon button is found on the screenshot, not in a list
        base = (raw.pid, rc.role, rc.auto_id or _identity_name(name))
        nth = seen.get(base, 0)
        seen[base] = nth + 1
        controls.append(
            Control(
                ref=book.number((*base, nth)),
                role=rc.role,
                name=name,
                rect=rc.rect,
                value=None if rc.secure or rc.value is None else clean(rc.value, MAX_VALUE_CHARS),
                enabled=rc.enabled,
                focused=rc.focused,
                secure=rc.secure,
                state=rc.state,
                onscreen=rc.onscreen,
                handle=rc.handle,
            )
        )
    return ControlTable(
        app=clean(raw.app, 40),
        title=clean(raw.title, 80),
        pid=raw.pid,
        controls=controls,
        complete=raw.complete,
        elapsed_ms=elapsed_ms,
    )


def _reading(c: Control) -> str:
    if c.secure:
        return " (password)"
    out = ""
    if c.value is not None and (c.role in VALUE_ROLES or c.value):
        out += f' = "{c.value}"'
    if c.state:
        out += f" [{c.state}]"
    return out


def format_table(table: ControlTable, to_model, *, max_rows: int = 110) -> str:
    """Text for the prompt. `to_model(x, y)` maps pointer coordinates to the model's coordinate grid."""
    on = [c for c in table.controls if c.onscreen]
    off = [c for c in table.controls if not c.onscreen]
    if not on and not off:
        return ""
    if len(on) > max_rows:
        # Keep what carries a value first, but list in the window's own order.
        ranked = sorted(range(len(on)), key=lambda i: (on[i].role not in VALUE_ROLES, i))[:max_rows]
        shown = [on[i] for i in sorted(ranked)]
    else:
        shown = on
    where = f'"{table.title}"' if table.title else f'"{table.app}"'
    lines = [f"Controls of the current window {where}, read from the app right now (#number role \"name\" = current value @x,y):"]
    for c in shown:
        x, y = to_model(*c.center)
        flags = ("" if c.enabled else " disabled") + (" focused" if c.focused else "")
        lines.append(f"{c.label()}{_reading(c)} @{x:.0f},{y:.0f}{flags}")
    if off:
        room = max(0, min(50, max_rows - len(shown) + 20))
        if room:
            lines.append("Scrolled out of view (an action on its #number scrolls it into view first):")
            lines.extend(f"{c.label()}{_reading(c)}" for c in off[:room])
    hidden = len(on) - len(shown) + max(0, len(off) - 50)
    if hidden > 0 or not table.complete:
        lines.append("(list cut short; use the screenshot for anything missing)")
    return "\n".join(lines)


def format_changes(before: ControlTable | None, after: ControlTable | None) -> str:
    """Values and states that differ between two tables of the same window."""
    if before is None or after is None:
        return ""
    old = {c.ref: c for c in before.controls}
    lines = []
    for c in after.controls:
        o = old.get(c.ref)
        if o is None or c.secure:
            continue
        if (o.value, o.state) != (c.value, c.state):
            lines.append(f"{c.label()}:{_reading(o) or ' (none)'} ->{_reading(c) or ' (none)'}")
        elif o.name != c.name:  # a reading that is part of the name
            lines.append(f'#{c.ref} {c.role}: "{o.name}" -> "{c.name}"')
    return "\n".join(lines[:20])


def same_value(wanted: str, read: str) -> bool:
    """Does a field hold what was typed? "12" and "12.00" are the same number; "10.12" is not."""
    a, b = wanted.strip(), read.strip()
    if a == b:
        return True
    try:
        return float(a.replace(",", "")) == float(b.replace(",", ""))
    except ValueError:
        pass
    # The app may add its unit: "12" -> "12.00 C".
    if _NUMBER_RE.fullmatch(a) and (m := _NUMBER_RE.match(b)) and not re.search(r"\d", b[m.end():]):
        return float(a.replace(",", "")) == float(m.group(0).replace(",", ""))
    return False
