"""
The twin's API port (7524): one listener for both clients.

A client that opens with openscript's MAGIC is served by openscript.server; any other client is an AutoScript client
and is served by OrcServer (only when the AutoScript wheels are installed; without them it is told to use openscript).
"""

import logging
import os
import socket
import threading
import time

from . import api_backend
from .api_errors import TwinApiError

log = logging.getLogger("tem_twin.api")


class TwinApiServer:
    def __init__(self, dispatcher, host="0.0.0.0", port=7524):
        path = os.environ.get("TEM_TWIN_CALL_LOG")          # debugging: every call, its arguments and its answer
        if path:
            dispatcher = _logged(dispatcher, path)
        self.dispatcher = dispatcher
        self.host, self.port = host, port
        self._call_lock = threading.Lock()   # one call at a time, like the real server (shared by both protocols)
        self._stop = threading.Event()
        self._listener = None
        self.orc = None
        if api_backend.HAVE_AUTOSCRIPT:
            from .orc_server import OrcServer
            self.orc = OrcServer(dispatcher, host=host, port=port)
            self.orc._call_lock = self._call_lock

    def serve_forever(self):
        self._listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._listener.bind((self.host, self.port))
        self._listener.listen(8)
        log.info("Twin API listening on %s:%d (openscript%s)", self.host, self.port,
                 " and AutoScript" if self.orc else "; AutoScript wheels not installed")
        while not self._stop.is_set():
            try:
                conn, addr = self._listener.accept()
            except OSError:
                break
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            threading.Thread(target=self._serve, args=(conn, addr), daemon=True).start()

    def start(self):
        t = threading.Thread(target=self.serve_forever, daemon=True)
        t.start()
        return t

    def stop(self):
        self._stop.set()
        if self._listener:
            self._listener.close()

    def _serve(self, conn, addr):
        from openscript import _wire
        try:
            conn.settimeout(10.0)
            head = b""
            try:                                     # an AutoScript client speaks first too; 10 s is plenty
                while len(head) < len(_wire.MAGIC):
                    head = conn.recv(len(_wire.MAGIC), socket.MSG_PEEK)
                    if not head or not _wire.MAGIC.startswith(head):
                        break
                    if len(head) < len(_wire.MAGIC):
                        time.sleep(0.01)
            except socket.timeout:
                pass
            conn.settimeout(None)
            if head[:len(_wire.MAGIC)] == _wire.MAGIC:
                conn.recv(len(_wire.MAGIC))
                self._serve_openscript(conn, addr)
            elif self.orc is not None:
                self.orc._serve_connection(conn, addr)
            else:
                log.warning("A client from %s:%d did not speak openscript. The AutoScript wheels are not installed, so "
                            "only openscript clients are served: from openscript import TemMicroscopeClient", *addr)
                conn.close()
        except Exception:                                    # noqa: BLE001
            log.exception("connection from %s:%d", *addr)
            conn.close()

    def _serve_openscript(self, conn, addr):
        from openscript.server import serve_connection
        log.info("openscript client connected from %s:%d", *addr)
        try:
            serve_connection(conn, self.dispatcher, api_backend.make_struct, api_backend.make_handle,
                             api_backend.handle_type_of, lock=self._call_lock,
                             info={"server": "TEM twin", "autoscript": bool(self.orc)},
                             error_code=lambda ex: getattr(ex, "code", TwinApiError.GENERAL_ERROR),
                             quiet=(TwinApiError,))
        finally:
            log.info("openscript client %s:%d disconnected", *addr)
            conn.close()


def _logged(dispatcher, path):
    def call(object_id, method, args):
        try:
            rt, value = dispatcher(object_id, method, args)
        except Exception as ex:
            with open(path, "a", encoding="utf-8") as f:
                f.write("%s %s %s -> !! %s\n" % (object_id.replace("TemMicroscope.", "", 1), method, _show(args), ex))
            raise
        with open(path, "a", encoding="utf-8") as f:
            f.write("%s %s %s -> %s\n" % (object_id.replace("TemMicroscope.", "", 1), method, _show(args), _show(value)))
        return rt, value
    return call


def _show(v):
    """Protocol-independent text of a value (structures by their fields)."""
    from openscript._wire import struct_fields
    if isinstance(v, (list, tuple)):
        return "[%s]" % ", ".join(_show(x) for x in v)
    if hasattr(v, "shape") and hasattr(v, "dtype"):
        return "array%s:%s" % (tuple(v.shape), v.dtype)
    if type(v).__name__ in ("DynamicObjectHandle", "Handle"):
        return "H(%s)" % v.id
    f = struct_fields(type(v).__name__)
    if f is not None:
        return "%s(%s)" % (type(v).__name__, ",".join("%s=%s" % (k, _show(getattr(v, k, None))) for k in f
                                                     if getattr(v, k, None) is not None))
    if isinstance(v, float):
        return "%.6g" % v
    return repr(v)[:80]
