"""Carries out `click #N`, `set #N "text"` and the like with the ordinary mouse and keyboard."""
from __future__ import annotations

import asyncio
import time
from dataclasses import replace
from typing import Any, Awaitable, Callable

from ..types import ActionCommand, ActionResult
from .provider import ControlProvider
from .table import TEXT_ROLES, clean, same_value

Execute = Callable[[ActionCommand], Awaitable[ActionResult]]
ToModel = Callable[[float, float], tuple[float, float]]


async def execute_on_control(
    cmd: ActionCommand,
    provider: ControlProvider,
    execute: Execute,
    to_model: ToModel,
    *,
    select_all_keys: list[str],
    is_cancelled: Callable[[], bool] = lambda: False,
) -> ActionResult:
    """Point at the control where it is now, act through `execute`, and for `set` read the field back."""
    t0 = time.perf_counter()

    def result(done: ActionCommand, ok: bool, error: str | None = None, note: str = "") -> ActionResult:
        return ActionResult(command=done, ok=ok, error=error, note=note,
                            elapsed_ms=(time.perf_counter() - t0) * 1000.0)

    ref = int(cmd.args["ref"])
    control = provider.latest.get(ref) if provider.latest is not None else None
    if control is None:
        return result(cmd, False, f"there is no control #{ref} in the current list; use the latest list or X Y")
    if not control.enabled:
        return result(cmd, False, f"{control.label()} is disabled")
    if cmd.verb == "set" and control.role not in TEXT_ROLES:
        return result(cmd, False, f"{control.label()} is not a text field; use click")
    if cmd.verb == "set" and control.role == "combobox" and control.value is not None and not control.focused:
        # A drop-down list takes no typed text in most apps: open it and pick the entry.
        opened = await _point(cmd, "click", control, provider, execute, to_model)
        return replace(opened, command=replace(opened.command, verb="set"),
                       note=f"{control.label()} opened; now click the entry you want") if opened.ok else opened

    if cmd.verb != "set":
        return await _point(cmd, cmd.verb, control, provider, execute, to_model)

    clicked = await _point(cmd, "click", control, provider, execute, to_model)
    done = replace(clicked.command, verb="set", args={**clicked.command.args, "text": cmd.args["text"]})
    if not clicked.ok:
        return result(done, False, clicked.error)
    text = str(cmd.args["text"])
    steps = [ActionCommand("hotkey", {"keys": select_all_keys}, raw="+".join(select_all_keys))]
    steps.append(
        ActionCommand("type", {"text": text}, raw=cmd.raw) if text
        else ActionCommand("press", {"keys": ["delete" if select_all_keys[0] == "ctrl" else "backspace"]}, raw="delete")
    )
    for step in steps:
        if is_cancelled():
            return result(done, False, "stopped")
        await asyncio.sleep(0.03)
        res = await execute(step)
        if not res.ok:
            return result(done, False, res.error)
    if control.secure:
        return result(done, True, note=f"{control.label()} typed (password fields are not read back)")

    read: str | None = None
    for pause in (0.06, 0.12, 0.25):  # the app publishes the new value with a short delay
        await asyncio.sleep(pause)
        read = await provider.value(control)
        if read is None or same_value(text, read):
            break
    if read is None:
        return result(done, True, note=f"{control.label()} typed; its value could not be read back")
    reads = f'reads "{clean(read, 60)}"'
    if same_value(text, read):
        return result(done, True, note=f"{control.label()} now {reads}")
    return result(done, False, f"{control.label()} {reads}, not \"{clean(text, 60)}\"")


async def _point(
    cmd: ActionCommand,
    verb: str,
    control: Any,
    provider: ControlProvider,
    execute: Execute,
    to_model: ToModel,
) -> ActionResult:
    rect = await provider.rect(control)
    if rect is None or rect[2] < 1 or rect[3] < 1:
        return ActionResult(command=cmd, ok=False, error=f"{control.label()} is no longer on the screen")
    if not control.onscreen or max(abs(a - b) for a, b in zip(rect, control.rect)) > 3:
        # Scrolled out, or moved since the list was read: point at it only where a new reading shows it in view.
        now = None
        for scroll in (False, True) if control.onscreen else (True,):  # it may have left the view only just now
            if scroll:
                await provider.scroll_into_view(control)
                await asyncio.sleep(0.25)
            table = await provider.snapshot()
            now = table.get(control.ref) if table is not None else None
            if now is not None and now.onscreen:
                break
        if now is None or not now.onscreen:
            if verb == "click" and not cmd.args.get("button") and await provider.press(control):
                return ActionResult(command=cmd, ok=True, note=f"{control.label()} chosen without the mouse")
            hint = "use the arrow keys and enter" if control.role == "menuitem" else "scroll first"
            return ActionResult(command=cmd, ok=False,
                                error=f"{control.label()} is out of view and could not be brought into view; {hint}")
        rect = now.rect
    x, y = to_model(rect[0] + rect[2] / 2.0, rect[1] + rect[3] / 2.0)
    args = {k: v for k, v in cmd.args.items() if k not in ("ref", "text")}
    res = await execute(ActionCommand(verb, {**args, "x": round(x, 1), "y": round(y, 1)}, raw=cmd.raw))
    return replace(res, note=control.label())
