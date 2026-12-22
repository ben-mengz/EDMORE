"""
The types the twin's AutoScript handlers build their answers from: the vendor's (when the AutoScript wheels are
installed, so the AutoScript server on the same port works) or openscript's own.

    DT, DTD                 data types of calls (catalog.py return types)
    DynamicObjectHandle     a handle of a dynamic object (aperture mechanism, detector, ...)
    st, md_mod              structures and metadata structures (Point, AdornedImage, AdornedImageMetadataOptics, ...)
    HAVE_AUTOSCRIPT         True when the vendor client is used

TEM_TWIN_OPENSCRIPT_ONLY=1 uses openscript's types even when the wheels are installed (no AutoScript server then).
"""

import os

HAVE_AUTOSCRIPT = False
if os.environ.get("TEM_TWIN_OPENSCRIPT_ONLY", "").strip() not in ("1", "true", "yes"):
    try:
        from autoscript_core.common import DataType as DT, DataTypeDefinition as DTD          # noqa: F401
        from autoscript_core.serialization import DynamicObjectHandle                            # noqa: F401
        from autoscript_tem_microscope_client import structures as st                            # noqa: F401
        import autoscript_tem_microscope_client._structures_metadata as md_mod                   # noqa: F401
        HAVE_AUTOSCRIPT = True
    except ImportError:
        pass

if not HAVE_AUTOSCRIPT:
    import sys
    from pathlib import Path
    try:
        import openscript                                                                         # noqa: F401
    except ImportError:                       # openscript sits next to tem_twin3 in vendor/talos-twin
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from openscript import structures as st                                                       # noqa: F401
    md_mod = st

    class DT:
        """Data types of the call catalogue (only what the twin compares against)."""
        VOID = "Void"
        BOOL = "Bool"
        INT32 = "Int32"
        INT64 = "Int64"
        DOUBLE = "Double"
        STRING = "String"
        BYTE_ARRAY = "ByteArray"
        LIST_PRIMARY_ID = "List"
        STRUCTURE_PRIMARY_ID = "Structure"
        DYNAMIC_OBJECT_HANDLE_PRIMARY_ID = "DynamicObjectHandle"

    class DTD:
        def __init__(self, primary_id, secondary_id=None, template_argument=None):
            self.primary_id, self.secondary_id, self.template_argument = primary_id, secondary_id, template_argument

        def __eq__(self, other):
            if isinstance(other, DTD):
                return (self.primary_id, self.secondary_id, self.template_argument) == \
                    (other.primary_id, other.secondary_id, other.template_argument)
            return False

        def __hash__(self):
            return hash((self.primary_id, self.secondary_id))

        def __repr__(self):
            return "DTD(%s, %s, %s)" % (self.primary_id, self.secondary_id, self.template_argument)

    class DynamicObjectHandle:
        def __init__(self, id_):
            self.id = id_

        def __repr__(self):
            return "DynamicObjectHandle(%r)" % (self.id,)


def primary(dtd):
    return getattr(dtd, "primary_id", dtd)


def handle_type_of(rt):
    """(type of a returned handle, type of handles in a returned list) from a call's return type."""
    if rt is None or not hasattr(rt, "primary_id"):
        return None, None
    if rt.primary_id == DT.DYNAMIC_OBJECT_HANDLE_PRIMARY_ID:
        return rt.secondary_id, None
    t = getattr(rt, "template_argument", None)
    if rt.primary_id == DT.LIST_PRIMARY_ID and t is not None and getattr(t, "primary_id", None) == DT.DYNAMIC_OBJECT_HANDLE_PRIMARY_ID:
        return None, t.secondary_id
    return None, None


def make_struct(name, fields):
    """A structure of the active types by name, with these fields."""
    if not HAVE_AUTOSCRIPT:
        return st.make(name, fields)
    cls = getattr(st, name, None) or getattr(md_mod, name, None)
    if cls is None:
        raise ValueError("unknown structure %s" % name)
    try:
        return cls(**fields)                 # some vendor structures have read-only fields (MagnificationData)
    except TypeError:
        inst = cls()
        for k, v in fields.items():
            setattr(inst, k, v)
        return inst


def make_handle(hid, type_name=None):
    return DynamicObjectHandle(hid)
