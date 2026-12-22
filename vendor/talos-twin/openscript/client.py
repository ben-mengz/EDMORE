"""
TemMicroscopeClient: the AutoScript TEM API names, talking to the TEM twin over the openscript wire format.

    from openscript import TemMicroscopeClient
    m = TemMicroscopeClient()
    m.connect("127.0.0.1", 7524)
    m.optics.magnification.value = 59000
    img = m.acquisition.acquire_camera_image("BM_Ceta", 512, 0.1)

Every attribute path, property and method of the API is built from the tables in openscript/_api.py.
"""

import itertools
import socket
import threading

from . import _wire
from . import structures as _st
from ._api import CALLS, STATIC

DEFAULT_PORT = 7524


class ApiException(Exception):
    """A call the server refused or that failed there. code is the server's error code."""

    def __init__(self, message, code=None, type_name=None):
        super().__init__(message)
        self.code = code
        self.type_name = type_name


class Handle:
    """A dynamic object on the server (an aperture mechanism, a detector, ...)."""
    __slots__ = ("id", "type_name")

    def __init__(self, id_, type_name=None):
        self.id = id_
        self.type_name = type_name

    def __repr__(self):
        return "Handle(%r, %r)" % (self.id, self.type_name)


# ------------------------------------------------------------------------------ the API tree from the tables
def _build_tree():
    tree = {}

    def node(oid):
        return tree.setdefault(oid, {"children": {}, "get": {}, "set": {}, "call": {}})

    node("")
    for oid, attr in STATIC.items():
        parent = oid.rsplit(".", 1)[0] if "." in oid else ""
        node(parent)["children"][attr] = oid
        node(oid)
    for oid, method, py, kind, params, rt in CALLS:
        node(oid)[kind][py] = (method, params)
    return tree


TREE = _build_tree()


def _bind(params, args, kwargs, where):
    """Python arguments -> the positional list sent to the server (missing trailing arguments left out)."""
    if params and isinstance(params[0], str) and params[0].startswith("*"):
        return list(args)
    names = [p[0] for p in params]
    out = list(args)
    if len(out) > len(names):
        raise TypeError("%s takes %d arguments (%d given)" % (where, len(names), len(out)))
    for k, v in kwargs.items():
        if k not in names:
            raise TypeError("%s got an unexpected argument %r" % (where, k))
        i = names.index(k)
        if i < len(args):
            raise TypeError("%s got multiple values for %r" % (where, k))
        while len(out) <= i:
            out.append(_MISSING)
        out[i] = v
    for i, p in enumerate(params[:len(out)]):
        if out[i] is _MISSING:
            out[i] = None
        else:
            out[i] = _convert(out[i], p[1])
    missing = [p[0] for p in params[len(out):] if not p[2]]
    if missing:
        raise TypeError("%s missing argument%s %s" % (where, "s" if len(missing) > 1 else "", ", ".join(missing)))
    return out


_MISSING = object()


def _convert(value, type_name):
    """Lists and tuples become the structure the parameter wants (StagePosition from [x, y, z], Point from (x, y))."""
    if type_name and type_name in _st.ALL and type_name not in ("Variant",):
        if isinstance(value, (list, tuple)):
            return _st.ALL[type_name](*value)
        if value is not None and not isinstance(value, _st.Structure) and type(value).__name__ != type_name:
            raise TypeError("Expected a %s, got %s %r" % (type_name, type(value).__name__, value))
    if type_name == "Variant" and isinstance(value, (int, float, bool, str)):
        return _st.Variant.convert_from(value)
    return value


class _Node:
    """One object of the API: Optics, Optics.Magnification, or a dynamic object (with a handle)."""

    def __init__(self, client, oid, handle=None):
        object.__setattr__(self, "_client", client)
        object.__setattr__(self, "_oid", oid)
        object.__setattr__(self, "_handle", handle)
        object.__setattr__(self, "_spec", TREE.get(oid) or {"children": {}, "get": {}, "set": {}, "call": {}})
        object.__setattr__(self, "_cache", {})

    def __getattr__(self, name):
        spec = self._spec
        if name in self._cache:
            return self._cache[name]
        if name in spec["children"]:
            if name not in self._cache:
                self._cache[name] = _Node(self._client, spec["children"][name])
            return self._cache[name]
        if name in spec["get"]:
            return self._call(spec["get"][name][0], [])
        if name in spec["call"]:
            method, params = spec["call"][name]
            where = "%s.%s()" % (self._path(), name)

            def call(*args, **kwargs):
                return self._call(method, _bind(params, args, kwargs, where))
            call.__name__ = name
            return call
        if name in spec["set"]:
            raise AttributeError("%s.%s can only be set" % (self._path(), name))
        raise AttributeError("%s has no attribute %r" % (self._path(), name))

    def __setattr__(self, name, value):
        spec = self._spec
        if name not in spec["set"]:
            if name in spec["get"]:
                raise AttributeError("%s.%s is read-only" % (self._path(), name))
            raise AttributeError("%s has no attribute %r" % (self._path(), name))
        method, params = spec["set"][name]
        ptype = params[0][1] if params and isinstance(params[0], tuple) else None
        self._call(method, [_convert(value, ptype)])

    def __dir__(self):
        s = self._spec
        return sorted(set(s["children"]) | set(s["get"]) | set(s["set"]) | set(s["call"]))

    def __repr__(self):
        return "<openscript %s>" % self._path()

    def _path(self):
        if self._handle is not None:
            return "%s(%r)" % (self._oid.split(".", 1)[-1], self._handle.id)
        return "microscope" + "".join("." + STATIC[".".join(self._oid.split(".")[:i + 1])]
                                      for i in range(len(self._oid.split("."))) if self._oid)

    def _call(self, method, args):
        if self._handle is not None:
            args = [self._handle] + list(args)
        return self._client._perform_call(self._oid, method, args)


class _ClientInfo:
    @property
    def version(self):
        from . import __version__
        return "openscript " + __version__


class TemMicroscopeClient:
    """Same names as autoscript_tem_microscope_client.TemMicroscopeClient; talks to the TEM twin."""

    def __init__(self):
        self._sock = None
        self._lock = threading.Lock()
        self._ids = itertools.count(1)
        self._root = _Node(self, "")
        self.server_host = None

    # ------------------------------------------------------------------ connection
    def connect(self, host="localhost", port=None, timeout=10.0, vendor_fallback=True):
        """Connect to a twin (openscript server).

        If the server does not speak openscript (a real AutoScript server on a microscope PC) and the vendor's
        AutoScript TEM client is installed, this client connects through it instead and passes every call on, so the
        same script runs on the twin and on the microscope. Without the vendor client (or with vendor_fallback=False)
        a ConnectionError is raised."""
        port = int(port or DEFAULT_PORT)
        self.disconnect()
        print("Client connecting to [%s:%d]..." % (host, port))
        s = socket.create_connection((host, port), timeout=timeout)
        s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        reply = None
        try:
            s.settimeout(min(timeout, 3.0))           # a server that is not a twin does not answer the greeting
            s.sendall(_wire.MAGIC)
            reply, _ = _wire.recv_message(s)
        except (OSError, ValueError, ConnectionError):
            pass
        if not isinstance(reply, dict) or reply.get("hello") != "openscript":
            s.close()
            if vendor_fallback:
                try:
                    from ._vendor import connect_vendor
                    object.__setattr__(self, "_vendor", connect_vendor(host, port))
                    self.server_host = host
                    print("Client connected to [%s:%d] through the AutoScript client (not a twin)" % (host, port))
                    return
                except ImportError:
                    pass
            raise ConnectionError("%s:%d is not an openscript server (a twin). For a real microscope, install the "
                                  "vendor's AutoScript TEM client." % (host, port))
        s.settimeout(None)
        self._sock = s
        self.server_host = host
        self.server_info = reply
        print("Client connected to [%s:%d]" % (host, port))

    def disconnect(self):
        v = self.__dict__.pop("_vendor", None)
        if v is not None:
            try:
                v.disconnect()
            except Exception:                         # noqa: BLE001
                pass
        if self._sock is not None:
            try:
                self._sock.close()
            finally:
                self._sock = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.disconnect()

    # ------------------------------------------------------------------ the API
    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        v = self.__dict__.get("_vendor")
        if v is not None:
            return getattr(v, name)
        return getattr(self._root, name)

    @property
    def is_twin(self):
        """True when connected to a twin, False when passing calls to the vendor client."""
        return self._sock is not None

    def __dir__(self):
        return sorted(set(dir(self._root)) | {"connect", "disconnect", "server_host"})

    @property
    def service(self):
        v = self.__dict__.get("_vendor")
        if v is not None:
            return v.service
        svc = self._root.service
        auto = svc.autoscript
        if "client" not in auto._cache:
            auto._cache["client"] = _ClientInfo()
        return svc

    def _perform_call(self, oid, method, args):
        if self._sock is None:
            raise ApiException("Not connected: call connect(host, port) first")
        blobs = []
        req = {"id": next(self._ids), "object": oid, "method": method, "args": [_wire.encode(a, blobs) for a in args]}
        with self._lock:
            try:
                _wire.send_message(self._sock, req, blobs)
                reply, rblobs = _wire.recv_message(self._sock)
            except (OSError, ConnectionError) as ex:
                self.disconnect()
                raise ApiException("Connection to the server lost (%s)" % ex) from None
        if "error" in reply:
            e = reply["error"]
            raise ApiException(e.get("message", ""), e.get("code"), e.get("type"))
        return _wire.decode(reply.get("result"), rblobs, _st.make, self._make_handle)

    def _make_handle(self, hid, type_name):
        oid = "DynamicObjects." + type_name if type_name else None
        if oid in TREE:
            return _dynamic_class(type_name)(self, oid, Handle(hid, type_name))
        return Handle(hid, type_name)


_DYNAMIC_CLASSES = {}


def _dynamic_class(type_name):
    """A _Node subclass named like the API's class (ApertureMechanism, ScanningDetector, ...)."""
    cls = _DYNAMIC_CLASSES.get(type_name)
    if cls is None:
        cls = _DYNAMIC_CLASSES[type_name] = type(type_name, (_Node,), {"__module__": __name__})
    return cls
