"""
Enumerations of the AutoScript TEM API (CameraType, OpticalMode, DetectorType, ...).

Members are plain strings, as in the AutoScript client: CameraType.BM_CETA == "BM_Ceta".
"""

from ._api import ENUMERATIONS


class Enumeration:
    @classmethod
    def get_all_items(cls):
        return [v for k, v in vars(cls).items() if not k.startswith("_") and isinstance(v, (str, int))]

    @classmethod
    def explain(cls, value):
        for k, v in vars(cls).items():
            if v == value and not k.startswith("_"):
                return "%s.%s" % (cls.__name__, k)
        return repr(value)


ALL = {}
for _name, _members in sorted(ENUMERATIONS.items()):
    ALL[_name] = type(_name, (Enumeration,), dict(_members, __module__=__name__))
globals().update(ALL)
__all__ = sorted(ALL)
