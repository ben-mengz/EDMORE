"""
Data for the workbench's Alignments view: the actuators each SEM alignment uses (read and nudged through the
SmartSEM Remote API) and a short manual procedure per step, in our own words.
"""
import inspect

# key: (label, unit, scale to API units, default step in display units, (param X, param Y or None))
ACTUATORS = {
    "focus": ("Focus (WD)", "µm", 1e-6, 0.5, ("AP_WD", None)),
    "stig": ("Stigmator", "%", 1.0, 0.2, ("AP_STIG_X", "AP_STIG_Y")),
    "stig_align": ("Stigmator centring", "%", 1.0, 0.5, ("AP_STIG_ALIGN_X", "AP_STIG_ALIGN_Y")),
    "aperture": ("Aperture alignment", "%", 1.0, 0.3, ("AP_APERTURE_ALIGN_X", "AP_APERTURE_ALIGN_Y")),
    "beam_shift": ("Beam shift", "%", 1.0, 1.0, ("AP_BEAMSHIFT_X", "AP_BEAMSHIFT_Y")),
    "bc": ("Brightness / contrast", "%", 1.0, 1.0, ("AP_BRIGHTNESS", "AP_CONTRAST")),
}

STEP_INFO = {
    "focus": (["focus"], "Focus: the probe crossover on the specimen surface.",
              ["Magnification about 5x the final one, a feature with edges in view.",
               "Change the WD until the edges are sharpest; go past focus and back to see the turning point.",
               "Go back to the working magnification and touch up."]),
    "aperture": (["aperture", "focus"], "Aperture alignment: the beam through the centre of the objective, so focus "
                 "changes do not move the image.",
                 ["10-50 kx on a small feature, focus wobbler on.",
                  "The image pulses in and out of focus. If it also moves sideways, centre the aperture with X and "
                  "Y until it only breathes about the centre.",
                  "Each aperture hole has its own alignment: repeat after changing the aperture."]),
    "stig_centre": (["stig_align", "stig"], "Stigmator centring: the stigmator must not deflect the beam.",
                    ["Stigmator X wobble on: if the image moves, centre with stigmator centring X.",
                     "Same for Y.", "Do it before correcting astigmatism; afterwards stigmating does not move the image."]),
    "stig": (["stig", "focus"], "Astigmatism: two line foci; the image streaks in perpendicular directions under and "
             "over focus.",
             ["50-100 kx on round features (tin balls).",
              "Find the two streaked images on either side of focus and set focus between them.",
              "Make the image sharp with stigmator X, then Y; refocus and repeat once."]),
    "bc": (["bc"], "Brightness / contrast: use the detector's range without clipping.",
           ["Look at the histogram (or the image): no black or white areas.",
            "Contrast for the spread of grey levels, brightness for the middle."]),
}


def step_tabs():
    """One tab per alignment step: id, name, tolerance, actuators, manual procedure, code location."""
    from sem_twin import autoalign
    out = []
    for sid, name, tol, fn, origin, enabled in autoalign.all_steps():
        acts, what, proc = STEP_INFO.get(sid, ([], "", []))
        src = fn or getattr(autoalign.AutoAligner, "step_" + sid, None)
        try:
            lines, start = inspect.getsourcelines(src)
            span, path = [start, start + len(lines) - 1], inspect.getsourcefile(src)
            doc = inspect.getdoc(src) or ""
        except Exception:
            span, path, doc = [1, 1], "", ""
        out.append({"id": sid, "name": name, "tolerance": tol, "origin": origin, "enabled": enabled,
                    "what": what or doc.split("\n\n")[0], "procedure": proc, "doc": doc,
                    "file": str(path).replace("\\", "/"), "span": span,
                    "actuators": [{"key": k, "label": ACTUATORS[k][0], "unit": ACTUATORS[k][1], "step": ACTUATORS[k][3],
                                   "one_axis": ACTUATORS[k][4][1] is None} for k in acts]})
    return out


def read_values(m, keys=None):
    out = {}
    for k in keys or ACTUATORS:
        label, unit, scale, step, (px, py) = ACTUATORS[k]
        try:
            x = float(m.Get(px, 0)[1]) / scale
            y = float(m.Get(py, 0)[1]) / scale if py else 0.0
            out[k] = [round(x, 6), round(y, 6)]
        except Exception:
            out[k] = None
    return out


def nudge(m, key, dx, dy, absolute=False):
    label, unit, scale, step, (px, py) = ACTUATORS[key]
    for p, d in ((px, dx), (py, dy)):
        if not p or (not d and not absolute):
            continue
        v = d * scale if absolute else float(m.Get(p, 0)[1]) + d * scale
        code = m.Set(p, v)[0]
        if code:
            raise RuntimeError('Set("%s") -> error %s' % (p, code))
    return read_values(m, [key])[key]
