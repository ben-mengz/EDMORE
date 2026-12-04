"""Cookbook 6: the two digital twins as Tango devices.

Two PyTango device classes, each a thin wrapper over the twin's own API, the same API as on the real microscope PC:

    twin/tem/1   TemTwin  ->  AutoScript      127.0.0.1:7524   (Titan 300 or Talos F200X twin)
    twin/sem/1   SemTwin  ->  SmartSEM EM API 127.0.0.1:8300   (GeminiSEM 500 twin)

Run it with the app open, in a Python that has PyTango, the AutoScript client and sem_twin.client (see the recipe):

    python twin_devices.py                 # serves the DEVICES at the bottom on 127.0.0.1:10010, no Tango database needed

Then any Tango client reaches them, for example
    tango.DeviceProxy("tango://127.0.0.1:10010/twin/tem/1#dbase=no").get_defocus()

On a real microscope PC, point TEM_HOST/SEM_HOST at the instrument's API and register the devices in your Tango
database instead of using the stand-alone server at the bottom of this file.
"""
import io
import json
import os
import tempfile
import threading
import time
import warnings

import numpy as np
from PIL import Image
from tango import DevEncoded, DevState
from tango.server import Device, attribute, command

warnings.filterwarnings("ignore", category=DeprecationWarning)
TEM_HOST, TEM_PORT = os.environ.get("TEM_HOST", "127.0.0.1"), int(os.environ.get("TEM_PORT", 7524))
SEM_HOST, SEM_PORT = os.environ.get("SEM_HOST", "127.0.0.1"), int(os.environ.get("SEM_PORT", 8300))


def png(array):
    """A frame as 8-bit PNG bytes (0.5 to 99.5 percentile stretch)."""
    a = np.asarray(array, dtype=np.float64)
    lo, hi = np.percentile(a, [0.5, 99.5])
    buffer = io.BytesIO()
    Image.fromarray(np.clip((a - lo) / max(hi - lo, 1e-9) * 255, 0, 255).astype(np.uint8)).save(buffer, "PNG")
    return buffer.getvalue()


class TemTwin(Device):
    """The TEM digital twin, through AutoScript."""

    def init_device(self):
        super().init_device()
        from autoscript_tem_microscope_client import TemMicroscopeClient
        self.lock = threading.Lock()
        self.m = TemMicroscopeClient()
        self.m.connect(TEM_HOST, TEM_PORT)
        self.set_state(DevState.ON)

    @attribute(dtype=float, unit="m", doc="objective defocus")
    def defocus(self):
        with self.lock:
            return float(self.m.optics.defocus)

    @defocus.write
    def defocus(self, value):
        with self.lock:
            self.m.optics.defocus = float(value)

    @command(dtype_out=str, doc_out="column state as JSON")
    def get_status(self):
        with self.lock:
            m = self.m
            return json.dumps({"optical_mode": str(m.optics.optical_mode), "vacuum": str(m.vacuum.state),
                               "column_valves": str(m.vacuum.column_valves.state),
                               "beam_blanked": bool(m.optics.blanker.is_beam_blanked),
                               "defocus_m": float(m.optics.defocus)})

    @command(dtype_out=str, doc_out="what was done")
    def prepare_column(self):
        """Insert the holder, open the column valves and unblank the beam, as the real column needs before imaging."""
        with self.lock:
            m = self.m
            m.service.simulator.set_specimen_holder("SingleTilt")   # twin only; on a real Talos you load it by hand
            for _ in range(120):                                     # the airlock pumps first
                if str(m.vacuum.state).endswith("Ready"):
                    break
                time.sleep(1)
            m.vacuum.column_valves.open()
            m.optics.blanker.unblank()
            return "valves %s, beam blanked %s" % (m.vacuum.column_valves.state, m.optics.blanker.is_beam_blanked)

    @command(dtype_in=float, doc_in="magnification, e.g. 74000 (the nearest step is used)",
             dtype_out=str, doc_out="the magnification set, e.g. SA 74000 x")
    def set_magnification(self, nominal):
        with self.lock:
            m = self.m
            steps = list(m.optics.magnification.available_values)
            if not steps:
                raise ValueError("no magnification steps available")
            step = min(steps, key=lambda v: abs(np.log(float(v.nominal) / float(nominal))))
            m.optics.magnification.value = step
            return str(m.optics.magnification.value.label)

    @command(dtype_in=int, doc_in="image size in pixels (512, 1024, 2048)", dtype_out=DevEncoded, doc_out="('png', image)")
    def acquire_image(self, size):
        """One TEM image on the BM-Ceta camera (0.5 s exposure)."""
        from autoscript_tem_microscope_client.enumerations import CameraType
        with self.lock:
            image = self.m.acquisition.acquire_camera_image(CameraType.BM_CETA, int(size or 512), 0.5)
            return "png", png(np.asarray(image.data, float))


class SemTwin(Device):
    """The SEM digital twin, through the SmartSEM Remote API (EM API)."""

    def init_device(self):
        super().init_device()
        from sem_twin.client import EmApiCtrl
        self.lock = threading.Lock()
        self.sem = EmApiCtrl(SEM_HOST, SEM_PORT)
        self.sem.InitialiseRemoting()
        self.set_state(DevState.ON)

    def get(self, name):
        code, value = self.sem.Get(name, 0)
        if code:
            raise RuntimeError("Get %s failed with code %s" % (name, code))
        return value

    @attribute(dtype=float, unit="m", doc="working distance (focus)")
    def working_distance(self):
        with self.lock:
            return float(self.get("AP_WD"))

    @working_distance.write
    def working_distance(self, value):
        with self.lock:
            self.sem.Set("AP_WD", float(value))

    @attribute(dtype=float, doc="magnification")
    def magnification(self):
        with self.lock:
            return float(self.get("AP_MAG"))

    @magnification.write
    def magnification(self, value):
        with self.lock:
            self.sem.Set("AP_MAG", float(value))

    @command(dtype_out=str, doc_out="column state as JSON")
    def get_status(self):
        with self.lock:
            return json.dumps({name: self.get(name) for name in ("AP_MAG", "AP_WD", "AP_MANUALKV", "DP_DETECTOR_TYPE")})

    @command(dtype_in=int, doc_in="frame width in pixels (height is 3/4 of it)", dtype_out=DevEncoded, doc_out="('png', image)")
    def grab(self, width):
        """Grab one frame, as SmartSEM scripts do."""
        width = int(width or 512)
        with self.lock, tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "frame.tif")
            code = self.sem.Grab(0, 0, width, width * 3 // 4, 0, path)
            if code:
                raise RuntimeError("Grab failed with code %s" % code)
            return "png", png(np.asarray(Image.open(path)))


# The devices the stand-alone server below (and the tango-twins plugin) serves: (Tango name, device class).
# A device class of your own goes here too, for example ("twin/stage/1", MyStage).
DEVICES = [("twin/tem/1", TemTwin), ("twin/sem/1", SemTwin)]


def device_classes(devices=None):
    """DEVICES in the form MultiDeviceTestContext takes: one entry per class with all its device names."""
    grouped = {}
    for name, cls in devices or DEVICES:
        grouped.setdefault(cls, []).append({"name": name})
    return [{"class": cls, "devices": names} for cls, names in grouped.items()]


if __name__ == "__main__":
    # A stand-alone server without a Tango database: all devices on one port.
    from tango.test_context import MultiDeviceTestContext
    port = int(os.environ.get("TANGO_PORT", 10010))
    with MultiDeviceTestContext(device_classes(), host="127.0.0.1", port=port, process=False):
        print("Tango devices ready: " + ", ".join("tango://127.0.0.1:%d/%s#dbase=no" % (port, name) for name, _ in DEVICES), flush=True)
        threading.Event().wait()
