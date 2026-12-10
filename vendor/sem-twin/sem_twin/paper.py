"""
Procedural model of handmade silk paper for SEM images: a 3-D network of long, gently curving silk filaments
(10-14 um wide, cylindrical), crossing over each other in several layers, with thin split-off fibrils, open
pores down to the mounting tape, and a total relief of about 60 um.

The model was made to give images like the SEM gallery of The Paper Project (100 % silk handmade paper at 100x,
1000x and 2500x: https://paperproject.org/semgallery/semgallery4c.html); see that site for the experimental images.

Every point is a pure function of its position and the seed, so a region looks the same whenever it is revisited,
at any magnification. Positions are in micrometres; ``x``, ``y`` may be arrays of any shape (a grid or not).

    h, mat, info = paper_surface(x_um, y_um, pixel_um, seed=1)

returns the height ``h`` (um, above the tape; the tape is at ``TAPE_UM``), the material (0 tape, 1 silk) and
``info`` with the distance to the fibre axis relative to its radius (``rel``, for edge contrast) and the local
fibre coordinates ``along`` (um along the fibre) and ``across`` (um from its axis), for the fine surface structure
(striations along the filaments) that the renderers add.
(The same file is in EDMORE's SEM twin, sem_twin/paper.py.)
"""
from __future__ import annotations

import math

import numpy as np

CELL_UM = 250.0             # fibres are seeded per cell of this size
THICK_UM = 55.0             # sheet thickness the fibre centre lines span
TAPE_UM = -8.0              # mounting tape below the sheet (height of the pores' floor)
FIBRES_PER_CELL = 9.0       # mean number of filaments seeded per cell
FIBRILS_PER_CELL = 14.0     # mean number of thin fibrils seeded per cell
MAX_HALF_LEN_UM = 1600.0    # longest half length: cells farther than this cannot reach a point


def _u(ix, iy, seed, salt):
    """Uniform [0, 1) from integer cell coordinates (deterministic)."""
    mix = (int(seed) * 83492791 + int(salt) * 2654435761) % (1 << 62)          # any seed (the twin's are large)
    h = (np.asarray(ix, np.int64) * 73856093) ^ (np.asarray(iy, np.int64) * 19349663) ^ np.int64(mix)
    h = (h ^ (h >> 13)) * 1274126177
    h = h ^ (h >> 16)
    return (h & 0xFFFFFF) / float(0x1000000)


def _fibres(x0, x1, y0, y1, seed):
    """All filaments and fibrils that can reach the box [x0, x1] x [y0, y1] (um)."""
    m = MAX_HALF_LEN_UM
    ix0, ix1 = int(math.floor((x0 - m) / CELL_UM)), int(math.floor((x1 + m) / CELL_UM))
    iy0, iy1 = int(math.floor((y0 - m) / CELL_UM)), int(math.floor((y1 + m) / CELL_UM))
    IX, IY = np.meshgrid(np.arange(ix0, ix1 + 1), np.arange(iy0, iy1 + 1))
    IX, IY = IX.ravel(), IY.ravel()
    out = []
    for kind, mean, salt0 in ((0, FIBRES_PER_CELL, 100), (1, FIBRILS_PER_CELL, 500)):
        nmax = int(mean * 2.2)
        for k in range(nmax):
            # Poisson-like number per cell: keep slot k with a probability that falls with k
            keep = _u(IX, IY, seed, salt0 + 13 * k) < min(1.0, mean / nmax * 1.0)
            jx, jy = IX[keep], IY[keep]
            if not len(jx):
                continue
            r = lambda s: _u(jx, jy, seed, salt0 + 13 * k + s)                      # noqa: E731
            cx, cy = (jx + r(1)) * CELL_UM, (jy + r(2)) * CELL_UM
            th = r(3) * math.pi
            if kind == 0:   # silk filament
                half = np.clip(600.0 * np.exp(0.6 * (r(4) - 0.5) * 2.5), 150, MAX_HALF_LEN_UM)
                rad = 5.0 + 2.0 * (r(5) - 0.5) * 2
                amp, lam = 5 + 35 * r(6), 250 + 700 * r(7)
                z0 = THICK_UM * r(8)
                az, lz = 2 + 6 * r(9), 120 + 300 * r(10)
                flat = 1.0 + 0 * r(11)                                             # cylinders
            else:           # fibril split off a filament
                half = 15 + 130 * r(4)
                rad = 0.3 + 1.2 * r(5) ** 2
                amp, lam = 2 + 12 * r(6), 40 + 160 * r(7)
                z0 = THICK_UM * r(8) + 4
                az, lz = 1 + 3 * r(9), 40 + 120 * r(10)
                flat = 1.0 + 0 * r(11)
            # keep only those whose extent can touch the box
            reach = half + amp + rad
            near = (cx + reach > x0) & (cx - reach < x1) & (cy + reach > y0) & (cy - reach < y1)
            for v in zip(*(a[near] for a in (cx, cy, th, half, rad, amp, lam, z0, az, lz, flat,
                                             r(12) * 6.283, r(13) * 6.283))):
                out.append((kind,) + tuple(float(a) for a in v))
    return out


def _polyline(f, pixel_um):
    kind, cx, cy, th, half, rad, amp, lam, z0, az, lz, flat, p1, p2 = f
    step = float(np.clip(6 * pixel_um, 0.5 if kind else 1.0, 25.0))
    n = max(2, int(2 * half / step) + 1)
    s = np.linspace(-half, half, n)
    c, sn = math.cos(th), math.sin(th)
    off = amp * np.sin(2 * np.pi * s / lam + p1)
    px, py = cx + s * c - off * sn, cy + s * sn + off * c
    pz = z0 + az * np.sin(2 * np.pi * s / lz + p2)
    # fibres sag towards the sheet's middle at their ends (they lie on others)
    pz = pz - 0.25 * (np.abs(s) / half) ** 2 * (z0 - THICK_UM / 2)
    return px, py, pz, s


def paper_surface(x, y, pixel_um, seed=1):
    """Height (um), material (0 tape, 1 silk) and edge information at positions x, y (um, any shape)."""
    x = np.asarray(x, float); y = np.asarray(y, float)
    shape = x.shape
    xf, yf = x.ravel(), y.ravel()
    h = np.full(xf.shape, TAPE_UM)
    h += 0.4 * np.sin(xf / 37.0 + seed) * np.cos(yf / 53.0 - seed)              # the tape is not quite flat
    mat = np.zeros(xf.shape, np.uint8)
    rel = np.ones(xf.shape)                                                      # distance from the axis / radius
    along = xf.copy(); across = yf.copy()                                        # fibre coordinates (tape: x, y)
    fid = np.full(xf.shape, -1, np.int32)
    if not xf.size:
        return h.reshape(shape), mat.reshape(shape), dict(rel=rel.reshape(shape))
    x0, x1, y0, y1 = xf.min(), xf.max(), yf.min(), yf.max()
    # bucket the points so that every segment only looks at the points near it
    b = max(4 * pixel_um, (max(x1 - x0, y1 - y0) + 1e-9) / 64)
    bx = np.floor((xf - x0) / b).astype(np.int64); by = np.floor((yf - y0) / b).astype(np.int64)
    nbx, nby = int(bx.max()) + 1, int(by.max()) + 1
    key = by * nbx + bx
    order = np.argsort(key, kind="stable")
    starts = np.searchsorted(key[order], np.arange(nbx * nby + 1))
    for nf, f in enumerate(_fibres(x0, x1, y0, y1, seed)):
        kind, rad, flat = f[0], f[5], f[11]
        if kind == 1 and rad < 0.7 * pixel_um:
            continue                                                             # fibril below the pixel size
        px, py, pz, ps = _polyline(f, pixel_um)
        for i in range(len(px) - 1):
            ax, ay, bxs, bys = px[i], py[i], px[i + 1], py[i + 1]
            lo_x, hi_x = min(ax, bxs) - rad, max(ax, bxs) + rad
            lo_y, hi_y = min(ay, bys) - rad, max(ay, bys) + rad
            if hi_x < x0 or lo_x > x1 or hi_y < y0 or lo_y > y1:
                continue
            i0, i1 = max(0, int((lo_x - x0) / b)), min(nbx - 1, int((hi_x - x0) / b))
            j0, j1 = max(0, int((lo_y - y0) / b)), min(nby - 1, int((hi_y - y0) / b))
            idx = np.concatenate([order[starts[j * nbx + i0]: starts[j * nbx + i1 + 1]] for j in range(j0, j1 + 1)])
            if not idx.size:
                continue
            qx, qy = xf[idx] - ax, yf[idx] - ay
            dx, dy = bxs - ax, bys - ay
            L2 = dx * dx + dy * dy + 1e-12
            t = np.clip((qx * dx + qy * dy) / L2, 0, 1)
            ex, ey = qx - t * dx, qy - t * dy
            d = np.hypot(ex, ey) / rad
            inside = d < 1
            if not inside.any():
                continue
            idx, t, d = idx[inside], t[inside], d[inside]
            side = np.sign(ex[inside] * dy - ey[inside] * dx)
            zt = pz[i] + t * (pz[i + 1] - pz[i]) + flat * rad * np.sqrt(1 - d * d)
            top = zt > h[idx]
            idx, t, d, side = idx[top], t[top], d[top], side[top]
            h[idx] = zt[top]; mat[idx] = 1; rel[idx] = d
            along[idx] = ps[i] + t * (ps[i + 1] - ps[i]) + 1000.0 * nf           # offset: fibres differ
            across[idx] = side * d * rad
            fid[idx] = nf
    return h.reshape(shape), mat.reshape(shape), dict(rel=rel.reshape(shape), along=along.reshape(shape),
                                                      across=across.reshape(shape), fibre=fid.reshape(shape))


def depth_shading(h, dx_um, radius_um=15.0):
    """Darkening of pores: SE electrons from deep in a pore are partly absorbed by its walls. Returns a factor in
    (0, 1] for a height map on a regular grid with spacing dx_um."""
    from scipy.ndimage import maximum_filter, uniform_filter
    n = max(3, int(round(2 * radius_um / max(dx_um, 1e-9))) | 1)
    n = min(n, 2 * (min(h.shape) // 2) - 1) if min(h.shape) > 2 else 1
    if n < 3:
        return np.ones_like(h)
    top = uniform_filter(maximum_filter(h, size=n), size=n)
    return np.exp(-np.clip(top - h, 0, None) / 25.0) * 0.8 + 0.2


def value_noise(X, Y, scale, seed, salt):
    """Smooth noise in [-1, 1] with feature size ``scale`` (pointwise: any coordinates, any range)."""
    x, y = np.asarray(X, float) / scale, np.asarray(Y, float) / scale
    ix, iy = np.floor(x).astype(np.int64), np.floor(y).astype(np.int64)
    fx, fy = x - ix, y - iy
    fx, fy = fx * fx * (3 - 2 * fx), fy * fy * (3 - 2 * fy)
    v00, v10 = _u(ix, iy, seed, salt), _u(ix + 1, iy, seed, salt)
    v01, v11 = _u(ix, iy + 1, seed, salt), _u(ix + 1, iy + 1, seed, salt)
    return 2 * ((v00 * (1 - fx) + v10 * fx) * (1 - fy) + (v01 * (1 - fx) + v11 * fx) * fy) - 1


def multiscale_noise(u, v, pixel_um, seed, salt, smin_um, smax_um, aniso=1.0, noise=None):
    """Sum of smooth noise octaves from smax_um down to max(smin_um, 1.5 pixels); amplitude ~ sqrt(scale), so
    every magnification shows structure. ``aniso`` > 1 stretches the features along u (striations). ``noise``:
    a value-noise function noise(X, Y, scale, seed, salt) in [-1, 1]."""
    noise = noise or value_noise
    out = np.zeros(np.shape(u))
    s, k, tot = float(smax_um), 0, 0.0
    lo = max(float(smin_um), 1.5 * float(pixel_um))
    while s >= lo and k < 12:
        w = math.sqrt(s / smax_um)
        out += w * noise(np.asarray(u) / aniso, v, s, seed, salt + k)
        tot += w; s /= 2.0; k += 1
    return out / tot if tot else out
