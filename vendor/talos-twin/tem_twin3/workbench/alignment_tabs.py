"""
Data for the workbench's Alignments view: the actuators each alignment uses (read and nudged through AutoScript)
and a short manual procedure per step. Procedures follow the order and checks of the Talos user guide (pp. 99-106)
and Williams & Carter ch. 9, in our own words.
"""
import inspect

from autoscript_tem_microscope_client.structures import Point, StagePosition, Variant


def _defl(name):
    return (lambda m: getattr(m.optics.deflectors, name)), (lambda m, p: setattr(m.optics.deflectors, name, p))


def _stig(name):
    return (lambda m: getattr(m.optics.stigmators, name)), (lambda m, p: setattr(m.optics.stigmators, name, p))


def _pivot(axis):
    """Pivot point names come from the server (get_available_parameters or auto_align.pivot_parameters), never
    from a fixed guess: a microscope lists its own names."""
    def prms(m):
        from tem_twin3 import autoscript_compat as compat, settings
        pivots, why = compat.pivot_parameters(m, settings.aligner_defaults().get("pivot_parameters")
                                              if settings.aligner_defaults().get("pivot_parameters") != "auto" else None)
        if pivots is None:
            raise RuntimeError(why)
        return pivots[axis.lower()]

    def get(m):
        a = m.optics.alignments
        px, py = prms(m)
        return Point(a.read_parameter(px).value_double, a.read_parameter(py).value_double)

    def set_(m, p):
        px, py = prms(m)
        m.optics.alignments.write_parameter(px, Variant(value_double=float(p.x)))
        m.optics.alignments.write_parameter(py, Variant(value_double=float(p.y)))
    return get, set_


def _aperture(attr):
    mech = lambda m: getattr(m.optics.aperture_mechanisms, attr)
    return (lambda m: mech(m).position), (lambda m, p: setattr(mech(m), "position", p))


def _stage_z():
    get = lambda m: Point(m.specimen.stage.position.z, 0.0)
    set_ = lambda m, p: m.specimen.stage.absolute_move(StagePosition(z=p.x))
    return get, set_


# key: (label, unit, scale to AutoScript units, default step in display units, getter/setter, one axis only)
ACTUATORS = {
    "gun_tilt": ("Gun tilt", "", 1.0, 0.01, _defl("gun_tilt"), False),
    "gun_shift": ("Gun shift", "", 1.0, 0.01, _defl("gun_shift"), False),
    "beam_shift": ("Beam shift", "nm", 1e-9, 20.0, _defl("beam_shift"), False),
    "beam_tilt": ("Beam tilt", "mrad", 1e-3, 0.05, _defl("beam_tilt"), False),
    "image_shift": ("Diffraction / image shift", "nm", 1e-9, 50.0, _defl("image_shift"), False),
    "c2_stig": ("Condenser stigmator", "", 1.0, 0.01, _stig("condenser_stigmator"), False),
    "obj_stig": ("Objective stigmator", "", 1.0, 0.002, _stig("objective_stigmator"), False),
    "diff_stig": ("Diffraction stigmator", "", 1.0, 0.01, _stig("diffraction_stigmator"), False),
    "pivot_x": ("Pivot point X", "", 1.0, 0.02, _pivot("X"), False),
    "pivot_y": ("Pivot point Y", "", 1.0, 0.02, _pivot("Y"), False),
    "c2_ap": ("C2 aperture", "µm", 1e-6, 1.0, _aperture("C2"), False),
    "obj_ap": ("Objective aperture", "µm", 1e-6, 0.5, _aperture("objective"), False),
    "sa_ap": ("SA aperture", "µm", 1e-6, 1.0, _aperture("SA"), False),
    "stage_z": ("Stage Z", "µm", 1e-6, 0.5, _stage_z(), True),
}

STEP_INFO = {
    "gun": (["gun_tilt"], "Gun tilt steers the beam from the gun onto the column axis.",
            ["Spot size 3, beam focused near crossover, screen current visible.",
             "Change gun tilt X, then Y, in small steps; keep the setting with the highest current.",
             "Repeat once: X and Y are not independent."]),
    "gshift": (["gun_shift", "beam_shift"], "Gun shift makes the beam stay put when the spot size changes.",
               ["Focus the beam at spot 3 and centre it with beam shift.",
                "Go to spot 9 (smallest): centre the spot with gun shift.",
                "Back to spot 3, centre with beam shift; repeat until the spot does not move."]),
    "beam": (["beam_shift", "c2_ap"], "Beam shift centres the beam; the C2 aperture centres the illumination cone.",
             ["Insert the C2 aperture. Focus the beam to crossover and centre it with beam shift.",
              "Spread the beam to the screen edge and centre it with the C2 aperture.",
              "Repeat until the beam stays centred while you go through crossover."]),
    "c2stig": (["c2_stig"], "Condenser astigmatism makes the beam elliptical; it flips 90° through crossover.",
               ["Go just off crossover so the beam is a small ellipse.",
                "Make it round with the condenser stigmator; check on both sides of crossover.",
                "At crossover the spot should be smallest and round."]),
    "z": (["stage_z"], "Eucentric height: the specimen on the tilt axis, so tilting does not move the image.",
          ["Objective at eucentric focus (focus = 0).",
           "Wobble the stage or the beam tilt and change Z until the image stops moving.",
           "Or: focus the image with Z only."]),
    "pivot": (["pivot_x", "pivot_y"], "Beam-tilt pivot points: tilting the beam must not shift it on the specimen.",
              ["SA ~125 kx, focused beam, centred.",
               "Pivot point X: the beam tilt wobbles in X and the spot jumps between two places; overlap them.",
               "Same for pivot point Y."]),
    "rot": (["beam_tilt"], "Rotation centre: the beam passes along the current-centre axis of the objective.",
            ["Image at SA 100-300 kx, wobble the objective focus.",
             "Change the beam tilt until the image only pulses about the screen centre and does not move sideways."]),
    "proj": (["image_shift", "diff_stig"], "Diffraction centring: the central beam on the screen centre in diffraction.",
             ["Diffraction mode, beam stop out, short exposure.",
              "Centre the central spot with diffraction shift; make the pattern round with the diffraction stigmator."]),
    "objap": (["obj_ap"], "Objective aperture centred on the central beam in the back focal plane.",
              ["Diffraction mode, insert the objective aperture (Large for lattice imaging).",
               "Move the aperture so the central spot is in its centre.",
               "Do it after the coma-free alignment (beam tilt moves the central spot). At high magnification (Mh) the "
               "objective aperture is usually left out."]),
    "saap": (["sa_ap"], "SA aperture centred on the screen (optical axis) in imaging.",
             ["Imaging, spread beam, a magnification where the aperture edge is visible.",
              "Insert the SA aperture and centre its disc on the screen with the aperture controls."]),
    "ostig": (["obj_stig"], "Objective astigmatism: Thon rings of amorphous film must be circles.",
              ["Mh magnification on amorphous carbon, about 1 µm underfocus, live FFT.",
               "Make the rings circular with the objective stigmator, then reduce defocus and repeat."]),
    "coma": (["beam_tilt"], "Coma-free alignment: equal defocus for opposite beam tilts.",
             ["High magnification on amorphous film, live FFT.",
              "Wobble the beam tilt along X: the two FFTs must look the same; adjust beam tilt X.",
              "Same along Y."]),
}


def step_tabs():
    """One tab per alignment step: id, name, tolerance, actuators, manual procedure, code location."""
    from tem_twin3 import autoalign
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
                    "what": what or doc.split("\n\n")[0], "procedure": proc, "doc": doc, "file": path, "span": span,
                    "actuators": [{"key": k, "label": ACTUATORS[k][0], "unit": ACTUATORS[k][1], "step": ACTUATORS[k][3],
                                   "one_axis": ACTUATORS[k][5]} for k in acts]})
    return out


def read_values(m, keys=None):
    out = {}
    for k in keys or ACTUATORS:
        label, unit, scale, step, (get, set_), one = ACTUATORS[k]
        try:
            p = get(m)
            out[k] = [round(p.x / scale, 6), round(p.y / scale, 6)]
        except Exception as ex:
            out[k] = None
    return out


def nudge(m, key, dx, dy, absolute=False):
    label, unit, scale, step, (get, set_), one = ACTUATORS[key]
    p = get(m)
    if absolute:
        set_(m, Point(dx * scale, (0.0 if one else dy) * scale))
    else:
        set_(m, Point(p.x + dx * scale, p.y + (0.0 if one else dy) * scale))
    q = get(m)
    return [round(q.x / scale, 6), round(q.y / scale, 6)]
