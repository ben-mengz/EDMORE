"""
Crystal defects of single-crystal specimens, generated procedurally (per 2 µm cell, from the seed) so that a density
can be given for the whole 3 mm specimen without storing millions of objects:

Dislocation     straight line through the foil (entrance to exit surface) with Burgers vector b (a short lattice
                vector), glide plane and line direction from the crystal's slip systems; isotropic elastic
                displacement field (Hirth & Lothe) of edge and screw components, core radius ~b
StackingFault   planar fault on a close-packed plane, bounded (disc of radius r), fault vector R = t/3 of the shortest
                in-plane lattice vector t (a/6<112> Shockley fault in fcc)

The displacement field u(r) enters the atomistic images through the phase -2πi g·u of every beam and the
diffraction contrast through Howie-Whelan integration of the excitation error s + g·du/dz along each column.
"""

import itertools
import math

import numpy as np

from . import fields as fl

UM = 1000.0


class Dislocation:
    __slots__ = ("id", "p0", "xi", "b", "n", "kind", "length")

    def __init__(self, id, p0, xi, b, n, kind, length):
        self.id, self.p0, self.xi, self.b, self.n, self.kind, self.length = id, p0, xi, b, n, kind, length

    def describe(self, R_c=None):
        bx = self.b
        return {"id": int(self.id), "type": "dislocation", "character": self.kind, "x_nm": float(self.p0[0]),
                "y_nm": float(self.p0[1]), "z_nm": float(self.p0[2]), "line": self.xi.round(4).tolist(),
                "burgers_nm": bx.round(5).tolist(), "|b|_nm": round(float(np.linalg.norm(bx)), 5),
                "plane_normal": self.n.round(4).tolist(), "projected_length_nm": round(float(self.length), 1)}


class StackingFault:
    __slots__ = ("id", "p0", "n", "R", "radius")

    def __init__(self, id, p0, n, R, radius):
        self.id, self.p0, self.n, self.R, self.radius = id, p0, n, R, radius

    def describe(self):
        return {"id": int(self.id), "type": "stacking fault", "x_nm": float(self.p0[0]), "y_nm": float(self.p0[1]),
                "z_nm": float(self.p0[2]), "plane_normal": self.n.round(4).tolist(), "fault_vector_nm": self.R.round(5).tolist(),
                "radius_nm": round(float(self.radius), 1)}


def _allowed_planes(st):
    """(|g| in 1/nm, unit normal) of lattice planes with non-zero structure factor, densest (smallest |g|) first."""
    B = st.B * 10.0
    hs = [h for h in itertools.product(range(-3, 4), repeat=3) if h != (0, 0, 0)]
    F = np.abs(st.structure_factor(np.array(hs, float)))
    fmax = F.max()
    planes = []
    for h, f in zip(hs, F):
        if f < 1e-3 * fmax:
            continue
        g = np.array(h, float) @ B
        planes.append((float(np.linalg.norm(g)), g / np.linalg.norm(g)))
    planes.sort(key=lambda p: p[0])
    return planes


def slip_systems(mat, max_n=1):
    """Candidate Burgers vectors (shortest lattice vectors, crystal Cartesian nm) and glide-plane normals."""
    A = mat.structure.A / 10.0
    vecs = []
    for n in itertools.product(range(-max_n, max_n + 1), repeat=3):
        if n == (0, 0, 0):
            continue
        vecs.append(np.array(n, float) @ A)
    # include centred translations (fcc, bcc, ...) found among the atom positions of the same species
    st = mat.structure
    fr = mat.site_frac
    for i in range(len(fr)):
        for j in range(len(fr)):
            if i == j or mat.sites[i][1] != mat.sites[j][1]:
                continue
            d = fr[j] - fr[i]
            # a pure translation if it maps every site onto a site of the same kind
            ok = True
            for k in range(len(fr)):
                p = (fr[k] + d) % 1.0
                if not any(np.max(np.abs(((p - fr[m]) + 0.5) % 1.0 - 0.5)) < 1e-3 and mat.sites[m][1] == mat.sites[k][1] for m in range(len(fr))):
                    ok = False
                    break
            if ok:
                for s in itertools.product((-1, 0, 1), repeat=3):
                    vecs.append((((d + 0.5) % 1.0 - 0.5) + np.array(s)) @ A)
    vecs = [v for v in vecs if np.linalg.norm(v) > 1e-6]
    L = np.array([np.linalg.norm(v) for v in vecs])
    bmin = L.min()
    bs = [v for v, l in zip(vecs, L) if l < bmin * 1.05]
    uniq = []
    for v in bs:
        if not any(np.allclose(v, u, atol=1e-6) or np.allclose(v, -u, atol=1e-6) for u in uniq):
            uniq.append(v)
    # glide planes: normals of the densest planes containing b (low-index reciprocal vectors ⟂ b)
    B = st.B * 10.0
    planes = []
    planes = _allowed_planes(st)
    systems = []
    for b in uniq:
        bn = b / np.linalg.norm(b)
        cands = [p for p in planes if abs(p[1] @ bn) < 1e-6]
        if not cands:
            continue
        gmin = cands[0][0]
        for gl, nrm in cands:
            if gl <= gmin * 1.01 and not any(np.allclose(nrm, s[1], atol=1e-6) or np.allclose(nrm, -s[1], atol=1e-6) for s in systems if np.allclose(s[0], b)):
                systems.append((b, nrm))
    return systems


def fault_systems(mat):
    """Close-packed planes (largest d) and fault vectors t/3 of the shortest in-plane lattice vector."""
    st = mat.structure
    B = st.B * 10.0
    planes = []
    planes = _allowed_planes(st)
    gmin = planes[0][0]
    out = []
    systems = slip_systems(mat)
    for gl, n in planes:
        if gl > gmin * 1.01:
            break
        if any(np.allclose(n, -m) for _, m in out):
            continue
        # shortest lattice vectors in the plane -> partial-like fault vector
        inplane = [b for b, nn in systems if abs(b @ n) < 1e-6]
        if inplane:
            b = inplane[0]
            t = np.cross(n, b)
            t = t / np.linalg.norm(t) * np.linalg.norm(b) / math.sqrt(3)       # a/6<112> for fcc: |b|/√3
            out.append((t, n))
    return out


class DefectField:
    """Dislocations and stacking faults of one crystal domain (orientation R_c: crystal -> specimen frame)."""

    def __init__(self, mat, R_c, seed=0, dislocation_density_per_um2=0.0, fault_density_per_um2=0.0,
                 fault_radius_nm=(50.0, 300.0), thickness=None, t_ref_nm=100.0, nu=0.3, cell_um=2.0, domain=0,
                 character=("edge", "screw", "mixed")):
        self.mat, self.R_c, self.seed = mat, np.asarray(R_c, float), seed
        self.rho_d = float(dislocation_density_per_um2)
        self.rho_f = float(fault_density_per_um2)
        self.fr = fault_radius_nm
        self.thickness = thickness
        self.t_ref = t_ref_nm
        self.nu = nu
        self.cell = cell_um * UM
        self.domain = domain
        self.character = character
        self._cache = {}
        self.slip = [(self.R_c @ b, self.R_c @ n) for b, n in slip_systems(mat)] if self.rho_d > 0 else []
        self.faults = [(self.R_c @ t, self.R_c @ n) for t, n in fault_systems(mat)] if self.rho_f > 0 else []

    def _cell_defects(self, i, j):
        key = (i, j)
        if key in self._cache:
            return self._cache[key]
        rng = fl.rng_for(self.seed, 9001, self.domain, i, j)
        A = (self.cell / UM) ** 2
        out = []
        nd = rng.poisson(self.rho_d * A) if self.slip else 0
        for k in range(nd):
            x, y = (i + rng.random()) * self.cell, (j + rng.random()) * self.cell
            t = float(self.thickness(np.array([x]), np.array([y]))[0]) if self.thickness else self.t_ref
            b, n = self.slip[rng.integers(len(self.slip))]
            if rng.random() < 0.5:
                b = -b
            ch = self.character[rng.integers(len(self.character))]
            bn = b / np.linalg.norm(b)
            m = np.cross(n, bn)
            ang = {"screw": 0.0, "edge": math.pi / 2, "mixed": math.pi / 3}.get(ch, rng.uniform(0, math.pi))
            xi = math.cos(ang) * bn + math.sin(ang) * m
            if xi[2] < 0:
                xi = -xi
            if xi[2] < 0.15:                                           # nearly parallel to the foil: tilt it a little
                xi = xi + np.array([0, 0, 0.15 - xi[2]])
                xi /= np.linalg.norm(xi)
            L = max(t, 1.0) * math.hypot(xi[0], xi[1]) / xi[2]
            out.append(Dislocation(int(fl.hash_u64(self.seed, self.domain, i, j, k) & np.uint64(0x7FFFFFFF)), np.array([x, y, max(t, 1.0) / 2]), xi, b, n, ch, L))
        nf = rng.poisson(self.rho_f * A) if self.faults else 0
        for k in range(nf):
            x, y = (i + rng.random()) * self.cell, (j + rng.random()) * self.cell
            t = float(self.thickness(np.array([x]), np.array([y]))[0]) if self.thickness else self.t_ref
            R, n = self.faults[rng.integers(len(self.faults))]
            out.append(StackingFault(int(fl.hash_u64(self.seed, self.domain, i, j, 1000 + k) & np.uint64(0x7FFFFFFF)), np.array([x, y, max(t, 1.0) / 2]), n,
                                     R * (1 if rng.random() < 0.5 else -1), rng.uniform(*self.fr)))
        if len(self._cache) > 4000:
            self._cache.clear()
        self._cache[key] = out
        return out

    def near(self, x0, y0, x1, y1, margin=300.0):
        """Defects whose projection comes within `margin` nm of the rectangle."""
        out = []
        c = self.cell
        for i in range(int(math.floor((x0 - margin - 3 * UM) / c)), int(math.floor((x1 + margin + 3 * UM) / c)) + 1):
            for j in range(int(math.floor((y0 - margin - 3 * UM) / c)), int(math.floor((y1 + margin + 3 * UM) / c)) + 1):
                for d in self._cell_defects(i, j):
                    if isinstance(d, Dislocation):
                        ext = d.length / 2 + margin
                    else:
                        ext = d.radius + margin
                    if x0 - ext <= d.p0[0] <= x1 + ext and y0 - ext <= d.p0[1] <= y1 + ext:
                        out.append(d)
        return out

    # ------------------------------------------------------------------ elastic fields
    def displacement(self, P, defects, r_cut=None):
        """Displacement u (N, 3) nm at points P (N, 3) specimen frame."""
        P = np.asarray(P, float)
        u = np.zeros_like(P)
        for d in defects:
            if isinstance(d, Dislocation):
                u += _disloc_u(P, d, self.nu, r_cut)
            else:
                u += _fault_u(P, d)
        return u

    def du_dz(self, P, defects, h=0.5):
        Pp, Pm = P.copy(), P.copy()
        Pp[:, 2] += h
        Pm[:, 2] -= h
        return (self.displacement(Pp, defects) - self.displacement(Pm, defects)) / (2 * h)

    def lattice_rotation(self, P, defects, h=0.5):
        """Rotation vector ω = ½ ∇×u (rad) at the points (for orientation maps)."""
        grads = []
        for k in range(3):
            Pp, Pm = P.copy(), P.copy()
            Pp[:, k] += h
            Pm[:, k] -= h
            grads.append((self.displacement(Pp, defects) - self.displacement(Pm, defects)) / (2 * h))
        G = np.stack(grads, -1)                                       # G[n, i, k] = ∂u_i/∂x_k
        return 0.5 * np.stack([G[:, 2, 1] - G[:, 1, 2], G[:, 0, 2] - G[:, 2, 0], G[:, 1, 0] - G[:, 0, 1]], -1)


def _disloc_u(P, d, nu, r_cut=None):
    xi = d.xi
    b = d.b
    bs = float(b @ xi)
    be_v = b - bs * xi
    be = float(np.linalg.norm(be_v))
    e1 = be_v / be if be > 1e-9 else np.cross(xi, [1.0, 0, 0] if abs(xi[0]) < 0.9 else [0, 1.0, 0])
    e1 = e1 / np.linalg.norm(e1)
    e2 = np.cross(xi, e1)
    r = P - d.p0
    x1, x2 = r @ e1, r @ e2
    rc2 = (0.5 * np.linalg.norm(b)) ** 2
    rho2 = x1 * x1 + x2 * x2 + rc2
    th = np.arctan2(x2, x1)
    u = np.zeros_like(P)
    if abs(bs) > 1e-9:
        u += (bs / (2 * math.pi) * th)[:, None] * xi
    if be > 1e-9:
        ux = be / (2 * math.pi) * (th + x1 * x2 / (2 * (1 - nu) * rho2))
        uy = -be / (2 * math.pi) * ((1 - 2 * nu) / (4 * (1 - nu)) * np.log(rho2 / (np.linalg.norm(b) ** 2 * 1e4))
                                     + (x1 * x1 - x2 * x2) / (4 * (1 - nu) * rho2))
        u += ux[:, None] * e1 + uy[:, None] * e2
    # the segment ends at the foil surfaces: fade out far beyond the projected ends
    along = r @ xi
    half = d.length / 2 / max(1e-6, math.hypot(xi[0], xi[1])) if d.length > 0 else 1e9
    w = 1.0 / (1.0 + np.exp((np.abs(along) - (half + 20.0)) / 10.0))
    return u * w[:, None]


def _fault_u(P, f):
    r = P - f.p0
    side = (r @ f.n) < 0                                          # below the fault plane
    inplane = r - np.outer(r @ f.n, f.n)
    inside = np.linalg.norm(inplane, axis=1) < f.radius
    m = (side & inside).astype(float)
    return m[:, None] * f.R[None, :]


def column_fault_depth(f, X, Y):
    """Depth z (nm) where the column (x, y) crosses the fault plane, and whether it does inside the fault disc."""
    n = f.n
    if abs(n[2]) < 1e-6:
        return np.full(np.shape(X), np.nan), np.zeros(np.shape(X), bool)
    z = f.p0[2] - (n[0] * (X - f.p0[0]) + n[1] * (Y - f.p0[1])) / n[2]
    P = np.stack([X - f.p0[0], Y - f.p0[1], z - f.p0[2]], -1)
    inplane = P - (P @ n)[..., None] * n
    inside = np.linalg.norm(inplane, axis=-1) < f.radius
    return z, inside
