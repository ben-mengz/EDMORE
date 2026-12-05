"""
aberrations.py - wave-aberration basis shared by RaySim and WaveSim
=====================================================================

Krivanek notation (as used by NXcorrector_cs / NXaberration):

    W(w) = Re{ sum_{n,m} C_{n,m} conj(w)^((n+1+m)/2) w^((n+1-m)/2) / (n+1) },   w = theta_x + i theta_y

with complex coefficients C_{n,m} = a + i b ("_a" and "_b" components), n =
order (0..7), m = multiplicity (n+1-m even).  W is in metres, theta in rad;
the geometric ray error in the object plane is grad_theta W.  The wave in
the angular (reciprocal) representation is psi(k) = A(k) exp(-2 pi i
W(lambda k) / lambda).

Haider/Rose names: C1 = C10, A1 = C12, B2 = C21/3, A2 = C23, C3 = C30,
S3 = C32/4, A3 = C34, B4 = C41/4, D4 = C43/4, A4 = C45, C5 = C50,
S5 = C52/6, R5 = C54/6, A5 = C56.
"""
from __future__ import annotations

from typing import Dict, List, Tuple

import numpy as np

# (n, m) terms up to 5th order (+ image shift n = 0)
TERMS = [(0, 1), (1, 0), (1, 2), (2, 1), (2, 3), (3, 0), (3, 2), (3, 4), (4, 1), (4, 3), (4, 5),
         (5, 0), (5, 2), (5, 4), (5, 6)]
HAIDER = {(1, 0): ("C1", 1), (1, 2): ("A1", 1), (2, 1): ("B2", 3), (2, 3): ("A2", 1), (3, 0): ("C3", 1),
          (3, 2): ("S3", 4), (3, 4): ("A3", 1), (4, 1): ("B4", 4), (4, 3): ("D4", 4), (4, 5): ("A4", 1),
          (5, 0): ("C5", 1), (5, 2): ("S5", 6), (5, 4): ("R5", 6), (5, 6): ("A5", 1), (0, 1): ("S", 1)}


def term_names(max_order: int = 5) -> List[str]:
    out = []
    for n, m in TERMS:
        if n > max_order:
            continue
        out.append(f"C{n}{m}_a")
        if m > 0:
            out.append(f"C{n}{m}_b")
    return out


def _parts(n, m, tx, ty):
    """Return (W, dW/dtx, dW/dty) for the unit real (a) and imaginary (b) coefficient."""
    w = tx + 1j * ty
    wc = np.conj(w)
    p = (n + 1 + m) // 2          # power of conj(w)
    q = (n + 1 - m) // 2          # power of w
    Z = wc ** p * w ** q / (n + 1)
    dZdw = (q * wc ** p * w ** (q - 1) if q > 0 else 0 * w) / (n + 1)
    dZdwc = (p * wc ** (p - 1) * w ** q if p > 0 else 0 * w) / (n + 1)
    Zx = dZdw + dZdwc
    Zy = 1j * (dZdw - dZdwc)
    # coefficient a (real):  Re(a Z);   coefficient b:  Re(i b Z) = -b Im(Z)
    a = (Z.real, Zx.real, Zy.real)
    b = (-Z.imag, -Zx.imag, -Zy.imag)
    return a, b


def basis(tx, ty, max_order: int = 5):
    """Lists (names, W, gx, gy) of basis functions."""
    names, F, GX, GY = [], [], [], []
    for n, m in TERMS:
        if n > max_order:
            continue
        a, b = _parts(n, m, tx, ty)
        names.append(f"C{n}{m}_a"); F.append(a[0]); GX.append(a[1]); GY.append(a[2])
        if m > 0:
            names.append(f"C{n}{m}_b"); F.append(b[0]); GX.append(b[1]); GY.append(b[2])
    return names, F, GX, GY


def W_eval(coef: Dict[str, float], tx, ty, max_order: int = 5):
    names, F, _, _ = basis(np.asarray(tx, float), np.asarray(ty, float), max_order)
    return sum(coef.get(n, 0.0) * f for n, f in zip(names, F))


def grad_eval(coef: Dict[str, float], tx, ty, max_order: int = 5):
    names, _, GX, GY = basis(np.asarray(tx, float), np.asarray(ty, float), max_order)
    gx = sum(coef.get(n, 0.0) * g for n, g in zip(names, GX))
    gy = sum(coef.get(n, 0.0) * g for n, g in zip(names, GY))
    return gx, gy


def fit(theta: np.ndarray, dxy: np.ndarray, max_order: int = 5, exclude=()) -> Tuple[Dict[str, float], float]:
    """Least-squares fit of grad W(theta) = dxy.  theta, dxy: (N, 2).
    Columns are scaled for conditioning.  Returns (coefficients, rms residual)."""
    names, _, GX, GY = basis(theta[:, 0], theta[:, 1], max_order)
    keep = [i for i, n in enumerate(names) if n not in exclude]
    A = np.vstack([np.concatenate([GX[i], GY[i]]) for i in keep]).T
    b = np.concatenate([dxy[:, 0], dxy[:, 1]])
    s = np.linalg.norm(A, axis=0)
    s[s == 0] = 1
    c, *_ = np.linalg.lstsq(A / s, b, rcond=None)
    c = c / s
    res = b - A @ c
    return {names[i]: float(v) for i, v in zip(keep, c)}, float(np.sqrt(np.mean(res ** 2)))


def to_haider(coef: Dict[str, float]) -> Dict[str, Tuple[float, float]]:
    """Krivanek C_nm (a, b) -> Haider names: {name: (magnitude, angle_rad)} with
    the Haider scaling (B2 = C21/3 ...).  The angle is the azimuth of the
    m-fold symmetric term (arg(C)/m)."""
    out = {}
    for (n, m), (h, s) in HAIDER.items():
        a = coef.get(f"C{n}{m}_a")
        if a is None:
            continue
        b = coef.get(f"C{n}{m}_b", 0.0)
        mag = np.hypot(a, b) / s
        ang = np.arctan2(b, a) / m if m > 0 else 0.0
        out[h] = (float(mag) if m > 0 else float(a / s), float(ang))
    return out


def table(coef: Dict[str, float], wavelength: float = None) -> str:
    """Human-readable aberration table (Haider names, SI prefixes)."""
    def fmt(v):
        av = abs(v)
        for f, u in ((1, "m"), (1e-3, "mm"), (1e-6, "um"), (1e-9, "nm"), (1e-12, "pm")):
            if av >= f:
                return f"{v / f:9.4g} {u}"
        return f"{v:9.3g} m"
    rows = []
    for h, (mag, ang) in to_haider(coef).items():
        rows.append(f"  {h:3s} {fmt(mag)}" + (f"  @ {np.degrees(ang):7.2f} deg" if h not in ("C1", "C3", "C5") else ""))
    return "\n".join(rows)
