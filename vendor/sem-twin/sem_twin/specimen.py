"""
Procedural specimens on an eight-stub holder.  Every point of the specimen is a pure function of its position (and
the specimen seed), so a region looks the same whenever it is revisited, at any magnification, and every image has
its ground truth (height and material per pixel).

World coordinates are nanometres in the stage frame.  The holder carries eight 12.7 mm stubs, at stage
x = 45, 65, 85, 105 mm, in two rows: y = 65 mm (height-field specimens) and y = 45 mm (fully 3-D specimens, see
scene3d.py: spheres, cubes, fracture, pollen):

    45 mm  calibration grid  (Si with raised squares, 10 um pitch, and a 500 nm dot array)
    65 mm  tin balls on carbon (resolution standard; full spheres from 7 nm to 8 um, rendered in 3-D by scene3d.py)
    85 mm  gold nanoparticles on carbon (5 - 60 nm, with some clusters)
   105 mm  handmade silk paper on carbon tape (paper.py): a 3-D network of cylindrical 10-14 um silk filaments and
           fibrils over open pores, about 60 um of relief, with striations and roughness down to about 10 nm; rendered
           as cylinders in 3-D by scene3d.py (as a height field only below 500x, pixels over 2 um). Images like the
           SEM gallery of The Paper Project (https://paperproject.org/semgallery/semgallery4c.html).

Each specimen seed (twin.specimen_seed) gives another sample of the same kind; the same seed gives the same sample.

Outside a stub: aluminium holder 2 mm lower (out of focus at short WD).
"""

import cv2
import numpy as np

MM = 1e6  # nm

# Z, A, density (g/cm3), SE yield factor
MATERIALS = {
    0: ("vacuum", 1, 1.0, 0.001, 0.0),
    1: ("C", 6, 12.0, 2.0, 1.0),
    2: ("Sn", 50, 118.7, 7.3, 1.4),
    3: ("Au", 79, 197.0, 19.3, 1.7),
    4: ("Si", 14, 28.1, 2.33, 1.15),
    5: ("Al", 13, 27.0, 2.7, 1.1),
    6: ("silk", 6.5, 13.0, 1.35, 1.1),      # fibroin (C, H, N, O); mean Z and A
    # 3-D specimens (scene3d.py); compounds: mass-weighted mean Z and A
    7: ("SiO2", 10.8, 21.6, 2.2, 1.3),
    8: ("polystyrene", 5.6, 11.1, 1.05, 0.9),
    9: ("Al2O3", 10.65, 21.3, 3.95, 1.25),
    10: ("ZrO2", 31.7, 66.0, 5.7, 1.35),
    11: ("AuPd", 66.0, 158.0, 15.0, 1.6),
    12: ("MgO", 10.4, 20.9, 3.58, 1.25),
    13: ("Cu2O", 26.6, 57.8, 6.0, 1.3),
}
MAT_Z = np.array([MATERIALS[i][1] for i in range(len(MATERIALS))], dtype=np.float64)
MAT_A = np.array([MATERIALS[i][2] for i in range(len(MATERIALS))], dtype=np.float64)
MAT_RHO = np.array([MATERIALS[i][3] for i in range(len(MATERIALS))], dtype=np.float64)
MAT_SE = np.array([MATERIALS[i][4] for i in range(len(MATERIALS))], dtype=np.float64)

STUBS = [  # (name, centre x mm, centre y mm, radius mm)
    ("calibration_grid", 45.0, 65.0, 6.35),
    ("tin_balls", 65.0, 65.0, 6.35),
    ("gold_on_carbon", 85.0, 65.0, 6.35),
    ("paper", 105.0, 65.0, 6.35),
    # second row: fully 3-D specimens (scene3d.py), seen correctly under any stage tilt and rotation
    ("spheres", 45.0, 45.0, 6.35),
    ("cubes", 65.0, 45.0, 6.35),
    ("fracture", 85.0, 45.0, 6.35),
    ("pollen", 105.0, 45.0, 6.35),
]
HOLDER_DROP_NM = 2.0 * MM


# ------------------------------------------------------------------------------------------- hashing / noise
def _hash(ix, iy, salt):
    """Deterministic uint64 hash of integer lattice coordinates -> float in [0, 1)."""
    s = np.uint64((int(salt) * 0x165667B19E3779F9) & 0xFFFFFFFFFFFFFFFF)
    h = (ix.astype(np.int64).view(np.uint64) * np.uint64(0x9E3779B97F4A7C15)) ^ \
        (iy.astype(np.int64).view(np.uint64) * np.uint64(0xC2B2AE3D27D4EB4F)) ^ s
    h ^= h >> np.uint64(29)
    h *= np.uint64(0xBF58476D1CE4E5B9)
    h ^= h >> np.uint64(32)
    return (h >> np.uint64(11)).astype(np.float64) * (1.0 / 9007199254740992.0)


class _Lattice:
    """The integer lattice of spacing `scale` (nm) under a set of points.  Hash values are computed once per lattice
    node (far fewer than pixels) and sampled at the points with cv2.remap (C speed): cubic for smooth noise,
    nearest at the cell corner for per-cell values."""

    def __init__(self, x, y, scale, pad=2):
        fx, fy = x / scale, y / scale
        self.ox, self.oy = float(np.floor(fx.min())) - pad, float(np.floor(fy.min())) - pad
        self.nx = int(np.ceil(fx.max()) - self.ox) + pad + 1
        self.ny = int(np.ceil(fy.max()) - self.oy) + pad + 1
        self.mx, self.my = self._2d((fx - self.ox).astype(np.float32)), self._2d((fy - self.oy).astype(np.float32))
        self.shape = x.shape
        self._cx = self._cy = None

    def _2d(self, a):
        if a.ndim == 2:
            return a
        n = a.size
        w = 1024
        out = np.zeros(((n + w - 1) // w) * w, np.float32)
        out[:n] = a
        return out.reshape(-1, w)

    def _back(self, a):
        return a.reshape(-1)[: int(np.prod(self.shape))].reshape(self.shape) if a.shape != self.shape else a

    def table(self, salt):
        gx = np.arange(self.nx, dtype=np.int64)[None, :] + int(self.ox)
        gy = np.arange(self.ny, dtype=np.int64)[:, None] + int(self.oy)
        return _hash(np.broadcast_to(gx, (self.ny, self.nx)), np.broadcast_to(gy, (self.ny, self.nx)),
                     salt).astype(np.float32)

    def smooth(self, tab):
        return cv2.remap(tab, self.mx, self.my, cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)

    def cell_index(self):
        if self._cx is None:
            self._cx, self._cy = np.floor(self.mx), np.floor(self.my)
        return self._cx, self._cy

    def per_cell(self, tab):
        cx, cy = self.cell_index()
        return cv2.remap(tab, cx, cy, cv2.INTER_NEAREST, borderMode=cv2.BORDER_REPLICATE)


def _cubic_w(t):
    """cv2's bicubic weights (a = -0.75) for the 4 nodes around fraction t (as cv2.remap with float maps)."""
    a = -0.75
    u = t + 1.0
    w0 = ((a * u - 5 * a) * u + 8 * a) * u - 4 * a
    w1 = ((a + 2) * t - (a + 3)) * t * t + 1
    v = 1.0 - t
    w2 = ((a + 2) * v - (a + 3)) * v * v + 1
    return w0, w1, w2, 1.0 - w0 - w1 - w2


def _value_noise_sparse(x, y, scale, salt):
    """_value_noise for points spread far apart (the visible surface of a 3-D object seen from a side plane): the hash
    at the 4 x 4 lattice nodes of each point only, the same bicubic interpolation. The lattice under the points' bounding
    box would have up to 1000 times more nodes than points (the slow live view of tilted 3-D stubs, v0.4.2 Mac test)."""
    fx, fy = (np.asarray(x, np.float64) / scale).ravel(), (np.asarray(y, np.float64) / scale).ravel()
    ix, iy = np.floor(fx), np.floor(fy)
    wx, wy = _cubic_w(fx - ix), _cubic_w(fy - iy)
    ix, iy = ix.astype(np.int64), iy.astype(np.int64)
    out = np.zeros(fx.shape)
    for j in range(4):
        row = np.zeros(fx.shape)
        for i in range(4):
            row += wx[i] * _hash(ix + (i - 1), iy + (j - 1), salt).astype(np.float32)
        out += wy[j] * row
    return (out - 0.5).reshape(np.shape(x))


def _value_noise(x, y, scale, salt):
    if np.size(x):
        nodes = (np.ptp(x) / scale + 6) * (np.ptp(y) / scale + 6)
        if nodes > 16 * np.size(x):                      # scattered points: hash only the nodes they need
            return _value_noise_sparse(x, y, scale, salt)
    lat = _Lattice(x, y, scale)
    return lat._back(lat.smooth(lat.table(salt)) - 0.5).astype(np.float64)


def fbm(x, y, pixel_nm, salt, amp_at_100nm=2.0, octaves=6):
    """Fractal roughness (nm) with features from 2 pixels upwards."""
    out = np.zeros_like(x)
    s = max(2.0 * pixel_nm, 2.0)
    for k in range(octaves):
        amp = amp_at_100nm * (s / 100.0) ** 0.6
        out += amp * _value_noise(x, y, s, salt + 101 * k)
        s *= 2.3
    return out


# ------------------------------------------------------------------------------------------- particles
def _balls(x, y, pixel_nm, salt, levels, h, mat, material, cluster=None):
    """Spheres resting on the surface, one candidate per cell of each level; a level is drawn only when its balls
    are at least half a pixel.  levels: [(radius_nm, probability)].  Updates h (top height) and mat in place."""
    for li, (r0, prob) in enumerate(levels):
        if r0 < 1.2 * pixel_nm:                     # smaller balls would only be sub-pixel speckle
            continue
        cell = 4.0 * r0
        s = salt + 7919 * li
        lat = _Lattice(x, y, cell, pad=1)
        occ = lat.per_cell(lat.table(s))
        p = prob
        if cluster is not None:                     # density varies on a larger scale (agglomerates)
            p = prob * (0.3 + 1.7 * (lat._2d(_value_noise(x, y, cluster, s + 5).astype(np.float32).ravel())
                                     if x.ndim == 1 else _value_noise(x, y, cluster, s + 5).astype(np.float32)) + 0.85)
        rc = 0.25 * (0.55 + 0.9 * lat.per_cell(lat.table(s + 1)))        # radius in cell units
        span = 1.0 - 2.0 * rc
        cxi, cyi = lat.cell_index()
        dx = lat.mx - cxi - (rc + span * lat.per_cell(lat.table(s + 2)))
        dy = lat.my - cyi - (rc + span * lat.per_cell(lat.table(s + 3)))
        d2 = dx * dx + dy * dy
        inside = lat._back((occ < p) & (d2 < rc * rc))
        if not inside.any():
            continue
        top = lat._back(cell * (rc + np.sqrt(np.maximum(rc * rc - d2, 0.0))))   # sphere sitting on the surface
        upd = inside & (top > h)
        h[upd] = top[upd]
        mat[upd] = material


def _grid(x, y, pixel_nm, h, mat):
    """Si calibration grid: 10 um pitch raised squares (8 um, 200 nm high) and a 500 nm pitch dot array."""
    mat[...] = 4
    px, py = np.mod(x, 10000.0), np.mod(y, 10000.0)
    sq = (px > 1000) & (px < 9000) & (py > 1000) & (py < 9000)
    h[sq] += 200.0
    if pixel_nm < 120:
        dx, dy = np.mod(x, 500.0) - 250.0, np.mod(y, 500.0) - 250.0
        dot = sq & (dx * dx + dy * dy < 100.0 ** 2)
        h[dot] += 60.0
        mat[dot] = 3                                  # gold dots
    # a cross every 100 um for orientation
    cx, cy = np.mod(x, 100000.0), np.mod(y, 100000.0)
    cross = ((np.abs(cx - 50000) < 1500) & (np.abs(cy - 50000) < 12000)) | \
            ((np.abs(cy - 50000) < 1500) & (np.abs(cx - 50000) < 12000))
    h[cross] += 400.0
    mat[cross] = 3


def _paper(x, y, pixel_nm, salt):
    """Silk paper (paper.py; um there, nm here) with striations along the filaments and roughness down to ~10 nm."""
    from .paper import paper_surface, multiscale_noise
    h_um, m, info = paper_surface(x / 1e3, y / 1e3, pixel_nm / 1e3, seed=salt)
    silk = m == 1
    stri = multiscale_noise(info["along"], info["across"], pixel_nm / 1e3, salt, 40, 0.01, 2.0, aniso=6.0)
    # sericin residues and debris on the filaments: bumps of 0.3-1.5 um, up to 0.5 um high
    bump = np.clip((multiscale_noise(x / 1e3, y / 1e3, pixel_nm / 1e3, salt, 70, 0.3, 1.5) - 0.35) / 0.65, 0, 1) * silk
    # fine structure at every magnification: striations along the filaments (amplitude ~ scale), roughness
    amp = np.clip(pixel_nm * 1.5, 20.0, 400.0)
    h = (h_um * 1e3 + np.where(silk, amp, 0.0) * stri + 500.0 * bump
         + fbm(x, y, pixel_nm, salt + 5, amp_at_100nm=3.0))
    return h, np.where(silk, 6, 1).astype(np.int8)


def evaluate(x, y, pixel_nm, seed=1):
    """Height (nm) and material index of the specimen at world positions x, y (nm arrays)."""
    h = np.zeros_like(x)
    mat = np.zeros(x.shape, dtype=np.int8)
    covered = np.zeros(x.shape, dtype=bool)
    x0, x1, y0, y1 = x.min(), x.max(), y.min(), y.max()
    for k, (name, sx, sy, rad) in enumerate(STUBS):
        R = rad * MM
        cx, cy = sx * MM, sy * MM
        nx_, ny_ = min(max(cx, x0), x1), min(max(cy, y0), y1)
        if (nx_ - cx) ** 2 + (ny_ - cy) ** 2 >= R * R:        # field does not reach this stub
            continue
        far = max((x0 - cx) ** 2, (x1 - cx) ** 2) + max((y0 - cy) ** 2, (y1 - cy) ** 2)
        if far < (R - 0.2 * MM) ** 2:                          # field entirely on the stub, away from its edge
            whole = True
            d2 = None
            on = np.ones(x.shape, dtype=bool)
            xs, ys = x, y
        else:
            whole = False
            d2 = (x - cx) ** 2 + (y - cy) ** 2
            on = d2 < R * R
            if not on.any():
                continue
            xs, ys = x[on], y[on]
        covered |= on
        hs = np.zeros_like(xs)
        ms = np.ones(xs.shape, dtype=np.int8)
        salt = seed * 1000 + 17 * k
        if name in ("spheres", "cubes", "fracture", "pollen", "tin_balls", "paper"):        # solid 3-D (scene3d.py)
            from .scene3d import top_view
            hs, ms = top_view(name, xs, ys, pixel_nm, seed=seed)
            if whole:
                return hs, ms
            h[on], mat[on] = hs, ms
            continue
        if name == "calibration_grid":
            hs += fbm(xs, ys, pixel_nm, salt, amp_at_100nm=0.4, octaves=4)
            _grid(xs, ys, pixel_nm, hs, ms)
        elif name == "paper":
            hs, ms = _paper(xs, ys, pixel_nm, salt)
        elif name == "tin_balls":
            hs += fbm(xs, ys, pixel_nm, salt, amp_at_100nm=2.5)
            _balls(xs, ys, pixel_nm, salt, [(8000, 0.10), (2600, 0.18), (850, 0.30), (280, 0.40), (95, 0.45),
                                             (32, 0.45), (11, 0.45)], hs, ms, 2)
            # grains and oxide on the tin: roughness from 2 pixels upwards on the balls, so every magnification has
            # structure to focus on (the balls' tops are otherwise smooth spheres)
            hs += np.where(ms == 2, fbm(xs, ys, pixel_nm, salt + 3, amp_at_100nm=4.0), 0.0)
        else:
            hs += fbm(xs, ys, pixel_nm, salt, amp_at_100nm=1.5)
            _balls(xs, ys, pixel_nm, salt, [(30, 0.35), (12, 0.45), (5, 0.45)], hs, ms, 3, cluster=400.0)
        if whole:
            return hs, ms
        # stub edge: the specimen is a 'mount' slightly raised, with a bevel
        edge = np.sqrt(d2[on]) - (R - 0.15 * MM)
        hs -= np.clip(edge, 0, None) * 0.5
        h[on], mat[on] = hs, ms
    off = ~covered
    if off.any():
        h[off] = -HOLDER_DROP_NM + fbm(x[off], y[off], max(pixel_nm, 200.0), seed + 77, amp_at_100nm=40.0, octaves=5)
        mat[off] = 5
    return h, mat


def stub_at(x_mm, y_mm):
    for name, sx, sy, rad in STUBS:
        if (x_mm - sx) ** 2 + (y_mm - sy) ** 2 < rad ** 2:
            return name
    return "holder"
