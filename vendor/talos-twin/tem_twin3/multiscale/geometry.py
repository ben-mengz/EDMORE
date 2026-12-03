"""
Mesoscale geometry of specimens (all lengths in nm, specimen frame, grid centre at the origin):

Grid            Cu mesh grid (200 mesh: pitch 125 µm, bar 35 µm, hole 90 µm), solid rim, 3.05 mm diameter
Support         carbon support: continuous, holey (irregular holes), quantifoil (regular holes) or lacey (a network of
                strands from the ridges of a smooth random field), optionally with an ultrathin continuous layer
ThicknessMap    thickness of a specimen: uniform film (with tears), wedge (thin edge across the grid), or ion-milled
                (perforation(s) near the centre with a thickness that grows with the distance from the edge)
Bending         height field h(x, y) of a bent foil: the lattice tilt is ∇h (C2-continuous cubic B-spline)

Edges are signed distance functions, so masks are anti-aliased at any pixel size: coverage = clip(0.5 + sd/px).
"""

import math

import numpy as np

from . import fields as fl

UM = 1000.0
MESH_TABLE = {100: (250.0, 50.0), 150: (167.0, 37.0), 200: (125.0, 35.0), 300: (83.0, 25.0), 400: (62.0, 25.0)}


def coverage(sd, px):
    """Fraction of a pixel of size px on the positive side of a signed distance sd."""
    return np.clip(0.5 + sd / max(px, 1e-9), 0.0, 1.0)


class Grid:
    def __init__(self, mesh=200, pitch_um=None, bar_um=None, diameter_mm=3.05, mesh_radius_mm=1.30, corner_um=6.0,
                 material="Cu", rotation_deg=0.0, offset_um=(0.0, 0.0), thickness_um=18.0):
        p, b = MESH_TABLE.get(int(mesh), (125.0, 35.0))
        self.mesh = mesh
        self.pitch = (pitch_um or p) * UM
        self.bar = (bar_um or b) * UM
        self.R_out = diameter_mm / 2 * 1e6
        self.R_mesh = mesh_radius_mm * 1e6
        self.corner = corner_um * UM
        self.rot = math.radians(rotation_deg)
        self.off = np.array(offset_um) * UM
        self.material = material
        self.T = float(thickness_um) * UM          # bars are thick: tilted, they hide more of each opening

    def _local(self, X, Y):
        c, s = math.cos(self.rot), math.sin(self.rot)
        x, y = X - self.off[0], Y - self.off[1]
        return x * c + y * s, -x * s + y * c

    def opening_sd(self, X, Y):
        """Signed distance (nm) to the nearest bar edge: > 0 inside an opening, < 0 on a bar or the rim; also -1e9
        outside the grid disc (there is nothing there either, see `outside`)."""
        x, y = self._local(X, Y)
        p = self.pitch
        u = np.mod(x + p / 2, p) - p / 2
        v = np.mod(y + p / 2, p) - p / 2
        h = (p - self.bar) / 2
        r = min(self.corner, h)
        qx, qy = np.abs(u) - (h - r), np.abs(v) - (h - r)
        sd_out = np.hypot(np.maximum(qx, 0), np.maximum(qy, 0)) + np.minimum(np.maximum(qx, qy), 0) - r
        sd = -sd_out
        rr = np.hypot(x, y)
        sd = np.minimum(sd, self.R_mesh - rr)                      # the rim is solid
        return sd

    def outside(self, X, Y):
        x, y = self._local(X, Y)
        return np.hypot(x, y) > self.R_out

    def bar_cover(self, X, Y, px, ray=(0.0, 0.0)):
        """Fraction of each pixel covered by copper (opaque).  ray: lateral displacement of the ray per nm of depth
        (specimen frame, tilted stage).  The film lies on the beam-entrance side of the grid (z = 0) and the bars fill
        z = 0 … T; a ray through an opening must clear both faces of the (convex) opening, so the visible opening is
        the intersection of the opening at the film and the opening shifted by T · ray at the far face."""
        sd = self.opening_sd(X, Y)
        if ray[0] or ray[1]:
            sd = np.minimum(sd, self.opening_sd(X + self.T * ray[0], Y + self.T * ray[1]))
        cov = 1.0 - coverage(sd, px)
        x, y = self._local(X, Y)
        return np.where(np.hypot(x, y) > self.R_out, 0.0, cov)

    def opening_index(self, X, Y):
        """(i, j) of the grid opening containing the point (for book-keeping)."""
        x, y = self._local(X, Y)
        return np.floor((x + self.pitch / 2) / self.pitch).astype(int), np.floor((y + self.pitch / 2) / self.pitch).astype(int)

    def describe(self):
        return {"mesh": self.mesh, "pitch_um": self.pitch / UM, "bar_um": self.bar / UM, "hole_um": (self.pitch - self.bar) / UM,
                "diameter_mm": 2 * self.R_out / 1e6, "mesh_radius_mm": self.R_mesh / 1e6, "material": self.material,
                "thickness_um": self.T / UM}


class Support:
    """Carbon (or other amorphous) support film geometry. film_sd(X, Y) > 0 where the film is, < 0 in holes."""

    def __init__(self, kind="holey", seed=0, thickness_nm=20.0, hole_d_um=(0.6, 3.0), hole_fraction=0.45,
                 cell_um=3.2, pitch_um=4.0, strand_um=None, strand_width=None, ultrathin_nm=0.0, thickness_rms=0.12,
                 hole_um=1.0, hole_cv=0.5, strand_nm=30.0, strand_cv=0.5, web_nm=60.0, curvature=0.12,
                 filled_fraction=0.04, membrane_nm=None):
        self.kind, self.seed = kind, seed
        self.t0 = float(thickness_nm)
        self.dmin, self.dmax = hole_d_um[0] * UM, hole_d_um[1] * UM
        self.pfrac = hole_fraction
        self.cell = cell_um * UM
        self.pitch = pitch_um * UM
        self.ultrathin = float(ultrathin_nm)
        self.var = fl.MultiField(seed, "support-thickness", [2.0 * UM, 0.4 * UM, 0.08 * UM], [thickness_rms, 0.5 * thickness_rms, 0.25 * thickness_rms], 1.0)
        if kind == "lacey":
            # strand_um: older name of the mean hole size
            self.lace = LaceyNetwork(seed, hole_um=strand_um if strand_um else hole_um, hole_cv=hole_cv, strand_nm=strand_nm,
                                     strand_cv=strand_cv, web_nm=web_nm, curvature=curvature, filled_fraction=filled_fraction)
            self.membrane = float(membrane_nm) if membrane_nm is not None else 0.4 * self.t0

    def film_sd(self, X, Y):
        if self.kind == "continuous":
            return np.full(np.shape(X), 1e9)
        if self.kind == "quantifoil":
            p = self.pitch
            u = np.mod(X + p / 2, p) - p / 2
            v = np.mod(Y + p / 2, p) - p / 2
            return np.hypot(u, v) - self.dmax / 2
        if self.kind == "holey":
            c = self.cell
            ci, cj = np.floor(X / c).astype(np.int64), np.floor(Y / c).astype(np.int64)
            ia, ib, ja, jb = int(ci.min()) - 1, int(ci.max()) + 1, int(cj.min()) - 1, int(cj.max()) + 1
            I, J = np.meshgrid(np.arange(ia, ib + 1), np.arange(ja, jb + 1), indexing="ij")
            # hole parameters of every cell in range, hashed once per cell
            has = fl.hash_uniform(self.seed, 51, I, J) < self.pfrac
            r = np.minimum((self.dmin + (self.dmax - self.dmin) * fl.hash_uniform(self.seed, 52, I, J) ** 1.5) / 2, 0.62 * c)
            hx = (I + 0.5 + (fl.hash_uniform(self.seed, 53, I, J) - 0.5) * 0.5) * c
            hy = (J + 0.5 + (fl.hash_uniform(self.seed, 54, I, J) - 0.5) * 0.5) * c
            k1 = fl.hash_uniform(self.seed, 55, I, J) * 6.28
            sd = np.full(np.shape(X), 1e9)
            for di in (-1, 0, 1):
                for dj in (-1, 0, 1):
                    a_, b_ = ci + di - ia, cj + dj - ja
                    h_ = has[a_, b_]
                    if not h_.any():
                        continue
                    xx, yy = X - hx[a_, b_], Y - hy[a_, b_]
                    ang = np.arctan2(yy, xx)
                    kk = k1[a_, b_]
                    wob = 1 + 0.08 * np.sin(3 * ang + kk) + 0.05 * np.sin(5 * ang + 2 * kk)
                    d = np.hypot(xx, yy) - r[a_, b_] * wob
                    sd = np.where(h_, np.minimum(sd, d), sd)
            return sd
        if self.kind == "lacey":
            return self.lace(X, Y)[0]
        raise ValueError("unknown support kind %r" % self.kind)

    def parts(self, X, Y):
        """(signed distance to the film edge, smooth thickness without the edge): both vary slowly enough to be
        interpolated from a coarse grid; combine() makes the sharp, anti-aliased edge."""
        sd = self.film_sd(X, Y)
        v = np.clip(self.var(X, Y), 0.3, 2.0)
        if self.kind == "lacey":
            sd, depth, filled = self.lace(X, Y)
            # strands: rounded cross-section (thicker in the middle and at the webbed junctions); filled cells: membrane
            t = np.where(filled, self.membrane, self.t0 * (0.45 + 0.9 * np.sqrt(depth)))
            return sd, t * v
        return sd, self.t0 * v

    def cover(self, sd, px):
        """Fraction of a pixel (size px) covered by film.  Lacey strands are often narrower than the pixel: the
        overlap of the strand (half-width h, centre line at D = h − sd) with the pixel, which is the ordinary edge
        ramp for pixels smaller than the strand, so no super-sampling is needed at any magnification."""
        if self.kind != "lacey":
            return coverage(sd, px)
        h = 0.5 * self.lace.strand
        D = np.maximum(h - sd, 0.0)
        c = (np.minimum(D + h, px / 2) - np.maximum(D - h, -px / 2)) / max(px, 1e-9)
        return np.where(sd > 1e8, 1.0, np.clip(c, 0.0, 1.0))

    def combine(self, sd, smooth, px):
        t = smooth * self.cover(sd, px)
        if self.ultrathin > 0:
            t = np.maximum(t, self.ultrathin)
        return t

    def edge_scale(self):
        return {"holey": self.dmin / 2, "quantifoil": self.dmax / 2, "lacey": 0.5 * self.lace.strand if self.kind == "lacey" else 0,
                "continuous": 1e6}[self.kind]

    def thickness(self, X, Y, px):
        """Local film thickness (nm), anti-aliased at the hole edges (pixel size px)."""
        return self.combine(*self.parts(X, Y), px)

    def mean_thickness(self):
        """Area-averaged thickness (nm) of the support, from a Monte-Carlo sampling of a 60 × 60 µm area (cached):
        used when the pixels are much larger than the holes / strands (low magnification)."""
        if getattr(self, "_mean", None) is None:
            rng = np.random.default_rng(12345)
            X = rng.random(40000) * 60 * UM
            Y = rng.random(40000) * 60 * UM
            self._mean = float(np.mean(self.thickness(X, Y, 1.0)))
        return self._mean

    def feature_scale(self):
        return {"holey": self.cell, "quantifoil": self.pitch, "lacey": self.lace.hole if self.kind == "lacey" else 0,
                "continuous": 0.0}[self.kind]

    def film_fraction(self):
        """Fraction of the area covered by the film (Monte Carlo over 30 × 30 µm, cached)."""
        if getattr(self, "_ffrac", None) is None:
            rng = np.random.default_rng(self.seed + 17)
            x, y = rng.random(20000) * 30 * UM, rng.random(20000) * 30 * UM
            self._ffrac = float(np.mean(self.film_sd(x, y) > 0))
        return self._ffrac

    def describe(self):
        d = {"kind": self.kind, "thickness_nm": self.t0}
        if self.kind == "holey":
            d.update(hole_d_um=[self.dmin / UM, self.dmax / UM], hole_fraction=self.pfrac, cell_um=self.cell / UM)
        if self.kind == "quantifoil":
            d.update(hole_d_um=self.dmax / UM, pitch_um=self.pitch / UM)
        if self.kind == "lacey":
            d.update(self.lace.describe(), membrane_nm=self.membrane)
        if self.ultrathin:
            d["ultrathin_nm"] = self.ultrathin
        return d


class LaceyNetwork:
    """Lacey carbon: a foam-like network of thin, slightly curved strands around rounded polygonal holes, webbed
    (thickened) where strands meet, with a few cells closed by a thin membrane.

    The holes are the cells of a power-weighted Voronoi tessellation (jittered seeds, log-normal sizes) in coordinates
    warped by a smooth displacement field (curved strands).  The distance to the cell boundary is a soft minimum over
    the bisectors with all neighbouring cells, so the hole corners are rounded and the junctions webbed.

    hole_um     mean hole (cell) size;  hole_cv: log-normal spread of the hole sizes
    strand_nm   mean strand width;      strand_cv: its variation along the network
    web_nm      rounding of the hole corners / size of the webbing at the junctions
    curvature   bending of the strands (fraction of the hole size)
    filled_fraction   fraction of cells closed by a membrane (the darker patches in lacey carbon)"""

    def __init__(self, seed, hole_um=1.0, hole_cv=0.5, strand_nm=30.0, strand_cv=0.5, web_nm=60.0, curvature=0.12,
                 filled_fraction=0.04):
        self.seed = seed
        self.hole = float(hole_um) * UM
        self.cv = float(hole_cv)
        self.strand = float(strand_nm)
        self.scv = float(strand_cv)
        self.web = max(1.0, float(web_nm))
        self.fill = float(filled_fraction)
        A = float(curvature) * self.hole
        self.warp = (fl.MultiField(seed, "lacey-warp-x", [self.hole, self.hole / 2.5], [A, A / 3]),
                     fl.MultiField(seed, "lacey-warp-y", [self.hole, self.hole / 2.5], [A, A / 3]))
        self.width = fl.MultiField(seed, "lacey-width", [0.8 * self.hole, 0.25 * self.hole], [self.scv, self.scv / 2], 1.0)

    def _seeds(self, I, J):
        c = self.hole
        sx = (I + fl.hash_uniform(self.seed, 91, I, J)) * c
        sy = (J + fl.hash_uniform(self.seed, 92, I, J)) * c
        r = c * np.clip(np.exp(self.cv * fl.hash_normal(self.seed, 93, I, J)), 0.45, 1.6)
        return sx, sy, 0.25 * (r * r - c * c)

    def __call__(self, X, Y):
        """(signed distance to the strand edge (> 0 on carbon), relative depth inside the strand 0..1, filled cell)."""
        X = np.asarray(X, float)
        Y = np.asarray(Y, float)
        shp = np.broadcast(X, Y).shape
        if len(shp) == 2 and min(shp) >= 48:
            return self._adaptive(np.broadcast_to(X, shp), np.broadcast_to(Y, shp))
        X, Y = np.broadcast_to(X, shp).ravel(), np.broadcast_to(Y, shp).ravel()
        sd = np.empty(X.size)
        depth = np.empty(X.size)
        filled = np.empty(X.size, bool)
        CH = 120_000
        for a in range(0, X.size, CH):
            sd[a:a + CH], depth[a:a + CH], filled[a:a + CH] = self._eval(X[a:a + CH], Y[a:a + CH])
        return sd.reshape(shp), depth.reshape(shp), filled.reshape(shp)

    def _adaptive(self, X, Y, k=4):
        """A regular (affine) 2-D mesh: exact on every k-th point, bilinear in between, and exact again only where
        an edge or a membrane-filled cell may be near (the signed distance is ~1.5-Lipschitz).  In holes and inside
        strands the interpolation is exact enough; this saves most of the work at medium and high magnification."""
        ny, nx = X.shape
        ri = np.unique(np.r_[np.arange(0, ny, k), ny - 1])
        cj = np.unique(np.r_[np.arange(0, nx, k), nx - 1])
        Xc, Yc = X[np.ix_(ri, cj)], Y[np.ix_(ri, cj)]
        raw_c, dep_c, fil_c, U_c, V_c, h_c = self._eval(Xc.ravel(), Yc.ravel(), raw=True)
        sh = Xc.shape
        i0 = np.clip(np.searchsorted(ri, np.arange(ny), "right") - 1, 0, len(ri) - 2)
        fi = (np.arange(ny) - ri[i0]) / (ri[i0 + 1] - ri[i0])
        j0 = np.clip(np.searchsorted(cj, np.arange(nx), "right") - 1, 0, len(cj) - 2)
        fj = (np.arange(nx) - cj[j0]) / (cj[j0 + 1] - cj[j0])

        def up(A):
            A = A.reshape(sh).astype(float)
            R = A[i0, :] * (1 - fi)[:, None] + A[i0 + 1, :] * fi[:, None]
            return R[:, j0] * (1 - fj)[None, :] + R[:, j0 + 1] * fj[None, :]
        raw, depth, fil = up(raw_c), up(dep_c), up(fil_c.astype(float))
        sp = max(math.hypot(X[0, 1] - X[0, 0], Y[0, 1] - Y[0, 0]), math.hypot(X[1, 0] - X[0, 0], Y[1, 0] - Y[0, 0]))
        margin = 1.6 * 1.42 * k * sp + 5.0
        need = (np.abs(raw) < margin) | ((fil > 0) & (fil < 1))
        filled = fil > 0.5
        if need.any():
            Xn, Yn = X[need], Y[need]
            if k * sp <= 120.0:                     # the warp and width fields are smooth: interpolate them too
                pre = (up(U_c - Xc.ravel())[need] + Xn, up(V_c - Yc.ravel())[need] + Yn, up(h_c)[need])
            else:
                pre = None
            r_, d_, f_ = np.empty(Xn.size), np.empty(Xn.size), np.empty(Xn.size, bool)
            CH = 120_000
            for a in range(0, Xn.size, CH):
                sl = slice(a, a + CH)
                out = self._eval(Xn[sl], Yn[sl], raw=True, pre=None if pre is None else tuple(q[sl] for q in pre))
                r_[sl], d_[sl], f_[sl] = out[0], out[1], out[2]
            raw[need], depth[need], filled[need] = r_, d_, f_
        return np.where(filled, 1e9, raw), np.clip(depth, 0, 1), filled

    def _eval(self, X, Y, raw=False, pre=None):
        c = self.hole
        if pre is not None:
            U, V, h = pre
        else:
            U = X + self.warp[0](X, Y)
            V = Y + self.warp[1](X, Y)
            h = 0.5 * self.strand * np.clip(self.width(X, Y), 0.3, 2.5)
        ci, cj = np.floor(U / c).astype(np.int64), np.floor(V / c).astype(np.int64)
        ia, ja = int(ci.min()) - 2, int(cj.min()) - 2
        I, J = np.meshgrid(np.arange(ia, int(ci.max()) + 3), np.arange(ja, int(cj.max()) + 3), indexing="ij")
        SX, SY, SW = self._seeds(I, J)                                      # every seed in range, hashed once
        # single precision, coordinates relative to the point's own cell; flat gathers
        nc = I.shape[1]
        SXr, SYr = (SX - I * c).astype(np.float32).ravel(), (SY - J * c).astype(np.float32).ravel()
        SWf = SW.astype(np.float32).ravel()
        u = (U - ci * c).astype(np.float32)
        v = (V - cj * c).astype(np.float32)
        base = (ci - ia) * nc + (cj - ja)
        offs = [(di, dj) for di in range(-2, 3) for dj in range(-2, 3)]
        sx = np.stack([SXr.take(base + (di * nc + dj)) + np.float32(di * c) for di, dj in offs])
        sy = np.stack([SYr.take(base + (di * nc + dj)) + np.float32(dj * c) for di, dj in offs])
        sw = np.stack([SWf.take(base + (di * nc + dj)) for di, dj in offs])
        P = (u - sx) ** 2 + (v - sy) ** 2 - sw                              # power distances (25, N)
        k = np.argmin(P, axis=0)
        n = np.arange(U.size)
        bx, by, bp = sx[k, n], sy[k, n], P[k, n]
        sep = np.hypot(sx - bx, sy - by)
        d = (P - bp) / (2 * np.maximum(sep, np.float32(1e-6)))              # distance to the bisector with each neighbour
        d[k, n] = np.inf
        kk = np.float32(self.web / 2.5)
        m = d.min(axis=0)
        D = (m - kk * np.log(np.sum(np.exp(-(d - m) / kk), axis=0))).astype(float)   # soft minimum: rounded corners, webbed nodes
        cell_i = ci + np.array([o[0] for o in offs])[k]
        cell_j = cj + np.array([o[1] for o in offs])[k]
        filled = fl.hash_uniform(self.seed, 94, cell_i, cell_j) < self.fill
        depth = np.clip(1 - D / np.maximum(h, 1e-9), 0, 1)
        if raw:
            return h - D, depth, filled, U, V, h
        return np.where(filled, 1e9, h - D), depth, filled

    def describe(self):
        return {"hole_um": self.hole / UM, "hole_cv": self.cv, "strand_nm": self.strand, "strand_cv": self.scv,
                "web_nm": self.web, "filled_fraction": self.fill}


class ThicknessMap:
    """Thickness t(x, y) (nm) of a self-supporting specimen.

    kind "film": t0·(1 + variation), with optional tears/holes (hole_density per 100 µm², hole_d_um)
    kind "wedge": vacuum on one side of an edge line, t = slope·distance (capped at t_max); the edge runs through
         `edge_um` (a point) with the thin side towards `edge_dir_deg`; covers about half of a 3 mm disc
    kind "ion_milled": perforation(s) near the centre; t = slope·(distance to the nearest hole edge)
    slope in nm of thickness per nm of distance (e.g. 0.05 = 50 nm/µm, a wedge angle of 2.9°)."""

    def __init__(self, kind="film", seed=0, t0=50.0, t_max=400.0, slope=0.05, edge_um=(0.0, 0.0), edge_dir_deg=0.0,
                 holes=1, hole_radius_um=(3.0, 15.0), centre_um=(0.0, 0.0), spread_um=40.0, roughness_nm=60.0,
                 variation=0.08, hole_density=0.0, hole_d_um=(0.5, 4.0)):
        self.kind, self.seed = kind, seed
        self.t0, self.t_max, self.slope = float(t0), float(t_max), float(slope)
        self.var = fl.MultiField(seed, "thickness", [3 * UM, 0.6 * UM, 0.15 * UM], [variation, variation / 2, variation / 4], 1.0)
        self.rough = fl.MultiField(seed, "edge-roughness", [1.5 * UM, 0.3 * UM, 0.06 * UM], [roughness_nm, roughness_nm / 2, roughness_nm / 5])
        self.edge = np.array(edge_um) * UM
        a = math.radians(edge_dir_deg)
        self.n = np.array([math.cos(a), math.sin(a)])          # pointing into the specimen
        self.hole_density = hole_density
        self.hole_d = (hole_d_um[0] * UM, hole_d_um[1] * UM)
        if kind == "ion_milled":
            rng = fl.rng_for(seed, 4242)
            c = np.array(centre_um) * UM
            self.holes = []
            for k in range(int(holes)):
                off = c + (rng.normal(size=2) * spread_um * UM if k else 0)
                self.holes.append((off, rng.uniform(*hole_radius_um) * UM))

    def edge_distance(self, X, Y):
        """Signed distance (nm) from the specimen edge: > 0 in the material, < 0 in vacuum."""
        if self.kind == "wedge":
            d = (X - self.edge[0]) * self.n[0] + (Y - self.edge[1]) * self.n[1]
            return d + self.rough(X, Y)
        if self.kind == "ion_milled":
            d = np.full(np.shape(X), 1e12)
            for c, r in self.holes:
                d = np.minimum(d, np.hypot(X - c[0], Y - c[1]) - r)
            return d + self.rough(X, Y)
        d = np.full(np.shape(X), 1e12)
        if self.hole_density > 0:
            cell = 10 * UM
            ci, cj = np.floor(X / cell).astype(np.int64), np.floor(Y / cell).astype(np.int64)
            for di in (-1, 0, 1):
                for dj in (-1, 0, 1):
                    i, j = ci + di, cj + dj
                    has = fl.hash_uniform(self.seed, 61, i, j) < self.hole_density
                    r = (self.hole_d[0] + (self.hole_d[1] - self.hole_d[0]) * fl.hash_uniform(self.seed, 62, i, j)) / 2
                    hx = (i + fl.hash_uniform(self.seed, 63, i, j)) * cell
                    hy = (j + fl.hash_uniform(self.seed, 64, i, j)) * cell
                    d = np.where(has, np.minimum(d, np.hypot(X - hx, Y - hy) - r), d)
            d = d + self.rough(X, Y) * 0.5
        return d

    def parts(self, X, Y):
        return self.edge_distance(X, Y), np.clip(self.var(X, Y), 0.2, 3.0)

    def edge_scale(self):
        return 400.0 if self.kind in ("wedge", "ion_milled") else max(self.hole_d[0] / 2, 200.0)

    def thickness(self, X, Y, px=1.0):
        return self.combine(*self.parts(X, Y), px)

    def combine(self, d, v, px):
        cov = coverage(d, px)
        if self.kind in ("wedge", "ion_milled"):
            t = np.clip(self.slope * np.maximum(d, 0), 0, self.t_max) * v
            # pixels that straddle the edge: thickness of the material part
            t = np.where(d > 0, np.maximum(t, 0.3), 0.0)
            return t * cov
        return self.t0 * v * cov

    def describe(self):
        d = {"kind": self.kind, "t_max_nm": self.t_max}
        if self.kind == "film":
            d["thickness_nm"] = self.t0
        else:
            d["slope_nm_per_um"] = self.slope * UM
        if self.kind == "ion_milled":
            d["holes"] = [{"centre_um": (c / UM).round(2).tolist(), "radius_um": round(r / UM, 2)} for c, r in self.holes]
        if self.kind == "wedge":
            d.update(edge_point_um=(self.edge / UM).tolist(), thin_towards=(-self.n).round(3).tolist())
        return d


class Bending:
    """Bent foil: lattice tilt (rad) = ∇h of a smooth height field with rms tilt `rms_mrad` and correlation length
    `length_um`; optionally a periodic field (tile period in nm)."""

    def __init__(self, seed=0, rms_mrad=3.0, length_um=2.0, period=None, tag="bend"):
        self.rms = rms_mrad * 1e-3
        L = length_um * UM if period is None else min(length_um * UM, period)
        self.h = fl.MultiField(seed, tag, [L, L / 3], [1.0, 0.25], 0.0, period=period)
        # normalise the rms slope numerically
        rng = np.random.default_rng(1)
        x = rng.random(4000) * 50 * L
        y = rng.random(4000) * 50 * L
        _, gx, gy = self.h(x, y, grad=True)
        self.k = self.rms / max(1e-30, math.sqrt(np.mean(gx * gx + gy * gy) / 2))

    def tilt(self, X, Y):
        if self.rms == 0:
            z = np.zeros(np.shape(X))
            return z, z
        _, gx, gy = self.h(X, Y, grad=True)
        return gx * self.k, gy * self.k
