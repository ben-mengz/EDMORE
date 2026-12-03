"""
Apertures: condenser (C2), objective and selected-area (SA) mechanisms.
Positions are in µm at the AutoScript interface (m). In LM the objective and SA apertures swap roles (Talos).
"""
from autoscript_tem_microscope_client.structures import Point

from tem_twin3 import autoscript_compat as compat
from tem_twin3.workbench import function, Param

_ATTR = {"C2": "C2", "Objective": "objective", "SA": "SA"}


def _mech(ctx, name):
    return getattr(ctx.m.optics.aperture_mechanisms, _ATTR[name])


def _state(a):
    out = {"state": str(a.insertion_state), "retractable": compat.is_retractable(a),
           "available (µm)": [round(compat.aperture_um(x), 1) for x in a.apertures]}
    if compat.is_inserted(a):                        # a retracted mechanism answers no aperture / position (Talos)
        p = a.position
        out.update({"aperture (µm)": compat.current_aperture_um(a), "position (µm)": [round(p.x * 1e6, 3), round(p.y * 1e6, 3)]})
    return out


@function("Apertures", "Aperture status", name=Param("C2", choices=["C2", "Objective", "SA"]))
def aperture_status(ctx, name="C2"):
    """Insertion state, selected size and position of one aperture mechanism."""
    return _state(_mech(ctx, name))


@function("Apertures", "Insert / retract aperture",
          name=Param("C2", choices=["C2", "Objective", "SA"]),
          inserted=Param(True))
def insert_aperture(ctx, name="C2", inserted=True):
    """Insert or retract an aperture. The motorised mechanism returns to its stored position."""
    a = _mech(ctx, name)
    if not inserted and not compat.is_retractable(a):
        raise RuntimeError("the %s aperture is fixed on this microscope (not retractable)" % name)
    (a.insert if inserted else a.retract)()
    return _state(a)


@function("Apertures", "Select aperture size",
          name=Param("Objective", choices=["C2", "Objective", "SA"]),
          size_um=Param(40, choices=[10, 20, 40, 50, 70, 100, 150, 200], unit="µm",
                        help="C2: 50/70/150, objective: 10/20/40, SA: 10/40/100/200"))
def select_aperture(ctx, name="Objective", size_um=40):
    """Choose the aperture size on the strip (nearest available diameter)."""
    a = _mech(ctx, name)
    avail = list(a.apertures)
    best = min(avail, key=lambda x: abs(compat.aperture_um(x) - size_um))
    if not compat.is_inserted(a):                    # the Talos sets the size of an inserted mechanism only
        a.insert()
    a.aperture = best
    return _state(a)


@function("Apertures", "Move aperture",
          name=Param("C2", choices=["C2", "Objective", "SA"]),
          dx_um=Param(0.0, step=0.5, unit="µm"), dy_um=Param(0.0, step=0.5, unit="µm"),
          relative=Param(True))
def move_aperture(ctx, name="C2", dx_um=0.0, dy_um=0.0, relative=True):
    """Move an aperture in its plane (µm)."""
    a = _mech(ctx, name)
    p = a.position
    a.position = Point(p.x + dx_um * 1e-6, p.y + dy_um * 1e-6) if relative else Point(dx_um * 1e-6, dy_um * 1e-6)
    return _state(a)
