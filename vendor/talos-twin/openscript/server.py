"""
Server side of the openscript wire format, for a twin that answers (object id, call name, arguments) calls.

    from openscript.server import serve_connection
    serve_connection(sock, dispatcher, ...)     # after the client's MAGIC has been read

dispatcher(object_id, method, args) returns (return type, value); the return type only tells the server which
dynamic-object type a returned handle has (handle_type_of).
"""

import logging
import traceback

from . import _wire

log = logging.getLogger("openscript.server")


def serve_connection(sock, dispatcher, make_struct, make_handle, handle_type_of=lambda rt: (None, None), lock=None,
                     info=None, error_code=lambda ex: None, quiet=()):
    """Serve one client until it disconnects. The client's MAGIC must already have been read from sock."""
    from . import __version__
    _wire.send_message(sock, dict({"hello": "openscript", "version": __version__}, **(info or {})))
    while True:
        try:
            req, blobs = _wire.recv_message(sock)
        except (ConnectionError, OSError):
            return
        rid = req.get("id")
        oid, method = req.get("object", ""), req.get("method", "")
        try:
            args = [_wire.decode(a, blobs, make_struct, make_handle) for a in req.get("args", [])]
            if lock is not None:
                with lock:
                    rt, value = dispatcher(oid or "TemMicroscope", method, args)
            else:
                rt, value = dispatcher(oid or "TemMicroscope", method, args)
            htype, itype = handle_type_of(rt)
            out = []
            result = _wire.encode(value, out, htype, itype)
            _wire.send_message(sock, {"id": rid, "result": result}, out)
        except (ConnectionError, BrokenPipeError):
            return
        except Exception as ex:                                  # noqa: BLE001 - every failure goes to the client
            if not isinstance(ex, quiet):
                log.error("%s.%s failed:\n%s", oid, method, traceback.format_exc())
            msg = str(ex) if isinstance(ex, quiet) else "%s: %s" % (type(ex).__name__, ex)
            try:
                _wire.send_message(sock, {"id": rid, "error": {"code": error_code(ex), "type": type(ex).__name__,
                                                               "message": msg}})
            except OSError:
                return
