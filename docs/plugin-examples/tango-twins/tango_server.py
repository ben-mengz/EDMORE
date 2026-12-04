"""The tango-twins plugin's device server: the DEVICES of twin_devices.py (a copy of
docs/cookbook/examples/tango/twin_devices.py) without a Tango database, on 127.0.0.1:TANGO_PORT.

When TANGO_DEVICES_DIR holds a twin_devices.py (the copy edited on the app's Tango page), that one is used.
It leaves when its stdin closes, so it never outlives the plugin."""
import os
import sys
import threading

edited = os.environ.get("TANGO_DEVICES_DIR")
if edited and os.path.isfile(os.path.join(edited, "twin_devices.py")):
    sys.path.insert(0, edited)

from tango.test_context import MultiDeviceTestContext  # noqa: E402

import twin_devices  # noqa: E402


def leave_with_parent():
    sys.stdin.read()
    os._exit(0)


def port_free(port):
    """Another program on the port makes pytango fail with "Caught an unknown exception": say so instead."""
    import socket
    probe = socket.socket()
    try:
        probe.bind(("127.0.0.1", port))
        return True
    except OSError:
        return False
    finally:
        probe.close()


if __name__ == "__main__":
    port = int(os.environ.get("TANGO_PORT", 10010))
    if not port_free(port):
        print("Port %d is already in use by another program. Choose another Tango port on the plugin's page." % port, flush=True)
        sys.exit(1)
    devices = getattr(twin_devices, "DEVICES", None) or [("twin/tem/1", twin_devices.TemTwin), ("twin/sem/1", twin_devices.SemTwin)]
    print("Device code: %s" % os.path.abspath(twin_devices.__file__), flush=True)
    threading.Thread(target=leave_with_parent, daemon=True).start()
    grouped = {}
    for name, cls in devices:
        grouped.setdefault(cls, []).append({"name": name})
    with MultiDeviceTestContext([{"class": cls, "devices": names} for cls, names in grouped.items()],
                                host="127.0.0.1", port=port, process=False):
        print("Tango devices ready: " + ", ".join("tango://127.0.0.1:%d/%s#dbase=no" % (port, name) for name, _ in devices), flush=True)
        threading.Event().wait()
