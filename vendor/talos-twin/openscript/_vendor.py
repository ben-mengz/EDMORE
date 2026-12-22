"""connect() fallback to the vendor's AutoScript TEM client for a real microscope (only if it is installed)."""

from . import structures as _st


def connect_vendor(host, port):
    try:
        from autoscript_tem_microscope_client import TemMicroscopeClient
    except ImportError:
        raise ImportError("the AutoScript TEM client is not installed (needed only for a real microscope)") from None
    m = TemMicroscopeClient()
    m.connect(host, int(port or 7521))
    return _Wrapped(m)


def to_vendor(value):
    """openscript structures -> the vendor client's own structures of the same name (recursively)."""
    if isinstance(value, _st.Structure):
        import autoscript_tem_microscope_client.structures as vst
        try:
            import autoscript_tem_microscope_client._structures_metadata as vmd
        except ImportError:
            vmd = None
        name = type(value).__name__
        cls = getattr(vst, name, None) or (getattr(vmd, name, None) if vmd else None)
        if cls is None:
            return value
        out = cls()
        for k, v in value._values():
            if v is not None:
                setattr(out, k, to_vendor(v))
        return out
    if isinstance(value, list):
        return [to_vendor(v) for v in value]
    if isinstance(value, tuple):
        return tuple(to_vendor(v) for v in value)
    return value


class _Wrapped:
    """The vendor client (or one of its objects) with openscript structures converted on the way in."""

    def __init__(self, target):
        object.__setattr__(self, "_target", target)

    def __getattr__(self, name):
        v = getattr(self._target, name)
        if callable(v) and not isinstance(v, type):
            def call(*args, **kwargs):
                r = v(*[to_vendor(a) for a in args], **{k: to_vendor(a) for k, a in kwargs.items()})
                return _wrap(r)
            return call
        return _wrap(v)

    def __setattr__(self, name, value):
        setattr(self._target, name, to_vendor(value))

    def __dir__(self):
        return dir(self._target)

    def __repr__(self):
        return repr(self._target)


def _wrap(v):
    """Wrap API objects (not values) so deeper calls are converted too."""
    mod = type(v).__module__ or ""
    if mod.startswith("autoscript_tem_microscope_client") and ".tem_microscope" in mod or \
            type(v).__name__ in ("ApertureMechanism", "ScanningDetector", "CameraDetector", "EdsDetector", "Lens",
                                 "BiPrism", "DetectorSegment"):
        return _Wrapped(v)
    return v
