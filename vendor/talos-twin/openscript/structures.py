"""
Structures of the AutoScript TEM API (Point, StagePosition, CameraAcquisitionSettings, AdornedImage, ...).

Every structure takes its fields as positional or keyword arguments in the documented order, e.g.
Point(1e-6, 2e-6) or StagePosition(x=0, y=0, z=10e-6). Unset fields are None. The field lists come from
openscript/_api.py; the few methods scripts use (AdornedImage.save, Variant.value, Limits.is_in, ...) are written here.
"""

from ._api import STRUCTURES

_PRIMITIVE_DEFAULTS = {"float": 0.0, "Real": 0.0, "int": 0, "Integral": 0, "bool": False, "str": ""}


class Structure:
    """Base of every openscript structure."""
    _fields = ()               # (name, type, optional)
    _repr_order = ()

    def __init__(self, *args, **kwargs):
        names = [f[0] for f in self._fields]
        if len(args) > len(names):
            raise TypeError("%s takes at most %d arguments" % (type(self).__name__, len(names)))
        for n in names:
            object.__setattr__(self, n, None)
        for n, v in zip(names, args):
            object.__setattr__(self, n, v)
        for k, v in kwargs.items():
            if k not in names:
                raise TypeError("%s has no field %r" % (type(self).__name__, k))
            object.__setattr__(self, k, v)

    def __setattr__(self, name, value):
        if not name.startswith("_") and name not in {f[0] for f in self._fields} and not hasattr(type(self), name):
            raise AttributeError("%s has no field %r" % (type(self).__name__, name))
        object.__setattr__(self, name, value)

    def _values(self):
        return [(f[0], getattr(self, f[0])) for f in self._fields]

    def __eq__(self, other):
        return type(other).__name__ == type(self).__name__ and all(
            getattr(other, n, None) == v for n, v in self._values())

    def __hash__(self):
        return hash((type(self).__name__,) + tuple(repr(v) for _n, v in self._values()))

    def __repr__(self):
        order = self._repr_order or [f[0] for f in self._fields]
        return "%s(%s)" % (type(self).__name__, ", ".join("%s=%s" % (n, _short(getattr(self, n))) for n in order
                                                         if getattr(self, n) is not None))

    def fill_defaults(self, everything=False):
        """Set unset fields to 0 / False / "" (only the required ones unless everything)."""
        for n, t, opt in self._fields:
            if getattr(self, n) is None and (everything or not opt) and t in _PRIMITIVE_DEFAULTS:
                object.__setattr__(self, n, _PRIMITIVE_DEFAULTS[t])
        return self


def _short(v):
    if type(v).__name__ == "ndarray":
        return "array(%s, %s)" % ("x".join(map(str, v.shape)), v.dtype)
    if isinstance(v, float):
        return "%.8g" % v
    if isinstance(v, str):
        return v                                  # as the AutoScript client prints them: label=SA 59000 x
    return repr(v)


# ---------------------------------------------------------------------------- structures with methods
class _Point:
    def __iter__(self):
        return iter((self.x, self.y))


class _StagePosition:
    @classmethod
    def create_from(cls, value):
        if isinstance(value, StagePosition):
            return value
        return cls(*value)

    convert_from = create_from


class _Variant:
    @property
    def value(self):
        for n in ("value_double", "value_int", "value_bool", "value_string"):
            v = getattr(self, n)
            if v is not None:
                return v
        return None

    @classmethod
    def convert_from(cls, value):
        if isinstance(value, Variant):
            return value
        if isinstance(value, bool):
            return cls(value_bool=value)
        if isinstance(value, int):
            return cls(value_int=value)
        if isinstance(value, str):
            return cls(value_string=value)
        return cls(value_double=float(value))


class _Limits:
    def is_in(self, value):
        return self.min <= value <= self.max


class _AdornedImage:
    """An image with its metadata: data is a numpy array (height x width)."""

    @property
    def width(self):
        return int(self.data.shape[1])

    @property
    def height(self):
        return int(self.data.shape[0])

    @property
    def bit_depth(self):
        return int(self.data.dtype.itemsize * 8)

    @property
    def encoding(self):
        return {"uint8": "Unsigned", "uint16": "Unsigned", "uint32": "Unsigned", "int8": "Signed", "int16": "Signed",
                "int32": "Signed", "float32": "FloatingPoint", "float64": "FloatingPoint"}.get(str(self.data.dtype), "")

    def save(self, path):
        """Write the image as TIFF (or PNG/JPEG by extension, 8-bit scaled for those) with Pillow."""
        import numpy as np
        from PIL import Image
        a = np.asarray(self.data)
        p = str(path)
        if p.lower().endswith((".png", ".jpg", ".jpeg", ".bmp")) and a.dtype != np.uint8:
            lo, hi = float(a.min()), float(a.max())
            a = ((a - lo) / ((hi - lo) or 1) * 255).astype(np.uint8)
        elif a.dtype in (np.int32, np.uint32, np.int64):
            a = a.astype(np.int32)
        Image.fromarray(a).save(p)

    @classmethod
    def load(cls, path):
        import numpy as np
        from PIL import Image
        return cls(np.array(Image.open(str(path))), None)


class _AdornedSpectrum:
    pass


class _OpticsAlignmentParameter:
    def __repr__(self):
        return "%s.%s" % (self.element, self.parameter)


_MIXINS = {"Point": _Point, "StagePosition": _StagePosition, "Variant": _Variant, "Limits": _Limits,
           "AdornedImage": _AdornedImage, "AdornedSpectrum": _AdornedSpectrum,
           "OpticsAlignmentParameter": _OpticsAlignmentParameter}

ALL = {}
for _name, (_module, _fields, _order) in sorted(STRUCTURES.items()):
    _bases = (_MIXINS[_name], Structure) if _name in _MIXINS else (Structure,)
    ALL[_name] = type(_name, _bases, {"_fields": tuple(_fields), "_repr_order": tuple(_order), "__module__": __name__,
                                      "__doc__": "%s(%s)" % (_name, ", ".join(f[0] for f in _fields))})
globals().update(ALL)
__all__ = sorted(ALL)


def make(name, fields=None):
    """Structure by name (unknown names give a plain Structure with those fields)."""
    cls = ALL.get(name)
    if cls is None:
        cls = type(name, (Structure,), {"_fields": tuple((k, None, True) for k in (fields or {}))})
    inst = cls()
    for k, v in (fields or {}).items():
        object.__setattr__(inst, k, v)
    return inst
