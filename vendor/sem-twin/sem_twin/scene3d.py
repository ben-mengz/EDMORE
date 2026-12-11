"""
Three-dimensional specimens and image formation under stage tilt and rotation.

Four stubs on the second row of the holder (y = 45 mm) hold fully 3-D specimens, built from primitives that can be
seen from any direction:

    45 mm  spheres    close-packed silica spheres (190 nm, some with a buried gold core) on silicon, in domains of
                      one or two layers (like colloidal-crystal SEM images at 50 000x)
    65 mm  cubes      micro-cubes of MgO (1-8 um, lognormal, some with truncated corners) with a few Cu2O cubes, piled
                      on carbon tape (like SEM images of perovskite / oxide cube powders at 2 000-5 000x)
    85 mm  fracture   intergranular fracture surface of alumina: 3-D Voronoi grains (0.8-4 um, by zone of the stub),
                      some cleaved (transgranular), some pulled out, ZrO2 particles on the facets and ZrO2 inclusions
                      below them
   105 mm  pollen     raspberry particles: nearly perfect polystyrene spheres (0.4-0.9 um) covered with nearly
                      perfect 40-70 nm silica spheres, sputter-coated with 4 nm Au/Pd, on carbon tape

Two stubs of the first row (y = 65 mm) are solid 3-D specimens as well (``SOLID``), the same at every tilt:

    65 mm  tin_balls  full tin spheres (7 nm - 8 um) resting on carbon
   105 mm  paper      silk paper: a network of cylindrical silk filaments and fibrils (paper.py), cylinders along
                      gently curving centre lines, over open pores down to the mounting tape

Model assumptions (the ground truth; a reconstruction recovers only what it sees): round objects are full spheres,
fibres are cylinders, cubes are cubes, pollen are spheres carrying smaller spheres.

Every specimen is a deterministic function of the stub, its seed and the position, so each region looks the same
from every direction and at every magnification. Each surface carries a multiscale texture (``ms_texture``):
fractal roughness from 2 pixels upwards plus a few larger, sparse bumps and pits (about 1/8 and 1/25 of the object),
so focus can be judged on it at every magnification; the texture is part of the geometry and is blurred out of focus
like the rest of the specimen.

Geometry of the holder.  Specimen ("world") coordinates are nanometres in the holder frame; the stub surface is at
z = 0.  The stage carries the holder; tilt (about the stage x axis) and rotation (about the stub normal) pivot about
the centre of the surface of the stub being imaged, so a point away from that centre moves, and its working
distance changes, when the stage tilts or rotates (as on the microscope, where eucentric tilt needs the region of
interest at the tilt axis).  A specimen point s maps to the chamber frame (beam along -z, z up) as

    q = Rx(T) Rz(R) (s - c) + (c - P)        c: stub centre (on its surface),  P: stage x, y (z = 0)

The image is formed by casting the beam (parallel rays) through the 3-D scene: the first surface hit gives the
depth (working distance) of every pixel, the surface normal, the material at the surface and the materials below it
(coating, body, buried inclusions).  Signals (``signals``):

* SE1: yield delta0(Z, E) of the top material, tilt dependence after the saturating secant law
  delta(theta) = d0 d1 / (cos(theta) (d1 - d0) + d0) (Seiler 1983; Kruit et al.), edge enhancement where the
  interaction volume reaches a nearby free surface (Reimer, Image formation in low-voltage SEM, SPIE 1993);
* BSE: eta0(Z) after Reuter, tilt dependence after Arnal et al. (1969): eta(phi) = (1 + cos phi)^(-9/sqrt(Z)),
  weighted over depth with an information depth of ~15 % of the Kanaya-Okayama range of each layer (Goldstein et
  al., SEM and X-ray Microanalysis, 4th ed., 2018): at 1 kV a 4 nm coating dominates, at 15-20 kV inclusions
  0.1-1 um below the surface show (cf. landing-energy depth series, Boughorbel et al., Microsc. Microanal. 18
  S2, 560, 2012);
* SE2 from the BSE, spread over the BSE exit area (0.3 R_KO), so high kV blurs fine surface detail;
* detector geometry: Everhart-Thornley (SE2 detector) at the chamber side with shadowing, annular 4-segment BSE
  detector with the angular emission of the BSE tilted towards each segment and self-shadowing (Reimer, Boengeler
  and Desai, Scanning Microscopy 1, 963, 1987; Paluszynski and Slowko, Vacuum 78, 533, 2005).

Ground truth: ``truth_points`` gives the specimen surface seen from many directions (tilts up to 60 deg, 8
azimuths) as a point cloud with normals, for scoring a reconstructed 3-D model (``save_ply``).

Image models of this kind without Monte Carlo transport: Cizmar, Vladar, Postek, Scanning 30, 381 (2008)
(ARTIMAGEN); Cizmar, Frase, Bosse, Microsc. Microanal. 19 S2 (2013). Virtual specimens to test SEM 3-D
reconstruction: Villarrubia, Tondare, Vladar, Proc. SPIE 9778, 977809 (2016). Monte Carlo references for
calibration: Nebula (van Kessel and Hagen, SoftwareX 12, 100605, 2020), JMONSEL.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import cv2
import numpy as np

from . import specimen as spec

import threading as _threading

# ---------------------------------------------------------------- cancelling a live-view frame (instrument.py)
_cancel = _threading.local()


class Cancelled(Exception):
    """A newer live-view request: the frame being rendered is not needed any more."""


def cancel_check(is_set):
    """This thread's renders stop (Cancelled) once is_set() is true. Other threads (acquisitions) never stop."""
    _cancel.f = is_set


def check():
    f = getattr(_cancel, "f", None)
    if f is not None and f():
        raise Cancelled()

MM = 1e6
STUBS3D = {          # name: (centre x mm, centre y mm, radius mm)
    "spheres": (45.0, 45.0, 6.35),
    "cubes": (65.0, 45.0, 6.35),
    "fracture": (85.0, 45.0, 6.35),
    "pollen": (105.0, 45.0, 6.35),
    # first row: solid versions of the height-field specimens (full spheres, cylindrical fibres)
    "tin_balls": (65.0, 65.0, 6.35),
    "paper": (105.0, 65.0, 6.35),
}
SOLID = ("tin_balls", "paper")
# material indices of specimen.MATERIALS
VAC, C, SN, AU, SI, AL, SILK, SIO2, PS, AL2O3, ZRO2, AUPD, MGO, CU2O = range(14)
EPS = 1e-9


# ===================================================================================== hashing and noise
def _u(*ints, salt=0):
    """Uniform [0, 1) from integer arrays (any number, broadcast), deterministic."""
    arrs = np.broadcast_arrays(*[np.asarray(a, dtype=np.int64) for a in ints])
    with np.errstate(over="ignore"):
        acc = np.full(arrs[0].shape, np.uint64((int(salt) * 0x9E3779B97F4A7C15 + 0x632BE59BD9B4E019) & 0xFFFFFFFFFFFFFFFF),
                      dtype=np.uint64)
        mult = (0xBF58476D1CE4E5B9, 0x94D049BB133111EB, 0xD6E8FEB86659FD93, 0xA0761D6478BD642F)
        for k, a in enumerate(arrs):
            acc = acc ^ (a.view(np.uint64) * np.uint64(mult[k % 4]))
            acc ^= acc >> np.uint64(31)
            acc *= np.uint64(0x9E3779B97F4A7C15)
            acc ^= acc >> np.uint64(29)
    out = (acc >> np.uint64(11)).astype(np.float64) * (1.0 / 9007199254740992.0)
    return out if out.ndim else float(out)


def _gauss01(u):
    u = np.clip(u, 1e-9, 1 - 1e-9)
    # Acklam-style rational approximation of the inverse normal CDF (adequate for jitter)
    t = np.sqrt(-2.0 * np.log(np.where(u < 0.5, u, 1 - u)))
    z = t - (2.515517 + 0.802853 * t + 0.010328 * t * t) / (1 + 1.432788 * t + 0.189269 * t * t + 0.001308 * t ** 3)
    return np.where(u < 0.5, -z, z)


def _noise2(x, y, scale, salt):
    """Smooth value noise in [-0.5, 0.5] on 1-D or 2-D arrays (the twin's lattice noise)."""
    if x.size == 0:
        return np.zeros_like(x)
    return spec._value_noise(np.asarray(x, np.float64), np.asarray(y, np.float64), scale, salt)


def tri_noise(p, n, pixel_nm, salt, amp_at_100nm, lo=None, hi=None, octaves=6, aniso=None):
    """Fractal displacement (nm) on a 3-D surface: tri-planar value noise at points p (N, 3) with normals n (N, 3),
    features from max(2 pixels, lo) to hi."""
    out = np.zeros(len(p))
    if len(p) == 0:
        return out
    w = np.abs(n) ** 4
    w /= w.sum(1, keepdims=True) + EPS
    s = max(2.0 * pixel_nm, lo or 2.0)
    for k in range(octaves):
        if hi is not None and s > hi:
            break
        check()
        amp = amp_at_100nm * (s / 100.0) ** 0.6
        sk = salt + 131 * k
        for ax, (i, j) in enumerate(((1, 2), (0, 2), (0, 1))):
            sel = w[:, ax] > 0.02
            if sel.any():
                xi, yj = p[sel, i], p[sel, j]
                if aniso is not None:
                    yj = yj * aniso
                out[sel] += amp * w[sel, ax] * _noise2(xi, yj, s, sk + 7 * ax)
        s *= 2.3
    return out


def _tri1(p, n, scale, salt):
    """One octave of tri-planar value noise in [-0.5, 0.5] at points p (N, 3) with normals n."""
    out = np.zeros(len(p))
    w = np.abs(n) ** 4
    w /= w.sum(1, keepdims=True) + EPS
    for ax, (i, j) in enumerate(((1, 2), (0, 2), (0, 1))):
        sel = w[:, ax] > 0.02
        if sel.any():
            out[sel] += w[sel, ax] * _noise2(p[sel, i], p[sel, j], scale, salt + 7 * ax)
    return out


BIG = ((1 / 8.0, 0.20, 0.16), (1 / 25.0, 0.16, 0.14))   # larger features: (size / object, threshold, height / size)


def _blobs(m, thr):
    """Sparse smooth features from noise m in [-0.5, 0.5]: 0 below thr, rising to 1 at the noise maximum."""
    b = np.clip((m - thr) / (0.45 - thr), 0.0, 1.0)
    return b * b * (3 - 2 * b)


def _bump_or_pit(m):
    """Smooth sign field from noise m: mostly bumps (+1), some pits (-0.7), no sharp step between them."""
    return 0.15 + 0.85 * np.tanh((m + 0.12) * 12.0)


def ms_texture(p, n, pixel_nm, salt, amp_at_100nm, size_nm, hi=None, rel_clip=0.06, octaves=7):
    """Multiscale surface texture (nm, along the normal) of an object of size size_nm: fractal roughness from 2
    pixels up to `hi` (default a tenth of the object) plus a few larger, sparse features, bumps and pits of about
    1/8 and 1/25 of the object (BIG), so every magnification has fine detail and some larger landmarks. The
    displacement is clipped to rel_clip x size_nm: the object keeps its shape (a sphere stays nearly perfect)."""
    if len(p) == 0:
        return np.zeros(0)
    if np.ndim(size_nm):                                # objects of different sizes: by size class (factor 1.5)
        size_nm = np.asarray(size_nm, np.float64)
        cls = np.round(np.log(np.maximum(size_nm, 1e-3)) / math.log(1.5)).astype(np.int64)
        out = np.zeros(len(p))
        for c in np.unique(cls):
            m = cls == c
            sz = float(np.median(size_nm[m]))
            out[m] = ms_texture(p[m], n[m], pixel_nm, salt, amp_at_100nm, sz, hi, rel_clip, octaves)
        return out
    d = tri_noise(p, n, pixel_nm, salt, amp_at_100nm, hi=hi if hi is not None else 0.1 * size_nm, octaves=octaves)
    for k, (f, thr, hgt) in enumerate(BIG):
        fs = f * size_nm
        if fs < 2.0 * pixel_nm:
            continue
        b = _blobs(_tri1(p, n, fs, salt + 977 + 31 * k), thr)
        sign = _bump_or_pit(_tri1(p, n, 2.7 * fs, salt + 1999 + 31 * k))
        d = d + hgt * fs * b * sign
    return np.clip(d, -rel_clip * size_nm, rel_clip * size_nm)


def ms_fbm(x, y, pixel_nm, salt, amp_at_100nm, size_nm, octaves=6):
    """The same for a height field (substrates, tape): fractal roughness plus sparse bumps and pits of size_nm / 8
    and size_nm / 25."""
    h = spec.fbm(x, y, pixel_nm, salt, amp_at_100nm=amp_at_100nm, octaves=octaves)
    for k, (f, thr, hgt) in enumerate(BIG):
        fs = f * size_nm
        if fs < 2.0 * pixel_nm:
            continue
        b = _blobs(_noise2(x, y, fs, salt + 977 + 31 * k), thr)
        sign = _bump_or_pit(_noise2(x, y, 2.7 * fs, salt + 1999 + 31 * k))
        h = h + hgt * fs * b * sign
    return h


# ===================================================================================== view geometry
def rot_x(t):
    c, s = math.cos(t), math.sin(t)
    return np.array([[1, 0, 0], [0, c, -s], [0, s, c]])


def rot_z(r):
    c, s = math.cos(r), math.sin(r)
    return np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])


@dataclass
class View:
    """How the image pixels see the specimen.

    Pixel (i, j) of a width x height grid with pixel size p (nm) has image coordinates u = (j - W/2 + 0.5) p,
    v = (H/2 - i - 0.5) p; chamber coordinates (a, b) = A @ (u, v) + off (scan rotation, beam shift, drift).
    """
    stub: str                         # name of the stub (the pivot)
    centre: tuple                     # stub centre (x, y) world nm
    stage: tuple                      # stage x, y (world nm of the point under the beam at T = R = 0)
    tilt_deg: float = 0.0
    rot_deg: float = 0.0
    width: int = 512
    height: int = 384
    pixel_nm: float = 10.0
    A: np.ndarray = field(default_factory=lambda: np.eye(2))
    off: tuple = (0.0, 0.0)
    seed: int = 1
    detail_nm: float = 0.0            # smallest texture scale (the image pixel when rendering finer)

    def M(self):
        return rot_x(math.radians(self.tilt_deg)) @ rot_z(math.radians(self.rot_deg))

    def shift(self):
        """Chamber position of the specimen origin (world 0) minus ... : q = M (s - c) + (c - P)."""
        return np.array([self.centre[0] - self.stage[0], self.centre[1] - self.stage[1], 0.0])

    def to_view(self, s):
        """World points (N, 3) -> view frame (u, v, w): w is the height towards the gun (nm)."""
        c3 = np.array([self.centre[0], self.centre[1], 0.0])
        q = (np.asarray(s, np.float64) - c3) @ self.M().T + self.shift()
        ab = q[:, :2] - np.asarray(self.off)
        uv = ab @ np.linalg.inv(self.A).T
        return np.column_stack([uv, q[:, 2]])

    def view_dirs(self, v):
        """Directions (N, 3) world -> view frame."""
        q = np.asarray(v, np.float64) @ self.M().T
        uv = q[:, :2] @ np.linalg.inv(self.A).T
        return np.column_stack([uv, q[:, 2]])

    def pixel_uv(self):
        W, H, p = self.width, self.height, self.pixel_nm
        u = (np.arange(W) - W / 2 + 0.5) * p
        v = (H / 2 - np.arange(H) - 0.5) * p
        return np.meshgrid(u, v)

    def rays(self, z_top):
        """Ray origins (H, W, 3) in world at chamber height z_top and the common direction (3,), unit."""
        U, V = self.pixel_uv()
        ab = np.stack([U, V], -1) @ np.asarray(self.A).T + np.asarray(self.off)
        q = np.concatenate([ab, np.full(U.shape + (1,), float(z_top))], -1) - self.shift()
        Mt = self.M().T
        c3 = np.array([self.centre[0], self.centre[1], 0.0])
        s0 = q @ Mt.T + c3                      # M^T q  (row vectors: q @ M)
        d = np.array([0.0, 0.0, -1.0]) @ Mt.T
        return s0, d / np.linalg.norm(d)


def pivot_stub(x_nm, y_nm):
    """Stub (name, centre x, y nm) whose surface carries the point, else the nearest one."""
    best, bd = None, 1e300
    for name, sx, sy, rad in spec.STUBS:
        d = (x_nm - sx * MM) ** 2 + (y_nm - sy * MM) ** 2
        if d < bd:
            best, bd = (name, sx * MM, sy * MM), d
    return best


# ===================================================================================== G-buffer
class GBuffer:
    """Per pixel: w (height towards the gun, nm; -inf: nothing), normal (view frame), material at the surface, the
    layer stack below it (coating material / thickness, body, buried inclusion depth / thickness / material), world
    hit point, channel factor (grain orientation contrast)."""

    def __init__(self, H, W):
        self.w = np.full((H, W), -np.inf)
        self.n = np.zeros((H, W, 3)); self.n[..., 2] = 1.0
        self.body = np.zeros((H, W), np.int8)
        self.coat = np.zeros((H, W), np.int8)
        self.coat_t = np.zeros((H, W))
        self.bur = np.zeros((H, W), np.int8)
        self.bur_d = np.full((H, W), np.inf)
        self.bur_t = np.zeros((H, W))
        self.chan = np.ones((H, W))
        self.p = np.zeros((H, W, 3))
        self.kind = np.zeros((H, W), np.int8)      # 0 none, 1 height field / substrate, 2 sphere, 3 polyhedron, 4 grain
        self.disp = np.zeros((H, W))               # texture displacement along the normal (nm)

    def take(self, sel, w, **kv):
        """Write where sel (bool HxW) and w is above the present surface."""
        upd = sel & (w > self.w)
        for k, v in kv.items():
            a = getattr(self, k)
            a[upd] = v[upd] if np.ndim(v) and np.shape(v)[:2] == upd.shape else v
        self.w[upd] = w[upd]
        return upd


# ===================================================================================== primitives
def _raster(view, cent_v, rad, H, W):
    """Pixel pairs covered by the discs (centre in view u, v; radius nm): primitive index and pixel (i, j)."""
    p = view.pixel_nm
    jc = cent_v[:, 0] / p + W / 2 - 0.5
    ic = H / 2 - 0.5 - cent_v[:, 1] / p
    rp = rad / p + 0.5
    j0 = np.clip(np.floor(jc - rp), 0, W - 1).astype(np.int64)
    j1 = np.clip(np.ceil(jc + rp), 0, W - 1).astype(np.int64)
    i0 = np.clip(np.floor(ic - rp), 0, H - 1).astype(np.int64)
    i1 = np.clip(np.ceil(ic + rp), 0, H - 1).astype(np.int64)
    ok = (jc + rp >= 0) & (jc - rp <= W - 1) & (ic + rp >= 0) & (ic - rp <= H - 1)
    nx = np.where(ok, j1 - j0 + 1, 0)
    ny = np.where(ok, i1 - i0 + 1, 0)
    cnt = nx * ny
    tot = int(cnt.sum())
    if tot == 0:
        e = np.zeros(0, np.int64)
        return e, e, e
    idx = np.repeat(np.arange(len(rad)), cnt)
    start = np.repeat(np.cumsum(cnt) - cnt, cnt)
    loc = np.arange(tot) - start
    jj = j0[idx] + loc % nx[idx]
    ii = i0[idx] + loc // nx[idx]
    return idx, ii, jj


def _zbuffer(pix, w, nprim):
    """Among pairs, the highest w per pixel: indices into the pairs."""
    if len(pix) == 0:
        return np.zeros(0, np.int64)
    order = np.lexsort((w, pix))
    ps = pix[order]
    last = np.r_[ps[1:] != ps[:-1], True]
    return order[last]


def _chunks(n, size):
    for a in range(0, n, size):
        check()
        yield a, min(n, a + size)


def raster_spheres(view, gb, S, pixel_nm, chunk=3_000_000):
    """Spheres S: dict(c (N,3) world, r, mat, coat, coat_t, core_r, core_mat, chan, salt). Into the G-buffer."""
    if len(S["r"]) == 0:
        return
    H, W = gb.w.shape
    cv = view.to_view(S["c"])
    r = S["r"]
    idx, ii, jj = _raster(view, cv, r, H, W)
    if len(idx) == 0:
        return
    p = view.pixel_nm
    best_w = np.full(H * W, -np.inf)
    best_i = np.full(H * W, -1, np.int64)
    for a, b in _chunks(len(idx), chunk):
        k, i_, j_ = idx[a:b], ii[a:b], jj[a:b]
        du = ((j_ - W / 2 + 0.5) * p) - cv[k, 0]
        dv = ((H / 2 - i_ - 0.5) * p) - cv[k, 1]
        q = r[k] ** 2 - du * du - dv * dv
        ok = q > 0
        k, i_, j_, q = k[ok], i_[ok], j_[ok], q[ok]
        w = cv[k, 2] + np.sqrt(q)
        pix = i_ * W + j_
        win = _zbuffer(pix, w, len(r))
        pw, ww, kw = pix[win], w[win], k[win]
        better = ww > best_w[pw]
        best_w[pw[better]] = ww[better]
        best_i[pw[better]] = kw[better]
    hit = best_i >= 0
    if not hit.any():
        return
    pix = np.nonzero(hit)[0]
    k = best_i[pix]
    i_, j_ = pix // W, pix % W
    du = ((j_ - W / 2 + 0.5) * p) - cv[k, 0]
    dv = ((H / 2 - i_ - 0.5) * p) - cv[k, 1]
    dw = best_w[pix] - cv[k, 2]
    nv = np.column_stack([du, dv, dw]) / r[k][:, None]
    sel = np.zeros((H, W), bool); sel.flat[pix] = True
    w_img = np.full((H, W), -np.inf); w_img.flat[pix] = best_w[pix]
    # world hit point and normal (for the texture and the layer stack)
    Minv = view.M().T
    A = np.asarray(view.A)
    nq = np.column_stack([nv[:, :2] @ A.T, nv[:, 2]])          # view -> chamber (rotation only)
    nwld = nq @ Minv.T
    pw_ = S["c"][k] + nwld * r[k][:, None]
    # layer stack: coating, body, core along the beam
    coat_t = S["coat_t"][k] / np.maximum(nv[:, 2], 0.15)
    rho2 = du * du + dv * dv
    cr = S["core_r"][k]
    has_core = (cr > 0) & (rho2 < cr * cr)
    core_top = cv[k, 2] + np.sqrt(np.maximum(cr * cr - rho2, 0))
    bur_d = np.where(has_core, best_w[pix] - core_top, np.inf)
    bur_t = np.where(has_core, 2 * np.sqrt(np.maximum(cr * cr - rho2, 0)), 0.0)

    def img(vals, dtype=np.float64, fill=0):
        a = np.full((H, W), fill, dtype=dtype)
        a.flat[pix] = vals
        return a
    n_img = np.zeros((H, W, 3)); n_img.reshape(-1, 3)[pix] = nv
    p_img = np.zeros((H, W, 3)); p_img.reshape(-1, 3)[pix] = pw_
    upd = gb.take(sel, w_img, n=n_img, body=img(S["mat"][k], np.int8), coat=img(S["coat"][k], np.int8),
                  coat_t=img(coat_t), bur=img(S["core_mat"][k], np.int8), bur_d=img(bur_d, fill=np.inf),
                  bur_t=img(bur_t), chan=img(S["chan"][k], fill=1.0), p=p_img, kind=img(2, np.int8))
    # texture: displacement in the sphere's own frame (rotates with nothing: spheres are round), per sphere salt
    if upd.any():
        loc = (pw_ - S["c"][k]) + (_u(S["salt"][k], salt=3)[:, None] * 4.0e4)
        nl = nwld
        amp = S.get("tex_amp", 0.6)
        d = ms_texture(loc, nl, max(pixel_nm, view.detail_nm), 7, amp, 2.0 * r[k], rel_clip=S.get("tex_clip", 0.03))
        dimg = img(d)
        gb.disp[upd] = dimg[upd]


def _poly_planes(half, trunc, R):
    """Planes (normal, offset) of a cube of half edge `half` with corners cut by octahedron planes at
    |x|+|y|+|z| <= trunc*half (trunc 3: no cut), rotated by R.  Returns n (K, 3), d (K,)."""
    n = [np.array(v, float) for v in ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1))]
    d = [half] * 6
    if trunc < 2.999:
        for sx in (1, -1):
            for sy in (1, -1):
                for sz in (1, -1):
                    n.append(np.array([sx, sy, sz], float) / math.sqrt(3))
                    d.append(trunc * half / math.sqrt(3))
    n = np.array(n) @ R.T
    return n, np.array(d)


def raster_polyhedra(view, gb, P, pixel_nm, chunk=2_000_000):
    """Convex polyhedra P: dict(c (N,3), R (N,3,3), half (N,), trunc (N,), mat, chan, salt)."""
    N = len(P["half"])
    if N == 0:
        return
    H, W = gb.w.shape
    p = view.pixel_nm
    cv = view.to_view(P["c"])
    K = 14
    NV = np.zeros((N, K, 3)); DV = np.full((N, K), 1e30)
    Mv = view.M()
    A = np.asarray(view.A)
    Ainv = np.linalg.inv(A)
    for k in range(N):
        n, d = _poly_planes(P["half"][k], P["trunc"][k], P["R"][k])
        nq = n @ Mv.T                                   # chamber
        # view frame: (u, v) = Ainv (a, b): a normal transforms with A^T (orthogonal A: the same rotation)
        nv = np.column_stack([nq[:, :2] @ A, nq[:, 2]])
        NV[k, :len(d)] = nv
        DV[k, :len(d)] = d + nv @ cv[k]
    rad = P["half"] * math.sqrt(3) * 1.01
    idx, ii, jj = _raster(view, cv, rad, H, W)
    if len(idx) == 0:
        return
    best_w = np.full(H * W, -np.inf)
    best_i = np.full(H * W, -1, np.int64)
    best_f = np.zeros(H * W, np.int64)
    for a, b in _chunks(len(idx), chunk):
        k, i_, j_ = idx[a:b], ii[a:b], jj[a:b]
        u = (j_ - W / 2 + 0.5) * p
        v = (H / 2 - i_ - 0.5) * p
        nk, dk = NV[k], DV[k]                              # (n, K, 3), (n, K)
        rhs = dk - nk[..., 0] * u[:, None] - nk[..., 1] * v[:, None]
        nz = nk[..., 2]
        up = np.where(nz > 1e-9, rhs / np.where(nz > 1e-9, nz, 1), np.inf)
        lo = np.where(nz < -1e-9, rhs / np.where(nz < -1e-9, nz, -1), -np.inf)
        side = np.where(np.abs(nz) <= 1e-9, rhs >= 0, True).all(1)
        wtop = up.min(1)
        f = up.argmin(1)
        ok = side & (wtop >= lo.max(1)) & np.isfinite(wtop)
        k, i_, j_, wtop, f = k[ok], i_[ok], j_[ok], wtop[ok], f[ok]
        pix = i_ * W + j_
        win = _zbuffer(pix, wtop, N)
        pw, ww = pix[win], wtop[win]
        better = ww > best_w[pw]
        best_w[pw[better]] = ww[better]
        best_i[pw[better]] = k[win][better]
        best_f[pw[better]] = f[win][better]
    hit = best_i >= 0
    if not hit.any():
        return
    pix = np.nonzero(hit)[0]
    k = best_i[pix]
    f = best_f[pix]
    nv = NV[k, f]
    sel = np.zeros((H, W), bool); sel.flat[pix] = True
    w_img = np.full((H, W), -np.inf); w_img.flat[pix] = best_w[pix]
    i_, j_ = pix // W, pix % W
    u = (j_ - W / 2 + 0.5) * p
    v = (H / 2 - i_ - 0.5) * p
    # world point
    q_ab = np.column_stack([u, v]) @ A.T + np.asarray(view.off)
    q = np.column_stack([q_ab, best_w[pix]]) - view.shift()
    c3 = np.array([view.centre[0], view.centre[1], 0.0])
    pw_ = q @ Mv + c3
    nwld = np.column_stack([nv[:, :2] @ A.T, nv[:, 2]]) @ Mv

    def img(vals, dtype=np.float64, fill=0):
        a = np.full((H, W), fill, dtype=dtype)
        a.flat[pix] = vals
        return a
    n_img = np.zeros((H, W, 3)); n_img.reshape(-1, 3)[pix] = nv
    p_img = np.zeros((H, W, 3)); p_img.reshape(-1, 3)[pix] = pw_
    upd = gb.take(sel, w_img, n=n_img, body=img(P["mat"][k], np.int8), coat=img(0, np.int8), coat_t=img(0.0),
                  bur=img(0, np.int8), bur_d=img(np.inf, fill=np.inf), bur_t=img(0.0),
                  chan=img(P["chan"][k] * (1 + 0.02 * (f % 3 - 1)), fill=1.0), p=p_img, kind=img(3, np.int8))
    if upd.any():
        loc = np.einsum("nij,ni->nj", P["R"][k], pw_ - P["c"][k]) + _u(P["salt"][k], salt=5)[:, None] * 2e5
        nl = np.einsum("nij,ni->nj", P["R"][k], nwld)
        d = ms_texture(loc, nl, max(pixel_nm, view.detail_nm), 9, 2.5, 2.0 * P["half"][k], rel_clip=0.02)
        gb.disp[upd] = img(d)[upd]


def _quad_raster(Q, H, W):
    """Pixels inside convex quadrilaterals Q (N, 4, 2) given in pixel coordinates (x = column j, y = row i, pixel
    centres at integers): quad index and pixel (i, j), each pixel once per quad."""
    N = len(Q)
    e = np.zeros(0, np.int64)
    if N == 0:
        return e, e, e
    y0 = np.clip(np.ceil(Q[..., 1].min(1)), 0, H - 1).astype(np.int64)
    y1 = np.clip(np.floor(Q[..., 1].max(1)), 0, H - 1).astype(np.int64)
    ok = (Q[..., 1].max(1) >= 0) & (Q[..., 1].min(1) <= H - 1) & (Q[..., 0].max(1) >= 0) & (Q[..., 0].min(1) <= W - 1)
    nr = np.where(ok & (y1 >= y0), y1 - y0 + 1, 0)
    tot = int(nr.sum())
    if tot == 0:
        return e, e, e
    q = np.repeat(np.arange(N), nr)
    row = y0[q] + (np.arange(tot) - np.repeat(np.cumsum(nr) - nr, nr))
    yy = row.astype(np.float64)
    xmin = np.full(tot, np.inf); xmax = np.full(tot, -np.inf)
    for a in range(4):
        P0, P1 = Q[q, a], Q[q, (a + 1) % 4]
        dy = P1[:, 1] - P0[:, 1]
        cross = ((yy - P0[:, 1]) * (yy - P1[:, 1]) <= 0) & (np.abs(dy) > 1e-12)
        xc = P0[:, 0] + (yy - P0[:, 1]) * (P1[:, 0] - P0[:, 0]) / np.where(np.abs(dy) > 1e-12, dy, 1.0)
        xmin = np.where(cross, np.minimum(xmin, xc), xmin)
        xmax = np.where(cross, np.maximum(xmax, xc), xmax)
    j0 = np.clip(np.ceil(xmin), 0, W - 1)
    j1 = np.clip(np.floor(xmax), 0, W - 1)
    good = np.isfinite(xmin) & (xmax >= 0) & (xmin <= W - 1) & (j1 >= j0)
    q, row, j0, j1 = q[good], row[good], j0[good].astype(np.int64), j1[good].astype(np.int64)
    nc = j1 - j0 + 1
    tot = int(nc.sum())
    if tot == 0:
        return e, e, e
    k = np.repeat(np.arange(len(q)), nc)
    jj = j0[k] + (np.arange(tot) - np.repeat(np.cumsum(nc) - nc, nc))
    return q[k], row[k], jj


def raster_cylinders(view, gb, C, pixel_nm, chunk=3_000_000):
    """Cylinder segments C: dict(a, b (N, 3) world axis end points, r (N,), ext (N,) overlap past both ends so the
    segments of a bent fibre join without gaps, mat, chan, salt, s0 (N,) arc length of a along its fibre).
    The first surface along the beam into the G-buffer."""
    N = len(C["r"])
    if N == 0:
        return
    H, W = gb.w.shape
    p = view.pixel_nm
    av, bv = view.to_view(C["a"]), view.to_view(C["b"])
    L = np.linalg.norm(bv - av, axis=1)
    e = (bv - av) / np.maximum(L, EPS)[:, None]
    r, ext = C["r"], C["ext"]
    # footprint: the projected segment, extended by ext and the end discs, widened by r (+1 pixel)
    exy = np.hypot(e[:, 0], e[:, 1])
    t2 = np.where(exy[:, None] > 1e-9, e[:, :2] / np.maximum(exy, 1e-9)[:, None], np.array([1.0, 0.0]))
    n2 = np.column_stack([-t2[:, 1], t2[:, 0]])
    lo = -(ext * exy + r * np.abs(e[:, 2]) + p)
    hi = L * exy + ext * exy + r * np.abs(e[:, 2]) + p
    wd = r + p
    a2 = av[:, :2]
    corners = np.stack([a2 + t2 * lo[:, None] - n2 * wd[:, None], a2 + t2 * hi[:, None] - n2 * wd[:, None],
                        a2 + t2 * hi[:, None] + n2 * wd[:, None], a2 + t2 * lo[:, None] + n2 * wd[:, None]], 1)
    Qpx = np.stack([corners[..., 0] / p + W / 2 - 0.5, H / 2 - 0.5 - corners[..., 1] / p], -1)
    idx, ii, jj = _quad_raster(Qpx, H, W)
    if len(idx) == 0:
        return
    best_w = np.full(H * W, -np.inf)
    best_i = np.full(H * W, -1, np.int64)
    for a_, b_ in _chunks(len(idx), chunk):
        k, i_, j_ = idx[a_:b_], ii[a_:b_], jj[a_:b_]
        q0 = np.column_stack([(j_ - W / 2 + 0.5) * p - av[k, 0], (H / 2 - i_ - 0.5) * p - av[k, 1], -av[k, 2]])
        ek = e[k]
        qe = (q0 * ek).sum(1)
        A_ = 1.0 - ek[:, 2] ** 2
        B_ = q0[:, 2] - qe * ek[:, 2]
        C_ = (q0 * q0).sum(1) - qe * qe - r[k] ** 2
        disc = B_ * B_ - A_ * C_
        ok = (disc > 0) & (A_ > 1e-6)
        w = (-B_ + np.sqrt(np.maximum(disc, 0))) / np.where(A_ > 1e-6, A_, 1.0)
        s_ax = qe + w * ek[:, 2]
        ok &= (s_ax >= -ext[k]) & (s_ax <= L[k] + ext[k])
        k, i_, j_, w = k[ok], i_[ok], j_[ok], w[ok]               # w: the height of the hit (view frame)
        pix = i_ * W + j_
        win = _zbuffer(pix, w, N)
        pw, ww, kw = pix[win], w[win], k[win]
        better = ww > best_w[pw]
        best_w[pw[better]] = ww[better]
        best_i[pw[better]] = kw[better]
    hit = best_i >= 0
    if not hit.any():
        return
    pix = np.nonzero(hit)[0]
    k = best_i[pix]
    i_, j_ = pix // W, pix % W
    u = (j_ - W / 2 + 0.5) * p
    v = (H / 2 - i_ - 0.5) * p
    Q = np.column_stack([u, v, best_w[pix]]) - av[k]
    s_ax = (Q * e[k]).sum(1)
    nv = Q - s_ax[:, None] * e[k]
    nv /= np.linalg.norm(nv, axis=1, keepdims=True) + EPS
    sel = np.zeros((H, W), bool); sel.flat[pix] = True
    w_img = np.full((H, W), -np.inf); w_img.flat[pix] = best_w[pix]
    Mv = view.M()
    A = np.asarray(view.A)
    q_ab = np.column_stack([u, v]) @ A.T + np.asarray(view.off)
    q = np.column_stack([q_ab, best_w[pix]]) - view.shift()
    c3 = np.array([view.centre[0], view.centre[1], 0.0])
    pw_ = q @ Mv + c3
    nwld = np.column_stack([nv[:, :2] @ A.T, nv[:, 2]]) @ Mv

    def img(vals, dtype=np.float64, fill=0):
        a = np.full((H, W), fill, dtype=dtype)
        a.flat[pix] = vals
        return a
    n_img = np.zeros((H, W, 3)); n_img.reshape(-1, 3)[pix] = nv
    p_img = np.zeros((H, W, 3)); p_img.reshape(-1, 3)[pix] = pw_
    upd = gb.take(sel, w_img, n=n_img, body=img(C["mat"][k], np.int8), coat=img(0, np.int8), coat_t=img(0.0),
                  bur=img(0, np.int8), bur_d=img(np.inf, fill=np.inf), bur_t=img(0.0), chan=img(C["chan"][k], fill=1.0),
                  p=p_img, kind=img(2, np.int8))
    if upd.any():
        px_t = max(pixel_nm, view.detail_nm)
        d = ms_texture(pw_, nwld, px_t, 11, C.get("tex_amp", 3.0), 2.0 * r[k], rel_clip=0.05)
        # striations along the fibre: noise on (arc around the axis, length along it / 6)
        ew = C["b"][k] - C["a"][k]
        ew /= np.linalg.norm(ew, axis=1, keepdims=True) + EPS
        e1 = np.cross(ew, np.array([0.0, 0.0, 1.0]))
        e1 /= np.linalg.norm(e1, axis=1, keepdims=True) + EPS
        e2 = np.cross(ew, e1)
        phi = np.arctan2((nwld * e2).sum(1), (nwld * e1).sum(1))
        arc = phi * r[k]
        along = C["s0"][k] + ((pw_ - C["a"][k]) * ew).sum(1)
        fid = C["salt"][k]
        stri = np.zeros(len(k))
        for f_ in np.unique(fid):                       # per fibre: its own noise, coordinates of moderate range
            m = fid == f_
            stri[m] = spec.fbm(arc[m], along[m] / 6.0, px_t, 23 + 7 * int(f_), amp_at_100nm=C.get("stri_amp", 4.0),
                               octaves=6)
        d = d + np.clip(stri, -0.03 * r[k], 0.03 * r[k])
        gb.disp[upd] = img(d)[upd]


# ===================================================================================== the specimens
def _region(view, z_lo, z_hi, margin):
    """World x, y bounding box of what the rays see between heights z_lo and z_hi (chamber is not needed: the
    rays are parallel, so the corners of the image at both heights bound the region)."""
    W, H, p = view.width, view.height, view.pixel_nm
    corners = []
    for (j, i) in ((0, 0), (W - 1, 0), (0, H - 1), (W - 1, H - 1)):
        u = (j - W / 2 + 0.5) * p
        v = (H / 2 - i - 0.5) * p
        ab = np.asarray(view.A) @ np.array([u, v]) + np.asarray(view.off)
        for zz in (z_lo, z_hi):
            # point on the ray with world z = zz: solve along the ray
            q0 = np.array([ab[0], ab[1], 0.0]) - view.shift()
            Mt = view.M().T
            d = Mt @ np.array([0, 0, -1.0])
            s0 = Mt @ q0
            t = (s0[2] - zz) / (-d[2]) if abs(d[2]) > 1e-9 else 0.0
            s = s0 + t * d
            corners.append(s[:2] + np.array(view.centre))
    c = np.array(corners)
    return c[:, 0].min() - margin, c[:, 0].max() + margin, c[:, 1].min() - margin, c[:, 1].max() + margin


def _zone(x, y, salt, n):
    """Zone of the stub (2 mm squares) -> integer 0..n-1, so different regions have different feature sizes."""
    return (np.floor(_u(np.floor(x / (2 * MM)).astype(np.int64), np.floor(y / (2 * MM)).astype(np.int64), salt=salt) * n)
            ).astype(int)


# ---------------------------------------------------------------- spheres
SPHERE_R = (60.0, 95.0, 95.0, 150.0)                 # radius (nm) by zone: 190 nm spheres in most of the stub


def _spheres(view, seed, x0, x1, y0, y1, pixel_nm):
    zone = int(_zone(np.array([(x0 + x1) / 2]), np.array([(y0 + y1) / 2]), seed + 1, 4)[0])
    r0 = SPHERE_R[zone]
    a = 2.0 * r0 * 1.02                               # lattice spacing
    Dd = 22.0 * a                                     # domain size
    out = {k: [] for k in ("c", "r", "mat", "core_r")}
    film = r0 < 1.2 * pixel_nm
    if film:
        return None, r0
    gx0, gx1 = int(math.floor(x0 / Dd)) - 1, int(math.floor(x1 / Dd)) + 1
    gy0, gy1 = int(math.floor(y0 / Dd)) - 1, int(math.floor(y1 / Dd)) + 1
    GX, GY = np.meshgrid(np.arange(gx0, gx1 + 1), np.arange(gy0, gy1 + 1))
    GX, GY = GX.ravel(), GY.ravel()

    def seedpos(gx, gy):
        return ((gx + 0.15 + 0.7 * _u(gx, gy, salt=seed * 31 + 1)) * Dd, (gy + 0.15 + 0.7 * _u(gx, gy, salt=seed * 31 + 2)) * Dd)
    sxa, sya = seedpos(GX, GY)
    sec = int(seed)
    a1 = np.array([a, 0.0]); a2 = np.array([a / 2, a * math.sqrt(3) / 2])
    nL = int(math.ceil(1.6 * Dd / a)) + 2
    I, J = np.meshgrid(np.arange(-nL, nL + 1), np.arange(-nL, nL + 1))
    I, J = I.ravel().astype(np.float64), J.ravel().astype(np.float64)
    for gx, gy, sx, sy in zip(GX, GY, sxa, sya):
        if sx < x0 - Dd or sx > x1 + Dd or sy < y0 - Dd or sy > y1 + Dd:
            continue
        if _u(gx, gy, salt=sec * 31 + 3) < 0.02:          # bare substrate
            continue
        th = _u(gx, gy, salt=sec * 31 + 4) * math.pi / 3
        R2 = np.array([[math.cos(th), -math.sin(th)], [math.sin(th), math.cos(th)]])
        L = np.column_stack([I, J]) @ np.array([a1, a2]) @ R2.T + np.array([sx, sy])
        L += (np.array([_u(gx, gy, salt=sec * 31 + 5), _u(gx, gy, salt=sec * 31 + 6)]) - 0.5) * a
        inb = (L[:, 0] > x0 - 2 * a) & (L[:, 0] < x1 + 2 * a) & (L[:, 1] > y0 - 2 * a) & (L[:, 1] < y1 + 2 * a)
        L = L[inb]
        ij = np.column_stack([I, J])[inb].astype(np.int64)
        if len(L) == 0:
            continue
        # keep the points of this domain (nearest domain seed among the 3 x 3 neighbours), away from its border
        d_own = np.hypot(L[:, 0] - sx, L[:, 1] - sy)
        gap = np.full(len(L), np.inf)
        for ox in (-1, 0, 1):
            for oy in (-1, 0, 1):
                if ox == 0 and oy == 0:
                    continue
                nx_, ny_ = seedpos(gx + ox, gy + oy)
                d2 = np.hypot(L[:, 0] - nx_, L[:, 1] - ny_)
                sep = math.hypot(nx_ - sx, ny_ - sy)
                gap = np.minimum(gap, (d2 * d2 - d_own * d_own) / (2 * sep))
        keep = gap > 0.45 * a
        L, ij = L[keep], ij[keep]
        uu = _u(ij[:, 0], ij[:, 1], salt=sec * 977 + gx * 7 + gy * 13)
        vac = uu < 0.05
        L, ij, uu = L[~vac], ij[~vac], uu[~vac]
        jit = (np.column_stack([_u(ij[:, 0], ij[:, 1], salt=sec * 5 + gx), _u(ij[:, 0], ij[:, 1], salt=sec * 6 + gy)]) - 0.5) * 0.05 * a
        L = L + jit
        r = r0 * (1 + 0.035 * _gauss01(_u(ij[:, 0], ij[:, 1], salt=sec * 11 + gx * 3 + gy)))
        out["c"].append(np.column_stack([L, r]))
        out["r"].append(r)
        out["mat"].append(np.full(len(r), SIO2, np.int8))
        out["core_r"].append(np.where(uu > 0.85, 0.5 * r, 0.0))
        # second layer in the hollows of up-triangles, where the domain's coverage noise says so
        p2 = 0.75 * _u(gx, gy, salt=sec * 31 + 8)
        if p2 > 0.15:
            T = L[:, :2] + (a1 + a2) @ R2.T / 3.0
            pt = _u(ij[:, 0], ij[:, 1], salt=sec * 13 + 77 + gx)
            cov = 0.5 + _noise2(T[:, 0], T[:, 1], 6 * a, sec * 41 + gx * 5 + gy) * 1.6
            take = pt < p2 * np.clip(cov, 0, 1)
            if take.any():
                T = T[take]
                r2 = np.full(len(T), r0)
                out["c"].append(np.column_stack([T, r0 + 2 * r0 * math.sqrt(2.0 / 3.0) * np.ones(len(T))]))
                out["r"].append(r2)
                out["mat"].append(np.full(len(T), SIO2, np.int8))
                out["core_r"].append(np.zeros(len(T)))
    if not out["r"]:
        return dict(c=np.zeros((0, 3)), r=np.zeros(0), mat=np.zeros(0, np.int8), core_r=np.zeros(0)), r0
    S = {k: np.concatenate(v) for k, v in out.items()}
    S["c"] = S["c"].copy()
    S["c"][:, 2] = np.where(S["c"][:, 2] > 1.5 * S["r"], S["c"][:, 2], S["r"])     # first layer rests on z = 0
    return S, r0


# ---------------------------------------------------------------- cubes
def _rand_rot(u1, u2, u3):
    """Uniform random rotation from three uniforms (Shoemake)."""
    q1 = np.sqrt(1 - u1) * np.sin(2 * np.pi * u2)
    q2 = np.sqrt(1 - u1) * np.cos(2 * np.pi * u2)
    q3 = np.sqrt(u1) * np.sin(2 * np.pi * u3)
    q4 = np.sqrt(u1) * np.cos(2 * np.pi * u3)
    x, y, z, w = q1, q2, q3, q4
    return np.stack([np.stack([1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)], -1),
                     np.stack([2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)], -1),
                     np.stack([2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)], -1)], -2)


CUBE_EDGE = (1500.0, 3000.0, 3000.0, 4500.0)          # median edge (nm) by zone


def _cubes(view, seed, x0, x1, y0, y1, pixel_nm):
    zone = int(_zone(np.array([(x0 + x1) / 2]), np.array([(y0 + y1) / 2]), seed + 2, 4)[0])
    am = CUBE_EDGE[zone]
    if am / 2 < 2.0 * pixel_nm:
        return None, am
    cell = 1.9 * am
    gx0, gx1 = int(math.floor(x0 / cell)) - 2, int(math.floor(x1 / cell)) + 2
    gy0, gy1 = int(math.floor(y0 / cell)) - 2, int(math.floor(y1 / cell)) + 2
    GX, GY = np.meshgrid(np.arange(gx0, gx1 + 1), np.arange(gy0, gy1 + 1))
    GX, GY = GX.ravel().astype(np.int64), GY.ravel().astype(np.int64)
    out = []
    for slot in range(4):                             # 2 on the substrate, 2 piled
        s = seed * 101 + slot * 17
        keep = _u(GX, GY, salt=s) < (0.95, 0.75, 0.55, 0.30)[slot]
        gx, gy = GX[keep], GY[keep]
        n = len(gx)
        if n == 0:
            continue
        edge = am * np.exp(0.35 * _gauss01(_u(gx, gy, salt=s + 1)))
        edge = np.clip(edge, 0.25 * am, 2.7 * am)
        cx = (gx + _u(gx, gy, salt=s + 2)) * cell
        cy = (gy + _u(gx, gy, salt=s + 3)) * cell
        flat = (_u(gx, gy, salt=s + 4) < (0.85, 0.7, 0.35, 0.3)[slot])
        az = _u(gx, gy, salt=s + 5) * 2 * np.pi
        Rf = np.zeros((n, 3, 3))
        Rf[:, 0, 0] = np.cos(az); Rf[:, 0, 1] = -np.sin(az); Rf[:, 1, 0] = np.sin(az); Rf[:, 1, 1] = np.cos(az)
        Rf[:, 2, 2] = 1
        Rr = _rand_rot(_u(gx, gy, salt=s + 6), _u(gx, gy, salt=s + 7), _u(gx, gy, salt=s + 8))
        R = np.where(flat[:, None, None], Rf, Rr)
        trunc = np.full(n, 3.0)                       # actual cubes (no truncated corners)
        half = edge / 2
        # lowest point of the (truncated) cube for the resting height
        ul = R[:, 2, :]                               # world z axis in the cube frame (rows of R)
        low = -half * np.minimum(np.abs(ul).sum(1), trunc * np.abs(ul).max(1))
        base = np.where(slot < 2, 0.0, am * (0.35 + 0.6 * _u(gx, gy, salt=s + 11)))
        cz = -low + base
        mat = np.where(_u(gx, gy, salt=s + 12) < 0.08, CU2O, MGO).astype(np.int8)
        chan = 1 + 0.06 * (_u(gx, gy, salt=s + 13) - 0.5)
        out.append(dict(c=np.column_stack([cx, cy, cz]), R=R, half=half, trunc=trunc, mat=mat, chan=chan,
                        salt=(gx * 1000003 + gy * 31 + slot).astype(np.int64)))
    P = {k: np.concatenate([o[k] for o in out]) for k in out[0]} if out else None
    if P is not None:
        m = (P["c"][:, 0] > x0 - 3 * am) & (P["c"][:, 0] < x1 + 3 * am) & (P["c"][:, 1] > y0 - 3 * am) & (P["c"][:, 1] < y1 + 3 * am)
        P = {k: v[m] for k, v in P.items()}
    return P, am


# ---------------------------------------------------------------- pollen (raspberry particles)
POLLEN_R = (250.0, 330.0, 330.0, 450.0)


def _fib_sphere(n):
    k = np.arange(n) + 0.5
    phi = np.arccos(1 - 2 * k / n)
    th = np.pi * (1 + 5 ** 0.5) * k
    return np.column_stack([np.cos(th) * np.sin(phi), np.sin(th) * np.sin(phi), np.cos(phi)])


def _pollen(view, seed, x0, x1, y0, y1, pixel_nm):
    zone = int(_zone(np.array([(x0 + x1) / 2]), np.array([(y0 + y1) / 2]), seed + 3, 4)[0])
    Rm = POLLEN_R[zone]
    if Rm < 1.5 * pixel_nm:
        return None, None, Rm
    cell = 2.15 * Rm
    gx0, gx1 = int(math.floor(x0 / cell)) - 2, int(math.floor(x1 / cell)) + 2
    gy0, gy1 = int(math.floor(y0 / cell)) - 2, int(math.floor(y1 / cell)) + 2
    GX, GY = np.meshgrid(np.arange(gx0, gx1 + 1), np.arange(gy0, gy1 + 1))
    GX, GY = GX.ravel().astype(np.int64), GY.ravel().astype(np.int64)
    s = seed * 211
    dens = np.clip(0.85 + 1.2 * _noise2((GX + 0.5) * cell, (GY + 0.5) * cell, 12 * Rm, s + 9), 0.15, 1.0)
    keep = _u(GX, GY, salt=s) < dens
    gx, gy = GX[keep], GY[keep]
    R = np.clip(Rm * np.exp(0.18 * _gauss01(_u(gx, gy, salt=s + 1))), 0.5 * Rm, 1.8 * Rm)
    cx = (gx + 0.5 + 0.35 * (_u(gx, gy, salt=s + 2) - 0.5)) * cell
    cy = (gy + 0.5 + 0.35 * (_u(gx, gy, salt=s + 3) - 0.5)) * cell
    stacked = _u(gx, gy, salt=s + 4) < 0.12
    cz = R + np.where(stacked, 1.1 * R, 0.0)
    cx = cx + np.where(stacked, 0.5 * cell, 0.0)
    m = (cx > x0 - 2 * cell) & (cx < x1 + 2 * cell) & (cy > y0 - 2 * cell) & (cy < y1 + 2 * cell)
    gx, gy, R, cx, cy, cz = gx[m], gy[m], R[m], cx[m], cy[m], cz[m]
    n = len(R)
    coat = 4.0
    cores = dict(c=np.column_stack([cx, cy, cz]), r=R, mat=np.full(n, PS, np.int8), coat=np.full(n, AUPD, np.int8),
                 coat_t=np.full(n, coat), core_r=np.zeros(n), core_mat=np.zeros(n, np.int8), chan=np.ones(n),
                 salt=(gx * 7919 + gy).astype(np.int64), tex_amp=1.0, tex_clip=0.02)
    rho = 0.075 * R
    bumps = None
    if len(rho) and np.median(rho) >= 1.2 * pixel_nm:
        gview = view.M().T @ np.array([0, 0, 1.0])          # towards the gun, in the specimen frame
        cs, rs, sal = [], [], []
        for k in range(n):
            nb = int(0.85 * 4 * (R[k] / rho[k]) ** 2)
            U = _fib_sphere(nb)
            Rot = _rand_rot(*[np.array([_u(gx[k], gy[k], salt=s + 20 + q)]) for q in range(3)])[0]
            U = U @ Rot.T
            jit = (np.column_stack([_u(np.arange(nb), gx[k], gy[k], salt=s + 30 + q) for q in range(3)]) - 0.5) * 0.5 * rho[k] / R[k]
            U = U + jit
            U /= np.linalg.norm(U, axis=1, keepdims=True)
            # bumps facing the substrate are not seen; keep a margin for tilts up to 70 deg
            vis = U @ gview > -0.2
            U = U[vis]
            rb = rho[k] * (1 + 0.08 * _gauss01(_u(np.arange(len(U)), gx[k], salt=s + 40)))
            cs.append(cores["c"][k] + U * (R[k] + 0.25 * rb)[:, None])
            rs.append(rb)
            sal.append(np.full(len(U), k))
        c = np.concatenate(cs); r = np.concatenate(rs)
        nb = len(r)
        bumps = dict(c=c, r=r, mat=np.full(nb, SIO2, np.int8), coat=np.full(nb, AUPD, np.int8), coat_t=np.full(nb, coat),
                     core_r=np.zeros(nb), core_mat=np.zeros(nb, np.int8), chan=np.ones(nb),
                     salt=np.concatenate(sal).astype(np.int64) * 131 + 7, tex_amp=0.5, tex_clip=0.03)
    else:
        cores["tex_amp"] = 6.0                          # bumps below the pixel: a bumpy texture on the cores
        cores["tex_clip"] = 0.06
    return cores, bumps, Rm


# ---------------------------------------------------------------- tin balls (full spheres)
TIN_LEVELS = [(8000, 0.10), (2600, 0.18), (850, 0.30), (280, 0.40), (95, 0.45), (32, 0.45), (11, 0.45)]


def _tin_balls(view, seed, x0, x1, y0, y1, pixel_nm):
    """Full tin spheres resting on the carbon (the balls of specimen._balls: the same cells, sizes and positions),
    one candidate per cell of each level; levels below 1.2 pixels are not drawn."""
    salt = int(seed) * 1000 + 17 * 1
    cs, rs, sal = [], [], []
    for li, (r0, prob) in enumerate(TIN_LEVELS):
        if r0 < 1.2 * pixel_nm:
            continue
        cell = 4.0 * r0
        gx0, gx1 = int(math.floor(x0 / cell)) - 1, int(math.floor(x1 / cell)) + 1
        gy0, gy1 = int(math.floor(y0 / cell)) - 1, int(math.floor(y1 / cell)) + 1
        if (gx1 - gx0 + 1) * (gy1 - gy0 + 1) > 8_000_000:
            continue
        GX, GY = np.meshgrid(np.arange(gx0, gx1 + 1, dtype=np.int64), np.arange(gy0, gy1 + 1, dtype=np.int64))
        GX, GY = GX.ravel(), GY.ravel()
        s_ = salt + 7919 * li
        f32 = lambda q: spec._hash(GX, GY, s_ + q).astype(np.float32).astype(np.float64)     # noqa: E731
        keep = f32(0) < prob
        rc = 0.25 * (0.55 + 0.9 * f32(1))
        span = 1.0 - 2.0 * rc
        cx = (GX + rc + span * f32(2)) * cell
        cy = (GY + rc + span * f32(3)) * cell
        r = rc * cell
        cs.append(np.column_stack([cx, cy, r])[keep]); rs.append(r[keep])
        sal.append((GX * 1000003 + GY * 31 + li)[keep])
    if not rs:
        return None
    c = np.concatenate(cs); r = np.concatenate(rs); n = len(r)
    return dict(c=c, r=r, mat=np.full(n, SN, np.int8), coat=np.zeros(n, np.int8), coat_t=np.zeros(n),
                core_r=np.zeros(n), core_mat=np.zeros(n, np.int8), chan=1 + 0.04 * (_u(np.arange(n), salt=salt) - 0.5),
                salt=np.concatenate(sal).astype(np.int64), tex_amp=3.0, tex_clip=0.04)


# ---------------------------------------------------------------- silk paper (cylindrical fibres)
PAPER_SOLID_MAX_PX = 2000.0          # coarser pixels: the paper as a height field (specimen._paper)


def _paper_fibres(view, seed, x0, x1, y0, y1, pixel_nm):
    """The filaments and fibrils of paper.py as cylinders along their centre lines (polylines fine enough that the
    chords stay within a third of a pixel of the curve) and spheres closing their ends."""
    from . import paper as pp
    salt = int(seed) * 1000 + 17 * 3
    fl = pp._fibres(x0 / 1e3, x1 / 1e3, y0 / 1e3, y1 / 1e3, salt)
    A_, B_, R_, X_, S_, F_, caps, capr = [], [], [], [], [], [], [], []
    for nf, f in enumerate(fl):
        kind, rad = f[0], f[5] * 1e3
        if rad < 0.7 * pixel_nm:
            continue
        amp, lam, az, lz = f[6], f[7], f[9], f[10]
        rc = min(lam * lam / (4 * math.pi ** 2 * max(amp, 1e-6)), lz * lz / (4 * math.pi ** 2 * max(az, 1e-6)))   # um
        L = float(np.clip(math.sqrt(8 * rc * 0.33 * pixel_nm / 1e3), 0.5, 25.0))
        X, Y, Z, Sv = pp._polyline(f, L / 6.0)
        P = np.column_stack([X, Y, Z]) * 1e3
        a, b = P[:-1], P[1:]
        reach = rad + 1e3
        inb = ((np.maximum(a[:, 0], b[:, 0]) + reach > x0) & (np.minimum(a[:, 0], b[:, 0]) - reach < x1) &
               (np.maximum(a[:, 1], b[:, 1]) + reach > y0) & (np.minimum(a[:, 1], b[:, 1]) - reach < y1))
        if not inb.any():
            continue
        d = b - a
        dn = d / (np.linalg.norm(d, axis=1, keepdims=True) + EPS)
        cosang = np.clip((dn[1:] * dn[:-1]).sum(1), -1, 1) if len(dn) > 1 else np.ones(0)
        th = float(np.arccos(cosang).max()) if len(cosang) else 0.0
        ext = rad * math.tan(min(th, 1.0) / 2 + 1e-3) + pixel_nm
        A_.append(a[inb]); B_.append(b[inb]); R_.append(np.full(inb.sum(), rad)); X_.append(np.full(inb.sum(), ext))
        S_.append(Sv[:-1][inb] * 1e3); F_.append(np.full(inb.sum(), nf))
        for e_ in (P[0], P[-1]):
            if x0 - reach < e_[0] < x1 + reach and y0 - reach < e_[1] < y1 + reach:
                caps.append(e_); capr.append(rad)
    if not A_:
        return None, None
    n = sum(len(a) for a in A_)
    fid = np.concatenate(F_)
    C = dict(a=np.concatenate(A_), b=np.concatenate(B_), r=np.concatenate(R_), ext=np.concatenate(X_),
             s0=np.concatenate(S_), mat=np.full(n, SILK, np.int8), chan=1 + 0.03 * (_u(fid, salt=salt) - 0.5),
             salt=fid.astype(np.int64), tex_amp=3.0, stri_amp=5.0)
    S = None
    if caps:
        m = len(caps)
        S = dict(c=np.array(caps), r=np.array(capr), mat=np.full(m, SILK, np.int8), coat=np.zeros(m, np.int8),
                 coat_t=np.zeros(m), core_r=np.zeros(m), core_mat=np.zeros(m, np.int8), chan=np.ones(m),
                 salt=np.arange(m, dtype=np.int64) + salt, tex_amp=3.0, tex_clip=0.05)
    return C, S


# ---------------------------------------------------------------- fracture surface (3-D Voronoi grains)
GRAIN = (900.0, 1600.0, 2500.0, 3800.0)               # grain size (nm) by zone


class Fracture:
    """Intergranular fracture of a polycrystal: grains are the Voronoi cells of a jittered 3-D grid of seeds; the
    grains below a wavy crack surface stay (5 % pulled out), a quarter of those just above it are cleaved
    (transgranular facet within 25 deg of the surface). Seeds, states and planes of the cells of a region are
    tabulated once (``prepare``)."""
    JIT = 0.7

    def __init__(self, seed, g):
        self.seed, self.g = int(seed), float(g)
        r = np.random.default_rng(self.seed * 7 + 3)
        self.waves = [(r.uniform(6, 14) * g, r.uniform(0, 2 * np.pi), r.uniform(0, 2 * np.pi), r.uniform(0.5, 1.1) * g)
                      for _ in range(4)]
        self.tab = None

    def crack(self, x, y):
        s = np.zeros_like(np.asarray(x, np.float64))
        for L, a, ph, A in self.waves:
            s = s + A * np.sin(2 * np.pi * (x * math.cos(a) + y * math.sin(a)) / L + ph)
        return s

    # ---- per cell, from the hash
    def _seed_hash(self, ix, iy, iz):
        g, J, sd = self.g, self.JIT, self.seed
        return np.stack([(ix + 0.5 + J * (_u(ix, iy, iz, salt=sd * 3 + 1) - 0.5)) * g,
                         (iy + 0.5 + J * (_u(ix, iy, iz, salt=sd * 3 + 2) - 0.5)) * g,
                         (iz + 0.5 + J * (_u(ix, iy, iz, salt=sd * 3 + 3) - 0.5)) * g], -1)

    def _cell_props(self, ix, iy, iz):
        sd, g = self.seed, self.g
        c = self._seed_hash(ix, iy, iz)
        lev = self.crack(c[..., 0], c[..., 1])
        kept = c[..., 2] < lev + 0.45 * g * (_u(ix, iy, iz, salt=sd * 3 + 4) - 0.5)
        pulled = _u(ix, iy, iz, salt=sd * 3 + 5) < 0.05
        clv = (~kept) & (c[..., 2] < lev + 0.6 * g) & (_u(ix, iy, iz, salt=sd * 3 + 6) < 0.25)
        state = np.where(kept & ~pulled, 1, np.where(clv, 2, 0)).astype(np.int8)
        th = np.radians(25.0) * np.sqrt(_u(ix, iy, iz, salt=sd * 3 + 7))
        ph = 2 * np.pi * _u(ix, iy, iz, salt=sd * 3 + 8)
        n = np.stack([np.sin(th) * np.cos(ph), np.sin(th) * np.sin(ph), np.cos(th)], -1)
        lc = lev + 0.3 * g * (_u(ix, iy, iz, salt=sd * 3 + 9) - 0.5)
        o = (n * np.stack([c[..., 0], c[..., 1], lc], -1)).sum(-1)
        has = _u(ix, iy, iz, salt=sd * 3 + 11) < 0.6
        ioff = (np.stack([_u(ix, iy, iz, salt=sd * 3 + 12 + q) for q in range(3)], -1) - 0.5) * 0.7 * g
        ir = np.where(has, g * (0.10 + 0.20 * _u(ix, iy, iz, salt=sd * 3 + 15)), 0.0)
        chan = 1 + 0.10 * (_u(ix, iy, iz, salt=sd * 3 + 21) - 0.5)
        return dict(c=c, state=state, n=n, o=o, ic=c + ioff, ir=ir, chan=chan)

    def prepare(self, x0, x1, y0, y1):
        """Tabulate the cells under a region (world nm)."""
        g = self.g
        amp = sum(w[3] for w in self.waves)
        self.lo = np.array([math.floor(x0 / g) - 3, math.floor(y0 / g) - 3, math.floor(-amp / g) - 4], np.int64)
        hi = np.array([math.floor(x1 / g) + 3, math.floor(y1 / g) + 3, math.floor(amp / g) + 6], np.int64)
        self.shape = tuple(int(v) for v in (hi - self.lo + 1))
        I = np.indices(self.shape).reshape(3, -1).T + self.lo
        props = self._cell_props(I[:, 0], I[:, 1], I[:, 2])
        self.tab = {k: v.reshape(self.shape + v.shape[1:]) for k, v in props.items()}

    def get(self, key, idx):
        """Property of cells idx (..., 3) from the table (hash outside it)."""
        if self.tab is not None:
            j = idx - self.lo
            ok = ((j >= 0) & (j < np.array(self.shape))).all(-1)
            if ok.all():
                return self.tab[key][j[..., 0], j[..., 1], j[..., 2]]
        return self._cell_props(idx[..., 0], idx[..., 1], idx[..., 2])[key]

    def nearest(self, pts):
        g = self.g
        b = np.floor(pts / g).astype(np.int64)
        best = np.full(len(pts), np.inf); bi = b.copy()
        for ox in (-1, 0, 1):
            for oy in (-1, 0, 1):
                for oz in (-1, 0, 1):
                    ii = b + np.array([ox, oy, oz])
                    c = self.get("c", ii)
                    d = ((c - pts) ** 2).sum(1)
                    m = d < best
                    best[m] = d[m]; bi[m] = ii[m]
        return bi

    OFFS = np.array([[ox, oy, oz] for ox in (-1, 0, 1) for oy in (-1, 0, 1) for oz in (-1, 0, 1)
                     if (ox, oy, oz) != (0, 0, 0)], np.int64)

    def cast(self, s0, d, max_steps=28, chunk=120_000):
        """First hit of rays s0 (N, 3) + t d (unit) with the solid: t, normal (world), grain index (N, 3)."""
        N = len(s0)
        d = np.broadcast_to(np.asarray(d, np.float64), (N, 3))
        t_all = np.zeros(N); n_all = np.zeros((N, 3)); g_all = np.zeros((N, 3), np.int64)
        for a, b in _chunks(N, chunk):
            t_all[a:b], n_all[a:b], g_all[a:b] = self._cast(s0[a:b], d[a:b], max_steps)
        return t_all, n_all, g_all

    def _cast(self, s0, d, max_steps):
        N = len(s0)
        g = self.g
        top = sum(w[3] for w in self.waves) + 2.5 * g          # above every point of the crack surface
        t = np.where(d[:, 2] < -1e-6, (s0[:, 2] - top) / np.maximum(-d[:, 2], 1e-6), 0.0)
        t = np.maximum(t, 0.0)
        for _ in range(4):                                     # move down to 2.5 g above the local crack surface
            p = s0 + t[:, None] * d
            lev = self.crack(p[:, 0], p[:, 1]) + 2.5 * g
            t = np.maximum(t + np.where(d[:, 2] < -1e-6, (p[:, 2] - lev) / np.maximum(-d[:, 2], 1e-6), 0.0) * 0.8, t)
        cur = self.nearest(s0 + t[:, None] * d)
        t_hit = np.full(N, np.nan)
        nrm = np.zeros((N, 3)); nrm[:, 2] = 1
        gidx = cur.copy()
        st0 = self.get("state", cur)
        solid0 = st0 == 1
        t_hit[solid0] = t[solid0]
        act = np.nonzero(~solid0)[0]
        offs = self.OFFS
        for _ in range(max_steps):
            if len(act) == 0:
                break
            check()
            ci = cur[act]
            ti = t[act]
            ca = self.get("c", ci)
            nb = ci[:, None, :] + offs[None]
            cb = self.get("c", nb)
            nv = cb - ca[:, None]
            mid = 0.5 * (cb + ca[:, None])
            so, da = s0[act], d[act]
            den = np.einsum("nkj,nj->nk", nv, da)
            num = np.einsum("nkj,nkj->nk", nv, mid - so[:, None])
            tk = np.where(den > 1e-12, num / np.where(den > 1e-12, den, 1), np.inf)
            tk = np.where(tk > ti[:, None] - 1e-6, tk, np.inf)
            kmin = tk.argmin(1)
            t_out = tk[np.arange(len(act)), kmin]
            # a cleaved grain: does the ray cross its cleavage plane inside the cell?
            sta = self.get("state", ci)
            n_c, o_c = self.get("n", ci), self.get("o", ci)
            dn = (n_c * da).sum(1)
            tc = (o_c - (n_c * so).sum(1)) / np.where(np.abs(dn) > 1e-9, dn, 1e-9)
            clv = (sta == 2) & (dn < 0) & (tc <= t_out)
            # entering a cleaved grain below its plane: the facet is the cell boundary (handled as kept)
            if clv.any():
                aa = act[clv]
                t_hit[aa] = np.maximum(tc[clv], ti[clv]); nrm[aa] = n_c[clv]; gidx[aa] = ci[clv]
            go = ~clv & np.isfinite(t_out)
            aa = act[go]
            nxt = nb[np.arange(len(act)), kmin][go]
            stn = self.get("state", nxt)
            cn = self.get("c", nxt)
            # solid: kept, or cleaved and entered below its plane
            pin = so[go] + t_out[go][:, None] * da[go]
            below = ((self.get("n", nxt) * pin).sum(1) < self.get("o", nxt)) & (stn == 2)
            hit = (stn == 1) | below
            ah = aa[hit]
            t_hit[ah] = t_out[go][hit]
            fn = ca[go][hit] - cn[hit]
            nrm[ah] = fn / np.linalg.norm(fn, axis=1, keepdims=True)
            gidx[ah] = nxt[hit]
            cont = ~hit
            cur[aa[cont]] = nxt[cont]
            t[aa[cont]] = t_out[go][cont]
            act = aa[cont]
        miss = np.isnan(t_hit)
        if miss.any():
            t_hit[miss] = t[miss]
        return t_hit, nrm, gidx

    def inclusion(self, gi):
        return self.get("ic", gi), self.get("ir", gi)


def _fracture_particles(fr, x0, x1, y0, y1, pixel_nm):
    """ZrO2 particles sitting on the facets: about one per grain column, radius 4-10 % of the grain size."""
    g = fr.g
    rmin = 0.04 * g
    if rmin < 0.8 * pixel_nm:
        return None
    gx0, gx1 = int(math.floor(x0 / g)) - 1, int(math.floor(x1 / g)) + 1
    gy0, gy1 = int(math.floor(y0 / g)) - 1, int(math.floor(y1 / g)) + 1
    GX, GY = np.meshgrid(np.arange(gx0, gx1 + 1), np.arange(gy0, gy1 + 1))
    GX, GY = GX.ravel().astype(np.int64), GY.ravel().astype(np.int64)
    sd = fr.seed
    keep = _u(GX, GY, salt=sd * 5 + 1) < 0.7
    gx, gy = GX[keep], GY[keep]
    if len(gx) == 0:
        return None
    px = (gx + _u(gx, gy, salt=sd * 5 + 2)) * g
    py = (gy + _u(gx, gy, salt=sd * 5 + 3)) * g
    s0 = np.column_stack([px, py, fr.crack(px, py) + 3 * g])
    t, n, _ = fr.cast(s0, np.array([0, 0, -1.0]))
    r = g * (0.04 + 0.06 * _u(gx, gy, salt=sd * 5 + 4))
    hitp = s0 + t[:, None] * np.array([0, 0, -1.0])
    c = hitp + 0.25 * r[:, None] * n
    m = len(r)
    return dict(c=c, r=r, mat=np.full(m, ZRO2, np.int8), coat=np.zeros(m, np.int8), coat_t=np.zeros(m),
                core_r=np.zeros(m), core_mat=np.zeros(m, np.int8), chan=np.ones(m), salt=(gx * 31 + gy).astype(np.int64),
                tex_amp=0.4)


# ===================================================================================== scene
def stub_local(view):
    """World coordinates (nm) of a 3-D stub's frame: the stub centre."""
    return STUBS3D[view.stub][0] * MM, STUBS3D[view.stub][1] * MM


def render_gbuffer(view: View):
    """Cast the beam through the specimen on the view's pixel grid."""
    H, W = view.height, view.width
    gb = GBuffer(H, W)
    px = max(view.pixel_nm, 1e-3)
    name = view.stub
    cxs, cys = view.centre
    T = abs(view.tilt_deg)
    # what the rays see: the region of the stub between the lowest and highest point of the specimen
    zmax = {"spheres": 600.0, "cubes": 2.6e4, "fracture": 1.2e4, "pollen": 3.5e3, "tin_balls": 2.5e4,
            "paper": 8.0e4}.get(name, 2.0e4)
    margin = zmax * (1 + math.tan(math.radians(min(T, 80.0))))
    if name in STUBS3D:
        x0, x1, y0, y1 = _region(view, -2e3, zmax, margin)
    # rays start above the highest point of the specimen in the field (chamber height of the region's corners)
    if name in STUBS3D:
        cz = [view.to_view(np.array([[xx, yy, zmax * 1.5 + 1e3]]))[0, 2] for xx in (x0, x1) for yy in (y0, y1)]
    else:
        cz = [view.to_view(np.array([[view.stage[0], view.stage[1], 3e5]]))[0, 2]]
    s0, d = view.rays(z_top=max(cz) + 1e3)
    flat_s0 = s0.reshape(-1, 3)
    # ---------------- substrate / height field (old stubs, the substrate of the new ones, the holder)
    if name != "fracture":
        sub_mat, sub_coat, sub_ct, film = _substrate_kind(name)
        tz = (flat_s0[:, 2] - 0.0) / max(-d[2], 1e-6)
        p = flat_s0 + tz[:, None] * d
        hh = None
        for _ in range(4 if T > 0.5 or name not in STUBS3D else 1):
            hh, mm = _height_field(name, view, p[:, 0], p[:, 1], px)
            tz = (flat_s0[:, 2] - hh) / max(-d[2], 1e-6)
            p = flat_s0 + tz[:, None] * d
        hh, mm = _height_field(name, view, p[:, 0], p[:, 1], px)
        q = view.to_view(np.column_stack([p[:, 0], p[:, 1], hh]))
        w = q[:, 2].reshape(H, W)
        sel = np.ones((H, W), bool)
        mm = mm.reshape(H, W)
        coat_img = np.where(mm == sub_mat, sub_coat, 0).astype(np.int8) if sub_coat else np.zeros((H, W), np.int8)
        gb.take(sel, w, body=mm.astype(np.int8), coat=coat_img, coat_t=np.where(coat_img > 0, sub_ct, 0.0),
                p=np.column_stack([p[:, 0], p[:, 1], hh]).reshape(H, W, 3), kind=np.ones((H, W), np.int8))
    check()
    # ---------------- 3-D primitives
    if name == "spheres":
        S, r0 = _spheres(view, view.seed, x0, x1, y0, y1, px)
        if S is not None and len(S["r"]):
            n = len(S["r"])
            S.update(coat=np.zeros(n, np.int8), coat_t=np.zeros(n), core_mat=np.full(n, AU, np.int8),
                     chan=1 + 0.03 * (_u(np.arange(n), salt=view.seed) - 0.5), salt=np.arange(n, dtype=np.int64) * 7 +
                     np.round(S["c"][:, 0] / 10).astype(np.int64) * 13 + np.round(S["c"][:, 1] / 10).astype(np.int64),
                     tex_amp=0.8, tex_clip=0.03)
            raster_spheres(view, gb, S, px)
    elif name == "cubes":
        P, am = _cubes(view, view.seed, x0, x1, y0, y1, px)
        if P is not None and len(P["half"]):
            raster_polyhedra(view, gb, P, px)
    elif name == "pollen":
        cores, bumps, Rm = _pollen(view, view.seed, x0, x1, y0, y1, px)
        if cores is not None and len(cores["r"]):
            raster_spheres(view, gb, cores, px)
            if bumps is not None:
                raster_spheres(view, gb, bumps, px)
    elif name == "tin_balls":
        S = _tin_balls(view, view.seed, x0, x1, y0, y1, px)
        if S is not None and len(S["r"]):
            raster_spheres(view, gb, S, px)
    elif name == "paper":
        if px <= PAPER_SOLID_MAX_PX:
            C, caps = _paper_fibres(view, view.seed, x0, x1, y0, y1, px)
            if C is not None:
                raster_cylinders(view, gb, C, px)
            if caps is not None:
                raster_spheres(view, gb, caps, px)
    elif name == "fracture":
        zone = int(_zone(np.array([view.stage[0]]), np.array([view.stage[1]]), view.seed + 4, 4)[0])
        fr = Fracture(view.seed, GRAIN[zone])
        if fr.g < 3.0 * px:                              # grains below a few pixels: a rough surface
            tz = flat_s0[:, 2] / max(-d[2], 1e-6)
            p = flat_s0 + tz[:, None] * d
            for _ in range(3):
                hh = fr.crack(p[:, 0], p[:, 1]) + spec.fbm(p[:, 0], p[:, 1], px, view.seed + 17, amp_at_100nm=fr.g / 40, octaves=6)
                tz = (flat_s0[:, 2] - hh) / max(-d[2], 1e-6)
                p = flat_s0 + tz[:, None] * d
            pw = np.column_stack([p[:, 0], p[:, 1], hh])
            w = view.to_view(pw)[:, 2].reshape(H, W)
            gb.take(np.ones((H, W), bool), w, body=np.full((H, W), AL2O3, np.int8), p=pw.reshape(H, W, 3),
                    kind=np.ones((H, W), np.int8))
        else:
            fr.prepare(x0, x1, y0, y1)
            t, nrm, gi = fr.cast(flat_s0, d)
            pw = flat_s0 + t[:, None] * d
            q = view.to_view(pw)
            w = q[:, 2].reshape(H, W)
            nv = view.view_dirs(nrm)
            ic, ir = fr.inclusion(gi)
            oc = pw - ic
            bq = oc @ d
            cq = (oc ** 2).sum(1) - ir ** 2
            disc = bq * bq - cq
            has = (ir > 0) & (disc > 0)
            sq = np.sqrt(np.maximum(disc, 0))
            t1, t2 = -bq - sq, -bq + sq
            bur_d = np.where(has & (t2 > 0), np.maximum(t1, 0), np.inf)
            bur_t = np.where(has & (t2 > 0), t2 - np.maximum(t1, 0), 0.0)
            chan = fr.get("chan", gi)
            gb.take(np.ones((H, W), bool), w, n=nv.reshape(H, W, 3), body=np.full((H, W), AL2O3, np.int8),
                    p=pw.reshape(H, W, 3), bur=np.full((H, W), ZRO2, np.int8), bur_d=bur_d.reshape(H, W),
                    bur_t=bur_t.reshape(H, W), chan=chan.reshape(H, W), kind=np.full((H, W), 4, np.int8))
            d_tex = ms_texture(pw, nrm, max(px, view.detail_nm), view.seed * 3 + 31, 1.6, fr.g, hi=0.3 * fr.g, rel_clip=0.04)
            gb.disp[...] = d_tex.reshape(H, W)
            parts = _fracture_particles(fr, x0, x1, y0, y1, px)
            if parts is not None:
                raster_spheres(view, gb, parts, px)
    # ---------------- texture: displace along the normal; normals of height fields from the depth map
    _finish(gb, px)
    return gb


def _substrate_kind(name):
    """(material, coating material, coating thickness, film) of a 3-D stub's substrate."""
    return {"spheres": (SI, 0, 0.0, False), "cubes": (C, 0, 0.0, False), "pollen": (C, AUPD, 4.0, False)}.get(
        name, (C, 0, 0.0, False))


def _height_field(name, view, x, y, px):
    """Height (nm) and material of the substrate (3-D stubs) or of the twin's height-field specimens."""
    if name in STUBS3D:
        cx, cy = STUBS3D[name][0] * MM, STUBS3D[name][1] * MM
        inside = (x - cx) ** 2 + (y - cy) ** 2 < (STUBS3D[name][2] * MM) ** 2
        mat_s = _substrate_kind(name)[0]
        amp, size = {"spheres": (1.0, 2.0e3), "tin_balls": (2.5, 4.0e3), "paper": (3.0, 2.0e4)}.get(name, (3.0, 5.0e3))
        h = ms_fbm(x, y, max(px, view.detail_nm), view.seed * 13 + 5, amp, size, octaves=5)
        # films where the objects are below the pixel (low magnification)
        film_h, film_m = _film(name, view, x, y, px)
        h = h + film_h
        mat = np.where(film_m > 0, film_m, mat_s)
        if (~inside).any():
            hh, mh = spec.evaluate(x[~inside], y[~inside], px, seed=view.seed)
            h = h.copy(); h[~inside] = hh
            mat = mat.copy(); mat[~inside] = mh
        return h, mat.astype(np.int8)
    h, m = spec.evaluate(x, y, max(px, view.detail_nm), seed=view.seed)
    return h, m


def _film(name, view, x, y, px):
    """Below the pixel the objects form a textured layer (low-magnification view of the same stub)."""
    zeros = np.zeros_like(x)
    if name == "spheres":
        r0 = SPHERE_R[int(_zone(np.array([x.mean()]), np.array([y.mean()]), view.seed + 1, 4)[0])]
        if r0 >= 1.2 * px:
            return zeros, zeros.astype(np.int8)
        Dd = 22.0 * 2.0 * r0 * 1.02
        cov = _noise2(x, y, 3 * Dd, view.seed * 31 + 3) > -0.42
        two = _noise2(x, y, Dd, view.seed * 31 + 8) > 0.1
        h = np.where(cov, 2 * r0 + np.where(two, 1.63 * r0, 0) + spec.fbm(x, y, px, view.seed + 9, amp_at_100nm=r0 / 6, octaves=3), 0)
        return h, np.where(cov, SIO2, 0).astype(np.int8)
    if name == "cubes":
        am = CUBE_EDGE[int(_zone(np.array([x.mean()]), np.array([y.mean()]), view.seed + 2, 4)[0])]
        if am / 2 >= 2.0 * px:
            return zeros, zeros.astype(np.int8)
        # a pile of cubes below the pixel: blocky relief (cell values) of the cube size, plus roughness
        cell = np.floor(x / (1.3 * am)) * 7919 + np.floor(y / (1.3 * am))
        block = _u(cell.astype(np.int64), salt=view.seed * 3 + 1) - 0.5
        h = 1.2 * am + 0.8 * am * block + spec.fbm(x, y, px, view.seed + 11, amp_at_100nm=am / 25, octaves=6)
        return h, np.full(x.shape, MGO, np.int8)
    if name == "paper":
        from . import paper as pp
        salt = int(view.seed) * 1000 + 17 * 3
        if px > PAPER_SOLID_MAX_PX:                     # fibres of a few pixels: the height-field paper
            return spec._paper(x, y, px, salt)
        tape = pp.TAPE_UM * 1e3 + 400.0 * np.sin(x / 37e3 + salt) * np.cos(y / 53e3 - salt)
        return tape, zeros.astype(np.int8)
    if name == "pollen":
        Rm = POLLEN_R[int(_zone(np.array([x.mean()]), np.array([y.mean()]), view.seed + 3, 4)[0])]
        if Rm >= 1.5 * px:
            return zeros, zeros.astype(np.int8)
        cov = _noise2(x, y, 12 * Rm, view.seed * 211 + 9) > -0.45
        h = np.where(cov, 2 * Rm + spec.fbm(x, y, px, view.seed + 13, amp_at_100nm=Rm / 8, octaves=4), 0)
        return h, np.where(cov, PS, 0).astype(np.int8)
    return zeros, zeros.astype(np.int8)


def _finish(gb, px):
    """Apply the texture displacement and compute normals of height-field pixels from the depth map."""
    H, W = gb.w.shape
    bad = ~np.isfinite(gb.w)
    if bad.any():
        gb.w[bad] = np.nanmin(np.where(bad, np.nan, gb.w)) if (~bad).any() else 0.0
    w = gb.w + gb.disp * np.clip(gb.n[..., 2], 0.0, 1.0)
    if H > 1 and W > 1:
        gy, gx = np.gradient(w, px)
        gy = -gy                                         # rows run down, v up
    else:
        gx = gy = np.zeros_like(w)
    hf = gb.kind == 1
    n_hf = np.stack([-gx, -gy, np.ones_like(w)], -1)
    n_hf /= np.linalg.norm(n_hf, axis=-1, keepdims=True)
    # analytic normals of primitives tilted by the texture gradient
    dy, dx = np.gradient(gb.disp, px) if (H > 1 and W > 1) else (np.zeros_like(w), np.zeros_like(w))
    dy = -dy
    n_pr = gb.n - np.stack([np.clip(dx, -2, 2), np.clip(dy, -2, 2), np.zeros_like(w)], -1)
    n_pr /= np.linalg.norm(n_pr, axis=-1, keepdims=True) + EPS
    gb.n = np.where(hf[..., None], n_hf, n_pr)
    gb.w = w


# ===================================================================================== signals
def ko_range_nm(mat, kv):
    z, a, rho = spec.MAT_Z[mat], spec.MAT_A[mat], spec.MAT_RHO[mat]
    return 27.6 * a * kv ** 1.67 / (np.maximum(z, 1.0) ** 0.889 * np.maximum(rho, 0.05))


def eta_tilt(mat, cos_t):
    """Backscatter coefficient at incidence angle theta (cos): Reuter's eta0 scaled with Arnal's tilt law."""
    z = np.maximum(spec.MAT_Z[mat], 1.0)
    from .imaging import reuter_eta
    e0 = reuter_eta(z)
    k = 9.0 / np.sqrt(z)
    return np.clip(e0 * ((1 + np.clip(cos_t, 0.05, 1)) / 2.0) ** (-k), 0.0, 0.95)


def _blur(img, sigma_px):
    from .imaging import _gauss
    return _gauss(img.astype(np.float32), float(sigma_px)).astype(np.float64)


def _visibility(w, px, dir_uv, tan_elev, max_px=160):
    """Fraction of a detector at azimuth dir_uv (image frame) and elevation (tan) seen from every pixel: the depth
    map must stay below the line of sight."""
    H, W = w.shape
    if H < 3 or W < 3:
        return np.ones_like(w)
    du, dv = float(dir_uv[0]), float(dir_uv[1])
    nrm = math.hypot(du, dv) or 1.0
    du, dv = du / nrm, dv / nrm
    jj, ii = np.meshgrid(np.arange(W, dtype=np.float32), np.arange(H, dtype=np.float32))
    worst = np.full((H, W), -np.inf, np.float32)
    w32 = w.astype(np.float32)
    s = 1.0
    while s < max_px and s < max(H, W):
        mx = jj + du * s
        my = ii - dv * s
        ws = cv2.remap(w32, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        worst = np.maximum(worst, (ws - w32) / (s * px) - tan_elev)
        s *= 1.15
    return np.clip(1.0 - worst / 0.6, 0.0, 1.0).astype(np.float64)


BSD_AZ = (45.0, 135.0, 225.0, 315.0)                   # annular 4-segment BSE detector, segment azimuths (chamber)
BSD_ELEV = 62.0
ET_AZ, ET_ELEV = 180.0, 35.0                           # Everhart-Thornley (SE2 detector) at -x, 35 deg elevation


def signals(gb, kv, px, A=np.eye(2)):
    """Detector signals (yield per incident electron, before collection efficiency) of a G-buffer.
    Returns dict: InLens, SE2, ESB, AsB, STEM, BSD (list of four segments), eta, se1, depth maps of use."""
    kv = max(float(kv), 0.05)
    n = gb.n
    cos_t = np.clip(n[..., 2], 0.0, 1.0)
    body, coat, bur = gb.body.astype(np.int64), gb.coat.astype(np.int64), gb.bur.astype(np.int64)
    present = (body > 0) | (coat > 0)
    top = np.where((coat > 0) & (gb.coat_t > 1.0), coat, body)
    # ---- BSE: depth-weighted over coating, body and buried inclusion (information depth ~15 % of R_KO)
    R_body = ko_range_nm(body, kv)
    lam_body = 0.15 * R_body
    lam_coat = 0.15 * ko_range_nm(np.maximum(coat, 1), kv)
    w_coat = np.where(coat > 0, 1 - np.exp(-gb.coat_t / np.maximum(lam_coat, 0.1)), 0.0)
    e_body = eta_tilt(body, cos_t) * gb.chan
    e_coat = eta_tilt(np.maximum(coat, 1), cos_t)
    e_bur = eta_tilt(np.maximum(bur, 1), cos_t)
    bd = np.where(np.isfinite(gb.bur_d), gb.bur_d, 1e12)
    w_bur = np.where(bur > 0, np.exp(-bd / np.maximum(lam_body, 0.1)) *
                     (1 - np.exp(-gb.bur_t / np.maximum(0.15 * ko_range_nm(np.maximum(bur, 1), kv), 0.1))), 0.0)
    Rm = float(np.median(R_body[present])) if present.any() else float(ko_range_nm(np.array([1]), kv)[0])
    # buried inclusions: their BSE leave the surface over an area growing with their depth (blurred)
    bur_term = (1 - w_coat) * w_bur * (e_bur - e_body)
    if (bur > 0).any() and np.any(bur_term != 0):
        # the beam broadens with depth: a buried object is seen blurred by about a third of its depth
        dmed = float(np.median(np.where(np.isfinite(gb.bur_d) & (bur_term != 0), gb.bur_d, np.nan)[bur_term != 0]))
        bur_term = _blur(bur_term, max(0.3 * dmed + 2.0, 1.0) / px)
    eta = (w_coat * e_coat + (1 - w_coat) * e_body + bur_term) * present
    eta_spread = eta
    # ---- SE1: top material, saturating secant law, edge enhancement
    d0 = spec.MAT_SE[top] * 0.6 * (kv + 0.3) ** -0.55
    d1 = 5.0 * d0
    se1 = d0 * d1 / (cos_t * (d1 - d0) + d0 + EPS)
    se_px = max((3.0 + 0.01 * Rm) / px, 0.7)
    w = gb.w
    edge1 = np.clip((w - _blur(w, se_px)) / max(se_px * px, 1.0), -1.0, 2.5)
    # ---- SE2 from BSE, and the BSE edge halo (interaction volume reaching side walls)
    edge2 = np.clip((w - _blur(w, max(0.25 * Rm / px, 0.7))) / max(0.25 * Rm, 1.0), -0.5, 2.0)
    se2 = 1.2 * eta_spread * (1 + 0.6 * edge2)
    se1 = se1 * (1 + 0.35 * edge1)
    # ---- detectors (geometry in the chamber; the image frame is rotated by A)
    Ainv = np.linalg.inv(np.asarray(A))

    def img_dir(az_deg):
        a = math.radians(az_deg)
        return Ainv @ np.array([math.cos(a), math.sin(a)])
    out = {}
    out["InLens"] = (se1 + 0.10 * se2) * present
    et_dir = img_dir(ET_AZ)
    vis_et = _visibility(w, px, et_dir, math.tan(math.radians(ET_ELEV)))
    dvec = np.array([et_dir[0] * math.cos(math.radians(ET_ELEV)), et_dir[1] * math.cos(math.radians(ET_ELEV)),
                     math.sin(math.radians(ET_ELEV))])
    lam = np.clip(n[..., 0] * dvec[0] + n[..., 1] * dvec[1] + n[..., 2] * dvec[2], 0.0, 1.0)
    # SE are drawn to the ET by its grid field (little shadowing), BSE travel straight (shadowed)
    out["SE2"] = (0.35 * (se1 + se2) * (0.75 + 0.25 * vis_et) + eta * (0.3 + 0.9 * lam) * vis_et + 0.1 * lam * vis_et) * present
    out["ESB"] = _blur(eta ** 1.3, 0.1 * Rm / 4 / px) * present
    out["AsB"] = _blur(eta * (0.7 + 0.3 / np.maximum(cos_t, 0.2)), 0.25 * Rm / 4 / px) * present
    out["STEM"] = np.zeros_like(w)
    bsd = []
    te = math.tan(math.radians(BSD_ELEV))
    for az in BSD_AZ:
        dd = img_dir(az)
        vis = _visibility(w, px, dd, te, max_px=80)
        ce, se_ = math.cos(math.radians(BSD_ELEV)), math.sin(math.radians(BSD_ELEV))
        s_dir = np.array([dd[0] * ce, dd[1] * ce, se_])
        lam_i = n[..., 0] * s_dir[0] + n[..., 1] * s_dir[1] + n[..., 2] * s_dir[2]
        # cosine emission about the surface normal, tilted towards the specular direction on inclined facets
        bsd.append(np.clip(eta_spread * (0.25 + 0.75 * np.clip(lam_i, 0, 1) / max(se_, 0.1)), 0, None) * vis * present)
    out["BSD"] = bsd
    out["aBSD"] = sum(bsd)
    out["eta"] = eta
    out["se1"] = se1
    return out


# ===================================================================================== ground truth / meshes
def truth_points(stub, seed, centre_xy_nm, half_nm, spacing_nm=None, tilts=(0, 30, 60), azimuths=8):
    """Points (world nm) and normals of the specimen surface in a box of half width half_nm around centre_xy_nm,
    seen from the gun at the given tilts and rotations (the part of the surface a reconstruction can recover)."""
    cx, cy = STUBS3D[stub][0] * MM, STUBS3D[stub][1] * MM
    spacing = spacing_nm or half_nm / 200.0
    n = int(math.ceil(2.6 * half_nm / spacing))
    pts, nrms = [], []
    for T in tilts:
        for k in range(azimuths if T else 1):
            R = 360.0 * k / azimuths
            # stage position so that the box centre is under the beam (pivot at the stub centre)
            M = rot_x(math.radians(T)) @ rot_z(math.radians(R))
            sc = np.array([centre_xy_nm[0] - cx, centre_xy_nm[1] - cy, 0.0])
            qc = M @ sc
            P = (cx + qc[0], cy + qc[1])
            v = View(stub=stub, centre=(cx, cy), stage=P, tilt_deg=T, rot_deg=R, width=n, height=n,
                     pixel_nm=spacing, seed=seed)
            gb = render_gbuffer(v)
            p = gb.p.reshape(-1, 3)
            # world normal from the view normal
            nv = gb.n.reshape(-1, 3)
            nw = nv @ M                                  # view == chamber here (A = I)
            inb = (np.abs(p[:, 0] - centre_xy_nm[0]) <= half_nm) & (np.abs(p[:, 1] - centre_xy_nm[1]) <= half_nm)
            pts.append(p[inb]); nrms.append(nw[inb])
    P = np.concatenate(pts); N = np.concatenate(nrms)
    # thin out to the spacing (one point per voxel)
    key = np.floor(P / (0.7 * spacing)).astype(np.int64)
    _, first = np.unique(key, axis=0, return_index=True)
    return P[first], N[first]


def save_ply(path, pts, normals=None, faces=None):
    """ASCII PLY (opens in MeshLab, CloudCompare, Blender, ParaView)."""
    with open(path, "w") as f:
        f.write("ply\nformat ascii 1.0\nelement vertex %d\nproperty float x\nproperty float y\nproperty float z\n" % len(pts))
        if normals is not None:
            f.write("property float nx\nproperty float ny\nproperty float nz\n")
        if faces is not None:
            f.write("element face %d\nproperty list uchar int vertex_indices\n" % len(faces))
        f.write("end_header\n")
        if normals is not None:
            np.savetxt(f, np.column_stack([pts, normals]), fmt="%.4f")
        else:
            np.savetxt(f, pts, fmt="%.4f")
        if faces is not None:
            np.savetxt(f, np.column_stack([np.full(len(faces), 3), faces]), fmt="%d")


def load_mesh(path):
    """Vertices (N, 3) and triangles (M, 3) from PLY (ASCII or binary little endian), OBJ or STL (ASCII or binary).
    A point cloud (no faces) returns M = 0."""
    import struct
    p = str(path).lower()
    raw = open(path, "rb").read()
    if p.endswith(".obj"):
        V, F = [], []
        for line in raw.decode(errors="ignore").splitlines():
            t = line.split()
            if not t:
                continue
            if t[0] == "v":
                V.append([float(x) for x in t[1:4]])
            elif t[0] == "f":
                idx = [int(x.split("/")[0]) for x in t[1:]]
                idx = [i - 1 if i > 0 else len(V) + i for i in idx]
                for k in range(1, len(idx) - 1):
                    F.append([idx[0], idx[k], idx[k + 1]])
        return np.array(V, float), np.array(F, np.int64).reshape(-1, 3)
    if p.endswith(".stl"):
        if raw[:5] == b"solid" and b"facet" in raw[:400]:
            V = [list(map(float, l.split()[1:4])) for l in raw.decode(errors="ignore").splitlines() if l.strip().startswith("vertex")]
            V = np.array(V, float)
        else:
            n = struct.unpack("<I", raw[80:84])[0]
            a = np.frombuffer(raw[84:84 + 50 * n], dtype=np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")]))
            V = a["v"].reshape(-1, 3).astype(float)
        return V, np.arange(len(V)).reshape(-1, 3)
    # PLY
    head_end = raw.index(b"end_header") + len(b"end_header")
    head_end = raw.index(b"\n", head_end) + 1
    header = raw[:head_end].decode(errors="ignore").splitlines()
    fmt = [l for l in header if l.startswith("format")][0].split()[1]
    elems = []
    for l in header:
        t = l.split()
        if t and t[0] == "element":
            elems.append([t[1], int(t[2]), []])
        elif t and t[0] == "property":
            elems[-1][2].append(t[1:])
    body = raw[head_end:]
    V = F = None
    if fmt == "ascii":
        lines = body.decode(errors="ignore").split("\n")
        pos = 0
        for name, cnt, props in elems:
            rows = lines[pos:pos + cnt]; pos += cnt
            if name == "vertex":
                names = [q[-1] for q in props]
                arr = np.array([list(map(float, r.split()[:len(names)])) for r in rows])
                V = arr[:, [names.index("x"), names.index("y"), names.index("z")]]
            elif name == "face":
                F = []
                for r in rows:
                    t = list(map(int, r.split()))
                    idx = t[1:1 + t[0]]
                    for k in range(1, len(idx) - 1):
                        F.append([idx[0], idx[k], idx[k + 1]])
                F = np.array(F, np.int64).reshape(-1, 3)
    else:
        if fmt != "binary_little_endian":
            raise ValueError("PLY: ascii or binary_little_endian")
        tmap = {"char": "i1", "uchar": "u1", "short": "<i2", "ushort": "<u2", "int": "<i4", "uint": "<u4",
                "float": "<f4", "double": "<f8", "int8": "i1", "uint8": "u1", "int16": "<i2", "uint16": "<u2",
                "int32": "<i4", "uint32": "<u4", "float32": "<f4", "float64": "<f8"}
        off = 0
        for name, cnt, props in elems:
            if all(q[0] != "list" for q in props):
                dt = np.dtype([(q[-1], tmap[q[0]]) for q in props])
                a = np.frombuffer(body[off:off + cnt * dt.itemsize], dtype=dt)
                off += cnt * dt.itemsize
                if name == "vertex":
                    V = np.column_stack([a["x"], a["y"], a["z"]]).astype(float)
            else:
                F = []
                q = props[0]
                ct, it = np.dtype(tmap[q[1]]), np.dtype(tmap[q[2]])
                for _ in range(cnt):
                    k = int(np.frombuffer(body[off:off + ct.itemsize], ct)[0]); off += ct.itemsize
                    idx = np.frombuffer(body[off:off + k * it.itemsize], it).astype(np.int64); off += k * it.itemsize
                    for j in range(1, k - 1):
                        F.append([idx[0], idx[j], idx[j + 1]])
                F = np.array(F, np.int64).reshape(-1, 3)
    return V, (F if F is not None else np.zeros((0, 3), np.int64))


def sample_surface(V, F, n, rng=None):
    """n points on a triangle mesh, by area (or the vertices of a point cloud)."""
    rng = rng or np.random.default_rng(0)
    if len(F) == 0:
        return V if len(V) <= n else V[rng.choice(len(V), n, replace=False)]
    a, b, c = V[F[:, 0]], V[F[:, 1]], V[F[:, 2]]
    area = 0.5 * np.linalg.norm(np.cross(b - a, c - a), axis=1)
    if area.sum() <= 0:
        return V
    k = rng.choice(len(F), n, p=area / area.sum())
    r1, r2 = rng.random(n), rng.random(n)
    s = np.sqrt(r1)
    return (1 - s)[:, None] * a[k] + (s * (1 - r2))[:, None] * b[k] + (s * r2)[:, None] * c[k]


def top_view(name, x, y, pixel_nm, seed=1):
    """Height (nm) and material seen from above (no tilt) at world points x, y (any shape) on a 3-D stub: the
    specimen.evaluate interface of the height-field specimens."""
    x = np.asarray(x, np.float64); y = np.asarray(y, np.float64)
    if x.size == 0:
        return np.zeros_like(x), np.zeros(x.shape, np.int8)
    px = max(float(pixel_nm), 0.5)
    x0, x1, y0, y1 = x.min(), x.max(), y.min(), y.max()
    span = max(x1 - x0, y1 - y0, px)
    px = max(px, span / 2047.0)
    W = int(math.ceil((x1 - x0) / px)) + 3
    H = int(math.ceil((y1 - y0) / px)) + 3
    cx, cy = STUBS3D[name][0] * MM, STUBS3D[name][1] * MM
    P = ((x0 + x1) / 2, (y0 + y1) / 2)
    v = View(stub=name, centre=(cx, cy), stage=P, width=W, height=H, pixel_nm=px, seed=seed, detail_nm=float(pixel_nm))
    gb = render_gbuffer(v)
    jj = np.clip(np.round((x - P[0]) / px + W / 2 - 0.5).astype(np.int64), 0, W - 1)
    ii = np.clip(np.round(H / 2 - 0.5 - (y - P[1]) / px).astype(np.int64), 0, H - 1)
    top = np.where((gb.coat > 0) & (gb.coat_t > 1.0), gb.coat, gb.body)
    return gb.w[ii, jj], top[ii, jj].astype(np.int8)
