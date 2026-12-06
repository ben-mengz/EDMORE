"""Cookbook 1, TEM: STEM and EDS on the TEM digital twin through AutoScript.

Run it with the app's Python (control panel -> Twins & ports -> "Run your own script"), while the app is open:

    "<the app's python>" tem_stem_first_image.py

It prepares the twin (specimen holder, column valves, beam), switches to STEM, scans a HAADF image of a 1 µm field
and saves it as a PNG, takes an EDS spectrum of the field, and switches back to TEM.
The STEM and EDS numbers are the Talos F200X's and are not calibrated against a real microscope (cookbook 1).
Change PORT if you changed the AutoScript port under Twins & ports.
"""
import time
import warnings

import numpy as np
from PIL import Image
from autoscript_tem_microscope_client import TemMicroscopeClient
from autoscript_tem_microscope_client.enumerations import OpticalMode
from autoscript_tem_microscope_client.structures import EdsAcquisitionSettings

PORT = 7524
warnings.filterwarnings("ignore", category=DeprecationWarning)   # the twin's AutoScript version marks some calls old

m = TemMicroscopeClient()
m.connect("127.0.0.1", PORT)
# The twin starts cold, like the real column: holder out, valves closed, beam blanked.
m.service.simulator.set_specimen_holder("SingleTilt")    # twin only; on a real Talos you load the holder by hand
for _ in range(120):                                     # inserting the holder pumps the airlock first
    if str(m.vacuum.state).endswith("Ready"):
        break
    time.sleep(1)
m.vacuum.column_valves.open()
m.optics.unblank()

m.optics.optical_mode = OpticalMode.STEM
m.optics.scan_field_of_view = 1e-6
print("Mode:", m.optics.optical_mode, "| probe:", m.optics.probe_mode,
      f"| convergence {m.optics.convergence_angle * 1e3:.1f} mrad | camera length {m.optics.camera_length.value.label}")
print("Scanning detectors:", ", ".join(str(d) for d in m.detectors.scanning_detectors))
d = m.detectors.get_scanning_detector("HAADF")
d.insert()
lim = d.collection_angle_limits
print(f"HAADF: {d.insertion_state}, collects {lim.min * 1e3:.1f}-{lim.max * 1e3:.1f} mrad")

img = m.acquisition.acquire_stem_image("HAADF", 512, 4e-6)        # 512 px, 4 us dwell
haadf = img.data.astype(np.float64)
print(f"HAADF image: {haadf.shape[0]} px, {img.metadata.binary_result.pixel_size.x * 1e9:.3f} nm/px, "
      f"mean {haadf.mean():.0f}, saturated {(haadf >= 65535).mean() * 100:.1f} %")
lo, hi = np.percentile(haadf, [0.5, 99.5])
Image.fromarray(np.clip((haadf - lo) / max(hi - lo, 1e-9) * 255, 0, 255).astype(np.uint8)).save("tem_stem_haadf.png")
print("Saved tem_stem_haadf.png")

eds = str(m.detectors.eds_detectors[0])
spectrum = m.analysis.eds.acquire_spectrum(EdsAcquisitionSettings(eds_detector=eds, dispersion=10.0, shaping_time=1e-6,
                                                                  exposure_time=5.0))
counts = np.asarray(spectrum.data, dtype=np.float64)
print(f"EDS ({eds}): {counts.size} channels of 10 eV, {counts.sum():.0f} counts. Counts within 100 eV of a line:")
for line, kev in (("C K", 0.277), ("Au M", 2.123), ("Cu K", 8.040), ("Au L", 9.713)):
    print(f"  {line:5} {kev:6.3f} keV  {counts[int((kev - 0.1) / 0.01):int((kev + 0.1) / 0.01)].sum():6.0f}")

m.optics.optical_mode = OpticalMode.TEM
print("Back to", m.optics.optical_mode)
