"""One OpenScript session against a running twin server; prints a JSON summary of what the client saw.

    python engine_check/openscript_session.py PORT > page.json        # server started with the page
    python engine_check/openscript_session.py PORT > python.json      # server started with --engine python
    python engine_check/openscript_session.py --compare page.json python.json

The two summaries should agree. Camera images carry shot noise drawn by the server, so their statistics are compared
(mean and standard deviation within 2 %), not the pixels.
"""
import json
import sys
import time

import numpy as np
import os as _os
sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))   # openscript next to tem_twin3
from openscript import TemMicroscopeClient
from openscript.enumerations import CameraType, OpticalMode  # noqa: F401
from openscript.structures import StagePosition

if "--compare" in sys.argv:
    a, b = (json.loads("".join(ln for ln in open(f) if not ln.startswith("Client"))) for f in sys.argv[-2:])
    bad = 0
    for k in sorted(set(a) | set(b)):
        x, y = a.get(k), b.get(k)
        if isinstance(x, dict) and isinstance(y, dict) and "mean" in x:
            same = x["shape"] == y["shape"] and all(abs(x[q] - y[q]) <= 0.02 * abs(x[q]) for q in ("mean", "std"))
        else:
            same = x == y
        bad += not same
        print("%-5s %s%s" % ("same" if same else "DIFF", k, "" if same else "  %s | %s" % (str(x)[:90], str(y)[:90])))
    raise SystemExit(1 if bad else 0)

port = int(sys.argv[1]) if len(sys.argv) > 1 else 7524
m = TemMicroscopeClient()
m.connect("127.0.0.1", port)
out = {}


def stat(name, img):
    a = np.asarray(img.data, dtype=np.float64)
    out[name] = {"shape": list(a.shape), "mean": float(a.mean()), "std": float(a.std()), "max": float(a.max())}


def step(name, fn):
    try:
        out[name] = fn()
    except Exception as ex:                                      # noqa: BLE001
        out[name] = "ERROR " + str(ex)[:160]


step("ht", lambda: float(m.optics.acceleration_voltage.value))
step("holder", lambda: str(m.specimen.stage.get_holder_type()))
step("vacuum", lambda: str(m.vacuum.state))
step("valves_open", lambda: m.vacuum.column_valves.open() or str(m.vacuum.column_valves.state))
step("unblank", lambda: m.optics.unblank() or (not m.optics.is_beam_blanked))
step("mag", lambda: m.optics.magnification.value)
step("spot", lambda: m.optics.spot_size_index)
step("intensity", lambda: m.optics.intensity)
step("defocus", lambda: m.optics.defocus)
step("stage", lambda: [round(v or 0, 9) for v in (lambda p: (p.x, p.y, p.z, p.a, p.b))(m.specimen.stage.position)])
step("set_mag", lambda: setattr(m.optics.magnification, "value", m.optics.magnification.available_values[14]) or m.optics.magnification.value)
step("set_defocus", lambda: setattr(m.optics, "defocus", -2e-6) or m.optics.defocus)
step("set_intensity", lambda: setattr(m.optics, "intensity", 0.55) or m.optics.intensity)
step("beam_shift", lambda: (setattr(m.optics.deflectors, "beam_shift", (2e-8, -1e-8)) or tuple(m.optics.deflectors.beam_shift)))
step("stig", lambda: (setattr(m.optics.stigmators, "objective_stigmator", (0.002, -0.001)) or tuple(m.optics.stigmators.objective_stigmator)))
step("move", lambda: m.specimen.stage.relative_move(StagePosition(x=2e-7, y=-1e-7)) or
     [round(v, 9) for v in (lambda p: (p.x, p.y))(m.specimen.stage.position)])
step("cameras", lambda: sorted(str(c) for c in m.detectors.camera_detectors))
for cam in ("BM-Ceta", "Flucam"):
    step("img_" + cam, lambda cam=cam: stat("stat_" + cam, m.acquisition.acquire_camera_image(cam, 512, 1.0)) or "ok")
step("screen_in", lambda: m.detectors.screen.insert() or str(m.detectors.screen.position))
step("img_Flucam2", lambda: stat("stat_Flucam", m.acquisition.acquire_camera_image("Flucam", 512, 0.5)) or "ok")
step("screen_current2", lambda: m.detectors.screen.measure_current())
step("screen_out", lambda: m.detectors.screen.retract() or str(m.detectors.screen.position))
step("screen_current", lambda: m.detectors.screen.measure_current())
step("optical_mode", lambda: setattr(m.optics, "optical_mode", m.optics.optical_mode) or str(m.optics.optical_mode))
step("projector", lambda: setattr(m.optics, "projector_mode", "Diffraction") or str(m.optics.projector_mode))
step("camera_length", lambda: str(m.optics.camera_length.value))
step("img_diff", lambda: stat("stat_diff", m.acquisition.acquire_camera_image("BM-Ceta", 512, 1.0)) or "ok")
step("projector_img", lambda: setattr(m.optics, "projector_mode", "Imaging") or str(m.optics.projector_mode))
step("img_defocus", lambda: setattr(m.optics, "defocus", -8e-6) or stat("stat_defocus", m.acquisition.acquire_camera_image("BM-Ceta", 1024, 1.0)) or "ok")
m.disconnect()
print(json.dumps(out, indent=1, default=str))
