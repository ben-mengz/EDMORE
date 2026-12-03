"""
Your own alignment steps (and replacements for the built-in ones).

Every function decorated with @alignment_step becomes a step of the AutoScript aligner: it appears in the twin
page's Auto align list (AutoScript engine), in `python -m tem_twin3.autoalign`, and in the MCP auto_align tool.
This file is reloaded before every run, so changes apply without restarting the server.

    @alignment_step(step_id, name, tolerance, after="rot", enabled=True)
    def my_step(al, fix):
        ...
        return status, text        # status: "ok", "off", "fixed", "skip" or "err"

`al` is the running AutoAligner. Useful members (see autoalign.py):
    al.m                 AutoScript TemMicroscopeClient (optics, deflectors, apertures, stage, acquisition, ...)
    al.frame(kind)       camera frame (numpy array) and pixel size (m); kind = "spot", "spread" or "image"
    al.goto_mag(mag)     nearest HM magnification step; sets al.fov_m (field of view in m)
    al.set_beam(f)       illuminated diameter = f x field of view
    al.spot(), al.spread(), al.beam(kind)   beam centroid ("c", field half-widths), radius, ellipticity
    al.jacobian(measure, get, set_, probe)  2x2 response of a measured vector to a Point-valued control
    al.results           results of the steps already run in this pass
To use another detector, read it in your step instead of al.frame (e.g. al.m.detectors.screen.measure_current()).
Using a built-in id ("beam", "gun", "gshift", "c2stig", "z", "pivot", "rot", "proj", "ostig", "coma", "objap",
"saap") replaces that step. al.plan holds the apertures chosen for the run (al.select_aperture(key, um) inserts one).
"""

import numpy as np
from autoscript_tem_microscope_client.structures import Point

from .autoalign import alignment_step


# ------------------------------------------------------------------ example: objective aperture centring
# Talos guide, Table 9 (p. 106): "Switch to Diffraction and center aperture around bright central spot."
# The aligner now has a built-in step for this ("objap", with the aperture chosen in the Auto align dialog); this
# simpler version is kept as an example and is disabled. Rename its id to "objap" to replace the built-in step.
@alignment_step("objap_example", "Objective aperture centring (example)",
                "aperture centred on the central beam within 0.03 of the half field", after="coma", enabled=False)
def objective_aperture(al, fix):
    m = al.m
    ap = m.optics.aperture_mechanisms.objective
    if str(ap.insertion_state) != "Inserted":
        return "skip", "objective aperture retracted"
    al.goto_mag(20e3)
    al.set_beam(1.0)                                   # parallel illumination: sharp central spot
    stop = m.optics.beam_stopper
    stop_was = str(stop.insertion_state)
    m.optics.projector_mode = "Diffraction"
    try:
        if stop_was != "Retracted":
            stop.retract()

        def acquire():
            img = m.acquisition.acquire_camera_image(al.camera, al.frame_px, 1.0)
            a = img.data.astype(np.float64)
            k = np.ones(5) / 5                         # 5x5 box smoothing against shot noise
            a = np.apply_along_axis(lambda r: np.convolve(r, k, "same"), 1, a)
            return np.apply_along_axis(lambda c: np.convolve(c, k, "same"), 0, a)

        n = 256
        jj, ii = np.indices((n, n))
        u, v = (ii + 0.5) / (n / 2) - 1, 1 - (jj + 0.5) / (n / 2)

        # 1. reference pattern with the aperture out: central-beam position (intensity-weighted above half the peak)
        ap.retract()
        ref = acquire()
        ap.insert()
        w = np.clip(ref - 0.5 * ref.max(), 0, None)
        c0 = np.array([(u * w).sum(), (v * w).sum()]) / w.sum()
        valid = ref > 5                                # enough counts in the reference for a reliable ratio

        def offset():
            """Aperture centre minus central-beam position (field half-widths, x right, y up).

            The aperture sits in the back focal plane, so in Diffraction the camera sees the pattern multiplied by
            the aperture transmission (1 inside, ~0 outside). Dividing by the aperture-out reference recovers that
            transmission map whatever the specimen, and its centroid is the aperture centre. This works when the
            central beam is blocked (small aperture far off) and for any aperture size."""
            t = acquire() / np.maximum(ref, 1e-9)
            mask = valid & (t > 0.1)
            if mask.sum() < 30:
                return None
            return np.array([u[mask].mean(), v[mask].mean()]) - c0

        d = offset()
        if d is None:
            return "err", "aperture not in the field of view (move it near the centre by hand first)"
        d0 = float(np.hypot(*d))
        if d0 < 0.03:
            return "ok", "aperture %.3f from the central beam" % d0
        if not fix:
            return "off", "aperture %.3f from the central beam" % d0
        J = al.jacobian(offset, lambda: ap.position, lambda p: setattr(ap, "position", p), 2e-6)
        for _ in range(10):
            step = np.linalg.solve(J, d)
            p = ap.position
            ap.position = Point(p.x - step[0], p.y - step[1])
            d = offset()
            if d is None or np.hypot(*d) < 0.01:
                break
        return "fixed", "aperture %.3f -> %.3f from the central beam" % (d0, float(np.hypot(*d)) if d is not None else -1)
    finally:
        if stop_was != "Retracted":
            stop.insert()
        m.optics.projector_mode = "Imaging"
