"""
STEM (Talos F200X-type): every scanning function as an editable AutoScript script.

    microscope.optics.optical_mode = OpticalMode.STEM               # nanoprobe, projector at a camera length
    microscope.optics.scan_field_of_view = 100e-9                   # m
    microscope.optics.camera_length.value = ...available_values[k]  # sets the detector collection angles
    det = microscope.detectors.get_scanning_detector(DetectorType.HAADF)   # HAADF, BF, DF2, DF4, BF-S, DF-S
    det.insert(); det.gain = 60; det.offset = -80; det.collection_angle_limits
    microscope.acquisition.acquire_stem_images([DetectorType.HAADF, DetectorType.DF4], 1024, 10e-6)
    microscope.acquisition.acquire_stem_segment_images(df4.get_segments(), 512, 10e-6)     # DPC segments A-D
    microscope.optics.paused_scan_beam_position = Point(0.5, 0.5)    # park the probe (Ronchigram, point EDS)
    microscope.analysis.eds.acquire_spectrum(EdsAcquisitionSettings(...))                 # Super-X

Detectors and collection angles (twin geometry, radius in the camera plane / camera length): HAADF 5.7-30 mm
(<= 200 mrad, above the screen), BF 0-1.0 mm, DF2 2.6-5.6 mm (2 segments), DF4 1.3-4.6 mm (4 segments), Panther BF-S
0-1.0 mm (4 segments) and DF-S 1.3-2.8 / 2.8-5.2 mm (inner / outer, 4 segments each). BF/DF need the screen lifted.
ABF: a camera length at which the DF4 ring lies inside the bright-field disc (e.g. 520 mm with a 70 µm C2 aperture).
"""
import json
import math
import time

import numpy as np
from autoscript_tem_microscope_client.enumerations import (DetectorType, EdsDetectorType, ExposureTimeType, OpticalMode)
from autoscript_tem_microscope_client.structures import (EdsAcquisitionSettings, EdsSpectrumImageSettings, Point,
                                                         RunOptiStemSettings, RunStemAutoFocusSettings, StagePosition,
                                                         StemAcquisitionSettings)

from tem_twin3 import autoscript_compat as compat
from tem_twin3 import camera as ceta
from tem_twin3 import stem as stm
from tem_twin3.workbench import function, Param

DETS = stm.DETECTORS
SIZES = [256, 512, 1024, 2048, 4096]
LINES = {"C": 0.277, "N": 0.392, "O": 0.525, "Mg": 1.254, "Al": 1.487, "Si": 1.740, "S": 2.307, "Ti": 4.511, "Fe": 6.404,
         "Ni": 7.478, "Cu": 8.048, "Ge": 9.886, "Zr": 2.042, "Mo": 2.293, "Pd": 2.838, "Ag": 2.984, "Ce": 4.840, "W": 1.775,
         "Pt": 2.048, "Au": 2.123}


def _det(ctx, name):
    return ctx.m.detectors.get_scanning_detector(name)


def _save(ctx, img, name, extra=None):
    md = img.metadata
    px = md.binary_result.pixel_size.x
    meta = {"detector": md.binary_result.detector, "pixel_size_m": px, "dwell_time_s": md.scan_settings.dwell_time,
            "camera_length_m": md.optics.camera_length, "convergence_rad": md.optics.beam_convergence,
            "collection_angles_rad": [md.scanning_detectors[0].collection_angle_range.min, md.scanning_detectors[0].collection_angle_range.max],
            "probe_current_A": md.optics.beam_current, **(extra or {})}
    path = str(ctx.data_dir / ("%s_%s_%d.tif" % (time.strftime("%Y%m%d-%H%M%S"), name.replace("/", "-"), img.data.shape[0])))
    ceta.save_tiff(path, img.data, json.dumps(meta), px)
    return path


@function("STEM", "STEM mode", stem=Param(True, help="True: STEM (nanoprobe, scanning); False: TEM"))
def stem_mode(ctx, stem=True):
    """optics.optical_mode = OpticalMode.STEM / TEM. In STEM the probe is formed by the C2 aperture (semi-angle
    alpha ~ 0.15 mrad per µm: 50/70/150 µm -> 7.5/10.5/22.5 mrad) and the projector shows the pattern at a camera length."""
    o = ctx.m.optics
    o.optical_mode = OpticalMode.STEM if stem else OpticalMode.TEM
    out = {"optical mode": str(o.optical_mode), "probe mode": str(o.probe_mode)}
    if stem:
        out.update({"convergence semi-angle (mrad)": round(o.convergence_angle * 1e3, 2), "probe FWHM (nm)": (lambda um: None if um is None else round(um * 1e3, 4))(compat.beam_diameter_um(ctx.m, 7)),
                    "scan field (nm)": round(o.scan_field_of_view * 1e9, 2), "camera length": o.camera_length.value.label})
    return out


@function("STEM", "Detectors and collection angles")
def detectors(ctx):
    """Every scanning detector: insertion, segments, gain/offset and collection angles at the current camera length."""
    rows = []
    for name in ctx.m.detectors.scanning_detectors:
        d = _det(ctx, name)
        lim = d.collection_angle_limits
        rows.append({"detector": d.display_name, "position": str(d.insertion_state), "segments": ", ".join(s.name for s in d.get_segments()),
                     "enabled": ", ".join(s.name for s in d.get_enabled_segments()), "gain (dB)": round(d.gain, 1), "offset (%)": round(d.offset, 1),
                     "collection (mrad)": "%.1f - %.1f" % (lim.min * 1e3, lim.max * 1e3)})
    ctx.table(rows, "scanning detectors at camera length %s" % ctx.m.optics.camera_length.value.label)
    return {"camera length": ctx.m.optics.camera_length.value.label, "convergence (mrad)": round(ctx.m.optics.convergence_angle * 1e3, 2)}


@function("STEM", "Insert / retract detector", detector=Param("HAADF", choices=DETS), inserted=Param(True))
def insert_detector(ctx, detector="HAADF", inserted=True):
    d = _det(ctx, detector)
    (d.insert if inserted else d.retract)()
    return {"detector": detector, "position": str(d.insertion_state)}


@function("STEM", "Camera length", camera_length_mm=Param(98, choices=[27, 34, 44, 55, 70, 98, 125, 160, 205, 260, 330, 420, 520, 660, 820, 1050]))
def camera_length(ctx, camera_length_mm=98):
    """optics.camera_length.value: changes every detector's collection angles (angle = radius / camera length).
    Short: HAADF Z-contrast; long: BF/ABF and DPC (DF4 inside the bright-field disc)."""
    cl = ctx.m.optics.camera_length
    cl.value = min(cl.available_values, key=lambda v: abs(v.nominal - camera_length_mm * 1e-3))
    return detectors(ctx)


@function("STEM", "Scan field and rotation", fov_nm=Param(100.0, 1, 2e5, unit="nm"), rotation_deg=Param(0.0, -180, 180, unit="°"))
def scan_field(ctx, fov_nm=100.0, rotation_deg=0.0):
    o = ctx.m.optics
    o.scan_field_of_view = fov_nm * 1e-9
    o.scan_rotation = math.radians(rotation_deg)
    return {"scan field (nm)": round(o.scan_field_of_view * 1e9, 3), "rotation (deg)": round(math.degrees(o.scan_rotation), 2),
            "magnification": o.magnification.value.label}


@function("STEM", "Auto contrast / brightness", detector=Param("HAADF", choices=DETS), size=Param(256, choices=[128, 256, 512]),
          dwell_us=Param(2.0, 0.1, 100, unit="µs"))
def auto_contrast(ctx, detector="HAADF", size=256, dwell_us=2.0):
    """Velox 'Auto' with AutoScript calls: a test scan, then gain and offset so that 0.1-99.9 % of the signal spans
    10-85 % of the 16-bit range (detector output = offset + gain x detector current)."""
    d = _det(ctx, detector)
    if str(d.insertion_state) != "Inserted":
        d.insert()
    for _ in range(6):
        im = ctx.m.acquisition.acquire_stem_image(detector, int(size), dwell_us * 1e-6).data
        if (im >= 65535).mean() > 0.3:
            d.gain = max(0.0, d.gain - 20)
            continue
        pA = stm.to_current_pA(im, d.gain, d.offset)
        lo, hi = np.percentile(pA, [0.1, 99.9])
        if hi - lo <= 0:
            d.gain = min(80.0, d.gain + 20)
            continue
        g, o = stm.auto_gain_offset(lo, hi)
        d.gain, d.offset = g, o
        break
    im = ctx.m.acquisition.acquire_stem_image(detector, int(size), dwell_us * 1e-6)
    ctx.image(im.data, "%s after auto C/B" % detector, pixel_size=im.metadata.binary_result.pixel_size.x)
    return {"detector": detector, "gain (dB)": round(d.gain, 2), "offset (%)": round(d.offset, 2),
            "min / mean / max": "%d / %d / %d" % (im.data.min(), im.data.mean(), im.data.max())}


@function("STEM", "Acquire STEM images",
          detectors=Param("HAADF,BF,DF4", help="comma-separated: HAADF, BF, DF2, DF4, BF-S, DF-S (inserted ones are used)"),
          size=Param(1024, choices=SIZES), dwell_us=Param(10.0, 0.05, 1000, unit="µs"),
          save_tiff=Param(True, help="16-bit TIFF per detector in ~/tem_twin_data"))
def acquire(ctx, detectors="HAADF,BF,DF4", size=1024, dwell_us=10.0, save_tiff=True):
    """acquisition.acquire_stem_images(detectors, size, dwell): one scan, one image per detector (simultaneous)."""
    names = [d.strip() for d in detectors.split(",") if d.strip()]
    names = [d for d in names if str(_det(ctx, d).insertion_state) == "Inserted"] or ["HAADF"]
    t0 = time.time()
    imgs = ctx.m.acquisition.acquire_stem_images(names, int(size), dwell_us * 1e-6)
    out = {"scan": "%d² · %g µs · frame %.2f s" % (size, dwell_us, imgs[0].metadata.scan_settings.frame_time), "computed in (s)": round(time.time() - t0, 1)}
    for img in imgs:
        md = img.metadata
        lim = md.scanning_detectors[0].collection_angle_range
        ctx.image(img.data, "%s · %.0f-%.0f mrad" % (md.binary_result.detector, lim.min * 1e3, lim.max * 1e3), pixel_size=md.binary_result.pixel_size.x)
        if save_tiff:
            out[md.binary_result.detector] = _save(ctx, img, md.binary_result.detector)
    return out


@function("STEM", "DPC / iDPC / dDPC",
          segments_of=Param("DF4", choices=["DF4", "DF-S", "BF-S"]), size=Param(512, choices=SIZES[:4]),
          dwell_us=Param(10.0, 0.05, 1000, unit="µs"), dpc_rotation_deg=Param(0.0, -180, 180, unit="°"),
          save_tiff=Param(False))
def dpc(ctx, segments_of="DF4", size=512, dwell_us=10.0, dpc_rotation_deg=0.0, save_tiff=False):
    """Four opposite segments (A = +x, B = +y, C = -x, D = -y) -> DPC vector (A - C, B - D) / sum, rotated by the DPC
    rotation (= detector rotation offset - scan rotation, calibrate it per camera length), then the integrated (iDPC,
    ~ projected potential) and differentiated (dDPC, ~ charge density) images (Velox manual; Lazic et al. 2016).
    Choose the camera length so that the bright-field disc is 3-5x the DF4 hole and inside its outer edge."""
    d = _det(ctx, segments_of)
    d.insert()
    names = ["Inner1", "Inner2", "Inner3", "Inner4"] if segments_of == "DF-S" else ["Segment1", "Segment2", "Segment3", "Segment4"]
    segs = d.get_segments(names)
    imgs = ctx.m.acquisition.acquire_stem_segment_images(segs, int(size), dwell_us * 1e-6)
    cur = [stm.to_current_pA(i.data, s.gain, s.offset) for i, s in zip(imgs, segs)]
    vx, vy = stm.dpc(cur, dpc_rotation_deg)
    px = imgs[0].metadata.binary_result.pixel_size.x
    mag = np.hypot(vx, vy)
    ang, r = np.arctan2(vy, vx), np.clip(mag / max(np.percentile(mag, 99), 1e-12), 0, 1)
    wheel = np.stack([r * (0.5 + 0.5 * np.cos(ang - p)) * 255 for p in (0, 2.094, -2.094)], axis=-1)
    ctx.image(wheel, "DPC (colour wheel: direction = hue, strength = brightness)", pixel_size=px)
    ip, dp = stm.idpc(vx, vy), stm.ddpc(vx, vy)
    ctx.image(ip, "iDPC", pixel_size=px)
    ctx.image(dp, "dDPC", pixel_size=px, symmetric=True)
    out = {"segments": [i.metadata.binary_result.detector for i in imgs], "camera length": imgs[0].metadata.optics.camera_length,
           "mean segment currents (pA)": [round(float(c.mean()), 3) for c in cur]}
    if save_tiff:
        a = ((ip - ip.min()) / max(np.ptp(ip), 1e-12) * 65535).astype(np.uint16)
        path = str(ctx.data_dir / ("%s_iDPC_%d.tif" % (time.strftime("%Y%m%d-%H%M%S"), size)))
        ceta.save_tiff(path, a, json.dumps({"kind": "iDPC", "dpc_rotation_deg": dpc_rotation_deg}), px)
        out["file"] = path
    return out


@function("STEM", "DPC rotation calibration", segments_of=Param("DF4", choices=["DF4", "DF-S"]), size=Param(256, choices=[128, 256, 512]),
          dwell_us=Param(10.0, 0.05, 1000, unit="µs"))
def dpc_rotation(ctx, segments_of="DF4", size=256, dwell_us=10.0):
    """Find the DPC rotation: for a thin specimen the DPC field is a gradient (curl-free), so scan the rotation and
    keep the one with the smallest curl (equivalently the largest iDPC contrast)."""
    d = _det(ctx, segments_of)
    d.insert()
    names = ["Inner1", "Inner2", "Inner3", "Inner4"] if segments_of == "DF-S" else ["Segment1", "Segment2", "Segment3", "Segment4"]
    segs = d.get_segments(names)
    imgs = ctx.m.acquisition.acquire_stem_segment_images(segs, int(size), dwell_us * 1e-6)
    cur = [stm.to_current_pA(i.data, s.gain, s.offset) for i, s in zip(imgs, segs)]
    angles = np.arange(-180, 180, 2.0)
    curl = []
    for a in angles:
        vx, vy = stm.dpc(cur, a)
        n = vx.shape[0]
        ky = -np.fft.fftfreq(n)[:, None]
        kx = np.fft.fftfreq(n)[None, :]
        lp = np.exp(-(kx ** 2 + ky ** 2) / (2 * 0.08 ** 2))
        c = np.fft.ifft2(2j * np.pi * (kx * np.fft.fft2(vy) - ky * np.fft.fft2(vx)) * lp)
        curl.append(float(np.mean(np.abs(c) ** 2)))
    best = float(angles[int(np.argmin(curl))])
    # curl-free holds for theta and theta + 180°: pick the sign for which the potential (iDPC) is high where the
    # specimen scatters strongly (HAADF), i.e. the atoms / particles are bright in iDPC
    sign = "not checked (insert the HAADF detector)"
    h = _det(ctx, "HAADF")
    if str(h.insertion_state) == "Inserted":
        ha = ctx.m.acquisition.acquire_stem_image("HAADF", int(size), dwell_us * 1e-6).data.astype(float)
        ip = stm.idpc(*stm.dpc(cur, best))
        if np.corrcoef(ip.ravel(), ha.ravel())[0, 1] < 0:
            best = (best + 360.0) % 360.0 - 180.0
        sign = "checked against HAADF"
    ctx.plot(angles, [curl], "curl of the DPC field vs rotation", "DPC rotation (deg)", "mean curl²", log_y=True)
    return {"DPC rotation (deg)": best, "180° ambiguity": sign,
            "note": "use this in DPC / iDPC (and in the STEM tab of the twin page); it changes with camera length and scan rotation"}


@function("STEM", "Probe position (park beam)", x=Param(0.5, 0, 1), y=Param(0.5, 0, 1))
def park(ctx, x=0.5, y=0.5):
    """optics.paused_scan_beam_position = Point(x, y): the probe stops at that point of the scan field (fractions,
    origin top left) for a Ronchigram or a point EDS spectrum."""
    ctx.m.optics.paused_scan_beam_position = Point(float(x), float(y))
    p = ctx.m.optics.paused_scan_beam_position
    return {"beam position": [round(p.x, 3), round(p.y, 3)]}


@function("STEM", "Ronchigram (camera)", exposure=Param(0.2, 0.001, 10, unit="s"), size=Param(1024, choices=[256, 512, 1024, 2048]))
def ronchigram(ctx, exposure=0.2, size=1024):
    """With the scan stopped (beam parked on thin amorphous film), the Ceta records the Ronchigram: the shadow image
    of the specimen in the bright-field disc. Round and centred speckle = focused, stigmated probe with a centred C2
    aperture; a ring of infinite magnification appears close to focus (Cs). Talos guide, HR-STEM."""
    from autoscript_tem_microscope_client.enumerations import CameraType
    img = ctx.m.acquisition.acquire_camera_image(CameraType.BM_CETA, int(size), float(exposure))
    cal = ceta.pixel_info(img)
    ctx.image(np.log1p(img.data.astype(float)), "Ronchigram (log) · CL %s" % ctx.m.optics.camera_length.value.label,
              calibration=cal)
    return {"pixel (mrad)": cal.get("pixel_size_mrad"), "pixel (1/nm)": cal.get("pixel_size_inv_nm"), "max counts": int(img.data.max())}


@function("STEM", "STEM auto focus", detector=Param("HAADF", choices=DETS), size=Param(256, choices=[128, 256, 512]),
          dwell_us=Param(2.0, 0.1, 100, unit="µs"), stigmate=Param(False, help="also tune the condenser stigmator"),
          accuracy=Param("Fine", choices=["Coarse", "Fine", "UltraFine"]))
def autofocus(ctx, detector="HAADF", size=256, dwell_us=2.0, stigmate=False, accuracy="Fine"):
    """auto_functions.run_stem_auto_focus: maximises the image sharpness (signal power at mid frequencies above the
    noise floor) over the objective focus, optionally also over the condenser stigmator."""
    r = ctx.m.auto_functions.run_stem_auto_focus(RunStemAutoFocusSettings(scanning_detector=detector, size=int(size),
                                                                          dwell_time=dwell_us * 1e-6, auto_stigmate=bool(stigmate),
                                                                          accuracy_level=accuracy))
    im = ctx.m.acquisition.acquire_stem_image(detector, int(size), dwell_us * 1e-6)
    ctx.image(im.data, "%s after auto focus" % detector, pixel_size=im.metadata.binary_result.pixel_size.x)
    return {"focus change (nm)": round(r.defocus * 1e9, 2), "stigmator change": r.astigmatism,
            "objective defocus now (nm)": round(ctx.m.optics.focusing.stem.objective.defocus * 1e9, 1)}


@function("STEM", "OptiSTEM (C1 / C1A1)", method=Param("C1A1", choices=["C1", "C1A1"],
          help="C1: probe focus; C1A1: focus and condenser two-fold astigmatism"), dwell_us=Param(16.0, 1, 100, unit="µs"))
def opti_stem(ctx, method="C1A1", dwell_us=16.0):
    """auto_functions.run_opti_stem: maximises the image power up to the cut-off frequency (4 px) over the probe focus
    and, for C1A1, the condenser stigmator. Run it at high magnification on a thin, structured area."""
    r = ctx.m.auto_functions.run_opti_stem(RunOptiStemSettings(method=method, dwell_time=dwell_us * 1e-6))
    im = ctx.m.acquisition.acquire_stem_image("HAADF", 256, dwell_us * 1e-6)
    ctx.image(im.data, "HAADF after OptiSTEM %s" % method, pixel_size=im.metadata.binary_result.pixel_size.x)
    return {"quality": r.quality, "objective defocus (nm)": round(ctx.m.optics.focusing.stem.objective.defocus * 1e9, 1)}


# ------------------------------------------------------------------------------------------- STEM auto align
def _sharp(img):
    n = img.shape[0]
    w = np.hanning(n)
    F = np.abs(np.fft.fft2((img - img.mean()) * w[:, None] * w[None, :])) ** 2
    k = np.hypot(*np.meshgrid(np.fft.fftfreq(n), np.fft.fftfreq(n)))
    return float((F[(k > 0.03) & (k < 0.3)] - F[k > 0.42].mean()).sum())


def _fshift(img, dx, dy):
    n = img.shape[0]
    fy, fx = np.meshgrid(np.fft.fftfreq(n), np.fft.fftfreq(n), indexing="ij")
    return np.real(np.fft.ifft2(np.fft.fft2(img) * np.exp(-2j * np.pi * (fx * dx - fy * dy))))


def _xshift(a, b, sig=2.5, iters=3):
    """Shift (px; x right, y up) that moves image a onto b: low-passed cross-correlation, sub-pixel parabola, refined
    by shifting b back and measuring again (robust for noisy, blurred scans)."""
    n = a.shape[0]
    w = np.hanning(n)
    w2 = w[:, None] * w[None, :]
    fy, fx = np.meshgrid(np.fft.fftfreq(n) * n, np.fft.fftfreq(n) * n, indexing="ij")
    g = np.exp(-4 * np.pi ** 2 * sig ** 2 * (fx ** 2 + fy ** 2) / n ** 2)

    def once(a, b):
        c = np.real(np.fft.ifft2(np.fft.fft2((b - b.mean()) * w2) * np.conj(np.fft.fft2((a - a.mean()) * w2)) * g))
        c = np.fft.fftshift(c)
        m = n // 4
        sub = c[n // 2 - m:n // 2 + m, n // 2 - m:n // 2 + m]
        j, i = np.unravel_index(int(np.argmax(sub)), sub.shape)
        j, i = j + n // 2 - m, i + n // 2 - m

        def par(vm, v0, vp):
            d = vm - 2 * v0 + vp
            return 0.0 if d == 0 else 0.5 * (vm - vp) / d
        dx = i - n // 2 + par(c[j, i - 1], c[j, i], c[j, i + 1])
        dy = j - n // 2 + par(c[j - 1, i], c[j, i], c[j + 1, i])
        return np.array([dx, -dy])
    d = once(a, b)
    for _ in range(iters - 1):
        d = d + once(a, _fshift(b, -d[0], -d[1]))
    return d


def _parabola(get, put, h, measure):
    x0 = get()
    ks = np.arange(-2, 3, dtype=float)
    ys = []
    for k in ks:
        put(x0 + k * h)
        ys.append(measure())
    a, b, _ = np.polyfit(ks, ys, 2)
    kb = float(np.clip(-b / (2 * a), -2.5, 2.5)) if a < 0 else float(ks[int(np.argmax(ys))])
    put(x0 + kb * h)
    return kb * h


@function("STEM", "STEM auto align",
          steps=Param("probe,gain,z,c2,optistem,diff,gain", help="comma list of: probe, gain, z, c2, optistem, diff"),
          z_range_um=Param(60.0, 1, 300, unit="µm", help="± search range of the stage height"),
          dwell_us=Param(16.0, 2, 64, unit="µs"))
def stem_auto_align(ctx, steps="probe,gain,z,c2,optistem,diff,gain", z_range_um=60.0, dwell_us=16.0):
    """STEM alignment with AutoScript calls only (Talos guide order):
    probe   70 µm C2 aperture, spot 7 (nanoprobe ~10 mrad, ~20 pA), objective aperture out
    gain    HAADF Auto C/B (detector current -> gain/offset)
    z       eucentric height: stage Z for the sharpest HAADF image at the eucentric objective focus, at 3 fields
    c2      C2 aperture on the axis: objective focus wobble ±W moves the image by 2W·θ when the probe-forming cone is
            tilted by θ; the aperture is moved (calibrated 2x2 matrix) until θ < 0.2 mrad
    optistem  OptiSTEM C1A1 at high magnification (probe focus and condenser stigmation)
    diff    bright-field disc centred on the detectors (Ceta pattern with the scan paused, image/diffraction shift)
    The scan field is restored at the end."""
    m, o = ctx.m, ctx.m.optics
    if str(o.optical_mode) != "Stem":
        o.optical_mode = OpticalMode.STEM
    dwell = dwell_us * 1e-6
    todo = [x.strip() for x in steps.split(",") if x.strip()]
    fov0 = o.scan_field_of_view
    rot = o.scan_rotation
    stage = m.specimen.stage
    obj = o.focusing.stem.objective
    rows = []

    def shot(dw=dwell, size=256):
        ctx.check()
        return m.acquisition.acquire_stem_image("HAADF", size, dw).data.astype(np.float64)

    def msharp(k=2):
        return float(np.mean([_sharp(shot()) for _ in range(k)]))

    def centre_on_structure():
        img, B = shot(), 32
        n = img.shape[0]
        best, bi, bj = -1.0, n // B // 2, n // B // 2
        for j in range(1, n // B - 1):
            for i in range(1, n // B - 1):
                blk = img[j * B:(j + 1) * B, i * B:(i + 1) * B]
                sd = blk.var() - max(blk.mean(), 0)
                if sd > best:
                    best, bi, bj = sd, i, j
        px = o.scan_field_of_view / n
        x, y = ((bi + 0.5) * B - n / 2) * px, -((bj + 0.5) * B - n / 2) * px
        stage.relative_move(StagePosition(x=x * math.cos(rot) - y * math.sin(rot), y=x * math.sin(rot) + y * math.cos(rot)))

    def note(step, status, text):
        rows.append([step, status, text])
        ctx.log("%s: %s · %s" % (step, status, text))

    for step in todo:
        ctx.check()
        if step == "probe":
            t = []
            c2 = o.aperture_mechanisms.C2
            if str(c2.insertion_state) != "Inserted":
                c2.insert()
                t.append("C2 inserted")
            want = min(c2.apertures, key=lambda a: abs(compat.aperture_um(a) - 70))
            if c2.aperture.name != want.name:
                c2.aperture = want
                t.append("C2 %s" % want.name)
            if not 6 <= o.spot_size_index <= 9:
                o.spot_size_index = 7
                t.append("spot 7")
            oa = o.aperture_mechanisms.objective
            if str(oa.insertion_state) == "Inserted":
                oa.retract()
                t.append("objective aperture out")
            note("probe", "fixed" if t else "ok", ", ".join(t) or "C2 %s, spot %d" % (c2.aperture.name, o.spot_size_index))
        elif step == "gain":
            o.scan_field_of_view = 3.8e-6
            r = auto_contrast(ctx, "HAADF", 256, 2.0)
            note("gain", "fixed", "gain %.1f dB, offset %.1f %%" % (r["gain (dB)"], r["offset (%)"]))
        elif step == "z":
            obj.defocus = 0.0
            z0 = stage.position.z
            best = z0
            for fov, span, n in ((3.8e-6, z_range_um * 1e-6, 25), (4.4e-7, 4e-6, 17), (7.7e-8, 0.5e-6, 11)):
                centre_on_structure()
                o.scan_field_of_view = fov
                for _ in range(4):                                  # sharpest at an end of the range: search on
                    zs = best + np.linspace(-span, span, n)
                    vals = []
                    for z in zs:
                        stage.absolute_move(StagePosition(z=float(z)))
                        vals.append(msharp(2 if fov < 1e-7 else 1))
                    k = int(np.argmax(vals))
                    best = float(zs[k])
                    if 0 < k < n - 1:
                        break
                stage.absolute_move(StagePosition(z=best))
            note("z", "ok" if abs(best - z0) < 0.2e-6 else "fixed", "Z %.2f -> %.2f µm" % (z0 * 1e6, best * 1e6))
        elif step == "c2":
            o.scan_field_of_view = 4.4e-7
            centre_on_structure()
            ap = o.aperture_mechanisms.C2

            def tilt(W=1000e-9, k=2):
                d0, sx = obj.defocus, np.zeros(2)
                for _ in range(k):
                    obj.defocus = d0 + W
                    a = shot()
                    obj.defocus = d0 - W
                    b = shot()
                    sx += _xshift(b, a)
                obj.defocus = d0
                px = o.scan_field_of_view / 256
                v = -sx / k * px / (2 * W) * 1e3
                c, s_ = math.cos(rot), math.sin(rot)
                return np.array([v[0] * c - v[1] * s_, v[0] * s_ + v[1] * c])
            t = tilt()
            t0 = float(np.hypot(*t))
            if t0 < 0.2:
                note("c2", "ok", "cone %.2f mrad off axis" % t0)
                continue
            p0 = ap.position
            dd = 5e-6
            cols = []
            for ex, ey in ((dd, 0), (0, dd)):
                ap.position = Point(p0.x + ex, p0.y + ey)
                cols.append((tilt() - t) / dd)
            ap.position = Point(p0.x, p0.y)
            M = np.array(cols).T                                   # mrad per m of aperture travel
            if abs(np.linalg.det(M)) < 0.25 * (6 / 20e-6) ** 2:
                M = np.eye(2) * 6 / 20e-6
            for _ in range(6):
                d = np.linalg.solve(M, t)
                p = ap.position
                ap.position = Point(p.x - d[0], p.y - d[1])
                big = np.hypot(*t) > 1
                t = tilt(1000e-9 if big else 1500e-9, 2 if big else 3)
                if np.hypot(*t) < 0.1:
                    break
            t1 = float(np.hypot(*t))
            note("c2", "fixed" if t1 < 0.2 else "off", "cone %.2f -> %.2f mrad off axis" % (t0, t1))
        elif step == "optistem":
            o.scan_field_of_view = 7.7e-8
            centre_on_structure()
            o.scan_field_of_view = 3.9e-8
            r = m.auto_functions.run_opti_stem(RunOptiStemSettings(method="C1A1", dwell_time=dwell * 2))
            note("optistem", "fixed" if r.quality != "Bad" else "off", "C1A1 %s, defocus %.1f nm" % (r.quality, obj.defocus * 1e9))
        elif step == "diff":
            from autoscript_tem_microscope_client.enumerations import CameraType
            o.paused_scan_beam_position = Point(0.5, 0.5)

            def disc():
                img = m.acquisition.acquire_camera_image(CameraType.BM_CETA, 512, 0.05)
                d = img.data.astype(np.float64)
                e = np.clip(d - 0.5 * d.max(), 0, None)
                if e.sum() <= 0:
                    raise RuntimeError("no bright-field disc on the camera")
                j, i = np.indices(d.shape)
                pxr = img.metadata.binary_result.pixel_size.x * 1e3          # mrad per pixel
                return np.array([((i * e).sum() / e.sum() - d.shape[1] / 2 + 0.5) * pxr,
                                 -((j * e).sum() / e.sum() - d.shape[0] / 2 + 0.5) * pxr])
            sh = o.deflectors.image_shift
            c = disc()
            c0 = float(np.hypot(*c))
            if c0 < 0.3:
                note("diff", "ok", "disc %.2f mrad from the centre" % c0)
            else:
                p0, dd, cols = sh, 2e-7, []
                for ex, ey in ((dd, 0), (0, dd)):
                    o.deflectors.image_shift = Point(p0.x + ex, p0.y + ey)
                    cols.append((disc() - c) / dd)
                o.deflectors.image_shift = Point(p0.x, p0.y)
                M = np.array(cols).T
                for _ in range(6):
                    d = np.linalg.solve(M, c)
                    p = o.deflectors.image_shift
                    o.deflectors.image_shift = Point(p.x - d[0], p.y - d[1])
                    c = disc()
                    if np.hypot(*c) < 0.05:
                        break
                note("diff", "fixed", "disc %.2f -> %.2f mrad from the centre" % (c0, float(np.hypot(*c))))
        else:
            note(step, "skip", "unknown step")
    o.scan_field_of_view = fov0
    im = m.acquisition.acquire_stem_image("HAADF", 512, dwell)
    ctx.image(im.data, "HAADF after STEM auto align", pixel_size=im.metadata.binary_result.pixel_size.x)
    ctx.table([["step", "status", "result"]] + rows, "STEM auto align")
    return {r[0]: "%s · %s" % (r[1], r[2]) for r in rows}


@function("STEM", "Focus series", detector=Param("HAADF", choices=DETS), start_nm=Param(-200.0), stop_nm=Param(200.0),
          steps=Param(9, 2, 41), size=Param(256, choices=[128, 256, 512]), dwell_us=Param(4.0, 0.1, 100, unit="µs"))
def focus_series(ctx, detector="HAADF", start_nm=-200.0, stop_nm=200.0, steps=9, size=256, dwell_us=4.0):
    """Probe defocus series with the objective (optics.focusing.stem.objective.defocus) and the image sharpness."""
    f = ctx.m.optics.focusing.stem.objective
    d0 = f.defocus
    zs, sh = np.linspace(start_nm, stop_nm, int(steps)), []
    for z in zs:
        ctx.check()
        f.defocus = d0 + z * 1e-9
        im = ctx.m.acquisition.acquire_stem_image(detector, int(size), dwell_us * 1e-6).data.astype(float)
        F = np.abs(np.fft.fft2(im - im.mean())) ** 2
        k = np.hypot(*np.meshgrid(np.fft.fftfreq(im.shape[0]), np.fft.fftfreq(im.shape[0])))
        sh.append(float((F[(k > 0.03) & (k < 0.3)] - F[k > 0.42].mean()).sum()))
    f.defocus = d0
    ctx.plot(zs, [sh], "sharpness vs defocus", "defocus change (nm)", "signal power")
    return {"sharpest at (nm)": float(zs[int(np.argmax(sh))])}


@function("STEM", "EDS spectrum (Super-X)", live_time=Param(10.0, 0.1, 600, unit="s"), dispersion=Param(10.0, choices=[5.0, 10.0, 20.0]),
          log_scale=Param(True))
def eds_spectrum(ctx, live_time=10.0, dispersion=10.0, log_scale=True):
    """analysis.eds.acquire_spectrum: at the parked beam (scan stopped) or from the scanned field. Lines are identified
    from the strongest peaks."""
    sp = ctx.m.analysis.eds.acquire_spectrum(EdsAcquisitionSettings(eds_detector=EdsDetectorType.SUPER_X, dispersion=float(dispersion),
                                                                    shaping_time=1e-6, exposure_time=float(live_time),
                                                                    exposure_time_type=ExposureTimeType.LIVE_TIME))
    d = sp.data.astype(float)
    E = (np.arange(d.size) + 0.5) * dispersion / 1000
    keep = E < 20
    ctx.plot(E[keep], [d[keep]], "Super-X spectrum", "energy (keV)", "counts", log_y=bool(log_scale))
    found = []
    for el, e in LINES.items():
        b = int(e * 1000 / dispersion)
        w = max(3, int(80 / dispersion))
        peak = d[b - w:b + w + 1].sum()
        bg = 0.5 * (d[b - 3 * w:b - w].mean() + d[b + w + 1:b + 3 * w + 1].mean()) * (2 * w + 1)
        if peak - bg > 5 * math.sqrt(max(bg, 1)):
            found.append({"element": el, "line (keV)": e, "net counts": int(peak - bg)})
    ctx.table(found, "identified lines")
    a = sp.metadata.analytical_detectors[0]
    return {"live time (s)": round(a.live_time, 2), "real time (s)": round(a.real_time, 2), "input count rate (cps)": round(a.input_count_rate),
            "dead time (%)": round(100 * (1 - a.output_count_rate / max(a.input_count_rate, 1e-9)), 2), "total counts": int(d.sum())}


@function("STEM", "EDS spectrum image (map)", size=Param(64, choices=[32, 64, 128, 256]), dwell_us=Param(50.0, 1, 10000, unit="µs"),
          dispersion=Param(10.0, choices=[5.0, 10.0, 20.0]), elements=Param("C,Cu,Au", help="comma-separated elements to map"))
def eds_map(ctx, size=64, dwell_us=50.0, dispersion=10.0, elements="C,Cu,Au"):
    """analysis.eds.acquire_spectrum_image -> .emd (HDF5) in ~/tem_twin_data, elemental maps by peak-window
    integration minus a linear background, and the simultaneous HAADF image."""
    import h5py
    si = ctx.m.analysis.eds.acquire_spectrum_image(EdsSpectrumImageSettings(eds_detector=EdsDetectorType.SUPER_X, dispersion=float(dispersion),
                                                                            shaping_time=1e-6, dwell_time=dwell_us * 1e-6, size=int(size),
                                                                            scanning_detectors=[DetectorType.HAADF]))
    path = str(ctx.data_dir / ("%s_eds_si_%d.emd" % (time.strftime("%Y%m%d-%H%M%S"), size)))
    si.save(path)
    with h5py.File(path) as f:
        g = f["Data/SpectrumImage"]
        cube = g[list(g)[0]]["Data"][()]
        imgs = f.get("Data/Image")
        if imgs is not None:
            for k in imgs:
                ctx.image(imgs[k]["Data"][()][..., 0], "HAADF (simultaneous)")
    out = {"file": path, "cube": "%d x %d x %d" % cube.shape, "total counts": int(cube.sum())}
    for el in [e.strip() for e in elements.split(",") if e.strip() in LINES]:
        mp = stm.element_map(cube, dispersion, LINES[el])
        ctx.image(mp, "%s map (%.2f keV)" % (el, LINES[el]))
        out[el + " counts"] = int(mp.clip(0).sum())
    s = cube.sum(axis=(0, 1)).astype(float)
    E = (np.arange(s.size) + 0.5) * dispersion / 1000
    ctx.plot(E[E < 20], [s[E < 20]], "sum spectrum", "energy (keV)", "counts", log_y=True)
    return out
