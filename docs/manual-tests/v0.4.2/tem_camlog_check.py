"""v0.4.2 manual test: the TEM twin's camera exposure log (twin.camlog) and the screen resolution.

Run it with the app's Python while the app is open (Twins & ports -> "Your own Python scripts" -> Copy):

    "<the app's python>" tem_camlog_check.py

It inserts the holder, opens the valves, takes three BM-Ceta frames (low dose, then the beam condensed with 18 frames
summed) and prints the exposure log: per frame the peak dose per native pixel against the full well. Twin only.
"""
import json
import time
import warnings

from autoscript_tem_microscope_client import TemMicroscopeClient
from autoscript_tem_microscope_client.enumerations import CameraType
from autoscript_tem_microscope_client.structures import CameraAcquisitionSettings

warnings.filterwarnings("ignore", category=DeprecationWarning)
m = TemMicroscopeClient()
m.connect("127.0.0.1", 7524)
conf = m.service.autoscript.server.configuration
m.service.simulator.set_specimen_holder("SingleTilt")
for _ in range(120):
    if str(m.vacuum.state).endswith("Ready"):
        break
    time.sleep(1)
m.vacuum.column_valves.open()
m.optics.unblank()
conf.get_value("twin.camlog=reset")
for intensity, frames in [(0.60, 1), (0.60, 4), (0.47, 18)]:
    m.optics.intensity = intensity
    s = CameraAcquisitionSettings(CameraType.BM_CETA, 512, 0.5)
    try:
        s.frame_combining = frames
    except Exception:
        pass
    m.acquisition.acquire_camera_image_advanced(s)
log = json.loads(conf.get_value("twin.camlog"))
print("limits:", json.dumps(log["limits"]))
print(f"{len(log['frames'])} frames logged")
for f in log["frames"]:
    print(json.dumps(f))
