"""
Specimen components.  Each component renders its own exit wave (and ground truth) on a window of the beam frame:

GridBars        opaque Cu bars of the mesh grid
AmorphousLayer  amorphous film (support carbon, amorphous foils, glue, surface layers): periodic exit-wave tile
                (period >= 1.3 × field of view) scaled by the local thickness
Particles       nanoparticles stored procedurally per cell (position, size, shape, orientation of every particle on
                the whole grid, identical on every visit); mesoscale: analytic projected shape + diffraction contrast;
                atomic: multislice through the particle's atoms (cached per particle and orientation)
CrystalDomains  single crystal, bicrystal (with optional glue layer), flakes: thickness map, bending, dislocations
                and stacking faults; zone-axis multislice LUT (atomic) or dynamical two-beam set (any orientation)
Polycrystal     grains of a power-weighted Voronoi tessellation (jittered cells, log-normal sizes), phases, texture,
                grain-boundary complexions (amorphous intergranular films) and segregation
"""

import math
from collections import OrderedDict

import numpy as np

from . import fields as fl
from . import geometry as geo
from . import structures as S
from .beams import ReflectionSet, aperture_pass, reflection_set, zone_lut
from .context import LOD_ATOMIC, LOD_MESO, LayerOut, check
from .defects import DefectField, Dislocation, StackingFault, column_fault_depth
from .materials import material
from .wave import AmorphousTile, Multislice, Window, fft2, good_size, ifft2

CLS = {"vacuum": 0, "film": 1, "particle": 2, "grid": 3, "crystal": 4, "interface": 5, "boundary": 6, "defect": 7}
CLS_NAMES = {v: k for k, v in CLS.items()}
UM = 1000.0


class _LRU(OrderedDict):
    def __init__(self, maxsize=64):
        super().__init__()
        self.maxsize = maxsize

    def get(self, k):
        if k in self:
            self.move_to_end(k)
            return self[k]
        return None

    def put(self, k, v):
        self[k] = v
        self.move_to_end(k)
        while len(self) > self.maxsize:
            self.popitem(last=False)


def add_scatter(maps, mat, tb, kv, sl=None, n=None, vproj=None):
    """Accumulate the STEM scattering maps (_tau, _tauth0, _vproj) of a material with path length tb."""
    a, b = mat.scatter_params(kv)
    for key, val in (("_tau", a * tb), ("_tauth0", b * tb), ("_vproj", mat.V0 * tb if vproj is None else vproj)):
        if sl is None:
            maps[key] = maps.get(key, 0) + val
        else:
            if key not in maps:
                maps[key] = np.zeros((n, n), np.float32)
            maps[key][sl] += val


def background_fraction(ctx):
    """Fraction of the electrons scattered to high angles (beyond the beams kept in the calculation) that still
    reach the camera as a diffuse background: most of them without an objective aperture, none with one."""
    return 0.0 if ctx.optics.get("obj_in") else 0.7


def _mul(a, b):
    if a is None:
        return b
    if b is None:
        return a
    return a * b


# ============================================================================================== grid
class GridBars:
    kind = "grid"

    def __init__(self, grid):
        self.grid = grid

    def render(self, ctx):
        px_s = ctx.win.d * ctx.path
        ray = ctx.ray()
        cov = ctx.field(lambda X, Y: self.grid.bar_cover(X, Y, px_s / 3, ray), self.grid.bar / 4, key="grid", feature_nm=self.grid.bar / 2)
        out = LayerOut()
        if np.any(cov > 0):
            out.psi = np.sqrt(np.clip(1 - cov, 0, 1)).astype(np.float32)
            out.cls = np.where(cov > 0.5, CLS["grid"], 0).astype(np.uint8)
        return out

    def describe(self):
        return dict(self.grid.describe(), type="grid")


# ============================================================================================== amorphous
_TILES = _LRU(12)


def tile_period(side_nm):
    """Tile period from a fixed ladder (4 nm · 2^k): the same tile for every field of view up to the next step."""
    L = 4.0
    while L < side_nm:
        L *= 2
    return L


def amorphous_tile_for(mat, ctx, t0, seed, crystallites=None, tag=0):
    """The periodic exit-wave tile (see wave.AmorphousTile) for this window: period >= window side (which is
    >= 1.3 × field of view), sampling = window pixel."""
    side = ctx.win.side * ctx.path
    L = tile_period(side)
    d = ctx.win.d
    n = good_size(L / d)
    if n > 8192:
        n = 8192
    d = L / n
    mode = "auto" if ctx.lod == LOD_ATOMIC else "gauss"
    key = (mat.name, L, n, round(t0, 3), seed, mode, tag, bool(crystallites))
    t = _TILES.get(key)
    if t is None:
        t = AmorphousTile(mat, L, t0, d, ctx.kv, seed=seed, mode=mode, atom_budget=ctx.atom_budget // 2,
                          crystallites=crystallites)
        _TILES.put(key, t)
    return t


class AmorphousLayer:
    """Amorphous film with thickness thickness_fn(X, Y, px) (nm, specimen frame)."""
    kind = "amorphous"

    def __init__(self, mat, thickness_fn, seed=0, name="amorphous film", cls="film", scale_nm=200.0, crystallites=None,
                 t_nominal=20.0, tag=0, feature_nm=None, mean_fn=None, cell_nm=None, geom=None):
        self.feature = feature_nm
        self.geom = geom                        # object with parts(X, Y) -> (sd, smooth), combine(sd, smooth, px), edge_scale()
        self.mean_fn = mean_fn                  # () -> mean thickness, for pixels >> cell_nm
        self.cell = cell_nm
        self.mat = material(mat)
        self.thickness_fn = thickness_fn
        self.seed = seed
        self.name = name
        self.cls = CLS[cls]
        self.scale = scale_nm
        self.cryst = crystallites
        if crystallites:
            self.cryst = dict(crystallites, material=material(crystallites["material"]))
        self.t0 = float(t_nominal)
        self.tag = tag

    def render(self, ctx):
        px_s = ctx.win.d * ctx.path
        sub = 3.0 if (self.feature and ctx.win.d * ctx.path > self.feature / 2) else 1.0
        if self.mean_fn is not None and self.cell and ctx.win.d * ctx.path > 0.5 * self.cell:
            # pixels much larger than the holes / strands: mean thickness with the statistical fluctuation of the
            # film fraction inside each pixel
            X, Y = ctx.spec_mesh
            nper = (ctx.win.d * ctx.path / self.cell) ** 2
            t = self.mean_fn() * np.clip(1 + 0.5 * fl.lattice_noise(self.seed, 977, X, Y, ctx.win.d * ctx.path) / math.sqrt(nper), 0, 2)
        elif self.geom is not None and sub == 1.0:
            sd, sm = ctx.field(self.geom.parts, self.geom.edge_scale(), key=("parts", id(self)))
            t = self.geom.combine(sd, sm, px_s)
        elif self.geom is not None:
            # pixels comparable to the holes / strands: smooth part once (coarse), edges super-sampled
            _, sm = ctx.field(self.geom.parts, 2000.0, key=("parts-smooth", id(self)))
            cov = ctx.field(lambda X, Y: geo.coverage(self.geom.film_sd(X, Y), px_s / 3), self.scale, key=("cov", id(self)),
                            feature_nm=self.feature)
            t = self.geom.combine(np.full_like(cov, 1e9), sm * cov, px_s)
        else:
            t = ctx.field(lambda X, Y: self.thickness_fn(X, Y, px_s / sub), self.scale, key=("thick", id(self)), feature_nm=self.feature)
        out = LayerOut()
        if not np.any(t > 0.01):
            return out
        tb = t * ctx.path
        tile = amorphous_tile_for(self.mat, ctx, self.t0, self.seed, self.cryst, self.tag)
        X, Y = ctx.spec_mesh
        if abs(ctx.path - 1) < 1e-6 and abs(tile.d - ctx.win.d) < 1e-9:
            # untilted: exact periodic continuation of the tile (integer roll + sub-pixel Fourier shift)
            w = Window(ctx.centre[0], ctx.centre[1], ctx.win.n, ctx.win.d)
            dV = tile.roll_to(w)
        else:
            dV = tile.sample(X, Y)
        ratio = np.clip(tb / self.t0, 0, None)
        V = self.mat.V0 * tb + np.sqrt(ratio) * dV
        mu = self.mat.mu_per_nm(ctx.kv, ctx.theta_cut)
        out.psi = np.exp(1j * ctx.sigma * V - 0.5 * mu * tb).astype(np.complex64)
        out.cls = np.where(t > 0.5, self.cls, 0).astype(np.uint8)
        out.thick = t.astype(np.float32)
        if getattr(ctx, "want_stem", False):
            add_scatter(out.maps, self.mat, tb, ctx.kv, vproj=V)
        return out

    def describe(self):
        return {"type": "amorphous", "name": self.name, "material": self.mat.summary()}


# ============================================================================================== particles
DEFAULT_SHAPES = {"sphere": {"d": 10.0}, "cube": {"a": 10.0}, "octahedron": {"a": 12.0}, "cuboctahedron": {"a": 10.0},
                  "truncated_octahedron": {"a": 10.0}, "rod": {"d": 4.0, "L": 30.0}, "needle": {"d": 6.0, "L": 200.0},
                  "platelet": {"d": 40.0, "t": 6.0}, "triangle": {"d": 40.0, "t": 8.0}, "disc": {"d": 30.0, "t": 5.0},
                  "tube": {"d": 20.0, "d_inner": 8.0, "L": 300.0}, "core_shell": {"d": 15.0, "shell": 3.0},
                  "nanotube": {"d": 1.4, "walls": 1, "L": 200.0}}


class Population:
    """One kind of particle: material, shape, size distribution, number density, orientation distribution."""

    def __init__(self, d, idx, seed):
        self.idx = idx
        self.seed = seed
        self.shape = d.get("shape", "sphere")
        default = "%s/%s core-shell" % (d.get("core", "Fe3O4"), d.get("shell", "FeO")) if self.shape == "core_shell" else \
            "%s %s" % (d.get("material", "Au"), self.shape)
        self.name = d.get("name", default)
        self.density = float(d.get("number_per_um2", d.get("density_per_um2", 20.0)))
        size = dict(DEFAULT_SHAPES.get(self.shape, {"d": 10.0}))
        size.update(d.get("size_nm", {}) or {})
        self.size = size
        self.cv = float(d.get("size_cv", 0.2))                     # log-normal spread of the size
        self.size_max = d.get("size_max_nm")                       # optional: no particle larger than this (main size)
        self.orientation = d.get("orientation", "random")          # random | facet | flat | zone
        self.tilt_sd = math.radians(float(d.get("tilt_sd_deg", 3.0)))
        self.zone = d.get("zone")
        self.over_holes = bool(d.get("over_holes", False))
        self.clustering = float(d.get("clustering", 0.0))         # 0: hard-core random, >0: aggregates
        if self.shape == "nanotube":
            self.mat = material(d.get("material", "graphite"))
            self.cnt_element = "BN" if self.mat.name.lower() in ("hbn", "bn") else "C"
        elif self.shape == "core_shell":
            self.mat = material(d.get("core", d.get("material", "Fe3O4")))
            self.shell_mat = material(d.get("shell", "FeO"))
            self.epitaxial = bool(d.get("epitaxial", True))
        else:
            self.mat = material(d.get("material", "Au"))
        # crystal direction along the shape axis (needles/rods/tubes: x of the shape frame; platelets: z)
        self.axis_uvw = d.get("axis_uvw")
        self.R_sc = self._shape_from_crystal()
        self.extent = S.shape_extent(self.shape, {k: v * (1 + 2.5 * self.cv) for k, v in size.items() if k != "walls"}) \
            if self.shape != "nanotube" else size["L"] * (1 + 2.5 * self.cv)

    def _shape_from_crystal(self):
        """Rotation crystal Cartesian -> shape frame."""
        st = self.mat.structure if self.mat.kind == "crystal" else None
        if st is None or self.axis_uvw is None:
            if st is not None and self.shape in ("needle", "rod", "tube") and self.axis_uvw is None:
                # default: needle axis along c
                c = st.A[2] / np.linalg.norm(st.A[2])
                return _align(c, np.array([1.0, 0, 0]))
            return np.eye(3)
        v = np.asarray(self.axis_uvw, float) @ st.A
        v /= np.linalg.norm(v)
        target = np.array([0, 0, 1.0]) if self.shape in ("platelet", "triangle", "disc") else np.array([1.0, 0, 0])
        return _align(v, target)

    def volume(self, size):
        """Volume (nm³) of a particle of this population: the nominal shape's volume scaled with the size factor
        (draw() scales all dimensions alike), so the shape is integrated once per population."""
        if self.shape == "nanotube":
            return size["L"] * math.pi * size["d"] * 0.34 * size.get("walls", 1)
        v0 = getattr(self, "_v0", None)
        if v0 is None:
            v0 = self._v0 = S.shape_volume(self.shape, self.size)
        k = next((k for k in ("d", "a", "L") if k in self.size and self.size[k]), None)
        f = size[k] / self.size[k] if k else 1.0
        return v0 * f ** 3

    def draw(self, rng):
        """Size dict and orientation (shape frame -> specimen frame) of one particle."""
        f = math.exp(rng.normal(0, self.cv) - self.cv ** 2 / 2) if self.cv > 0 else 1.0
        if self.size_max:                                          # clip the main dimension (d, a or L)
            k0 = next((k for k in ("d", "a", "L") if k in self.size and self.size[k]), None)
            if k0:
                f = min(f, float(self.size_max) / self.size[k0])
        size = {k: (v * f if k not in ("walls",) else v) for k, v in self.size.items()}
        if self.shape == "nanotube":
            size["L"] = self.size["L"] * math.exp(rng.normal(0, 0.5))
            size["walls"] = int(max(1, round(self.size.get("walls", 1) + rng.integers(-1, 2) * (self.size.get("walls", 1) > 1))))
        if "d_inner" in size and size["d_inner"] >= size["d"]:
            size["d_inner"] = 0.5 * size["d"]
        phi = rng.uniform(0, 2 * math.pi)
        small = fl.small_tilt(rng.normal(0, self.tilt_sd), rng.normal(0, self.tilt_sd))
        o = self.orientation
        if o == "random":
            R = fl.random_rotation(rng)
        elif o in ("flat", "facet", "zone"):
            if self.shape in ("needle", "rod", "tube", "nanotube"):
                R = fl.rot_z(phi) @ fl.rot_x(rng.uniform(0, 2 * math.pi)) if o == "flat" else fl.rot_z(phi)
                R = small @ R
            elif o == "zone" and self.zone is not None and self.mat.kind == "crystal":
                e1, e2, z = self.mat.structure.zone_frame(self.zone)
                R = fl.rot_z(phi) @ np.array([e1, e2, z]) @ self.R_sc.T
                R = small @ R if self.tilt_sd > 0 else R
            else:
                R = small @ fl.rot_z(phi)
        else:
            raise ValueError("orientation must be random, flat, facet or zone")
        return size, R


def _align(v, target):
    """Rotation that maps unit vector v onto target."""
    v = v / np.linalg.norm(v)
    t = target / np.linalg.norm(target)
    c = float(v @ t)
    if c > 1 - 1e-12:
        return np.eye(3)
    if c < -1 + 1e-12:
        a = np.cross(v, [1, 0, 0]) if abs(v[0]) < 0.9 else np.cross(v, [0, 1, 0])
        a /= np.linalg.norm(a)
        return 2 * np.outer(a, a) - np.eye(3)
    k = np.cross(v, t)
    K = np.array([[0, -k[2], k[1]], [k[2], 0, -k[0]], [-k[1], k[0], 0]])
    return np.eye(3) + K + K @ K / (1 + c)


class Particle:
    __slots__ = ("id", "pop", "x", "y", "size", "R", "bodies", "extent", "z0")

    def describe(self, include_orientation=True):
        p = self.pop
        d = {"id": int(self.id), "population": p.name, "material": p.mat.name, "shape": p.shape, "x_nm": round(float(self.x), 2),
             "y_nm": round(float(self.y), 2), "size_nm": {k: (round(float(v), 3) if k != "walls" else int(v)) for k, v in self.size.items()},
             "volume_nm3": round(p.volume(self.size), 2) if p.shape != "nanotube" else None,
             "equivalent_diameter_nm": round((6 / math.pi * p.volume(self.size)) ** (1 / 3), 3) if p.shape != "nanotube" else self.size["d"]}
        if include_orientation:
            Rc = self.R @ p.R_sc
            d["orientation_matrix"] = Rc.round(5).tolist()       # crystal Cartesian -> specimen
            d["euler_bunge_deg"] = [round(v, 3) for v in fl.euler_from_matrix(Rc)]
            if p.mat.kind == "crystal":
                st = p.mat.structure
                zc = Rc.T @ np.array([0, 0, 1.0])
                uvw = np.linalg.solve(st.A.T, zc)
                d["beam_direction_uvw"] = (uvw / np.max(np.abs(uvw))).round(4).tolist()
        return d


class Particles:
    """Particles on a support (or free-standing, `support=None`)."""
    kind = "particles"

    def __init__(self, populations, support=None, grid=None, seed=0, support_thickness=None):
        self.pops = [Population(d, i, seed) for i, d in enumerate(populations)]
        self.support = support
        self.grid = grid
        self.seed = seed
        self.ext = max(p.extent for p in self.pops)
        self.cell = max(200.0, 3 * self.ext)
        self._cells = _LRU(20000)
        self._sd = {}
        self._waves = _LRU(256)
        self.support_thickness = support_thickness

    # ------------------------------------------------------------------ procedural storage
    def _candidates(self, i, j):
        c = self._cells.get(("c", i, j))
        if c is not None:
            return c
        self._prepare([(i, j)])
        return self._cells.get(("c", i, j))

    def _prepare(self, cells):
        """Candidates of many cells at once: the points of every cell from its own random stream, the snapping to
        the lacey strands for all of them in a few vectorised support evaluations, then the particles (sizes and
        orientations continue each cell's stream, so the result does not depend on which cells are batched)."""
        cells = [c for c in dict.fromkeys(cells) if self._cells.get(("c",) + c) is None]
        if not cells:
            return
        A = (self.cell / UM) ** 2
        jobs = []                                                       # (i, j, p, rng, pts, target)
        for i, j in cells:
            for p in self.pops:
                rng = fl.rng_for(self.seed, 31337, p.idx, i, j)
                if p.clustering > 0:
                    n_par = rng.poisson(p.density * A / max(1.0, 1 + 10 * p.clustering))
                    pts = []
                    for _ in range(n_par):
                        cx, cy = rng.random() * self.cell, rng.random() * self.cell
                        m = 1 + rng.poisson(10 * p.clustering)
                        sp = p.extent * 1.2 * math.sqrt(m)
                        for _ in range(m):
                            pts.append((cx + rng.normal(0, sp), cy + rng.normal(0, sp)))
                else:
                    n = rng.poisson(p.density * A)
                    pts = [(rng.random() * self.cell, rng.random() * self.cell) for _ in range(n)]
                P = np.array(pts, float).reshape(-1, 2) + np.array([i * self.cell, j * self.cell])
                tgt = (2.0 + rng.random(len(P)) * 0.25 * self.support.lace.strand) if (len(P) and self._attach(p)) else None
                jobs.append((i, j, p, rng, P, tgt))
        snap = [k for k, jb in enumerate(jobs) if jb[5] is not None]
        if snap:
            Pall = np.concatenate([jobs[k][4] for k in snap])
            Tall = np.concatenate([jobs[k][5] for k in snap])
            Pall = self._snap_to_strands(Pall, Tall)
            a = 0
            for k in snap:
                n = len(jobs[k][4])
                jb = jobs[k]
                jobs[k] = (jb[0], jb[1], jb[2], jb[3], Pall[a:a + n], jb[5])
                a += n
        out = {c: [] for c in cells}
        for i, j, p, rng, P, _ in jobs:
            for k, (x, y) in enumerate(P):
                size, R = p.draw(rng)
                part = Particle()
                part.id = int(fl.hash_u64(self.seed, p.idx, i, j, k) & np.uint64(0x3FFFFFFF)) + 1
                part.pop, part.size, part.R = p, size, R
                part.x, part.y = float(x), float(y)
                part.extent = S.shape_extent(p.shape, size) if p.shape != "nanotube" else size["L"]
                part.bodies = None
                out[(i, j)].append((rng.random(), part))
        for c, v in out.items():
            self._cells.put(("c",) + c, v)

    def _attach(self, p):
        """Particles that end up on the strands of a lacey film: during drying, the meniscus pulls the particles
        that land over a hole to the nearest strand, so lacey strands are decorated at their edges."""
        return self.support is not None and getattr(self.support, "kind", None) == "lacey" and not p.over_holes

    def _snap_to_strands(self, P, target):
        P = np.array(P, float)
        x0, y0 = P[:, 0] + 0.0, P[:, 1] + 0.0
        capture = 0.6 * self.support.lace.hole
        e = 2.0
        ox = np.array([0.0, e, -e, 0.0, 0.0])[:, None]
        oy = np.array([0.0, 0.0, 0.0, e, -e])[:, None]
        for _ in range(3):
            v = self.support.film_sd(P[:, 0] + ox, P[:, 1] + oy)             # value and gradient stencil in one call
            sd = v[0]
            gx = (v[1] - v[2]) / (2 * e)
            gy = (v[3] - v[4]) / (2 * e)
            g2 = np.maximum(gx * gx + gy * gy, 0.25)
            mv = (sd < target) & (sd > -capture)
            if not mv.any():
                break
            step = np.clip(target - sd, 0, capture) / g2
            P[mv, 0] += (step * gx)[mv]
            P[mv, 1] += (step * gy)[mv]
        far = np.hypot(P[:, 0] - x0, P[:, 1] - y0) > capture
        P[far, 0], P[far, 1] = x0[far], y0[far]                          # not captured: rejected later as over a hole
        return P

    def _cell(self, i, j):
        key = ("k", i, j)
        c = self._cells.get(key)
        if c is not None:
            return c
        cand = self._candidates(i, j)
        neigh = []
        for di in (-1, 0, 1):
            for dj in (-1, 0, 1):
                if di or dj:
                    neigh += self._candidates(i + di, j + dj)
        kept = []
        if cand:
            xs = np.array([c[1].x for c in cand])
            ys = np.array([c[1].y for c in cand])
            ok = np.ones(len(cand), bool)
            # on the film (support present under the particle centre)
            if self.support is not None:
                sd = self._sd.pop((i, j), None)
                if sd is None or len(sd) != len(cand):
                    sd = self.support.film_sd(xs, ys)
                need = np.array([0.0 if (c[1].pop.over_holes or self._attach(c[1].pop)) else 0.35 * c[1].extent
                                 for c in cand])
                ok &= sd > need
            if self.grid is not None:
                ok &= ~self.grid.outside(xs, ys)
            # Matérn type II hard core: drop a particle if a higher-priority one overlaps it (clusters may touch)
            allc = cand + neigh
            ax = np.array([c[1].x for c in allc])
            ay = np.array([c[1].y for c in allc])
            ar = np.array([0.5 * min(c[1].extent, 2 * (c[1].size.get("d", c[1].size.get("a", 10)))) for c in allc])
            apri = np.array([c[0] for c in allc])
            for a, (pri, part) in enumerate(cand):
                if not ok[a]:
                    continue
                r = 0.5 * min(part.extent, 2 * part.size.get("d", part.size.get("a", 10)))
                d2 = (ax - part.x) ** 2 + (ay - part.y) ** 2
                clash = (d2 < (0.9 * (ar + r)) ** 2) & (apri > pri)
                if clash.any() and part.pop.clustering == 0:
                    ok[a] = False
            kept = [c[1] for c, k in zip(cand, ok) if k]
        self._cells.put(key, kept)
        return kept

    def in_rect(self, x0, y0, x1, y1, margin=0.0):
        m = margin + self.ext + (0.6 * self.support.lace.hole if any(self._attach(p) for p in self.pops) else 0.0)
        I = range(int(math.floor((x0 - m) / self.cell)), int(math.floor((x1 + m) / self.cell)) + 1)
        J = range(int(math.floor((y0 - m) / self.cell)), int(math.floor((y1 + m) / self.cell)) + 1)
        todo = [(i, j) for i in I for j in J if self._cells.get(("k", i, j)) is None]
        for a0 in range(0, len(todo), 1500):                         # batches that fit the cell cache
            part = todo[a0:a0 + 1500]
            self._prepare([(i + di, j + dj) for i, j in part for di in (-1, 0, 1) for dj in (-1, 0, 1)])
            if self.support is not None:                              # on-film test of all new cells in one call
                cs = [(c, self._candidates(*c)) for c in part]
                xs = np.array([q[1].x for _, cc in cs for q in cc])
                if len(xs):
                    ys = np.array([q[1].y for _, cc in cs for q in cc])
                    sd = self.support.film_sd(xs, ys)
                    a = 0
                    for c, cc in cs:
                        self._sd[c] = sd[a:a + len(cc)]
                        a += len(cc)
        out = []
        for i in range(int(math.floor((x0 - m) / self.cell)), int(math.floor((x1 + m) / self.cell)) + 1):
            for j in range(int(math.floor((y0 - m) / self.cell)), int(math.floor((y1 + m) / self.cell)) + 1):
                for p in self._cell(i, j):
                    if x0 - p.extent <= p.x <= x1 + p.extent and y0 - p.extent <= p.y <= y1 + p.extent:
                        out.append(p)
        return out

    def particles(self, x0, y0, x1, y1):
        """Ground truth: all particles whose centre lies in the rectangle (nm), as dicts."""
        return [p.describe() for p in self.in_rect(x0, y0, x1, y1) if x0 <= p.x <= x1 and y0 <= p.y <= y1]

    def _bodies(self, p):
        if p.bodies is None:
            if p.pop.shape == "nanotube":
                s = p.size
                ri = max(0.2, s["d"] / 2 - 0.17)
                ro = s["d"] / 2 + 0.34 * (s.get("walls", 1) - 1) + 0.17
                b = S.make_shape("tube", {"d": 2 * ro, "d_inner": 2 * ri, "L": s["L"]})
            else:
                b = S.make_shape(p.pop.shape, p.size)
            p.bodies = b
        return p.bodies

    # ------------------------------------------------------------------ rendering
    def _statistical(self, ctx):
        """Pixels much larger than the particles (low magnification): the particles' expected projected mass per
        pixel (number density × mean volume, only where they can sit), with Poisson fluctuations per pixel."""
        out = LayerOut()
        n = ctx.win.n
        X, Y = ctx.spec_mesh
        px = ctx.win.d * ctx.path
        psi = np.ones((n, n), np.complex64)
        tot = np.zeros((n, n))
        for p in self.pops:
            vol = S.shape_volume(p.shape, p.size) * math.exp(3 * p.cv * p.cv) if p.shape != "nanotube" else \
                p.size["L"] * math.pi * p.size["d"] * 0.34 * p.size.get("walls", 1)
            dens = p.density / 1e6                                   # per nm²
            if self._attach(p) and px > 0.5 * self.support.lace.hole:
                where = np.ones((n, n))                          # pixels larger than the holes: uniform on average
            elif self._attach(p):
                # decorated strands: all particles of the area sit on (the edges of) the strands
                frac = self.support.film_fraction()
                where = ctx.field(lambda X_, Y_: self.support.cover(self.support.film_sd(X_, Y_), px), 150.0,
                                  key=("pwhere", id(self), p.idx)) / max(frac, 0.02)
            elif self.support is not None and not p.over_holes:
                where = ctx.field(lambda X_, Y_: geo.coverage(self.support.film_sd(X_, Y_) - 0.35 * p.extent, px), 150.0,
                                  key=("pwhere", id(self), p.idx))
            else:
                where = np.ones((n, n))
            lam = dens * px * px
            noise = fl.lattice_noise(self.seed, 4000 + p.idx, X, Y, px)
            fluct = np.clip(1 + noise / np.sqrt(max(lam, 1e-6)), 0, None) if lam < 1e4 else 1.0
            t_avg = dens * vol * where * fluct
            mat = p.pop.mat if hasattr(p, "pop") else p.mat
            mu = mat.mu_per_nm(ctx.kv, ctx.theta_cut)
            psi *= np.exp(1j * ctx.sigma * mat.V0 * t_avg * ctx.path - 0.5 * mu * t_avg * ctx.path).astype(np.complex64)
            tot += t_avg
            if getattr(ctx, "want_stem", False):
                add_scatter(out.maps, mat, t_avg * ctx.path, ctx.kv)
        out.psi = psi
        out.thick = tot.astype(np.float32)
        out.cls = np.where(tot > 0.5, CLS["particle"], 0).astype(np.uint8)
        return out

    def render(self, ctx):
        x0, y0, x1, y1 = ctx.spec_extent()
        ncell = ((x1 - x0) / self.cell + 2) * ((y1 - y0) / self.cell + 2)
        typical = min(S.shape_extent(p.shape, p.size) if p.shape != "nanotube" else p.size["d"] * 4 for p in self.pops)
        if ncell > 40000 or ctx.win.d * ctx.path > 0.6 * typical:
            return self._statistical(ctx)
        parts = self.in_rect(x0, y0, x1, y1)
        out = LayerOut()
        if not parts:
            return out
        n = ctx.win.n
        psi = np.ones((n, n), np.complex64)
        inc = None
        cls = np.zeros((n, n), np.uint8)
        inst = np.zeros((n, n), np.int32)
        thick = np.zeros((n, n), np.float32)
        objs = []
        xw, _ = ctx.win.coords()
        if getattr(ctx, "want_stem", False) and ctx.lod == LOD_ATOMIC:
            self._vp_target = np.zeros((n, n), np.float32)
        self._bg_target = np.zeros((n, n), np.float32)
        for p in parts:
            check()                                    # a newer live-view request cancels this computation
            # particle centre in the beam frame: the particle sits on the film (entrance side), its centre half its
            # height above z = 0, so a tilted stage shifts it against the film by h · sin(tilt)
            bx, by, _ = ctx.spec_to_beam(p.x, p.y, -self._half_height(p))
            bx, by = float(bx), float(by)
            r = 0.5 * p.extent + 1.0
            j0 = int(np.searchsorted(xw, bx - r))
            j1 = int(np.searchsorted(xw, bx + r))
            i0 = int(np.searchsorted(xw, by - r))
            i1 = int(np.searchsorted(xw, by + r))
            if j1 <= 0 or i1 <= 0 or j0 >= n or i0 >= n:
                continue
            j0, i0, j1, i1 = max(j0, 0), max(i0, 0), min(j1, n), min(i1, n)
            objs.append(p)
            Rb = ctx.R_stage @ p.R
            if ctx.lod == LOD_ATOMIC and self._atomic_ok(p, ctx):
                self._paste_atomic(p, ctx, psi, Rb, bx, by)
            sub = (slice(i0, i1), slice(j0, j1))
            Xs, Ys = np.meshgrid(xw[j0:j1] - bx, xw[i0:i1] - by)
            ttot = np.zeros(Xs.shape)
            for role, body, minus in self._bodies(p):
                br = body.rotated(Rb)
                tt = br.thickness(Xs, Ys)
                if minus is not None:
                    tt = tt - minus.rotated(Rb).thickness(Xs, Ys)
                tt = np.clip(tt, 0, None)
                if not np.any(tt > 0):
                    continue
                ttot += tt
                mat = p.pop.shell_mat if role == "shell" else p.pop.mat
                if getattr(ctx, "want_stem", False):
                    vp = None
                    if ctx.lod == LOD_ATOMIC and self._atomic_ok(p, ctx):
                        vp = 0.0                                      # added from the atoms below
                    add_scatter(out.maps, mat, tt, ctx.kv, sl=sub, n=n, vproj=vp)
                if ctx.lod == LOD_ATOMIC and self._atomic_ok(p, ctx):
                    continue
                Rcr = Rb @ p.pop.R_sc if (role != "shell" or getattr(p.pop, "epitaxial", True)) else Rb
                w, i_ = _crystal_or_amorphous_wave(mat, tt, ctx, Rcr, Xs, Ys)
                psi[sub] *= w
                if i_ is not None:
                    if inc is None:
                        inc = np.zeros((n, n), np.float32)
                    inc[sub] += i_
            m = ttot > 0.05
            cls[sub][m] = CLS["particle"]
            inst[sub][m] = p.id
            thick[sub] = np.maximum(thick[sub], ttot)
        if np.any(self._bg_target > 0):
            inc = self._bg_target if inc is None else inc + self._bg_target
        out.psi, out.inc, out.cls, out.inst, out.thick = psi, inc, cls, inst, thick
        out.objects = [("particle", p) for p in objs]
        if getattr(ctx, "want_stem", False) and ctx.lod == LOD_ATOMIC and "_vproj" in out.maps:
            out.maps["_vproj"] = out.maps["_vproj"] + self._vp_target
        return out

    def _half_height(self, p):
        """Half the particle's height along the specimen normal (its resting orientation, untilted stage)."""
        h = getattr(p, "z0", None)
        if h is None:
            t = 0.0
            for role, body, minus in self._bodies(p):
                if role != "core":
                    t = max(t, float(body.rotated(p.R).thickness(np.zeros(1), np.zeros(1))[0]))
            h = p.z0 = 0.5 * t if t > 0 else 0.5 * min(p.extent, p.size.get("d", p.extent))
        return h

    def _atomic_ok(self, p, ctx):
        n_est = p.pop.volume(p.size) * p.pop.mat.n_total if p.pop.shape != "nanotube" else 1e4
        return n_est < ctx.atom_budget and p.extent / ctx.win.d < 6000

    def _paste_atomic(self, p, ctx, psi, Rb, bx, by):
        """Exit wave of the particle's atoms (multislice in a box around it; cached per particle, orientation and
        sampling) multiplied into the window."""
        d = ctx.win.d
        qa = np.round(np.array([ctx.alpha, ctx.beta]) * 4) / 4          # orientation key: stage tilt to 0.25°
        key = (p.id, tuple(qa), round(d, 6), ctx.kv)
        w = self._waves.get(key)
        if w is None:
            w = self._particle_wave(p, ctx, Rb, d)
            self._waves.put(key, w)
        w, vp = w
        nb = w.shape[0]
        xw, _ = ctx.win.coords()
        # box centre at (bx, by): place with integer offset and Fourier sub-pixel shift
        fx = (bx - xw[0]) / d - (nb - 1) / 2
        fy = (by - xw[0]) / d - (nb - 1) / 2
        ix, iy = int(math.floor(fx)), int(math.floor(fy))
        sx, sy = fx - ix, fy - iy
        k = np.fft.fftfreq(nb)
        dw = w - 1
        if sx > 1e-6 or sy > 1e-6:
            dw = ifft2(fft2(dw) * np.exp(-2j * math.pi * (k[None, :] * sx + k[:, None] * sy))).astype(np.complex64)
        n = psi.shape[0]
        a0, b0 = max(0, iy), max(0, ix)
        a1, b1 = min(n, iy + nb), min(n, ix + nb)
        if a1 <= a0 or b1 <= b0:
            return
        psi[a0:a1, b0:b1] *= (1 + dw[a0 - iy:a1 - iy, b0 - ix:b1 - ix])
        fb = background_fraction(ctx)
        if fb > 0:
            loss = np.clip(1 - np.abs(1 + dw) ** 2, 0, 1)
            kk = np.fft.fftfreq(nb, d)
            loss = np.real(ifft2(fft2(loss) * np.exp(-2 * (math.pi * 0.4) ** 2 * (kk[None, :] ** 2 + kk[:, None] ** 2))))
            self._bg_target[a0:a1, b0:b1] += fb * np.clip(loss[a0 - iy:a1 - iy, b0 - ix:b1 - ix], 0, 1)
        if vp is not None and getattr(ctx, "want_stem", False):
            vps = vp
            if sx > 1e-6 or sy > 1e-6:
                vps = np.real(ifft2(fft2(vp) * np.exp(-2j * math.pi * (k[None, :] * sx + k[:, None] * sy))))
            mp = self._vp_target
            mp[a0:a1, b0:b1] += vps[a0 - iy:a1 - iy, b0 - ix:b1 - ix]

    def _particle_wave(self, p, ctx, Rb, d):
        pop = p.pop
        bodies = self._bodies(p)
        ext = p.extent
        half = ext / 2 + 0.8
        if pop.shape == "nanotube":
            at = S.carbon_nanotube(p.size["L"], p.size["d"], p.size.get("walls", 1), seed=p.id, element=pop.cnt_element)
            at = at.transformed(Rb)
        else:
            parts = []
            for role, body, minus in bodies:
                mat = pop.shell_mat if role == "shell" else pop.mat
                Rc = Rb @ pop.R_sc if (role != "shell" or getattr(pop, "epitaxial", True)) else Rb @ fl.random_rotation(fl.rng_for(p.id, 5))
                br = body.rotated(Rb)
                mr = minus.rotated(Rb) if minus is not None else None

                def inside(P, br=br, mr=mr):
                    m = br.inside(P)
                    if mr is not None:
                        m &= ~mr.inside(P)
                    return m
                lo, hi = _tight_box(inside, half)
                if mat.kind == "crystal":
                    parts.append(S.fill_crystal(mat, Rc, np.zeros(3), lo, hi, seed=self.seed, domain=p.id, inside=inside))
                else:
                    tile = S.amorphous_tile(mat, 2 * half, 2 * half, seed=p.id)
                    tile.pos -= half
                    parts.append(tile.select(inside(tile.pos)))
            at = S.Atoms.concat(parts)
        nb = good_size(2 * half / d) + 2
        win = Window(0.0, 0.0, nb, d)
        if len(at):
            at.pos[:, 2] -= at.pos[:, 2].min()
        ms = Multislice(win, ctx.kv, dz=0.3, tilt_mrad=ctx.optics.get("tau_mrad", (0, 0)))
        return ms.run(at), ms.pot(at)

    def describe(self):
        return {"type": "particles", "populations": [{"name": p.name, "material": p.mat.name, "shape": p.shape, "size_nm": p.size,
                                                      "size_cv": p.cv, "number_per_um2": p.density, "orientation": p.orientation}
                                                     for p in self.pops]}


def _tight_box(inside, half, n=40):
    """Axis-aligned bounding box of a (rotated) particle body from a coarse 3D sampling of the cube ±half."""
    g = np.linspace(-half, half, n)
    X, Y, Z = np.meshgrid(g, g, g, indexing="ij")
    P = np.stack([X.ravel(), Y.ravel(), Z.ravel()], 1)
    m = inside(P)
    if not m.any():
        return np.full(3, -half), np.full(3, half)
    step = g[1] - g[0]
    return P[m].min(0) - 1.5 * step, P[m].max(0) + 1.5 * step


def _crystal_or_amorphous_wave(mat, t, ctx, Rcr, Xb, Yb, origin=(0.0, 0.0), defects=None):
    """Exit wave of a region of material with projected thickness t (beam frame, nm) for the mesoscale model:
    crystals: dynamical two-beam set (diffraction contrast + resolved lattice fringes); amorphous: phase +
    mass-thickness absorption.  Returns (psi, incoherent intensity or None); only pixels with t > 0 are computed,
    in chunks (memory)."""
    shp = t.shape
    psi = np.ones(shp, np.complex64)
    if mat.kind != "crystal":
        mu = mat.mu_per_nm(ctx.kv, ctx.theta_cut)
        return np.exp(1j * ctx.sigma * mat.V0 * t - 0.5 * mu * t).astype(np.complex64), None
    m = t > 1e-3
    if not m.any():
        return psi, None
    rs = reflection_set(mat, ctx.kv)
    Gb = rs.beam_frame(Rcr)
    tau = ctx.optics.get("tau_mrad", (0, 0))
    tt_all = t[m]
    idx = rs.active(Gb, tau, t_max=float(tt_all.max()))
    mu0 = 0.35 * mat.mu_per_nm(ctx.kv, 120.0)
    base = np.exp(1j * ctx.sigma * mat.V0 * tt_all - 0.5 * mu0 * tt_all)
    if len(idx) == 0:
        psi[m] = base
        return psi, None
    s0 = rs.excitation(Gb, tau)[idx]
    gperp = Gb[idx, :2]
    kmax = min(0.45 / ctx.win.d, 0.5 / max(ctx.px, 1e-6))
    resolved = np.hypot(gperp[:, 0], gperp[:, 1]) < kmax
    passes = aperture_pass(gperp, ctx.lam, ctx.optics)
    un = (~resolved) & passes
    X, Y = Xb[m] - origin[0], Yb[m] - origin[1]
    out = np.empty(len(tt_all), np.complex64)
    inc = np.zeros(len(tt_all), np.float32) if un.any() else None
    CH = max(2048, int(1e7 // max(1, len(idx))))
    for a in range(0, len(tt_all), CH):
        check()
        sl = slice(a, a + CH)
        tt = tt_all[sl]
        phi0, phig = rs.amplitudes(idx, np.repeat(s0[None, :], len(tt), 0), tt)
        ps = phi0.astype(np.complex64)
        for k in np.nonzero(resolved)[0]:
            ps += (phig[:, k] * np.exp(2j * math.pi * (gperp[k, 0] * X[sl] + gperp[k, 1] * Y[sl]))).astype(np.complex64)
        out[sl] = ps * base[sl]
        if inc is not None:
            inc[sl] = np.sum(np.abs(phig[:, un]) ** 2, axis=1) * np.exp(-mu0 * tt)
    psi[m] = out
    if inc is None:
        return psi, None
    I = np.zeros(shp, np.float32)
    I[m] = inc
    return psi, I


# ============================================================================================== crystals
class CrystalDomain:
    """One crystal of a single-crystal or bicrystal specimen."""

    def __init__(self, mat, zone=(0, 0, 1), inplane_deg=0.0, region=None, seed=0, domain=0, defects=None, name=None,
                 misorientation_mrad=(0.0, 0.0), origin_nm=(0.0, 0.0)):
        self.mat = material(mat)
        st = self.mat.structure
        if st is None:
            raise ValueError("a crystal domain needs a crystalline material (CIF)")
        self.zone = [int(v) for v in zone]
        e1, e2, z = st.zone_frame(self.zone)
        Rz = np.array([e1, e2, z])                                  # crystal Cartesian -> specimen (zone along z)
        self.R_c = fl.small_tilt(misorientation_mrad[0] * 1e-3, misorientation_mrad[1] * 1e-3) @ fl.rot_z(math.radians(inplane_deg)) @ Rz
        self.region = region                                        # fn(X, Y) -> signed distance (> 0 inside), or None
        self.domain = domain
        self.seed = seed
        self.name = name or "%s [%s]" % (self.mat.name, "".join(str(v) for v in self.zone))
        self.origin = np.array([origin_nm[0], origin_nm[1], 0.0])
        self.defects = defects                                      # DefectField or None


def _crystal_vproj(dom, ctx, tb, Xb, Yb):
    """Projected potential (V·nm) of a crystal column by Fourier synthesis of its zone reflections (atom columns
    for STEM): tb (V0 + Σ_g V_g exp(2πi g·(x - O))) over reflections with |g_z| t < 0.25."""
    rs = reflection_set(dom.mat, ctx.kv)
    Rb = ctx.R_stage @ dom.R_c
    Gb = rs.beam_frame(Rb)
    ob = ctx.spec_to_beam(dom.origin[0], dom.origin[1], 0.0)
    kmax = 0.45 / ctx.win.d
    t = float(np.median(tb))
    sel = np.nonzero((np.abs(Gb[:, 2]) * t < 0.25) & (np.hypot(Gb[:, 0], Gb[:, 1]) < kmax))[0]
    v = np.full(len(tb), dom.mat.V0, np.float64)
    X, Y = Xb - float(ob[0]), Yb - float(ob[1])
    for k in sel:
        v += np.real(rs.V[k] * np.exp(2j * math.pi * (Gb[k, 0] * X + Gb[k, 1] * Y)))
    return (np.clip(v, 0, None) * tb).astype(np.float32)


class CrystalDomains:
    """Single crystal / bicrystal / glued crystals with a common thickness map and bending."""
    kind = "crystal"

    def __init__(self, domains, thickness, bending=None, seed=0, model="auto", glue=None, interface_cls="interface"):
        self.domains = domains
        self.thickness = thickness
        self.bending = bending
        self.seed = seed
        self.model = model                                          # auto | lut | twobeam
        self.glue = glue                                            # (AmorphousLayer, strip fn) or None

    def render(self, ctx):
        px_s = ctx.win.d * ctx.path
        d_, v_ = ctx.field(self.thickness.parts, self.thickness.edge_scale(), key=("cparts", id(self)))
        t = self.thickness.combine(d_, v_, px_s)
        out = LayerOut()
        n = ctx.win.n
        if not np.any(t > 0.05):
            return out
        Xs, Ys = ctx.spec_mesh
        if self.bending is not None:
            thx = ctx.field(lambda X, Y: self.bending.tilt(X, Y)[0], 400.0, key=("bx", id(self)))
            thy = ctx.field(lambda X, Y: self.bending.tilt(X, Y)[1], 400.0, key=("by", id(self)))
        else:
            thx = thy = np.zeros((n, n))
        psi = np.ones((n, n), np.complex64)
        inc = None
        cls = np.zeros((n, n), np.uint8)
        inst = np.zeros((n, n), np.int32)
        Xb, Yb = ctx.win.mesh()
        objects = []
        for k, dom in enumerate(self.domains):
            check()
            if dom.region is not None:
                sd = ctx.field(dom.region, 400.0, key=("reg", id(dom)))
                m = sd > 0
            else:
                m = np.ones((n, n), bool)
            m &= t > 0.05
            if not m.any():
                continue
            tb = (t * ctx.path)[m]
            defects = []
            if dom.defects is not None and ctx.win.side * ctx.path <= 20_000 and ctx.win.d <= 25.0:
                x0, y0, x1, y1 = ctx.spec_extent()
                defects = dom.defects.near(x0, y0, x1, y1, margin=150.0)
                objects += [("defect", d) for d in defects]
            jit = None
            if ctx.win.d > 15.0:
                # pixels larger than thickness fringes / bend contours: average the diffracted intensities over the
                # thickness and tilt variation inside each pixel
                gty, gtx = np.gradient(t * ctx.path, ctx.win.d)
                gxy, gxx = np.gradient(thx, ctx.win.d)
                gyy, gyx = np.gradient(thy, ctx.win.d)
                jit = (np.hypot(gtx, gty)[m] * ctx.win.d, np.hypot(gxx, gxy)[m] * ctx.win.d, np.hypot(gyx, gyy)[m] * ctx.win.d)
            w, i_ = self._domain_wave(dom, ctx, tb, thx[m], thy[m], Xb[m], Yb[m], Xs[m], Ys[m], defects, jit)
            psi[m] = w
            if i_ is not None:
                if inc is None:
                    inc = np.zeros((n, n), np.float32)
                inc[m] = i_
            cls[m] = CLS["crystal"]
            inst[m] = dom.domain + 1
            if getattr(ctx, "want_stem", False):
                vp = _crystal_vproj(dom, ctx, tb, Xb[m], Yb[m]) if ctx.lod == LOD_ATOMIC else None
                mp = {}
                add_scatter(mp, dom.mat, tb, ctx.kv, vproj=vp)
                for key, val in mp.items():
                    out.maps.setdefault(key, np.zeros((n, n), np.float32))[m] += val
            if defects:
                near = _defect_mask(defects, Xs[m], Ys[m], tb, ctx)
                cl = cls[m]
                cl[near] = CLS["defect"]
                cls[m] = cl
        if self.glue is not None:
            layer, strip = self.glue
            g = layer.render(ctx)
            if g.psi is not None:
                gm = ctx.field(strip, 200.0, key=("glue", id(self))) > 0
                psi = np.where(gm, g.psi, psi)
                cls[gm & (g.thick > 0.5)] = CLS["interface"]
                if inc is not None:
                    inc[gm] = 0
        out.psi, out.inc, out.cls, out.inst = psi, inc, cls, inst
        out.thick = t.astype(np.float32)
        out.objects = objects
        out.maps.update({"tilt_x_mrad": (thx * 1e3).astype(np.float32), "tilt_y_mrad": (thy * 1e3).astype(np.float32)})
        return out

    def _domain_wave(self, dom, ctx, tb, thx, thy, Xb, Yb, Xs, Ys, defects, jit=None):
        Rb = ctx.R_stage @ dom.R_c
        tau = ctx.optics.get("tau_mrad", (0, 0))
        ob = (ctx.spec_to_beam(dom.origin[0], dom.origin[1], 0.0))
        ob = (float(ob[0]), float(ob[1]))
        # displacement of the lattice at mid-depth of each column (defects)
        u = None
        if defects:
            P = np.stack([Xs, Ys, tb / ctx.path / 2], -1)
            u = dom.defects.displacement(P, [d for d in defects if isinstance(d, Dislocation)]) @ ctx.R_stage.T
        model = self.model
        use_lut = False
        if model in ("auto", "lut") and ctx.lod == LOD_ATOMIC:
            lut = zone_lut(dom.mat, dom.zone, ctx.kv, t_max_nm=min(500.0, float(tb.max()) + 5))
            tl = lut.tilts(Rb, tau, extra=(thx, thy))
            use_lut = model == "lut" or float(np.abs(tl).max()) < 40.0
        if use_lut:
            Gb = lut.Gc @ Rb.T
            gp = Gb[:, :2]
            # beams finer than the output pixels cannot form fringes in the image: they add their intensity
            kmax = min(0.45 / ctx.win.d, 0.5 / max(ctx.px, 1e-6))
            keep = np.hypot(gp[:, 0], gp[:, 1]) < kmax
            passes = aperture_pass(gp, ctx.lam, ctx.optics)
            un = (~keep) & passes
            fb = background_fraction(ctx)
            has_faults = any(isinstance(d, StackingFault) for d in defects)
            psi = np.zeros(len(tb), np.complex64)
            inc = np.zeros(len(tb), np.float32)
            kb = np.nonzero(keep)[0]
            all_pass = bool(np.all(passes))
            beams = np.nonzero(keep | un)[0] if not all_pass else kb
            pos = {b: k for k, b in enumerate(beams)}
            kk = np.array([pos[b] for b in kb], int)
            uu = np.array([pos[b] for b in np.nonzero(un)[0]], int) if not all_pass else None
            CH = max(4096, int(2e7 // max(1, len(beams))))
            for a in range(0, len(tb), CH):
                sl = slice(a, a + CH)
                W, Ssum = lut.coefficients(tb[sl], tl[sl], beams=beams, with_sum=True)
                X, Y = Xb[sl] - ob[0], Yb[sl] - ob[1]
                ph = np.outer(X, gp[kb, 0]) + np.outer(Y, gp[kb, 1])
                if u is not None:
                    ph = ph - u[sl] @ Gb[kb].T
                ph = (2 * math.pi * np.mod(ph, 1.0)).astype(np.float32)
                terms = W[:, kk] * (np.cos(ph) + 1j * np.sin(ph))
                if has_faults:
                    psi[sl] = self._faults_lut(ctx, terms, Gb[kb], Xs[sl], Ys[sl], tb[sl], defects)
                else:
                    psi[sl] = np.sum(terms, axis=1)
                res = np.sum(np.abs(W[:, kk]) ** 2, axis=1)
                if all_pass:
                    inc[sl] = np.clip(Ssum - res, 0, None)
                elif uu is not None and len(uu):
                    inc[sl] = np.sum(np.abs(W[:, uu]) ** 2, axis=1)
                if fb > 0:
                    inc[sl] += np.clip(1 - Ssum, 0, 1) * fb
            return psi, (inc if np.any(inc > 0) else None)
        # dynamical two-beam set with local tilts (bending), Howie-Whelan near defects
        rs = reflection_set(dom.mat, ctx.kv)
        Gb = rs.beam_frame(Rb)
        trange = float(max(np.abs(thx).max(), np.abs(thy).max())) if len(thx) else 0.0
        idx = rs.active(Gb, tau, tilt_range=trange + 2e-3, t_max=float(tb.max()))
        mu0 = 0.35 * dom.mat.mu_per_nm(ctx.kv, 120.0)
        base = np.exp(1j * ctx.sigma * dom.mat.V0 * tb - 0.5 * mu0 * tb)
        if len(idx) == 0:
            return base.astype(np.complex64), None
        psi = np.zeros(len(tb), np.complex128)
        inc = np.zeros(len(tb))
        gp = Gb[idx, :2]
        kmax = 0.45 / ctx.win.d
        resolved = np.hypot(gp[:, 0], gp[:, 1]) < kmax
        passes = aperture_pass(gp, ctx.lam, ctx.optics)
        X, Y = Xb - ob[0], Yb - ob[1]
        hw = _hw_mask(defects, Xs, Ys, tb, ctx, reach=HW_REACH) if defects else None
        faults = [d for d in defects or [] if isinstance(d, StackingFault)]
        CH = max(2048, int(6e6 // max(1, len(idx))))
        for a in range(0, len(tb), CH):
            sl = slice(a, a + CH)
            s = rs.excitation(Gb, tau, tilt=(thx[sl], thy[sl]))[:, idx]
            phi0, phig = rs.amplitudes(idx, s, tb[sl])
            if jit is not None:
                # intensity average over 8 sub-samples of thickness and tilt inside the pixel; keep the phases of
                # the central sample
                I0 = np.abs(phi0) ** 2
                Ig = np.abs(phig) ** 2
                offs = ((-.75, -.25, .5), (-.25, .75, -.5), (.25, -.75, .25), (.75, .25, -.25), (-.5, -.5, .75),
                        (.5, .5, -.75), (0, .9, .1), (0, -.9, -.1))
                thick_avg = ctx.win.d > 200.0
                if thick_avg:
                    I0, Ig = _thickness_averaged(rs, idx, s, tb[sl])
                for a_, b_, c_ in offs:
                    s2 = rs.excitation(Gb, tau, tilt=(thx[sl] + b_ * jit[1][sl], thy[sl] + c_ * jit[2][sl]))[:, idx]
                    if thick_avg:
                        a0_, ag_ = _thickness_averaged(rs, idx, s2, tb[sl])
                        I0 += a0_
                        Ig += ag_
                        continue
                    p0, pgk = rs.amplitudes(idx, s2, np.clip(tb[sl] + a_ * jit[0][sl], 0, None))
                    I0 += np.abs(p0) ** 2
                    Ig += np.abs(pgk) ** 2
                I0 /= 9
                Ig /= 9
                phi0 = np.sqrt(I0) * np.exp(1j * np.angle(phi0))
                phig = np.sqrt(Ig) * np.exp(1j * np.angle(phig))
            if faults:
                phi0, phig = _fault_two_beam(rs, idx, s, tb[sl], phi0, phig, faults, dom, Xs[sl], Ys[sl], ctx)
            if hw is not None and np.isfinite(hw[sl]).any():
                phi0, phig = _howie_whelan(rs, idx, s, tb[sl], phi0, phig, hw[sl], dom, defects, Xs[sl], Ys[sl], ctx)
            ps = phi0.astype(np.complex128)
            for k in np.nonzero(resolved)[0]:
                ph = gp[k, 0] * X[sl] + gp[k, 1] * Y[sl]
                if u is not None:
                    ph = ph - u[sl] @ Gb[idx[k]]
                ps = ps + phig[:, k] * np.exp(2j * math.pi * ph)
            psi[sl] = ps
            un = (~resolved) & passes
            if un.any():
                inc[sl] = np.sum(np.abs(phig[:, un]) ** 2, axis=1)
        psi = (psi * base).astype(np.complex64)
        inc = (inc * np.exp(-mu0 * tb)).astype(np.float32)
        return psi, (inc if np.any(inc > 0) else None)

    def _faults_lut(self, ctx, terms, Gb, Xs, Ys, tb, defects):
        """Stacking faults (LUT path): the part of a column below the fault is shifted by R, so each diffracted beam
        of a faulted column is the thickness-weighted mixture f + (1 - f) exp(-2πi g·R) (f: fraction above).
        terms: (P, beams) contributions W_b exp(2πi g_b·x); returns ψ (P,)."""
        for f in (d for d in defects if isinstance(d, StackingFault)):
            z, inside = column_fault_depth(f, Xs, Ys)
            t = tb / ctx.path
            m = inside & (z > 0) & (z < t)
            if not m.any():
                continue
            frac = np.clip(z[m] / np.maximum(t[m], 1e-6), 0, 1)[:, None]
            gR = Gb @ (ctx.R_stage @ f.R)
            terms[m] = terms[m] * (frac + (1 - frac) * np.exp(-2j * math.pi * gR)[None, :])
        return np.sum(terms, axis=1)

    def describe(self):
        out = {"type": "crystal", "thickness": self.thickness.describe(), "domains": []}
        for d in self.domains:
            out["domains"].append({"name": d.name, "material": d.mat.summary(), "zone": d.zone,
                                   "orientation_matrix": d.R_c.round(5).tolist(), "euler_bunge_deg": [round(v, 3) for v in fl.euler_from_matrix(d.R_c)],
                                   "dislocation_density_per_um2": d.defects.rho_d if d.defects else 0,
                                   "fault_density_per_um2": d.defects.rho_f if d.defects else 0})
        if self.bending is not None:
            out["bending_rms_mrad"] = self.bending.rms * 1e3
        return out


def _defect_mask(defects, Xs, Ys, tb, ctx, r=1.5):
    """Columns within r nm of a dislocation line, or crossing a stacking fault (ground-truth class 'defect')."""
    m = np.zeros(Xs.shape, bool)
    for d in defects:
        if isinstance(d, Dislocation):
            xi = d.xi
            p2 = np.array([xi[0], xi[1]])
            l2 = float(p2 @ p2)
            dx, dy = Xs - d.p0[0], Ys - d.p0[1]
            if l2 < 1e-9:
                dist = np.hypot(dx, dy)
            else:
                lim = d.length / 2 / math.sqrt(l2)
                tpar = np.clip((dx * p2[0] + dy * p2[1]) / l2, -lim, lim)
                dist = np.hypot(dx - tpar * p2[0], dy - tpar * p2[1])
            m |= dist < r + 0.5 * ctx.win.d
        else:
            z, inside = column_fault_depth(d, Xs, Ys)
            t = tb / ctx.path
            m |= inside & (z > 0) & (z < t)
    return m


def _hw_mask(defects, Xs, Ys, tb, ctx, reach=60.0):
    """Distance (nm) of every column to the nearest projected dislocation line (inf where none is within reach)."""
    dmin = np.full(Xs.shape, np.inf)
    for d in defects:
        if isinstance(d, Dislocation):
            xi = d.xi
            p2 = np.array([xi[0], xi[1]])
            l2 = float(p2 @ p2)
            dx, dy = Xs - d.p0[0], Ys - d.p0[1]
            if l2 < 1e-9:
                dist = np.hypot(dx, dy)
            else:
                lim = d.length / 2 / math.sqrt(l2)
                tpar = np.clip((dx * p2[0] + dy * p2[1]) / l2, -lim, lim)
                dist = np.hypot(dx - tpar * p2[0], dy - tpar * p2[1])
            dmin = np.minimum(dmin, dist)
    dmin[dmin > reach] = np.inf
    return dmin


def _thickness_averaged(rs, idx, s, t):
    """Two-beam intensities averaged over thickness oscillations (for pixels much larger than the fringes):
    <|φ_g|²> = |q|² / (2|γ|²) (kinematic limit for thin crystals), <|φ_0|²> = 1 - Σ <|φ_g|²>."""
    q = np.abs(rs.q[idx])[None, :]
    tt = np.asarray(t)[:, None]
    g2 = s * s + q * q
    Ig = q * q / (2 * g2)
    Ig = np.minimum(Ig, (math.pi * q * tt) ** 2 / 2)              # thin limit
    tot = Ig.sum(axis=1)
    f = np.where(tot > 0.95, 0.95 / np.maximum(tot, 1e-12), 1.0)
    Ig = Ig * f[:, None]
    return 1 - Ig.sum(axis=1), Ig


def two_beam_matrix(s, q, z):
    """Two-beam propagation over depth z: [[m00, m01], [m10, m11]] (each an array), exp(iπ M z) with
    M = [[0, q], [q, 2s]]."""
    g = np.sqrt(s * s + q * q)
    g = np.where(np.abs(g) < 1e-12, 1e-12, g)
    arg = math.pi * g * z
    c, sn = np.cos(arg), np.sin(arg) / g
    e = np.exp(1j * math.pi * s * z)
    off = e * 1j * q * sn
    return e * (c - 1j * s * sn), off, off, e * (c + 1j * s * sn)


def _fault_two_beam(rs, idx, s, t, phi0, phig, faults, dom, Xs, Ys, ctx):
    """Exact two-beam solution for columns crossing a stacking fault at depth z_f: M(t - z_f) diag(1, e^{-iα})
    M(z_f) (1, 0), α = 2π g·R, for every active reflection (stacking-fault fringes)."""
    Gs = rs.G @ dom.R_c.T
    for f in faults:
        z, inside = column_fault_depth(f, Xs, Ys)
        tz = t / ctx.path
        m = inside & (z > 0) & (z < tz)
        if not m.any():
            continue
        zf = z[m] * ctx.path
        tt = t[m]
        p0 = np.ones(m.sum(), complex)
        for k, gi in enumerate(idx):
            alpha = 2 * math.pi * float(Gs[gi] @ f.R)
            if abs(math.remainder(alpha, 2 * math.pi)) < 1e-6:
                continue
            q = rs.q[gi]
            a00, a01, a10, a11 = two_beam_matrix(s[m, k], q, zf)
            u0, ug = a00, a10 * np.exp(-1j * alpha)
            b00, b01, b10, b11 = two_beam_matrix(s[m, k], q, tt - zf)
            f0 = b00 * u0 + b01 * ug
            fg = b10 * u0 + b11 * ug
            old = two_beam_matrix(s[m, k], q, tt)[0]
            old = np.where(np.abs(old) < 1e-9, 1e-9, old)
            p0 = p0 * f0 / old
            pg = phig[m]
            pg[:, k] = fg * np.exp(1j * rs.ph[gi])
            phig[m] = pg
        phi0[m] = phi0[m] * p0
    return phi0, phig


HW_REACH = 200.0


def _howie_whelan(rs, idx, s, t, phi0, phig, hw, dom, defects, Xs, Ys, ctx, nz=24, top=4):
    """Column integration (two-beam per reflection) with s + g·du/dz for the `top` most strongly excited
    reflections in the pixels near dislocations; replaces their two-beam solutions there."""
    dis = [d for d in defects if isinstance(d, Dislocation)]
    if not dis:
        return phi0, phig
    sel = np.nonzero(np.isfinite(hw))[0]
    # blend smoothly into the plain two-beam solution towards the edge of the integrated region
    wb = np.clip((HW_REACH - hw[sel]) / HW_REACH, 0, 1) ** 2
    strength = np.mean(np.abs(phig[sel]) ** 2, axis=0)
    ks = np.argsort(-strength)[:top]
    tt = t[sel]
    zcol = tt / ctx.path
    Gs = rs.G @ dom.R_c.T                                          # specimen-frame g (u is in the specimen frame)
    phi0n = phi0.copy()
    phign = phig.copy()
    for k in ks:
        g = Gs[idx[k]]
        q = rs.q[idx[k]]
        a0 = np.ones(len(sel), complex)
        ag = np.zeros(len(sel), complex)
        dz = tt / nz
        for step in range(nz):
            zc = (step + 0.5) * zcol / nz
            P = np.stack([Xs[sel], Ys[sel], zc], -1)
            beta = dom.defects.du_dz(P, dis) @ g / ctx.path         # g·du/dz along the beam path
            se = s[sel, k] + beta
            gam = np.sqrt(se * se + q * q)
            arg = math.pi * gam * dz
            c, sn = np.cos(arg), np.sin(arg) / gam
            e = np.exp(1j * math.pi * se * dz)
            a0n = e * (c * a0 - 1j * se * sn * a0 + 1j * q * sn * ag)
            agn = e * (1j * q * sn * a0 + c * ag + 1j * se * sn * ag)
            # the two-beam matrix above is written in the frame co-moving with s; keep it consistent
            a0, ag = a0n, agn
        # replace the two-beam factor of this reflection in φ0 and φ_g
        old0 = np.exp(1j * math.pi * s[sel, k] * tt) * (np.cos(math.pi * np.sqrt(s[sel, k] ** 2 + q * q) * tt)
                                                         - 1j * s[sel, k] * np.sin(math.pi * np.sqrt(s[sel, k] ** 2 + q * q) * tt) / np.sqrt(s[sel, k] ** 2 + q * q))
        old0 = np.where(np.abs(old0) < 1e-6, 1e-6, old0)
        phi0n[sel] = phi0n[sel] * ((1 - wb) + wb * a0 / old0)
        phign[sel, k] = (1 - wb) * phig[sel, k] + wb * ag * np.exp(1j * rs.ph[idx[k]])
    return phi0n, phign


# ============================================================================================== polycrystal
class Grains:
    """Power-weighted Voronoi tessellation on jittered cells: grain i has seed position s_i and weight w_i; a point
    belongs to the grain with the smallest |x - s_i|² - w_i.  Every grain carries a phase and an orientation."""

    def __init__(self, seed, size_nm, cv=0.35, phases=(("Au", 1.0),), texture=None, period=None):
        self.seed = seed
        self.c = float(size_nm)
        self.cv = cv
        self.phases = [(material(m), float(f)) for m, f in phases]
        fsum = sum(f for _, f in self.phases)
        self.cum = np.cumsum([f / fsum for _, f in self.phases])
        self.texture = texture                                   # None | {"axis_uvw": [1,1,1], "spread_deg": 5}
        self.period = period
        self.ncell = None if period is None else max(1, int(round(period / self.c)))
        if period is not None:
            self.c = period / self.ncell

    def _wrap(self, i, j):
        if self.ncell:
            return np.mod(i, self.ncell), np.mod(j, self.ncell)
        return i, j

    def seeds(self, i, j):
        ii, jj = self._wrap(i, j)
        sx = (i + 0.02 + 0.96 * fl.hash_uniform(self.seed, 71, ii, jj)) * self.c
        sy = (j + 0.02 + 0.96 * fl.hash_uniform(self.seed, 72, ii, jj)) * self.c
        # power weights: grain size spread; capped so that no grain reaches beyond the 5 × 5 cells searched
        r = self.c * np.clip(np.exp(self.cv * fl.hash_normal(self.seed, 73, ii, jj) * 1.6), 0.3, 1.7)
        w = 0.25 * (r * r - self.c * self.c)
        return sx, sy, w

    def grain_id(self, i, j):
        ii, jj = self._wrap(i, j)
        return (np.asarray(ii, np.int64) * 1_000_003 + np.asarray(jj, np.int64)) & 0x7FFFFFFF

    def assign(self, X, Y):
        """(grain cell i, j, distance to the nearest boundary in nm) for points."""
        ci, cj = np.floor(X / self.c).astype(np.int64), np.floor(Y / self.c).astype(np.int64)
        best = np.full(X.shape, np.inf)
        second = np.full(X.shape, np.inf)
        bi, bj = ci.copy(), cj.copy()
        bsx, bsy = np.zeros(X.shape), np.zeros(X.shape)
        ssx, ssy = np.zeros(X.shape), np.zeros(X.shape)
        for di in (-2, -1, 0, 1, 2):
            for dj in (-2, -1, 0, 1, 2):
                i, j = ci + di, cj + dj
                sx, sy, w = self.seeds(i, j)
                p = (X - sx) ** 2 + (Y - sy) ** 2 - w
                better = p < best
                sec = (~better) & (p < second)
                second = np.where(better, best, np.where(sec, p, second))
                ssx = np.where(better, bsx, np.where(sec, sx, ssx))
                ssy = np.where(better, bsy, np.where(sec, sy, ssy))
                best = np.where(better, p, best)
                bi, bj = np.where(better, i, bi), np.where(better, j, bj)
                bsx, bsy = np.where(better, sx, bsx), np.where(better, sy, bsy)
        sep = np.hypot(ssx - bsx, ssy - bsy) + 1e-9
        dist = (second - best) / (2 * sep)
        return bi, bj, dist

    def phase_index(self, i, j):
        ii, jj = self._wrap(i, j)
        u = fl.hash_uniform(self.seed, 74, ii, jj)
        return np.searchsorted(self.cum, u)

    def orientations(self, i, j):
        """Orientation matrices (G, 3, 3), crystal Cartesian -> specimen, of the grains (i, j) (vectorised)."""
        ii, jj = self._wrap(np.atleast_1d(i), np.atleast_1d(j))
        if self.texture:
            sp = math.radians(self.texture.get("spread_deg", 5.0))
            tx = fl.hash_normal(self.seed, 76, ii, jj) * sp
            ty = fl.hash_normal(self.seed, 77, ii, jj) * sp
            ph = fl.hash_uniform(self.seed, 78, ii, jj) * 2 * math.pi
            # small tilt (rotation about y by tx, about -x by ty) after a rotation phi about z
            cz, sz = np.cos(ph), np.sin(ph)
            Rz = np.zeros((len(ii), 3, 3))
            Rz[:, 0, 0], Rz[:, 0, 1], Rz[:, 1, 0], Rz[:, 1, 1], Rz[:, 2, 2] = cz, -sz, sz, cz, 1
            cy, sy_ = np.cos(tx), np.sin(tx)
            Ry = np.zeros_like(Rz)
            Ry[:, 0, 0], Ry[:, 0, 2], Ry[:, 1, 1], Ry[:, 2, 0], Ry[:, 2, 2] = cy, sy_, 1, -sy_, cy
            cx, sx_ = np.cos(-ty), np.sin(-ty)
            Rx = np.zeros_like(Rz)
            Rx[:, 0, 0], Rx[:, 1, 1], Rx[:, 1, 2], Rx[:, 2, 1], Rx[:, 2, 2] = 1, cx, -sx_, sx_, cx
            pidx = self.phase_index(np.atleast_1d(i), np.atleast_1d(j))
            R0s = []
            for ph_ in range(len(self.phases)):
                mt = self.phases[ph_][0]
                ax = np.asarray(self.texture.get("axis_uvw", [0, 0, 1]), float) @ mt.structure.A
                R0s.append(_align(ax / np.linalg.norm(ax), np.array([0, 0, 1.0])))
            R0 = np.stack(R0s)[pidx]
            return Ry @ Rx @ Rz @ R0
        q = np.stack([fl.hash_normal(self.seed, 75, ii, jj, k) for k in range(4)], -1)
        q /= np.linalg.norm(q, axis=1, keepdims=True)
        w, x, y, z = q.T
        R = np.empty((len(ii), 3, 3))
        R[:, 0, 0], R[:, 0, 1], R[:, 0, 2] = 1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)
        R[:, 1, 0], R[:, 1, 1], R[:, 1, 2] = 2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)
        R[:, 2, 0], R[:, 2, 1], R[:, 2, 2] = 2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)
        return R

    def orientation(self, i, j):
        return self.orientations(np.array([int(i)]), np.array([int(j)]))[0]


class Polycrystal:
    kind = "polycrystal"

    def __init__(self, grains, thickness, bending=None, complexion=None, segregation=None, seed=0):
        self.grains = grains
        self.thickness = thickness
        self.bending = bending
        self.complexion = complexion                         # {"material": amorphous, "width_nm": 1.0}
        if complexion:
            self.cx_mat = material(complexion.get("material", {"amorphous": "SiO2"}))
        self.segregation = segregation                       # {"element": "P", "fraction": 0.3, "width_nm": 0.6, "replaces": "Fe"}
        self.seed = seed

    def render(self, ctx):
        px_s = ctx.win.d * ctx.path
        d_, v_ = ctx.field(self.thickness.parts, self.thickness.edge_scale(), key=("pparts", id(self)))
        t = self.thickness.combine(d_, v_, px_s)
        out = LayerOut()
        n = ctx.win.n
        if not np.any(t > 0.05):
            return out
        Xs, Ys = ctx.spec_mesh
        gi, gj, dist = self.grains.assign(Xs, Ys)
        if self.bending is not None:
            thx = ctx.field(lambda X, Y: self.bending.tilt(X, Y)[0], 400.0, key=("pbx", id(self)))
            thy = ctx.field(lambda X, Y: self.bending.tilt(X, Y)[1], 400.0, key=("pby", id(self)))
        else:
            thx = thy = np.zeros((n, n))
        gid = self.grains.grain_id(gi, gj)
        tb = t * ctx.path
        psi = np.ones((n, n), np.complex64)
        inc = np.zeros((n, n), np.float32)
        Xb, Yb = ctx.win.mesh()
        tau = ctx.optics.get("tau_mrad", (0, 0))
        uniq, inv = np.unique(np.stack([gi.ravel(), gj.ravel()], 1), axis=0, return_inverse=True)
        inv = inv.reshape(-1)
        if len(uniq) > 600:
            return self._render_many(ctx, t, tb, gi, gj, gid, dist, uniq, inv, thx, thy)
        order = np.argsort(inv, kind="stable")
        bounds = np.searchsorted(inv[order], np.arange(len(uniq) + 1))
        grains_in_view = []
        tbr, thxr, thyr, Xbr, Ybr = tb.ravel(), thx.ravel(), thy.ravel(), Xb.ravel(), Yb.ravel()
        psir, incr = psi.reshape(-1), inc.reshape(-1)
        for g, (i, j) in enumerate(uniq):
            pix = order[bounds[g]:bounds[g + 1]]
            pix = pix[tbr[pix] > 0.05]
            if not len(pix):
                continue
            ph = int(self.grains.phase_index(i, j))
            mat = self.grains.phases[ph][0]
            R = self.grains.orientation(i, j)
            Rb = ctx.R_stage @ R
            sx, sy, _ = self.grains.seeds(np.array([i]), np.array([j]))
            ob = ctx.spec_to_beam(sx[0], sy[0], 0.0)
            w, i_ = _grain_wave(mat, ctx, Rb, tbr[pix], thxr[pix], thyr[pix], Xbr[pix] - float(ob[0]), Ybr[pix] - float(ob[1]), tau)
            psir[pix] = w
            if i_ is not None:
                incr[pix] = i_
            grains_in_view.append((int(self.grains.grain_id(i, j)), int(i), int(j), ph, R, len(pix)))
            if getattr(ctx, "want_stem", False):
                mp = {}
                add_scatter(mp, mat, tbr[pix], ctx.kv)
                for key, val in mp.items():
                    out.maps.setdefault(key, np.zeros(n * n, np.float32))[pix] += val
        cls = np.where(t > 0.05, CLS["crystal"], 0).astype(np.uint8)
        if self.complexion:
            wdt = float(self.complexion.get("width_nm", 1.0))
            m = (dist < wdt / 2 + 0.5 * ctx.win.d) & (t > 0.05)
            if m.any():
                frac = np.clip(0.5 + (wdt / 2 - dist[m]) / max(ctx.win.d, 1e-6), 0, 1)
                mu = self.cx_mat.mu_per_nm(ctx.kv, ctx.theta_cut)
                tbm = tb[m]
                amo = np.exp(1j * ctx.sigma * self.cx_mat.V0 * tbm - 0.5 * mu * tbm)
                if ctx.lod == LOD_ATOMIC:
                    tile = amorphous_tile_for(self.cx_mat, ctx, 10.0, self.seed, tag=7)
                    dV = tile.sample(Xs[m], Ys[m])
                    amo = amo * np.exp(1j * ctx.sigma * np.sqrt(np.clip(tbm / 10.0, 0, None)) * dV)
                psi[m] = psi[m] * (1 - frac) + amo * frac
                inc[m] *= (1 - frac)
                mb = np.zeros_like(m)
                mb[m] = frac > 0.5
                cls[mb] = CLS["boundary"]
        if self.segregation:
            seg = self.segregation
            wdt = float(seg.get("width_nm", 0.6))
            m = (dist < wdt + ctx.win.d) & (t > 0.05)
            if m.any():
                dV = seg.get("delta_V0", 6.0) * float(seg.get("fraction", 0.3))
                prof = np.exp(-(dist[m] / max(wdt, 1e-3)) ** 2)
                psi[m] *= np.exp(1j * ctx.sigma * dV * prof * tb[m]).astype(np.complex64)
                mb = np.zeros_like(m)
                mb[m] = prof > 0.5
                cls[mb & (cls == CLS["crystal"])] = CLS["boundary"]
        out.psi = psi
        out.inc = inc if np.any(inc > 0) else None
        out.cls = cls
        out.inst = np.where(t > 0.05, gid, 0).astype(np.int32)
        out.thick = t.astype(np.float32)
        out.objects = [("grain", g) for g in grains_in_view]
        for key in ("_tau", "_tauth0", "_vproj"):
            if key in out.maps:
                out.maps[key] = out.maps[key].reshape(n, n)
        if self.segregation and "_tau" in out.maps:
            # segregated solute: heavier atoms at the boundary raise the HAADF signal
            seg = self.segregation
            prof = np.exp(-(dist / max(float(seg.get("width_nm", 0.6)), 1e-3)) ** 2) * (t > 0.05)
            boost = 1 + float(seg.get("fraction", 0.3)) * float(seg.get("z_ratio", 0.6)) * prof
            out.maps["_tau"] = out.maps["_tau"] * boost
            out.maps["_tauth0"] = out.maps["_tauth0"] * boost
        out.maps["boundary_distance_nm"] = dist.astype(np.float32)
        return out

    def _render_many(self, ctx, t, tb, gi, gj, gid, dist, uniq, inv, thx, thy, n_refl=48):
        """Many grains in view (pixels comparable to or larger than the grains): vectorised over grains, with the
        strongest reflections only, thickness-averaged intensities and no lattice fringes."""
        n = ctx.win.n
        out = LayerOut()
        tau = np.array(ctx.optics.get("tau_mrad", (0, 0)), float)
        R = self.grains.orientations(uniq[:, 0], uniq[:, 1])                  # (G, 3, 3)
        ph = self.grains.phase_index(uniq[:, 0], uniq[:, 1])
        tbr, thxr, thyr = tb.ravel(), thx.ravel(), thy.ravel()
        I0 = np.ones(n * n)
        Iinc = np.zeros(n * n)
        V0 = np.zeros(n * n)
        pix_phase = ph[inv]
        for k, (mat, _) in enumerate(self.grains.phases):
            pm = np.nonzero((pix_phase == k) & (tbr > 0.05))[0]
            if not len(pm):
                continue
            rs = reflection_set(mat, ctx.kv)
            G = rs.G[:n_refl]
            q = np.abs(rs.q[:n_refl])
            gl = rs.g[:n_refl]
            Gb = np.einsum("ij,gjk,rk->gri", ctx.R_stage, R, G)                  # (G, r, 3) beam frame
            passes = np.sum((tau[None, None, :] + Gb[:, :, :2] * ctx.lam * 1e3 - np.array(ctx.optics.get("obj_off_mrad", [0, 0]))) ** 2, -1) \
                <= ctx.optics.get("obj_r_mrad", 10.0) ** 2 if ctx.optics.get("obj_in") else np.ones(Gb.shape[:2], bool)
            CH = max(1024, int(4e6 // n_refl))
            for a in range(0, len(pm), CH):
                p = pm[a:a + CH]
                g = inv[p]
                gb = Gb[g]                                                         # (P, r, 3)
                s = -(gb[:, :, 2] + tau[0] * 1e-3 * gb[:, :, 0] + tau[1] * 1e-3 * gb[:, :, 1]) - 0.5 * ctx.lam * gl[None, :] ** 2
                s = s + thxr[p, None] * gb[:, :, 0] + thyr[p, None] * gb[:, :, 1]
                tt = tbr[p][:, None]
                g2 = s * s + q[None, :] ** 2
                if ctx.win.d > 20.0:
                    Ig = np.minimum(q[None, :] ** 2 / (2 * g2), (math.pi * q[None, :] * tt) ** 2 / 2)
                else:
                    Ig = q[None, :] ** 2 / g2 * np.sin(math.pi * np.sqrt(g2) * tt) ** 2
                tot = Ig.sum(1)
                f = np.where(tot > 0.95, 0.95 / np.maximum(tot, 1e-12), 1.0)
                Ig *= f[:, None]
                I0[p] = 1 - Ig.sum(1)
                Iinc[p] = np.sum(Ig * passes[g], axis=1)
            mu0 = 0.35 * mat.mu_per_nm(ctx.kv, 120.0)
            I0[pm] *= np.exp(-mu0 * tbr[pm])
            Iinc[pm] *= np.exp(-mu0 * tbr[pm])
            V0[pm] = mat.V0
            if getattr(ctx, "want_stem", False):
                mp = {}
                add_scatter(mp, mat, tbr[pm], ctx.kv)
                for key, val in mp.items():
                    out.maps.setdefault(key, np.zeros(n * n, np.float32))[pm] += val
        psi = (np.sqrt(np.clip(I0, 0, None)) * np.exp(1j * ctx.sigma * V0 * tbr)).reshape(n, n).astype(np.complex64)
        out.psi = psi
        out.inc = Iinc.reshape(n, n).astype(np.float32) if np.any(Iinc > 0) else None
        out.cls = np.where(t > 0.05, CLS["crystal"], 0).astype(np.uint8)
        out.inst = np.where(t > 0.05, gid, 0).astype(np.int32)
        out.thick = t.astype(np.float32)
        for key in ("_tau", "_tauth0", "_vproj"):
            if key in out.maps:
                out.maps[key] = out.maps[key].reshape(n, n)
        out.maps["boundary_distance_nm"] = dist.astype(np.float32)
        return out

    def grains_in(self, x0, y0, x1, y1, n=256):
        """Ground truth of the grains in a rectangle: id, phase, orientation, area fraction, equivalent diameter
        (from an n × n sampling of the rectangle)."""
        xs = np.linspace(x0, x1, n)
        ys = np.linspace(y0, y1, n)
        X, Y = np.meshgrid(xs, ys)
        gi, gj, _ = self.grains.assign(X, Y)
        ids = self.grains.grain_id(gi, gj)
        u, cnt = np.unique(ids, return_counts=True)
        px = (x1 - x0) / (n - 1) * (y1 - y0) / (n - 1)
        out = []
        for gid, c in zip(u, cnt):
            m = ids == gid
            i, j = int(gi[m][0]), int(gj[m][0])
            ph = int(self.grains.phase_index(i, j))
            R = self.grains.orientation(i, j)
            touches = bool(m[0].any() or m[-1].any() or m[:, 0].any() or m[:, -1].any())
            out.append({"id": int(gid), "phase": self.grains.phases[ph][0].name, "area_nm2": round(float(c * px), 1),
                        "equivalent_diameter_nm": round(float(2 * math.sqrt(c * px / math.pi)), 2), "cut_by_border": touches,
                        "centroid_nm": [round(float(X[m].mean()), 1), round(float(Y[m].mean()), 1)],
                        "euler_bunge_deg": [round(v, 2) for v in fl.euler_from_matrix(R)], "orientation_matrix": R.round(5).tolist()})
        return out

    def describe(self):
        d = {"type": "polycrystal", "grain_size_nm": self.grains.c, "size_cv": self.grains.cv,
             "phases": [{"material": m.name, "fraction": f} for m, f in self.grains.phases], "thickness": self.thickness.describe(),
             "texture": self.grains.texture, "periodic_tile_nm": self.grains.period}
        if self.complexion:
            d["complexion"] = {"material": self.cx_mat.name, "width_nm": self.complexion.get("width_nm", 1.0)}
        if self.segregation:
            d["segregation"] = self.segregation
        return d


def _grain_wave(mat, ctx, Rb, tb, thx, thy, X, Y, tau):
    rs = reflection_set(mat, ctx.kv)
    Gb = rs.beam_frame(Rb)
    idx = rs.active(Gb, tau, tilt_range=float(max(np.abs(thx).max(), np.abs(thy).max())) + 1e-3, t_max=float(tb.max()))
    mu0 = 0.35 * mat.mu_per_nm(ctx.kv, 120.0)
    base = np.exp(1j * ctx.sigma * mat.V0 * tb - 0.5 * mu0 * tb)
    if len(idx) == 0:
        return base.astype(np.complex64), None
    gp = Gb[idx, :2]
    kmax = min(0.45 / ctx.win.d, 0.5 / max(ctx.px, 1e-6))
    resolved = np.hypot(gp[:, 0], gp[:, 1]) < kmax
    passes = aperture_pass(gp, ctx.lam, ctx.optics)
    un = (~resolved) & passes
    psi = np.empty(len(tb), np.complex64)
    inc = np.zeros(len(tb), np.float32) if un.any() else None
    CH = max(2048, int(8e6 // len(idx)))
    for a in range(0, len(tb), CH):
        sl = slice(a, a + CH)
        s = rs.excitation(Gb, tau, tilt=(thx[sl], thy[sl]))[:, idx]
        phi0, phig = rs.amplitudes(idx, s, tb[sl])
        ps = phi0.astype(np.complex64)
        for k in np.nonzero(resolved)[0]:
            ps += (phig[:, k] * np.exp(2j * math.pi * (gp[k, 0] * X[sl] + gp[k, 1] * Y[sl]))).astype(np.complex64)
        psi[sl] = ps * base[sl]
        if inc is not None:
            inc[sl] = np.sum(np.abs(phig[:, un]) ** 2, axis=1) * np.exp(-mu0 * tb[sl])
    return psi, inc
