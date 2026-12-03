"""
Atomistic image simulation for the twin: multislice through the real atom positions of a CIF structure, with the
twin's live optics (HRTEM and STEM).

    st = crystal.Structure.from_cif(text)
    cell = SliceCell(st, [1, 1, 0])                    # supercell with in-plane vectors normal to the beam
    hr = hrtem(cell, optics, thickness_nm=10)          # {"image" (n×n), "px_nm", ...}
    stem = stem_images(cell, optics, thickness_nm=8)   # {"images": {"HAADF": ..., "BF": ...}, "px_nm", ...}

Method (Kirkland, "Advanced Computing in Electron Microscopy", ch. 6-7):
- supercell: the shortest lattice vectors t1, t2 normal to the zone axis [uvw] and the lattice period L along it,
  so that every slice is periodic in the plane; atoms are binned into slices of about 2 Å along the beam;
- projected potential of a slice in Fourier space, v(K) = 47.878/A Σ_j occ_j f_j(K/2) exp(-B_j K²/4) exp(-2πi K·r_j)
  (V·Å; four-Gaussian electron scattering factors, Debye-Waller B from the CIF), transmission exp(iσ v) with a small
  absorptive part (0.08 v);
- Fresnel propagator exp(-iπλΔz K² + 2πiΔz K·θ) with the crystal / beam tilt θ and a 2/3 bandwidth limit;
- HRTEM: plane-wave exit wave (periodic, exact on the reciprocal lattice of the cell), then the twin's objective lens:
  defocus, Cs, two- and three-fold astigmatism, axial coma from beam tilt, spatial and temporal coherence envelopes,
  objective aperture; the image is synthesised on a square pixel grid in the screen frame;
- STEM: the twin's probe (C2 convergence angle, probe defocus, Cs, condenser astigmatism) scanned over one supercell
  at Nyquist sampling (positions processed in batches), the diffraction pattern at each position integrated over each
  inserted detector's collection angles, Fourier-interpolated to the output pixels and blurred by the source size.
  Elastic scattering only (no frozen phonons): HAADF contrast is qualitative; use the abTEM engine for quantitative
  HAADF (thermal diffuse scattering).
"""

import math
import time

import numpy as np

from .crystal import K_V, fe, sigma_per_VA, wavelength_A

try:                                                   # faster FFTs with threads and single precision when available
    import scipy.fft as _fft
    _FFT_KW = {"workers": -1}
except Exception:                                      # pragma: no cover
    _fft = np.fft
    _FFT_KW = {}


def fft2(a):
    return _fft.fft2(a, axes=(-2, -1), **_FFT_KW)


def ifft2(a):
    return _fft.ifft2(a, axes=(-2, -1), **_FFT_KW)


def _good_size(n):
    """Next size with only the prime factors 2, 3, 5 (fast FFT)."""
    n = int(math.ceil(n))
    while True:
        m = n
        for p in (2, 3, 5):
            while m % p == 0:
                m //= p
        if m == 1:
            return n
        n += 1


class SliceCell:
    """Supercell for multislice along a zone axis: in-plane lattice vectors normal to the beam, slices along it."""

    def __init__(self, st, zone, slice_A=2.0, max_index=8):
        self.st = st
        self.zone = [int(round(v)) for v in zone]
        g = math.gcd(math.gcd(abs(self.zone[0]), abs(self.zone[1])), abs(self.zone[2])) or 1
        self.zone = [v // g for v in self.zone]
        e1, e2, z = st.zone_frame(self.zone)
        self.e1, self.e2, self.ez = e1, e2, z
        A = st.A
        t3 = np.array(self.zone, float) @ A
        self.L = float(np.linalg.norm(t3))                        # period along the beam (Å)
        A2d = st.volume / self.L                                   # area of the projected primitive cell (Å²)
        # lattice vectors normal to the beam: n·(A Aᵀ)·zone = 0
        Gm = A @ A.T
        w = Gm @ np.array(self.zone, float)
        cand = []
        r = range(-max_index, max_index + 1)
        for n1 in r:
            for n2 in r:
                for n3 in r:
                    if (n1, n2, n3) == (0, 0, 0) or abs(n1 * w[0] + n2 * w[1] + n3 * w[2]) > 1e-6 * np.linalg.norm(w):
                        continue
                    v = np.array([n1, n2, n3], float) @ A
                    cand.append((float(np.linalg.norm(v)), (n1, n2, n3), v))
        cand.sort(key=lambda c: c[0])
        best = None
        if cand:
            t1 = cand[0]
            for c in cand[1:]:
                area = float(np.linalg.norm(np.cross(t1[2], c[2])))
                if area < 1e-6:
                    continue
                if best is None or area < best[0] - 1e-6:
                    best = (area, c)
                    if area <= A2d * 1.0001:
                        break
        if best is not None and best[0] <= 24 * A2d:
            self.t1, self.t2 = t1[2], best[1][2]
            self.idx = (t1[1], best[1][1])
            self.sliced = True
        else:                                                      # no short in-plane vectors: one slice per period
            self.sliced = False
            self.t1, self.t2 = self._projected_basis()
            self.idx = None
        # in-plane 2D vectors (e1, e2 coordinates)
        self.p = np.array([[self.t1 @ e1, self.t1 @ e2], [self.t2 @ e1, self.t2 @ e2]])
        if np.linalg.det(self.p) < 0:                              # right-handed
            self.p[1] *= -1
            self.t2 = -self.t2
        self.area = abs(np.linalg.det(self.p))
        self.q = np.linalg.inv(self.p).T                           # reciprocal 2D basis (rows), 1/Å
        self._atoms()
        nsl = max(1, int(round(self.L / slice_A))) if self.sliced else 1
        self.nslice = nsl
        self.dz = self.L / nsl

    def _projected_basis(self):
        """Basis of the projected 2D lattice (dual of the in-zone reciprocal lattice), as 3D vectors in the plane."""
        refl = []
        for h in __import__("itertools").product(range(-6, 7), repeat=3):
            if h == (0, 0, 0) or np.dot(h, self.zone) != 0:
                continue
            g = np.array(h, float) @ self.st.B
            refl.append((np.linalg.norm(g), g))
        refl.sort(key=lambda r: r[0])
        g1 = refl[0][1]
        target = self.L / self.st.volume
        g2 = next(r[1] for r in refl[1:] if abs(np.linalg.norm(np.cross(g1, r[1])) - target) < 1e-6 * target + 1e-9)
        G = np.array([[g1 @ self.e1, g1 @ self.e2], [g2 @ self.e1, g2 @ self.e2]])
        P = np.linalg.inv(G).T
        return P[0, 0] * self.e1 + P[0, 1] * self.e2, P[1, 0] * self.e1 + P[1, 1] * self.e2

    def _atoms(self):
        st = self.st
        e1, e2, ez = self.e1, self.e2, self.ez
        inv = np.linalg.inv(self.p)
        span = max(np.linalg.norm(self.t1), np.linalg.norm(self.t2), self.L)
        R = [int(math.ceil(span / np.linalg.norm(st.A[i]))) + 2 for i in range(3)]
        n = np.stack(np.meshgrid(*[np.arange(-r, r + 1) for r in R], indexing="ij"), -1).reshape(-1, 3)
        pos, el, occ, B = [], [], [], []
        for k in range(len(st.el)):
            r = (st.frac[k] + n) @ st.A
            xy = np.stack([r @ e1, r @ e2], -1) @ inv              # fractional in-plane coordinates
            zz = r @ ez
            m = (xy[:, 0] >= -1e-6) & (xy[:, 0] < 1 - 1e-6) & (xy[:, 1] >= -1e-6) & (xy[:, 1] < 1 - 1e-6) \
                & (zz >= -1e-6) & (zz < self.L - 1e-6)
            for f, d in zip(xy[m], zz[m]):
                pos.append([f[0] % 1, f[1] % 1, max(d, 0.0)])
                el.append(st.el[k]); occ.append(st.occ[k]); B.append(st.Bdw[k])
        self.pos = np.array(pos)
        self.el = el
        self.occ = np.array(occ)
        self.B = np.array(B)
        expect = len(st.el) * self.area * self.L / st.volume
        if abs(len(el) - expect) > 0.01 * expect + 0.5:
            raise RuntimeError("supercell has %d atoms, expected %.1f" % (len(el), expect))

    def describe(self):
        return {"zone": self.zone, "t1_A": round(float(np.linalg.norm(self.t1)), 4), "t2_A": round(float(np.linalg.norm(self.t2)), 4),
                "angle_deg": round(math.degrees(math.acos(np.clip(self.p[0] @ self.p[1] / np.linalg.norm(self.p[0]) / np.linalg.norm(self.p[1]), -1, 1))), 2),
                "period_A": round(self.L, 4), "slices_per_period": self.nslice, "atoms": len(self.el), "sliced": self.sliced}

    # ---------------------------------------------------------------- potential
    def grid(self, dx):
        n1 = _good_size(np.linalg.norm(self.p[0]) / dx)
        n2 = _good_size(np.linalg.norm(self.p[1]) / dx)
        return n1, n2

    def kvec(self, n1, n2):
        """Cartesian K (1/Å, e1/e2 frame) of the FFT grid of one cell: K = h q1 + k q2."""
        h = np.fft.fftfreq(n1, 1 / n1)
        k = np.fft.fftfreq(n2, 1 / n2)
        H, Kk = np.meshgrid(h, k, indexing="ij")
        Kx = H * self.q[0, 0] + Kk * self.q[1, 0]
        Ky = H * self.q[0, 1] + Kk * self.q[1, 1]
        return H, Kk, Kx, Ky

    def slice_potentials(self, n1, n2, absorb=0.08):
        """Projected potential of each slice (V·Å, complex: real + absorptive), shape (nslice, n1, n2)."""
        H, Kk, Kx, Ky = self.kvec(n1, n2)
        K2 = Kx * Kx + Ky * Ky
        s = np.sqrt(K2) / 2
        fcache = {e: fe(e, s) for e in set(self.el)}
        out = np.zeros((self.nslice, n1, n2), complex)
        which = np.minimum((self.pos[:, 2] / self.dz).astype(int), self.nslice - 1)
        for sl in range(self.nslice):
            idx = np.nonzero(which == sl)[0]
            V = np.zeros((n1, n2), complex)
            for e in set(self.el[i] for i in idx):
                ii = [i for i in idx if self.el[i] == e]
                for i in ii:
                    ph = np.exp(-2j * np.pi * (H * self.pos[i, 0] + Kk * self.pos[i, 1]))
                    V += self.occ[i] * fcache[e] * np.exp(-self.B[i] * s * s) * ph
            v = np.real(ifft2(V * (K_V / self.area))) * (n1 * n2)
            out[sl] = v * (1 + 1j * absorb)
        return out


# ---------------------------------------------------------------------------------------------- multislice core
def _propagator(cell, n1, n2, lam, dz, tilt):
    H, Kk, Kx, Ky = cell.kvec(n1, n2)
    K2 = Kx * Kx + Ky * Ky
    kmax = (2 / 3) * min(np.abs(H).max() * np.linalg.norm(cell.q[0]), np.abs(Kk).max() * np.linalg.norm(cell.q[1]))
    P = np.exp(-1j * np.pi * lam * dz * K2 + 2j * np.pi * dz * (Kx * tilt[0] + Ky * tilt[1]))
    P[K2 > kmax * kmax] = 0
    return P, (Kx, Ky, K2, kmax)


def _crystal_frame(v, o):
    """Rotate a screen-frame 2D vector into the crystal frame (crystal axes at angle o to the screen)."""
    c, s = math.cos(o), math.sin(o)
    return np.array([v[0] * c + v[1] * s, -v[0] * s + v[1] * c])


def chi_env(Kx, Ky, o):
    """Twin objective lens (same formula as the twin page): phase χ and coherence envelope for spatial frequencies
    (Kx, Ky) in 1/nm, screen frame."""
    lam, df, Cs = o["lam_nm"], o["df_nm"], o["Cs_nm"]
    A, phiA, A2, phiA2 = o["A1_nm"], o["phiA1"], o.get("A2_nm", 0.0), o.get("phiA2", 0.0)
    tx, ty = o["tau_mrad"][0] * 1e-3, o["tau_mrad"][1] * 1e-3
    t2 = tx * tx + ty * ty
    A2r, A2i = A2 * math.cos(3 * phiA2), A2 * math.sin(3 * phiA2)
    Pr, Pi = A2r * tx + A2i * ty, A2i * tx - A2r * ty
    k2 = Kx * Kx + Ky * Ky
    k = np.sqrt(k2)
    phk = np.arctan2(Ky, Kx)
    d = df + A * np.cos(2 * (phk - phiA))
    kt = Kx * tx + Ky * ty
    l3 = lam ** 3
    x = (np.pi * lam * d * k2 + 0.5 * np.pi * Cs * l3 * k2 * k2 + np.pi * Cs * (2 * lam * lam * k2 * kt + 2 * lam * kt * kt + lam * k2 * t2)
         + (2 * np.pi / 3) * A2 * lam * lam * k2 * k * np.cos(3 * (phk - phiA2)) + 2 * np.pi * lam * (Pr * (Kx * Kx - Ky * Ky) + 2 * Pi * Kx * Ky))
    sp = np.pi * o["illum_rad"] * (Cs * lam * lam * k2 * k + d * k)
    C5 = o.get("C5_nm", 0.0)                        # fifth-order spherical aberration (corrected columns)
    if C5:
        x = x + (np.pi / 3) * C5 * lam ** 5 * k2 ** 3
        sp = sp + np.pi * o["illum_rad"] * C5 * lam ** 4 * k2 * k2 * k
    env = np.exp(-sp * sp - 0.5 * np.pi ** 2 * lam * lam * o["delta_nm"] ** 2 * k2 * k2)
    return x, env


def hrtem(cell, o, thickness_nm, n_out=512, field_nm=None, dose_e_A2=0.0, dx_A=0.05, rng=None, progress=None):
    """HRTEM image of the crystal (thickness_nm) with the twin's objective lens o (dict from the twin page)."""
    t0 = time.time()
    kv = o.get("ht_kv", 200)
    lamA = wavelength_A(kv)
    sigma = sigma_per_VA(kv)
    n1, n2 = cell.grid(dx_A)
    V = cell.slice_potentials(n1, n2)
    T = np.exp(1j * sigma * V)
    orient = o.get("orient_rad", 0.0)
    tilt = _crystal_frame(o.get("tilt_rad", [0, 0]), orient)
    tilt = tilt + _crystal_frame(np.array(o["tau_mrad"]) * 1e-3, orient)
    P, (Kx, Ky, K2, kmax) = _propagator(cell, n1, n2, lamA, cell.dz, tilt)
    nsl = max(1, int(round(thickness_nm * 10 / cell.dz)))
    psi = np.ones((n1, n2), complex)
    for s in range(nsl):
        psi = ifft2(fft2(psi * T[s % cell.nslice]) * P)
        if progress and s % 20 == 0:
            progress(0.8 * s / nsl)
    W = fft2(psi) / (n1 * n2)                                  # exit-wave Fourier coefficients on the reciprocal lattice
    # beams to keep for the image: inside the bandwidth and the objective aperture, with non-negligible amplitude
    Kxs, Kys = Kx * 10, Ky * 10                                 # 1/nm, crystal frame
    c, s_ = math.cos(orient), math.sin(orient)
    KX, KY = Kxs * c - Kys * s_, Kxs * s_ + Kys * c             # screen frame
    keep = (K2 <= kmax * kmax) & (np.abs(W) > 1e-4 * np.abs(W).max())
    if o.get("obj_in"):
        lam = o["lam_nm"]
        off = np.array(o["obj_off_mrad"]) - np.array(o["tau_mrad"])
        keep &= (KX * lam * 1e3 - off[0]) ** 2 + (KY * lam * 1e3 - off[1]) ** 2 <= o["obj_r_mrad"] ** 2
    x, env = chi_env(KX[keep], KY[keep], o)
    coef = W[keep] * np.exp(-1j * x) * env
    kx, ky = KX[keep], KY[keep]
    # synthesis on the output pixel grid (screen frame, x right, y up)
    field = field_nm or min(o.get("field_nm", 8.0), 12.0)
    px = field / n_out
    xs = (np.arange(n_out) - n_out / 2 + 0.5) * px
    ex = np.exp(2j * np.pi * np.outer(xs, kx))                  # (n_out, nb)
    ey = np.exp(2j * np.pi * np.outer(-xs, ky))                 # rows run downwards
    img = np.abs((ey * coef[None, :]) @ ex.T) ** 2              # ψ(r) = Σ_b coef_b exp(2πi K_b·r)
    if dose_e_A2 > 0:
        rng = rng or np.random.default_rng()
        lam_e = img * dose_e_A2 * (px * 10) ** 2
        img = rng.poisson(np.clip(lam_e, 0, None)) / (dose_e_A2 * (px * 10) ** 2)
    return {"image": img.astype(np.float32), "px_nm": px, "field_nm": field, "beams": int(keep.sum()), "grid": [n1, n2],
            "slices": nsl, "thickness_nm": nsl * cell.dz / 10, "seconds": round(time.time() - t0, 2)}


def stem_images(cell, o, thickness_nm, n_out=256, field_nm=None, dx_A=None, theta_max_mrad=None, batch=16, progress=None):
    """STEM images of the crystal for each inserted detector, with the twin's probe (o["stem"])."""
    t0 = time.time()
    sp = o["stem"]
    kv = o.get("ht_kv", 200)
    lamA = wavelength_A(kv)
    sigma = sigma_per_VA(kv)
    dets = [d for d in sp["dets"] if d.get("in")]
    if not dets:
        raise ValueError("no scanning detector inserted")
    th_max = theta_max_mrad or min(max(d["outer_mrad"] for d in dets), 160.0)
    dx = dx_A or 1 / (2 * (th_max * 1e-3 / lamA) * 1.5)          # bandwidth limit (2/3) above the outer angle
    n1c, n2c = cell.grid(dx)
    V = cell.slice_potentials(n1c, n2c)
    T1 = np.exp(1j * sigma * V)
    # tile the cell so that the probe fits (≥ 2.6 nm each way)
    r1 = max(1, int(math.ceil(26.0 / np.linalg.norm(cell.p[0]))))
    r2 = max(1, int(math.ceil(26.0 / np.linalg.norm(cell.p[1]))))
    T = np.tile(T1, (1, r1, r2))
    n1, n2 = n1c * r1, n2c * r2
    big = _Tiled(cell, r1, r2)
    H, Kk, Kx, Ky = big.kvec(n1, n2)
    K2 = Kx * Kx + Ky * Ky
    kmax = (2 / 3) * min(n1 / 2 * np.linalg.norm(big.q[0]), n2 / 2 * np.linalg.norm(big.q[1]))
    orient = o.get("orient_rad", 0.0)
    tilt = _crystal_frame(o.get("tilt_rad", [0, 0]), orient)
    P = np.exp(-1j * np.pi * lamA * cell.dz * K2 + 2j * np.pi * cell.dz * (Kx * tilt[0] + Ky * tilt[1]))
    P[K2 > kmax * kmax] = 0
    # probe in the crystal frame
    alpha = sp["alpha_mrad"] * 1e-3
    Kxn, Kyn = Kx * 10, Ky * 10                                     # 1/nm
    c, s_ = math.cos(orient), math.sin(orient)
    KX, KY = Kxn * c - Kyn * s_, Kxn * s_ + Kyn * c
    po = dict(lam_nm=lamA / 10, df_nm=sp["df_nm"], Cs_nm=o.get("probe_Cs_nm", o["Cs_nm"]), C5_nm=o.get("probe_C5_nm", o.get("C5_nm", 0.0)), A1_nm=sp.get("A1_nm", 0.0), phiA1=sp.get("phiA", 0.0),
              A2_nm=0.0, phiA2=0.0, tau_mrad=[0, 0], illum_rad=0.0, delta_nm=0.0)
    chi, _ = chi_env(KX, KY, po)
    ap = (np.sqrt(K2) * lamA <= alpha).astype(float)
    probe_k = ap * np.exp(-1j * chi)
    probe_k /= np.sqrt(np.sum(np.abs(probe_k) ** 2))
    # detectors (scattering angle in mrad)
    theta = np.sqrt(K2) * lamA * 1e3
    masks = {d["name"]: ((theta >= d["inner_mrad"]) & (theta < d["outer_mrad"]) & (K2 <= kmax * kmax)).astype(float) for d in dets}
    # scan positions over one cell at Nyquist (probe-limited), fractional coordinates of the cell
    nyq = lamA / (4 * alpha) if alpha > 0 else 0.5
    m1 = max(4, int(math.ceil(np.linalg.norm(cell.p[0]) / nyq)))
    m2 = max(4, int(math.ceil(np.linalg.norm(cell.p[1]) / nyq)))
    F1, F2 = np.meshgrid(np.arange(m1) / m1, np.arange(m2) / m2, indexing="ij")
    pos = np.stack([F1.ravel(), F2.ravel()], -1)                   # fractions of the small cell
    nsl = max(1, int(round(thickness_nm * 10 / cell.dz)))
    sig = {k: np.zeros(len(pos)) for k in masks}
    for b0 in range(0, len(pos), batch):
        pb = pos[b0:b0 + batch]
        # probe centred at (f1 p1 + f2 p2) + middle of the supercell: phase ramp exp(-2πi K·r0)
        ff1 = (pb[:, 0] + r1 // 2) / r1
        ff2 = (pb[:, 1] + r2 // 2) / r2
        ramp = np.exp(-2j * np.pi * (H[None] * ff1[:, None, None] + Kk[None] * ff2[:, None, None]))
        psi = ifft2(probe_k[None] * ramp) * (n1 * n2)
        for s in range(nsl):
            psi = ifft2(fft2(psi * T[s % cell.nslice][None]) * P[None])
        I = np.abs(fft2(psi)) ** 2 / (n1 * n2) ** 2
        for k, mk in masks.items():
            sig[k][b0:b0 + batch] = np.sum(I * mk[None], axis=(1, 2))   # fraction of the probe intensity
        if progress:
            progress(min(0.95, (b0 + batch) / len(pos)))
    # Fourier interpolation of the periodic scan to the output grid (screen frame), with the source-size blur
    field = field_nm or min(sp.get("fov_nm", 4.0), 8.0)
    px = field / n_out
    xs = (np.arange(n_out) - n_out / 2 + 0.5) * px
    Xs, Ys = np.meshgrid(xs, -xs)                                   # screen frame, rows downwards
    srot = o["stem"].get("rot_deg", 0.0) * math.pi / 180
    # screen -> crystal frame (crystal axes at orient to the screen, scan rotated by srot)
    ang = -(orient - srot)
    Xc = (Xs * math.cos(ang) - Ys * math.sin(ang)) * 10             # Å
    Yc = (Xs * math.sin(ang) + Ys * math.cos(ang)) * 10
    inv = np.linalg.inv(cell.p)
    fx = Xc * inv[0, 0] + Yc * inv[1, 0]
    fy = Xc * inv[0, 1] + Yc * inv[1, 1]
    src = sp.get("src_nm", 0.0) * 10
    imgs = {}
    for k, v in sig.items():
        a = v.reshape(m1, m2)
        C = np.fft.fft2(a) / (m1 * m2)
        h = np.fft.fftfreq(m1, 1 / m1)
        l = np.fft.fftfreq(m2, 1 / m2)
        Hh, Ll = np.meshgrid(h, l, indexing="ij")
        Gx = Hh * cell.q[0, 0] + Ll * cell.q[1, 0]
        Gy = Hh * cell.q[0, 1] + Ll * cell.q[1, 1]
        C = C * np.exp(-2 * np.pi ** 2 * src ** 2 * (Gx * Gx + Gy * Gy))
        out = np.zeros_like(fx)
        for (ih, il), cv in np.ndenumerate(C):
            if abs(cv) < 1e-9 * abs(C.flat[0]) + 1e-15:
                continue
            out += np.real(cv * np.exp(2j * np.pi * (Hh[ih, il] * fx + Ll[ih, il] * fy)))
        imgs[k] = out.astype(np.float32)
    return {"images": imgs, "px_nm": px, "field_nm": field, "positions": len(pos), "grid": [n1, n2], "slices": nsl,
            "thickness_nm": nsl * cell.dz / 10, "theta_max_mrad": th_max, "seconds": round(time.time() - t0, 2),
            "note": "elastic multislice (no frozen phonons): HAADF contrast is qualitative"}


class _Tiled:
    """r1 × r2 tiling of a SliceCell (only the 2D lattice is needed)."""

    def __init__(self, cell, r1, r2):
        self.p = np.array([cell.p[0] * r1, cell.p[1] * r2])
        self.q = np.linalg.inv(self.p).T

    def kvec(self, n1, n2):
        h = np.fft.fftfreq(n1, 1 / n1)
        k = np.fft.fftfreq(n2, 1 / n2)
        H, Kk = np.meshgrid(h, k, indexing="ij")
        return H, Kk, H * self.q[0, 0] + Kk * self.q[1, 0], H * self.q[0, 1] + Kk * self.q[1, 1]


# ---------------------------------------------------------------------------------------------- abTEM engine
def abtem_available():
    try:
        import abtem  # noqa: F401
        import ase  # noqa: F401
        return True
    except Exception:
        return False


def to_ase(cell):
    """The supercell as an ase.Atoms with the beam along z, rotated so that the first in-plane vector lies along +x,
    wrapped, and orthogonalised for abTEM when the in-plane cell is oblique. Returns (atoms, theta0) with theta0 the
    rotation (rad) from the crystal frame (e1, e2) to the atoms' x, y."""
    from ase import Atoms
    th0 = math.atan2(cell.p[0, 1], cell.p[0, 0])
    c, s = math.cos(-th0), math.sin(-th0)
    rot = np.array([[c, -s], [s, c]])
    p = cell.p @ rot.T
    pos = []
    for f1, f2, z in cell.pos:
        xy = f1 * p[0] + f2 * p[1]
        pos.append([xy[0], xy[1], z])
    a = Atoms(symbols=cell.el, positions=pos, cell=[[p[0, 0], p[0, 1], 0], [p[1, 0], p[1, 1], 0], [0, 0, cell.L]], pbc=True)
    a.wrap()
    if abs(p[1, 0]) > 1e-6 or p[1, 1] < 0:
        from abtem.atoms import orthogonalize_cell
        a = orthogonalize_cell(a)
        a.wrap()
    return a, th0
