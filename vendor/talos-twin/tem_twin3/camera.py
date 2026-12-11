"""
BM-Ceta (Ceta 16M) camera model of the twin, used by the AutoScript server (handlers.py). The page runs the same model
in JavaScript for its Camera tab (cetaAcquire in web/tem-alignment-twin.html); the parameters live in the page state
(S.cam.model) so both stay in step.

Settings follow the vendor interfaces:
  AutoScript   acquisition.acquire_camera_image(camera, size, exposure_time)
               acquisition.acquire_camera_image_advanced(CameraAcquisitionSettings(camera_detector, size,
                   exposure_time, fixed_readout_area=FixedReadoutArea.FULL|HALF|QUARTER, frame_combining=n))
               detectors.get_camera_detector(CameraType.BM_CETA): insert(), retract(), insertion_state,
                   get_supported_image_sizes() -> [CameraImageSize(size, fixed_readout_area)], pixel_size,
                   exposure_time_limits
  TEM Scripting (temscript / pytemscript): AcqImageSize Full|Half|Quarter, binning 1|2|4|8, exposure time,
               AcqImageCorrection Default (dark + gain corrected) | Unprocessed
Presets from the Talos guide (Ceta 16M): Search Full 0.1 s binning 2-4, Preview Full/Half 0.5 s binning 1, Acquire
Full 1 s binning 1; frames summed 1 / 4 / 18 (low / medium / high dose) with maximum 8000 / 32000 / 144000 counts.

Signal chain per image pixel (binning b, F frames, exposure t):
  electrons      N ~ Poisson(rate * t), clipped at the full well (full_well per native pixel and frame)
  gain spread    N + sqrt((1/DQE0 - 1) N) * normal          (Landau spread of the scintillator signal)
  MTF            exp(-(f/f0)^2) at native frequencies, times the pixel aperture
  counts         counts_per_e * signal + read noise (read_noise * b * sqrt(F))
  unprocessed    + bias * F, times a fixed-pattern gain (pixels, rows, a gentle vignette); "Dark and gain"
                 correction (the default, like a gain reference) removes both
  output         uint16 when the summed, binned pixel cannot exceed 65535 counts, otherwise int32
counts_per_e, full_well, read_noise, bias, dqe0, mtf_f0 and gain_sigma are twin parameters (not vendor values);
change them with configuration.get_value('twin.camera={"counts_per_e": 30, ...}').
"""

import numpy as np

NAME = "BM-Ceta"
DISPLAY = "Ceta 16M (twin)"
NATIVE = 4096
PIXEL_M = 14e-6
BINNINGS = (1, 2, 4, 8)
AREAS = {"Full": 1.0, "Half": 0.5, "Quarter": 0.25}
EXPOSURE_LIMITS = (0.001, 10.0)
FRAME_PRESETS = {"Low dose": 1, "Medium dose": 4, "High dose": 18}
MODEL = {"counts_per_e": 30.0, "full_well": 8000.0, "read_noise": 0.5, "bias": 200.0, "dqe0": 0.55, "mtf_f0": 0.515,
         "gain_sigma": 0.03}


def area_name(readout):
    """Normalise FixedReadoutArea / AcqImageSize values ("Full", "HALF", 1, ...) to Full | Half | Quarter."""
    if readout is None or readout == "":
        return "Full"
    if isinstance(readout, (int, np.integer)):
        return ("Full", "Half", "Quarter")[int(readout)]
    r = str(readout).split(".")[-1].capitalize()
    if r not in AREAS:
        raise ValueError("readout area %r; use Full, Half or Quarter" % readout)
    return r


def binning_for(size, readout="Full"):
    """Binning that gives `size` pixels from the readout area. 1, 2, 4, 8 as on the Ceta; the twin also accepts 16 and
    32 at full readout (256 and 128 px, used by the alignment routines) - check get_supported_image_sizes() on a
    real Ceta."""
    area = NATIVE * AREAS[area_name(readout)]
    b = area / float(size)
    if b != int(b) or int(b) not in BINNINGS + (16, 32):
        raise ValueError("size %d is not available with the %s readout area (%s)" % (
            size, area_name(readout), ", ".join(str(int(area // x)) for x in BINNINGS)))
    return int(b)


def supported_sizes():
    """[(size, readout area)] as get_supported_image_sizes() reports them."""
    return [(int(NATIVE * f // b), a) for a, f in AREAS.items() for b in BINNINGS]


def output_dtype(model, binning, frames, corrected=True):
    top = model["full_well"] * binning * binning * frames + (0 if corrected else model["bias"] * frames)
    return np.uint16 if top <= 65535 else np.int32


def expose(rate, exposure, binning, frames=1, corrected=True, model=None, rng=np.random):
    """Camera image (counts) from an electron rate map (electrons per second per image pixel)."""
    m = dict(MODEL, **(model or {}))
    frames = max(1, int(frames))
    n = rate.shape[0]
    e = rng.poisson(np.clip(rate, 0, None) * float(exposure)).astype(np.float64)
    well_e = m["full_well"] * binning * binning * frames / m["counts_per_e"]
    saturated = int((e > well_e).sum())
    e = np.minimum(e, well_e)
    extra = max(0.0, 1.0 / m["dqe0"] - 1.0)
    sig = e + np.sqrt(extra * e) * rng.standard_normal(e.shape)
    f = np.fft.fftfreq(n)
    fx, fy = np.meshgrid(f, f)
    fn = np.hypot(fx, fy) / binning                              # cycles per native pixel
    mtf = np.exp(-(fn / m["mtf_f0"]) ** 2)
    if binning == 1:
        mtf = mtf * np.sinc(fx) * np.sinc(fy)                    # pixel aperture of a single native pixel
    sig = np.real(np.fft.ifft2(np.fft.fft2(sig) * mtf))
    counts = sig * m["counts_per_e"] + m["read_noise"] * binning * np.sqrt(frames) * rng.standard_normal(e.shape)
    if not corrected:
        g = np.random.default_rng(17 + binning)                  # fixed pattern: the same every acquisition
        px = 1 + m["gain_sigma"] * (g.random((n, n)) - 0.5) * 2 / np.sqrt(binning)
        row = 1 + m["gain_sigma"] * 0.5 * (g.random((n, 1)) - 0.5)
        vig = 1 + 0.04 * np.cos(2 * np.pi * np.arange(n) / n)[None, :]
        counts = counts * px * row * vig + m["bias"] * frames
    dt = output_dtype(m, binning, frames, corrected)
    top = np.iinfo(dt).max
    out = np.clip(np.round(counts), 0, top).astype(dt)
    return out, {"saturated_pixels": saturated, "clipped": int((counts >= top).sum()), "bits": 8 * np.dtype(dt).itemsize}


def is_diffraction(img):
    """True when a camera image was taken in diffraction (projector mode Diffraction): its pixel_size is then
    reciprocal space in 1/m, not a length."""
    try:
        return "diff" in str(img.metadata.optics.projector_mode).lower()
    except Exception:                                # noqa: BLE001
        return False


def wavelength_m(kv):
    """Relativistic electron wavelength (m) at kv kilovolts."""
    v = float(kv) * 1e3
    return 1.2264262e-9 / np.sqrt(v * (1 + 0.97847573e-6 * v)) if v > 0 else None


def pixel_info(img):
    """Calibration of a camera image for people and models. Imaging: pixel_size_nm, field_of_view_nm. Diffraction:
    camera length, pixel_size_inv_nm / field_of_view_inv_nm (reciprocal space, 1/nm) and the same in mrad; no
    magnification and no length (the image is a diffraction pattern, whatever the beam: parallel, SAED or nano-beam)."""
    md = img.metadata
    px = float(md.binary_result.pixel_size.x)
    n = int(img.data.shape[1])
    if not is_diffraction(img):
        return {"projector_mode": "Imaging", "pixel_size_nm": round(px * 1e9, 4), "field_of_view_nm": round(px * n * 1e9, 1)}
    out = {"projector_mode": "Diffraction", "pixel_size_inv_nm": float("%.4g" % (px * 1e-9)),
           "field_of_view_inv_nm": float("%.4g" % (px * n * 1e-9))}
    cl = getattr(md.optics, "camera_length", None)
    if cl:
        out["camera_length_mm"] = round(float(cl) * 1e3, 1)
    lam = wavelength_m((getattr(md.optics, "acceleration_voltage", 0) or 0) / 1e3)
    if lam:
        out["pixel_size_mrad"] = float("%.4g" % (px * lam * 1e3))
        out["field_of_view_mrad"] = float("%.4g" % (px * n * lam * 1e3))
    return out


def save_tiff(path, a, description="", pixel_size_m=None):
    """Write a 16-bit (uint16) or 32-bit (int32) grayscale TIFF, uncompressed, metadata text in ImageDescription and
    the pixel size as resolution in pixels per cm (readable by ImageJ / Fiji, Velox exports use the same tags)."""
    import struct
    a = np.ascontiguousarray(a)
    if a.dtype not in (np.uint16, np.int32):
        a = np.clip(a, 0, 65535).astype(np.uint16)
    h, w = a.shape
    desc = (description or "").encode("utf-8") + b"\0"
    bps, fmt = (16, 1) if a.dtype == np.uint16 else (32, 2)
    ppcm = int(round(0.01 / pixel_size_m)) if pixel_size_m else 1          # diffraction: pass None (no length)
    n_tags = 14
    ifd = 8
    res = ifd + 2 + n_tags * 12 + 4
    dsc = res + 16
    data = dsc + len(desc) + (len(desc) & 1)
    tags = [(256, 4, 1, w), (257, 4, 1, h), (258, 3, 1, bps), (259, 3, 1, 1), (262, 3, 1, 1), (270, 2, len(desc), dsc),
            (273, 4, 1, data), (277, 3, 1, 1), (278, 4, 1, h), (279, 4, 1, a.nbytes), (282, 5, 1, res),
            (283, 5, 1, res + 8), (296, 3, 1, 3), (339, 3, 1, fmt)]
    out = bytearray(struct.pack("<2sHI", b"II", 42, ifd))
    out += struct.pack("<H", n_tags)
    for tag, typ, count, value in tags:
        out += struct.pack("<HHI", tag, typ, count) + (struct.pack("<HH", value, 0) if typ == 3 else struct.pack("<I", value))
    out += struct.pack("<I", 0) + struct.pack("<IIII", ppcm, 1, ppcm, 1) + desc
    out += b"\0" * (data - len(out))
    out += a.astype(a.dtype.newbyteorder("<")).tobytes()
    with open(path, "wb") as fh:
        fh.write(out)
    return path
