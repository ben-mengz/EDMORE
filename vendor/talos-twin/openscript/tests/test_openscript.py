"""openscript without a twin: the interface tables, the wire format, and client and server over a local socket."""
import socket
import sys
import threading
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import openscript                                                      # noqa: E402
from openscript import _api, _wire, structures as st                    # noqa: E402
from openscript.enumerations import CameraType                          # noqa: E402
from openscript.server import serve_connection                          # noqa: E402


class Server:
    """Serves one client; dispatch(object id, call name, arguments) -> (return type, value)."""

    def __init__(self, dispatch, greet=True):
        self.listener = socket.create_server(("127.0.0.1", 0))
        self.port = self.listener.getsockname()[1]
        self.dispatch, self.greet = dispatch, greet
        threading.Thread(target=self.run, daemon=True).start()

    def run(self):
        conn, _ = self.listener.accept()
        with conn:
            if not self.greet:
                conn.recv(64)
                conn.sendall(b"not openscript, something else entirely\n")
                return
            assert conn.recv(len(_wire.MAGIC), socket.MSG_WAITALL) == _wire.MAGIC
            serve_connection(conn, self.dispatch, st.make, openscript.Handle)


def test_every_call_has_a_python_path():
    objects = set(_api.STATIC) | {o for o, *_ in _api.CALLS if o.startswith("DynamicObjects.")} | {""}
    assert {o for o, *_ in _api.CALLS} <= objects
    assert CameraType.BM_CETA == "BM-Ceta"


def test_property_method_and_structure_round_trip():
    seen = []

    def dispatch(oid, method, args):
        seen.append((oid, method, args))
        if method == "Defocus_GET":
            return None, -1.5e-6
        if method == "GetValue":
            return None, "value of " + args[0]
        return None, None

    with openscript.connect("127.0.0.1", Server(dispatch).port) as m:
        assert m.is_twin
        assert m.optics.defocus == -1.5e-6
        assert m.service.openscript.server.configuration.get_value("twin.metrics") == "value of twin.metrics"
        assert m.service.openscript.client.version == "openscript " + openscript.__version__
        m.specimen.stage.absolute_move(st.StagePosition(x=1e-6, y=2e-6))
    position = seen[-1][2][0]
    assert (type(position).__name__, position.x, position.y, position.z) == ("StagePosition", 1e-6, 2e-6, None)


def test_arrays_cross_the_wire_unchanged():
    image = np.arange(12, dtype=np.uint16).reshape(3, 4)
    blobs = []
    encoded = _wire.encode(image, blobs)
    a, b = socket.socketpair()
    with a, b:
        _wire.send_message(a, {"image": encoded}, blobs)
        message, received = _wire.recv_message(b)
    back = _wire.decode(message["image"], received, st.make, openscript.Handle)
    assert back.dtype == image.dtype and np.array_equal(back, image)


def test_a_refusal_raises_and_another_server_is_not_a_twin():
    def refuse(_oid, _method, _args):
        raise RuntimeError("beam is blanked")

    with openscript.connect("127.0.0.1", Server(refuse).port) as m:
        with pytest.raises(openscript.ApiException, match="beam is blanked"):
            m.optics.defocus
    with pytest.raises(ConnectionError, match="not an openscript server"):
        openscript.connect("127.0.0.1", Server(refuse, greet=False).port)
