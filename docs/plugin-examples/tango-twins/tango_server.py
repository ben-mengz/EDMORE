"""The tango-twins plugin's device server: twin_devices.py (a copy of docs/cookbook/examples/tango/twin_devices.py)
without a Tango database, on 127.0.0.1:TANGO_PORT. It leaves when its stdin closes, so it never outlives the plugin."""
import os
import sys
import threading

from tango.test_context import MultiDeviceTestContext

from twin_devices import SemTwin, TemTwin


def leave_with_parent():
    sys.stdin.read()
    os._exit(0)


if __name__ == "__main__":
    port = int(os.environ.get("TANGO_PORT", 10000))
    devices = [{"class": TemTwin, "devices": [{"name": "twin/tem/1"}]},
               {"class": SemTwin, "devices": [{"name": "twin/sem/1"}]}]
    threading.Thread(target=leave_with_parent, daemon=True).start()
    with MultiDeviceTestContext(devices, host="127.0.0.1", port=port, process=False):
        print("Tango devices ready: tango://127.0.0.1:%d/twin/tem/1#dbase=no and .../twin/sem/1#dbase=no" % port, flush=True)
        threading.Event().wait()
