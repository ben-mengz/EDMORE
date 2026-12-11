"""
Camera (BM-Ceta, Ceta 16M): the AutoScript camera calls of a Talos, one function each.

    cam = microscope.detectors.get_camera_detector(CameraType.BM_CETA)
    cam.insert(); cam.retract(); cam.insertion_state; cam.pixel_size; cam.exposure_time_limits
    cam.get_supported_image_sizes()                   # [CameraImageSize(size, fixed_readout_area)]
    microscope.acquisition.acquire_camera_image(CameraType.BM_CETA, 1024, 0.5)
    microscope.acquisition.acquire_camera_image_advanced(CameraAcquisitionSettings(
        CameraType.BM_CETA, size=2048, exposure_time=1.0, fixed_readout_area=FixedReadoutArea.HALF, frame_combining=4))
    microscope.acquisition.acquire_camera_series_advanced(settings, 10)

Readout area (Full/Half/Quarter, centred) and size give the binning (area / size: 1, 2, 4, 8). frame_combining =
frames summed: the exposure is split into sub-frames so bright images do not saturate (Talos guide: low dose 1,
medium 4, high dose 18 frames; max. 8000 counts per frame at binning 1).
"""
import json
import time

import numpy as np
from autoscript_tem_microscope_client.enumerations import CameraType
from autoscript_tem_microscope_client.structures import CameraAcquisitionSettings

from tem_twin3 import camera as ceta
from tem_twin3.workbench import function, Param

SIZES = [4096, 2048, 1024, 512, 256]
AREAS = ["Full", "Half", "Quarter"]


def _cam(ctx):
    return ctx.m.detectors.get_camera_detector(CameraType.BM_CETA)


def _settings(size, exposure, readout, frames):
    return CameraAcquisitionSettings(camera_detector=CameraType.BM_CETA, size=int(size), exposure_time=float(exposure),
                                     fixed_readout_area=readout, frame_combining=int(frames))


def _meta(img):
    md = img.metadata
    d = md.imaging_detectors[0] if md.imaging_detectors else None
    br = md.binary_result
    out = {"size": img.data.shape[0], "dtype": str(img.data.dtype)}
    cal = ceta.pixel_info(img)
    if cal["projector_mode"] == "Diffraction":
        out.update({"camera length (mm)": cal.get("camera_length_mm"), "pixel size (1/nm)": cal["pixel_size_inv_nm"],
                    "pixel size (mrad)": cal.get("pixel_size_mrad")})
    else:
        out["pixel size (nm)"] = round(br.pixel_size.x * 1e9, 5)
    if d is not None:
        out.update({"readout area (native px)": "%dx%d at (%d, %d)" % (d.readout_area.width, d.readout_area.height,
                                                                         d.readout_area.left, d.readout_area.top),
                    "binning": int(d.binning.x), "exposure (s)": d.exposure_time, "correction": d.dark_gain_correction_type})
    out.update({"min": float(img.data.min()), "mean": round(float(img.data.mean()), 2), "max": float(img.data.max())})
    return out


@function("Camera", "Camera info")
def camera_info(ctx):
    """Name, insertion state, pixel size, exposure limits and supported image sizes of the BM-Ceta."""
    c = _cam(ctx)
    try:
        lim = c.exposure_time_limits
        limits = "%g - %g" % (lim.min, lim.max)
    except Exception as ex:                          # noqa: BLE001 - the Talos BM-Ceta does not report them
        limits = "not reported (%s)" % str(ex).strip().splitlines()[-1]
    ctx.table([{"size": s.size, "readout area": s.fixed_readout_area,
                "binning": ceta.binning_for(s.size, s.fixed_readout_area)} for s in c.get_supported_image_sizes()],
              "supported image sizes")
    return {"name": c.name, "display name": c.display_name, "insertion": str(c.insertion_state),
            "pixel size (µm)": round(c.pixel_size.x * 1e6, 3), "exposure limits (s)": limits}


@function("Camera", "Insert camera")
def insert(ctx):
    _cam(ctx).insert()
    return {"insertion": str(_cam(ctx).insertion_state)}


@function("Camera", "Retract camera")
def retract(ctx):
    _cam(ctx).retract()
    return {"insertion": str(_cam(ctx).insertion_state)}


@function("Camera", "Acquire (Ceta, advanced)",
          size=Param(2048, choices=SIZES, help="image size in pixels; binning = readout area / size"),
          exposure=Param(1.0, 0.001, 10, unit="s"),
          readout_area=Param("Full", choices=AREAS, help="centred part of the 4096² sensor"),
          frames=Param(4, choices=[1, 4, 18], help="frames summed (frame_combining): 1 low dose, 4 medium, 18 high dose"),
          save_tiff=Param(True, help="save the raw counts as TIFF in ~/tem_twin_data (16- or 32-bit, metadata included)"))
def acquire(ctx, size=2048, exposure=1.0, readout_area="Full", frames=4, save_tiff=True):
    """acquisition.acquire_camera_image_advanced(CameraAcquisitionSettings(...)) - one camera image with readout
    area, binning and frames summed, shown with its histogram."""
    t0 = time.time()
    img = ctx.m.acquisition.acquire_camera_image_advanced(_settings(size, exposure, readout_area, frames))
    a = img.data
    px = None if ceta.is_diffraction(img) else img.metadata.binary_result.pixel_size.x
    ctx.image(a, "Ceta %d² · %g s · %s · %d frames" % (a.shape[0], exposure, readout_area, frames), pixel_size=px,
              calibration=ceta.pixel_info(img))
    h, e = np.histogram(a, 256)
    ctx.plot((e[:-1] + e[1:]) / 2, [h], "histogram", "counts", "pixels", log_y=True)
    out = _meta(img)
    out["acquisition time (s)"] = round(time.time() - t0, 2)
    if save_tiff:
        path = str(ctx.data_dir / ("%s_ceta_%d.tif" % (time.strftime("%Y%m%d-%H%M%S"), a.shape[0])))
        ceta.save_tiff(path, a, json.dumps(dict(out, readout_area=readout_area, frames_summed=frames)), px)   # px None in diffraction
        out["file"] = path
    return out


@function("Camera", "Acquire series", n=Param(10, 1, 100), size=Param(1024, choices=SIZES),
          exposure=Param(0.2, 0.001, 10, unit="s"), readout_area=Param("Full", choices=AREAS),
          frames=Param(1, choices=[1, 4, 18]))
def series(ctx, n=10, size=1024, exposure=0.2, readout_area="Full", frames=1):
    """acquisition.acquire_camera_series_advanced(settings, n): n images, their sum, and the drift between frames."""
    imgs = ctx.m.acquisition.acquire_camera_series_advanced(_settings(size, exposure, readout_area, frames), int(n))
    stack = np.stack([i.data.astype(np.float64) for i in imgs])
    diffraction = ceta.is_diffraction(imgs[0])
    px = imgs[0].metadata.binary_result.pixel_size.x
    shifts = [0.0]
    for k in range(1, len(stack)):
        f = np.fft.fft2(stack[k - 1]) * np.conj(np.fft.fft2(stack[k]))
        c = np.abs(np.fft.ifft2(f / (np.abs(f) + 1e-9)))
        j, i = np.unravel_index(np.argmax(c), c.shape)
        s = stack.shape[1]
        shifts.append(float(np.hypot((j + s // 2) % s - s // 2, (i + s // 2) % s - s // 2)) * px * 1e9)
    unit = "1/nm" if diffraction else "nm"                       # 1e-9 x pixel_size: 1/nm in diffraction, nm otherwise
    ctx.image(stack.sum(0), "sum of %d frames" % len(stack), pixel_size=None if diffraction else px,
              calibration=ceta.pixel_info(imgs[0]))
    ctx.plot(np.arange(len(stack)), [stack.mean(axis=(1, 2))], "mean counts per image", "image", "counts")
    ctx.plot(np.arange(len(stack)), [shifts], "shift from the previous image", "image", unit)
    return {"images": len(stack), "mean counts": round(float(stack.mean()), 2), "max shift (%s)" % unit: round(max(shifts), 3)}


@function("Camera", "Exposure check (saturation)", exposure=Param(1.0, 0.001, 10, unit="s"),
          size=Param(1024, choices=SIZES))
def exposure_check(ctx, exposure=1.0, size=1024):
    """Short test acquisition: the brightest counts per native pixel and frame against the full well, and the frames
    summed setting that keeps every frame below it (as Velox does: low dose 1, medium 4, high dose 18)."""
    img = ctx.m.acquisition.acquire_camera_image_advanced(_settings(size, min(exposure, 0.05), "Full", 1))
    b = ceta.binning_for(size, "Full")
    cfg = ctx.twin("camera") if ctx.is_twin else {}
    well = (cfg.get("model") or ceta.MODEL)["full_well"]
    peak_rate = float(np.percentile(img.data, 99.99)) / (b * b) / min(exposure, 0.05)     # counts / native px / s
    need = peak_rate * exposure / well
    preset = next((f for f in (1, 4, 18) if need <= f), None)
    return {"peak counts per native pixel at %g s" % exposure: round(peak_rate * exposure),
            "full well per frame": well, "frames needed": round(need, 2),
            "use": ("%d frame(s)" % preset) if preset else "shorter exposure or less intensity (even 18 frames saturate)"}


@function("Camera", "Camera model (twin)", twin_only=True,
          counts_per_e=Param(30.0, 1, 500, help="counts per primary electron"),
          full_well=Param(8000.0, 1000, 60000, help="counts per native pixel and frame"),
          read_noise=Param(0.5, 0, 50, help="counts rms per native pixel and frame"),
          dqe0=Param(0.55, 0.1, 1.0), correction=Param("default", choices=["default", "unprocessed"],
                                                      help="default = dark + gain corrected; unprocessed = raw"))
def camera_model(ctx, counts_per_e=30.0, full_well=8000.0, read_noise=0.5, dqe0=0.55, correction="default"):
    """Twin only: the parameters of the simulated Ceta (shared with the page's Camera tab)."""
    v = {"counts_per_e": counts_per_e, "full_well": full_well, "read_noise": read_noise, "dqe0": dqe0, "correction": correction}
    return ctx.twin("camera", v)["model"]
