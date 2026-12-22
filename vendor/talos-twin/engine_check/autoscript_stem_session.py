"""One STEM / EDS AutoScript session against a running twin server; prints a JSON summary of what the client saw.

    python engine_check/autoscript_stem_session.py PORT > page.json        # server started with the page
    python engine_check/autoscript_stem_session.py PORT > python.json      # server started with --engine python
    python engine_check/autoscript_session.py --compare page.json python.json

The server has to offer STEM and EDS: start it with an instrument profile whose operation_modes include stem and eds
(the hackathon app's titan_3217 and talos_f200x do). Every call is recorded with its result or its error, so the summary
also lists what fails. Images and spectra carry counting noise drawn by the server: their statistics are compared.
"""
import json
import sys

import numpy as np
import os as _os
sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))   # openscript next to tem_twin3
from openscript import TemMicroscopeClient
from openscript.enumerations import OpticalMode
from openscript.structures import (EdsAcquisitionSettings, EdsSpectrumImageSettings, Point,
                                   RunStemAutoFocusSettings)

port = int(sys.argv[1]) if len(sys.argv) > 1 else 7524
m = TemMicroscopeClient()
m.connect("127.0.0.1", port)
out = {}


def stat(name, img):
    a = np.asarray(img.data, dtype=np.float64)
    out[name] = {"shape": list(a.shape), "mean": float(a.mean()), "std": float(a.std()), "max": float(a.max())}
    return "ok"


def step(name, fn):
    try:
        out[name] = fn()
    except Exception as ex:                                      # noqa: BLE001
        out[name] = "ERROR " + str(ex)[:160]


def r6(v):
    v = getattr(v, "nominal", v)                                 # MagnificationData / CameraLengthData
    return float("%.6g" % v)


step("unblank", lambda: m.vacuum.column_valves.open() or m.optics.unblank() or (not m.optics.is_beam_blanked))
step("to_stem", lambda: setattr(m.optics, "optical_mode", OpticalMode.STEM) or str(m.optics.optical_mode))
step("probe_mode", lambda: str(m.optics.probe_mode))
step("convergence", lambda: r6(m.optics.convergence_angle))
step("fov", lambda: r6(m.optics.scan_field_of_view))
step("set_fov", lambda: setattr(m.optics, "scan_field_of_view", 2e-7) or r6(m.optics.scan_field_of_view))
step("stem_mags", lambda: len(m.optics.magnification.available_values))
step("stem_mag", lambda: r6(m.optics.magnification.value))
step("cls", lambda: [r6(v) for v in m.optics.camera_length.available_values][:4])
step("cl", lambda: r6(m.optics.camera_length.value))
step("detectors", lambda: sorted(str(d) for d in m.detectors.scanning_detectors))
step("screen_out", lambda: m.detectors.screen.retract() or str(m.detectors.screen.position))
for d in ("BF", "DF4", "DF-S"):
    step("insert_" + d, lambda d=d: m.detectors.get_scanning_detector(d).insert() or str(m.detectors.get_scanning_detector(d).insertion_state))
step("haadf_angles", lambda: [r6(v) for v in (lambda d: (d.collection_angle_limits.min, d.collection_angle_limits.max))(
    m.detectors.get_scanning_detector("HAADF"))])
step("img_haadf", lambda: stat("stat_haadf", m.acquisition.acquire_stem_image("HAADF", 256, 2e-6)))
step("imgs", lambda: [stat("stat_multi_%d" % i, im) for i, im in
                      enumerate(m.acquisition.acquire_stem_images(["HAADF", "BF", "DF4"], 256, 2e-6))])
step("segments", lambda: [stat("stat_seg_%d" % i, im) for i, im in enumerate(m.acquisition.acquire_stem_segment_images(
    m.detectors.get_scanning_detector("DF4").get_segments(), 128, 4e-6))])
step("rotation", lambda: setattr(m.optics, "scan_rotation", 0.3) or r6(m.optics.scan_rotation))
step("set_cl", lambda: setattr(m.optics.camera_length, "value", m.optics.camera_length.available_values[8]) or r6(m.optics.camera_length.value))
step("img_cl", lambda: stat("stat_cl", m.acquisition.acquire_stem_image("BF", 256, 2e-6)))
step("autofocus", lambda: m.auto_functions.run_stem_auto_focus(RunStemAutoFocusSettings("HAADF", 256, 2e-6)) and "ok")
step("park", lambda: setattr(m.optics, "paused_scan_beam_position", Point(0.3, 0.6)) or
     [r6(v) for v in (lambda p: (p.x, p.y))(m.optics.paused_scan_beam_position)])
step("eds_detectors", lambda: sorted(str(d) for d in m.detectors.eds_detectors))
step("spectrum", lambda: (lambda s: {"bins": len(s.data), "sum": int(np.asarray(s.data).sum())})(
    m.analysis.eds.acquire_spectrum(EdsAcquisitionSettings(eds_detector=str(m.detectors.eds_detectors[0]), dispersion=10.0,
                                                           shaping_time=1e-6, exposure_time=2.0))))
step("spectrum_image", lambda: str(type(m.analysis.eds.acquire_spectrum_image(EdsSpectrumImageSettings(
    eds_detector=str(m.detectors.eds_detectors[0]), dispersion=10.0, shaping_time=1e-6, size=32, dwell_time=2e-5,
    scanning_detectors=["HAADF"]))).__name__))
step("to_tem", lambda: setattr(m.optics, "optical_mode", OpticalMode.TEM) or str(m.optics.optical_mode))
step("img_tem", lambda: stat("stat_tem", m.acquisition.acquire_camera_image("BM-Ceta", 512, 0.5)))
m.disconnect()
print(json.dumps(out, indent=1, default=str))
