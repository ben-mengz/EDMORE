"""
Quick start: drive the hidden column and measure two things from camera images.

    python -m tem_twin3.column_oracle.server --level L1 --seed 3 &   # in vendor/talos-twin (or skip: --local below)
    python examples/quickstart.py                             # talks to the server
    python examples/quickstart.py --local                     # runs the oracle in this process

1. Spread the beam (C3 down) and record the cross grating: its period on the camera gives the magnification
   (period 463 nm on the specimen), its direction the image rotation.
2. Excite the lower image deflector and measure how far the image moves on the camera.
"""
import argparse
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "vendor" / "talos-twin"))          # the TEM twin: tem_twin3.column_oracle

GRATING_PERIOD_M = 463e-9


def grating_period(img, px, pad=8):
    """Period (m on the camera) and direction (deg) of the strongest grating peak in the zero-padded power
    spectrum, refined by a parabola through the peak."""
    im = img.astype(float)
    im = (im - im.mean()) * np.hanning(im.shape[0])[:, None] * np.hanning(im.shape[1])[None, :]
    n = im.shape[0] * pad
    P = np.abs(np.fft.fftshift(np.fft.fft2(im, s=(n, n)))) ** 2
    c, r = n // 2, 3 * pad
    P[c - r:c + r + 1, c - r:c + r + 1] = 0                             # remove the central peak
    j, i = np.unravel_index(np.argmax(P), P.shape)

    def vertex(a, b, d):
        return 0.5 * (a - d) / (a - 2 * b + d) if (a - 2 * b + d) != 0 else 0.0
    dj, di = vertex(P[j - 1, i], P[j, i], P[j + 1, i]), vertex(P[j, i - 1], P[j, i], P[j, i + 1])
    ky, kx = (j + dj - c) / (n * px), (i + di - c) / (n * px)
    return 1 / np.hypot(kx, ky), np.degrees(np.arctan2(-ky, kx))


def centroid(img, px):
    y, x = np.indices(img.shape)
    w = img.sum()
    return np.array([(img * x).sum() / w, -(img * y).sum() / w]) * px


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--local", action="store_true", help="run the oracle in this process (no server)")
    ap.add_argument("--level", default="L1")
    ap.add_argument("--seed", type=int, default=3)
    a = ap.parse_args()
    if a.local:
        from tem_twin3.column_oracle import ColumnOracle
        col = ColumnOracle(a.level, a.seed)
    else:
        from tem_twin3.column_oracle.client import ColumnClient
        col = ColumnClient()
    print("hidden at this level:", col.hidden_parameters())
    col.reset()
    col.set_lens("c3_lens", 0.5)                       # weaker C3: a wider, nearly parallel beam
    shot = col.acquire(exposure_s=0.01, binning=2)
    img, px = shot["image"].astype(float), shot["pixel_size_m"]
    c = img.shape[0] // 2
    crop = img[c - 128:c + 128, c - 128:c + 128]
    period, angle = grating_period(crop, px)
    print("grating period on the camera %.3f mm -> magnification %.0f, image rotation %.1f deg (mod 90)"
          % (period * 1e3, period / GRATING_PERIOD_M, angle))

    p0 = centroid(crop, px)
    col.set_deflector("image_deflector_lower", 0.5, 0.0)
    crop1 = col.acquire(exposure_s=0.01, binning=2)["image"].astype(float)[c - 128:c + 128, c - 128:c + 128]
    d = centroid(crop1, px) - p0
    print("image deflector lower, x = 0.5 unit: image moves (%.3f, %.3f) mm on the camera" % tuple(d * 1e3))
    col.reset()


if __name__ == "__main__":
    main()
