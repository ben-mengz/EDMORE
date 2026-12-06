"""Cookbook 9: free lens control of the TEM twin (challenge 2.4, column reverse engineering).

Run it with the app's Python (control panel -> Twins & ports -> "Run your own script"), while the app is open:

    "<the app's python>" tem_free_lens_control.py

AutoScript has no call for single lens currents, so the twin offers them through its configuration call
(twin.column). The script switches free lens control on (level L1, practice seed 3), takes a camera image of the
hidden column's cross grating, measures the magnification and image rotation from it, changes projector lens 1 and
the lower image deflector and measures what the image did, then switches free lens control off again. The images are saved as tem-free-lens-control.png in the working folder. Change PORT if
you changed the AutoScript port under Twins & ports.
"""
import json
import time
import warnings

import numpy as np
from autoscript_tem_microscope_client import TemMicroscopeClient
from autoscript_tem_microscope_client.enumerations import CameraType

PORT = 7524
SIZE = 2048                      # 4096 / binning: 256, 512, 1024, 2048 or 4096 px
PIXEL_M = 14e-6 * 4096 / SIZE    # BM-Ceta: 4096 px of 14 um
GRATING_PERIOD_M = 463e-9        # the cross grating in the hidden column's specimen
warnings.filterwarnings("ignore", category=DeprecationWarning)

m = TemMicroscopeClient()
m.connect("127.0.0.1", PORT)
cfg = m.service.autoscript.server.configuration


def column(request=None):
    """One twin.column call: None reads the status, a dict is sent as JSON. The answer is JSON too."""
    key = "twin.column" if request is None else "twin.column=" + json.dumps(request)
    return json.loads(cfg.get_value(key))


def acquire():
    """The centre 256 x 256 px of a BM-Ceta image of the hidden column, and how long it took."""
    t = time.time()
    img = np.asarray(m.acquisition.acquire_camera_image(CameraType.BM_CETA, SIZE, 0.01).data, float)
    c = img.shape[0] // 2
    return img[c - 128:c + 128, c - 128:c + 128], time.time() - t


def magnification(img, pad=8):
    """Grating period on the camera / period on the specimen, from the strongest peak of the power spectrum,
    and the grating direction (deg, mod 90): the image rotation."""
    im = (img - img.mean()) * np.hanning(img.shape[0])[:, None] * np.hanning(img.shape[1])[None, :]
    n = img.shape[0] * pad
    P = np.abs(np.fft.fftshift(np.fft.fft2(im, s=(n, n)))) ** 2
    c, r = n // 2, 3 * pad
    P[c - r:c + r + 1, c - r:c + r + 1] = 0
    j, i = np.unravel_index(np.argmax(P), P.shape)
    ky, kx = (j - c) / (n * PIXEL_M), (i - c) / (n * PIXEL_M)
    return 1 / np.hypot(kx, ky) / GRATING_PERIOD_M, np.degrees(np.arctan2(-ky, kx)) % 90


def centroid_mm(img):
    y, x = np.indices(img.shape)
    w = img.sum()
    return np.array([(img * x).sum() / w, -(img * y).sum() / w]) * PIXEL_M * 1e3


# 1. Switch on: the TEM twin's camera now looks through a Titan 300 column whose as-built geometry is hidden.
status = column({"start": {"level": "L1", "seed": 3}})
print("Free lens control on: level", status["level"], "seed", status["seed"], "|", status["camera"])
print("Hidden at this level:")
for name, params in status["hidden"].items():
    print("  %-22s %s" % (name, ", ".join(params)))

# 2. Every lens and deflector you can set (excitation 1.0 = the nominal design focuses).
elements = column({"call": "elements"})
print("Lenses:", ", ".join(e["name"] for e in elements if e["kind"] == "lens"))
print("Deflectors:", ", ".join(e["name"] for e in elements if e["kind"] != "lens"))

# 3. A weaker C3 spreads the beam over the grating. Then measure: magnification and rotation, the same after a
#    change of projector lens 1, and how far the lower image deflector moves the image.
column({"lens": {"c3_lens": 0.5}})
nominal, dt = acquire()
mag, rot = magnification(nominal)
print("c3_lens = 0.5: magnification %.0f, image rotation %.1f deg (%.2f s per image)" % (mag, rot, dt))

column({"lens": {"projector_lens_1": 1.02}})
lens, dt = acquire()
mag2, rot2 = magnification(lens)
print("projector_lens_1 = 1.02: magnification %.0f, image rotation %.1f deg" % (mag2, rot2))

column({"lens": {"projector_lens_1": 1.0}, "deflector": {"image_deflector_lower": [0.5, 0]}})
deflected, dt = acquire()
print("image_deflector_lower x = 0.5: image moves (%.3f, %.3f) mm on the camera"
      % tuple(centroid_mm(deflected) - centroid_mm(nominal)))
print("Acquisitions so far:", column()["acquisitions"])

# 4. Switch off: the camera belongs to the normal twin again.
column({"stop": True})
print("Free lens control on:", column()["active"])

try:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, axes = plt.subplots(1, 3, figsize=(12, 4.2))
    for ax, img, title in zip(axes, (nominal, lens, deflected),
                              ("c3_lens = 0.5", "+ projector_lens_1 = 1.02", "c3_lens = 0.5, image_deflector_lower x = 0.5")):
        lo, hi = np.percentile(img, (1, 99))
        ax.imshow(img, cmap="gray", vmin=lo, vmax=hi)
        ax.set_title(title)
        ax.axis("off")
    fig.tight_layout()
    fig.savefig("tem-free-lens-control.png", dpi=110)
    print("Saved tem-free-lens-control.png")
except ImportError:
    print("matplotlib not found: no picture saved")
