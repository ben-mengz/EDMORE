"""How it looks, without any window: both classes turn what happens into pictures (premultiplied RGBA, 8 bit)."""
from __future__ import annotations

import functools
import math
import subprocess
import sys
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

CLAY = (217, 119, 87)
PEACH = (244, 190, 164)
EMBER = (184, 78, 46)
IVORY = (250, 249, 245)
INK = (38, 37, 34)
QUIET = (110, 108, 100)

TEXT_SIZE = 14
LINE = 20
TEXT_WIDTH = 380  # of a line, at most
PILL = 36
BUTTON = 22
RADIUS = 23
ABOVE_PILL = 38  # from the middle of the drop
BELOW_PILL = 24
ACTING_S = 1.6  # after an action it still looks busy for a moment
MODES = {"error": "error", "needs": "needs", "ready": "listening", "act": "acting", "heard": "hearing"}

FONTS = {
    "darwin": (["/System/Library/Fonts/SFNS.ttf", "/System/Library/Fonts/Helvetica.ttc"],
               ["/System/Library/Fonts/PingFang.ttc", "/System/Library/Fonts/Hiragino Sans GB.ttc",
                "/System/Library/Fonts/STHeiti Medium.ttc"]),
    "win32": (["C:/Windows/Fonts/segoeui.ttf"], ["C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/simsun.ttc"]),
}


@functools.lru_cache(maxsize=None)
def font(wide: bool, size: int) -> Any:
    """`wide`: with Chinese, Japanese and Korean letters."""
    if sys.platform in FONTS:
        paths = FONTS[sys.platform][wide]
    else:
        pattern = "sans-serif:lang=zh-cn" if wide else "sans-serif"
        try:
            paths = [subprocess.run(["fc-match", "-f", "%{file}", pattern], capture_output=True, text=True, timeout=5).stdout]
        except (OSError, subprocess.TimeoutExpired):
            paths = []
    for path in paths:
        if path and Path(path).is_file():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default(size)


def font_for(text: str, size: int) -> Any:
    return font(any(ord(letter) > 0x2E7F for letter in text), size)


def wrap(text: str, face: Any, width: float) -> list[str]:
    lines = [""]
    for word in text.replace("\n", " ").split(" "):
        longer = f"{lines[-1]} {word}".strip()
        if face.getlength(longer) <= width:
            lines[-1] = longer
            continue
        if lines[-1]:
            lines.append("")
        for letter in word:  # a Chinese sentence is one long word
            if face.getlength(lines[-1] + letter) > width:
                lines.append("")
            lines[-1] += letter
    return lines


def newest(text: str, face: Any, width: float) -> str:
    """The end of a text that is too long: that is where the speaker is."""
    if face.getlength(text) <= width:
        return text
    while text and face.getlength("…" + text) > width:
        text = text[1:]
    return "…" + text.lstrip()


def mix(a: Any, b: Any, share: Any) -> Any:
    return a + (b - a) * share


def ease(share: float) -> float:
    share = min(1.0, max(0.0, share))
    return share * share * (3 - 2 * share)


class Spring:
    def __init__(self, value: float, stiffness: float = 190, damping: float = 21) -> None:
        self.value = self.target = value
        self.speed = 0.0
        self.stiffness, self.damping = stiffness, damping

    def step(self, seconds: float) -> float:
        for _ in range(4):
            part = min(seconds, 0.1) / 4
            self.speed += (self.stiffness * (self.target - self.value) - self.damping * self.speed) * part
            self.value += self.speed * part
        return self.value


def over(below: np.ndarray, colour: Any, alpha: np.ndarray) -> None:
    """Paints onto a premultiplied picture, in place."""
    alpha = np.clip(alpha, 0, 1)[..., None]
    below *= 1 - alpha
    below[..., :3] += np.asarray(colour, np.float32) / 255 * alpha
    below[..., 3:] += alpha


def finished(picture: np.ndarray) -> np.ndarray:
    return (np.clip(picture, 0, 1) * 255 + 0.5).astype(np.uint8)


class Drop:
    """The drop and the pill below it."""

    def __init__(self, scale: float) -> None:
        self.scale = scale
        self.width, self.height = 500, 300
        self.level = 0.0
        self.mode = "starting"
        self.lines = ["Starting"]
        self._before: tuple[list[str], float] = ([], 0.0)
        self._changed = -9.0
        self._acted = -9.0
        self._working = self._heard = False
        self._loud = 0.0
        self._bars = [0.0] * 5
        self._busy = Spring(0, 60, 14)
        self._size = Spring(0, 170, 17)  # it pops up with a little overshoot
        self._size.target = 1
        self._wide, self._tall = Spring(self._target_width()), Spring(PILL)
        self._time: float | None = None
        self._pill_key: Any = None
        self._pill_picture = np.zeros(0)
        self._phase = 0.0
        self._left: float | None = None
        side = 112  # points around the drop that its light reaches
        pixels = int(side * scale)
        axis = (np.arange(pixels, dtype=np.float32) + 0.5) / scale - side / 2
        dx, dy = np.meshgrid(axis, axis)
        self._field = (dx, dy, np.hypot(dx, dy), np.arctan2(dy, dx))

    # What happens

    def tell(self, kind: str, text: str, now: float) -> None:
        if kind == "act":
            self._acted = now
            if self.mode not in ("error", "needs"):
                self.mode = "acting"
            return
        if kind == "task":
            self._acted = -9.0
            return
        if kind == "state" and self.mode in ("acting", "listening", "hearing"):
            self._working = not text.startswith("Listening")
            self.mode = "acting" if self._working else "listening"
            self._acted = now
            if text == "Working":  # what was said stays readable
                return
        self.mode = MODES.get(kind, self.mode)
        face = font_for(text, round(TEXT_SIZE * self.scale))
        width = TEXT_WIDTH * self.scale
        lines = wrap(text, face, width) if kind in ("error", "needs") else [newest(text, face, width)]
        if not text or lines == self.lines:
            return
        # Speech grows word by word: that is no new text, so it does not fade.
        if not (kind == "heard" and self._heard):
            self._before, self._changed = (self.lines, self._size.value), now
        self.lines, self._heard = lines, kind == "heard"
        self._wide.target = self._target_width()
        self._tall.target = max(PILL, len(lines) * LINE + 16)

    def leave(self, now: float) -> None:
        if self._left is None:
            self._left = now
            self._size.target = 0

    def calm(self, now: float) -> bool:
        return self.mode == "listening" and self._loud < 0.05 and self._left is None and now - self._changed > 1

    def gone(self, now: float) -> bool:
        return self._left is not None and now - self._left > 0.35

    def _target_width(self) -> float:
        face = font_for(self.lines[0], round(TEXT_SIZE * self.scale))
        return max(face.getlength(line) for line in self.lines) / self.scale + 18 + 12 + BUTTON * 2 + 6 + 8

    # Where things are, in points

    def _pill(self) -> tuple[float, float, float, float]:
        return (self.width - self._wide.value) / 2, self.height - BELOW_PILL - self._tall.value, self._wide.value, self._tall.value

    def _middle(self) -> tuple[float, float]:
        return self.width / 2, self._pill()[1] - ABOVE_PILL

    def _buttons(self) -> dict[str, tuple[float, float]]:
        x, y, width, height = self._pill()
        right = x + width - 8 - BUTTON / 2
        return {"stop": (right - BUTTON - 6, y + height / 2), "quit": (right, y + height / 2)}

    def button(self, x: float, y: float) -> str:
        for name, (cx, cy) in self._buttons().items():
            if math.hypot(x - cx, y - cy) <= BUTTON / 2 + 2:
                return name
        return ""

    def solid(self) -> list[tuple[float, float, float, float]]:
        """The parts that take the mouse. Everything else lets it through."""
        half = RADIUS + 3
        x, y = self._middle()
        return [self._pill(), (x - half, y - half, 2 * half, 2 * half)]

    # Pictures

    def frame(self, now: float) -> np.ndarray:
        seconds = 0.0 if self._time is None else now - self._time
        self._time = now
        if self.mode == "acting" and not self._working and now - self._acted > ACTING_S:
            self.tell("state", "Listening", now)
        self._loud += (self.level - self._loud) * min(1, seconds * (18 if self.level > self._loud else 6))
        self._busy.target = 1.0 if self.mode in ("acting", "starting") else 0.0
        for spring in (self._busy, self._size, self._wide, self._tall):
            spring.step(seconds)
        self._phase += seconds * (0.9 + 2.2 * self._loud + 1.8 * self._busy.value)
        # The pill rarely changes, so it is drawn again only when it does.
        still = now - self._changed > 0.25 and self._size.value > 0.95
        key = (still, tuple(self.lines), self.mode, round(self._wide.value * self.scale), round(self._tall.value * self.scale))
        if not still or key != self._pill_key:
            self._pill_key = key
            pill = np.zeros((int(self.height * self.scale), int(self.width * self.scale), 4), np.float32)
            self._draw_pill(pill, now)
            self._pill_picture = finished(pill)
        picture = self._pill_picture.copy()
        self._draw_drop(picture, now)
        return picture

    def _draw_drop(self, picture: np.ndarray, now: float) -> None:
        dx, dy, distance, angle = self._field
        size = max(0.02, self._size.value)
        loud, busy, p = self._loud, max(0.0, self._busy.value), self._phase
        trouble = self.mode in ("error", "needs")
        radius = RADIUS * size * (1 + 0.03 * math.sin(p * 1.3) + 0.10 * loud)
        edge = 0.75 / self.scale

        def shape(turn: float, more: float) -> np.ndarray:
            wave = (np.sin(2 * angle + p * 0.9 + turn) * 0.50 + np.sin(3 * angle - p * 1.2 + 2 * turn) * 0.36
                    + np.sin(5 * angle + p * 1.7 - turn) * 0.14)
            return distance - radius * more * (1 + (0.055 + 0.17 * loud + 0.05 * busy) * wave)

        here = np.zeros((*distance.shape, 4), np.float32)
        body = shape(0.0, 1.0)
        light = np.exp(-np.maximum(body, 0) / (7 + 9 * loud + 4 * busy)) * (0.30 + 0.35 * loud + 0.15 * busy) * size
        over(here, CLAY, light * np.clip((54 - distance) / 16, 0, 1))
        over(here, PEACH, np.clip(0.5 - shape(2.1, 1.20) / (2 * edge), 0, 1) * 0.42)
        over(here, CLAY, np.clip(0.5 - shape(4.2, 1.10) / (2 * edge), 0, 1) * 0.45)
        # Slow currents of light and dark inside
        turn = p * 0.35
        across = (dx * math.cos(turn) + dy * math.sin(turn)) / radius
        along = (dy * math.cos(turn) - dx * math.sin(turn)) / radius
        current = np.sin(2.1 * across + 1.3 * np.sin(1.9 * along + p) + p * 0.6)
        colour = np.empty((*distance.shape, 3), np.float32)
        for i in range(3):
            colour[..., i] = np.where(current > 0, mix(CLAY[i], PEACH[i], current * 0.75), mix(CLAY[i], EMBER[i], -current * 0.8))
        shine = np.exp(-((dx + radius * 0.34) ** 2 + (dy + radius * 0.46) ** 2) / (2 * (radius * 0.30) ** 2)) * 0.5
        colour += (255 - colour) * shine[..., None]
        inside = np.clip(0.5 - body / (2 * edge), 0, 1)
        over(here, colour, inside)
        over(here, IVORY, np.exp(-((body + 0.9) / 0.9) ** 2) * 0.55)  # a bright rim

        ivory = np.zeros_like(distance)
        if trouble:
            ivory = np.maximum(self._capsule(0, -4.5, 5.5, 1.7), np.clip((2.0 - np.hypot(dx, dy - 7)) / edge / 2 + 0.5, 0, 1))
        else:
            for i in range(5):  # the voice, or a wave that runs through while it works
                heard = loud * (0.55 + 0.45 * math.sin(now * (9 + 2.3 * i) + 1.7 * i)) * (1.25 - 0.22 * abs(i - 2))
                works = 0.5 + 0.5 * math.sin(now * 7 - i * 0.95)
                want = max(heard, busy * works * 0.62)
                self._bars[i] += (want - self._bars[i]) * 0.45
                ivory = np.maximum(ivory, self._capsule((i - 2) * 5.4, 0, 0.6 + 9.5 * self._bars[i], 1.45))
        over(here, IVORY, ivory * 0.96 * min(1, size) * inside)

        half = here.shape[0] // 2
        cx, cy = (round(v * self.scale) for v in self._middle())
        part = picture[cy - half : cy - half + here.shape[0], cx - half : cx - half + here.shape[1]]
        part[:] = finished(part.astype(np.float32) / 255 * (1 - here[..., 3:]) + here)

    def _capsule(self, x: float, y: float, half: float, thick: float) -> np.ndarray:
        dx, dy = self._field[0] - x, self._field[1] - y
        away = np.hypot(dx, dy - np.clip(dy, -half, half))
        return np.clip((thick - away) * self.scale + 0.5, 0, 1)

    def _draw_pill(self, picture: np.ndarray, now: float) -> None:
        s = self.scale
        shown = ease((self._size.value - 0.45) / 0.5)
        if shown <= 0:
            return
        x, y, width, height = self._pill()
        y -= (1 - shown) * 10
        rows = slice(int((y - 14) * s), int((y + height + 24) * s))
        region = picture[rows]
        shift = y * s - rows.start
        shape = Image.new("L", (region.shape[1], region.shape[0]))
        box = (x * s, shift, (x + width) * s, shift + height * s)
        ImageDraw.Draw(shape).rounded_rectangle(box, PILL / 2 * s, fill=255)
        shadow = shape.filter(ImageFilter.GaussianBlur(7 * s))
        dark = np.roll(np.asarray(shadow, np.float32) / 255, round(4 * s), axis=0)
        over(region, (60, 35, 22), dark * 0.24 * shown)
        over(region, IVORY, np.asarray(shape, np.float32) / 255 * 0.96 * shown)

        # Text: the old one leaves upwards, the new one comes from below
        fresh = ease((now - self._changed) / 0.22)
        words = Image.new("L", shape.size)
        for lines, alpha, move in ((self._before[0], 1 - fresh, -7 * fresh), (self.lines, fresh, 7 * (1 - fresh))):
            if alpha <= 0.01:
                continue
            face = font_for("".join(lines), round(TEXT_SIZE * s))
            layer = Image.new("L", shape.size)
            pen = ImageDraw.Draw(layer)
            middle = shift + (height / 2 + move) * s
            for i, line in enumerate(lines):
                pen.text(((x + 18) * s, middle + (i - (len(lines) - 1) / 2) * LINE * s), line, fill=round(255 * alpha), font=face, anchor="lm")
            words = Image.fromarray(np.maximum(np.asarray(words), np.asarray(layer)))
        clip = np.asarray(words, np.float32) / 255
        clip[:, int((x + width - 8 - 2 * BUTTON - 12) * s):] = 0
        over(region, INK if self.mode != "listening" else QUIET, clip * shown)

        for name, (cx, cy) in self._buttons().items():
            sign = Image.new("L", (round(BUTTON * s) * 4,) * 2)
            pen, side = ImageDraw.Draw(sign), sign.width
            pen.ellipse((0, 0, side - 1, side - 1), fill=255)
            if name == "stop":
                pen.rounded_rectangle((side * 0.34, side * 0.34, side * 0.66, side * 0.66), side * 0.06, fill=0)
            sign = sign.resize((round(BUTTON * s),) * 2, Image.Resampling.LANCZOS)
            top, left = round((cy - BUTTON / 2) * s) - rows.start, round((cx - BUTTON / 2) * s)
            spot = region[top : top + sign.height, left : left + sign.width]
            if name == "stop":
                over(spot, CLAY if self.mode == "acting" else INK, np.asarray(sign, np.float32) / 255 * shown)
            else:
                over(spot, (228, 225, 215), np.asarray(sign, np.float32) / 255 * shown)
                axis = (np.arange(sign.width) + 0.5) / s - BUTTON / 2
                ax, ay = np.meshgrid(axis, axis)
                cross = np.minimum(np.abs(ax - ay), np.abs(ax + ay)) / math.sqrt(2)
                line = np.clip((0.8 - cross) * s + 0.5, 0, 1) * (np.maximum(np.abs(ax), np.abs(ay)) < 3.8)
                over(spot, QUIET, line * shown)


class Halo:
    """A light that glides after the pointer while the agent works, and a ring where it clicked."""

    CLICKS = ("click", "double_click", "right_click", "tap", "set", "drag")
    size = 150

    def __init__(self, scale: float) -> None:
        self.scale = scale
        self._x, self._y = Spring(0, 260, 27), Spring(0, 260, 27)
        self._shown = Spring(0, 90, 19)
        self._until = -9.0
        self._clicks: list[float] = []
        self._time: float | None = None
        pixels = int(self.size * scale)
        axis = (np.arange(pixels, dtype=np.float32) + 0.5) / scale - self.size / 2
        self._dx, self._dy = np.meshgrid(axis, axis)

    @property
    def x(self) -> float:
        return self._x.value

    @property
    def y(self) -> float:
        return self._y.value

    def tell(self, kind: str, text: str, now: float) -> None:
        if kind == "act":
            self._until = now + ACTING_S
            if text in self.CLICKS:
                self._clicks.append(now + 0.06)
        elif kind in ("task", "error", "needs"):
            self._until = min(self._until, now)

    def frame(self, now: float, pointer: tuple[float, float]) -> np.ndarray | None:
        seconds = 0.0 if self._time is None else now - self._time
        self._time = now
        if self._shown.value < 0.02:  # it was away: it appears where the pointer is
            for spring, value in ((self._x, pointer[0]), (self._y, pointer[1])):
                spring.value, spring.speed = value, 0.0
        self._x.target, self._y.target = pointer
        self._shown.target = 1.0 if now < self._until else 0.0
        for spring in (self._x, self._y, self._shown):
            spring.step(seconds)
        self._clicks = [when for when in self._clicks if now - when < 0.6]
        if self._shown.value < 0.02 and not self._clicks:
            return None
        picture = np.zeros((*self._dx.shape, 4), np.float32)
        # Stretched along its way like a comet
        speed = math.hypot(self._x.speed, self._y.speed)
        ux, uy = (self._x.speed / speed, self._y.speed / speed) if speed > 1 else (1.0, 0.0)
        stretch = 1 + min(1.6, speed / 900)
        along, across = self._dx * ux + self._dy * uy, self._dy * ux - self._dx * uy
        distance = np.hypot(along / stretch, across * math.sqrt(stretch))
        shown = min(1.0, max(0.0, self._shown.value))
        breath = 1 + 0.06 * math.sin(now * 5)
        fade = np.clip((self.size / 2 - np.hypot(self._dx, self._dy)) / 10, 0, 1)
        over(picture, CLAY, np.exp(-((distance / (17 * breath)) ** 2)) * 0.34 * shown * fade)
        over(picture, CLAY, np.exp(-(((distance - 15 * breath) / 1.3) ** 2)) * 0.75 * shown * fade)
        for when in self._clicks:
            share = (now - when) / 0.6
            if share < 0:
                continue
            grown = 1 - (1 - share) ** 3
            for radius, colour, weight in ((10 + 44 * grown, CLAY, 0.9), (6 + 28 * grown, PEACH, 0.8)):
                ring = np.exp(-(((np.hypot(self._dx, self._dy) - radius) / (2.6 - 1.4 * share)) ** 2))
                over(picture, colour, ring * weight * (1 - share) ** 1.2 * fade)
        return finished(picture)
