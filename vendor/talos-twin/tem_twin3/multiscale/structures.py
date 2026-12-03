"""
Atom builders for multiscale specimens: crystals filled into arbitrary regions (with orientation, mixed occupancy and
displacement fields), periodic amorphous tiles, carbon nanotubes, and convex particle shapes (cube, octahedron,
sphere, rods/needles, platelets/prisms, tubes, core-shell).

Positions are in nm.  An `Atoms` record holds positions (N, 3), element symbols (N,) and Debye-Waller B (Å², N).
"""

import math

import numpy as np

from . import fields as fl

try:
    from scipy.spatial import cKDTree
except Exception:                                    # pragma: no cover
    cKDTree = None


class Atoms:
    __slots__ = ("pos", "el", "B", "tag")

    def __init__(self, pos=None, el=None, B=None, tag=None):
        self.pos = np.zeros((0, 3)) if pos is None else np.asarray(pos, float)
        self.el = np.zeros(0, dtype=object) if el is None else np.asarray(el, dtype=object)
        self.B = np.full(len(self.pos), 0.5) if B is None else np.asarray(B, float)
        self.tag = np.zeros(len(self.pos), np.int32) if tag is None else np.asarray(tag, np.int32)

    def __len__(self):
        return len(self.pos)

    def select(self, m):
        return Atoms(self.pos[m], self.el[m], self.B[m], self.tag[m])

    @staticmethod
    def concat(parts):
        parts = [p for p in parts if p is not None and len(p)]
        if not parts:
            return Atoms()
        return Atoms(np.concatenate([p.pos for p in parts]), np.concatenate([p.el for p in parts]),
                     np.concatenate([p.B for p in parts]), np.concatenate([p.tag for p in parts]))

    def transformed(self, R, t=(0, 0, 0)):
        return Atoms(self.pos @ np.asarray(R).T + np.asarray(t), self.el, self.B, self.tag)

    def to_ase(self):
        from ase import Atoms as AseAtoms
        lo = self.pos.min(0) if len(self) else np.zeros(3)
        return AseAtoms(symbols=list(self.el), positions=(self.pos - lo) * 10.0)


# ---------------------------------------------------------------------------------------------- crystals
def fill_crystal(mat, R, origin, lo, hi, seed=0, domain=0, inside=None, max_atoms=30_000_000, displacement=None):
    """Atoms of crystal material `mat` with orientation R (crystal Cartesian -> specimen frame) and a lattice point at
    `origin` (specimen frame, nm), inside the axis-aligned box lo..hi (nm).

    inside(pos) -> bool mask: further restriction (shape, grain, thickness).  displacement(pos) -> (N, 3) nm: elastic
    displacement field added to the ideal positions (dislocations, ...).  Mixed occupancies are resolved per atom from
    a hash of (seed, domain, lattice cell, site), so the same atom gets the same species every time."""
    A = mat.structure.A / 10.0                                   # rows: lattice vectors (nm)
    R = np.asarray(R, float)
    origin = np.asarray(origin, float)
    lo, hi = np.asarray(lo, float), np.asarray(hi, float)
    corners = np.array([[x, y, z] for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])])
    Ainv = np.linalg.inv(A)
    f = ((corners - origin) @ R) @ Ainv                         # fractional coordinates of the box corners
    nlo = np.floor(f.min(0)).astype(int) - 1
    nhi = np.ceil(f.max(0)).astype(int) + 1
    ncell = int(np.prod(nhi - nlo + 1))
    nsite = len(mat.sites)
    if ncell * nsite > 4 * max_atoms:
        raise MemoryError("crystal region too large: %d cells" % ncell)
    out = []
    RA = A @ R.T                                                  # lattice vectors in the specimen frame (rows)
    rng0 = range(nlo[0], nhi[0] + 1)
    total = 0
    for i in rng0:                                                # one lattice plane at a time (memory)
        jj, kk = np.meshgrid(np.arange(nlo[1], nhi[1] + 1), np.arange(nlo[2], nhi[2] + 1), indexing="ij")
        jj, kk = jj.ravel(), kk.ravel()
        base = origin + i * RA[0] + jj[:, None] * RA[1] + kk[:, None] * RA[2]
        for s in range(nsite):
            p = base + mat.site_frac[s] @ RA
            m = np.all((p >= lo) & (p < hi), axis=1)
            if not m.any():
                continue
            p = p[m]
            j_, k_ = jj[m], kk[m]
            if inside is not None:
                mm = inside(p)
                p, j_, k_ = p[mm], j_[mm], k_[mm]
                if not len(p):
                    continue
            if mat.disordered:
                u = fl.hash_uniform(seed, domain, i, j_, k_, s)
                el = mat.species_for(np.full(len(p), s), u)
                keep = el != None                                  # noqa: E711 (object array)
                p, el = p[keep], el[keep]
            else:
                el = np.full(len(p), mat.sites[s][1][0][0], dtype=object)
            out.append(Atoms(p, el, np.full(len(p), mat.site_B[s])))
            total += len(p)
            if total > max_atoms:
                raise MemoryError("more than %d atoms" % max_atoms)
    at = Atoms.concat(out)
    if displacement is not None and len(at):
        at.pos = at.pos + displacement(at.pos)
    return at


# ---------------------------------------------------------------------------------------------- amorphous
def amorphous_tile(mat, L, T, seed=0, relax=8, crystallites=None, period_z=False):
    """Periodic (in x, y) amorphous slab L × L × T nm: random positions with the material's density and
    composition, relaxed by a soft repulsion so that no two atoms come closer than ~0.85 of the sum of their
    radii (a liquid-like structure with a realistic first coordination shell).

    crystallites: optional dict {"material": Material, "fraction": volume fraction, "d_nm": (min, max)}: small,
    randomly oriented crystalline regions ("nearly crystalline" clusters) embedded in the amorphous matrix."""
    from .materials import RADIUS
    rng = fl.rng_for(seed, fl.str_key(mat.name), int(L * 1000), int(T * 1000))
    N = int(round(mat.n_total * L * L * T))
    els = list(mat.n_per_nm3)
    p = np.array([mat.n_per_nm3[e] for e in els], float)
    p /= p.sum()
    idx = rng.choice(len(els), size=N, p=p)
    el = np.array(els, dtype=object)[idx]
    rad = np.array([RADIUS.get(e, 1.3) for e in els])[idx] / 10.0                # nm
    pos = rng.random((N, 3)) * np.array([L, L, T])
    box = np.array([L, L, T if period_z else T * 4 + 10.0])
    if cKDTree is not None and relax:
        for it in range(int(relax)):
            tree = cKDTree(np.mod(pos, box), boxsize=box)
            rmax = 2 * rad.max() * 0.85
            pairs = tree.query_pairs(rmax, output_type="ndarray")
            if not len(pairs):
                break
            d = pos[pairs[:, 1]] - pos[pairs[:, 0]]
            d[:, :2] -= L * np.round(d[:, :2] / L)
            if period_z:
                d[:, 2] -= T * np.round(d[:, 2] / T)
            r = np.linalg.norm(d, axis=1) + 1e-9
            r0 = 0.85 * (rad[pairs[:, 0]] + rad[pairs[:, 1]])
            ov = r0 - r
            m = ov > 0
            if not m.any():
                break
            push = (0.5 * ov[m] / r[m])[:, None] * d[m]
            np.subtract.at(pos, pairs[m, 0], push)
            np.add.at(pos, pairs[m, 1], push)
            pos[:, :2] %= L
            pos[:, 2] = np.clip(pos[:, 2], 0, T) if not period_z else pos[:, 2] % T
    at = Atoms(pos, el, np.full(N, 1.0))
    if crystallites and crystallites.get("fraction", 0) > 0:
        at = _embed_crystallites(at, L, T, crystallites, rng, seed)
    return at


def _embed_crystallites(at, L, T, c, rng, seed):
    cm = c["material"]
    dmin, dmax = c.get("d_nm", (1.0, 2.5))
    vol = L * L * T * float(c["fraction"])
    parts, removed = [], np.zeros(len(at), bool)
    k = 0
    while vol > 0 and k < 10000:
        d = rng.uniform(dmin, dmax)
        ctr = np.array([rng.random() * L, rng.random() * L, d / 2 + rng.random() * max(1e-6, T - d)])
        R = fl.random_rotation(rng)
        r2 = (d / 2) ** 2
        lo, hi = ctr - d / 2 - 0.3, ctr + d / 2 + 0.3
        xt = fill_crystal(cm, R, ctr, lo, hi, seed=seed, domain=100000 + k, inside=lambda p: np.sum((p - ctr) ** 2, 1) < r2)
        dd = at.pos - ctr
        dd[:, :2] -= L * np.round(dd[:, :2] / L)
        removed |= np.sum(dd ** 2, 1) < (d / 2 + 0.12) ** 2
        xt.pos[:, :2] %= L
        xt.tag[:] = 1
        parts.append(xt)
        vol -= math.pi / 6 * d ** 3
        k += 1
    return Atoms.concat([at.select(~removed)] + parts)


# ---------------------------------------------------------------------------------------------- nanotubes
def carbon_nanotube(length_nm, d_inner_nm=1.4, walls=1, seed=0, element="C", a_nm=0.246, wall_sep=0.34):
    """Multi-wall nanotube along x (centred at the origin), random chirality per wall.  Graphene sheets (or h-BN
    with element='BN') rolled up: armchair, zigzag and chiral walls."""
    rng = fl.rng_for(seed, 777)
    parts = []
    for w in range(int(walls)):
        D = d_inner_nm + 2 * wall_sep * w
        circ = math.pi * D
        # chiral indices (n, m) with |C| = a sqrt(n² + nm + m²) ≈ circumference
        best = None
        theta_target = rng.uniform(0, math.pi / 6)
        for n in range(1, 200):
            for m in range(0, n + 1):
                c = a_nm * math.sqrt(n * n + n * m + m * m)
                if abs(c - circ) > 0.15:
                    continue
                th = math.atan2(math.sqrt(3) * m, 2 * n + m)
                score = abs(c - circ) + 0.3 * abs(th - theta_target)
                if best is None or score < best[0]:
                    best = (score, n, m)
        _, n, m = best
        a1 = a_nm * np.array([math.sqrt(3) / 2, 0.5])
        a2 = a_nm * np.array([math.sqrt(3) / 2, -0.5])
        Ch = n * a1 + m * a2
        C = np.linalg.norm(Ch)
        eC = Ch / C
        eT = np.array([-eC[1], eC[0]])
        basis = [np.zeros(2), (a1 + a2) / 3]
        R = int(math.ceil((C + length_nm) / a_nm)) + 4
        ii, jj = np.meshgrid(np.arange(-R, R + 1), np.arange(-R, R + 1), indexing="ij")
        pts = []
        species = ("B", "N") if element == "BN" else (element, element)
        for b, sp in zip(basis, species):
            P = ii.ravel()[:, None] * a1 + jj.ravel()[:, None] * a2 + b
            u, v = P @ eC, P @ eT
            m_ = (u >= 0) & (u < C - 1e-6) & (v >= -length_nm / 2) & (v < length_nm / 2)
            phi = 2 * math.pi * u[m_] / C
            r = D / 2
            xyz = np.stack([v[m_], r * np.cos(phi), r * np.sin(phi)], 1)
            pts.append(Atoms(xyz, np.full(len(xyz), sp, dtype=object), np.full(len(xyz), 0.5)))
        parts.extend(pts)
    return Atoms.concat(parts)


# ---------------------------------------------------------------------------------------------- particle shapes
class Body:
    """Convex body: half-spaces n·r <= d (rows of N, entries of d) and an optional quadric r·Q·r <= 1 (sphere,
    ellipsoid, or cylinder with Q singular along the axis).  Coordinates in the particle frame (nm)."""

    def __init__(self, N=None, d=None, Q=None):
        self.N = np.zeros((0, 3)) if N is None else np.asarray(N, float)
        self.d = np.zeros(0) if d is None else np.asarray(d, float)
        self.Q = None if Q is None else np.asarray(Q, float)

    def inside(self, p):
        p = np.asarray(p, float)
        m = np.all(p @ self.N.T <= self.d + 1e-9, axis=1) if len(self.N) else np.ones(len(p), bool)
        if self.Q is not None:
            m &= np.einsum("ij,jk,ik->i", p, self.Q, p) <= 1.0
        return m

    def rotated(self, R):
        R = np.asarray(R, float)
        return Body(self.N @ R.T, self.d, None if self.Q is None else R @ self.Q @ R.T)

    def chord(self, x, y):
        """Interval [z0, z1] of the line (x, y, z) inside the body (z0 > z1 where it misses)."""
        x, y = np.asarray(x, float), np.asarray(y, float)
        z0 = np.full(np.broadcast(x, y).shape, -np.inf)
        z1 = np.full_like(z0, np.inf)
        for n, d in zip(self.N, self.d):
            rhs = d - n[0] * x - n[1] * y
            if abs(n[2]) < 1e-12:
                bad = rhs < 0
                z0 = np.where(bad, np.inf, z0)
                continue
            b = rhs / n[2]
            if n[2] > 0:
                z1 = np.minimum(z1, b)
            else:
                z0 = np.maximum(z0, b)
        if self.Q is not None:
            Q = self.Q
            a = Q[2, 2]
            bq = 2 * (Q[0, 2] * x + Q[1, 2] * y)
            c = Q[0, 0] * x * x + 2 * Q[0, 1] * x * y + Q[1, 1] * y * y - 1
            if abs(a) < 1e-12:                    # cylinder along z: the quadric does not bound z
                z0 = np.where(c > 0, np.inf, z0)
            else:
                disc = bq * bq - 4 * a * c
                ok = disc >= 0
                sq = np.sqrt(np.where(ok, disc, 0))
                q0, q1 = (-bq - sq) / (2 * a), (-bq + sq) / (2 * a)
                z0 = np.where(ok, np.maximum(z0, np.minimum(q0, q1)), np.inf)
                z1 = np.where(ok, np.minimum(z1, np.maximum(q0, q1)), -np.inf)
        return z0, z1

    def thickness(self, x, y):
        z0, z1 = self.chord(x, y)
        return np.clip(z1 - z0, 0, None)

    def radius(self):
        """Bounding radius (nm)."""
        r = 0.0
        if self.Q is not None:
            w = np.linalg.eigvalsh(self.Q)
            w = w[w > 1e-9]
            r = max(r, 1 / math.sqrt(w.min())) if len(w) == 3 else r
        if len(self.N):
            r = max(r, float(np.max(self.d)) * 2.0)
        return r


def _box(a, b, c):
    N = np.array([[1, 0, 0], [-1, 0, 0], [0, 1, 0], [0, -1, 0], [0, 0, 1], [0, 0, -1]], float)
    return Body(N, np.array([a, a, b, b, c, c]) / 2)


def _prism(n_sides, r, h, axis=2, rot=0.0):
    """Regular prism: n_sides side faces at inradius r around `axis`, height h."""
    N, d = [], []
    for k in range(n_sides):
        ang = rot + 2 * math.pi * k / n_sides
        v = np.zeros(3)
        ax = [i for i in range(3) if i != axis]
        v[ax[0]], v[ax[1]] = math.cos(ang), math.sin(ang)
        N.append(v)
        d.append(r)
    v = np.zeros(3)
    v[axis] = 1
    N += [v, -v]
    d += [h / 2, h / 2]
    return Body(np.array(N), np.array(d))


def make_shape(shape, size, rng=None):
    """Bodies of a particle shape in the particle (= crystal-aligned) frame.

    shape / size (nm):
      sphere {d}, ellipsoid {a, b, c}, cube {a}, cuboid {a, b, c}, octahedron {a: vertex-vertex},
      cuboctahedron {a}, truncated_octahedron {a}, rod {d, L} (cylinder along x), needle {d, L} (hexagonal prism
      along x), platelet {d, t} (hexagon, normal z), triangle {d, t} (triangular prism, normal z),
      disc {d, t}, tube {d, d_inner, L} (hollow cylinder along x), core_shell {d, shell}
    Returns [(role, Body, subtract Body or None)]: role "core"/"shell"/"body"."""
    s = dict(size)
    if shape == "sphere":
        r = s["d"] / 2
        return [("body", Body(Q=np.eye(3) / r ** 2), None)]
    if shape == "ellipsoid":
        a, b, c = s["a"] / 2, s["b"] / 2, s["c"] / 2
        return [("body", Body(Q=np.diag([1 / a ** 2, 1 / b ** 2, 1 / c ** 2])), None)]
    if shape == "core_shell":
        r = s["d"] / 2
        rc = max(0.2, r - s["shell"])
        return [("core", Body(Q=np.eye(3) / rc ** 2), None), ("shell", Body(Q=np.eye(3) / r ** 2), Body(Q=np.eye(3) / rc ** 2))]
    if shape == "cube":
        return [("body", _box(s["a"], s["a"], s["a"]), None)]
    if shape == "cuboid":
        return [("body", _box(s["a"], s["b"], s["c"]), None)]
    if shape in ("octahedron", "cuboctahedron", "truncated_octahedron"):
        a = s["a"]
        n8 = np.array([[i, j, k] for i in (-1, 1) for j in (-1, 1) for k in (-1, 1)], float) / math.sqrt(3)
        if shape == "octahedron":
            return [("body", Body(n8, np.full(8, a / 2 / math.sqrt(3))), None)]
        n6 = np.array([[1, 0, 0], [-1, 0, 0], [0, 1, 0], [0, -1, 0], [0, 0, 1], [0, 0, -1]], float)
        if shape == "cuboctahedron":
            return [("body", Body(np.vstack([n6, n8]), np.r_[np.full(6, a / 2), np.full(8, a / math.sqrt(3))]), None)]
        return [("body", Body(np.vstack([n6, n8]), np.r_[np.full(6, a / 2), np.full(8, 0.75 * a / math.sqrt(3))]), None)]
    if shape == "rod":
        r = s["d"] / 2
        b = Body(np.array([[1, 0, 0], [-1, 0, 0]], float), np.array([s["L"] / 2] * 2), Q=np.diag([0, 1 / r ** 2, 1 / r ** 2]))
        return [("body", b, None)]
    if shape == "tube":
        r, ri = s["d"] / 2, s["d_inner"] / 2
        caps = (np.array([[1, 0, 0], [-1, 0, 0]], float), np.array([s["L"] / 2] * 2))
        return [("body", Body(*caps, Q=np.diag([0, 1 / r ** 2, 1 / r ** 2])), Body(*caps, Q=np.diag([0, 1 / ri ** 2, 1 / ri ** 2])))]
    if shape == "needle":
        return [("body", _prism(6, s["d"] / 2, s["L"], axis=0), None)]
    if shape == "platelet":
        return [("body", _prism(6, s["d"] / 2 * math.cos(math.pi / 6), s["t"], axis=2), None)]
    if shape == "triangle":
        return [("body", _prism(3, s["d"] / (2 * math.sqrt(3)), s["t"], axis=2, rot=math.pi / 2), None)]
    if shape == "disc":
        r = s["d"] / 2
        return [("body", Body(np.array([[0, 0, 1], [0, 0, -1]], float), np.array([s["t"] / 2] * 2), Q=np.diag([1 / r ** 2, 1 / r ** 2, 0])), None)]
    raise ValueError("unknown particle shape %r" % shape)


def shape_extent(shape, size):
    """Largest dimension (nm) of a particle."""
    s = dict(size)
    if "L" in s:
        return float(s["L"])
    if shape in ("cube", "cuboid"):
        return float(math.sqrt(3) * max(s.get("a", 0), s.get("b", 0), s.get("c", 0)))
    if shape == "ellipsoid":
        return float(max(s["a"], s["b"], s["c"]))
    return float(s.get("d", s.get("a", 1.0)))


def shape_volume(shape, size):
    """Volume (nm³) by integrating the projected thickness on a fine grid (exact enough, any shape)."""
    key = (shape, tuple(sorted(dict(size).items())))
    if key in _VOL:
        return _VOL[key]
    ext = shape_extent(shape, size) * 0.75 + 0.5
    x = np.linspace(-ext, ext, 241)
    X, Y = np.meshgrid(x, x)
    v = 0.0
    for role, b, sub in make_shape(shape, size):
        t = b.thickness(X, Y) - (sub.thickness(X, Y) if sub is not None else 0)
        if role == "core":
            continue
        v += float(t.sum()) * (x[1] - x[0]) ** 2
    if shape == "core_shell":
        v = math.pi / 6 * size["d"] ** 3
    _VOL[key] = v
    return v


_VOL = {}


def remove_close(at, dmin_nm, prefer=None):
    """Remove one atom of every pair closer than dmin (at grain boundaries where two lattices meet).  The atom with
    the larger `prefer` value (or the later one) is removed."""
    if cKDTree is None or len(at) < 2:
        return at
    tree = cKDTree(at.pos)
    pairs = tree.query_pairs(dmin_nm, output_type="ndarray")
    if not len(pairs):
        return at
    if prefer is None:
        drop = pairs[:, 1]
    else:
        drop = np.where(prefer[pairs[:, 0]] > prefer[pairs[:, 1]], pairs[:, 0], pairs[:, 1])
    keep = np.ones(len(at), bool)
    keep[np.unique(drop)] = False
    return at.select(keep)
