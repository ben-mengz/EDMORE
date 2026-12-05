"""
tem_diagram.py
==============

3-D schematic ray diagrams of a (scanning) transmission electron microscope,
ported from a set of MATLAB scripts (``microscope.m``, ``microscopeSimple.m``,
``microscopeSimpleTEM.m``, ``microscopeSimpleDiffractionOnly.m``, ``lens.m``,
``ball.m``, ``drawBox.m``, ``drawDeflector.m``, ``drawPlane.m``,
``animatePED.m``, ``drawInline*.m``).

Overview
--------
* **Drawing primitives** – :func:`lens`, :func:`ball`, :func:`draw_box`,
  :func:`draw_deflector`, :func:`draw_plane`, :func:`fill_polygon`.  They add
  shaded polygons to a :class:`Scene`; the scene is rendered into a single
  depth-sorted ``Poly3DCollection`` so that the translucent lenses and beams
  overlap correctly (matplotlib only sorts faces *within* one collection).
* **Paraxial ray engine** – the column is a list of thin :class:`Lens`,
  :class:`Deflector`, :class:`AberrationPlane`, :class:`SampleElement` and
  :class:`DetectorElement` objects held by a :class:`Setup`.  A point source
  (the gun crossover) emits a cone of rays; the envelope of the cone is traced
  through the column (exactly what the MATLAB code did with its
  "extrapolate back to the focal plane" construction).  At the specimen a copy
  of the bundle is tilted by each Bragg angle to produce the diffracted beams.
* **Physics layer** – relativistic electron wavelength, Bragg angles
  (``lambda/d``), convergence angles in mrad.  Real angles are tiny compared
  with the schematic column, so all angles are multiplied by a single
  exaggeration factor ``angle_scale`` (drawing slope per rad).  Because
  paraxial optics is linear, this is the same as stretching the transverse
  coordinates: *ratios* such as convergence angle / Bragg angle (and hence
  CBED disk overlap) are shown correctly.  Distances along z are schematic.
* **Presets** – :func:`tem_setup` (condenser + objective pre-field + specimen
  + objective + projector, diffraction or imaging mode) and
  :func:`condenser_objective_setup` (no lenses below the specimen), plus the
  MATLAB-equivalent :func:`legacy_setup`.
* **Cross sections** – :func:`cross_section` / :func:`plot_cross_section`
  Monte-Carlo trace a filled beam (finite source size, uniformly filled
  illumination aperture) and histogram the electron distribution in any
  horizontal plane ``z = const``.
* **MATLAB-style wrappers** – :func:`microscope`, :func:`microscope_simple`,
  :func:`microscope_simple_tem`, :func:`microscope_simple_diffraction_only`,
  :func:`animate_ped`, :func:`draw_inline_diffraction`,
  :func:`draw_inline_diffraction_simple`, :func:`draw_inline_holography`.

Coordinates: z is the optic axis, the electron source is at the top (large z)
and electrons travel towards negative z.  A ray is described by its position
(x, y) and its slope (sx, sy) = dx/d(-z), i.e. the change of x per unit of
distance travelled downwards.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple, Union

import numpy as np
import matplotlib.pyplot as plt
from matplotlib import cm
from mpl_toolkits.mplot3d.art3d import Poly3DCollection

__all__ = [
    # physics
    "electron_wavelength", "electron_wavelength_pm", "scattering_angle_mrad",
    "square_reflections", "hexagonal_reflections",
    # primitives
    "Scene", "lens", "ball", "draw_box", "draw_deflector", "draw_plane",
    "fill_polygon", "draw_sample_lattice",
    # optics
    "Lens", "Deflector", "AberrationPlane", "SampleElement", "DetectorElement",
    "Setup", "Trace", "thin_lens_f",
    # presets
    "tem_setup", "condenser_objective_setup", "legacy_setup",
    # drawing
    "new_figure", "draw_microscope", "matlab_view",
    # cross sections
    "CrossSection", "cross_section", "plot_cross_section", "plot_cross_sections",
    # MATLAB-style wrappers
    "microscope", "microscope_simple", "microscope_simple_tem",
    "microscope_simple_diffraction_only", "animate_ped",
    "draw_inline_diffraction", "draw_inline_diffraction_simple",
    "draw_inline_holography",
]

# =============================================================================
# Physics helpers
# =============================================================================
_H = 6.62607015e-34        # Planck constant  [J s]
_ME = 9.1093837015e-31     # electron mass    [kg]
_QE = 1.602176634e-19      # elementary charge [C]
_C = 299792458.0           # speed of light   [m/s]


def electron_wavelength(kV: float) -> float:
    """Relativistic electron wavelength in metres for an acceleration voltage in kV."""
    V = kV * 1e3
    return _H / math.sqrt(2 * _ME * _QE * V * (1 + _QE * V / (2 * _ME * _C ** 2)))


def electron_wavelength_pm(kV: float) -> float:
    """Relativistic electron wavelength in picometres."""
    return electron_wavelength(kV) * 1e12


def scattering_angle_mrad(d_spacing_A: float, kV: float) -> float:
    """Scattering angle 2*theta_B ~ lambda/d (small-angle) in mrad for a lattice
    spacing ``d_spacing_A`` in Angstrom."""
    return 1e3 * electron_wavelength(kV) / (d_spacing_A * 1e-10)


def square_reflections(angle_mrad: float, rotation_deg: float = 0.0) -> List[Tuple[float, float]]:
    """Four reflections (+-g_x, +-g_y) - the arrangement used in the MATLAB code."""
    r = math.radians(rotation_deg)
    out = []
    for phi in (math.pi, 0.0, -math.pi / 2, math.pi / 2):       # -x, +x, -y, +y
        out.append((angle_mrad * math.cos(phi + r), angle_mrad * math.sin(phi + r)))
    return out


def hexagonal_reflections(angle_mrad: float, rotation_deg: float = 0.0) -> List[Tuple[float, float]]:
    """Six first-order reflections of a hexagonal lattice (e.g. MoS2 {100})."""
    r = math.radians(rotation_deg)
    return [(angle_mrad * math.cos(r + k * math.pi / 3),
             angle_mrad * math.sin(r + k * math.pi / 3)) for k in range(6)]


# =============================================================================
# Colours (after MATLAB's 'jet' colormap with caxis([0 2]) as used originally)
# =============================================================================
COLORS = dict(
    lens=(0.20, 0.38, 1.00),
    beam=(1.00, 0.84, 0.15),
    diffracted=(0.93, 0.22, 0.20),
    atom_outer=(0.55, 0.85, 0.30),
    atom_center=(1.00, 0.60, 0.05),
    sample_box=(0.65, 0.65, 0.70),
    detector=(0.08, 0.08, 0.08),
    spot=(0.00, 0.70, 0.00),
    plane=(0.55, 0.55, 0.55),
)

_MATERIALS = {
    #            ambient diffuse specular shininess
    "metal":    (0.35, 0.60, 0.55, 25.0),
    "shiny":    (0.35, 0.60, 0.80, 40.0),
    "dull":     (0.45, 0.55, 0.05, 5.0),
    "beam":     (0.80, 0.30, 0.10, 10.0),
    "lens":     (0.80, 0.30, 0.35, 20.0),
    "flat":     (1.00, 0.00, 0.00, 1.0),
}


def matlab_view(az: float, el: float) -> Tuple[float, float]:
    """Convert a MATLAB ``view([az, el])`` into matplotlib ``(elev, azim)``."""
    return el, az - 90.0


# =============================================================================
# Scene: collects polygons from all primitives and renders them depth-sorted
# =============================================================================
class Scene:
    """Container for 3-D polygons, lines, points and texts.

    All polygons end up in *one* ``Poly3DCollection`` so that matplotlib's
    painter's-algorithm sorts every face against every other face, which
    gives a far better rendering of translucent, interpenetrating objects
    than separate ``plot_surface`` calls.
    """

    def __init__(self):
        self._groups = []    # dicts: verts (n,k,3), rgb, alpha, material
        self.lines = []      # (x, y, z, kwargs)
        self.points = []     # (x, y, z, kwargs)
        self.texts = []      # (x, y, z, s, kwargs)

    # -- adding geometry ------------------------------------------------------
    def add_polygons(self, verts, color, alpha=1.0, material="dull"):
        verts = np.asarray(verts, dtype=float)
        if verts.ndim == 2:
            verts = verts[None]
        if len(verts):
            self._groups.append(dict(verts=verts, rgb=np.array(color[:3], float),
                                     alpha=float(alpha), material=material))

    def add_surface(self, X, Y, Z, color, alpha=1.0, material="dull", drop_degenerate=True):
        """Add a gridded surface (like MATLAB ``surf``) as quadrilaterals."""
        P = np.stack([np.asarray(X, float), np.asarray(Y, float), np.asarray(Z, float)], -1)
        quads = np.stack([P[:-1, :-1], P[:-1, 1:], P[1:, 1:], P[1:, :-1]], axis=2)
        quads = quads.reshape(-1, 4, 3)
        if drop_degenerate:
            d1 = quads[:, 2] - quads[:, 0]
            d2 = quads[:, 3] - quads[:, 1]
            area = np.linalg.norm(np.cross(d1, d2), axis=1)
            quads = quads[area > 1e-12]
        self.add_polygons(quads, color, alpha, material)

    def add_line(self, x, y, z, **kw):
        self.lines.append((np.asarray(x, float), np.asarray(y, float), np.asarray(z, float), kw))

    def add_points(self, x, y, z, **kw):
        self.points.append((np.asarray(x, float), np.asarray(y, float), np.asarray(z, float), kw))

    def add_text(self, x, y, z, s, **kw):
        self.texts.append((x, y, z, s, kw))

    # -- rendering ------------------------------------------------------------
    @staticmethod
    def _normals(verts):
        # Newell's method, vectorised for (n, k, 3)
        v = verts
        w = np.roll(v, -1, axis=1)
        n = np.stack([np.sum((v[..., 1] - w[..., 1]) * (v[..., 2] + w[..., 2]), axis=1),
                      np.sum((v[..., 2] - w[..., 2]) * (v[..., 0] + w[..., 0]), axis=1),
                      np.sum((v[..., 0] - w[..., 0]) * (v[..., 1] + w[..., 1]), axis=1)], -1)
        norm = np.linalg.norm(n, axis=1, keepdims=True)
        norm[norm == 0] = 1
        return n / norm

    def render(self, ax, elev=10.0, azim=-60.0, light_offset=(0.6, 0.35), aspect=None):
        """Render everything into the 3-D axes ``ax``.  ``aspect`` is the
        (x, y, z) box-aspect used to shade faces in display proportions."""
        e, a = np.radians(elev), np.radians(azim)
        cam = np.array([np.cos(e) * np.cos(a), np.cos(e) * np.sin(a), np.sin(e)])
        right = np.array([-np.sin(a), np.cos(a), 0.0])
        up = np.cross(right, cam)
        light = cam + light_offset[0] * right + light_offset[1] * up   # 'camlight right'
        light /= np.linalg.norm(light)
        half = cam + light
        half /= np.linalg.norm(half)

        all_verts, all_cols = [], []
        for g in self._groups:
            verts = g["verts"]
            n = self._normals(verts)
            n *= np.sign(n @ cam + 1e-12)[:, None]          # two-sided lighting
            ka, kd, ks, sh = _MATERIALS.get(g["material"], _MATERIALS["dull"])
            diff = np.clip(n @ light, 0, 1)
            spec = np.clip(n @ half, 0, 1) ** sh
            rgb = g["rgb"][None, :] * (ka + kd * diff)[:, None] + ks * spec[:, None]
            rgba = np.concatenate([np.clip(rgb, 0, 1), np.full((len(verts), 1), g["alpha"])], 1)
            all_verts.extend(list(verts))
            all_cols.append(rgba)
        ax.computed_zorder = False
        if all_verts:
            coll = Poly3DCollection(all_verts, facecolors=np.concatenate(all_cols),
                                    edgecolors="none", linewidths=0.0)
            coll.set_zorder(1)
            ax.add_collection3d(coll)
        for x, y, z, kw in self.lines:
            kw = dict(kw)
            kw.setdefault("zorder", 3)
            ax.plot(x, y, z, **kw)
        for x, y, z, kw in self.points:
            kw = dict(kw)
            kw.setdefault("zorder", 4)
            kw.setdefault("depthshade", False)
            ax.scatter(x, y, z, **kw)
        for x, y, z, s, kw in self.texts:
            kw = dict(kw)
            kw.setdefault("zorder", 5)
            ax.text(x, y, z, s, **kw)
        return ax


# =============================================================================
# Drawing primitives (ports of lens.m, ball.m, drawBox.m, drawDeflector.m,
# drawPlane.m and MATLAB's fill3)
# =============================================================================
def _ellipsoid(xc, yc, zc, rx, ry, rz, n):
    u = np.linspace(0, 2 * np.pi, n + 1)
    v = np.linspace(0, np.pi, n + 1)
    X = xc + rx * np.outer(np.sin(v), np.cos(u))
    Y = yc + ry * np.outer(np.sin(v), np.sin(u))
    Z = zc + rz * np.outer(np.cos(v), np.ones_like(u))
    return X, Y, Z


def lens(scene: Scene, r: float = 3.0, h: float = 0.3, z0: float = 0.0,
         color=None, alpha: float = 0.3, n: int = 30, x0: float = 0.0, y0: float = 0.0):
    """Translucent flat ellipsoid representing a magnetic lens (``lens.m``)."""
    X, Y, Z = _ellipsoid(x0, y0, z0, r, r, h, n)
    scene.add_surface(X, Y, Z, color or COLORS["lens"], alpha, "lens")


def ball(scene: Scene, r: float = 3.0, z0: float = 0.0, x: float = 0.0, y: float = 0.0,
         color=None, alpha: float = 1.0, n: int = 10):
    """Opaque shaded sphere, used for the atoms of the specimen (``ball.m``)."""
    X, Y, Z = _ellipsoid(x, y, z0, r, r, r, n)
    scene.add_surface(X, Y, Z, color or COLORS["atom_outer"], alpha, "metal")


def draw_box(scene: Scene, width, height, depth, x0=0.0, y0=0.0, z0=0.0,
             color=None, alpha=0.7):
    """Rectangular slab, e.g. a specimen (``drawBox.m``)."""
    c = color or COLORS["sample_box"]
    xs = np.array([-1, 1]) * width / 2 + x0
    ys = np.array([-1, 1]) * depth / 2 + y0
    zs = np.array([-1, 1]) * height / 2 + z0
    faces = []
    for z in zs:  # top & bottom
        faces.append([[xs[0], ys[0], z], [xs[1], ys[0], z], [xs[1], ys[1], z], [xs[0], ys[1], z]])
    for x in xs:
        faces.append([[x, ys[0], zs[0]], [x, ys[1], zs[0]], [x, ys[1], zs[1]], [x, ys[0], zs[1]]])
    for y in ys:
        faces.append([[xs[0], y, zs[0]], [xs[1], y, zs[0]], [xs[1], y, zs[1]], [xs[0], y, zs[1]]])
    scene.add_polygons(np.array(faces), c, alpha, "dull")


def _excitation_color(e: float):
    """MATLAB used C = 1 + excitation with jet and caxis([0 2])."""
    return cm.jet(float(np.clip((1 + e) / 2, 0, 1)))[:3]


def draw_deflector(scene: Scene, width: float, height: float, z0: float,
                   excitation=(0.0, 0.0), alpha: float = 0.9, n: int = 20,
                   rod_length: float = 1.0, show_lines: bool = True):
    """Four cylindrical pole pieces of a double deflector coil (``drawDeflector.m``).

    ``excitation`` = (ex, ey) colours the x-rods and y-rods (jet colormap,
    0 -> green, +1 -> dark red, -1 -> dark blue).
    """
    R = height / 2
    phi = np.linspace(0, 2 * np.pi, n + 1)
    t = np.array([0.0, rod_length])
    ca, sa = R * np.cos(phi), R * np.sin(phi)
    cx, cy = _excitation_color(excitation[0]), _excitation_color(excitation[1])
    for sgn in (+1, -1):
        # rods along x
        X = sgn * (width / 2 + t[:, None]) * np.ones_like(phi)[None]
        Y = np.ones_like(t)[:, None] * ca[None]
        Z = z0 + np.ones_like(t)[:, None] * sa[None]
        scene.add_surface(X, Y, Z, cx, alpha, "shiny")
        # rods along y
        scene.add_surface(Y, X, Z, cy, alpha, "shiny")
    if show_lines:
        L = width / 2 + rod_length
        scene.add_line([-L, L], [0, 0], [z0, z0], color="k", ls="-.", lw=0.8)
        scene.add_line([0, 0], [-L, L], [z0, z0], color="k", ls="-.", lw=0.8)


def draw_plane(scene: Scene, width: float, depth: float, z0: float, color=None,
               alpha: float = 0.8, x0: float = 0.0, y0: float = 0.0):
    """Horizontal rectangle, e.g. a detector or a marked plane (``drawPlane.m``)."""
    c = color if color is not None else COLORS["plane"]
    if np.isscalar(c):
        c = (c, c, c)
    v = np.array([[x0 - width / 2, y0 - depth / 2, z0], [x0 + width / 2, y0 - depth / 2, z0],
                  [x0 + width / 2, y0 + depth / 2, z0], [x0 - width / 2, y0 + depth / 2, z0]])
    scene.add_polygons(v, c, alpha, "flat")


def fill_polygon(scene: Scene, x, y, z, color, alpha=1.0, edgecolor=None, linewidth=1.0):
    """Filled planar polygon (MATLAB ``fill3``), optionally outlined."""
    v = np.stack([np.asarray(x, float), np.asarray(y, float), np.asarray(z, float)], -1)
    scene.add_polygons(v, color, alpha, "flat")
    if edgecolor is not None:
        scene.add_line(np.r_[v[:, 0], v[0, 0]], np.r_[v[:, 1], v[0, 1]], np.r_[v[:, 2], v[0, 2]],
                       color=edgecolor, lw=linewidth)


def draw_sample_lattice(scene: Scene, z0=0.0, half_width=2.0, spacing=0.5, layer_sep=0.3,
                        radius=0.1, shift=(0.0, 0.0), style="balls", colors=None, n=8):
    """Three-layer crystal (outer layers green, centre layer orange) as in
    ``microscopeSimple*.m``.  ``style`` = 'balls' (shaded spheres) or
    'scatter' (fast markers)."""
    c_out, c_mid = colors or (COLORS["atom_outer"], COLORS["atom_center"])
    g = np.arange(-half_width, half_width + 1e-9, spacing)
    GX, GY = np.meshgrid(g + shift[0], g + shift[1])
    if style == "scatter":
        for dz, c, s in ((-layer_sep, c_out, 14), (0, c_mid, 18), (layer_sep, c_out, 14)):
            scene.add_points(GX.ravel(), GY.ravel(), np.full(GX.size, z0 + dz),
                             color=c, s=s, edgecolors="k", linewidths=0.2, depthshade=True)
        return
    for x, y in zip(GX.ravel(), GY.ravel()):
        ball(scene, radius, z0 - layer_sep, x, y, c_out, n=n)
        ball(scene, radius, z0, x, y, c_mid, n=n)
        ball(scene, radius, z0 + layer_sep, x, y, c_out, n=n)


# =============================================================================
# Optical elements
# =============================================================================
def thin_lens_f(z_lens: float, z_object: float, z_image: float) -> float:
    """Focal length of a thin lens at ``z_lens`` imaging the plane ``z_object``
    onto ``z_image`` (object above, image below are positive distances;
    ``+-inf`` allowed; virtual objects/images are fine)."""
    inv_a = 0.0 if np.isinf(z_object) else 1.0 / (z_object - z_lens)
    inv_b = 0.0 if np.isinf(z_image) else 1.0 / (z_lens - z_image)
    p = inv_a + inv_b
    return np.inf if abs(p) < 1e-15 else 1.0 / p


def _image_z(z_lens: float, f: float, z_object: float) -> float:
    """z of the image of ``z_object`` formed by a thin lens (inf possible)."""
    inv_a = 0.0 if np.isinf(z_object) else 1.0 / (z_object - z_lens)
    p = (0.0 if np.isinf(f) else 1.0 / f) - inv_a
    return -np.inf if abs(p) < 1e-15 else z_lens - 1.0 / p


@dataclass
class Element:
    z: float
    name: str = ""
    draw: bool = True

    def apply(self, x, y, sx, sy, kicks, linear=False):
        return sx, sy


@dataclass
class Lens(Element):
    """Thin round lens: slope -> slope - r/f (- Cs r^2 r if ``cs`` != 0)."""
    f: float = np.inf
    radius: float = 3.0
    thickness: float = 0.25
    cs: float = 0.0
    alpha: float = 0.35
    label: Optional[str] = None

    def apply(self, x, y, sx, sy, kicks, linear=False):
        p = 0.0 if np.isinf(self.f) else 1.0 / self.f
        sx = sx - p * x
        sy = sy - p * y
        if self.cs and not linear:
            r2 = x * x + y * y
            sx = sx - self.cs * r2 * x
            sy = sy - self.cs * r2 * y
        return sx, sy


@dataclass
class AberrationPlane(Element):
    """Radial slope kick -Cs r^3 at a given plane (how the MATLAB code modelled
    Cs of the objective pre-field / post-field)."""
    cs: float = 0.0
    draw: bool = False

    def apply(self, x, y, sx, sy, kicks, linear=False):
        if self.cs and not linear:
            r2 = x * x + y * y
            sx = sx - self.cs * r2 * x
            sy = sy - self.cs * r2 * y
        return sx, sy


@dataclass
class Deflector(Element):
    """Beam deflector: adds a constant slope (kick).  The kick of a given trace
    is looked up by ``name`` in the kick dictionary of that trace."""
    width: float = 6.0
    height: float = 0.8

    def apply(self, x, y, sx, sy, kicks, linear=False):
        k = kicks.get(self.name, (0.0, 0.0))
        return sx + k[0], sy + k[1]


@dataclass
class SampleElement(Element):
    style: str = "balls"          # 'balls' | 'scatter' | 'box' | 'none'
    shift: Tuple[float, float] = (0.0, 0.0)


@dataclass
class DetectorElement(Element):
    size: float = 0.0             # half width of the drawn detector (0: none)


# =============================================================================
# Setup (a configured column) and Trace (result of tracing it)
# =============================================================================
@dataclass
class Setup:
    """A configured microscope column.

    Parameters
    ----------
    elements : list of Element
    z_source, z_sample, z_bottom : float
        Source (gun crossover) height, specimen plane and lowest plane drawn
        (normally the detector).
    source_slope : float
        Half-opening slope of the cone emitted by the source (drawing units).
    reflections : list of (sx, sy)
        Extra slope given to each diffracted beam at the specimen.
    angle_scale : float
        Drawing slope per radian (angle exaggeration).  Used to convert mrad.
    """
    elements: List[Element]
    z_source: float
    z_sample: float
    z_bottom: float
    source_slope: float
    reflections: List[Tuple[float, float]] = field(default_factory=list)
    reflection_weights: Optional[List[float]] = None
    angle_scale: float = 1.0
    kV: Optional[float] = None
    ellipticity: float = 1.0
    n_azimuth: int = 48
    tilt_deflectors: Tuple[str, str] = ("T1", "T2")
    descan_deflectors: Tuple[str, str] = ("S1", "S2")
    style: Dict = field(default_factory=dict)
    title: str = ""
    info: Dict = field(default_factory=dict)
    aperture_z: Optional[float] = None   # plane of the illumination-limiting aperture (default: C2)

    # -- helpers ---------------------------------------------------------------
    def element(self, name):
        for e in self.elements:
            if e.name == name:
                return e
        return None

    def mrad_to_slope(self, v):
        return np.asarray(v, float) * 1e-3 * self.angle_scale

    def slope_to_mrad(self, v):
        return np.asarray(v, float) * 1e3 / self.angle_scale

    @property
    def reflections_mrad(self):
        return [tuple(self.slope_to_mrad(g)) for g in self.reflections]

    # -- core propagation ------------------------------------------------------
    def _propagate(self, state, z_from, z_to, kicks=None, record=None, linear=False):
        """Propagate rays from ``z_from`` down to ``z_to``.  Elements with
        z_to <= z < z_from are applied.  Returns the final state and the
        positions (X, Y) at the ``record`` planes (shape (len(record), N))."""
        kicks = kicks or {}
        x, y, sx, sy = [np.array(a, float, copy=True) for a in state]
        ev = [(e.z, 1, e) for e in self.elements if z_to <= e.z < z_from]
        rec = [] if record is None else list(record)
        ev += [(zr, 0, i) for i, zr in enumerate(rec)]
        ev.sort(key=lambda t: (-t[0], t[1]))
        X = np.empty((len(rec),) + x.shape)
        Y = np.empty_like(X)
        zc = z_from
        for zev, kind, obj in ev:
            d = zc - zev
            x = x + sx * d
            y = y + sy * d
            zc = zev
            if kind == 0:
                X[obj] = x
                Y[obj] = y
            else:
                sx, sy = obj.apply(x, y, sx, sy, kicks, linear)
        d = zc - z_to
        x = x + sx * d
        y = y + sy * d
        return (x, y, sx, sy), X, Y

    def transfer_matrix(self, z_from, z_to):
        """Paraxial 2x2 ray matrix [[A, B], [C, D]] from ``z_from`` to ``z_to``
        (x_out = A x + B s, s_out = C x + D s); deflectors off, Cs ignored."""
        st = (np.array([1.0, 0.0]), np.zeros(2), np.array([0.0, 1.0]), np.zeros(2))
        (x, _, s, _), _, _ = self._propagate(st, z_from, z_to, {}, linear=True)
        return np.array([[x[0], x[1]], [s[0], s[1]]])

    # -- deflector settings ------------------------------------------------------
    def solve_kicks(self, beam_tilt=(0.0, 0.0), beam_shift=(0.0, 0.0),
                    diff_shift=(0.0, 0.0), descan=0.0):
        """Deflector kicks (slopes) producing a pure ``beam_tilt`` (slope at the
        specimen, pivot point on the specimen) and a pure ``beam_shift``
        (drawing units at the specimen).  ``diff_shift`` is an additional kick
        of the post-specimen pair (S1 = +k, S2 = -k).  ``descan`` in [0, 1]
        cancels that fraction of the central-beam displacement on the detector
        (1 = full descan as in PED)."""
        kicks = {}
        bt = np.asarray(beam_tilt, float)
        bs = np.asarray(beam_shift, float)
        n1, n2 = self.tilt_deflectors
        e1, e2 = self.element(n1), self.element(n2)
        if (np.any(bt) or np.any(bs)) and e1 is not None and e2 is not None:
            L12 = e1.z - e2.z
            (A, B), (Cc, D) = self.transfer_matrix(e2.z, self.z_sample)
            a = np.zeros(2)
            b = np.zeros(2)
            if np.any(bt):
                bt_ = -(A * L12 + B) / B if abs(B) > 1e-12 else -1.0
                tau1 = Cc * L12 + D * (1 + bt_)
                a += bt / tau1
                b += bt_ * bt / tau1
            if np.any(bs):
                bs_ = -(Cc * L12 + D) / D if abs(D) > 1e-12 else -1.0
                sig1 = A * L12 + B * (1 + bs_)
                a += bs / sig1
                b += bs_ * bs / sig1
            kicks[n1] = tuple(a)
            kicks[n2] = tuple(b)
        m1, m2 = self.descan_deflectors
        f1, f2 = self.element(m1), self.element(m2)
        if f1 is not None and f2 is not None:
            k = np.asarray(diff_shift, float).copy()
            if descan:
                chief = (np.zeros(1), np.zeros(1), np.zeros(1), np.zeros(1))
                (xd, yd, _, _), _, _ = self._propagate(chief, self.z_source, self.z_bottom, kicks)
                unit = (np.zeros(1), np.zeros(1), np.ones(1), np.zeros(1))
                (u, _, _, _), _, _ = self._propagate(unit, f1.z, self.z_bottom, {m2: (-1.0, 0.0)})
                if abs(u[0]) > 1e-12:
                    k += -descan * np.array([xd[0], yd[0]]) / u[0]
            if np.any(k):
                kicks[m1] = tuple(k)
                kicks[m2] = tuple(-k)
        return kicks

    # -- rows for the beam surfaces ----------------------------------------------
    def _rows(self, state, z_from, z_to, kicks, per_unit=4.0):
        planes = sorted({z_from, z_to} | {e.z for e in self.elements if z_to < e.z < z_from},
                        reverse=True)
        zs = [z_from]
        st = state
        for za, zb in zip(planes[:-1], planes[1:]):
            x, y, sx, sy = st
            L = za - zb
            n = max(2, int(math.ceil(L * per_unit)))
            ts = list(np.linspace(0, L, n + 1)[1:])
            px, py = x - x.mean(), y - y.mean()
            dx, dy = sx - sx.mean(), sy - sy.mean()
            den = np.sum(dx * dx + dy * dy)
            if den > 0:
                t = -np.sum(px * dx + py * dy) / den
                if 1e-6 < t < L - 1e-6:
                    ts.append(t)
            zs += [za - t for t in sorted(ts)]
            st, _, _ = self._propagate(st, za, zb, kicks)
        return np.array(zs)

    def _ring(self):
        phi = np.linspace(0, 2 * np.pi, self.n_azimuth + 1)
        s = self.source_slope
        z = np.zeros_like(phi)
        return (z, z.copy(), s * np.cos(phi) / self.ellipticity, s * np.sin(phi))

    # -- tracing -------------------------------------------------------------------
    def trace(self, beam_tilt=(0.0, 0.0), beam_shift=(0.0, 0.0), diff_shift=(0.0, 0.0),
              descan=0.0, beam_tilt_mrad=None, show_diffracted=True) -> "Trace":
        """Trace the beam envelope (central + diffracted beams).

        ``beam_tilt`` is a slope in drawing units; alternatively give
        ``beam_tilt_mrad`` (real angle in mrad, converted with ``angle_scale``).
        """
        if beam_tilt_mrad is not None:
            beam_tilt = tuple(self.mrad_to_slope(beam_tilt_mrad))
        kicks = self.solve_kicks(beam_tilt, beam_shift, diff_shift, descan)
        ring = self._ring()
        surfaces = []
        # central beam, source -> bottom
        zs = self._rows(ring, self.z_source, self.z_bottom, kicks)
        _, X, Y = self._propagate(ring, self.z_source, self.z_bottom, kicks, record=zs)
        surfaces.append(dict(kind="central", X=X, Y=Y, Z=np.repeat(zs[:, None], X.shape[1], 1),
                             g=(0.0, 0.0)))
        # state at the specimen
        st_s, _, _ = self._propagate(ring, self.z_source, self.z_sample, kicks)
        chief = (np.zeros(1), np.zeros(1), np.zeros(1), np.zeros(1))
        ch_s, _, _ = self._propagate(chief, self.z_source, self.z_sample, kicks)
        ch_d, _, _ = self._propagate(ch_s, self.z_sample, self.z_bottom, kicks)
        scan = [[ch_d[0][0], ch_d[1][0], self.z_bottom]]
        refl = self.reflections if show_diffracted else []
        for g in refl:
            st = (st_s[0], st_s[1], st_s[2] + g[0], st_s[3] + g[1])
            zs_d = self._rows(st, self.z_sample, self.z_bottom, kicks)
            _, Xd, Yd = self._propagate(st, self.z_sample, self.z_bottom, kicks, record=zs_d)
            surfaces.append(dict(kind="diffracted", X=Xd, Y=Yd,
                                 Z=np.repeat(zs_d[:, None], Xd.shape[1], 1), g=tuple(g)))
            c = (ch_s[0], ch_s[1], ch_s[2] + g[0], ch_s[3] + g[1])
            cd, _, _ = self._propagate(c, self.z_sample, self.z_bottom, kicks)
            scan.append([cd[0][0], cd[1][0], self.z_bottom])
        return Trace(self, kicks, surfaces, np.array(scan), dict(beam_tilt=beam_tilt,
                     beam_shift=beam_shift, diff_shift=diff_shift, descan=descan))

    # -- ray-bundle helpers -----------------------------------------------------------
    def envelope_at(self, z, kicks=None):
        """Positions (x, y) of the envelope rays of the central beam at plane z."""
        ring = self._ring()
        _, X, Y = self._propagate(ring, self.z_source, min(z, self.z_source), kicks or {},
                                  record=[z])
        return X[0], Y[0]

    def plane_info(self, z) -> Dict:
        """Characterise the plane z: 'crossover', 'illumination', 'specimen',
        'diffraction plane' (camera length), 'image plane' (magnification) or
        'intermediate plane', from the paraxial ray matrices."""
        tol = 1e-3
        if abs(z - self.z_sample) < 1e-9:
            return dict(kind="specimen", text="specimen plane")
        if z > self.z_sample:
            (A, B), _ = self.transfer_matrix(self.z_source, z)
            r = abs(B) * self.source_slope
            if abs(B) < tol:
                return dict(kind="crossover", text="crossover (image of the source)")
            return dict(kind="illumination", text=f"illumination, beam radius {r:.2f}")
        (A, B), _ = self.transfer_matrix(self.z_sample, z)
        if abs(A) < tol * max(abs(B), 1.0):
            L = B * self.angle_scale * 1e-3        # drawing units per mrad
            return dict(kind="diffraction", text="diffraction plane", units_per_mrad=L)
        if abs(B) < tol:
            return dict(kind="image", text=f"image plane, M = {A:+.2f}", magnification=A)
        (_, Bs), _ = self.transfer_matrix(self.z_source, self.z_sample)
        if abs(Bs) < tol:          # probe focused on the specimen -> pattern of angles
            L = B * self.angle_scale * 1e-3
            return dict(kind="far-field", units_per_mrad=L,
                        text="far-field diffraction (probe focused on specimen)")
        return dict(kind="intermediate", text=f"defocused plane (A={A:+.2f}, B={B:+.2f})")

    def key_planes(self) -> List[Dict]:
        """Exact positions of crossovers (above the specimen), diffraction
        planes and image planes (below the specimen) plus specimen and detector."""
        out = [dict(z=self.z_sample, kind="specimen")]
        # crossovers of the illumination (marginal ray from the on-axis source)
        def roots(state, z0, z1, which):
            planes = sorted({z0, z1} | {e.z for e in self.elements if z1 < e.z < z0}, reverse=True)
            st = state
            res = []
            for za, zb in zip(planes[:-1], planes[1:]):
                x, s = st[0][which], st[2][which]
                L = za - zb
                if abs(s) > 1e-14:
                    t = -x / s
                    if 1e-9 < t <= L + 1e-9:
                        res.append(za - t)
                st, _, _ = self._propagate(st, za, zb, {}, linear=True)
            return res
        marg = (np.zeros(1), np.zeros(1), np.ones(1), np.zeros(1))
        for z in roots(marg, self.z_source, self.z_sample, 0):
            if z > self.z_sample + 1e-9:
                out.append(dict(z=z, kind="crossover"))
        two = (np.array([1.0, 0.0]), np.zeros(2), np.array([0.0, 1.0]), np.zeros(2))
        for z in roots(two, self.z_sample, self.z_bottom, 0):
            out.append(dict(z=z, kind="diffraction plane"))
        for z in roots(two, self.z_sample, self.z_bottom, 1):
            out.append(dict(z=z, kind="image plane"))
        out.append(dict(z=self.z_bottom, kind="detector"))
        out.sort(key=lambda d: -d["z"])
        # merge duplicates (e.g. detector == image plane)
        merged = []
        for d in out:
            if merged and abs(merged[-1]["z"] - d["z"]) < 1e-6:
                merged[-1]["kind"] += " / " + d["kind"]
            else:
                merged.append(d)
        return merged


@dataclass
class Trace:
    setup: Setup
    kicks: Dict
    surfaces: List[Dict]
    scan_points: np.ndarray          # (1 + n_reflections, 3) detector hits of chief rays
    params: Dict

    def cross_section(self, z, **kw) -> "CrossSection":
        return cross_section(self, z, **kw)


# =============================================================================
# Presets
# =============================================================================
def _standard_upper_column(z_source, z_c1, z_c2, z_t1, z_t2, z_opf, f_opf, z_crossover,
                           lens_r_cond, lens_r, h, show_deflectors):
    """C1 collimates the source; C2 focuses the crossover to z_crossover;
    the objective pre-field (OPF) lens at z_opf with focal length f_opf."""
    f_c1 = z_source - z_c1
    f_c2 = np.inf if np.isinf(z_crossover) else z_c2 - z_crossover
    return [
        Lens(z_c1, "C1", f=f_c1, radius=lens_r_cond, thickness=h, label="C1"),
        Lens(z_c2, "C2", f=f_c2, radius=lens_r_cond, thickness=h, label="C2"),
        Deflector(z_t1, "T1", draw=show_deflectors, width=6, height=0.8),
        Deflector(z_t2, "T2", draw=show_deflectors, width=6, height=0.8),
        Lens(z_opf, "OPF", f=f_opf, radius=lens_r, thickness=h, label="objective\npre-field"),
    ]


def _crossover_for_probe(z_opf, f_opf, probe_z):
    """z of the object that the OPF lens images onto ``probe_z``."""
    return _image_z_reverse(z_opf, f_opf, probe_z)


def _image_z_reverse(z_lens, f, z_image):
    inv_b = 1.0 / (z_lens - z_image)
    p = 1.0 / f - inv_b              # = 1/a
    return np.inf if abs(p) < 1e-15 else z_lens + 1.0 / p


def _scale_source(setup: Setup, convergence_slope=None, illumination_radius=None, probe_z=None):
    """Choose the source cone so that the convergence semi-angle (slope just
    above the specimen) or the parallel-beam radius takes the requested value."""
    unit = (np.zeros(1), np.zeros(1), np.ones(1), np.zeros(1))
    st, _, _ = setup._propagate(unit, setup.z_source, setup.z_sample, {}, linear=True)
    x_s, s_s = abs(st[0][0]), abs(st[2][0])
    if convergence_slope is not None and s_s > 1e-9:
        setup.source_slope = convergence_slope / s_s
    elif illumination_radius is not None and x_s > 1e-9:
        setup.source_slope = illumination_radius / x_s


def _resolve_reflections(kV, reflections_mrad, d_spacing_A, lattice, rotation_deg):
    if reflections_mrad is not None:
        return [tuple(g) for g in reflections_mrad]
    if d_spacing_A is None:
        return []
    ang = scattering_angle_mrad(d_spacing_A, kV)
    if lattice == "hexagonal":
        return hexagonal_reflections(ang, rotation_deg)
    return square_reflections(ang, rotation_deg)


def tem_setup(kV: float = 30.0, convergence_mrad: Optional[float] = 6.0,
              mode: Union[str, float] = "diffraction", d_spacing_A: Optional[float] = 2.737,
              lattice: str = "hexagonal", reflections_mrad=None, rotation_deg: float = 0.0,
              probe_defocus: float = 0.0, illumination_radius: float = 0.4,
              angle_scale: Optional[float] = None, show_deflectors: bool = False,
              sample_style: str = "balls", cs_obj: float = 0.0, n_azimuth: int = 48,
              reflection_weight: float = 0.6, **style) -> Setup:
    """Complete TEM column: C1, C2, beam-tilt deflectors, objective pre-field,
    specimen, objective (post-field), projector, descan deflectors, detector.

    Parameters
    ----------
    kV : acceleration voltage (sets the wavelength and hence the Bragg angles).
    convergence_mrad : illumination semi-angle at the specimen.  ``None`` gives
        parallel illumination with radius ``illumination_radius``.
    mode : 'diffraction' (projector images the objective back-focal plane onto
        the detector), 'imaging' (projector images the first image plane), or a
        float = MATLAB's ``diffMode`` (1 diffraction, 0 imaging, in between:
        defocused / 'in-line holography').
    d_spacing_A, lattice, rotation_deg : specimen reflections (default MoS2
        {100}, d = 2.737 A).  Or pass ``reflections_mrad`` explicitly.
    probe_defocus : height of the probe crossover above the specimen (0 = probe
        focused on the specimen).
    angle_scale : angle exaggeration (drawing slope per rad).  Default: chosen
        so the first-order reflections have a slope of ~0.5.
    """
    diff_mode = {"diffraction": 1.0, "imaging": 0.0, "image": 0.0}.get(mode, mode)
    diff_mode = float(diff_mode)
    refl = _resolve_reflections(kV, reflections_mrad, d_spacing_A, lattice, rotation_deg)
    if angle_scale is None:
        gmax = max([math.hypot(*g) for g in refl], default=0.0)
        angle_scale = 0.5 / (gmax * 1e-3) if gmax > 0 else (0.15 / (convergence_mrad * 1e-3)
                                                              if convergence_mrad else 20.0)
    z_source, z_c1, z_c2, z_t1, z_t2 = 10.0, 9.0, 8.0, 7.0, 6.0
    z_opf, f_opf, z_s = 2.5, 1.25, 0.0
    z_obj, f_obj = -2.5, 1.25
    z_proj, z_s1, z_s2, z_det = -6.0, -8.0, -9.0, -11.0
    if convergence_mrad is not None:
        z_x = _crossover_for_probe(z_opf, f_opf, z_s + probe_defocus)
    else:
        z_x = z_opf + f_opf                                   # parallel illumination
    elems = _standard_upper_column(z_source, z_c1, z_c2, z_t1, z_t2, z_opf, f_opf, z_x,
                                   3.2, 4.0, 0.25, show_deflectors)
    elems.append(SampleElement(z_s, "sample", style=sample_style))
    elems.append(Lens(z_obj, "OBJ", f=f_obj, radius=4.0, thickness=0.25, label="objective\npost-field"))
    z_bfp = z_obj - f_obj
    z_img = _image_z(z_obj, f_obj, z_s)
    if cs_obj:
        elems.append(AberrationPlane(z_bfp, "Cs_obj", cs=cs_obj))
    z_po = diff_mode * z_bfp + (1 - diff_mode) * z_img
    elems.append(Lens(z_proj, "PROJ", f=thin_lens_f(z_proj, z_po, z_det), radius=4.0,
                      thickness=0.25, label="projector"))
    elems.append(Deflector(z_s1, "S1", draw=show_deflectors, width=8, height=0.8))
    elems.append(Deflector(z_s2, "S2", draw=show_deflectors, width=8, height=0.8))
    elems.append(DetectorElement(z_det, "detector", size=style.pop("detector_size", 2.0)))
    su = Setup(elems, z_source, z_s, z_det, 1.0,
               reflections=[tuple(np.array(g) * 1e-3 * angle_scale) for g in refl],
               reflection_weights=[reflection_weight] * len(refl),
               angle_scale=angle_scale, kV=kV, n_azimuth=n_azimuth,
               title=f"TEM, {kV:g} kV, " + ("diffraction mode" if diff_mode == 1 else
                                            "imaging mode" if diff_mode == 0 else
                                            f"diff_mode = {diff_mode:g}"))
    _scale_source(su, None if convergence_mrad is None else convergence_mrad * 1e-3 * angle_scale,
                  illumination_radius)
    if convergence_mrad is not None:
        su.title += f", convergent beam ({convergence_mrad:g} mrad)"
    su.style.update(dict(sample_style=sample_style, x_max=5.0))
    su.style.update(style)
    su.info = dict(convergence_mrad=convergence_mrad, reflections_mrad=refl, diff_mode=diff_mode,
                   wavelength_pm=electron_wavelength_pm(kV))
    return su


def condenser_objective_setup(kV: float = 30.0, convergence_mrad: Optional[float] = 6.0,
                              d_spacing_A: Optional[float] = 2.737, lattice: str = "hexagonal",
                              reflections_mrad=None, rotation_deg: float = 0.0,
                              probe_defocus: float = 0.0, illumination_radius: float = 0.4,
                              z_detector: float = -8.0, angle_scale: Optional[float] = None,
                              show_deflectors: bool = False, sample_style: str = "balls",
                              n_azimuth: int = 48, reflection_weight: float = 0.6,
                              **style) -> Setup:
    """Condenser system + objective lens only (no lenses below the specimen),
    e.g. a transmission set-up in an SEM or a STEM without post-specimen
    optics: the diffraction pattern forms in the far field on the detector."""
    refl = _resolve_reflections(kV, reflections_mrad, d_spacing_A, lattice, rotation_deg)
    if angle_scale is None:
        gmax = max([math.hypot(*g) for g in refl], default=0.0)
        angle_scale = 0.5 / (gmax * 1e-3) if gmax > 0 else (0.15 / (convergence_mrad * 1e-3)
                                                              if convergence_mrad else 20.0)
    z_source, z_c1, z_c2, z_t1, z_t2 = 10.0, 9.0, 8.0, 7.0, 6.0
    z_opf, f_opf, z_s = 2.5, 1.25, 0.0
    if convergence_mrad is not None:
        z_x = _crossover_for_probe(z_opf, f_opf, z_s + probe_defocus)
    else:
        z_x = z_opf + f_opf
    elems = _standard_upper_column(z_source, z_c1, z_c2, z_t1, z_t2, z_opf, f_opf, z_x,
                                   3.2, 4.0, 0.25, show_deflectors)
    elems[-1].label = "objective"
    elems.append(SampleElement(z_s, "sample", style=sample_style))
    elems.append(Deflector(z_s + 0.4 * z_detector, "S1", draw=show_deflectors, width=8, height=0.8))
    elems.append(Deflector(z_s + 0.55 * z_detector, "S2", draw=show_deflectors, width=8, height=0.8))
    elems.append(DetectorElement(z_detector, "detector", size=style.pop("detector_size", 5.0)))
    su = Setup(elems, z_source, z_s, z_detector, 1.0,
               reflections=[tuple(np.array(g) * 1e-3 * angle_scale) for g in refl],
               reflection_weights=[reflection_weight] * len(refl),
               angle_scale=angle_scale, kV=kV, n_azimuth=n_azimuth,
               title=f"Condenser + objective only, {kV:g} kV")
    _scale_source(su, None if convergence_mrad is None else convergence_mrad * 1e-3 * angle_scale,
                  illumination_radius)
    if convergence_mrad is not None:
        su.title += f", convergent beam ({convergence_mrad:g} mrad)"
    su.style.update(dict(sample_style=sample_style, x_max=5.5))
    su.style.update(style)
    su.info = dict(convergence_mrad=convergence_mrad, reflections_mrad=refl,
                   camera_length=z_s - z_detector, wavelength_pm=electron_wavelength_pm(kV))
    return su


_LEGACY_KEYS = {"CsOPF": "cs_opf", "CsObj": "cs_obj", "diffMode": "diff_mode",
                "STEMMode": "stem_mode", "plotScanPoints": "plot_scan_points",
                "showDiffSpots": "show_diff_spots", "Nspots": "n_spots",
                "showIntermediateImage": "show_intermediate_image"}


def _legacy_params(micr_params):
    p = {}
    for k, v in (micr_params or {}).items():
        p[_LEGACY_KEYS.get(k, k)] = v
    return p


def legacy_setup(variant: str = "simple", micr_params: Optional[Dict] = None) -> Setup:
    """Columns equivalent to the original MATLAB functions.

    ``variant``: 'microscope' (microscope.m), 'simple' (microscopeSimple.m),
    'simple_tem' (microscopeSimpleTEM.m) or 'diffraction_only'
    (microscopeSimpleDiffractionOnly.m).  ``micr_params`` accepts the MATLAB
    field names (CsOPF, CsObj, diffMode, STEMMode, plotScanPoints,
    showDiffSpots, Nspots, showIntermediateImage) or their snake_case forms.

    Geometry and slopes are those of the MATLAB code (drawing units, no
    physical angles).  The only intentional difference: every lens is a true
    thin lens whose focal length is chosen to image the same planes as the
    MATLAB code, so the ray diagrams obey Liouville's theorem.
    """
    p = _legacy_params(micr_params)
    defaults = dict(cs_opf=0.0, cs_obj=0.0, diff_mode=1.0, plot_scan_points=True,
                    show_diff_spots=True, n_spots=4)
    if variant == "microscope":
        defaults.update(stem_mode=0.0, show_intermediate_image=True)
        geo = dict(z_top=10.0, z_bot=-11.0, r_c=4.0, h_c=0.3, r_opf=6.0, h_opf=0.5, r_obj=6.0,
                   h_obj=0.5, r_proj=5.0, h_proj=0.3, f_opf=1.25, a_opf=2.5, src=1.2, n_az=20,
                   sample="box", defl=True, defl_post=True, axis=True, obj=True, proj=True,
                   g=0.56, view=matlab_view(-36.5, 7), det=0.0, x_max=9.0)
    elif variant == "simple":
        defaults.update(stem_mode=0.0, show_intermediate_image=True)
        geo = dict(z_top=10.0, z_bot=-11.0, r_c=2.7, h_c=0.25, r_opf=2.7, h_opf=0.25, r_obj=2.7,
                   h_obj=0.25, r_proj=2.7, h_proj=0.25, f_opf=1.25, a_opf=2.5, src=1.2, n_az=50,
                   sample="balls", defl=False, defl_post=False, axis=False, obj=True, proj=True,
                   g=0.56, view=matlab_view(-36.5, 7), det=0.0, x_max=4.0)
    elif variant == "simple_tem":
        defaults.update(stem_mode=0.0, show_intermediate_image=False)
        geo = dict(z_top=10.0, z_bot=-11.0, r_c=3.2, h_c=0.25, r_opf=4.0, h_opf=0.25, r_obj=4.0,
                   h_obj=0.25, r_proj=4.0, h_proj=0.25, f_opf=1.5, a_opf=3.75, src=0.48, n_az=72,
                   sample="balls", defl=True, defl_post=True, axis=False, obj=True, proj=True,
                   g=0.56, view=matlab_view(-60, 13), det=1.0, x_max=6.0)
    elif variant == "diffraction_only":
        defaults.update(stem_mode=0.173, show_intermediate_image=False)
        geo = dict(z_top=10.0, z_bot=-8.0, r_c=3.2, h_c=0.25, r_opf=4.0, h_opf=0.25, r_obj=4.0,
                   h_obj=0.25, r_proj=4.0, h_proj=0.25, f_opf=1.5, a_opf=3.75, src=0.48, n_az=72,
                   sample="balls", defl=True, defl_post=False, axis=False, obj=False, proj=False,
                   g=0.28, view=matlab_view(-60, 13), det=0.0, x_max=6.0)
    else:
        raise ValueError(f"unknown variant {variant!r}")
    defaults.update(p)
    p = defaults
    z_opf, z_s, z_obj, z_proj = 2.5, 0.0, -2.5, -6.0
    f_opf = geo["f_opf"]
    z_ffp = z_opf + f_opf                    # parallel illumination
    z_conj = z_opf + geo["a_opf"]            # conjugate of the specimen (focused probe)
    t = float(p["stem_mode"])
    z_x = (1 - t) * z_ffp + t * z_conj
    elems = [Lens(9.0, "C1", f=geo["z_top"] - 9.0, radius=geo["r_c"], thickness=geo["h_c"], label="C1"),
             Lens(8.0, "C2", f=8.0 - z_x, radius=geo["r_c"], thickness=geo["h_c"], label="C2"),
             Deflector(7.0, "T1", draw=geo["defl"]), Deflector(6.0, "T2", draw=geo["defl"])]
    if p["cs_opf"]:
        elems.append(AberrationPlane(z_ffp, "Cs_opf", cs=p["cs_opf"]))
    elems.append(Lens(z_opf, "OPF", f=f_opf, radius=geo["r_opf"], thickness=geo["h_opf"],
                      label="objective\npre-field"))
    elems.append(SampleElement(z_s, "sample", style=geo["sample"]))
    z_bot = geo["z_bot"]
    if geo["obj"]:
        f_obj = 1.25
        elems.append(Lens(z_obj, "OBJ", f=f_obj, radius=geo["r_obj"], thickness=geo["h_obj"],
                          label="objective\npost-field"))
        z_bfp, z_img = z_obj - f_obj, _image_z(z_obj, f_obj, z_s)
        if p["cs_obj"]:
            elems.append(AberrationPlane(z_bfp, "Cs_obj", cs=p["cs_obj"]))
        if geo["proj"]:
            dm = float(p["diff_mode"])
            z_po = dm * z_bfp + (1 - dm) * z_img
            elems.append(Lens(z_proj, "PROJ", f=thin_lens_f(z_proj, z_po, z_bot),
                              radius=geo["r_proj"], thickness=geo["h_proj"], label="projector"))
    elems.append(Deflector(-8.0, "S1", draw=geo["defl_post"], width=8))
    elems.append(Deflector(-9.0, "S2", draw=geo["defl_post"], width=8))
    elems.append(DetectorElement(z_bot, "detector", size=geo["det"]))
    g = geo["g"]
    n = int(p["n_spots"])
    if not p["show_diff_spots"]:
        refl = []
    elif n == 1:
        refl = [(0.0, 0.0)]
    else:
        refl = [(-g, 0.0), (g, 0.0), (0.0, -g), (0.0, g)]
    su = Setup(elems, geo["z_top"], z_s, z_bot, geo["src"], reflections=refl,
               reflection_weights=[0.6] * len(refl), angle_scale=1000.0,
               n_azimuth=geo["n_az"], title=f"legacy '{variant}'")
    su.style.update(dict(sample_style=geo["sample"], x_max=geo["x_max"], view=geo["view"],
                         show_axis=geo["axis"], show_intermediate_image=p["show_intermediate_image"],
                         show_sample_spot=(variant in ("microscope", "simple")),
                         plot_scan_points=p["plot_scan_points"], labels=False,
                         beam_alpha=0.3 if variant in ("microscope", "simple") else 0.43,
                         footprint=(variant == "simple_tem")))
    return su


# =============================================================================
# Drawing a complete microscope
# =============================================================================
def new_figure(figsize=(4.5, 8.5), ax=None, ncols: int = 1):
    """Figure with borderless 3-D axes for tall, narrow column diagrams.

    matplotlib draws a 3-D axes into a *square* region, so each axes is made
    square with side = figure height and centred on its column; the parts of
    the (empty) square that stick out of the figure are simply cut off.
    With ``ncols`` > 1 a list of axes side by side is returned."""
    if ax is not None:
        return ax.figure, ax
    fig = plt.figure(figsize=figsize)
    w, h = figsize
    side = h / w                      # square side as a fraction of the figure width
    axs = []
    for i in range(ncols):
        cx = (i + 0.5) / ncols
        a = fig.add_axes([cx - side / 2, 0, side, 1], projection="3d")
        a.patch.set_alpha(0)
        axs.append(a)
    return fig, (axs[0] if ncols == 1 else axs)


def draw_microscope(setup: Union[Setup, Trace], ax=None, trace: Optional[Trace] = None,
                    beam_tilt=(0.0, 0.0), beam_shift=(0.0, 0.0), diff_shift=(0.0, 0.0),
                    descan=0.0, beam_tilt_mrad=None, scan_points=None,
                    labels: Optional[bool] = None, mark_planes: Optional[Sequence] = None,
                    title: Optional[str] = None, view: Optional[Tuple[float, float]] = None,
                    zoom: float = 1.0, figsize=(4.5, 8.5), beam_alpha: Optional[float] = None,
                    diffracted_alpha: float = 0.18, sample_style: Optional[str] = None,
                    show_axis: Optional[bool] = None, show_scan_points: Optional[bool] = None,
                    x_max: Optional[float] = None, background=None, deflector_scale: float = 1.0):
    """Draw the column and the traced beams in 3-D.

    Returns ``(ax, trace, scan_points)`` where ``scan_points`` accumulates the
    detector positions of the chief rays over successive calls (MATLAB's
    ``scanPoints``): pass the returned array back in to build up e.g. a
    precession pattern.

    ``mark_planes``: list of z values (or (z, label) tuples) drawn as grey
    translucent planes, useful to show where cross sections are taken.
    """
    if isinstance(setup, Trace):
        trace, setup = setup, setup.setup
    if trace is None:
        trace = setup.trace(beam_tilt, beam_shift, diff_shift, descan, beam_tilt_mrad)
    st = setup.style
    labels = st.get("labels", True) if labels is None else labels
    view = view or st.get("view", (8.0, -55.0))
    sample_style = sample_style or st.get("sample_style", "balls")
    show_axis = st.get("show_axis", False) if show_axis is None else show_axis
    show_scan = st.get("plot_scan_points", True) if show_scan_points is None else show_scan_points
    beam_alpha = st.get("beam_alpha", 0.35) if beam_alpha is None else beam_alpha
    x_max = x_max or st.get("x_max", 5.0)

    fig, ax = new_figure(figsize, ax)
    if background is not None:
        ax.set_facecolor(background)
        fig.set_facecolor(background)
    sc = Scene()
    z_top, z_bot = setup.z_source, setup.z_bottom

    # --- elements
    for e in setup.elements:
        if not e.draw:
            continue
        if isinstance(e, Lens):
            lens(sc, e.radius, e.thickness, e.z, alpha=e.alpha, n=28)
            if labels and e.label:
                sc.add_text(e.radius + 0.3, 0, e.z, e.label, fontsize=8, va="center")
        elif isinstance(e, Deflector):
            k = np.asarray(trace.kicks.get(e.name, (0.0, 0.0))) * deflector_scale
            draw_deflector(sc, e.width, e.height, e.z, excitation=tuple(k))
        elif isinstance(e, SampleElement):
            style = sample_style if sample_style else e.style
            if style == "box":
                draw_box(sc, 7, 0.5, 7, 0, 0, e.z)
            elif style in ("balls", "scatter"):
                draw_sample_lattice(sc, e.z, shift=e.shift, style=style)
            if labels:
                sc.add_text(2.9, 0, e.z, "specimen", fontsize=8, va="center")
        elif isinstance(e, DetectorElement) and e.size > 0:
            s = e.size
            fill_polygon(sc, s * np.array([-1, 1, 1, -1]), s * np.array([1, 1, -1, -1]),
                         np.full(4, e.z), COLORS["detector"], 0.9)
            if labels:
                sc.add_text(s + 0.3, 0, e.z, "detector", fontsize=8, va="center")

    # --- beams
    for srf in trace.surfaces:
        if srf["kind"] == "central":
            sc.add_surface(srf["X"], srf["Y"], srf["Z"], COLORS["beam"], beam_alpha, "beam")
        else:
            sc.add_surface(srf["X"], srf["Y"], srf["Z"], COLORS["diffracted"], diffracted_alpha, "beam")

    # --- spot on the specimen and in the first intermediate image (fill3)
    cen = trace.surfaces[0]
    if st.get("show_sample_spot", False):
        x, y = setup.envelope_at(setup.z_sample, trace.kicks)
        fill_polygon(sc, x[:-1], y[:-1], np.full(len(x) - 1, setup.z_sample), COLORS["spot"], 1.0,
                     edgecolor="k", linewidth=1)
    if st.get("show_intermediate_image", False):
        for kp in setup.key_planes():
            if kp["kind"].startswith("image plane") and kp["z"] > z_bot + 1e-6:
                x, y = setup.envelope_at(kp["z"], trace.kicks)
                fill_polygon(sc, x[:-1], y[:-1], np.full(len(x) - 1, kp["z"]), COLORS["spot"], 1.0,
                             edgecolor="k", linewidth=1)
                break
    if st.get("footprint", False):
        fill_polygon(sc, cen["X"][-1, :-1], cen["Y"][-1, :-1], np.full(cen["X"].shape[1] - 1, z_bot + 0.01),
                     COLORS["spot"], 0.5)

    # --- marked planes
    if mark_planes:
        for i, mp in enumerate(mark_planes):
            z, lab = (mp if isinstance(mp, (tuple, list)) else (mp, chr(ord("A") + i)))
            draw_plane(sc, 2 * x_max * 0.8, 2 * x_max * 0.8, z, (0.4, 0.4, 0.45), 0.12)
            sc.add_line(x_max * 0.8 * np.array([-1, 1, 1, -1, -1]),
                        x_max * 0.8 * np.array([-1, -1, 1, 1, -1]), np.full(5, z),
                        color=(0.3, 0.3, 0.35), lw=0.6)
            sc.add_text(-x_max * 0.8, -x_max * 0.8, z, f" {lab}", fontsize=9, fontweight="bold",
                        color=(0.2, 0.2, 0.25), va="bottom")

    # --- optic axis
    if show_axis:
        sc.add_line([0, 0], [0, 0], [z_bot, z_top], color="k", ls="-.", lw=1)

    # --- scan points
    sp = trace.scan_points
    scan_points = sp.copy() if scan_points is None else np.vstack([np.asarray(scan_points), sp])
    if show_scan and len(scan_points):
        nb = len(sp)
        cen_pts = scan_points[0::nb]
        sc.add_points(cen_pts[:, 0], cen_pts[:, 1], cen_pts[:, 2], color="k", s=10)
        if nb > 1:
            dif = np.concatenate([scan_points[i::nb] for i in range(1, nb)])
            sc.add_points(dif[:, 0], dif[:, 1], dif[:, 2], color="r", s=10)

    sc.render(ax, *view)
    ax.set_xlim(-x_max, x_max)
    ax.set_ylim(-x_max, x_max)
    z_hi = z_top + (1.5 if (title if title is not None else setup.title) else 0.3)
    ax.set_zlim(z_bot - 0.3, z_hi)
    ax.set_box_aspect((2 * x_max, 2 * x_max, z_hi - z_bot + 0.3), zoom=zoom)
    ax.set_proj_type("ortho")
    ax.view_init(*view)
    ax.set_axis_off()
    if title is None:
        title = setup.title
    if title:
        ax.set_title(title, fontsize=10, y=0.97, wrap=True)
    return ax, trace, scan_points


# =============================================================================
# Cross sections of the electron distribution
# =============================================================================
@dataclass
class CrossSection:
    z: float
    images: np.ndarray            # (n_beams, ny, nx) electron density per beam
    extent: Tuple[float, float, float, float]
    labels: List[str]
    kinds: List[str]
    info: Dict

    @property
    def total(self):
        return self.images.sum(0)


def cross_section(trace: Union[Trace, Setup], z: float, n_rays: int = 200_000,
                  source_size: float = 0.003, bins: int = 301, extent=None,
                  weights: Optional[Sequence[float]] = None, seed: int = 0) -> CrossSection:
    """Electron distribution in the horizontal plane ``z``.

    ``n_rays`` rays per beam are drawn from a Gaussian source of rms size
    ``source_size`` (drawing units) that uniformly fills the illumination cone
    (i.e. a uniformly illuminated condenser aperture).  They are traced through
    the same column (including deflector settings of ``trace``) and binned.
    Diffracted beams are copies of the rays tilted at the specimen, weighted
    by ``weights`` (default: the setup's reflection weights).
    """
    if isinstance(trace, Setup):
        trace = trace.trace()
    su, kicks = trace.setup, trace.kicks
    rng = np.random.default_rng(seed)
    r = np.sqrt(rng.random(n_rays))
    ph = 2 * np.pi * rng.random(n_rays)
    x0 = rng.normal(0, source_size, n_rays)
    y0 = rng.normal(0, source_size, n_rays)
    ux, uy = r * np.cos(ph) / su.ellipticity, r * np.sin(ph)
    z_ap = su.aperture_z
    if z_ap is None:
        c2 = su.element("C2")
        z_ap = c2.z if c2 is not None else su.z_source
    (A, B), _ = su.transfer_matrix(su.z_source, z_ap) if z_ap < su.z_source else ((1, 0), None)
    if abs(B) > 1e-9:
        # the aperture (uniformly filled disk of the envelope radius) sits at z_ap:
        # every ray leaves a source point (x0, y0) towards a point of the aperture
        rad = abs(B) * su.source_slope
        st0 = (x0, y0, (rad * ux - A * x0) / B, (rad * uy - A * y0) / B)
    else:
        st0 = (x0, y0, su.source_slope * ux, su.source_slope * uy)
    pos, labels, kinds, w = [], [], [], []
    if z >= su.z_sample:
        s, _, _ = su._propagate(st0, su.z_source, z, kicks)
        pos.append((s[0], s[1]))
        labels.append("central")
        kinds.append("central")
        w.append(1.0)
    else:
        ss, _, _ = su._propagate(st0, su.z_source, su.z_sample, kicks)
        s, _, _ = su._propagate(ss, su.z_sample, z, kicks)
        pos.append((s[0], s[1]))
        labels.append("central")
        kinds.append("central")
        w.append(1.0)
        rw = list(weights) if weights is not None else (su.reflection_weights or [0.6] * len(su.reflections))
        for i, g in enumerate(trace.surfaces[1:]):
            gg = g["g"]
            sd = (ss[0], ss[1], ss[2] + gg[0], ss[3] + gg[1])
            s, _, _ = su._propagate(sd, su.z_sample, z, kicks)
            pos.append((s[0], s[1]))
            gm = su.slope_to_mrad(gg)
            labels.append(f"g = ({gm[0]:.1f}, {gm[1]:.1f}) mrad")
            kinds.append("diffracted")
            w.append(rw[i] if i < len(rw) else 0.6)
    if extent is None:
        allx = np.concatenate([p[0] for p in pos])
        ally = np.concatenate([p[1] for p in pos])
        cx, cy = np.median(pos[0][0]), np.median(pos[0][1])
        h = max(np.percentile(np.abs(allx - cx), 99.8), np.percentile(np.abs(ally - cy), 99.8))
        h = max(1.15 * h, 6 * source_size)
        extent = (cx - h, cx + h, cy - h, cy + h)
    imgs = []
    for (x, y), wi in zip(pos, w):
        H, _, _ = np.histogram2d(y, x, bins=bins, range=[[extent[2], extent[3]], [extent[0], extent[1]]])
        imgs.append(H * wi / n_rays)
    return CrossSection(z, np.array(imgs), tuple(extent), labels, kinds, su.plane_info(z))


def plot_cross_section(trace: Union[Trace, Setup, CrossSection], z: Optional[float] = None,
                       ax=None, style: str = "color", gamma: float = 0.7, label: Optional[str] = None,
                       show_info: bool = True, mrad_axes: bool = True, clip_percentile: float = 99.9,
                       **kw):
    """Plot a horizontal cross section of the electron distribution.

    ``style``: 'color' – central beam yellow, diffracted beams red, additive
    on black (colours as in the 3-D diagram); 'intensity' – total density with
    the 'inferno' colormap and a colorbar.  ``gamma`` < 1 brightens weak
    regions.  In a diffraction plane an extra top/right axis in mrad is added.
    Returns ``(ax, CrossSection)``.
    """
    cs = trace if isinstance(trace, CrossSection) else cross_section(trace, z, **kw)
    if ax is None:
        _, ax = plt.subplots(figsize=(4.5, 4.5))
    imgs = cs.images
    if style == "color":
        norm = np.percentile(imgs.max(0)[imgs.max(0) > 0], clip_percentile) if np.any(imgs > 0) else 1
        rgb = np.zeros(imgs.shape[1:] + (3,))
        for im, kind in zip(imgs, cs.kinds):
            c = np.array(COLORS["beam"] if kind == "central" else COLORS["diffracted"])
            rgb += np.clip(im / norm, 0, 1)[..., None] ** gamma * c
        ax.imshow(np.clip(rgb, 0, 1), origin="lower", extent=cs.extent, interpolation="nearest")
    else:
        tot = cs.total
        norm = np.percentile(tot[tot > 0], clip_percentile) if np.any(tot > 0) else 1
        imh = ax.imshow(np.clip(tot / norm, 0, 1) ** gamma, origin="lower", extent=cs.extent,
                        cmap="inferno", interpolation="nearest")
        plt.colorbar(imh, ax=ax, fraction=0.046, pad=0.04, label=f"(density/max)$^{{{gamma:g}}}$")
    ax.set_xlabel("x (drawing units)")
    ax.set_ylabel("y (drawing units)")
    t = f"z = {cs.z:+.2f}"
    if label:
        t = f"{label}:  " + t
    if show_info:
        t += "\n" + cs.info.get("text", "")
    ax.set_title(t, fontsize=9)
    L = cs.info.get("units_per_mrad")
    if mrad_axes and L:
        ax.secondary_xaxis("top", functions=(lambda v: v / L, lambda v: v * L)).set_xlabel("mrad", fontsize=8)
        ax.secondary_yaxis("right", functions=(lambda v: v / L, lambda v: v * L)).set_ylabel("mrad", fontsize=8)
    return ax, cs


def plot_cross_sections(trace: Union[Trace, Setup], zs: Sequence, ncols: int = 4,
                        panel_size: float = 3.4, **kw):
    """Grid of cross sections.  ``zs``: z values or (z, label) tuples.
    Default labels are A, B, C, ... (matching ``draw_microscope(mark_planes=...)``)."""
    if isinstance(trace, Setup):
        trace = trace.trace()
    zs = [(z if isinstance(z, (tuple, list)) else (z, chr(ord("A") + i))) for i, z in enumerate(zs)]
    n = len(zs)
    ncols = min(ncols, n)
    nrows = int(math.ceil(n / ncols))
    fig, axs = plt.subplots(nrows, ncols, figsize=(panel_size * ncols, panel_size * nrows * 1.08),
                            squeeze=False, constrained_layout=True)
    out = []
    for a, (z, lab) in zip(axs.ravel(), zs):
        _, cs = plot_cross_section(trace, z, ax=a, label=lab, **kw)
        out.append(cs)
    for a in axs.ravel()[n:]:
        a.set_visible(False)
    return fig, out


# =============================================================================
# MATLAB-style wrappers
# =============================================================================
def _legacy_draw(variant, beam_tilt, diff_shift, beam_shift, scan_points, micr_params, ax,
                 descan=0.0, **kw):
    su = legacy_setup(variant, micr_params)
    # MATLAB: S1 kick = deflScaleProj * diffShift with deflScaleProj = -1.25*MagProj = -3.75
    ds = -3.75 * np.asarray(diff_shift, float)
    ax, tr, sp = draw_microscope(su, ax=ax, beam_tilt=beam_tilt, beam_shift=beam_shift,
                                 diff_shift=ds, descan=descan, scan_points=scan_points,
                                 title=kw.pop("title", ""), **kw)
    return sp, ax


def microscope(beam_tilt=(0, 0), diff_shift=(0, 0), beam_shift=(0, 0), scan_points=None,
               micr_params=None, ax=None, **kw):
    """Port of ``microscope.m``.  Tilts / shifts are slopes in drawing units
    (as in MATLAB).  Returns ``(scan_points, ax)``."""
    return _legacy_draw("microscope", beam_tilt, diff_shift, beam_shift, scan_points,
                        micr_params, ax, **kw)


def microscope_simple(beam_tilt=(0, 0), diff_shift=(0, 0), beam_shift=(0, 0), scan_points=None,
                      micr_params=None, ax=None, **kw):
    """Port of ``microscopeSimple.m`` (the figure style of the original image)."""
    return _legacy_draw("simple", beam_tilt, diff_shift, beam_shift, scan_points,
                        micr_params, ax, **kw)


def microscope_simple_tem(beam_tilt=(0, 0), diff_shift=(0, 0), beam_shift=(0, 0), scan_points=None,
                          micr_params=None, ax=None, **kw):
    """Port of ``microscopeSimpleTEM.m``."""
    return _legacy_draw("simple_tem", beam_tilt, diff_shift, beam_shift, scan_points,
                        micr_params, ax, **kw)


def microscope_simple_diffraction_only(beam_tilt=(0, 0), diff_shift=(0, 0), beam_shift=(0, 0),
                                       scan_points=None, micr_params=None, ax=None, **kw):
    """Port of ``microscopeSimpleDiffractionOnly.m`` (no objective post-field
    and no projector lens)."""
    return _legacy_draw("diffraction_only", beam_tilt, diff_shift, beam_shift, scan_points,
                        micr_params, ax, **kw)


def animate_ped(n_phi: int = 50, tilt: float = 0.7, filename: Optional[str] = None, fps: int = 5,
                variant: str = "microscope", stages=("tilt", "precession", "ped", "larbed"),
                figsize=(6, 7.5), zoom_final: float = 1.5, **kw):
    """Port of ``animatePED.m``: tilted beam -> precessing beam -> precession
    electron diffraction (full descan) -> LARBED (70 % descan).

    Returns a ``matplotlib.animation.FuncAnimation``; if ``filename`` ends with
    '.gif' (Pillow) or '.mp4' (ffmpeg) the animation is also saved.
    """
    from matplotlib.animation import FuncAnimation
    titles = dict(tilt="Tilted Beam Electron Diffraction",
                  precession="Precessing Beam Electron Diffraction",
                  ped="Precession Electron Diffraction (PED)", larbed="LARBED")
    frames = []
    for stg in stages:
        reps = 2 if stg == "precession" else 1
        for i in range(n_phi * reps):
            if stg == "tilt":
                frames.append((stg, (tilt * i / n_phi, 0.0), 0.0, i == 0))
            else:
                ph = 2 * np.pi * i / n_phi
                d = dict(precession=0.0, ped=1.0, larbed=0.7)[stg]
                frames.append((stg, (tilt * np.cos(ph), tilt * np.sin(ph)), d, i == 0))
    fig = plt.figure(figsize=figsize)
    ax = fig.add_axes([0, 0.06, 1, 0.94], projection="3d")
    txt = fig.text(0.5, 0.015, "", ha="center", va="bottom", fontsize=13, fontweight="bold")
    state = dict(sp=None)
    n_total = len(frames)

    def update(k):
        stg, bt, d, reset = frames[k]
        if reset and stg != "precession":
            state["sp"] = None
        ax.cla()
        z = 1 + (zoom_final - 1) * min(1.0, k / max(1, 3 * n_phi)) if k >= n_phi else 1.0
        state["sp"], _ = _legacy_draw(variant, bt, (0, 0), (0, 0), state["sp"], None, ax,
                                      descan=d, zoom=z, **kw)
        txt.set_text(titles[stg])
        return []

    anim = FuncAnimation(fig, update, frames=n_total, interval=1000 / fps, blit=False)
    if filename:
        if filename.endswith(".gif"):
            from matplotlib.animation import PillowWriter
            anim.save(filename, writer=PillowWriter(fps=fps))
        else:
            anim.save(filename, fps=fps)
    return anim


def draw_inline_diffraction(ax=None, **kw):
    """Port of ``drawInlineDiffraction.m``: simple TEM in diffraction mode."""
    return microscope_simple_tem((0, 0), (0, 0), (0, 0), None,
                                 dict(diffMode=1, CsOPF=0, CsObj=0, plotScanPoints=0), ax, **kw)


def draw_inline_holography(ax=None, diff_mode: float = 0.1, **kw):
    """Port of ``drawInlineHolography.m``: projector focused close to the image
    plane (diffMode = 0.1), i.e. a slightly defocused image = in-line hologram."""
    return microscope_simple_tem((0, 0), (0, 0), (0, 0), None,
                                 dict(diffMode=diff_mode, CsOPF=0, CsObj=0, plotScanPoints=0), ax, **kw)


def draw_inline_diffraction_simple(n_tilt: int = 33, radius: float = 0.06, ax=None,
                                   animate: bool = False, filename: Optional[str] = None, fps: int = 5, **kw):
    """Port of ``drawInlineDiffractionSimple.m``: the beam tilt is moved around a
    circle (condenser + objective pre-field only) and the diffraction spots on
    the detector plane are accumulated.  Returns ``(scan_points, ax)`` or the
    animation if ``animate``."""
    params = dict(diffMode=1, CsOPF=0, CsObj=0, plotScanPoints=1)
    tilts = [radius * np.array([np.cos(i * 2 * np.pi / 40 + np.pi), np.sin(i * 2 * np.pi / 40 + np.pi)])
             for i in range(n_tilt + 1)] if n_tilt else [np.array([-0.03, 0.02])]
    if not animate:
        sp = None
        for bt in tilts[:-1]:          # accumulate points without drawing
            sp = np.vstack([sp, legacy_setup("diffraction_only", params).trace(bt).scan_points]) \
                if sp is not None else legacy_setup("diffraction_only", params).trace(bt).scan_points
        return microscope_simple_diffraction_only(tuple(tilts[-1]), (0, 0), (0, 0), sp, params, ax, **kw)
    from matplotlib.animation import FuncAnimation
    fig, ax = new_figure((4.5, 8.5))
    state = dict(sp=None)

    def update(k):
        ax.cla()
        state["sp"], _ = microscope_simple_diffraction_only(tuple(tilts[k]), (0, 0), (0, 0),
                                                            state["sp"], params, ax, **kw)
        return []
    anim = FuncAnimation(fig, update, frames=len(tilts), interval=1000 / fps)
    if filename:
        from matplotlib.animation import PillowWriter
        anim.save(filename, writer=PillowWriter(fps=fps))
    return anim
