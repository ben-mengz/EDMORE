"""
Imperfections - mechanical and magnetic non-idealities of the column
======================================================================

Two families of imperfections that make a real microscope differ from its
nominal settings, emulated on top of the ``Microscope`` / ``RaySim`` objects:

1. **Aperture drives** (``ApertureDrive``) - a stepper / piezo stage that
   positions an aperture (or a hole of a multi-hole strip) in x and y:

   * *repeatability*: Gaussian scatter of the final position (sigma per axis);
   * *backlash* (mechanical hysteresis): the final position depends on the
     direction of the last approach, x_actual = x_target + (b/2)(1 - sign(v_last)) (calibrated for approach from -);
   * *hole-position errors*: fixed (calibration) offsets of every hole;
   * *drift*: slow random-walk drift (thermal creep), one step of sigma ``drift_per_move`` per move;
   * optional *anti-backlash* approach: always overshoot and approach from the
     same side, which removes the hysteresis (not the random scatter).

   The resulting aperture centre is written into the ``Element`` (and so into
   RaySim): an off-axis aperture tilts the chief ray of the illumination,
   shifts the probe / the disc on the detector and adds coma and astigmatism.

2. **Magnetic hysteresis of lens yokes** (``HystereticLens``) - Jiles-Atherton
   model of the iron circuit of a magnetic lens:

   * anhysteretic magnetisation  M_an = Ms (coth(He/a) - a/He),  He = H + alpha M;
   * irreversible + reversible magnetisation
     dM/dH = (1-c)(M_an - M) / (delta k - alpha (M_an - M)) + c dM_an/dH,
     delta = sign(dH);
   * magnetic circuit: N I = H l_core + H_gap g,  flux continuity
     r (H + M) = H_gap  (r = core / gap cross-section ratio);
   * the Glaser peak field follows from the gap magnetomotive force,
     B0 = mu0 H_gap g / (pi a)  (so that  int B dz = pi a B0 = mu0 H_gap g,
     and B0 = mu0 N I / (pi a) for an ideal, infinitely permeable yoke).

   The field therefore depends on the *history* of the coil current: the same
   current set from below or from above gives different fields, a remanent
   field remains at I = 0, and minor loops drift.  ``normalize`` emulates the
   lens normalisation (cycling) of SEM/TEM control software, which brings the
   iron back onto a reproducible branch.  ``nominal_current`` is the
   calibration the control software would use (ascending branch after
   normalisation).

Configuration (NeXus): the drive is described by the standard ``NXpositioner``
groups ``positioner_x`` / ``positioner_y`` of the ``NXaperture``
(``target_value``, ``value``, ``tolerance`` + emtwin extension fields
``backlash``, ``repeatability``, ``drift_per_move``, ``holes``), the lens iron
by an ``optics_model/hysteresis`` group (NXparameters, model
``jiles_atherton``).  ``attach_imperfections`` reads them,
``imperfections_to_tree`` writes the state and the histories (``NXlog``) back.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np
from numba import njit

from .MicroscopeBuilder import Microscope, Element, get_path, is_group, field_value, set_field

MU0 = 4e-7 * math.pi


# =============================================================================
# Jiles-Atherton hysteresis of a magnetic circuit
# =============================================================================
@dataclass
class JilesAtherton:
    """Jiles-Atherton parameters (SI).  Defaults: annealed soft iron / low-carbon
    steel pole pieces (coercivity ~ 60-100 A/m, saturation 2.1 T)."""
    Ms: float = 1.7e6          # saturation magnetisation [A/m]
    a: float = 200.0           # anhysteretic shape parameter [A/m]
    k: float = 80.0            # pinning (coercivity) parameter [A/m]
    c: float = 0.3             # reversibility
    alpha: float = 2e-4        # inter-domain coupling

    def as_array(self):
        return np.array([self.Ms, self.a, self.k, self.c, self.alpha])


@njit(cache=True)
def _lang(x):
    if abs(x) < 1e-4:
        return x / 3.0 - x ** 3 / 45.0
    return 1.0 / math.tanh(x) - 1.0 / x


@njit(cache=True)
def _dlang(x):
    if abs(x) < 1e-4:
        return 1.0 / 3.0 - x * x / 15.0
    s = math.sinh(x)
    return 1.0 / (x * x) - 1.0 / (s * s)


@njit(cache=True)
def _ja_dMdH(H, M, delta, p):
    Ms, a, k, c, alpha = p[0], p[1], p[2], p[3], p[4]
    He = H + alpha * M
    Man = Ms * _lang(He / a)
    dMan_dHe = Ms / a * _dlang(He / a)
    diff = Man - M
    if diff * delta > 0.0:
        irr = diff / (delta * k - alpha * diff)
    else:
        irr = 0.0                       # no irreversible change against the pinning force
    # reversible part: dMan/dH = dMan/dHe * (1 + alpha dM/dH) -> solved explicitly
    num = (1.0 - c) * irr + c * dMan_dHe
    den = 1.0 - c * alpha * dMan_dHe
    return num / den


@njit(cache=True)
def _dM_dNI(NI, M, delta, p, l_core, gap, r):
    """dM/d(NI) along the circuit constraint N I = H l + r g (H + M)."""
    H = (NI - r * gap * M) / (l_core + r * gap)
    chi = _ja_dMdH(H, M, delta, p)
    if chi < 0.0:
        chi = 0.0
    return chi / (l_core + r * gap * (1.0 + chi)), chi


@njit(cache=True)
def _circuit_path(NI_seq, H0, M0, p, l_core, gap, r, max_dH):
    """Integrate the magnetic circuit along a sequence of ampere-turns.
    N I = H l + H_gap g,  H_gap = r (H + M).  M is integrated as an ODE in the
    ampere-turns (classical RK4, H always taken from the circuit equation), with
    sub-steps chosen such that |dH| < max_dH - the result is independent of how
    finely the current ramp is sampled.  Returns (H, M, H_gap) at every point of
    NI_seq and the final state."""
    n = NI_seq.shape[0]
    Hs = np.empty(n)
    Ms_ = np.empty(n)
    Hg = np.empty(n)
    M = M0
    NI_prev = NI_seq[0] if n > 0 else 0.0
    for i in range(n):
        dNI = NI_seq[i] - NI_prev
        if dNI != 0.0:
            delta = 1.0 if dNI > 0 else -1.0
            # dH/dNI = 1/(l + r g (1+chi)) <= 1/(l + r g): bound for the sub-step count
            nsub = int(abs(dNI) / (l_core + r * gap) / max_dH) + 1
            if nsub > 200000:
                nsub = 200000
            h = dNI / nsub
            x = NI_prev
            for _ in range(nsub):
                k1, c1 = _dM_dNI(x, M, delta, p, l_core, gap, r)
                k2, c2 = _dM_dNI(x + 0.5 * h, M + 0.5 * h * k1, delta, p, l_core, gap, r)
                k3, c3 = _dM_dNI(x + 0.5 * h, M + 0.5 * h * k2, delta, p, l_core, gap, r)
                k4, c4 = _dM_dNI(x + h, M + h * k3, delta, p, l_core, gap, r)
                M = M + h * (k1 + 2 * k2 + 2 * k3 + k4) / 6.0
                x = x + h
        NI_prev = NI_seq[i]
        H = (NI_seq[i] - r * gap * M) / (l_core + r * gap)
        Hs[i] = H
        Ms_[i] = M
        Hg[i] = r * (H + M)
    H = (NI_prev - r * gap * M) / (l_core + r * gap)
    return Hs, Ms_, Hg, H, M


@dataclass
class HystereticLens:
    """Coil current -> Glaser peak field of a magnetic lens with a hysteretic
    iron circuit.  ``turns`` coil turns, ``l_core`` mean iron path length,
    ``gap`` pole-piece gap, ``area_ratio`` = core cross-section / gap
    cross-section (flux concentration in the pole tips), ``half_width`` the
    Glaser half width a of the lens model."""
    element: Optional[Element]
    turns: float
    half_width: float
    l_core: float = 0.20
    gap: float = 5e-3
    area_ratio: float = 2.0
    ja: JilesAtherton = field(default_factory=JilesAtherton)
    current: float = 0.0
    H: float = 0.0
    M: float = 0.0
    polarity: float = 1.0
    log_t: List[float] = field(default_factory=list)
    log_I: List[float] = field(default_factory=list)
    log_B: List[float] = field(default_factory=list)
    max_dH: float = 2.0

    # ---------------------------------------------------------------------------- physics
    def _B0(self, Hgap):
        return self.polarity * MU0 * Hgap * self.gap / (math.pi * self.half_width)

    def ideal_B0(self, I):
        """Field of an ideal (infinitely permeable, hysteresis-free) yoke."""
        return self.polarity * MU0 * self.turns * I / (math.pi * self.half_width)

    def path(self, currents: Sequence[float], record: bool = True) -> np.ndarray:
        """Drive the coil through the currents (A) in this order; returns B0 [T]
        after each step and updates the element (if any)."""
        I = np.concatenate([[self.current], np.asarray(currents, float)])
        Hs, Ms_, Hg, H, M = _circuit_path(I * self.turns, self.H, self.M, self.ja.as_array(), self.l_core,
                                          self.gap, self.area_ratio, self.max_dH)
        self.H, self.M, self.current = float(H), float(M), float(I[-1])
        B = np.array([self._B0(h) for h in Hg[1:]])
        if record:
            t0 = self.log_t[-1] + 1 if self.log_t else 0
            self.log_t += list(t0 + np.arange(len(B)))
            self.log_I += list(I[1:])
            self.log_B += list(B)
        self.apply()
        return B

    def set_current(self, I: float, ramp_steps: int = 20) -> float:
        """Ramp linearly to current I (A); returns the new peak field B0 [T]."""
        return float(self.path(np.linspace(self.current, I, ramp_steps + 1)[1:])[-1])

    @property
    def B0(self) -> float:
        return self._B0(self.area_ratio * (self.H + self.M))

    def apply(self):
        if self.element is not None:
            self.element.params["peak_field"] = self.B0

    def normalize(self, I_max: float, cycles: int = 3, end: Optional[float] = None, steps: int = 200):
        """Lens normalisation: cycles between +I_max and 0 (unipolar SEM supplies;
        set ``bipolar`` style by passing negative values in a custom path), ending
        at ``end`` (default 0) on the descending branch."""
        seq = []
        for _ in range(cycles):
            seq += list(np.linspace(self.current if not seq else 0.0, I_max, steps))
            seq += list(np.linspace(I_max, 0.0, steps))
        if end is not None and end != 0.0:
            seq += list(np.linspace(0.0, end, steps))
        self.path(seq)

    def demagnetize(self, I_max: float, n: int = 30, steps: int = 60):
        """Degaussing: alternating currents with decaying amplitude -> M ~ 0."""
        seq = []
        cur = self.current
        for i in range(n):
            A = I_max * (1 - i / n)
            for target in (A, -A):
                seq += list(np.linspace(cur, target, steps))
                cur = target
        seq += list(np.linspace(cur, 0.0, steps))
        self.path(seq)

    def loop(self, I_max: float, n: int = 400, cycles: int = 2) -> Tuple[np.ndarray, np.ndarray]:
        """Major loop +I_max -> -I_max -> +I_max (bipolar) recorded after ``cycles``-1
        conditioning cycles.  Returns (I, B0) of the last cycle."""
        up = np.linspace(-I_max, I_max, n)
        dn = up[::-1]
        self.path(np.linspace(self.current, I_max, n), record=False)
        for _ in range(cycles - 1):
            self.path(np.concatenate([dn, up]), record=False)
        I = np.concatenate([dn, up])
        B = self.path(I, record=False)
        return I, B

    def nominal_current(self, B0_target: float, I_max: float, n: int = 2000) -> float:
        """Calibration of the control software: current for B0_target on the
        ascending branch after a normalisation (computed on a copy; the lens state
        is not changed)."""
        cp = self.copy(element=None)
        cp.normalize(I_max)
        I = np.linspace(0.0, I_max, n)
        B = cp.path(I, record=False)
        return float(np.interp(abs(B0_target), np.abs(B), I))

    def copy(self, element="same"):
        c = HystereticLens(self.element if element == "same" else element, self.turns, self.half_width, self.l_core,
                           self.gap, self.area_ratio, self.ja, self.current, self.H, self.M, self.polarity,
                           max_dH=self.max_dH)
        return c

    def remanent_field(self, I_max: float) -> float:
        cp = self.copy(element=None)
        cp.normalize(I_max)
        return cp.B0


# =============================================================================
# aperture drive with backlash and limited repeatability
# =============================================================================
@dataclass
class AxisState:
    position: float = 0.0          # actual position [m]
    target: float = 0.0
    last_dir: float = 1.0          # direction of the last approach (+1 / -1)
    drift: float = 0.0             # accumulated random-walk drift [m]


class ApertureDrive:
    """x/y drive of an aperture (strip).  ``holes`` maps hole index -> (x, y)
    nominal positions of the hole centres relative to the optical axis when the
    strip is at its reference position, ``diameters`` the hole diameters.

    Parameters (SI): ``backlash`` (b, per axis), ``repeatability`` (sigma per
    axis), ``hole_errors`` (fixed sigma of the hole-position calibration),
    ``drift_per_move`` (sigma of the random-walk drift step per move), ``anti_backlash`` (approach
    always from the negative side with an overshoot of 2 b)."""

    def __init__(self, element: Element, holes: Dict[int, Tuple[float, float]], diameters: Dict[int, float],
                 backlash=(2e-6, 2e-6), repeatability=(0.3e-6, 0.3e-6), hole_errors: float = 0.0,
                 drift_per_move=(0.0, 0.0), anti_backlash: bool = False, seed: int = 0):
        self.element = element
        self.holes = {int(k): np.asarray(v, float) for k, v in holes.items()}
        self.diameters = {int(k): float(v) for k, v in diameters.items()}
        self.backlash = np.asarray(backlash, float)
        self.repeatability = np.asarray(repeatability, float)
        self.drift = np.asarray(drift_per_move, float)
        self.anti_backlash = anti_backlash
        self.rng = np.random.default_rng(seed)
        self.hole_error = {k: self.rng.normal(0, hole_errors, 2) if hole_errors else np.zeros(2) for k in self.holes}
        self.axes = [AxisState(), AxisState()]
        self.stage = np.zeros(2)          # commanded stage coordinate (strip position)
        self.hole = None
        self.n_moves = 0
        self.log: List[Dict] = []
        self.z = element.z

    def _move_axis(self, i: int, target: float):
        """Move one axis.  The positions are calibrated for an approach from the
        negative side (direction +1); an approach from the positive side stops
        one backlash b further up.  Every real move adds the repeatability scatter
        (sigma) and one step of the slow random-walk drift (thermal creep,
        ``drift_per_move`` per move).  Commands to the current target are no-ops."""
        ax = self.axes[i]
        if target == ax.target and self.n_moves > 0:
            return
        b = self.backlash[i]
        if self.anti_backlash:
            # overshoot 2 b below the target, then approach in + direction
            direction = 1.0
        else:
            direction = np.sign(target - ax.target) if target != ax.target else ax.last_dir
        ax.last_dir = direction
        ax.target = target
        ax.drift += self.rng.normal(0, self.drift[i]) if self.drift[i] else 0.0
        ax.position = target + 0.5 * b * (1.0 - direction) + self.rng.normal(0, self.repeatability[i]) + ax.drift

    def move_to(self, hole: int, offset=(0.0, 0.0)) -> np.ndarray:
        """Select ``hole`` (strip moved so that the nominal hole centre is at
        ``offset`` from the axis).  Returns the actual aperture centre (x, y)."""
        nominal = self.holes[hole]
        stage_target = np.asarray(offset, float) - nominal   # stage coordinate that centres the hole
        for i in range(2):
            self._move_axis(i, stage_target[i])
        self.n_moves += 1
        self.hole = hole
        actual_stage = np.array([self.axes[0].position, self.axes[1].position])
        centre = actual_stage + nominal + self.hole_error[hole]
        self.apply(centre, self.diameters[hole])
        self.log.append(dict(move=self.n_moves, hole=hole, target=np.asarray(offset, float), centre=centre.copy(),
                             direction=np.array([a.last_dir for a in self.axes])))
        return centre

    def apply(self, centre, diameter):
        e = self.element
        e.center = np.array([centre[0], centre[1], e.center[2]])
        e.params["diameter"] = diameter

    @property
    def centre(self):
        return self.element.center[:2].copy()


# =============================================================================
# configuration I/O
# =============================================================================
def _ja_from(g: Dict) -> JilesAtherton:
    j = JilesAtherton()
    for k in ("Ms", "a", "k", "c", "alpha"):
        if k in g:
            setattr(j, k, float(field_value(g[k])))
    return j


def attach_imperfections(scope: Microscope, seed: int = 0) -> Dict[str, object]:
    """Create ``HystereticLens`` objects for every lens with an
    ``optics_model/hysteresis`` group and ``ApertureDrive`` objects for every
    aperture with ``positioner_x``/``positioner_y`` (NXpositioner) groups."""
    out = {}
    for e in scope.elements:
        g = get_path(scope.tree, e.path)
        om = g.get("optics_model", {}) if isinstance(g, dict) else {}
        hy = om.get("hysteresis") if isinstance(om, dict) else None
        if is_group(hy) and e.model == "glaser":
            lens = HystereticLens(e, turns=float(field_value(hy.get("turns"), default=1000)),
                                  half_width=e.params["half_width"],
                                  l_core=float(field_value(hy.get("core_length"), default=0.2)),
                                  gap=float(field_value(hy.get("gap"), default=5e-3)),
                                  area_ratio=float(field_value(hy.get("area_ratio"), default=2.0)),
                                  ja=_ja_from(hy), polarity=1.0 if (e.strength or 1.0) >= 0 else -1.0)
            out[e.name] = lens
        px, py = g.get("positioner_x"), g.get("positioner_y")
        if e.model == "aperture" and is_group(px) and is_group(py):
            holes_g = g.get("holes", {})
            holes, diam = {}, {}
            if is_group(holes_g):
                for k, h in holes_g.items():
                    if is_group(h):
                        idx = int(field_value(h.get("index")))
                        holes[idx] = np.ravel(field_value(h.get("position")))[:2]
                        diam[idx] = float(np.ravel(field_value(h.get("diameter")))[0])
            if not holes:
                holes, diam = {0: np.zeros(2)}, {0: e.params.get("diameter", 30e-6)}
            out[e.name] = ApertureDrive(
                e, holes, diam,
                backlash=(field_value(px.get("backlash"), default=2e-6), field_value(py.get("backlash"), default=2e-6)),
                repeatability=(field_value(px.get("repeatability"), default=0.3e-6),
                               field_value(py.get("repeatability"), default=0.3e-6)),
                hole_errors=float(field_value(holes_g.get("calibration_error"), default=0.0)) if is_group(holes_g) else 0.0,
                drift_per_move=(field_value(px.get("drift_per_move"), default=0.0),
                                field_value(py.get("drift_per_move"), default=0.0)),
                anti_backlash=bool(field_value(px.get("anti_backlash"), default=False)), seed=seed)
    return out


def imperfections_to_tree(scope: Microscope, objs: Dict[str, object]):
    """Write current states and histories back into the NeXus tree:
    lens ``current`` and NXlog ``current_log`` / ``field_log``; positioner
    ``value`` / ``target_value`` and NXlog ``position_log`` of the drives."""
    for name, o in objs.items():
        e = scope.element(name)
        g = get_path(scope.tree, e.path)
        if isinstance(o, HystereticLens):
            set_field(g, "current", o.current, "A")
            hy = g["optics_model"]["hysteresis"]
            set_field(hy, "magnetization", o.M, "A/m")
            set_field(hy, "core_field_H", o.H, "A/m")
            if o.log_t:
                g["current_log"] = {"@NX_class": "NXlog", "time": {"value": np.asarray(o.log_t, float), "@units": "1",
                                                                  "@description": "step index"},
                                    "value": {"value": np.asarray(o.log_I), "@units": "A"},
                                    "description": "coil current history (emtwin.Imperfections)"}
                g["field_log"] = {"@NX_class": "NXlog", "time": {"value": np.asarray(o.log_t, float), "@units": "1"},
                                  "value": {"value": np.asarray(o.log_B), "@units": "T"},
                                  "description": "Glaser peak field from the Jiles-Atherton iron model"}
        elif isinstance(o, ApertureDrive):
            for i, ax in enumerate(("positioner_x", "positioner_y")):
                set_field(g[ax], "value", float(o.axes[i].position), "m")
                set_field(g[ax], "target_value", float(o.axes[i].target), "m")
            if o.log:
                C = np.array([l["centre"] for l in o.log])
                T = np.array([l["target"] for l in o.log])
                g["position_log"] = {"@NX_class": "NXlog", "time": {"value": np.arange(len(C), dtype=float),
                                                                    "@units": "1", "@description": "move index"},
                                     "value": {"value": C, "@units": "m", "@description": "actual aperture centre (x, y)"},
                                     "target": {"value": T, "@units": "m"},
                                     "hole": np.array([l["hole"] for l in o.log]),
                                     "description": "aperture drive history (emtwin.Imperfections)"}
    return scope.tree
