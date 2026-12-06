"""Small helpers that keep the Python engine a line-by-line port of the twin page (web/tem-alignment-twin.html).

The page's seeded generators use 32-bit integer arithmetic (Math.imul, >>>, |0); they are reproduced exactly so that a
seed gives the same column in Python as in the page.
"""

import copy
import math

M32 = 0xFFFFFFFF


class O(dict):
    """A JavaScript-like object: a dict whose keys are also attributes (S.stage.x)."""
    __slots__ = ()

    def __getattr__(self, k):
        try:
            return self[k]
        except KeyError:
            raise AttributeError(k) from None

    def __setattr__(self, k, v):
        self[k] = v

    def __delattr__(self, k):
        try:
            del self[k]
        except KeyError:
            raise AttributeError(k) from None


def obj(v):
    """Plain JSON data -> nested O (lists stay lists)."""
    if isinstance(v, dict):
        return O((k, obj(x)) for k, x in v.items())
    if isinstance(v, (list, tuple)):
        return [obj(x) for x in v]
    return v


def plain(v):
    """Nested O -> plain JSON data (a deep copy, like JSON.parse(JSON.stringify(v)))."""
    if isinstance(v, dict):
        return {str(k): plain(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [plain(x) for x in v]
    if isinstance(v, float) and v.is_integer() and abs(v) < 2**53:
        return v
    return v


def clone(v):
    return copy.deepcopy(v)


def deep_merge(dst, src):
    """The page's deepMerge: objects merge key by key, everything else (arrays included) is replaced."""
    for k, v in src.items():
        if isinstance(v, dict) and isinstance(dst.get(k), dict):
            deep_merge(dst[k], v)
        else:
            dst[k] = obj(v)
    return dst


def imul(a, b):
    return ((a & M32) * (b & M32)) & M32


def rng(a):
    """mulberry32, as rng() in the page: a function returning uniform numbers in [0, 1)."""
    state = [a & M32]

    def nxt():
        a = (state[0] + 0x6D2B79F5) & M32
        state[0] = a
        t = imul(a ^ (a >> 15), 1 | a)
        t = ((t + imul(t ^ (t >> 7), 61 | t)) & M32) ^ t
        return ((t ^ (t >> 14)) & M32) / 4294967296
    return nxt


def polar(r, lo, hi):
    m = lo + (hi - lo) * r()
    a = r() * math.pi * 2
    return O(x=m * math.cos(a), y=m * math.sin(a))


def hash3(x, y, s):
    h = (imul(int(x), 374761393) + imul(int(y), 668265263) + imul(int(s), 982451653)) & M32
    h = imul(h ^ (h >> 13), 1274126177)
    h ^= h >> 16
    return h / 4294967296


def clamp(v, a, b):
    return max(a, min(b, v))


def smooth(a, b, x):
    t = clamp((x - a) / (b - a), 0, 1)
    return t * t * (3 - 2 * t)


def hyp(v):
    return math.hypot(v.x, v.y)


def sub(a, b):
    return O(x=a.x - b.x, y=a.y - b.y)


def sign(v):
    return (v > 0) - (v < 0)


def js_round(v):
    """Math.round: halves go up."""
    return math.floor(v + 0.5)
