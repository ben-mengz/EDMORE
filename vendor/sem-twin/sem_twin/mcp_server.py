"""
MCP server for the GeminiSEM twin (FastMCP).

It lets an LLM operate the SEM through tools: read the column state, change beam and imaging settings, move the
stage, acquire images (returned as pictures), run the SmartSEM auto functions and the image-based alignment.
Every tool goes through the SmartSEM Remote API, so the same server works against the twin (python -m sem_twin,
EM API on localhost:8300) and, with --microscope on the GeminiSEM PC, against CZ.EMApiCtrl.1.

    python -m sem_twin.mcp_server                      # stdio (Claude Desktop, Claude Code, ...)
    python -m sem_twin.mcp_server --transport http     # streamable HTTP on 127.0.0.1:8001/mcp
    python -m sem_twin.mcp_server --read-only          # only tools that do not change the microscope
    python -m sem_twin.mcp_server --microscope         # the real GeminiSEM (CZ.EMApiCtrl.1 on this PC)

Units at the tool boundary are the ones an operator uses: kV, pA, mm, µm, %, degrees.
"""

import argparse
import base64
import json
import os
import subprocess
import sys
import threading
import time
from typing import Annotated, Literal, Optional

import numpy as np
from fastmcp import FastMCP
from fastmcp.utilities.types import Image
from pydantic import Field

CONFIG = {
    "host": os.environ.get("SEM_TWIN_HOST", "127.0.0.1"),
    "port": int(os.environ.get("SEM_TWIN_PORT", "8300")),
    "read_only": os.environ.get("SEM_MCP_READ_ONLY", "0") == "1",
    "microscope": os.environ.get("SEM_MCP_MICROSCOPE", "0") == "1",
    "start_twin": os.environ.get("SEM_START_TWIN", "yes"),
}
_twin_proc = {"p": None}

INSTRUCTIONS = """\
Tools to operate a ZEISS GeminiSEM 500 field-emission SEM through the SmartSEM Remote API. By default the target is
the GeminiSEM twin, a simulated microscope with hidden misalignments (astigmatism, aperture and stigmator
centring); the same tools act on a real GeminiSEM when the server runs with --microscope, so change the microscope
deliberately and in small steps.

Typical workflow: microscope_status -> acquire_image at low magnification to find the specimen -> set_imaging
(magnification 10-50 kx on a feature) -> align(check_only=true) to see what is out of tolerance -> align to
correct -> set the working magnification -> auto_function("focus") -> acquire_image.

The twin's holder has eight stubs (go_to_stub). Row y = 65 mm: calibration_grid (Si squares, 10 µm pitch),
tin_balls (full tin spheres 7 nm-8 µm on carbon, the resolution standard), gold_on_carbon (5-60 nm Au particles) and paper
(silk paper: a network of cylindrical fibres with about 60 µm of relief; both solid 3-D at any tilt). Row y = 45 mm, fully 3-D (seen correctly under any
stage tilt and rotation): spheres (190 nm silica spheres, some with gold cores), cubes (1-8 µm MgO / Cu2O cubes),
fracture (alumina fracture surface, 1-4 µm grains, ZrO2 particles and inclusions) and pollen (raspberry particles:
0.5-0.9 µm spheres carrying 50 nm spheres, Au/Pd coated). Stage tilt and rotation pivot about the centre of the stub
surface: away from it the field moves and its WD changes when tilting.
Field width = 114 mm / magnification. Depth of field ~ pixel size / convergence angle (about 4 mrad).
Units: EHT kV, probe current pA, WD and stage x/y/z mm, focus changes µm, stigmators and alignments %,
stage tilt / rotation degrees. Detectors: InLens (surface SE), SE2 (topography), ESB (material contrast), AsB, STEM.
"""

mcp = FastMCP("GeminiSEM Twin", instructions=INSTRUCTIONS)
_lock = threading.RLock()
_client = {"m": None}


# ----------------------------------------------------------------------------- connection
def _scope():
    m = _client["m"]
    if m is not None:
        try:
            if m.Get("AP_MAG", 0)[0] == 0:
                return m
        except Exception:
            pass
        _client["m"] = None
    if CONFIG["microscope"]:
        # Microscopy Hackathon app: the digital twin only (PROVENANCE.md).
        raise RuntimeError("This app has only the SEM digital twin; --microscope is not available.")
    from sem_twin.client import EmApiCtrl
    m = EmApiCtrl(CONFIG["host"], CONFIG["port"])
    try:
        code = m.InitialiseRemoting()
    except ConnectionError:
        if not _start_twin():
            raise RuntimeError("Cannot reach the SEM twin at %s:%d. Start it first: python -m sem_twin"
                               % (CONFIG["host"], CONFIG["port"]))
        code = m.InitialiseRemoting()
    if code != 0:
        raise RuntimeError("InitialiseRemoting returned %s" % code)
    _client["m"] = m
    return m


def _start_twin():
    """Launch the twin (no browser) when nothing listens on localhost and wait until it answers."""
    if CONFIG["microscope"] or CONFIG["start_twin"] == "no" or CONFIG["host"] not in ("localhost", "127.0.0.1"):
        return False
    from sem_twin.client import EmApiCtrl
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if _twin_proc["p"] is None or _twin_proc["p"].poll() is not None:
        _twin_proc["p"] = subprocess.Popen([sys.executable, "-m", "sem_twin", "--no-browser", "--api-port",
                                            str(CONFIG["port"])], cwd=root, stdout=sys.stderr, stderr=sys.stderr,
                                           stdin=subprocess.DEVNULL)
        import atexit
        atexit.register(lambda p=_twin_proc["p"]: p.poll() is None and p.terminate())
    t_end = time.time() + 30
    while time.time() < t_end:
        time.sleep(0.5)
        try:
            c = EmApiCtrl(CONFIG["host"], CONFIG["port"], timeout=5)
            if c.InitialiseRemoting() == 0:
                c.ClosingControl()
                return True
        except Exception:
            pass
    raise RuntimeError("Started the twin but it did not answer within 30 s")


def _writable():
    if CONFIG["read_only"]:
        raise RuntimeError("This MCP server runs read-only (--read-only); the microscope cannot be changed.")


def _is_twin(m):
    try:
        m.TwinStatus()
        return True
    except Exception:
        return False


def _get(m, n):
    code, v = m.Get(n, 0)
    if code != 0:
        raise RuntimeError('Get("%s") returned error %s' % (n, code))
    return v


def _set(m, n, v):
    code = m.Set(n, v)[0]
    if code != 0:
        from sem_twin import catalog
        raise RuntimeError('Set("%s", %r) returned error %s: %s' % (n, v, code, catalog.ERROR_TEXT.get(code, "")))


def _exec(m, c):
    code = m.Execute(c)
    if code != 0:
        from sem_twin import catalog
        raise RuntimeError('Execute("%s") returned error %s: %s' % (c, code, catalog.ERROR_TEXT.get(code, "")))


def _wait(m, n, busy, timeout=600):
    t0 = time.time()
    time.sleep(0.2)
    while _get(m, n) == busy:
        if time.time() - t0 > timeout:
            raise TimeoutError("%s still %s after %d s" % (n, busy, timeout))
        time.sleep(0.15)


# ----------------------------------------------------------------------------- tools: reading
@mcp.tool(annotations={"readOnlyHint": True})
def microscope_status() -> dict:
    """Current state: vacuum, EHT, probe current, aperture, magnification, field width, WD, stigmators, aperture
    alignment, detector, brightness/contrast, scan speed, store resolution, stage and whether this is the twin."""
    with _lock:
        m = _scope()
        g = lambda n: (lambda r: r[1] if r[0] == 0 else None)(m.Get(n, 0))
        p = m.GetStagePosition()
        mag = float(g("AP_MAG") or 0)
        return {
            "twin": _is_twin(m), "vacuum": g("DP_VACUUM"), "eht_state": g("DP_RUNUPSTATE"),
            "eht_kv": float(g("AP_ACTUALKV") or 0) / 1e3, "eht_target_kv": float(g("AP_MANUALKV") or 0) / 1e3,
            "probe_current_pA": float(g("AP_IPROBE") or 0) * 1e12, "aperture_um": float(g("AP_APERTURESIZE") or 0) * 1e6,
            "aperture_index": g("DP_APERTURE"), "high_current": g("DP_HIGH_CURRENT"),
            "magnification": mag, "field_width_um": 114e3 / mag if mag else None,
            "wd_mm": float(g("AP_WD") or 0) * 1e3,
            "stigmator_pct": [g("AP_STIG_X"), g("AP_STIG_Y")],
            "aperture_alignment_pct": [g("AP_APERTURE_ALIGN_X"), g("AP_APERTURE_ALIGN_Y")],
            "stigmator_centring_pct": [g("AP_STIG_ALIGN_X"), g("AP_STIG_ALIGN_Y")],
            "detector": g("DP_DETECTOR_TYPE"), "brightness_pct": g("AP_BRIGHTNESS"), "contrast_pct": g("AP_CONTRAST"),
            "scan_rate": g("DP_SCANRATE"), "store": g("DP_IMAGE_STORE"), "frozen": g("DP_FROZEN"),
            "beam_blanked": g("DP_BEAM_BLANKING"), "auto_function": g("DP_AUTO_FN_STATUS"),
            "stage": {"x_mm": p[1] * 1e3, "y_mm": p[2] * 1e3, "z_mm": p[3] * 1e3, "tilt_deg": p[4], "rotation_deg": p[5],
                      "moving": g("DP_STAGE_IS") == "Busy"},
        }


@mcp.tool(annotations={"readOnlyHint": True})
def smartsem_get(names: Annotated[list[str], Field(description="AP_* / DP_* parameter names, e.g. ['AP_MAG','DP_FROZEN']")]) -> dict:
    """Raw SmartSEM Get for any parameters: {name: value} (or an error code when the name is unknown)."""
    with _lock:
        m = _scope()
        out = {}
        for n in names:
            code, v = m.Get(n, 0)
            out[n] = v if code == 0 else {"error": code}
        return out


@mcp.tool(annotations={"readOnlyHint": True})
def list_parameters() -> list:
    """Every parameter and command the twin knows, with unit, access and whether the name is verified on real ZEISS
    SEMs (published code) - unverified names may differ on your SmartSEM version."""
    from sem_twin import catalog
    return [{"name": n, "unit_or_values": u, "access": a, "verified": v == "yes", "description": d}
            for n, u, a, v, d in catalog.describe()]


def _png(img):
    import cv2
    ok, buf = cv2.imencode(".png", img)
    return buf.tobytes()


@mcp.tool(annotations={"readOnlyHint": True})
def acquire_image(
    scan_rate: Annotated[Optional[int], Field(ge=0, le=15, description="SmartSEM scan speed (dwell doubles per step); default: current")] = None,
    store: Annotated[Optional[int], Field(ge=0, le=6, description="DP_IMAGE_STORE index: 0 1024x768, 1 512x384, 2 2048x1536; default 1")] = 1,
    fft: Annotated[bool, Field(description="also return the power spectrum (log): reach of the signal and astigmatism")] = False,
    save_path: Annotated[Optional[str], Field(description="optional file path on the server computer for the image (.tif/.png)")] = None,
) -> list:
    """Acquire one frame the way SmartSEM scripts do (freeze at end of frame, Grab) and return it as a picture with
    its numbers (magnification, pixel size, detector, WD, EHT). Use it to look at the specimen."""
    from sem_twin.workbench.context import grab_frame
    with _lock:
        m = _scope()
        img, px = grab_frame(m, scan_rate, store)
        info = {"width": img.shape[1], "height": img.shape[0], "pixel_size_nm": px * 1e9,
                "field_width_um": px * img.shape[1] * 1e6, "magnification": _get(m, "AP_MAG"),
                "detector": _get(m, "DP_DETECTOR_TYPE"), "wd_mm": _get(m, "AP_WD") * 1e3,
                "eht_kv": _get(m, "AP_ACTUALKV") / 1e3, "mean_grey": float(img.mean()), "std_grey": float(img.std())}
        if save_path:
            import cv2
            cv2.imwrite(save_path, img)
            info["saved"] = save_path
    out = [Image(data=_png(img), format="png"), info]
    if fft:
        a = img.astype(float) - img.mean()
        a *= np.outer(np.hanning(a.shape[0]), np.hanning(a.shape[1]))
        F = np.log1p(np.abs(np.fft.fftshift(np.fft.fft2(a))) ** 2)
        F = ((F - F.min()) / (np.ptp(F) or 1) * 255).astype(np.uint8)
        out.insert(1, Image(data=_png(F), format="png"))
    return out


# ----------------------------------------------------------------------------- tools: changing
@mcp.tool
def set_beam(
    eht_kv: Annotated[Optional[float], Field(ge=0.02, le=30)] = None,
    aperture_index: Annotated[Optional[int], Field(ge=0, le=6, description="GeminiSEM 500: 0 7.5, 1 10, 2 15, 3 20, 4 30, 5 60, 6 120 µm")] = None,
    probe_current_pA: Annotated[Optional[float], Field(gt=0, le=20000, description="limited by the aperture; read back")] = None,
    high_current: Optional[bool] = None,
    eht_on: Annotated[Optional[bool], Field(description="true: CMD_BEAM_ON and wait for Beam On; false: EHT off")] = None,
) -> dict:
    """Change EHT, aperture, probe current, high-current mode, or switch the EHT on/off. Only given values change."""
    _writable()
    with _lock:
        m = _scope()
        if eht_kv is not None:
            _set(m, "AP_MANUALKV", eht_kv * 1000)
        if aperture_index is not None:
            _set(m, "DP_APERTURE", aperture_index)
        if high_current is not None:
            _set(m, "DP_HIGH_CURRENT", 1 if high_current else 0)
        if probe_current_pA is not None:
            _set(m, "AP_IPROBE", probe_current_pA * 1e-12)
        if eht_on is True:
            _exec(m, "CMD_BEAM_ON")
            _wait(m, "DP_RUNUPSTATE", "Running Up", 300)
        elif eht_on is False:
            _exec(m, "CMD_EHT_OFF")
    return microscope_status()


@mcp.tool
def set_imaging(
    magnification: Annotated[Optional[float], Field(ge=50, le=2e6)] = None,
    wd_mm: Annotated[Optional[float], Field(ge=0, le=50, description="absolute focus (working distance)")] = None,
    focus_change_um: Annotated[Optional[float], Field(ge=-5000, le=5000, description="relative focus change")] = None,
    stig_x: Annotated[Optional[float], Field(ge=-100, le=100)] = None,
    stig_y: Annotated[Optional[float], Field(ge=-100, le=100)] = None,
    aperture_align_x: Annotated[Optional[float], Field(ge=-100, le=100)] = None,
    aperture_align_y: Annotated[Optional[float], Field(ge=-100, le=100)] = None,
    detector: Optional[Literal["InLens", "SE2", "ESB", "AsB", "STEM"]] = None,
    brightness: Annotated[Optional[float], Field(ge=0, le=100)] = None,
    contrast: Annotated[Optional[float], Field(ge=0, le=100)] = None,
    scan_rate: Annotated[Optional[int], Field(ge=0, le=15)] = None,
    store: Annotated[Optional[int], Field(ge=0, le=6)] = None,
) -> dict:
    """Change magnification, focus, stigmators, aperture alignment, detector, brightness/contrast, scan speed or store
    resolution. Only given values change."""
    _writable()
    with _lock:
        m = _scope()
        if magnification is not None:
            _set(m, "AP_MAG", str(int(magnification)))
        if wd_mm is not None:
            _set(m, "AP_WD", wd_mm * 1e-3)
        if focus_change_um:
            _set(m, "AP_WD", _get(m, "AP_WD") + focus_change_um * 1e-6)
        for n, v in (("AP_STIG_X", stig_x), ("AP_STIG_Y", stig_y), ("AP_APERTURE_ALIGN_X", aperture_align_x),
                     ("AP_APERTURE_ALIGN_Y", aperture_align_y), ("AP_BRIGHTNESS", brightness), ("AP_CONTRAST", contrast)):
            if v is not None:
                _set(m, n, v)
        if detector:
            _set(m, "DP_DETECTOR_TYPE", detector)
        if scan_rate is not None:
            _exec(m, "CMD_SCANRATE%d" % scan_rate)
        if store is not None:
            _set(m, "DP_IMAGE_STORE", store)
    return microscope_status()


@mcp.tool
def move_stage(
    x_mm: Optional[float] = None, y_mm: Optional[float] = None, z_mm: Optional[float] = None,
    tilt_deg: Annotated[Optional[float], Field(ge=-4, le=70)] = None,
    rotation_deg: Optional[float] = None,
    relative: Annotated[bool, Field(description="true: values are changes (x/y/z in µm when relative)")] = False,
) -> dict:
    """Move the stage (absolute mm / degrees, or relative: x/y/z in µm, angles in degrees) and wait until it stops.
    Raising Z shortens the working distance; the twin refuses to come within 0.5 mm of the pole piece."""
    _writable()
    with _lock:
        m = _scope()
        _, x, y, z, t, r, mm = m.GetStagePosition()
        if relative:
            x += (x_mm or 0) * 1e-6
            y += (y_mm or 0) * 1e-6
            z += (z_mm or 0) * 1e-6
            t += tilt_deg or 0
            r += rotation_deg or 0
        else:
            x = x if x_mm is None else x_mm * 1e-3
            y = y if y_mm is None else y_mm * 1e-3
            z = z if z_mm is None else z_mm * 1e-3
            t = t if tilt_deg is None else tilt_deg
            r = r if rotation_deg is None else rotation_deg
        code = m.MoveStage(x, y, z, t, r, mm)
        if code != 0:
            raise RuntimeError("MoveStage refused (error %s): outside the stage limits or too close to the pole piece" % code)
        _wait(m, "DP_STAGE_IS", "Busy", 600)
        p = m.GetStagePosition()
    return {"x_mm": p[1] * 1e3, "y_mm": p[2] * 1e3, "z_mm": p[3] * 1e3, "tilt_deg": p[4], "rotation_deg": p[5]}


@mcp.tool
def auto_function(kind: Literal["focus", "focus_coarse", "stig", "focus_stig", "brightness_contrast"]) -> dict:
    """Run a SmartSEM auto function and wait for it: CMD_AUTO_FOCUS_FINE / _COARSE, CMD_AUTO_STIG, CMD_FOCUS_STIG, or
    an image-based brightness/contrast. Needs structure in the centre of the field; astigmatism is only measurable
    at high magnification (>= 20 kx)."""
    _writable()
    with _lock:
        m = _scope()
        before = {"wd_mm": _get(m, "AP_WD") * 1e3, "stig": [_get(m, "AP_STIG_X"), _get(m, "AP_STIG_Y")]}
        if kind == "brightness_contrast":
            from sem_twin.autoalign import AutoAligner
            r = AutoAligner(m, log=lambda *a: None).step_bc(True)
            return dict(r)
        cmd = {"focus": "CMD_AUTO_FOCUS_FINE", "focus_coarse": "CMD_AUTO_FOCUS_COARSE", "stig": "CMD_AUTO_STIG",
               "focus_stig": "CMD_FOCUS_STIG"}[kind]
        _exec(m, cmd)
        _wait(m, "DP_AUTO_FN_STATUS", "Busy", 600)
        after = {"wd_mm": _get(m, "AP_WD") * 1e3, "stig": [_get(m, "AP_STIG_X"), _get(m, "AP_STIG_Y")]}
    return {"command": cmd, "before": before, "after": after}


@mcp.tool
def align(
    check_only: Annotated[bool, Field(description="true: measure and report only")] = False,
    steps: Annotated[Optional[list[Literal["focus", "aperture", "stig_centre", "stig", "bc"]]],
                     Field(description="default: focus, aperture, stig_centre, stig, focus, bc")] = None,
) -> list:
    """Image-based alignment with API calls only (sem_twin/autoalign.py): each step measures from scans (focus
    wobble for the aperture, stigmator wobble for the stigmator centring) and corrects only what is out of
    tolerance. Use 10-50 kx on a specimen with structure (tin balls)."""
    if not check_only:
        _writable()
    from sem_twin.autoalign import AutoAligner
    log = []
    with _lock:
        res = AutoAligner(_scope(), log=lambda *a: log.append(" ".join(map(str, a)))).run(fix=not check_only, steps=steps)
    return [dict(r) for r in res] + [{"log": log[-40:]}]


@mcp.tool
def smartsem_set(name: str, value: Annotated[str, Field(description="number or text, as SmartSEM expects")]) -> dict:
    """Raw SmartSEM Set of a parameter listed by list_parameters (others are refused)."""
    _writable()
    from sem_twin import catalog
    if name not in catalog.AP and name not in catalog.DP:
        raise RuntimeError("%s is not in the parameter list; use list_parameters" % name)
    try:
        v = float(value) if name.startswith("AP_") and name != "AP_MAG" else value
    except ValueError:
        v = value
    with _lock:
        m = _scope()
        _set(m, name, v)
        return {name: _get(m, name)}


@mcp.tool
def smartsem_execute(command: str, confirm: Annotated[bool, Field(description="required for CMD_VENT and CMD_EHT_OFF")] = False) -> dict:
    """Raw SmartSEM Execute of a listed command (CMD_SCANRATE0..15, CMD_FREEZE_ALL, CMD_UNFREEZE_ALL, ...)."""
    _writable()
    from sem_twin import catalog
    if command not in catalog.CMD:
        raise RuntimeError("%s is not in the command list; use list_parameters" % command)
    if command in ("CMD_VENT", "CMD_EHT_OFF") and not confirm:
        raise RuntimeError("%s needs confirm=true" % command)
    with _lock:
        _exec(_scope(), command)
    return {"executed": command}


# ----------------------------------------------------------------------------- twin only
def _twin():
    m = _scope()
    if not _is_twin(m):
        raise RuntimeError("Only available on the digital twin.")
    return m


@mcp.tool(annotations={"readOnlyHint": True})
def ground_truth() -> dict:
    """Twin only: what an operator cannot see - true WD and defocus, hidden and residual astigmatism, aperture and
    stigmator misalignment, depth of field, drift, probe size and electrons per pixel of the last image."""
    with _lock:
        t = _twin().TwinTruth()
    return json.loads(t) if isinstance(t, str) else t


@mcp.tool(annotations={"readOnlyHint": True})
def column_physics(
    kv: Annotated[Optional[float], Field(description="high tension (kV) to evaluate; omit: the present one")] = None,
    aperture: Annotated[Optional[int], Field(description="DP_APERTURE index to evaluate")] = None,
    high_current: Optional[bool] = None,
    probe_current_pA: Annotated[Optional[float], Field(description="probe current to evaluate (the condenser follows)")] = None,
    condenser: Annotated[Optional[float], Field(description="condenser excitation (AP_TWIN_CONDENSER units) instead")] = None,
    wd_mm: Optional[float] = None,
    defocus_nm: Optional[float] = None,
) -> dict:
    """Twin only: the column model now - convergence angle, probe-size contributions (source, diffraction, Cs, Cc),
    Cs/Cc at this WD, beam booster, current fraction through the aperture, astigmatism line-foci separation. With
    the emtwin column model also its ray-traced probe (condenser, angle, source image, current, Cs, Cc, d50), and
    with any argument the probe for those settings, computed without changing the twin."""
    settings = {k: v for k, v in dict(kv=kv, aperture=aperture, high_current=high_current, condenser=condenser,
                                      wd_mm=wd_mm, defocus_nm=defocus_nm).items() if v is not None}
    if probe_current_pA is not None:
        settings["current_A"] = probe_current_pA * 1e-12
    with _lock:
        m = _twin()
        s = m.TwinStatus()
        col = m.TwinColumn(settings or None) if hasattr(m, "TwinColumn") else None
    out = {"optics": s["optics"], "probe_nm": s["probe_nm"], "depth_of_field_um": s["dof_um"],
           "defocus_um": s["defocus_um"], "pixel_nm": s["pixel_nm"]}
    if col is not None:
        out["emtwin_probe" if not settings else "evaluated"] = col
    return out


@mcp.tool
def new_misalignment(seed: Annotated[Optional[int], Field(description="omit for a random one")] = None) -> dict:
    """Twin only: new hidden astigmatism, aperture and stigmator misalignment (a fresh exercise)."""
    _writable()
    with _lock:
        m = _twin()
        m.TwinRandomize(seed if seed is not None else int(np.random.randint(1, 10 ** 9)))
    return {"ok": True}


@mcp.tool
def go_to_stub(stub: Literal["calibration_grid", "tin_balls", "gold_on_carbon", "paper",
                             "spheres", "cubes", "fracture", "pollen"]) -> dict:
    """Twin only: move to the centre of a specimen stub on the holder."""
    _writable()
    from sem_twin.specimen import STUBS
    x, y = {n: (sx, sy) for n, sx, sy, _r in STUBS}[stub]
    with _lock:
        _twin()
    return move_stage(x_mm=x, y_mm=y)


# ----------------------------------------------------------------------------- Workbench functions as tools
# Workbench functions ticked "Expose to MCP" (or @function(..., mcp=True)) become their own wb_* tools.
from sem_twin.workbench import mcp_tools  # noqa: E402

_wb = {"registry": None}


def _registry():
    from sem_twin.workbench.registry import Registry
    if _wb["registry"] is None:
        _wb["registry"] = Registry()
    return _wb["registry"].load()                    # re-read: edits in the Workbench apply immediately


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
    return mcp_tools.run(reg, info, params, _McpScope(), _lock, writable=_writable)


mcp.add_middleware(mcp_tools.Exposer(mcp, _registry, _run_exposed).middleware())


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m sem_twin.mcp_server", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--transport", choices=["stdio", "http", "sse"], default="stdio")
    ap.add_argument("--http-host", default="127.0.0.1")
    ap.add_argument("--http-port", type=int, default=8001)
    ap.add_argument("--host", default=CONFIG["host"], help="twin EM API host")
    ap.add_argument("--port", type=int, default=CONFIG["port"], help="twin EM API port")
    ap.add_argument("--read-only", action="store_true", default=CONFIG["read_only"])
    ap.add_argument("--microscope", action="store_true", default=CONFIG["microscope"],
                    help="control the GeminiSEM through CZ.EMApiCtrl.1 on this PC")
    ap.add_argument("--start-twin", choices=["yes", "no"], default=CONFIG["start_twin"],
                    help="start the twin if nothing answers on localhost")
    a = ap.parse_args(argv)
    CONFIG.update(host=a.host, port=a.port, read_only=a.read_only, microscope=a.microscope, start_twin=a.start_twin)
    if a.transport == "stdio":
        mcp.run(show_banner=False)
    else:
        mcp.run(transport=a.transport, host=a.http_host, port=a.http_port, show_banner=False)


if __name__ == "__main__":
    main()
