"""
The openscript wire format: framed JSON with binary attachments over one TCP connection.

A client opens the connection with the 8 bytes MAGIC (b"OPNS" + version). Then every message, in both directions, is

    u32 length | JSON (UTF-8) | u32 count | count x (u64 length | bytes)

all big-endian. Requests are {"id", "object", "method", "args"}; replies {"id", "result"} or
{"id", "error": {"code", "type", "message"}}. Values that JSON cannot hold are tagged objects:

    {"$b": i}                               bytes, attachment i
    {"$nd": i, "dtype": "<u2", "shape": []} numpy array, attachment i
    {"$s": "Point", "f": {"x": 1.0}}        structure (fields that are None are left out)
    {"$h": "C2", "t": "ApertureMechanism"}  handle of a dynamic object on the server
    {"$d": [[key, value], ...]}             dict
"""

import json
import struct

MAGIC = b"OPNS\x00\x00\x00\x01"


class WireError(Exception):
    pass


def _recv_exact(sock, n):
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(min(n - len(buf), 1 << 20))
        if not chunk:
            raise ConnectionError("connection closed")
        buf += chunk
    return bytes(buf)


def send_message(sock, obj, blobs=()):
    data = json.dumps(obj, separators=(",", ":"), allow_nan=True).encode("utf-8")
    parts = [struct.pack(">I", len(data)), data, struct.pack(">I", len(blobs))]
    for b in blobs:
        parts.append(struct.pack(">Q", len(b)))
        parts.append(b)
    sock.sendall(b"".join(parts))


def recv_message(sock):
    (n,) = struct.unpack(">I", _recv_exact(sock, 4))
    obj = json.loads(_recv_exact(sock, n).decode("utf-8"))
    (count,) = struct.unpack(">I", _recv_exact(sock, 4))
    blobs = []
    for _ in range(count):
        (k,) = struct.unpack(">Q", _recv_exact(sock, 8))
        blobs.append(_recv_exact(sock, k))
    return obj, blobs


def struct_fields(name):
    """Field names of a structure, in constructor order."""
    from ._api import STRUCTURES
    entry = STRUCTURES.get(name)
    return [f[0] for f in entry[1]] if entry else None


def encode(value, blobs, handle_type=None, item_handle_type=None):
    """value -> JSON-able object; binary parts are appended to blobs. handle_type names the dynamic-object type of a
    handle (the server knows it from the call's return type)."""
    import numpy as np
    if value is None or isinstance(value, (bool, str)):
        return value
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, (bytes, bytearray, memoryview)):
        blobs.append(bytes(value))
        return {"$b": len(blobs) - 1}
    if isinstance(value, np.ndarray):
        a = np.ascontiguousarray(value)
        blobs.append(a.tobytes())
        return {"$nd": len(blobs) - 1, "dtype": a.dtype.str, "shape": list(a.shape)}
    if isinstance(value, (list, tuple)):
        return [encode(v, blobs, item_handle_type) for v in value]
    if isinstance(value, dict):
        return {"$d": [[encode(k, blobs), encode(v, blobs)] for k, v in value.items()]}
    if getattr(value, "_handle", None) is not None and hasattr(value, "_oid"):
        value = value._handle
    if is_handle(value):
        return {"$h": value.id, "t": getattr(value, "type_name", None) or handle_type}
    name = type(value).__name__
    fields = struct_fields(name)
    if fields is not None:
        out = {}
        for f in fields:
            try:
                v = getattr(value, f)
            except Exception:                    # noqa: BLE001 - a field the object cannot give is left out
                continue
            if v is not None:
                out[f] = encode(v, blobs)
        return {"$s": name, "f": out}
    if hasattr(value, "value") and type(value).__module__.endswith("enumerations"):
        return value.value
    raise WireError("cannot send a %s" % name)


def is_handle(value):
    return type(value).__name__ in ("DynamicObjectHandle", "Handle") and hasattr(value, "id")


def decode(obj, blobs, make_struct, make_handle):
    import numpy as np
    if isinstance(obj, list):
        return [decode(v, blobs, make_struct, make_handle) for v in obj]
    if not isinstance(obj, dict):
        return obj
    if "$b" in obj:
        return blobs[obj["$b"]]
    if "$nd" in obj:
        return np.frombuffer(blobs[obj["$nd"]], dtype=np.dtype(obj["dtype"])).reshape(obj["shape"]).copy()
    if "$s" in obj:
        return make_struct(obj["$s"], {k: decode(v, blobs, make_struct, make_handle) for k, v in obj["f"].items()})
    if "$h" in obj:
        return make_handle(obj["$h"], obj.get("t"))
    if "$d" in obj:
        return {decode(k, blobs, make_struct, make_handle): decode(v, blobs, make_struct, make_handle) for k, v in obj["$d"]}
    raise WireError("unknown value %r" % (obj,))
