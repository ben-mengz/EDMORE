"""
Render context: everything a specimen component needs to produce its exit wave on a window: the window grid in the
beam frame, the mapping to specimen coordinates (stage tilt foreshortening), the level of detail, the optics, and
smooth-field evaluation on coarse grids (fields that vary on µm scales are evaluated on a coarse grid and
interpolated, which keeps 4k images fast).
"""

import math
import threading

import numpy as np

from .. import crystal as cr
from . import fields as fl
from .wave import Window

LOD_MESO, LOD_ATOMIC = "meso", "atomic"


class Cancelled(Exception):
    """A live-view computation that a newer request made pointless (twin_bridge cancels it)."""


_cancel = threading.local()


def cancel_check(fn):
    """Set (or clear, with None) the cancel test of this thread: check() raises Cancelled once fn() is true. Only the
    live-view worker sets one, so AutoScript acquisitions in other threads always run to the end."""
    _cancel.fn = fn


def check():
    """Called between particles, crystal domains and other long steps of a computation."""
    fn = getattr(_cancel, "fn", None)
    if fn is not None and fn():
        raise Cancelled()


class LayerOut:
    """Exit wave and ground truth of one specimen component on the window."""
    __slots__ = ("psi", "inc", "cls", "inst", "thick", "objects", "maps")

    def __init__(self, psi=None, inc=None, cls=None, inst=None, thick=None, objects=None, maps=None):
        self.psi, self.inc, self.cls, self.inst, self.thick = psi, inc, cls, inst, thick
        self.objects = objects or []
        self.maps = maps or {}


class RenderContext:
    def __init__(self, optics, centre_nm, win, px_out, lod, stage_deg=(0.0, 0.0), seed=0, truth=True,
                 atom_budget=4_000_000):
        self.optics = optics
        self.kv = float(optics.get("ht_kv", 200) or 200)
        self.lam = cr.wavelength_A(self.kv) / 10
        self.sigma = cr.sigma_per_VA(self.kv) * 10                   # rad / (V nm)
        self.centre = np.array(centre_nm, float)
        self.win = win
        self.px = float(px_out)
        self.lod = lod
        self.alpha, self.beta = float(stage_deg[0]), float(stage_deg[1])
        self.R_stage = fl.stage_rotation(self.alpha, self.beta)
        self.path = 1.0 / max(0.05, math.cos(math.radians(self.alpha)) * math.cos(math.radians(self.beta)))
        self.seed = seed
        self.want_truth = truth
        self.atom_budget = atom_budget
        self._cache = {}
        self._xs = None
        # aperture semi-angle limiting the mass-thickness contrast (mrad)
        if optics.get("obj_in"):
            self.theta_cut = float(optics.get("obj_r_mrad", 10.0))
        else:
            self.theta_cut = 120.0
        self.theta_cut = min(self.theta_cut, max(5.0, self.lam * (0.5 / win.d) * 1e3)) if lod == LOD_ATOMIC else self.theta_cut

    # ------------------------------------------------------------------ coordinates
    def beam_to_spec(self, xb, yb):
        """Beam-frame offsets (nm, from the window centre) -> specimen coordinates (nm)."""
        a, b = math.radians(self.alpha), math.radians(self.beta)
        ys = np.asarray(yb) / math.cos(a)
        xs = (np.asarray(xb) - ys * math.sin(a) * math.sin(b)) / math.cos(b)
        return self.centre[0] + xs, self.centre[1] + ys

    def spec_to_beam(self, xs, ys, zs=0.0):
        """Specimen coordinates (nm, z along the beam from the entrance surface) -> beam-frame offsets."""
        P = np.stack(np.broadcast_arrays(np.asarray(xs) - self.centre[0], np.asarray(ys) - self.centre[1], np.asarray(zs, float)), -1)
        Q = P @ self.R_stage.T
        return Q[..., 0], Q[..., 1], Q[..., 2]

    def ray(self):
        """Lateral displacement of the beam per nm of depth, in specimen coordinates (tilted stage)."""
        d = self.R_stage.T @ np.array([0.0, 0.0, 1.0])
        return float(d[0] / d[2]), float(d[1] / d[2])

    def height_gradient(self):
        """(dz/dx, dz/dy) of the specimen mid-plane along the beam per nm of beam-frame offset: a tilted specimen
        is at different heights across the field of view, i.e. at different defocus (Δf_local = Δf − z)."""
        def z(xb, yb):
            xs, ys = self.beam_to_spec(xb, yb)
            return float(self.spec_to_beam(xs, ys, 0.0)[2])
        z0 = z(0.0, 0.0)
        return z(1.0, 0.0) - z0, z(0.0, 1.0) - z0

    @property
    def spec_mesh(self):
        """Specimen coordinates of every window pixel (cached)."""
        if self._xs is None:
            Xb, Yb = self.win.mesh()
            self._xs = self.beam_to_spec(Xb, Yb)
        return self._xs

    def spec_extent(self, margin=0.0):
        X, Y = self.spec_mesh
        return float(X.min()) - margin, float(Y.min()) - margin, float(X.max()) + margin, float(Y.max()) + margin

    def field(self, fn, scale_nm, key=None, feature_nm=None):
        """fn(Xs, Ys) evaluated on the window; on a coarse grid when the field varies on scales (scale_nm) much
        larger than the window pixel, then bilinearly interpolated.  feature_nm: size of the smallest sharp features
        (holes, strands, bars); pixels larger than that are averaged over k × k jittered sub-samples (anti-aliasing,
        so that e.g. lacey carbon at low magnification has the right mean transmission)."""
        if key is not None and key in self._cache:
            return self._cache[key]
        n, d = self.win.n, self.win.d
        c = max(d, scale_nm / 8.0)
        if feature_nm is not None and d * self.path > feature_nm / 2:
            k = int(min(3, math.ceil(2 * d * self.path / feature_nm)))
            Xb, Yb = self.win.mesh()
            ii, jj = np.meshgrid(np.arange(n), np.arange(n))
            acc = 0.0
            for a in range(k):
                for b in range(k):
                    jx = fl.hash_uniform(self.seed, 811, a, b, ii, jj) if k > 2 else 0.5
                    jy = fl.hash_uniform(self.seed, 812, a, b, ii, jj) if k > 2 else 0.5
                    ox = ((a + jx) / k - 0.5) * d
                    oy = ((b + jy) / k - 0.5) * d
                    acc = acc + fn(*self.beam_to_spec(Xb + ox, Yb + oy))
            out = acc / (k * k)
        elif c <= 1.5 * d or n < 64:
            out = fn(*self.spec_mesh)
        else:
            m = int(math.ceil(n * d / c)) + 3
            cc = n * d / (m - 3)
            xb = (np.arange(m) - (m - 1) / 2) * cc
            Xb, Yb = np.meshgrid(xb, xb)
            res = fn(*self.beam_to_spec(Xb, Yb))
            xw, _ = self.win.coords()
            xw = xw - self.win.cx
            u = (xw - xb[0]) / cc
            i0 = np.clip(np.floor(u).astype(int), 0, m - 2)
            f = u - i0

            def interp(F):
                F = np.asarray(F, float) * np.ones((m, m))
                A = F[:, i0] * (1 - f) + F[:, i0 + 1] * f             # rows: coarse y, cols: fine x
                return A[i0, :] * (1 - f)[:, None] + A[i0 + 1, :] * f[:, None]
            out = tuple(interp(F) for F in res) if isinstance(res, tuple) else interp(res)
        if key is not None:
            self._cache[key] = out
        return out

    def kmax_window(self):
        return 0.5 / self.win.d
