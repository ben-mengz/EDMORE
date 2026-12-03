"""Cookbook 1, TEM: drive the TEM digital twin through AutoScript, the same API a real Talos uses.

Run it with the app's Python (control panel -> Twins & ports -> "Run your own script"), while the app is open:

    "<the app's python>" tem_first_image.py

It prepares the twin (specimen holder, column valves, beam), takes one camera image, saves it as a PNG, and then
records a small defocus series and prints how the image contrast changes. Change PORT if you changed the
AutoScript port under Twins & ports.
"""
import time
import warnings

import numpy as np
from PIL import Image
from autoscript_tem_microscope_client import TemMicroscopeClient
from autoscript_tem_microscope_client.enumerations import CameraType
from autoscript_tem_microscope_client.structures import CameraAcquisitionSettings

PORT = 7524
warnings.filterwarnings("ignore", category=DeprecationWarning)   # the twin's AutoScript version marks some calls old

m = TemMicroscopeClient()
m.connect("127.0.0.1", PORT)
print("Connected to", m.service.system.name)

# The twin starts cold, like the real column: holder out, valves closed, beam blanked.
m.service.simulator.set_specimen_holder("SingleTilt")    # twin only; on a real Talos you load the holder by hand
for _ in range(120):                                     # inserting the holder pumps the airlock first
    if str(m.vacuum.state).endswith("Ready"):
        break
    time.sleep(1)
print("Vacuum:", m.vacuum.state)
m.vacuum.column_valves.open()
m.optics.unblank()
print("Column valves:", m.vacuum.column_valves.state, "| beam blanked:", m.optics.is_beam_blanked)
print("Magnification:", m.optics.magnification.value.label)
m.optics.intensity = 0.55     # C2 above crossover (about 0.48): spread the beam over the whole camera


def grab(size=512, exposure=0.5):
    image = m.acquisition.acquire_camera_image_advanced(CameraAcquisitionSettings(CameraType.BM_CETA, size, exposure))
    return image.data.astype(np.float64), image.metadata.binary_result.pixel_size.x


data, pixel = grab()
lo, hi = np.percentile(data, [0.5, 99.5])
Image.fromarray(np.clip((data - lo) / max(hi - lo, 1e-9) * 255, 0, 255).astype(np.uint8)).save("tem_first_image.png")
print(f"Saved tem_first_image.png: {data.shape[0]} px, {pixel * 1e9:.3f} nm/px, mean {data.mean():.0f} counts")

# A defocus series: the contrast (standard deviation / mean) of the specimen changes with defocus.
start = m.optics.defocus
print("\ndefocus (nm)  contrast")
for defocus_nm in (-2000, -1000, -500, 0, 500):
    m.optics.defocus = start + defocus_nm * 1e-9
    data, _ = grab(256, 0.2)
    print(f"{defocus_nm:>12}  {data.std() / max(data.mean(), 1e-9):.4f}")
m.optics.defocus = start
print("Defocus restored.")
