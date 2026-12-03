"""
Deterministic random numbers and smooth random fields for multiscale specimens.

Everything a specimen contains (holes, particles, grains, defects, thickness and bending variations) is derived from
the specimen seed and the world position through counter-based hashing, so that

* nothing has to be stored for the whole 3 mm grid (cells are generated on demand and may be forgotten again), and
* revisiting a position always gives exactly the same specimen, independent of the order of visits, the field of view
  or the magnification.

Smooth fields (thickness, bending height, composition modulation) are uniform cubic B-splines on a lattice of control
values.  Cubic B-splines are C2-continuous: value, gradient and curvature are continuous everywhere.  With
``period`` set, the control lattice wraps around, so the field and its derivatives are also continuous across the
boundaries of a periodic simulation tile.
"""

import math

import numpy as np

_M64 = np.uint64(0xFFFFFFFFFFFFFFFF)


def _mix64(z):
    """SplitMix64 finaliser on uint64 arrays (good avalanche, vectorised)."""
    with np.errstate(over="ignore"):
        z = (z ^ (z >> np.uint64(30))) * np.uint64(0xBF58476D1CE4E5B9)
        z = (z ^ (z >> np.uint64(27))) * np.uint64(0x94D049BB133111EB)
        z = z ^ (z >> np.uint64(31))
    return z


def hash_u64(seed, *keys):
    """64-bit hash of a seed and integer keys (scalars or broadcastable arrays)."""
    with np.errstate(over="ignore"):
        h = _mix64(np.uint64(int(seed) & 0xFFFFFFFFFFFFFFFF) + np.uint64(0x9E3779B97F4A7C15))
        for k in keys:
            if isinstance(k, (int, np.integer)) and not isinstance(k, bool):
                k = np.uint64(int(k) & 0xFFFFFFFFFFFFFFFF)
            k = np.asarray(k)
            if k.dtype.kind == "f":
                k = np.floor(k).astype(np.int64)
            k = k.astype(np.int64).view(np.uint64) if k.dtype != np.uint64 else k
            h = _mix64(h ^ (k + np.uint64(0x9E3779B97F4A7C15) + (h << np.uint64(6)) + (h >> np.uint64(2))))
    return h


def hash_uniform(seed, *keys):
    """Uniform numbers in [0, 1) from hashed integer keys."""
    return (hash_u64(seed, *keys) >> np.uint64(11)).astype(np.float64) * (1.0 / 9007199254740992.0)


def hash_normal(seed, *keys):
    """Standard normal numbers from hashed integer keys (Box-Muller)."""
    u1 = hash_uniform(seed, *keys, 0x5151)
    u2 = hash_uniform(seed, *keys, 0xA3A3)
    return np.sqrt(-2.0 * np.log(np.maximum(u1, 1e-300))) * np.cos(2 * np.pi * u2)


def normal_pair(base, i, j):
    """Two independent standard-normal arrays from a scalar base key and integer arrays i, j (fast path for large
    grids: two SplitMix rounds per element)."""
    with np.errstate(over="ignore"):
        i = np.asarray(i, np.int64).view(np.uint64)
        j = np.asarray(j, np.int64).view(np.uint64)
        z = _mix64(np.uint64(int(base) & 0xFFFFFFFFFFFFFFFF) ^ (i * np.uint64(0x9E3779B97F4A7C15)) ^ (j * np.uint64(0xC2B2AE3D27D4EB4F)))
        z2 = _mix64(z + np.uint64(0x632BE59BD9B4E019))
    m32 = np.uint64(0xFFFFFFFF)
    u1 = ((z & m32).astype(np.float64) + 0.5) * (1.0 / 4294967296.0)
    u2 = ((z >> np.uint64(32)).astype(np.float64) + 0.5) * (1.0 / 4294967296.0)
    r = np.sqrt(-2.0 * np.log(u1))
    a = 2 * np.pi * u2
    del z2
    return r * np.cos(a), r * np.sin(a)


def rng_for(seed, *keys):
    """numpy Generator for one cell / object: identical every time for the same keys."""
    h = int(hash_u64(seed, *[int(k) for k in keys]))
    return np.random.default_rng(np.random.SeedSequence([h & 0xFFFFFFFF, h >> 32]))


def str_key(s):
    """Stable integer key of a string (for tags such as material names)."""
    h = 1469598103934665603
    for c in str(s).encode("utf-8"):
        h = ((h ^ c) * 1099511628211) & 0xFFFFFFFFFFFFFFFF
    return h & 0x7FFFFFFFFFFFFFFF


# ---------------------------------------------------------------------------------------------- cubic B-splines
def _bspline_weights(t):
    """Uniform cubic B-spline basis for fractional coordinate t in [0, 1): weights of nodes i-1 .. i+2 and their
    derivatives (with respect to t)."""
    t2, t3 = t * t, t * t * t
    w = np.stack([(1 - t) ** 3 / 6, (3 * t3 - 6 * t2 + 4) / 6, (-3 * t3 + 3 * t2 + 3 * t + 1) / 6, t3 / 6])
    d = np.stack([-(1 - t) ** 2 / 2, (3 * t2 - 4 * t) / 2, (-3 * t2 + 2 * t + 1) / 2, t2 / 2])
    return w, d


class SplineField:
    """Smooth random field f(x, y) = mean + amplitude · Σ B(x/s - i) B(y/s - j) c_ij, with control values c_ij
    ~ N(0, 1) hashed from (seed, tag, i, j).  Lengths in nm.

    period  None (aperiodic field over the whole specimen) or the tile length L: the control lattice then has
            n = round(L / spacing) nodes per direction and wraps, so f(x + L, y) = f(x, y + L) = f(x, y) with
            continuous value and derivatives across the tile boundary.
    """

    def __init__(self, seed, tag, spacing_nm, amplitude=1.0, mean=0.0, period=None):
        self.seed, self.tag = int(seed), int(tag) if not isinstance(tag, str) else str_key(tag)
        self.period = None if period is None else float(period)
        if self.period:
            n = max(2, int(round(self.period / spacing_nm)))
            self.n = n
            self.s = self.period / n
        else:
            self.n = None
            self.s = float(spacing_nm)
        # the variance of a B-spline sum of unit-variance nodes is Σw² ≈ 0.4794² per axis on average; rescale so that
        # the field has (approximately) the requested standard deviation
        self.amp = float(amplitude) / 0.4794
        self.mean = float(mean)

    def _ctrl(self, i, j):
        if self.n:
            i, j = np.mod(i, self.n), np.mod(j, self.n)
        return hash_normal(self.seed, self.tag, i, j)

    def __call__(self, x, y, grad=False):
        x = np.asarray(x, float) / self.s
        y = np.asarray(y, float) / self.s
        i0, j0 = np.floor(x), np.floor(y)
        tx, ty = x - i0, y - j0
        wx, dx = _bspline_weights(tx)
        wy, dy = _bspline_weights(ty)
        i0, j0 = i0.astype(np.int64), j0.astype(np.int64)
        f = np.zeros(np.broadcast(x, y).shape)
        gx = np.zeros_like(f) if grad else None
        gy = np.zeros_like(f) if grad else None
        # control values on the bounding lattice of the points (hash each node once), when that is small
        grid = None
        if f.size:
            ia, ib = int(i0.min()) - 1, int(i0.max()) + 2
            ja, jb = int(j0.min()) - 1, int(j0.max()) + 2
            if (ib - ia + 1) * (jb - ja + 1) <= 4 * f.size + 64:
                I, J = np.meshgrid(np.arange(ia, ib + 1), np.arange(ja, jb + 1), indexing="ij")
                grid = (self._ctrl(I, J), ia, ja)
        if grid is not None:
            # flat indices into the control lattice: one take() per node instead of 2-D fancy indexing
            G, ia_, ja_ = grid
            nc = G.shape[1]
            Gf = G.ravel()
            base = (i0 - 1 - ia_) * nc + (j0 - 1 - ja_)
            for a in range(4):
                for b in range(4):
                    c = Gf.take(base + (a * nc + b))
                    f += wx[a] * wy[b] * c
                    if grad:
                        gx += dx[a] * wy[b] * c
                        gy += wx[a] * dy[b] * c
        else:
            for a in range(4):
                for b in range(4):
                    c = self._ctrl(i0 + a - 1, j0 + b - 1)
                    f += wx[a] * wy[b] * c
                    if grad:
                        gx += dx[a] * wy[b] * c
                        gy += wx[a] * dy[b] * c
        f = self.mean + self.amp * f
        if grad:
            return f, self.amp * gx / self.s, self.amp * gy / self.s
        return f


class MultiField:
    """Sum of SplineFields at several length scales (octaves): richer, still C2-continuous variation."""

    def __init__(self, seed, tag, spacings_nm, amplitudes, mean=0.0, period=None):
        tag = str_key(tag) if isinstance(tag, str) else int(tag)
        self.fields = [SplineField(seed, (tag * 31 + k) & 0x7FFFFFFFFFFFFFFF, s, a, 0.0, period) for k, (s, a) in enumerate(zip(spacings_nm, amplitudes))]
        self.mean = float(mean)

    def __call__(self, x, y, grad=False):
        if not grad:
            return self.mean + sum(f(x, y) for f in self.fields)
        F = GX = GY = 0.0
        for f in self.fields:
            a, b, c = f(x, y, grad=True)
            F, GX, GY = F + a, GX + b, GY + c
        return self.mean + F, GX, GY


def lattice_noise(seed, tag, x, y, spacing):
    """Band-limited white noise: normal values on a world lattice of the given spacing, bilinearly interpolated.
    Deterministic in world coordinates (the same texture at the same place for the same spacing)."""
    tag = str_key(tag) if isinstance(tag, str) else int(tag)
    gx, gy = np.asarray(x) / spacing, np.asarray(y) / spacing
    i, j = np.floor(gx).astype(np.int64), np.floor(gy).astype(np.int64)
    fx, fy = gx - i, gy - j
    s = int(round(math.log2(spacing * 1000))) if spacing > 0 else 0
    v00 = hash_normal(seed, tag, s, i, j)
    v10 = hash_normal(seed, tag, s, i + 1, j)
    v01 = hash_normal(seed, tag, s, i, j + 1)
    v11 = hash_normal(seed, tag, s, i + 1, j + 1)
    return (v00 * (1 - fx) + v10 * fx) * (1 - fy) + (v01 * (1 - fx) + v11 * fx) * fy


# ---------------------------------------------------------------------------------------------- rotations
def random_rotation(rng):
    """Uniform random rotation matrix (from a normalised quaternion)."""
    q = rng.normal(size=4)
    q /= np.linalg.norm(q)
    return quat_to_matrix(q)


def quat_to_matrix(q):
    w, x, y, z = q
    return np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                     [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                     [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])


def rot_x(a):
    c, s = math.cos(a), math.sin(a)
    return np.array([[1, 0, 0], [0, c, -s], [0, s, c]])


def rot_y(a):
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])


def rot_z(a):
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])


def small_tilt(tx, ty):
    """Rotation that tilts the z axis by the small angles tx (towards +x) and ty (towards +y), in rad."""
    return rot_y(tx) @ rot_x(-ty)


def stage_rotation(alpha_deg, beta_deg):
    """Specimen -> beam frame for stage tilts α (about x) and β (about y), as in the twin page (the projected
    distances shrink by cos α along y and cos β along x)."""
    return rot_y(math.radians(beta_deg)) @ rot_x(math.radians(alpha_deg))


def euler_from_matrix(R):
    """Bunge Euler angles (φ1, Φ, φ2) in degrees of an orientation matrix (crystal -> specimen)."""
    R = np.asarray(R)
    Phi = math.acos(max(-1.0, min(1.0, R[2, 2])))
    if abs(math.sin(Phi)) > 1e-8:
        phi1 = math.atan2(R[0, 2], -R[1, 2])
        phi2 = math.atan2(R[2, 0], R[2, 1])
    else:
        phi1 = math.atan2(R[1, 0], R[0, 0])
        phi2 = 0.0
    return tuple(math.degrees(v) % 360 for v in (phi1, Phi, phi2))
