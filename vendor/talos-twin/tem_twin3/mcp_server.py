"""
MCP server for the TEM Alignment Twin (FastMCP).

It lets an LLM operate the microscope through tools: read the column state, change optics, move the stage,
acquire images (returned as pictures), measure the beam and run the autofocus. The hackathon app has no auto
alignment tool (Meng 2026-12-04): aligning the column is left to the user.
Every tool goes through the AutoScript TEM client, so the same server works against the twin
(`python -m tem_twin3`, AutoScript on localhost:7524) and, in principle, an AutoScript-enabled microscope.

    python -m tem_twin3.mcp_server                        # stdio (Claude Desktop, Claude Code, ...)
    python -m tem_twin3.mcp_server --transport http       # streamable HTTP on 127.0.0.1:8000/mcp
    python -m tem_twin3.mcp_server --read-only            # only tools that do not change the column

Units at the tool boundary are the ones an operator uses: nm, µm, mrad, kV, degrees.
"""

import argparse
import base64
import contextlib
import io
import json
import math
import os
import sys
import threading
import time
import warnings
import zlib
from typing import Annotated, Literal, Optional

import numpy as np
from fastmcp import FastMCP
from fastmcp.utilities.types import Image
from pydantic import Field

warnings.filterwarnings("ignore", category=DeprecationWarning, module=r"tem_twin3\..*|autoscript.*")

CONFIG = {
    "host": os.environ.get("TEM_AUTOSCRIPT_HOST", "localhost"),
    "port": int(os.environ.get("TEM_AUTOSCRIPT_PORT", "7524")),
    "read_only": os.environ.get("TEM_MCP_READ_ONLY", "0") == "1",
    "cs_m": float(os.environ.get("TEM_CS_M", "1.2e-3")),
    "start_twin": os.environ.get("TEM_START_TWIN", "browser"),   # browser | headless | no
    # asyncroscopy's 14 AutoScriptMicroscope_* tools (asyncroscopy_tools.py) are off by default: with them and the SEM
    # twin's tools, HU llm3 wrote broken tool calls in 10 of 10 tries, without them it called the tool 10 of 10
    # (2026-12-04). Turn them on with --asyncroscopy or TEM_MCP_ASYNCROSCOPY=1.
    "asyncroscopy": os.environ.get("TEM_MCP_ASYNCROSCOPY", "0") == "1",
}
_twin_proc = {"p": None}

INSTRUCTIONS = """\
Tools to operate a TEM through Thermo Fisher AutoScript. By default the target is the TEM Alignment Twin,
a simulated Titan 300 (300 kV) or Talos F200X (up to 200 kV), whichever the app selected; microscope_status gives
the high tension. It is a simulated column with hidden misalignments; the same tools would act on a real microscope if the server is
pointed at one, so change the column deliberately and in small steps.

Typical workflow: microscope_status -> (insert C2 aperture, beam on) -> acquire_image to look -> align with
set_deflector, set_stigmator, aperture and move_stage, checking with acquire_image and measure_beam -> set
magnification -> run_auto_function beam_tilt_autofocus -> acquire_image. There is no automatic alignment. acquire_image returns the camera picture; add fft=true to see Thon rings (needs amorphous carbon
under the beam and a few hundred nm underfocus; on the twin use 1.05 Mx or more, because its simulated camera has
only 256 px - a real 4k camera shows them from about 400 kx).

Units: stage in µm, defocus in nm (negative = underfocus), beam/image shift in nm, beam tilt in mrad,
gun tilt and stigmators in logical units (-1..1), intensity 0..1 (0.45 = crossover on the twin).
Magnification steps (Talos): LM 25x-2300x (objective nearly off), Mi 2600x-9500x, SA 11.5kx-400kx, Mh 520kx-1.5Mx.
"""

mcp = FastMCP("TEM Alignment Twin", instructions=INSTRUCTIONS)

_lock = threading.RLock()
_client = {"m": None}


# ----------------------------------------------------------------------------- AutoScript connection
@contextlib.contextmanager
def _quiet():
    """The AutoScript client prints to stdout, which would corrupt the stdio MCP channel: send it to stderr."""
    with contextlib.redirect_stdout(sys.stderr):
        yield


def _scope():
    """Connected AutoScript client (reconnects if the server went away)."""
    from autoscript_tem_microscope_client import TemMicroscopeClient
    m = _client["m"]
    if m is not None:
        try:
            with _quiet():
                m.optics.projector_mode
            return m
        except Exception:
            _client["m"] = None
    m = TemMicroscopeClient()
    try:
        with _quiet():
            m.connect(CONFIG["host"], CONFIG["port"])
    except Exception as ex:
        if not _start_twin():
            raise RuntimeError("Cannot reach AutoScript at %s:%d. Start the twin first: python -m tem_twin3 "
                               "(%s)" % (CONFIG["host"], CONFIG["port"], ex))
        with _quiet():
            m.connect(CONFIG["host"], CONFIG["port"])
    _client["m"] = m
    return m


def _start_twin():
    """Launch the twin (AutoScript server + page) when nothing listens on localhost and wait until it answers."""
    import subprocess
    from autoscript_tem_microscope_client import TemMicroscopeClient
    if CONFIG["start_twin"] == "no" or CONFIG["host"] not in ("localhost", "127.0.0.1"):
        return False
    if _twin_proc["p"] is None or _twin_proc["p"].poll() is not None:
        args = [sys.executable, "-m", "tem_twin3", "--port", str(CONFIG["port"])]
        if CONFIG["start_twin"] == "headless":
            args.append("--headless")
        _twin_proc["p"] = subprocess.Popen(args, stdout=sys.stderr, stderr=sys.stderr, stdin=subprocess.DEVNULL)
        import atexit
        atexit.register(lambda p=_twin_proc["p"]: p.poll() is None and p.terminate())   # the twin we started ends with us
    t_end = time.time() + 40
    while time.time() < t_end:                       # ready when the page is connected and the beam is on
        time.sleep(1)
        try:
            m = TemMicroscopeClient()
            with _quiet():
                m.connect(CONFIG["host"], CONFIG["port"])
                ok = float(m.source.acceleration_voltage.value) > 0
                m.disconnect()
            if ok:
                return True
        except Exception:
            pass
    raise RuntimeError("Started the twin but it did not become ready within 40 s (is a browser available? "
                       "try --start-twin headless)")


def _writable():
    if CONFIG["read_only"]:
        raise RuntimeError("This MCP server runs read-only (--read-only); the column cannot be changed.")


def _is_twin(m):
    try:
        m.service.autoscript.server.configuration.get_value("twin.metrics")
        return True
    except Exception:
        return False


def _r(v, n=3):
    return None if v is None else round(float(v), n)


def _mag_info(v):
    return {"label": v.label, "nominal": float(v.nominal), "range": v.magnification_sub_mode, "objective_lens_mode": v.objective_lens_mode}


def _cl_info(v):
    return {"label": v.label, "camera_length_mm": _r(float(v.nominal) * 1e3, 1)}


def _in_diffraction(o):
    """TEM diffraction (projector mode Diffraction): the projector sets a camera length, magnification does not apply."""
    try:
        return "diff" in str(o.projector_mode).lower()
    except Exception:                                # noqa: BLE001
        return False


_DIFF_NOTE = ("diffraction mode: the projector sets a camera length; magnification does not apply here (it returns "
              "when you switch back to Imaging). Calibrations are reciprocal space (1/nm, mrad).")


_AP_ATTR = {"C2": "C2", "Objective": "objective", "SA": "SA"}     # AutoScript attribute names


def _camera():
    from autoscript_tem_microscope_client.enumerations import CameraType
    return CameraType.BM_CETA


# ----------------------------------------------------------------------------- read-only tools
@mcp.tool(annotations={"readOnlyHint": True})
def microscope_status() -> dict:
    """Current state of the column: high tension, beam, mode, magnification, intensity, focus, stage,
    apertures, deflectors, stigmators and screen current."""
    with _lock, _quiet():
        m = _scope()
        o = m.optics
        d, s = o.deflectors, o.stigmators
        p = m.specimen.stage.position
        ap = o.aperture_mechanisms
        aps = {}
        for name in ("C2", "Objective", "SA"):
            try:
                a = getattr(ap, _AP_ATTR[name])
                aps[name] = {"state": str(a.insertion_state),
                             "position_um": [_r(a.position.x * 1e6), _r(a.position.y * 1e6)]}
            except Exception as ex:
                aps[name] = {"error": str(ex)}
        try:
            current_nA = _r(m.detectors.screen.measure_current() * 1e9, 3)
        except Exception:
            current_nA = None
        def xy(read, scale=1.0, n=4):
            # The calibrated Talos twin, like the real one, refuses some reads in some modes (the diffraction
            # stigmator outside diffraction): report those as null instead of failing the whole status.
            try:
                v = read()
                return [_r(v.x * scale, n), _r(v.y * scale, n)]
            except Exception:
                return None
        try:
            beam_d_um = _r(o.beam_diameter * 1e6, 3)
        except Exception:
            beam_d_um = None
        return {
            "target": "%s:%d (%s)" % (CONFIG["host"], CONFIG["port"], "twin" if _is_twin(m) else "microscope"),
            "high_tension_kV": _r(m.source.acceleration_voltage.value / 1e3, 1),
            "beam_blanked": bool(o.is_beam_blanked),
            "column_valves": str(m.vacuum.column_valves.state),
            "projector_mode": str(o.projector_mode),
            **({"camera_length": _cl_info(o.camera_length.value), "note": _DIFF_NOTE} if _in_diffraction(o)
               else {"magnification": _mag_info(o.magnification.value)}),
            "spot_size": int(o.spot_size_index),
            "intensity": _r(o.intensity),
            "defocus_nm": _r(o.defocus * 1e9, 1),
            "focus": _r(o.focus, 4),
            "stage": {"x_um": _r(p.x * 1e6), "y_um": _r(p.y * 1e6), "z_um": _r(p.z * 1e6),
                      "alpha_deg": _r(math.degrees(p.a or 0.0), 2)},
            "apertures": aps,
            "beam_shift_nm": xy(lambda: d.beam_shift, 1e9, 1),
            "beam_tilt_mrad": xy(lambda: d.beam_tilt, 1e3, 3),
            "gun_tilt": xy(lambda: d.gun_tilt),
            "gun_shift": xy(lambda: d.gun_shift),
            "illuminated_diameter_um": beam_d_um,
            "image_shift_nm": xy(lambda: d.image_shift, 1e9, 1),
            "condenser_stigmator": xy(lambda: s.condenser_stigmator),
            "objective_stigmator": xy(lambda: s.objective_stigmator),
            "diffraction_stigmator": xy(lambda: s.diffraction_stigmator),
            "screen_current_nA": current_nA,
            "read_only": CONFIG["read_only"],
        }


@mcp.tool(annotations={"readOnlyHint": True})
def list_magnifications(range: Annotated[Optional[Literal["LM", "Mi", "SA", "Mh"]], Field(description="only this range")] = None) -> list | dict:
    """Available magnification steps, in order: LM (objective lens nearly off), Mi, SA, Mh (Talos ranges). In
    diffraction mode: the available camera lengths instead."""
    with _lock, _quiet():
        o = _scope().optics
        if _in_diffraction(o):
            return {"projector_mode": "Diffraction", "note": _DIFF_NOTE, "camera_length": _cl_info(o.camera_length.value),
                    "camera_lengths": [_cl_info(v) for v in o.camera_length.available_values]}
        vals = o.magnification.available_values
        return [_mag_info(v) for v in vals if range is None or v.magnification_sub_mode == range]


def _to_png(a, lo_pct=0.5, hi_pct=99.5):
    import cv2
    lo, hi = np.percentile(a, [lo_pct, hi_pct])
    u8 = np.clip((a - lo) / max(hi - lo, 1e-9) * 255, 0, 255).astype(np.uint8)
    ok, buf = cv2.imencode(".png", u8)
    return buf.tobytes()


def _spectrum_png(counts, kev_per_ch, marks):
    """EDS spectrum as a PNG plot (0-12 keV), identified lines labelled."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import io
    e = np.arange(counts.size) * kev_per_ch
    k = e <= 12
    fig, ax = plt.subplots(figsize=(8, 3.6), dpi=100)
    ax.fill_between(e[k], counts[k], step="mid", color="#3a6ea5", alpha=0.85, lw=0)
    top = counts[k][int(0.2 / kev_per_ch):].max() if k.sum() > 20 else counts.max()
    ax.set_ylim(0, max(top, 1) * 1.25)
    for el, en in marks.items():
        ax.axvline(en, color="#c0392b", lw=0.8, ls="--")
        ax.text(en, ax.get_ylim()[1] * 0.97, el, rotation=90, va="top", ha="right", fontsize=9, color="#c0392b")
    ax.set_xlim(0, 12)
    ax.set_xlabel("Energy (keV)")
    ax.set_ylabel("Counts")
    ax.set_title("EDS spectrum (Super-X)", fontsize=10)
    fig.tight_layout()
    buf = io.BytesIO()
    fig.savefig(buf, format="png")
    plt.close(fig)
    return buf.getvalue()


def _fft_png(a):
    n = a.shape[0]
    w = np.hanning(n)
    f = np.fft.fftshift(np.abs(np.fft.fft2((a - a.mean()) * np.outer(w, w))) ** 2)
    f = np.log(f + 1e-12)
    f[n // 2, n // 2] = f[n // 2, n // 2 + 1]
    import cv2
    f = cv2.GaussianBlur(f, (3, 3), 0)
    return _to_png(f, 3, 99.8)


@mcp.tool(annotations={"readOnlyHint": True})
def acquire_image(
    size: Annotated[Literal[256, 512, 1024, 2048], Field(description="image size in pixels (binning = readout area / size)")] = 512,
    exposure_s: Annotated[float, Field(ge=0.001, le=10)] = 0.5,
    readout_area: Annotated[Literal["Full", "Half", "Quarter"], Field(description="centred part of the 4096² Ceta sensor")] = "Full",
    frames_summed: Annotated[Literal[1, 4, 18], Field(description="frame_combining: 1 low dose, 4 medium, 18 high dose (avoids saturation)")] = 1,
    fft: Annotated[bool, Field(description="also return the power spectrum (log scale)")] = False,
    save_tiff: Annotated[Optional[str], Field(description="optional path on the server computer to save the TIFF (raw counts)")] = None,
) -> list:
    """Acquire a BM-Ceta camera image (acquire_camera_image_advanced) and return it as a picture with its metadata
    (pixel size, binning, readout area, magnification, defocus, intensity statistics). Use this to look at the
    specimen or the beam."""
    with _lock, _quiet():
        m = _scope()
        from autoscript_tem_microscope_client.structures import CameraAcquisitionSettings
        img = m.acquisition.acquire_camera_image_advanced(CameraAcquisitionSettings(
            _camera(), size, exposure_s, fixed_readout_area=readout_area, frame_combining=frames_summed))
        a = img.data.astype(np.float64)
        px = img.metadata.binary_result.pixel_size.x
        if save_tiff:
            img.save(save_tiff)
        from tem_twin3 import camera as ceta
        cal = ceta.pixel_info(img)
        diffraction = cal["projector_mode"] == "Diffraction"
        if not diffraction:
            cal["magnification"] = m.optics.magnification.value.label
            cal["defocus_nm"] = _r(m.optics.defocus * 1e9, 1)
        else:
            cal["note"] = ("diffraction pattern: the calibration is reciprocal space (1/nm, mrad) at this camera length; "
                           "magnification does not apply. Whether it is SAED or nano-beam depends on the illumination "
                           "(parallel beam with an SA aperture vs. a small converged probe), see get_state")
        info = {
            "size_px": int(a.shape[0]), **cal, "exposure_s": exposure_s,
            "counts": {"mean": _r(a.mean(), 1), "std": _r(a.std(), 1), "min": int(a.min()), "max": int(a.max())},
            "readout_area": readout_area, "frames_summed": frames_summed, "dtype": str(img.data.dtype),
            "saturated_fraction": _r((a >= np.iinfo(img.data.dtype).max).mean(), 4),
        }
        if fft and not diffraction:
            info["fft_nyquist_per_nm"] = _r(1 / (2 * px * 1e9), 3)
        if save_tiff:
            info["saved"] = os.path.abspath(save_tiff)
    out = [json.dumps(info), Image(data=_to_png(a), format="png")]
    if fft:
        out.append(Image(data=_fft_png(a), format="png"))
    return out


@mcp.tool
def stem_mode(
    stem: Annotated[bool, Field(description="true: STEM (nanoprobe, scanned probe); false: TEM")] = True,
    scan_field_nm: Annotated[Optional[float], Field(ge=1, le=2e5, description="scan field of view in nm")] = None,
    camera_length_mm: Annotated[Optional[float], Field(description="camera length (sets every detector's collection angles): 27..1050 mm")] = None,
    scan_rotation_deg: Annotated[Optional[float], Field(ge=-180, le=180)] = None,
) -> dict:
    """Switch between TEM and STEM and set the scan field, camera length and scan rotation. Returns the probe
    (convergence semi-angle from the C2 aperture, FWHM, current) and the detectors with their collection angles."""
    with _lock, _quiet():
        from autoscript_tem_microscope_client.enumerations import OpticalMode
        m = _scope()
        o = m.optics
        o.optical_mode = OpticalMode.STEM if stem else OpticalMode.TEM
        if not stem:
            return {"optical_mode": str(o.optical_mode)}
        if scan_field_nm:
            o.scan_field_of_view = scan_field_nm * 1e-9
        if camera_length_mm:
            cl = o.camera_length
            cl.value = min(cl.available_values, key=lambda v: abs(v.nominal - camera_length_mm * 1e-3))
        if scan_rotation_deg is not None:
            o.scan_rotation = math.radians(scan_rotation_deg)
        dets = []
        for name in m.detectors.scanning_detectors:
            d = m.detectors.get_scanning_detector(name)
            lim = d.collection_angle_limits
            dets.append({"name": name, "inserted": str(d.insertion_state) == "Inserted", "segments": [x.name for x in d.get_segments()],
                         "collection_mrad": [_r(lim.min * 1e3, 1), _r(lim.max * 1e3, 1)], "gain_dB": _r(d.gain, 1), "offset_pct": _r(d.offset, 1)})
        out = {"optical_mode": str(o.optical_mode), "scan_field_nm": _r(o.scan_field_of_view * 1e9, 2),
               "magnification": o.magnification.value.label, "camera_length": o.camera_length.value.label,
               "scan_rotation_deg": _r(math.degrees(o.scan_rotation), 2), "convergence_mrad": _r(o.convergence_angle * 1e3, 2)}
        try:
            out["probe_fwhm_nm"] = _r(o.beam_diameter * 1e9, 4)
        except Exception:                       # two-condenser server (the Talos, and the app's twin): no BeamDiameter
            pass
        out["detectors"] = dets
        return out


@mcp.tool
def stem_detector(
    detector: Literal["HAADF", "BF", "DF2", "DF4", "BF-S", "DF-S"],
    inserted: Optional[bool] = None,
    gain_dB: Annotated[Optional[float], Field(ge=0, le=80)] = None,
    offset_pct: Annotated[Optional[float], Field(ge=-100, le=100)] = None,
    auto_contrast: Annotated[bool, Field(description="set gain/offset from a test scan so the signal fills the 16-bit range")] = False,
) -> dict:
    """Insert/retract a scanning detector and set its gain and offset (BF/DF2/DF4/Panther sit below the fluorescent
    screen; HAADF above it)."""
    with _lock, _quiet():
        from tem_twin3 import stem as stm
        m = _scope()
        d = m.detectors.get_scanning_detector(detector)
        if inserted is not None:
            (d.insert if inserted else d.retract)()
        if gain_dB is not None:
            d.gain = gain_dB
        if offset_pct is not None:
            d.offset = offset_pct
        if auto_contrast:
            for _ in range(6):
                im = m.acquisition.acquire_stem_image(detector, 256, 2e-6).data
                if (im >= 65535).mean() > 0.3:
                    d.gain = max(0.0, d.gain - 20)
                    continue
                pA = stm.to_current_pA(im, d.gain, d.offset)
                lo, hi = np.percentile(pA, [0.1, 99.9])
                if hi <= lo:
                    d.gain = min(80.0, d.gain + 20)
                    continue
                d.gain, d.offset = stm.auto_gain_offset(lo, hi)
                break
        lim = d.collection_angle_limits
        return {"detector": detector, "position": str(d.insertion_state), "gain_dB": _r(d.gain, 2), "offset_pct": _r(d.offset, 2),
                "collection_mrad": [_r(lim.min * 1e3, 1), _r(lim.max * 1e3, 1)]}


@mcp.tool(annotations={"readOnlyHint": True}, timeout=600)
def acquire_stem(
    detectors: Annotated[list[Literal["HAADF", "BF", "DF2", "DF4", "BF-S", "DF-S"]], Field(description="detectors scanned simultaneously")] = ["HAADF"],
    size: Annotated[Literal[256, 512, 1024, 2048], Field(description="scan size in pixels")] = 512,
    dwell_us: Annotated[float, Field(ge=0.05, le=1000, description="dwell time per pixel in µs")] = 4.0,
    dpc: Annotated[bool, Field(description="also acquire the four DF4 segments and return the iDPC image")] = False,
    dpc_rotation_deg: float = 0.0,
) -> list:
    """Acquire STEM images (acquire_stem_images) and return each as a picture with its metadata (pixel size,
    collection angles, dwell, probe current, counts). With dpc=true: DF4 segments -> integrated DPC (phase) image."""
    with _lock, _quiet():
        from tem_twin3 import stem as stm
        m = _scope()
        imgs = m.acquisition.acquire_stem_images(list(detectors), int(size), dwell_us * 1e-6)
        out, info = [], []
        for img in imgs:
            md = img.metadata
            lim = md.scanning_detectors[0].collection_angle_range
            a = img.data.astype(np.float64)
            info.append({"detector": md.binary_result.detector, "pixel_size_nm": _r(md.binary_result.pixel_size.x * 1e9, 4),
                         "collection_mrad": [_r(lim.min * 1e3, 1), _r(lim.max * 1e3, 1)], "mean": _r(a.mean(), 1), "std": _r(a.std(), 1),
                         "saturated_fraction": _r(((a >= 65535) | (a <= 0)).mean(), 4)})
            out.append(Image(data=_to_png(a), format="png"))
        if dpc:
            df4 = m.detectors.get_scanning_detector("DF4")
            df4.insert()
            segs = df4.get_segments()
            si = m.acquisition.acquire_stem_segment_images(segs, int(size), dwell_us * 1e-6)
            cur = [stm.to_current_pA(i.data, s.gain, s.offset) for i, s in zip(si, segs)]
            vx, vy = stm.dpc(cur, dpc_rotation_deg)
            out.append(Image(data=_to_png(stm.idpc(vx, vy)), format="png"))
            info.append({"detector": "iDPC (DF4 segments A-D)", "dpc_rotation_deg": dpc_rotation_deg})
        md = imgs[0].metadata
        head = {"scan": "%d px, %g us dwell, frame %.2f s" % (size, dwell_us, md.scan_settings.frame_time),
                "field_nm": _r(md.optics.scan_field_of_view.x * 1e9, 2), "camera_length_mm": _r(md.optics.camera_length * 1e3, 0),
                "convergence_mrad": _r(md.optics.beam_convergence * 1e3, 2), "probe_current_pA": _r(md.optics.beam_current * 1e12, 3),
                "images": info}
    return [json.dumps(head)] + out


@mcp.tool(annotations={"readOnlyHint": True}, timeout=300)
def eds_spectrum(
    live_time_s: Annotated[float, Field(ge=0.1, le=600)] = 10.0,
    beam_x: Annotated[Optional[float], Field(ge=0, le=1, description="park the probe at this fraction of the scan field (STEM)")] = None,
    beam_y: Annotated[Optional[float], Field(ge=0, le=1)] = None,
) -> list:
    """Super-X EDS spectrum (acquire_spectrum): at the parked probe (beam_x/beam_y) or from the scanned field. Returns
    the identified lines with net counts (lines sharing one peak are counted once), count rate and dead time, and a
    plot of the spectrum."""
    with _lock, _quiet():
        from autoscript_tem_microscope_client.enumerations import EdsDetectorType, ExposureTimeType
        from autoscript_tem_microscope_client.structures import EdsAcquisitionSettings, Point
        m = _scope()
        if beam_x is not None and beam_y is not None:
            m.optics.paused_scan_beam_position = Point(beam_x, beam_y)
        sp = m.analysis.eds.acquire_spectrum(EdsAcquisitionSettings(eds_detector=EdsDetectorType.SUPER_X, dispersion=10.0, shaping_time=1e-6,
                                                                    exposure_time=live_time_s, exposure_time_type=ExposureTimeType.LIVE_TIME))
        d = sp.data.astype(np.float64)
        lines = {"C": 0.277, "O": 0.525, "Si": 1.740, "Cu": 8.048, "Au M": 2.123, "Au L": 9.713, "Ag": 2.984, "Pt": 2.048,
                 "Fe": 6.404, "Ni": 7.478, "Ti": 4.511, "Al": 1.487, "Mg": 1.254, "Ce": 4.840, "Zr": 2.042, "Mo": 2.293}
        cand = {}
        for el, e in lines.items():
            b = int(e * 100)
            peak = d[b - 8:b + 9].sum()
            bg = 0.5 * (d[b - 24:b - 8].mean() + d[b + 9:b + 25].mean()) * 17
            if peak - bg > 5 * math.sqrt(max(bg, 1)):
                cand[el] = int(peak - bg)
        # Lines closer than the window (Pt M, Zr L, Au M near 2.1 keV) count the same peak: keep the strongest.
        found, overlaps = {}, {}
        for el in sorted(cand, key=cand.get, reverse=True):
            near = next((k for k in found if abs(lines[k] - lines[el]) < 0.17), None)
            if near:
                overlaps[el] = near
            else:
                found[el] = cand[el]
        a = sp.metadata.analytical_detectors[0]
        out = {"lines_net_counts": found}
        if overlaps:
            out["overlapping_lines_not_counted"] = {k: f"same peak as {v}" for k, v in overlaps.items()}
        res = {**out, "total_counts": int(d.sum()), "input_count_rate_cps": _r(a.input_count_rate, 1),
               "live_time_s": _r(a.live_time, 2), "real_time_s": _r(a.real_time, 2)}
        png = _spectrum_png(d, 0.01, {k: lines[k] for k in found})
    return [json.dumps(res), Image(data=png, format="png")]


@mcp.tool(annotations={"readOnlyHint": True})
def measure_beam() -> dict:
    """Measure the illumination from one camera frame at the current settings: lit-area centroid (in field
    half-widths, x right, y up; 0,0 = centre), radius, ellipticity, and the screen current."""
    with _lock, _quiet():
        m = _scope()
        img = m.acquisition.acquire_camera_image(_camera(), 512, 0.02)
        a = img.data.astype(np.float64)
        try:
            cur = m.detectors.screen.measure_current() * 1e9
        except Exception:
            cur = None
    peak = np.percentile(a, 99.95)
    ys, xs = np.nonzero(a > 0.25 * peak)
    if peak <= 20 or len(xs) < 4:
        return {"beam_visible": False, "screen_current_nA": _r(cur), "hint": "no beam on the camera: spread the beam, "
                "check beam/valves, or recentre with beam shift"}
    n = a.shape[0]
    u, v = (xs + 0.5) / (n / 2) - 1, 1 - (ys + 0.5) / (n / 2)
    c = np.array([u.mean(), v.mean()])
    l1, l2 = sorted(np.linalg.eigvalsh(np.cov(np.vstack([u - c[0], v - c[1]]))), reverse=True)
    touches = bool(xs.min() == 0 or ys.min() == 0 or xs.max() == n - 1 or ys.max() == n - 1)
    return {"beam_visible": True, "centroid": [_r(c[0]), _r(c[1])], "radius": _r(2 * math.sqrt(max((l1 + l2) / 2, 0))),
            "ellipticity": _r(1 - math.sqrt(max(l2, 1e-12) / max(l1, 1e-12))), "fills_field": touches,
            "screen_current_nA": _r(cur)}


# ----------------------------------------------------------------------------- tools that change the column
@mcp.tool
def set_magnification(
    nominal: Annotated[Optional[float], Field(description="target magnification, e.g. 20000 or 250000; nearest step is used")] = None,
    steps: Annotated[Optional[int], Field(description="relative change in knob clicks, e.g. +1 or -3")] = None,
    camera_length_mm: Annotated[Optional[float], Field(description="diffraction mode only: camera length in mm; nearest available length is used")] = None,
) -> dict:
    """Set the magnification to the nearest available step, or step up/down by a number of clicks. In diffraction
    mode the same knob sets the camera length: use camera_length_mm or steps (nominal is refused there)."""
    _writable()
    with _lock, _quiet():
        o = _scope().optics
        if _in_diffraction(o):
            cl = o.camera_length
            if camera_length_mm is not None:
                cl.value = min(cl.available_values, key=lambda v: abs(math.log(v.nominal / max(camera_length_mm * 1e-3, 1e-6))))
            elif steps is not None:
                cl.increase(int(steps))
            else:
                raise ValueError("In diffraction mode the magnification does not apply: give camera_length_mm (see "
                                 "list_magnifications for the camera lengths) or steps, or switch to Imaging with "
                                 "set_optics(projector_mode='Imaging') first.")
            return {"projector_mode": "Diffraction", "camera_length": _cl_info(cl.value)}
        if camera_length_mm is not None and nominal is None and steps is None:
            raise ValueError("camera_length_mm applies in diffraction mode only; switch with set_optics(projector_mode='Diffraction').")
        if steps is not None:
            o.magnification.increase(int(steps))
        elif nominal is not None:
            vals = list(o.magnification.available_values)
            o.magnification.value = min(vals, key=lambda v: abs(math.log(v.nominal / max(nominal, 1))))
        else:
            raise ValueError("give nominal or steps")
        return _mag_info(o.magnification.value)


@mcp.tool
def set_optics(
    intensity: Annotated[Optional[float], Field(ge=0, le=1, description="C2 intensity, 0.45 = crossover on the twin")] = None,
    spot_size: Annotated[Optional[int], Field(ge=1, le=11)] = None,
    defocus_nm: Annotated[Optional[float], Field(description="absolute defocus in nm, negative = underfocus")] = None,
    change_defocus_nm: Annotated[Optional[float], Field(description="relative focus change in nm")] = None,
    eucentric_focus: Annotated[bool, Field(description="set the objective to eucentric focus (focus = 0)")] = False,
    reset_defocus: Annotated[bool, Field(description="define the current focus as defocus 0")] = False,
    projector_mode: Optional[Literal["Imaging", "Diffraction"]] = None,
) -> dict:
    """Change illumination and imaging settings. Only the given parameters change."""
    _writable()
    with _lock, _quiet():
        o = _scope().optics
        if spot_size is not None:
            o.spot_size_index = int(spot_size)
        if intensity is not None:
            o.intensity = float(intensity)
        if eucentric_focus:
            o.focus = 0.0
        if defocus_nm is not None:
            o.defocus = defocus_nm * 1e-9
        if change_defocus_nm is not None:
            o.defocus = o.defocus + change_defocus_nm * 1e-9
        if reset_defocus:
            o.reset_defocus()
        if projector_mode is not None:
            o.projector_mode = projector_mode
        out = {"intensity": _r(o.intensity), "spot_size": int(o.spot_size_index), "defocus_nm": _r(o.defocus * 1e9, 1),
               "projector_mode": str(o.projector_mode)}
        if _in_diffraction(o):
            out["camera_length"] = _cl_info(o.camera_length.value)
        else:
            out["magnification"] = o.magnification.value.label
        return out


@mcp.tool
def move_stage(
    x_um: Optional[float] = None, y_um: Optional[float] = None, z_um: Optional[float] = None,
    alpha_deg: Optional[float] = None,
    relative: Annotated[bool, Field(description="true: move by these amounts; false: move to these positions")] = True,
) -> dict:
    """Move the specimen stage (x, y, z in µm, alpha tilt in degrees)."""
    _writable()
    from autoscript_tem_microscope_client.structures import StagePosition
    with _lock, _quiet():
        st = _scope().specimen.stage
        kw = {}
        if x_um is not None: kw["x"] = x_um * 1e-6
        if y_um is not None: kw["y"] = y_um * 1e-6
        if z_um is not None: kw["z"] = z_um * 1e-6
        if alpha_deg is not None: kw["a"] = math.radians(alpha_deg)
        if kw:
            (st.relative_move if relative else st.absolute_move)(StagePosition(**kw))
        p = st.position
        return {"x_um": _r(p.x * 1e6), "y_um": _r(p.y * 1e6), "z_um": _r(p.z * 1e6), "alpha_deg": _r(math.degrees(p.a or 0), 2)}


_DEFLECTORS = {"beam_shift": 1e-9, "image_shift": 1e-9, "beam_tilt": 1e-3, "gun_tilt": 1.0, "gun_shift": 1.0}


@mcp.tool
def set_deflector(
    name: Literal["beam_shift", "beam_tilt", "gun_tilt", "gun_shift", "image_shift"],
    x: float, y: float,
    relative: bool = True,
) -> dict:
    """Change a deflector. Units: beam_shift and image_shift in nm, beam_tilt in mrad, gun_tilt and gun_shift logical
    (-1..1)."""
    _writable()
    from autoscript_tem_microscope_client.structures import Point
    k = _DEFLECTORS[name]
    with _lock, _quiet():
        d = _scope().optics.deflectors
        p = getattr(d, name)
        nx, ny = (p.x + x * k, p.y + y * k) if relative else (x * k, y * k)
        setattr(d, name, Point(nx, ny))
        p = getattr(d, name)
        return {"name": name, "x": _r(p.x / k, 4), "y": _r(p.y / k, 4)}


@mcp.tool
def set_stigmator(name: Literal["condenser", "objective", "diffraction"], x: float, y: float, relative: bool = True) -> dict:
    """Change a stigmator (logical units -1..1; on the twin 0.01 of the objective stigmator = 1 nm astigmatism).
    In LM the roles swap (Talos): the diffraction stigmator corrects the image, the objective stigmator the pattern."""
    _writable()
    from autoscript_tem_microscope_client.structures import Point
    attr = name + "_stigmator"
    with _lock, _quiet():
        s = _scope().optics.stigmators
        p = getattr(s, attr)
        setattr(s, attr, Point(p.x + x, p.y + y) if relative else Point(x, y))
        p = getattr(s, attr)
        return {"name": name, "x": _r(p.x, 4), "y": _r(p.y, 4)}


@mcp.tool
def aperture(
    name: Literal["C2", "Objective", "SA"],
    action: Literal["insert", "retract", "move"],
    dx_um: float = 0.0, dy_um: float = 0.0,
) -> dict:
    """Insert, retract or move (by dx, dy in µm) the condenser (C2), objective or selected-area (SA) aperture.
    HM: objective aperture forms contrast, SA aperture selects the area for diffraction. LM: the roles swap."""
    _writable()
    from autoscript_tem_microscope_client.structures import Point
    with _lock, _quiet():
        a = getattr(_scope().optics.aperture_mechanisms, _AP_ATTR[name])
        if action == "insert":
            a.insert()
        elif action == "retract":
            a.retract()
        else:
            p = a.position
            a.position = Point(p.x + dx_um * 1e-6, p.y + dy_um * 1e-6)
        p = a.position
        return {"name": name, "state": str(a.insertion_state), "position_um": [_r(p.x * 1e6), _r(p.y * 1e6)]}


@mcp.tool
def beam_control(
    beam_on: Annotated[Optional[bool], Field(description="unblank (true) or blank (false) the beam")] = None,
    column_valves_open: Optional[bool] = None,
) -> dict:
    """Blank/unblank the beam and open/close the column valves."""
    _writable()
    with _lock, _quiet():
        m = _scope()
        if column_valves_open is not None:
            (m.vacuum.column_valves.open if column_valves_open else m.vacuum.column_valves.close)()
        if beam_on is not None:
            (m.optics.unblank if beam_on else m.optics.blank)()
        return {"beam_blanked": bool(m.optics.is_beam_blanked), "column_valves": str(m.vacuum.column_valves.state)}


@mcp.tool
def specimen_holder(inserted: Annotated[bool, Field(description="true: insert the specimen holder, false: remove it")] = True) -> dict:
    """Insert or remove the specimen holder (on the twin: the specimen chosen in the Specimen tab; call microscope_status or ask the user what is loaded).
    Uses AutoScript's simulator call; a real microscope's holder is loaded by hand."""
    _writable()
    with _lock, _quiet():
        m = _scope()
        m.service.simulator.set_specimen_holder("SingleTilt" if inserted else "None")
        return {"holder": "inserted" if inserted else "removed"}


@mcp.tool(timeout=300)
def run_auto_function(
    name: Literal["beam_tilt_autofocus"] = "beam_tilt_autofocus",
    target_defocus_nm: Annotated[Optional[float], Field(description="focus to this defocus (nm, negative = underfocus)")] = None,
) -> dict:
    """Run the AutoScript beam-tilt autofocus (the only auto function here; there is no auto alignment).
    Needs imaging mode and a specimen in view."""
    _writable()
    from autoscript_tem_microscope_client.structures import RunBeamTiltAutoFocusSettings
    from . import autoscript_compat as compat
    with _lock, _quiet():
        m = _scope()
        kw = {"camera_detector": _camera()}
        if target_defocus_nm is not None:
            kw["iterate_to_defocus"] = target_defocus_nm * 1e-9
        r = m.auto_functions.run_beam_tilt_auto_focus(RunBeamTiltAutoFocusSettings(**kw))
        out = {"function": name, "ran": "autoscript", "defocus_nm": _r(compat.get_defocus(m) * 1e9, 1),
               "stage_z_um": _r(m.specimen.stage.position.z * 1e6)}
        for k in ("quality", "message", "astigmatism", "is_reliable", "defocus"):
            if hasattr(r, k):
                v = getattr(r, k)
                out["result_" + k] = _r(v * 1e9, 2) if k in ("astigmatism", "defocus") and isinstance(v, float) else (
                    v if isinstance(v, (bool, int, float, str)) or v is None else str(v))
        return out


# ----------------------------------------------------------------------------- twin only
@mcp.tool(annotations={"readOnlyHint": True})
def twin_ground_truth() -> dict:
    """Twin only: the hidden misalignments (what an alignment should drive to zero). Use to check results,
    not to align - a real microscope has no such readout."""
    with _lock, _quiet():
        m = _scope()
        try:
            return json.loads(m.service.autoscript.server.configuration.get_value("twin.metrics"))
        except Exception:
            raise RuntimeError("Not available: the connected server is not the TEM Alignment Twin.")


@mcp.tool
def twin_randomize(seed: Optional[int] = None) -> dict:
    """Twin only: draw a new, randomly misaligned column (optionally reproducible with a seed)."""
    _writable()
    with _lock, _quiet():
        m = _scope()
        if not _is_twin(m):
            raise RuntimeError("Not available: the connected server is not the TEM Alignment Twin.")
        s = seed if seed is not None else int(time.time()) % 1000000
        m.service.autoscript.server.configuration.get_value("twin.randomize=%d" % s)
        return {"seed": s, "ground_truth": json.loads(m.service.autoscript.server.configuration.get_value("twin.metrics"))}


@mcp.tool
def free_lens_control(
    request: Annotated[dict, Field(description='JSON for twin.column: {} status; {"start": {"level": "L1"|"L2"|"L3", '
                                              '"seed": 3}}; {"lens": {name: excitation}, "deflector": {name: [x, y]}, '
                                              '"specimen": true, "ht_offset": volts}; {"call": "elements"|"nominal"|'
                                              '"state"|"acquire"|"hidden_parameters"|"truth"|"reset", "args": {...}}; '
                                              '{"stop": true}')] = None,
):                                                   # a dict, or [info, picture] for an acquisition
    """Twin only: free lens control of a column whose as-built geometry is hidden (challenge 2.4). Lens excitations
    are relative to the nominal design (1.0 focuses it), deflectors in units of 0.1 mT. While it is on, BM-Ceta
    images (acquire_image) come from this column; {"call": "acquire"} returns the image as a picture (it goes to the
    Data panel) and as an .npy path with the raw counts. One call per step: start, set lenses, {"call": "acquire"},
    then {"stop": true} (the twin stays locked until stop)."""
    if request and any(k in request for k in ("start", "lens", "deflector", "specimen", "ht_offset", "stop")) or \
            (request or {}).get("call") in ("acquire", "reset"):
        _writable()
    with _lock, _quiet():
        m = _scope()
        if not _is_twin(m):
            raise RuntimeError("Not available: the connected server is not the TEM Alignment Twin.")
        acquire = (request or {}).get("call") == "acquire"
        if acquire:                                  # the image itself too, for the picture
            request = dict(request, inline=True)
        key = "twin.column" + ("=" + json.dumps(request) if request else "")
        out = json.loads(m.service.autoscript.server.configuration.get_value(key))
    if not acquire or "image_b64" not in out:
        return out
    a = np.frombuffer(zlib.decompress(base64.b64decode(out.pop("image_b64"))), "<u4").reshape(out["shape"]).astype(np.float64)
    out.update(free_lens_control=True, size_px=int(a.shape[0]), camera_pixel_size_um=_r(out.get("pixel_size_m", 0) * 1e6, 4),
               counts={"mean": _r(a.mean(), 1), "std": _r(a.std(), 1), "min": int(a.min()), "max": int(a.max())})
    return [json.dumps(out), Image(data=_to_png(a), format="png")]


# ----------------------------------------------------------------------------- workbench functions (plugins)
from .workbench import mcp_tools  # noqa: E402

_wb = {"registry": None}


def _registry():
    from .workbench.registry import Registry
    if _wb["registry"] is None:
        _wb["registry"] = Registry()
    return _wb["registry"].load()                    # re-read: edits in the workbench apply immediately


@mcp.tool(annotations={"readOnlyHint": True})
def list_workbench_functions(category: Annotated[Optional[str], Field(description="only this category")] = None) -> list:
    """List the TEM Workbench functions (built-in scripts and the user's plugins: analysis, machine learning,
    samples, alignments ...): id, category, name, description and parameters with defaults."""
    out = []
    for c in _registry().tree():
        if category and c["category"].lower() != category.lower():
            continue
        for f in c["functions"]:
            out.append({"id": f["id"], "category": f["category"], "name": f["name"], "description": f["doc"][:400],
                        "twin_only": f["twin_only"],
                        "params": [{k: p[k] for k in ("name", "kind", "default", "unit", "choices", "help") if p.get(k) not in (None, "", [])}
                                   for p in f["params"]]})
    return out


@mcp.tool(timeout=900)
def run_workbench_function(
    id: Annotated[str, Field(description="function id from list_workbench_functions, e.g. 85_analysis.lattice_spacings")],
    params: Annotated[Optional[dict], Field(description="parameter values by name; omitted ones use their defaults")] = None,
):                                                   # a dict, or [JSON, images...]
    """Run one TEM Workbench function on the microscope and return its tables, text, log and image summaries, and
    its images as pictures (they go to the Data panel)."""
    reg = _registry()
    info = reg.functions.get(id)
    if info is None:
        raise ValueError("no workbench function %s; call list_workbench_functions" % id)
    return mcp_tools.as_mcp(mcp_tools.run(reg, info, params, _McpScope(), _lock, _quiet, _writable))


class _McpScope:
    def client(self):
        return _scope()

    def is_twin(self):
        return _is_twin(_scope())


def _run_exposed(fid, params):
    reg = _registry()
    info = reg.functions.get(fid)
    if info is None:
        raise ValueError("The Workbench function %s is gone; list the tools again." % fid)
    return mcp_tools.run(reg, info, params, _McpScope(), _lock, _quiet, _writable)


# Workbench functions ticked "Expose to MCP" (or @function(..., mcp=True)) become their own wb_* tools
mcp.add_middleware(mcp_tools.Exposer(mcp, _registry, _run_exposed).middleware())


# ----------------------------------------------------------------------------- asyncroscopy-style tools
def _add_asyncroscopy_tools():
    from tem_twin3 import asyncroscopy_tools as asyncroscopy
    asyncroscopy.register(mcp, _scope, _lock, _quiet, _writable, _to_png)


if CONFIG["asyncroscopy"]:
    _add_asyncroscopy_tools()


# ----------------------------------------------------------------------------- prompt
@mcp.prompt
def align_and_image(target: str = "HRTEM image of a Au nanoparticle at Scherzer focus") -> str:
    """Guided session: check the column, align it, then acquire the requested image."""
    return ("Use the TEM tools to produce: %s.\n"
            "1. microscope_status; make sure the beam is on, valves open, C2 aperture inserted.\n"
            "2. Align the column by hand (set_deflector, set_stigmator, aperture, move_stage), checking each step with "
            "acquire_image and measure_beam; there is no auto alignment tool.\n"
            "3. Choose magnification and position (amorphous carbon next to particles for HRTEM), focus with "
            "run_auto_function beam_tilt_autofocus (target -66 nm for Scherzer at 200 kV, Cs 1.2 mm).\n"
            "4. acquire_image (with fft=true to verify the Thon rings), and describe what you see." % target)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m tem_twin3.mcp_server", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--autoscript-host", default=CONFIG["host"], help="AutoScript server (default localhost = the twin)")
    ap.add_argument("--autoscript-port", type=int, default=CONFIG["port"])
    ap.add_argument("--read-only", action="store_true", default=CONFIG["read_only"], help="refuse every tool that changes the column")
    ap.add_argument("--cs", type=float, default=CONFIG["cs_m"], help="objective Cs in metres")
    ap.add_argument("--start-twin", choices=["browser", "headless", "no"], default=CONFIG["start_twin"],
                    help="if nothing answers on localhost, launch the twin (default: browser window)")
    ap.add_argument("--asyncroscopy", action="store_true", help="also offer asyncroscopy's 14 AutoScriptMicroscope_* tools")
    ap.add_argument("--transport", choices=["stdio", "http", "sse"], default="stdio")
    ap.add_argument("--http-host", default="127.0.0.1")
    ap.add_argument("--http-port", type=int, default=8000)
    a = ap.parse_args(argv)
    CONFIG.update(host=a.autoscript_host, port=a.autoscript_port, read_only=a.read_only, cs_m=a.cs, start_twin=a.start_twin)
    if a.asyncroscopy and not CONFIG["asyncroscopy"]:
        CONFIG["asyncroscopy"] = True
        _add_asyncroscopy_tools()
    if a.transport == "stdio":
        mcp.run(show_banner=False)
    else:
        mcp.run(transport=a.transport, host=a.http_host, port=a.http_port, show_banner=False)


if __name__ == "__main__":
    main()
