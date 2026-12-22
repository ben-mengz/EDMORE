"""
STEM detectors of the twin (Talos F200X-type): HAADF, BF, DF2, DF4 and the Panther BF-S / DF-S segmented detectors,
plus the Super-X EDS detector.

The physics (probe, scattering, detector geometry) runs in the twin page, which returns the expected fraction of the
probe current that reaches every detector channel at every scan position. This module turns those fractions into what
the detectors deliver:

    electrons per pixel     N = I_probe * dwell / e * fraction        (Poisson)
    detector output (16 bit) v = 32768 (1 + offset/100) + 10^(gain/20) * 10 * I_detector[pA]   (+ 6 counts noise)

i.e. an analogue detector whose output follows the detector current (a longer dwell time gives the same brightness
with less noise), with Velox-like gain (dB) and offset (%) settings. It also computes the DPC / iDPC / dDPC composites
(Velox manual, "Advanced STEM Image Acquisition") and builds EDS spectra and spectrum images (Super-X) from the
element areal densities the page reports.
"""

import io
import json
import time
import uuid

import numpy as np

E_PER_NA = 6.2415e9                  # electrons per second per nA
DETECTORS = ["HAADF", "BF", "DF2", "DF4", "BF-S", "DF-S"]
DISPLAY = {"HAADF": "HAADF", "BF": "BF", "DF2": "DF2", "DF4": "DF4", "BF-S": "Panther BF-S", "DF-S": "Panther DF-S"}
SEGMENTS = {"HAADF": ["Single"], "BF": ["Single"], "DF2": ["Segment1", "Segment2"],
            "DF4": ["Segment1", "Segment2", "Segment3", "Segment4"], "BF-S": ["Segment1", "Segment2", "Segment3", "Segment4"],
            "DF-S": ["Inner1", "Inner2", "Inner3", "Inner4", "Outer1", "Outer2", "Outer3", "Outer4"]}
VIRTUAL_SEGMENTS = {"DF-S": ["InnerRing", "OuterRing"]}
UPPER = {"HAADF"}                    # above the fluorescent screen; the others need the screen lifted
GAIN_LIMITS = (0.0, 80.0)            # dB
OFFSET_LIMITS = (-100.0, 100.0)      # %
DWELL_LIMITS = (5e-8, 1e-3)          # s
SIZES = (128, 256, 512, 1024, 2048, 4096)
EDS_NAME = "SuperX"
EDS_SEGMENTS = ["Segment1", "Segment2", "Segment3", "Segment4"]
EDS_DISPERSIONS = (5.0, 10.0, 20.0)  # eV per channel
EDS_BIN_COUNTS = (1024, 2048, 4096)
EDS_SHAPING_TIMES = (0.5e-6, 1e-6, 2e-6, 4e-6)


def detector_of(channel):
    return channel.split("/")[0]


def detector_output(fraction, probe_nA, dwell, gain_db, offset_pct, rng=None, oversample=1.0):
    """Noisy 16-bit detector output from the expected fraction of the probe current on the detector.
    oversample: scan pixels per computed pixel (the page computes at most 2048², larger scans are interpolated)."""
    rng = rng or np.random.default_rng()
    f = np.clip(np.asarray(fraction, dtype=np.float64), 0, None)
    ne = probe_nA * E_PER_NA * dwell * f
    k = rng.poisson(ne).astype(np.float64)
    pA = np.where(ne > 0, k / np.maximum(ne, 1e-30) * f * probe_nA * 1000.0, 0.0) if probe_nA > 0 else np.zeros_like(f)
    v = 32768.0 * (1 + offset_pct / 100.0) + 10 ** (gain_db / 20.0) * 10.0 * pA + rng.normal(0, 6.0, f.shape)
    return np.clip(np.round(v), 0, 65535).astype(np.uint16)


def to_current_pA(img, gain_db, offset_pct):
    """Invert the detector output: image counts -> detector current (pA)."""
    return (np.asarray(img, dtype=np.float64) - 32768.0 * (1 + offset_pct / 100.0)) / (10 ** (gain_db / 20.0) * 10.0)


def auto_gain_offset(lo_pA, hi_pA, black=0.10, white=0.85):
    """Gain (dB) and offset (%) that map the detector-current range [lo, hi] (pA) onto [black, white] of 16 bit. When
    the offset would leave its range (a large constant background), the gain is lowered so that hi still fits."""
    span = max(hi_pA - lo_pA, 1e-12)
    G = (white - black) * 65535 / span                  # counts per pA
    off = (black * 65535 - G * lo_pA) / 32768 * 100 - 100
    if off < OFFSET_LIMITS[0]:
        off = OFFSET_LIMITS[0]
        G = white * 65535 / max(hi_pA, 1e-12)
    gain = float(np.clip(20 * np.log10(max(G / 10.0, 1e-12)), *GAIN_LIMITS))
    return gain, float(np.clip(off, *OFFSET_LIMITS))


def upsample(a, n):
    """Bilinear upsampling of an m×m map to n×n (used for 4096² scans; the page computes up to 2048²)."""
    m = a.shape[0]
    if m == n:
        return a
    x = (np.arange(n) + 0.5) * m / n - 0.5
    x0 = np.clip(np.floor(x).astype(int), 0, m - 1)
    x1 = np.clip(x0 + 1, 0, m - 1)
    w = np.clip(x - x0, 0, 1)
    rows = a[x0] * (1 - w)[:, None] + a[x1] * w[:, None]
    return rows[:, x0] * (1 - w)[None, :] + rows[:, x1] * w[None, :]


# ---------------------------------------------------------------------------------------------- DPC
def dpc(segments, rotation_deg=0.0):
    """DPC vector image from four opposite segments A, B, C, D (+x, +y, -x, -y; detector currents or images with the
    offset removed): ((A - C), (B - D)) / sum, rotated by the DPC rotation (detector rotation offset - scan rotation)."""
    A, B, C, D = (np.asarray(s, dtype=np.float64) for s in segments)
    t = A + B + C + D
    t[t == 0] = 1
    dx, dy = (A - C) / t, (B - D) / t
    r = np.radians(rotation_deg)
    return dx * np.cos(r) - dy * np.sin(r), dx * np.sin(r) + dy * np.cos(r)


def idpc(vx, vy, highpass=0.004):
    """Integrated DPC: the scalar potential whose gradient is (vx, vy) (Fourier integration, Lazic et al. 2016);
    rows run downwards, y points up. highpass: cut-off in cycles per pixel (removes the undefined mean and ramps)."""
    n0, n1 = vx.shape
    ky = -np.fft.fftfreq(n0)[:, None]
    kx = np.fft.fftfreq(n1)[None, :]
    k2 = kx * kx + ky * ky
    F = kx * np.fft.fft2(vx) + ky * np.fft.fft2(vy)
    with np.errstate(divide="ignore", invalid="ignore"):
        phi = -1j * F / (2 * np.pi * k2)
    phi[k2 == 0] = 0
    phi *= 1 - np.exp(-k2 / (2 * highpass * highpass))
    return np.real(np.fft.ifft2(phi))


def ddpc(vx, vy):
    """Differentiated DPC: the divergence of the DPC vector field (charge density in the thin-object limit)."""
    n0, n1 = vx.shape
    ky = -np.fft.fftfreq(n0)[:, None]
    kx = np.fft.fftfreq(n1)[None, :]
    return np.real(np.fft.ifft2(2j * np.pi * (kx * np.fft.fft2(vx) + ky * np.fft.fft2(vy))))


# ---------------------------------------------------------------------------------------------- EDS
def eds_dead_time(icr, segments=4, shaping=1e-6):
    tau = 0.4 * shaping / (segments / 4.0)
    return icr * tau / (1 + icr * tau)


def spectrum_expected(areal, profiles, probe_nA, live_s, segments=4):
    """Expected counts per channel: sum over elements of (atoms per nm²) x (counts per electron per atom/nm²)."""
    spec = None
    for el, n in areal.items():
        p = profiles.get(el)
        if p is None:
            continue
        spec = n * p if spec is None else spec + n * p
    if spec is None:
        return None
    return spec * probe_nA * E_PER_NA * live_s * segments / 4.0


def spectrum_image(maps, profiles, probe_nA, dwell, frames=1, segments=4, rng=None, dtype=np.uint16):
    """Spectrum image (n, n, channels) of Poisson counts from element areal-density maps (atoms/nm²)."""
    rng = rng or np.random.default_rng()
    els = [e for e in maps if e in profiles]
    n = maps[els[0]].shape[0]
    P = np.stack([profiles[e] for e in els])                      # (elements, channels)
    A = np.stack([maps[e].reshape(-1) for e in els], axis=1)      # (pixels, elements)
    k = probe_nA * E_PER_NA * dwell * frames * segments / 4.0
    out = np.empty((n * n, P.shape[1]), dtype=dtype)
    step = max(1, 2 ** 21 // P.shape[1])
    for i in range(0, n * n, step):
        lam = (A[i:i + step] @ P) * k
        out[i:i + step] = np.minimum(rng.poisson(np.clip(lam, 0, None)), np.iinfo(dtype).max)
    return out.reshape(n, n, -1)


def write_emd(spectrum_cube, dispersion_eV, images, metadata):
    """An EMD (HDF5) file in memory with the spectrum image (rows, cols, channels) and each STEM image (rows, cols, 1).
    The groups are laid out like Velox's, /Data/SpectrumImage/<id>/Data and /Data/Image/<id>/Data with a JSON Metadata
    dataset (not the Velox event stream), and are Berkeley EMD v0.2 groups too ("data", dim1..dim3), which HyperSpy
    reads."""
    import h5py
    bio = io.BytesIO()
    px = metadata["pixel_size_nm"]
    with h5py.File(bio, "w") as f:
        f.attrs["version_major"] = 0
        f.attrs["version_minor"] = 2
        f.attrs["creator"] = "TEM digital twin (tem_twin3)"

        def add(kind, data, md, third, **options):
            g = f.create_group("Data/%s/%s" % (kind, uuid.uuid4().hex))
            g.attrs["emd_group_type"] = 1
            g.create_dataset("data", data=data, **options)
            g["Data"] = h5py.SoftLink(g.name + "/data")      # Velox's name (a hard link would hide "data" from HyperSpy)
            axes = (("y", np.arange(data.shape[0]) * px, "nm"), ("x", np.arange(data.shape[1]) * px, "nm"), third)
            for i, (name, values, units) in enumerate(axes):
                dim = g.create_dataset("dim%d" % (i + 1), data=values)
                dim.attrs["name"], dim.attrs["units"] = name, units
            raw = np.frombuffer(json.dumps(md).encode(), dtype=np.uint8)
            g.create_dataset("Metadata", data=raw[:, None])                     # one column per frame, as in Velox

        add("SpectrumImage", spectrum_cube,
            dict(metadata, dispersion_eV=dispersion_eV, offset_eV=0.0, channels=int(spectrum_cube.shape[-1])),
            ("Energy", np.arange(spectrum_cube.shape[-1]) * dispersion_eV / 1000, "keV"), compression="gzip", compression_opts=1)
        size = {"PixelSize": {"width": px * 1e-9, "height": px * 1e-9}, "PixelUnitX": "m", "PixelUnitY": "m"}
        for name, img in images.items():
            add("Image", np.asarray(img)[..., None], dict(metadata, detector=name, BinaryResult=size), ("frame", [b"1"], ""))
    return bio.getvalue()


def element_map(cube, dispersion_eV, energy_keV, fwhm_eV=None, background=True):
    """Integrated counts in a window around a line (±0.6 FWHM), minus a linear background from side windows."""
    E = energy_keV * 1000
    fwhm = fwhm_eV or float(np.sqrt(69 ** 2 + 2.355 ** 2 * 0.115 * 3.64 * E))
    c, h = E / dispersion_eV, 0.6 * fwhm / dispersion_eV
    lo, hi = int(round(c - h)), int(round(c + h)) + 1
    peak = cube[..., lo:hi].sum(axis=-1).astype(np.float64)
    if background:
        w = hi - lo
        b1 = cube[..., max(0, lo - w):lo].mean(axis=-1)
        b2 = cube[..., hi:hi + w].mean(axis=-1)
        peak -= 0.5 * (b1 + b2) * w
    return peak


class ContinuousScan:
    """Twin of a ContinuousStemAcquisition: each frame is acquired on demand (frame time slept)."""

    def __init__(self, twin, settings, acquire, buffer_size=8):
        self.twin, self.settings, self.acquire = twin, settings, acquire
        self.state, self.frames, self.buffer = "Running", [], max(1, int(buffer_size or 8))
        self.t0 = time.time()

    def next(self):
        if self.state != "Running":
            raise RuntimeError("the continuous acquisition is stopped")
        imgs = self.acquire()
        self.frames.append(imgs)
        del self.frames[:-self.buffer]
        return imgs
