"""
DisplayConfig - diagrams of a configured electron-optical column
==================================================================

Builds on the drawing engine ported from the MATLAB scripts (``tem_diagram``:
depth-sorted translucent ``Scene``, ``lens``, ``ball``, ``draw_deflector``,
``draw_plane``, ``fill_polygon``) and adds glyphs for every element type that
the configuration files can contain:

=====================  =========================================================
element model          glyph
=====================  =========================================================
source                 emitter tip (cone) + virtual source point
glaser (magnetic)      translucent field ellipsoid inside an iron yoke (colour =
                       polarity / excitation)
einzel                 three ring electrodes (centre electrode coloured by sign)
electrostatic_steps    ring electrodes at every step + liner tube (beam booster,
                       accelerator)
multipole order 1      double-rod deflector coil (``draw_deflector``)
multipole order m > 1  2m pole pieces around the axis, N/S colouring (stigmator,
                       hexapoles of the Cs corrector, ...)
wien_filter            monochromator: E-field plates (red/blue) and magnet poles
thin_prism             imaging energy filter: sector magnet + slit (unfolded axis)
aperture / slit        metal disc with hole / slot
sample                 crystal lattice (hexagonal for 2D materials, MoS2 colours)
detector               pixelated sensor
corrector (group)      translucent housing around its members
=====================  =========================================================

The column is drawn **schematically along z** (``Layout``): every element
gets its own slot, gaps grow logarithmically with the true distance, so a
2.6 m TEM and a 0.35 m SEM both fit on one page; the true z of every element
is printed in the 2-D view.  Traced rays from ``RaySim`` are mapped with the
same z-layout and an ``asinh`` compression of the transverse coordinate
(crossovers stay crossovers, a 1 nm probe and a 1 mm beam are both visible).

Main functions: ``draw_column`` (3-D), ``draw_column_2d`` (side view with
labels and true positions), ``plot_rays_true_scale`` (r(z) in physical
units), ``display_rays`` (rays for the diagram from a RaySim instance).
"""
from __future__ import annotations

import math
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np
import matplotlib.pyplot as plt
from matplotlib import patches

from .tem_diagram import (Scene, lens, ball, draw_deflector, draw_plane, fill_polygon, new_figure, COLORS)
from .MicroscopeBuilder import Microscope, Element

ECOL = dict(
    yoke=(0.30, 0.30, 0.34), lens_pos=(0.20, 0.38, 1.00), lens_neg=(0.55, 0.25, 0.95),
    electrode=(0.72, 0.62, 0.30), electrode_pos=(0.90, 0.25, 0.20), electrode_neg=(0.20, 0.35, 0.90),
    pole_n=(0.85, 0.20, 0.20), pole_s=(0.20, 0.30, 0.85), pole_off=(0.55, 0.55, 0.58),
    aperture=(0.35, 0.33, 0.30), wien_e_pos=(0.90, 0.25, 0.20), wien_e_neg=(0.20, 0.35, 0.90),
    wien_b=(0.45, 0.45, 0.48), prism=(0.25, 0.55, 0.45), housing=(0.55, 0.60, 0.70),
    source=(0.55, 0.55, 0.60), detector=(0.10, 0.10, 0.12), grid=(0.75, 0.75, 0.80),
    beam=(1.00, 0.84, 0.15), imaging=(0.93, 0.22, 0.20), mo=(0.55, 0.35, 0.75), s=(0.95, 0.85, 0.20),
    sample=(0.65, 0.65, 0.70))

R_LENS = 2.2          # drawing radius of a lens
R_BEAM = 1.25         # drawing radius corresponding to the largest beam radius


# =============================================================================
# schematic z layout
# =============================================================================
def _glyph_height(e: Element) -> float:
    return {"glaser": 0.55, "einzel": 0.6, "electrostatic_steps": 0.2, "multipole": 0.35, "wien_filter": 0.9,
            "thin_prism": 0.9, "ideal_lens": 0.3, "aperture": 0.08, "slit": 0.08}.get(e.model, 0.3)


class Layout:
    """Monotonic map physical z [m] -> drawing coordinate Z (top = source)."""

    def __init__(self, scope: Microscope, gap0: float = 0.35, gap_log: float = 0.55, z_max: Optional[float] = None):
        keys = [(scope.source.z, 0.35, "source")]
        for e in scope.elements:
            if e.model == "electrostatic_steps":
                for zz in np.ravel(e.params["step_positions"]) + e.z:
                    keys.append((float(zz), 0.15, e.name))
            else:
                keys.append((e.z, _glyph_height(e), e.name))
        if scope.sample is not None:
            keys.append((scope.sample.z, 0.25, "sample"))
        for d in scope.detectors:
            keys.append((d.z, 0.15, d.name))
        keys.sort(key=lambda k: k[0])
        # merge keys closer than 0.2 mm
        zs, hs = [], []
        for z, h, _ in keys:
            if zs and z - zs[-1] < 2e-4:
                hs[-1] = max(hs[-1], h)
            else:
                zs.append(z)
                hs.append(h)
        zs = np.array(zs)
        hs = np.array(hs)
        Z = [0.0]
        for i in range(1, len(zs)):
            dz_mm = (zs[i] - zs[i - 1]) * 1e3
            g = max(hs[i - 1] / 2 + hs[i] / 2 + 0.12, gap0 + gap_log * math.log10(1 + dz_mm))
            Z.append(Z[-1] - g)
        self.z = zs
        self.Z = np.array(Z)
        self.top = 0.6
        self.bottom = self.Z[-1] - 0.6

    def __call__(self, z):
        z = np.asarray(z, float)
        out = np.interp(z, self.z, self.Z)
        if len(self.z) > 1:
            s0 = (self.Z[1] - self.Z[0]) / (self.z[1] - self.z[0])
            s1 = (self.Z[-1] - self.Z[-2]) / (self.z[-1] - self.z[-2])
            out = np.where(z < self.z[0], self.Z[0] + (z - self.z[0]) * s0, out)
            out = np.where(z > self.z[-1], self.Z[-1] + (z - self.z[-1]) * s1, out)
        return out


class Compress:
    """Transverse map r -> R_BEAM asinh(r/x0)/asinh(rmax/x0) (sign preserving)."""

    def __init__(self, rmax: float, dyn: float = 1e4, R: float = R_BEAM):
        self.rmax = max(rmax, 1e-15)
        self.x0 = self.rmax / dyn
        self.R = R
        self.n = math.asinh(self.rmax / self.x0)

    def __call__(self, x, y):
        r = np.hypot(x, y)
        f = np.where(r > 0, self.R * np.arcsinh(r / self.x0) / self.n / np.where(r > 0, r, 1), 0.0)
        return x * f, y * f


# =============================================================================
# 3-D glyphs
# =============================================================================
def _annulus(sc: Scene, Z, r0, r1, color, alpha=1.0, n=48, x0=0.0, y0=0.0, material="metal"):
    t = np.linspace(0, 2 * np.pi, n + 1)
    R = np.array([r0, r1])
    X = x0 + np.outer(R, np.cos(t))
    Y = y0 + np.outer(R, np.sin(t))
    sc.add_surface(X, Y, np.full_like(X, Z), color, alpha, material)


def _cylinder(sc: Scene, Z0, Z1, r, color, alpha=0.3, n=40, material="metal", x0=0.0, y0=0.0):
    t = np.linspace(0, 2 * np.pi, n + 1)
    X = x0 + r * np.outer(np.ones(2), np.cos(t))
    Y = y0 + r * np.outer(np.ones(2), np.sin(t))
    Zm = np.outer([Z0, Z1], np.ones_like(t))
    sc.add_surface(X, Y, Zm, color, alpha, material)


def _box(sc: Scene, x0, x1, y0, y1, z0, z1, color, alpha=1.0, material="metal"):
    xs, ys, zs = (x0, x1), (y0, y1), (z0, z1)
    faces = []
    for z in zs:
        faces.append([[xs[0], ys[0], z], [xs[1], ys[0], z], [xs[1], ys[1], z], [xs[0], ys[1], z]])
    for x in xs:
        faces.append([[x, ys[0], zs[0]], [x, ys[1], zs[0]], [x, ys[1], zs[1]], [x, ys[0], zs[1]]])
    for y in ys:
        faces.append([[xs[0], y, zs[0]], [xs[1], y, zs[0]], [xs[1], y, zs[1]], [xs[0], y, zs[1]]])
    sc.add_polygons(np.array(faces), color, alpha, material)


def _rotz_box(sc, ang, r0, r1, w, z0, z1, color, alpha=1.0):
    """Radial pole piece (box from radius r0 to r1, width w) rotated by ang."""
    c, s = math.cos(ang), math.sin(ang)
    pts = np.array([[r0, -w / 2], [r1, -w / 2], [r1, w / 2], [r0, w / 2]])
    P = pts @ np.array([[c, s], [-s, c]])
    faces = []
    for z in (z0, z1):
        faces.append([[P[i, 0], P[i, 1], z] for i in range(4)])
    for i in range(4):
        j = (i + 1) % 4
        faces.append([[P[i, 0], P[i, 1], z0], [P[j, 0], P[j, 1], z0], [P[j, 0], P[j, 1], z1], [P[i, 0], P[i, 1], z1]])
    sc.add_polygons(np.array(faces), color, alpha, "shiny")


def glyph_round_lens(sc: Scene, Z, e: Element, label=True):
    B = e.strength or 0.0
    col = ECOL["lens_pos"] if B >= 0 else ECOL["lens_neg"]
    strong = min(1.0, 0.35 + 0.65 * math.tanh(abs(B) / 0.5))
    lens(sc, r=R_LENS * 0.92, h=0.12 + 0.12 * strong, z0=Z, color=col, alpha=0.18 + 0.25 * strong, n=28)
    _cylinder(sc, Z - 0.25, Z + 0.25, R_LENS, ECOL["yoke"], 0.22)
    _annulus(sc, Z + 0.25, 0.35, R_LENS, ECOL["yoke"], 0.35)
    _annulus(sc, Z - 0.25, 0.35, R_LENS, ECOL["yoke"], 0.35)


def glyph_einzel(sc: Scene, Z, e: Element):
    V = e.strength or 0.0
    cmid = ECOL["electrode_pos"] if V > 0 else ECOL["electrode_neg"]
    for dz, c in ((0.22, ECOL["electrode"]), (0.0, cmid), (-0.22, ECOL["electrode"])):
        _annulus(sc, Z + dz, 0.25, R_LENS * 0.85, c, 0.85)


def glyph_steps(sc: Scene, layout: Layout, e: Element, label_side=True):
    zz = np.ravel(e.params["step_positions"]) + e.z
    dU = np.ravel(e.params["step_potentials"]) * np.ones_like(zz)
    Zs = layout(zz)
    for Zk, u in zip(Zs, dU):
        _annulus(sc, Zk, 0.3, R_LENS * 0.75, ECOL["electrode_pos"] if u > 0 else ECOL["electrode_neg"], 0.9)
    if len(Zs) > 1:
        _cylinder(sc, Zs.min(), Zs.max(), 0.32, ECOL["electrode"], 0.10)


def glyph_multipole(sc: Scene, Z, e: Element):
    m = int(e.params.get("order", 1))
    if m == 1:
        fx = e.params.get("field_x", 0.0)
        fy = e.params.get("field_y", e.params.get("pole_field", 0.0))
        scale = 1e-3
        draw_deflector(sc, width=1.4, height=0.18, z0=Z,
                       excitation=(float(np.clip(fy / scale, -1, 1)), float(np.clip(fx / scale, -1, 1))),
                       rod_length=0.7, show_lines=False)
        return
    B = e.params.get("pole_field", 0.0) or 0.0
    az = e.params.get("azimuth", 0.0)
    npole = 2 * m
    for k in range(npole):
        ang = az + (k + 0.5) * np.pi / m
        if B == 0:
            c = ECOL["pole_off"]
        else:
            c = ECOL["pole_n"] if (k % 2 == 0) == (B > 0) else ECOL["pole_s"]
        _rotz_box(sc, ang, 0.45, 1.25, 0.28, Z - 0.15, Z + 0.15, c, 0.95)
    _cylinder(sc, Z - 0.17, Z + 0.17, 1.3, ECOL["yoke"], 0.15)


def glyph_aperture(sc: Scene, Z, e: Element):
    if e.model == "slit":
        w = 0.12
        _box(sc, -1.3, -w, -1.3, 1.3, Z - 0.03, Z + 0.03, ECOL["aperture"], 0.95)
        _box(sc, w, 1.3, -1.3, 1.3, Z - 0.03, Z + 0.03, ECOL["aperture"], 0.95)
    else:
        _annulus(sc, Z, 0.1, 1.3, ECOL["aperture"], 0.95)


def glyph_wien(sc: Scene, Z, e: Element):
    h = 0.42
    _box(sc, 0.75, 0.95, -0.6, 0.6, Z - h, Z + h, ECOL["wien_e_pos"], 0.9)
    _box(sc, -0.95, -0.75, -0.6, 0.6, Z - h, Z + h, ECOL["wien_e_neg"], 0.9)
    _box(sc, -0.55, 0.55, 0.75, 1.15, Z - h, Z + h, ECOL["wien_b"], 0.9)
    _box(sc, -0.55, 0.55, -1.15, -0.75, Z - h, Z + h, ECOL["wien_b"], 0.9)
    sc.add_text(1.05, 0.0, Z + h, "E", fontsize=7, color=ECOL["wien_e_pos"])
    sc.add_text(0.0, 1.2, Z + h, "B", fontsize=7, color=(0.2, 0.2, 0.2))


def glyph_prism(sc: Scene, Z, e: Element):
    # sector magnet beside the (unfolded) axis + a bent arrow indicating the 90 deg deflection
    th = np.linspace(-np.pi / 2, 0, 16)
    R0, R1 = 0.6, 1.6
    xs_in, ys_in = R0 * np.cos(th) + 0.0, R0 * np.sin(th)
    for zz in (Z - 0.35, Z + 0.35):
        X = np.vstack([R0 * np.cos(th), R1 * np.cos(th)]) - 0.0
        Y = np.vstack([R0 * np.sin(th), R1 * np.sin(th)]) * 0.6
        sc.add_surface(X - 0.2, Y, np.full_like(X, zz), ECOL["prism"], 0.75, "metal")
    _box(sc, -1.3, 1.3, -0.15, 0.15, Z - 0.02, Z + 0.02, ECOL["prism"], 0.25)
    sc.add_line(np.r_[0, 0.0, 0.5, 1.2], np.r_[0, 0, 0, 0], np.r_[Z + 0.6, Z, Z - 0.25, Z - 0.3],
                color=ECOL["prism"], lw=1.2, ls=":")


def glyph_source(sc: Scene, Z):
    t = np.linspace(0, 2 * np.pi, 30)
    r = np.array([0.0, 0.35])
    X = np.outer(r, np.cos(t))
    Y = np.outer(r, np.sin(t))
    Zm = Z + np.outer([0.0, 0.5], np.ones_like(t))
    sc.add_surface(X, Y, Zm, ECOL["source"], 1.0, "metal")
    sc.add_points([0], [0], [Z], color="k", s=8)


def glyph_sample(sc: Scene, Z, sample, style="balls", half=1.1):
    a = 0.32
    kind = str(sample.params.get("structure", {}).get("kind", "")) if sample else ""
    formula = str(sample.params.get("chemical_formula", "")) if sample else ""
    # hexagonal lattice (honeycomb projection for 2H-MX2)
    a1 = np.array([a, 0.0])
    a2 = np.array([a / 2, a * math.sqrt(3) / 2])
    pts_m, pts_x = [], []
    for i in range(-6, 7):
        for j in range(-6, 7):
            p = i * a1 + j * a2
            q = p + (a1 + a2) / 3
            if np.all(np.abs(p) < half):
                pts_m.append(p)
            if np.all(np.abs(q) < half):
                pts_x.append(q)
    pts_m, pts_x = np.array(pts_m), np.array(pts_x)
    _box(sc, -half - 0.1, half + 0.1, -half - 0.1, half + 0.1, Z - 0.02, Z - 0.0, ECOL["sample"], 0.25, "dull")
    if style == "scatter":
        sc.add_points(pts_m[:, 0], pts_m[:, 1], np.full(len(pts_m), Z), color=ECOL["mo"], s=12)
        sc.add_points(pts_x[:, 0], pts_x[:, 1], np.full(len(pts_x), Z + 0.05), color=ECOL["s"], s=8)
        return
    for p in pts_m:
        ball(sc, 0.07, Z, p[0], p[1], ECOL["mo"], n=6)
    for p in pts_x:
        ball(sc, 0.05, Z + 0.06, p[0], p[1], ECOL["s"], n=5)
        ball(sc, 0.05, Z - 0.06, p[0], p[1], ECOL["s"], n=5)


def glyph_detector(sc: Scene, Z, det, half=1.5):
    fill_polygon(sc, half * np.array([-1, 1, 1, -1]), half * np.array([1, 1, -1, -1]), np.full(4, Z),
                 ECOL["detector"], 0.9)
    for g in np.linspace(-half, half, 9):
        sc.add_line([g, g], [-half, half], [Z + 0.005] * 2, color=ECOL["grid"], lw=0.3)
        sc.add_line([-half, half], [g, g], [Z + 0.005] * 2, color=ECOL["grid"], lw=0.3)


# =============================================================================
# rays for the diagram
# =============================================================================
def display_rays(rs, kind: str = "illumination", n_rim: int = 12, limit: Optional[str] = None,
                 theta: Optional[float] = None, n_z: int = 1500):
    """Trace a ring of rim rays (+ chief ray) for the diagram.
    kind='illumination': rays from the source filling the limiting aperture
    ``limit`` (default: first aperture).  kind='imaging': rays from the axial
    sample point with slope ``theta`` (default 10 mrad).  Returns a RaySim
    TraceResult on a dense z grid."""
    from .RaySim import Rays
    sc = rs.scope
    if kind == "illumination":
        if limit is None:
            aps = [e for e in sc.elements if e.model in ("aperture",) and (sc.sample is None or e.z < sc.sample.z)]
            limit = aps[-1].name if sc.kind == "sem" else aps[-1].name
        r = rs.point_source_rays(limit, n_grid=1, n_rim=n_rim, fill=1.0)
        r.states = np.vstack([r.states[:1], r.states[r.info["rim"]]])
        r.dE = np.zeros(len(r.states))
        r.weight = np.ones(len(r.states))
        r.u = np.vstack([r.u[:1], r.u[r.info["rim"]]])
        z0 = sc.source.z
    else:
        theta = 10e-3 if theta is None else theta
        z0 = sc.sample.z
        ang = np.linspace(0, 2 * np.pi, n_rim, endpoint=False)
        S = np.vstack([[0, 0, 0, 0], np.stack([0 * ang, 0 * ang, theta * np.cos(ang), theta * np.sin(ang)], 1)])
        r = Rays(z0, S, np.zeros(len(S)), np.ones(len(S)), np.zeros((len(S), 2)))
    zmax = max([d.z for d in sc.detectors] + [e.z for e in sc.elements])
    lay = Layout(sc)
    # z grid uniform in the drawing coordinate -> dense where the layout is stretched
    Zg = np.linspace(lay(z0), lay(zmax), n_z)
    zg = np.interp(-Zg, -lay.Z, lay.z)
    zg = np.unique(np.concatenate([zg, [e.z for e in sc.elements if e.z > z0] +
                                   ([sc.sample.z] if sc.sample and sc.sample.z > z0 else []) +
                                   [d.z for d in sc.detectors]]))
    zg = zg[(zg > z0) & (zg <= zmax)]
    return rs.trace(r, planes=[(z, "") for z in zg], apertures=False)


# =============================================================================
# 3-D column
# =============================================================================
def draw_column(scope: Microscope, traces: Sequence = (), ax=None, figsize=(5.5, 11), view=(12.0, -58.0),
                labels: bool = True, title: Optional[str] = None, beam_alpha: float = 0.32,
                sample_style: str = "balls", show_rays: bool = True, dyn: float = 3e3, zoom: float = 1.0):
    """3-D schematic of the configured column.

    ``traces``: list of RaySim TraceResults (e.g. from ``display_rays``) or
    (trace, color) tuples; each is drawn as a translucent beam envelope (rim
    rays) plus the rim rays themselves."""
    lay = Layout(scope)
    new = ax is None
    fig, ax = new_figure(figsize, ax)
    if new:
        p = ax.get_position()
        ax.set_position([p.x0, 0.0, p.width, 0.955])
    sc = Scene()
    # --- housing of correctors / monochromators (groups with several members)
    groups: Dict[str, List[Element]] = {}
    for e in scope.elements:
        if e.parent:
            groups.setdefault(e.parent, []).append(e)
    for g, mem in groups.items():
        Zs = lay([m.z for m in mem])
        if len(mem) >= 3:
            _box(sc, -R_LENS - 0.35, R_LENS + 0.35, -R_LENS - 0.35, R_LENS + 0.35, Zs.min() - 0.45, Zs.max() + 0.45,
                 ECOL["housing"], 0.06, "flat")
            if labels:
                sc.add_text(-R_LENS - 0.4, 0, (Zs.min() + Zs.max()) / 2, g.replace("_", " ") + " ", fontsize=7,
                            ha="right", va="center", color=(0.3, 0.3, 0.45), rotation=90)
    # --- elements
    glyph_source(sc, lay(scope.source.z))
    if labels:
        sc.add_text(R_LENS + 0.3, 0, lay(scope.source.z), f"source ({scope.source.emitter})", fontsize=7, va="center")
    for e in scope.elements:
        Z = float(lay(e.z))
        if e.model == "glaser":
            glyph_round_lens(sc, Z, e)
        elif e.model == "einzel":
            glyph_einzel(sc, Z, e)
        elif e.model == "electrostatic_steps":
            glyph_steps(sc, lay, e)
        elif e.model == "multipole":
            glyph_multipole(sc, Z, e)
        elif e.model in ("aperture", "slit"):
            glyph_aperture(sc, Z, e)
        elif e.model == "wien_filter":
            glyph_wien(sc, Z, e)
        elif e.model == "thin_prism":
            glyph_prism(sc, Z, e)
        elif e.model == "ideal_lens":
            lens(sc, r=R_LENS * 0.8, h=0.08, z0=Z, color=(0.4, 0.7, 0.4), alpha=0.35)
        if labels:
            lab = e.geometry.get("label", e.name) if isinstance(e.geometry, dict) else e.name
            sc.add_text(R_LENS + 0.3, 0, Z, str(lab), fontsize=6.5, va="center")
    if scope.sample is not None:
        Z = float(lay(scope.sample.z))
        glyph_sample(sc, Z, scope.sample, sample_style)
        if labels:
            sc.add_text(R_LENS + 0.3, 0, Z, f"specimen ({scope.sample.params.get('chemical_formula', '')})",
                        fontsize=7, va="center", color=(0.35, 0.2, 0.5))
    for d in scope.detectors:
        Z = float(lay(d.z))
        glyph_detector(sc, Z, d)
        if labels:
            sc.add_text(R_LENS + 0.3, 0, Z, d.name.replace("_", " "), fontsize=7, va="center")
    # --- beams
    if show_rays and traces:
        tl = [(t if isinstance(t, tuple) else (t, None)) for t in traces]
        for k, (tr, col) in enumerate(tl):
            P = tr.states[:, 1:, :2]
            cp = Compress(float(np.nanmax(np.hypot(P[..., 0], P[..., 1]))), dyn)
            col = col or (ECOL["beam"] if k == 0 else ECOL["imaging"])
            Zr = lay(tr.z)
            X, Y = cp(tr.states[:, 1:, 0], tr.states[:, 1:, 1])
            ok = np.all(np.isfinite(X), 1)
            Xs = np.hstack([X, X[:, :1]])[ok]
            Ys = np.hstack([Y, Y[:, :1]])[ok]
            Zs = np.repeat(Zr[ok, None], Xs.shape[1], 1)
            sc.add_surface(Xs, Ys, Zs, col, beam_alpha, "beam")
            for j in range(0, X.shape[1], max(1, X.shape[1] // 4)):
                sc.add_line(X[ok, j], Y[ok, j], Zr[ok], color=tuple(0.7 * np.array(col)), lw=0.5)
    sc.add_line([0, 0], [0, 0], [lay.bottom, lay.top], color="k", ls="-.", lw=0.5)
    sc.render(ax, *view)
    xm = R_LENS + 0.6
    ax.set_xlim(-xm, xm)
    ax.set_ylim(-xm, xm)
    ax.set_zlim(lay.bottom, lay.top + 0.3)
    ax.set_box_aspect((2 * xm, 2 * xm, lay.top + 0.3 - lay.bottom), zoom=zoom)
    ax.set_proj_type("ortho")
    ax.view_init(*view)
    ax.set_axis_off()
    fig.suptitle(title if title is not None else scope.name, fontsize=10, y=0.995)
    return fig, ax, lay


# =============================================================================
# 2-D side view with true positions
# =============================================================================
def draw_column_2d(scope: Microscope, traces: Sequence = (), ax=None, figsize=(7.5, 11), title: Optional[str] = None,
                   dyn: float = 3e3, show_z: bool = True):
    """Side view (x-z section) of the schematic column with element glyphs,
    names, true z positions and the rays (asinh-compressed x)."""
    lay = Layout(scope)
    if ax is None:
        fig, ax = plt.subplots(figsize=figsize)
    else:
        fig = ax.figure
    W = R_LENS

    def rect(x, z, w, h, **kw):
        ax.add_patch(patches.Rectangle((x, z - h / 2), w, h, **kw))

    groups: Dict[str, List[Element]] = {}
    for e in scope.elements:
        if e.parent:
            groups.setdefault(e.parent, []).append(e)
    for g, mem in groups.items():
        Zs = lay([m.z for m in mem])
        if len(mem) >= 2:
            ax.add_patch(patches.FancyBboxPatch((-W - 0.45, Zs.min() - 0.45), 2 * W + 0.9, Zs.max() - Zs.min() + 0.9,
                                                boxstyle="round,pad=0.02", fc=(0.9, 0.92, 0.97), ec=(0.6, 0.65, 0.8),
                                                lw=0.8, zorder=0))
            ax.text(-W - 0.5, (Zs.min() + Zs.max()) / 2, g.replace("_", " "), rotation=90, ha="right", va="center",
                    fontsize=7, color=(0.35, 0.35, 0.55))
    Zs0 = lay(scope.source.z)
    ax.add_patch(patches.Polygon([[-0.25, Zs0 + 0.45], [0.25, Zs0 + 0.45], [0, Zs0]], fc=ECOL["source"], ec="k", lw=0.5))
    items = [(scope.source.z, f"source ({scope.source.emitter}, {scope.source.beam_energy / 1e3:g} keV)")]
    for e in scope.elements:
        Z = float(lay(e.z))
        if e.model == "glaser":
            c = ECOL["lens_pos"] if (e.strength or 0) >= 0 else ECOL["lens_neg"]
            for s in (-1, 1):
                rect(s * W if s < 0 else 0.35, Z, W - 0.35, 0.5, fc=ECOL["yoke"], ec="k", lw=0.4, alpha=0.5)
                ax.add_patch(patches.Ellipse((s * 0.9, Z), 1.3, 0.35, fc=c, alpha=0.35, ec=c))
        elif e.model == "einzel":
            for dz in (0.22, 0, -0.22):
                for s in (-1, 1):
                    rect(s * W if s < 0 else 0.25, Z + dz, W - 0.25, 0.05,
                         fc=ECOL["electrode_neg"] if (dz == 0 and (e.strength or 0) < 0) else ECOL["electrode"])
        elif e.model == "electrostatic_steps":
            zz = lay(np.ravel(e.params["step_positions"]) + e.z)
            for zk, u in zip(zz, np.ravel(e.params["step_potentials"]) * np.ones(len(zz))):
                for s in (-1, 1):
                    rect(s * 0.75 * W if s < 0 else 0.3, zk, 0.75 * W - 0.3, 0.05,
                         fc=ECOL["electrode_pos"] if u > 0 else ECOL["electrode_neg"])
            if len(zz) > 1:
                ax.plot([-0.32, -0.32], [zz.min(), zz.max()], color=ECOL["electrode"], lw=0.6, alpha=0.5)
                ax.plot([0.32, 0.32], [zz.min(), zz.max()], color=ECOL["electrode"], lw=0.6, alpha=0.5)
        elif e.model == "multipole":
            m = int(e.params.get("order", 1))
            on = (e.params.get("pole_field", 0) or e.params.get("field_x", 0) or e.params.get("field_y", 0))
            c = ECOL["pole_n"] if on else ECOL["pole_off"]
            for s in (-1, 1):
                rect(s * 1.25 if s < 0 else 0.45, Z, 0.8, 0.28, fc=c, ec="k", lw=0.3,
                     hatch="////" if m == 3 else ("xx" if m == 2 else None))
        elif e.model in ("aperture", "slit"):
            for s in (-1, 1):
                rect(s * 1.3 if s < 0 else 0.1, Z, 1.2, 0.06, fc=ECOL["aperture"])
        elif e.model == "wien_filter":
            rect(-0.95, Z, 0.2, 0.8, fc=ECOL["wien_e_neg"])
            rect(0.75, Z, 0.2, 0.8, fc=ECOL["wien_e_pos"])
            rect(-0.55, Z, 1.1, 0.8, fc=ECOL["wien_b"], alpha=0.25)
        elif e.model == "thin_prism":
            ax.add_patch(patches.Wedge((0.0, Z + 0.4), 1.5, 270, 360, width=0.9, fc=ECOL["prism"], alpha=0.6))
        elif e.model == "ideal_lens":
            ax.add_patch(patches.Ellipse((0, Z), 2 * W * 0.8, 0.12, fc=(0.4, 0.7, 0.4), alpha=0.5))
        lab = e.geometry.get("label", e.name) if isinstance(e.geometry, dict) else e.name
        items.append((e.z, str(lab)))
    if scope.sample is not None:
        Z = float(lay(scope.sample.z))
        ax.plot([-1.2, 1.2], [Z, Z], color=ECOL["mo"], lw=2.5)
        items.append((scope.sample.z, f"specimen ({scope.sample.params.get('chemical_formula', '')})"))
    for d in scope.detectors:
        Z = float(lay(d.z))
        rect(-1.5, Z, 3.0, 0.08, fc=ECOL["detector"])
        items.append((d.z, d.name.replace("_", " ")))
    # labels with true z
    for z, lab in items:
        Z = float(lay(z))
        s = f"{lab}" + (f"   z = {z * 1e3:.1f} mm" if show_z else "")
        ax.text(W + 0.25, Z, s, fontsize=6.5, va="center")
    # rays
    if traces:
        tl = [(t if isinstance(t, tuple) else (t, None)) for t in traces]
        for k, (tr, col) in enumerate(tl):
            col = col or (ECOL["beam"] if k == 0 else ECOL["imaging"])
            Zr = lay(tr.z)
            r = np.hypot(tr.states[:, 1:, 0] - tr.states[:, :1, 0], tr.states[:, 1:, 1] - tr.states[:, :1, 1])
            cp = Compress(float(np.nanmax(r)), dyn)
            with np.errstate(all="ignore"):
                env = np.where(np.all(np.isnan(r), 1), np.nan, np.nanmax(np.where(np.isnan(r), -np.inf, r), 1))
            E, _ = cp(env, 0 * env)
            ax.fill_betweenx(Zr, -E, E, color=col, alpha=0.18, lw=0)
            for j in (0, r.shape[1] // 4):
                s_ = signed_radius(r[:, j])
                Xj, _ = cp(s_, 0 * s_)
                ax.plot(Xj, Zr, color=tuple(0.8 * np.array(col)), lw=0.7)
                ax.plot(-Xj, Zr, color=tuple(0.8 * np.array(col)), lw=0.7)
    ax.axvline(0, color="k", lw=0.4, ls="-.")
    ax.set_xlim(-W - 1.2, W + 5.5)
    ax.set_ylim(lay.bottom, lay.top + 0.3)
    ax.set_aspect("equal")
    ax.axis("off")
    ax.set_title(title if title is not None else f"{scope.name} - schematic (z not to scale)", fontsize=9)
    return fig, ax, lay


def signed_radius(r: np.ndarray, rel: float = 2e-2) -> np.ndarray:
    """Meridional (Larmor-frame) height of a ray from its radial distance r(z):
    the sign flips at every crossover, i.e. at local minima of r that are
    much smaller than the neighbouring maxima."""
    r = np.asarray(r, float)
    s = np.ones_like(r)
    sign = 1.0
    n = len(r)
    for i in range(1, n - 1):
        if np.isfinite(r[i]) and r[i] <= r[i - 1] and r[i] < r[i + 1]:
            lo, hi = max(0, i - 200), min(n, i + 200)
            loc = np.nanmax(r[lo:hi])
            if r[i] < rel * loc:
                sign = -sign
        s[i] = sign
    s[-1] = sign
    return r * s


def plot_rays_true_scale(scope: Microscope, traces: Sequence, ax=None, figsize=(10, 4), log: bool = True,
                         zrange=None, rs=None):
    """Radial distance of the rim rays vs the true z (mm), with element positions
    (and the on-axis B_z(z) and potential if a RaySim ``rs`` is given)."""
    if ax is None:
        fig, ax = plt.subplots(figsize=figsize)
    else:
        fig = ax.figure
    for k, t in enumerate(traces):
        tr, col = (t if isinstance(t, tuple) else (t, None))
        col = col or (ECOL["beam"] if k == 0 else ECOL["imaging"])
        r = np.hypot(tr.states[:, 1:, 0], tr.states[:, 1:, 1])
        ax.plot(tr.z * 1e3, r * 1e6, color=tuple(0.85 * np.array(col)), lw=0.6)
    if log:
        ax.set_yscale("log")
    for e in scope.elements:
        ax.axvline(e.z * 1e3, color="0.85", lw=0.6, zorder=0)
    if scope.sample is not None:
        ax.axvline(scope.sample.z * 1e3, color=ECOL["mo"], lw=1)
    for d in scope.detectors:
        ax.axvline(d.z * 1e3, color="k", lw=1)
    ax.set_xlabel("z (true scale) [mm]")
    ax.set_ylabel("ray distance from axis [um]")
    if zrange is not None:
        ax.set_xlim(*np.asarray(zrange) * 1e3)
    if rs is not None:
        z = np.linspace(*(ax.get_xlim()), 2000) * 1e-3
        a2 = ax.twinx()
        a2.plot(z * 1e3, rs.axial_field(z) * 1e3, color="C0", lw=0.8, alpha=0.6)
        a2.set_ylabel("B_z on axis [mT]", color="C0")
    return fig, ax
