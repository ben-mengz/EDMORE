"""
Wave optics for multiscale specimens: projected potentials of atoms on a window grid, multislice, the objective lens
(the twin's own chi_env from atomistic.py, so the images use exactly the twin's aberrations and coherence), and
periodic amorphous tiles (explicit atoms or a Gaussian random potential with the spectrum of an explicit model).

Grid convention: a Window is an axis-aligned square in the beam frame (nm), n × n pixels of size d, centred at
(cx, cy).  Arrays are indexed [iy, ix] with y increasing with iy (physics orientation; the camera image is flipped
to rows-downwards only at the very end).
"""

import math

import numpy as np

from .. import crystal as cr
from ..atomistic import chi_env
from . import fields as fl

try:
    import scipy.fft as _fft
    _KW = {"workers": -1}
except Exception:                                      # pragma: no cover
    _fft = np.fft
    _KW = {}


def fft2(a):
    return _fft.fft2(a, **_KW)


def ifft2(a):
    return _fft.ifft2(a, **_KW)


def good_size(n):
    n = int(math.ceil(n))
    while True:
        m = n
        for p in (2, 3, 5):
            while m % p == 0:
                m //= p
        if m == 1:
            return n
        n += 1


class Window:
    def __init__(self, cx, cy, n, d):
        self.cx, self.cy, self.n, self.d = float(cx), float(cy), int(n), float(d)

    @property
    def side(self):
        return self.n * self.d

    def coords(self):
        c = (np.arange(self.n) - (self.n - 1) / 2) * self.d
        return self.cx + c, self.cy + c

    def mesh(self):
        x, y = self.coords()
        return np.meshgrid(x, y)                      # X[iy, ix], Y[iy, ix]

    def kgrid(self):
        k = np.fft.fftfreq(self.n, self.d)            # 1/nm
        KX, KY = np.meshgrid(k, k)
        return KX, KY

    def key(self):
        return (round(self.cx, 4), round(self.cy, 4), self.n, round(self.d, 6))

    def __repr__(self):
        return "Window(c=(%.2f, %.2f) nm, %d px × %.4f nm = %.1f nm)" % (self.cx, self.cy, self.n, self.d, self.side)


# ---------------------------------------------------------------------------------------------- potentials
_FE = {}


def _fe_k(el, k2_A, B):
    """Electron scattering factor × Debye-Waller at spatial frequency² k2 (1/Å²)."""
    s2 = k2_A / 4.0
    p = cr.SCAT[el]
    f = np.zeros_like(k2_A)
    for a, b in p:
        f += a * np.exp(-b * s2)
    return f * np.exp(-B * s2)


class PotentialBuilder:
    """Projected potentials of atom sets on one window: cloud-in-cell deposition per element (real FFTs), convolved
    with the four-Gaussian electron scattering factors × Debye-Waller (Kirkland: V(k) = 47.878 V·Å² f_e(k/2) S(k)),
    deconvolved by the deposition kernel.  The kernels are cached per element."""

    def __init__(self, win):
        self.win = win
        n, d = win.n, win.d
        kx = np.fft.rfftfreq(n, d)
        ky = np.fft.fftfreq(n, d)
        KX, KY = np.meshgrid(kx, ky)
        self.k2A = ((KX * KX + KY * KY) / 100.0).astype(np.float32)          # 1/Å²
        sinc = np.sinc(KX * d) * np.sinc(KY * d)
        self.deconv = (1.0 / np.where(np.abs(sinc) > 0.15, sinc * sinc, 0.0225)).astype(np.float32)
        self.scale = cr.K_V / (d * d * 100.0) / 10.0                          # -> V·nm
        self.kern = {}
        self.x0 = win.cx - (n - 1) / 2 * d
        self.y0 = win.cy - (n - 1) / 2 * d

    def kernel(self, el, B):
        key = (el, round(float(B), 2))
        k = self.kern.get(key)
        if k is None:
            k = (_fe_k(el, self.k2A.astype(np.float64), B) * self.deconv * self.scale).astype(np.float32)
            self.kern[key] = k
        return k

    def __call__(self, at):
        n, d = self.win.n, self.win.d
        Vk = None
        if len(at):
            fx = (at.pos[:, 0] - self.x0) / d
            fy = (at.pos[:, 1] - self.y0) / d
            ix = np.floor(fx).astype(np.int64)
            iy = np.floor(fy).astype(np.int64)
            ax, ay = fx - ix, fy - iy
            for el in np.unique(at.el):
                m = at.el == el
                B = float(np.mean(at.B[m]))
                rho = np.zeros(n * n)
                for dxi, dyi, w in ((0, 0, (1 - ax[m]) * (1 - ay[m])), (1, 0, ax[m] * (1 - ay[m])),
                                    (0, 1, (1 - ax[m]) * ay[m]), (1, 1, ax[m] * ay[m])):
                    rho += np.bincount(np.mod(iy[m] + dyi, n) * n + np.mod(ix[m] + dxi, n), weights=w, minlength=n * n)
                F = _fft.rfft2(rho.reshape(n, n).astype(np.float32), **_KW) * self.kernel(el, B)
                Vk = F if Vk is None else Vk + F
        if Vk is None:
            return np.zeros((n, n), np.float32)
        return _fft.irfft2(Vk, s=(n, n), **_KW).astype(np.float32)


def projected_potential(at, win, z_range=None, B_default=0.5, kgrid=None, builder=None):
    """Projected potential (V·nm) of the atoms (beam frame, nm) with z in z_range, sampled on the window."""
    if z_range is not None:
        m = (at.pos[:, 2] >= z_range[0]) & (at.pos[:, 2] < z_range[1])
        at = at.select(m)
    return (builder or PotentialBuilder(win))(at)


class Multislice:
    """Plane-wave multislice through atoms on a window (periodic boundary conditions)."""

    def __init__(self, win, kv, dz=0.2, tilt_mrad=(0.0, 0.0), absorb=0.08):
        self.win, self.kv, self.dz, self.absorb = win, kv, float(dz), absorb
        self.pot = PotentialBuilder(win)
        self.lam = cr.wavelength_A(kv) / 10
        self.sigma = cr.sigma_per_VA(kv) * 10                          # rad / (V nm)
        KX, KY = win.kgrid()
        self.K = (KX, KY)
        K2 = KX * KX + KY * KY
        kmax = (2 / 3) / (2 * win.d)
        tx, ty = tilt_mrad[0] * 1e-3, tilt_mrad[1] * 1e-3
        P = np.exp(-1j * math.pi * self.lam * self.dz * K2 + 2j * math.pi * self.dz * (KX * tx + KY * ty))
        P[K2 > kmax * kmax] = 0
        self.P = P.astype(np.complex64)
        self.kmax = kmax

    def run(self, at, psi=None, progress=None):
        win = self.win
        n = win.n
        if psi is None:
            psi = np.ones((n, n), np.complex64)
        if not len(at):
            return psi
        z0, z1 = float(at.pos[:, 2].min()), float(at.pos[:, 2].max()) + 1e-6
        nsl = max(1, int(math.ceil((z1 - z0) / self.dz)))
        order = np.argsort(at.pos[:, 2])
        at = at.select(order)
        zs = at.pos[:, 2]
        edges = z0 + np.arange(nsl + 1) * self.dz
        idx = np.searchsorted(zs, edges)
        for s in range(nsl):
            a, b = idx[s], idx[s + 1]
            if b > a:
                V = self.pot(at.select(slice(a, b)))
                psi = psi * np.exp(V * np.complex64(1j * self.sigma - self.sigma * self.absorb))
            psi = ifft2(fft2(psi) * self.P).astype(np.complex64)
            if progress and s % 10 == 0:
                progress(s / nsl)
        return psi

    def phase_grating(self, V_proj):
        """Exit wave of a projected potential (V·nm) in the projection approximation."""
        return np.exp((1j * self.sigma) * V_proj * (1 + 1j * self.absorb)).astype(np.complex64)


# ---------------------------------------------------------------------------------------------- objective lens
def ctf_image(psi, win, optics, incoherent=None):
    """Image intensity of the exit wave psi on the window through the twin's objective lens (optics dict as
    returned by the twin page's twinOptics(): defocus, Cs, A1, A2, beam tilt (coma), spatial and temporal coherence
    envelopes, objective aperture).  `incoherent`: additional intensity (unresolved diffracted beams that pass the
    aperture) added after the lens."""
    KX, KY = win.kgrid()
    o = optics
    lam = o["lam_nm"]
    x, env = chi_env(KX, KY, o)
    H = np.exp(-1j * x) * env
    if o.get("obj_in"):
        off = np.array(o.get("obj_off_mrad", [0, 0])) - np.array(o.get("tau_mrad", [0, 0]))
        r = o.get("obj_r_mrad", 10.0)
        H = H * (((KX * lam * 1e3 - off[0]) ** 2 + (KY * lam * 1e3 - off[1]) ** 2) <= r * r)
    img = np.abs(ifft2(fft2(psi) * H)) ** 2
    if incoherent is not None:
        img = img + incoherent
    return img.astype(np.float32)


def focus_levels(win, df_nm, zgrad, k_max, lam_nm, max_levels=32):
    """Defocus across a tilted field of view.  The specimen height along the beam is z = gx·x + gy·y over the window
    (beam frame), so the local defocus is Δf − z.  Returns [(Δf_l, weight map or None)]: images formed at these
    defoci and blended per pixel with the (linear interpolation) weights reproduce the defocus gradient.  The
    defocus step keeps the phase error between neighbouring levels at the highest transferred frequency below π/4
    (Δ ≤ 1 / (4 λ k²)); with a single level the field is effectively flat."""
    gx, gy = zgrad
    rng = (abs(gx) + abs(gy)) * win.side
    tol = 1.0 / (4.0 * lam_nm * max(k_max, 1e-6) ** 2)
    if rng <= tol:
        return [(df_nm, None)]
    L = int(min(max_levels, math.ceil(rng / tol) + 1))
    X, Y = win.mesh()
    dfl = df_nm - (gx * (X - win.cx) + gy * (Y - win.cy))
    lo, hi = float(dfl.min()), float(dfl.max())
    step = (hi - lo) / (L - 1)
    f = (dfl - lo) / step
    return [(lo + l * step, np.clip(1.0 - np.abs(f - l), 0.0, 1.0).astype(np.float32)) for l in range(L)]


def ctf_image_tilted(psi, win, optics, incoherent=None, zgrad=(0.0, 0.0), max_levels=32):
    """ctf_image with the defocus gradient of a tilted specimen (see focus_levels)."""
    k = min(0.5 / win.d, information_limit(optics))
    lv = focus_levels(win, float(optics.get("df_nm", 0.0)), zgrad, k, optics["lam_nm"], max_levels)
    if len(lv) == 1:
        return ctf_image(psi, win, optics, incoherent)
    acc = np.zeros((win.n, win.n), np.float32)
    for df, w in lv:
        acc += w * ctf_image(psi, win, dict(optics, df_nm=df))
    if incoherent is not None:
        acc += incoherent
    return acc


def information_limit(optics):
    """Spatial frequency (1/nm) where the temporal-coherence envelope falls to e^-2 (or the objective aperture)."""
    lam = optics["lam_nm"]
    dl = max(float(optics.get("delta_nm", 5.0)), 0.5)
    k = (4.0 / (math.pi * lam * dl) ** 2) ** 0.25
    if optics.get("obj_in"):
        k = min(k, (optics.get("obj_r_mrad", 10.0) + float(np.hypot(*optics.get("tau_mrad", (0, 0))))) * 1e-3 / lam)
    return k


def delocalisation_nm(optics, k_nm):
    """Image delocalisation |∇χ|/2π at spatial frequency k (nm): λ|Δf|k + Cs λ³ k³."""
    lam = optics["lam_nm"]
    return lam * (abs(optics.get("df_nm", 0)) + optics.get("A1_nm", 0)) * k_nm + optics.get("Cs_nm", 1.2e6) * lam ** 3 * k_nm ** 3


def default_optics(kv=200, df_nm=0.0, Cs_mm=1.2, A1_nm=0.0, phiA1=0.0, A2_nm=0.0, alpha_mrad=0.2, Cc_mm=1.4, dE_eV=0.8,
                   obj_in=False, obj_r_mrad=10.0, tau_mrad=(0.0, 0.0), field_nm=50.0):
    """Optics dict in the twin's format, with the gun energy spread given as FWHM in eV."""
    lam = cr.wavelength_A(kv) / 10
    E = kv * 1e3
    delta = abs(Cc_mm) * 1e6 * dE_eV / (E * math.sqrt(8.0 * math.log(2.0)))
    return {"ht_kv": kv, "lam_nm": lam, "df_nm": float(df_nm), "Cs_nm": Cs_mm * 1e6, "A1_nm": A1_nm, "phiA1": phiA1,
            "A2_nm": A2_nm, "phiA2": 0.0, "tau_mrad": list(tau_mrad), "illum_rad": alpha_mrad * 1e-3, "delta_nm": delta,
            "obj_in": bool(obj_in), "obj_r_mrad": obj_r_mrad, "obj_off_mrad": [0.0, 0.0], "tilt_rad": [0.0, 0.0],
            "orient_rad": 0.0, "field_nm": field_nm, "mode": "img", "stem": {"on": False}}


def scherzer_nm(kv=200, Cs_mm=1.2):
    lam = cr.wavelength_A(kv) / 10
    return -1.2 * math.sqrt(Cs_mm * 1e6 * lam)


# ---------------------------------------------------------------------------------------------- amorphous tiles
class AmorphousTile:
    """Periodic exit-wave tile of an amorphous material (period L nm, nominal thickness t0 nm), on a grid of
    spacing d.  The wave is computed once and reused for any position by periodic continuation; the local thickness
    t(x) of the specimen scales the projected potential (V0 t + √(t/t0) δV), so thickness variations, holes and
    edges need no recomputation.

    mode "atoms": explicit relaxed atoms (amorphous_tile), projected potential of the whole slab (affordable up to
    `atom_budget` atoms); "gauss": Gaussian random potential with the radially averaged power spectrum of an explicit
    6 nm reference model (any size; the statistics - and so Thon rings and diffuse halos - are the same)."""

    def __init__(self, mat, L, t0, d, kv, seed=0, mode="auto", atom_budget=1_500_000, crystallites=None):
        from .structures import amorphous_tile
        self.mat, self.L, self.t0, self.kv, self.seed = mat, float(L), float(t0), kv, seed
        n = good_size(L / d)
        self.n, self.d = n, L / n
        n_atoms = mat.n_total * L * L * t0
        if mode == "auto":
            mode = "atoms" if n_atoms <= atom_budget else "gauss"
        self.mode = mode
        win = Window(L / 2 - self.d / 2, L / 2 - self.d / 2, n, self.d)
        win.cx = (n - 1) / 2 * self.d
        win.cy = (n - 1) / 2 * self.d
        if mode == "atoms":
            at = amorphous_tile(mat, L, t0, seed=seed, crystallites=crystallites)
            self.atoms = at
            V = projected_potential(at, win)
        else:
            self.atoms = None
            V = gaussian_potential(mat, n, self.d, t0, seed=seed, L=self.L)
        self.Vmean = float(V.mean())
        self.dV = (V - self.Vmean).astype(np.float32)                 # V·nm, fluctuation for thickness t0
        self.V0 = self.Vmean / t0                                     # V (mean inner potential of the model)

    def sample(self, x, y):
        """Fluctuation δV (V·nm, for thickness t0) at specimen positions (nm), periodic, bilinear."""
        n, d = self.n, self.d
        fx, fy = np.asarray(x) / d, np.asarray(y) / d
        i, j = np.floor(fx).astype(np.int64), np.floor(fy).astype(np.int64)
        ax, ay = fx - i, fy - j
        i0, j0 = np.mod(i, n), np.mod(j, n)
        i1, j1 = np.mod(i + 1, n), np.mod(j + 1, n)
        D = self.dV
        return (D[j0, i0] * (1 - ax) + D[j0, i1] * ax) * (1 - ay) + (D[j1, i0] * (1 - ax) + D[j1, i1] * ax) * ay

    def roll_to(self, win):
        """δV on a window with the same spacing (exact periodic continuation by integer roll + Fourier sub-pixel shift)."""
        if abs(win.d - self.d) > 1e-9 * self.d:
            X, Y = win.mesh()
            return self.sample(X, Y)
        x0 = win.cx - (win.n - 1) / 2 * win.d
        y0 = win.cy - (win.n - 1) / 2 * win.d
        sx, sy = x0 / self.d, y0 / self.d
        ix, iy = int(math.floor(sx)), int(math.floor(sy))
        D = np.roll(np.roll(self.dV, -ix, axis=1), -iy, axis=0)
        fx, fy = sx - ix, sy - iy
        if fx > 1e-6 or fy > 1e-6:
            k = np.fft.fftfreq(self.n)
            D = np.real(ifft2(fft2(D) * np.exp(2j * math.pi * (k[None, :] * fx + k[:, None] * fy)))).astype(np.float32)
        reps = int(math.ceil(win.n / self.n))
        if reps > 1:
            D = np.tile(D, (reps, reps))
        return D[:win.n, :win.n]


_REF = {}
D_REF = 0.025                                   # nm, sampling of the explicit reference model


def reference_spectrum(mat, seed=0, L=6.0, t=6.0):
    """Power spectrum S(k) (V² nm⁴ per nm of thickness, radially averaged) of the projected-potential fluctuation
    of an explicit amorphous model (L × L × t nm, relaxed atoms).  On a grid of spacing d the variance per Fourier
    mode (normalised by the number of points) is S(k)/d²."""
    from .structures import amorphous_tile
    key = (mat.name, seed)
    if key in _REF:
        return _REF[key]
    d = D_REF
    n = good_size(L / d)
    L = n * d
    at = amorphous_tile(mat, L, t, seed=seed + 991)
    win = Window((n - 1) / 2 * d, (n - 1) / 2 * d, n, d)
    V = projected_potential(at, win)
    F = np.abs(fft2(V - V.mean())) ** 2 / (n * n)
    KX, KY = win.kgrid()
    k = np.hypot(KX, KY).ravel()
    kb = np.linspace(0, k.max(), n // 2 + 1)
    idx = np.digitize(k, kb)
    P = np.bincount(idx, weights=F.ravel(), minlength=len(kb) + 1) / np.maximum(np.bincount(idx, minlength=len(kb) + 1), 1)
    kc = np.r_[0, 0.5 * (kb[1:] + kb[:-1]), kb[-1]]
    P = P[:len(kc)]
    _REF[key] = (kc, P * d * d / t)
    return _REF[key]


def gaussian_potential(mat, n, d, t, seed=0, L=None):
    """Periodic Gaussian random projected potential (V·nm) of an amorphous film of thickness t on an n × n grid of
    spacing d (period L = n d).  The Fourier coefficients are hashed from their integer frequencies (h, k) = K·L, so
    the same tile sampled more coarsely is the same field, only band-limited."""
    kc, S = reference_spectrum(mat)
    L = n * d if L is None else L
    win = Window(0, 0, n, d)
    KX, KY = win.kgrid()
    k = np.hypot(KX, KY)
    Pk = np.interp(k, kc, S, right=0.0) * t / (d * d)
    Pk[0, 0] = 0.0
    h = np.rint(KX * L).astype(np.int64)
    kk = np.rint(KY * L).astype(np.int64)
    base = int(fl.hash_u64(seed, fl.str_key(mat.name), int(round(L * 1000))))
    zr, zi = fl.normal_pair(base, h, kk)
    Z = (zr + 1j * zi) / math.sqrt(2)
    V = np.real(ifft2(Z * np.sqrt(Pk) * n)) * math.sqrt(2)
    return (V + mat.V0 * t).astype(np.float32)


def amorphous_halo(mat, k_nm):
    """Kinematic diffuse scattering (∝ S(k), per nm thickness) of an amorphous material versus k (1/nm)."""
    kc, S = reference_spectrum(mat)
    return np.interp(k_nm, kc, S, right=0.0)
