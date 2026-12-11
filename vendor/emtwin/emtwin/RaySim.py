"""
RaySim - Runge-Kutta ray tracing through a configured electron-optical column
=================================================================================

Physics (TEMGYM Advanced, Landers et al., Ultramicroscopy 250 (2023) 113738,
extended):

* **Fields** are third-order (Laplace-series) off-axis expansions of analytic
  axial models, exactly as in TEMGYM's ``AnalyticalLaplace``:

  - magnetic round lens: Glaser bell field B(z) = B0 / (1 + ((z-zc)/a)^2)
    (``RoundLensFieldCart(GlaserBellField)``), with arbitrary lateral shift
    and tilt of the lens axis (field evaluated in the lens frame and rotated
    back), tail window +-K a;
  - electrostatic potential: sum of tanh steps
    U(z) = U0 + sum_k dU_k (1 + tanh((z - z_k)/d_k)) / 2 (gun lens, einzel
    lenses, beam booster, accelerator), phi = U - r^2 U''/4 + r^4 U''''/64
    (``RoundLensFieldCartE``);
  - magnetic multipoles of order m (dipole deflectors, quadrupole
    stigmators, hexapoles of the Cs corrector, octupoles, ...):
    B_y + i B_x = C (x + i y)^(m-1) g(z) with a flat-top tanh profile g(z);
  - Wien filter (monochromator): crossed homogeneous E and B fields with
    E = v0 B (balanced for the nominal electron energy), flat-top profile;
  - thin elements: circular apertures, slits (energy-selecting slits),
    dispersive prisms (unfolded energy filter: energy dependent kick +
    focusing), ideal thin lenses.

* **Equations of motion**: full relativistic trajectory equations with z as
  independent variable (paper eq. 13 in the fixed frame, magnetic +
  electrostatic), per-ray energy deviation dE (chromatic effects, energy
  filtering are automatic).

* **Integrator**: adaptive embedded Dormand-Prince 5(4) with PI step-size
  control and FSAL (``method='dopri5'``, default), classical RK4
  (``'rk4'``) or TEMGYM's Euler-Cromer (``'euler'``, for comparison), in
  numba-parallel kernels.  Outside all field regions rays drift exactly in
  straight lines (as in TEMGYM).

* **Design / first order**: the rotation-free paraxial ray equation in the
  Larmor frame (paper eq. 7, relativistic and with electrostatic terms) is
  used to solve the excitation conditions of the configuration
  (``focus``, ``crossover``, ``parallel``, ``focal_length``).

* **Analysis**: transfer matrices (kinetic and canonical), wave aberrations
  (Krivanek C_nm up to 5th order, object referred), Cs / Cc, magnification
  and image rotation, Cs-corrector tuning, energy filtering statistics.
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np
from numba import njit, prange
from scipy.optimize import brentq

from . import aberrations as ab
from .MicroscopeBuilder import Microscope, Element

# ----------------------------------------------------------------------------
# constants
# ----------------------------------------------------------------------------
Q_E = 1.602176634e-19
M_E = 9.1093837015e-31
C_L = 299792458.0
H_PL = 6.62607015e-34
EPS = Q_E / (2 * M_E * C_L ** 2)          # 1/V
ETA = math.sqrt(Q_E / (2 * M_E))
MU0 = 4e-7 * math.pi


def phi_hat(phi):
    return phi * (1.0 + EPS * phi)


def wavelength(phi):
    """Electron wavelength [m] for kinetic energy e*phi."""
    return H_PL / math.sqrt(2 * M_E * Q_E * phi_hat(phi))


def velocity(phi):
    return 2 * ETA * math.sqrt(phi_hat(phi)) / (1 + 2 * EPS * phi)


# ----------------------------------------------------------------------------
# event (thin element) codes
# ----------------------------------------------------------------------------
EV_RECORD, EV_APERTURE, EV_SLIT, EV_KICK, EV_LENS = 0, 1, 2, 3, 4


# ============================================================================
# numba field kernels
# ============================================================================
@njit(cache=True, fastmath=True, error_model="numpy")
def _glaser_local(X, Y, s, a, B0, K):
    a2 = a * a
    D = a2 + s * s
    r2 = X * X + Y * Y
    gK = 1.0 / (1.0 + K * K)
    Bn = B0 / (1.0 - gK)
    B1 = -2.0 * a2 * s / (D * D)
    B2 = a2 * (6.0 * s * s - 2.0 * a2) / (D * D * D)
    B3 = 24.0 * a2 * s * (a2 - s * s) / (D * D * D * D)
    Bz = Bn * (a2 / D - gK - 0.25 * r2 * B2)
    Br = Bn * (-0.5 * B1 + r2 * B3 / 16.0)
    return X * Br, Y * Br, Bz


@njit(cache=True, fastmath=True, error_model="numpy")
def _round_field(x, y, z, row):
    """row = [zc, a, B0, cx, cy, K, R00..R22, tilted]."""
    if row[2] == 0.0:
        return 0.0, 0.0, 0.0
    dx = x - row[3]
    dy = y - row[4]
    dz = z - row[0]
    if row[15] == 0.0:
        if abs(dz) >= row[5] * row[1]:
            return 0.0, 0.0, 0.0
        return _glaser_local(dx, dy, dz, row[1], row[2], row[5])
    X = row[6] * dx + row[9] * dy + row[12] * dz
    Y = row[7] * dx + row[10] * dy + row[13] * dz
    S = row[8] * dx + row[11] * dy + row[14] * dz
    if abs(S) >= row[5] * row[1]:
        return 0.0, 0.0, 0.0
    bx, by, bz = _glaser_local(X, Y, S, row[1], row[2], row[5])
    return (row[6] * bx + row[7] * by + row[8] * bz,
            row[9] * bx + row[10] * by + row[11] * bz,
            row[12] * bx + row[13] * by + row[14] * bz)


@njit(cache=True, fastmath=True, error_model="numpy")
def _axial_U(z, phi0, steps):
    """Axial potential and derivatives U, U', U'', U''', U''''."""
    U0 = phi0
    U1 = 0.0
    U2 = 0.0
    U3 = 0.0
    U4 = 0.0
    for k in range(steps.shape[0]):
        d = steps[k, 1]
        u = (z - steps[k, 0]) / d
        dU = steps[k, 2]
        if u >= steps[k, 3]:
            U0 += dU
        elif u > -steps[k, 3]:
            T = math.tanh(u)
            s2 = 1.0 - T * T
            U0 += dU * 0.5 * (1.0 + T)
            U1 += dU * 0.5 * s2 / d
            U2 += dU * (-T * s2) / (d * d)
            U3 += dU * s2 * (3.0 * T * T - 1.0) / (d * d * d)
            U4 += dU * 4.0 * T * s2 * (2.0 - 3.0 * T * T) / (d * d * d * d)
    return U0, U1, U2, U3, U4


@njit(cache=True, fastmath=True, error_model="numpy")
def _flat_top(z, z1, z2, d):
    t1 = math.tanh((z - z1) / d)
    t2 = math.tanh((z - z2) / d)
    g = 0.5 * (t1 - t2)
    gp = 0.5 * ((1.0 - t1 * t1) - (1.0 - t2 * t2)) / d
    return g, gp


@njit(cache=True, fastmath=True, error_model="numpy")
def _wien_kx(U, e, b):
    """Focusing strength K_x (x'' = -K_x x) of balanced homogeneous crossed fields e = v b
    in the dispersion direction (relativistic; non-relativistic limit eta^2 b^2 / U)."""
    ph = U * (1.0 + EPS * U)
    php = 1.0 + 2.0 * EPS * U
    dce = (2.0 * EPS * ph - php * php) / (2.0 * ph * ph)
    dcm = -ETA * php / (2.0 * ph * math.sqrt(ph))
    return -(dce * e * e - dcm * e * b)


@njit(cache=True, fastmath=True, error_model="numpy")
def _fields(x, y, z, rounds, phi0, steps, multis, wiens):
    """Bx, By, Bz, phi, dphi/dx, dphi/dy, dphi/dz at (x, y, z) (phi = kinetic
    potential of a nominal electron)."""
    Bx = 0.0
    By = 0.0
    Bz = 0.0
    for i in range(rounds.shape[0]):
        bx, by, bz = _round_field(x, y, z, rounds[i])
        Bx += bx
        By += by
        Bz += bz
    for i in range(multis.shape[0]):
        z1 = multis[i, 0]
        z2 = multis[i, 1]
        d = multis[i, 2]
        K = multis[i, 8]
        if z < z1 - K * d or z > z2 + K * d:
            continue
        g, gp = _flat_top(z, z1, z2, d)
        m = int(multis[i, 3])
        wr = x - multis[i, 6]
        wi = y - multis[i, 7]
        # w^(m-1)
        pr = 1.0
        pi = 0.0
        for _ in range(m - 1):
            tr = pr * wr - pi * wi
            pi = pr * wi + pi * wr
            pr = tr
        fr = (multis[i, 4] * pr - multis[i, 5] * pi) * g
        fi = (multis[i, 4] * pi + multis[i, 5] * pr) * g
        By += fr
        Bx += fi
    U0, U1, U2, U3, U4 = _axial_U(z, phi0, steps)
    r2 = x * x + y * y
    phi = U0 - 0.25 * r2 * U2 + r2 * r2 * U4 / 64.0
    gr = -0.5 * U2 + r2 * U4 / 16.0
    px = x * gr
    py = y * gr
    pz = U1 - 0.25 * r2 * U3
    for i in range(wiens.shape[0]):
        z1 = wiens[i, 0]
        z2 = wiens[i, 1]
        d = wiens[i, 2]
        if z < z1 - 8.0 * d or z > z2 + 8.0 * d:
            continue
        g, gp = _flat_top(z, z1, z2, d)
        B0 = wiens[i, 3]
        c = wiens[i, 4]
        s = wiens[i, 5]
        phh = U0 * (1.0 + EPS * U0)
        v0 = 2.0 * ETA * math.sqrt(phh) / (1.0 + 2.0 * EPS * U0)
        E0 = v0 * B0
        Bx += -B0 * g * s
        By += B0 * g * c
        u = x * c + y * s
        phi += -E0 * g * u
        px += -E0 * g * c
        py += -E0 * g * s
        pz += -E0 * gp * u
        if wiens[i, 6] != 0.0:
            # stigmatic Wien filter: magnetic quadrupole G(z) = K_x / (2 cm) cancelling half of the
            # dispersion-direction focusing K_x of the homogeneous fields (-> round focusing K_x/2)
            Kx = _wien_kx(U0, E0 * g, B0 * g)
            G = Kx / (2.0 * ETA / math.sqrt(phh))
            uu = x * c + y * s
            vv = -x * s + y * c
            bu = G * vv
            bv = G * uu
            Bx += bu * c - bv * s
            By += bu * s + bv * c
    return Bx, By, Bz, phi, px, py, pz


@njit(cache=True, fastmath=True, error_model="numpy")
def _deriv(z, x, y, xp, yp, dE, rounds, phi0, steps, multis, wiens):
    Bx, By, Bz, phi, px, py, pz = _fields(x, y, z, rounds, phi0, steps, multis, wiens)
    phi += dE
    if phi <= 0.0:
        phi = 1e-6                      # reflected electron (mirror) - avoid NaN; such rays are flagged
    ph = phi * (1.0 + EPS * phi)
    gs = 1.0 + 2.0 * EPS * phi
    rho2 = 1.0 + xp * xp + yp * yp
    rho = math.sqrt(rho2)
    ce = rho2 / (2.0 * ph) * gs
    cm = ETA * rho / math.sqrt(ph)
    xpp = ce * (px - xp * pz) + cm * ((1.0 + xp * xp) * By - yp * Bz - xp * yp * Bx)
    ypp = ce * (py - yp * pz) + cm * (-(1.0 + yp * yp) * Bx + xp * Bz + xp * yp * By)
    return xpp, ypp


# Dormand-Prince 5(4)
_A21 = 1.0 / 5.0
_A31, _A32 = 3.0 / 40.0, 9.0 / 40.0
_A41, _A42, _A43 = 44.0 / 45.0, -56.0 / 15.0, 32.0 / 9.0
_A51, _A52, _A53, _A54 = 19372.0 / 6561.0, -25360.0 / 2187.0, 64448.0 / 6561.0, -212.0 / 729.0
_A61, _A62, _A63, _A64, _A65 = 9017.0 / 3168.0, -355.0 / 33.0, 46732.0 / 5247.0, 49.0 / 176.0, -5103.0 / 18656.0
_B1, _B3, _B4, _B5, _B6 = 35.0 / 384.0, 500.0 / 1113.0, 125.0 / 192.0, -2187.0 / 6784.0, 11.0 / 84.0
_E1, _E3, _E4, _E5, _E6, _E7 = (71.0 / 57600.0, -71.0 / 16695.0, 71.0 / 1920.0, -17253.0 / 339200.0,
                                22.0 / 525.0, -1.0 / 40.0)
_C2, _C3, _C4, _C5 = 0.2, 0.3, 0.8, 8.0 / 9.0


@njit(cache=True, error_model="numpy")
def _lost(x, lim):
    """|x| >= lim, or not a finite number. Compiled without fastmath: under fastmath the compiler may assume that no
    value is NaN or infinite and drop the test (a lost ray then kept the step control busy for ever on macOS arm64)."""
    return not (abs(x) < lim)


DP_MAX_IT = 200000                 # step attempts per segment; a ray that needs more is lost (rays here need < 10^4)


@njit(cache=True, fastmath=True, error_model="numpy")
def _dp_segment(z, zend, s, dE, hmax, hst, rtol, atol_x, atol_v, rounds, phi0, steps, multis, wiens):
    """Adaptive DP5(4) from z to zend (zend > z) with max step hmax.  hst[0] carries
    the step size between calls.  Returns number of accepted steps."""
    k1 = np.empty(4)
    k2 = np.empty(4)
    k3 = np.empty(4)
    k4 = np.empty(4)
    k5 = np.empty(4)
    k6 = np.empty(4)
    k7 = np.empty(4)
    t = np.empty(4)
    y5 = np.empty(4)
    h = hst[0]
    if h <= 0.0 or h > hmax:
        h = hmax
    a, b = _deriv(z, s[0], s[1], s[2], s[3], dE, rounds, phi0, steps, multis, wiens)
    k1[0] = s[2]; k1[1] = s[3]; k1[2] = a; k1[3] = b
    err_old = 1e-4
    nacc = 0
    it = 0
    while zend - z > 1e-14 * (1.0 + abs(z)):
        it += 1
        if it > DP_MAX_IT:                         # stuck: the ray is lost (the caller stops it)
            s[0] = np.nan
            break
        if z + h > zend:
            h = zend - z
        for i in range(4):
            t[i] = s[i] + h * _A21 * k1[i]
        a, b = _deriv(z + _C2 * h, t[0], t[1], t[2], t[3], dE, rounds, phi0, steps, multis, wiens)
        k2[0] = t[2]; k2[1] = t[3]; k2[2] = a; k2[3] = b
        for i in range(4):
            t[i] = s[i] + h * (_A31 * k1[i] + _A32 * k2[i])
        a, b = _deriv(z + _C3 * h, t[0], t[1], t[2], t[3], dE, rounds, phi0, steps, multis, wiens)
        k3[0] = t[2]; k3[1] = t[3]; k3[2] = a; k3[3] = b
        for i in range(4):
            t[i] = s[i] + h * (_A41 * k1[i] + _A42 * k2[i] + _A43 * k3[i])
        a, b = _deriv(z + _C4 * h, t[0], t[1], t[2], t[3], dE, rounds, phi0, steps, multis, wiens)
        k4[0] = t[2]; k4[1] = t[3]; k4[2] = a; k4[3] = b
        for i in range(4):
            t[i] = s[i] + h * (_A51 * k1[i] + _A52 * k2[i] + _A53 * k3[i] + _A54 * k4[i])
        a, b = _deriv(z + _C5 * h, t[0], t[1], t[2], t[3], dE, rounds, phi0, steps, multis, wiens)
        k5[0] = t[2]; k5[1] = t[3]; k5[2] = a; k5[3] = b
        for i in range(4):
            t[i] = s[i] + h * (_A61 * k1[i] + _A62 * k2[i] + _A63 * k3[i] + _A64 * k4[i] + _A65 * k5[i])
        a, b = _deriv(z + h, t[0], t[1], t[2], t[3], dE, rounds, phi0, steps, multis, wiens)
        k6[0] = t[2]; k6[1] = t[3]; k6[2] = a; k6[3] = b
        for i in range(4):
            y5[i] = s[i] + h * (_B1 * k1[i] + _B3 * k3[i] + _B4 * k4[i] + _B5 * k5[i] + _B6 * k6[i])
        a, b = _deriv(z + h, y5[0], y5[1], y5[2], y5[3], dE, rounds, phi0, steps, multis, wiens)
        k7[0] = y5[2]; k7[1] = y5[3]; k7[2] = a; k7[3] = b
        err = 0.0
        for i in range(4):
            e = h * (_E1 * k1[i] + _E3 * k3[i] + _E4 * k4[i] + _E5 * k5[i] + _E6 * k6[i] + _E7 * k7[i])
            at = atol_x if i < 2 else atol_v
            sc = at + rtol * max(abs(s[i]), abs(y5[i]))
            err += (e / sc) * (e / sc)
        err = math.sqrt(err / 4.0)
        if _lost(err, 1e300):                      # NaN / inf: the ray left the field region (lost)
            s[0] = np.nan
            break
        if err <= 1.0:
            z += h
            for i in range(4):
                s[i] = y5[i]
                k1[i] = k7[i]
            nacc += 1
            # far outside the column (1000 x the limits trace_kernel checks after each segment): it cannot come back
            if _lost(s[0], 1e3) or _lost(s[1], 1e3) or _lost(s[2], 1e4) or _lost(s[3], 1e4):
                s[0] = np.nan
                break
            if err == 0.0:
                fac = 5.0
            else:
                fac = 0.9 * err ** (-0.14) * err_old ** 0.08
                fac = min(5.0, max(0.2, fac))
            err_old = max(err, 1e-4)
            hn = min(h * fac, hmax)
            if zend - z > 1e-14 * (1.0 + abs(z)):
                hst[0] = hn
            h = hn
        else:
            h = h * max(0.2, 0.9 * err ** (-0.2))
            if h < 1e-15:
                h = 1e-15
    return nacc


@njit(cache=True, fastmath=True, error_model="numpy")
def _rk4_segment(z, zend, s, dE, hmax, rounds, phi0, steps, multis, wiens, euler):
    n = int(math.ceil((zend - z) / hmax - 1e-9))
    if n < 1:
        n = 1
    h = (zend - z) / n
    for _ in range(n):
        x, y, xp, yp = s[0], s[1], s[2], s[3]
        a1, b1 = _deriv(z, x, y, xp, yp, dE, rounds, phi0, steps, multis, wiens)
        if euler:
            s[2] += a1 * h
            s[3] += b1 * h
            s[0] += s[2] * h
            s[1] += s[3] * h
            z += h
            continue
        x2, y2, xp2, yp2 = x + 0.5 * h * xp, y + 0.5 * h * yp, xp + 0.5 * h * a1, yp + 0.5 * h * b1
        a2, b2 = _deriv(z + 0.5 * h, x2, y2, xp2, yp2, dE, rounds, phi0, steps, multis, wiens)
        x3, y3, xp3, yp3 = x + 0.5 * h * xp2, y + 0.5 * h * yp2, xp + 0.5 * h * a2, yp + 0.5 * h * b2
        a3, b3 = _deriv(z + 0.5 * h, x3, y3, xp3, yp3, dE, rounds, phi0, steps, multis, wiens)
        x4, y4, xp4, yp4 = x + h * xp3, y + h * yp3, xp + h * a3, yp + h * b3
        a4, b4 = _deriv(z + h, x4, y4, xp4, yp4, dE, rounds, phi0, steps, multis, wiens)
        s[0] = x + h / 6.0 * (xp + 2 * xp2 + 2 * xp3 + xp4)
        s[1] = y + h / 6.0 * (yp + 2 * yp2 + 2 * yp3 + yp4)
        s[2] = xp + h / 6.0 * (a1 + 2 * a2 + 2 * a3 + a4)
        s[3] = yp + h / 6.0 * (b1 + 2 * b2 + 2 * b3 + b4)
        z += h
    return n


@njit(cache=True, parallel=True, error_model="numpy")
def trace_kernel(states, dE, z0, events, intervals, rounds, phi0, steps, multis, wiens,
                 method, rtol, atol_x, atol_v, use_apertures):
    """Trace N rays (states (N,4) = x, y, x', y' at z0; dE (N,) energy deviation
    [eV]) through the column.  ``events`` (M, 8) = [z, type, p1..p6] sorted
    by z (all >= z0); ``intervals`` (K, 3) = [z_start, z_end, h_max] field
    regions.  Returns out (M, N, 4) states at the events and alive (M, N).
    method: 0 dopri5, 1 rk4, 2 euler-cromer."""
    N = states.shape[0]
    M = events.shape[0]
    out = np.full((M, N, 4), np.nan)
    alive = np.zeros((M, N), dtype=np.bool_)
    nsteps = np.zeros(N, dtype=np.int64)
    for n in prange(N):
        s = np.empty(4)
        hst = np.zeros(1)
        for i in range(4):
            s[i] = states[n, i]
        z = z0
        ok = True
        cnt = 0
        for m in range(M):
            zt = events[m, 0]
            while ok and z < zt - 1e-15:
                h0 = 1e30
                nxt = zt
                for k in range(intervals.shape[0]):
                    if intervals[k, 0] <= z < intervals[k, 1]:
                        if intervals[k, 2] < h0:
                            h0 = intervals[k, 2]
                        if intervals[k, 1] < nxt:
                            nxt = intervals[k, 1]
                    elif z < intervals[k, 0] < nxt:
                        nxt = intervals[k, 0]
                if h0 > 1e29:
                    dz = nxt - z
                    s[0] += s[2] * dz
                    s[1] += s[3] * dz
                else:
                    if method == 0:
                        cnt += _dp_segment(z, nxt, s, dE[n], h0, hst, rtol, atol_x, atol_v,
                                           rounds, phi0, steps, multis, wiens)
                    else:
                        cnt += _rk4_segment(z, nxt, s, dE[n], h0, rounds, phi0, steps, multis, wiens,
                                            method == 2)
                z = nxt
                if not (abs(s[0]) < 1.0 and abs(s[1]) < 1.0 and abs(s[2]) < 10.0 and abs(s[3]) < 10.0):
                    ok = False
            if not ok:
                break
            typ = int(events[m, 1])
            if typ == 1 and use_apertures:
                dx = s[0] - events[m, 3]
                dy = s[1] - events[m, 4]
                if dx * dx + dy * dy > events[m, 2] * events[m, 2]:
                    ok = False
            elif typ == 2 and use_apertures:
                dx = s[0] - events[m, 4]
                dy = s[1] - events[m, 5]
                c = math.cos(events[m, 6])
                sn = math.sin(events[m, 6])
                u = c * dx + sn * dy
                v = -sn * dx + c * dy
                if abs(u) > events[m, 2] or abs(v) > events[m, 3]:
                    ok = False
            elif typ == 3:
                s[2] += events[m, 2] * dE[n]
                s[3] += events[m, 3] * dE[n]
            elif typ == 4:
                s[2] -= (s[0] - events[m, 3]) * events[m, 2]
                s[3] -= (s[1] - events[m, 4]) * events[m, 2]
            for i in range(4):
                out[m, n, i] = s[i]
            alive[m, n] = ok
            if not ok:
                break
        nsteps[n] = cnt
    return out, alive, nsteps


# ----------------------------------------------------------------------------
# paraxial ray equation in the Larmor frame (design solver)
# ----------------------------------------------------------------------------
@njit(cache=True, fastmath=True, error_model="numpy")
def _axial_B(z, rounds):
    B = 0.0
    for i in range(rounds.shape[0]):
        if rounds[i, 2] == 0.0:
            continue
        s = z - rounds[i, 0]
        a = rounds[i, 1]
        K = rounds[i, 5]
        if abs(s) >= K * a:
            continue
        gK = 1.0 / (1.0 + K * K)
        B += rounds[i, 2] / (1.0 - gK) * (a * a / (a * a + s * s) - gK)
    return B


@njit(cache=True, fastmath=True, error_model="numpy")
def _par_rhs(z, r, rp, dE, rounds, phi0, steps, wiens):
    U, U1, U2, U3, U4 = _axial_U(z, phi0, steps)
    Kw = 0.0
    for i in range(wiens.shape[0]):
        d = wiens[i, 2]
        if z < wiens[i, 0] - 8.0 * d or z > wiens[i, 1] + 8.0 * d:
            continue
        g, gp = _flat_top(z, wiens[i, 0], wiens[i, 1], d)
        phh = U * (1.0 + EPS * U)
        v0 = 2.0 * ETA * math.sqrt(phh) / (1.0 + 2.0 * EPS * U)
        # (stigmatic) Wien filter acts as a round lens with K_x / 2
        Kw += 0.5 * _wien_kx(U, v0 * wiens[i, 3] * g, wiens[i, 3] * g)
    U += dE
    B = _axial_B(z, rounds)
    ph = U * (1.0 + EPS * U)
    gs = 1.0 + 2.0 * EPS * U
    return -gs * U1 / (2.0 * ph) * rp - (gs * U2 / (4.0 * ph) + ETA * ETA * B * B / (4.0 * ph) + Kw) * r


@njit(cache=True, fastmath=True, error_model="numpy")
def paraxial_kernel(r0, rp0, z0, zs, lens_ev, intervals, dE, rounds, phi0, steps, wiens):
    """Integrate the paraxial ray (Larmor frame) from z0 through the sorted
    output planes zs.  ``lens_ev`` (L, 2) = [z, power] ideal thin lenses.
    Returns (r, r', larmor_angle) at each output plane."""
    M = zs.shape[0]
    out = np.empty((M, 3))
    r = r0
    rp = rp0
    th = 0.0
    z = z0
    li = 0
    while li < lens_ev.shape[0] and lens_ev[li, 0] < z0:
        li += 1
    for m in range(M):
        zt = zs[m]
        while z < zt - 1e-15:
            h0 = 1e30
            nxt = zt
            for k in range(intervals.shape[0]):
                if intervals[k, 0] <= z < intervals[k, 1]:
                    if intervals[k, 2] < h0:
                        h0 = intervals[k, 2]
                    if intervals[k, 1] < nxt:
                        nxt = intervals[k, 1]
                elif z < intervals[k, 0] < nxt:
                    nxt = intervals[k, 0]
            if li < lens_ev.shape[0] and lens_ev[li, 0] < nxt:
                nxt = lens_ev[li, 0]
            if h0 > 1e29:
                r += rp * (nxt - z)
            else:
                n = int(math.ceil((nxt - z) / h0 - 1e-9))
                if n < 1:
                    n = 1
                h = (nxt - z) / n
                for _ in range(n):
                    k1r = rp
                    k1v = _par_rhs(z, r, rp, dE, rounds, phi0, steps, wiens)
                    k2r = rp + 0.5 * h * k1v
                    k2v = _par_rhs(z + 0.5 * h, r + 0.5 * h * k1r, rp + 0.5 * h * k1v, dE, rounds, phi0, steps, wiens)
                    k3r = rp + 0.5 * h * k2v
                    k3v = _par_rhs(z + 0.5 * h, r + 0.5 * h * k2r, rp + 0.5 * h * k2v, dE, rounds, phi0, steps, wiens)
                    k4r = rp + h * k3v
                    k4v = _par_rhs(z + h, r + h * k3r, rp + h * k3v, dE, rounds, phi0, steps, wiens)
                    # Larmor angle (Simpson)
                    Ua = _axial_U(z, phi0, steps)[0] + dE
                    Um = _axial_U(z + 0.5 * h, phi0, steps)[0] + dE
                    Ub = _axial_U(z + h, phi0, steps)[0] + dE
                    wa = _axial_B(z, rounds) / math.sqrt(Ua * (1 + EPS * Ua))
                    wm = _axial_B(z + 0.5 * h, rounds) / math.sqrt(Um * (1 + EPS * Um))
                    wb = _axial_B(z + h, rounds) / math.sqrt(Ub * (1 + EPS * Ub))
                    th += 0.5 * ETA * h / 6.0 * (wa + 4 * wm + wb)
                    r += h / 6.0 * (k1r + 2 * k2r + 2 * k3r + k4r)
                    rp += h / 6.0 * (k1v + 2 * k2v + 2 * k3v + k4v)
                    z += h
            z = nxt
            while li < lens_ev.shape[0] and lens_ev[li, 0] <= z + 1e-15:
                if lens_ev[li, 0] < zt + 1e-15:
                    rp -= r * lens_ev[li, 1]
                li += 1
        out[m, 0] = r
        out[m, 1] = rp
        out[m, 2] = th
    return out


# ============================================================================
# Python layer
# ============================================================================
@dataclass
class Rays:
    """A ray bundle: states (N,4) = x, y, x', y' at z0 (kinetic slopes),
    energy deviation dE (N,) [eV], weights (N,), launch coordinates u (N,2)
    (e.g. normalised aperture coordinates) and a pure/mixed flag."""
    z0: float
    states: np.ndarray
    dE: np.ndarray
    weight: np.ndarray
    u: np.ndarray
    pure: bool = True
    info: Dict = field(default_factory=dict)

    @property
    def n(self):
        return self.states.shape[0]


@dataclass
class TraceResult:
    z: np.ndarray                    # (M,) event planes
    labels: List[str]
    states: np.ndarray               # (M, N, 4)
    alive: np.ndarray                # (M, N)
    rays: Rays
    seconds: float = 0.0
    nsteps: Optional[np.ndarray] = None

    def at(self, label_or_z):
        """(states (N,4), alive (N,)) at a labelled plane or the nearest z."""
        if isinstance(label_or_z, str):
            i = self.labels.index(label_or_z)
        else:
            i = int(np.argmin(np.abs(self.z - label_or_z)))
        return self.states[i], self.alive[i]

    def transmission(self, label=None) -> float:
        a = self.alive[-1] if label is None else self.at(label)[1]
        w = self.rays.weight
        return float(np.sum(w * a) / np.sum(w))


class RaySim:
    """Ray-tracing engine for a ``Microscope``.

    Parameters
    ----------
    scope : Microscope (from MicroscopeBuilder)
    method : 'dopri5' (adaptive Dormand-Prince 5(4), default) | 'rk4' | 'euler'
    rtol, atol_x, atol_v : DP5 tolerances (relative, absolute position [m], absolute slope)
    """

    K_STEP = 10.0
    K_MULTI = 8.0

    def __init__(self, scope: Microscope, method: str = "dopri5", rtol: float = 1e-10,
                 atol_x: float = 1e-15, atol_v: float = 1e-13, h_frac: float = 0.25):
        self.scope = scope
        self.method = method
        self.rtol, self.atol_x, self.atol_v = rtol, atol_x, atol_v
        self.h_frac = h_frac
        self.paraxial_step_factor = 0.2
        self.refresh()

    # ------------------------------------------------------------------ arrays
    def refresh(self):
        """(Re)build the numba element arrays from the current element strengths."""
        sc = self.scope
        rounds, steps, multis, wiens, intervals, thin = [], [], [], [], [], []
        hf = self.h_frac
        for e in sc.elements:
            p = e.params
            c, R = e.center, e.R
            if e.model == "glaser":
                a = p["half_width"]
                K = p.get("tail_cutoff", 20.0)
                tilted = 1.0 if e.tilted else 0.0
                rounds.append([e.z, a, p["peak_field"], c[0], c[1], K, *R.ravel(), tilted])
                ext = K * a / max(abs(R[2, 2]), 0.3)
                intervals.append([e.z - ext, e.z + ext, hf * a])
            elif e.model == "einzel":
                L, d, V = p["electrode_length"], p["fringe"], p["voltage"]
                steps.append([e.z - L / 2, d, V, self.K_STEP])
                steps.append([e.z + L / 2, d, -V, self.K_STEP])
                intervals.append([e.z - L / 2 - self.K_STEP * d, e.z + L / 2 + self.K_STEP * d, hf * d])
            elif e.model == "electrostatic_steps":
                zz = np.ravel(p["step_positions"]) + e.z
                dd = np.ravel(p["step_widths"]) * np.ones_like(zz)
                uu = np.ravel(p["step_potentials"]) * np.ones_like(zz)
                for z_, d_, u_ in zip(zz, dd, uu):
                    steps.append([z_, d_, u_, self.K_STEP])
                    intervals.append([z_ - self.K_STEP * d_, z_ + self.K_STEP * d_, hf * d_])
            elif e.model == "multipole":
                m = int(p["order"])
                L, d = p.get("length", 0.01), p.get("fringe", 0.002)
                if "field_x" in p or "field_y" in p:      # dipole given by components
                    C = p.get("field_y", 0.0) + 1j * p.get("field_x", 0.0)
                else:
                    r0 = p.get("reference_radius", 1e-3)
                    C = p.get("pole_field", 0.0) / r0 ** (m - 1) * np.exp(-1j * m * p.get("azimuth", 0.0))
                if C == 0:
                    continue
                multis.append([e.z - L / 2, e.z + L / 2, d, m, C.real, C.imag, c[0], c[1], self.K_MULTI])
                intervals.append([e.z - L / 2 - self.K_MULTI * d, e.z + L / 2 + self.K_MULTI * d,
                                  min(hf * 4 * d, L / 8)])
            elif e.model == "wien_filter":
                L, d = p["length"], p.get("fringe", 0.002)
                psi = p.get("azimuth", 0.0)
                if p.get("magnetic_field", 0.0) == 0.0:
                    continue
                wiens.append([e.z - L / 2, e.z + L / 2, d, p["magnetic_field"], math.cos(psi), math.sin(psi),
                              1.0 if p.get("stigmatic", True) else 0.0])
                intervals.append([e.z - L / 2 - 8 * d, e.z + L / 2 + 8 * d, min(hf * 4 * d, L / 8)])
            elif e.model == "aperture":
                thin.append((e.z, EV_APERTURE, [p["diameter"] / 2, c[0], c[1]], e.name))
            elif e.model == "slit":
                thin.append((e.z, EV_SLIT, [p["width"] / 2, p.get("length", 1.0) / 2, c[0], c[1],
                                            p.get("azimuth", 0.0)], e.name))
            elif e.model == "thin_prism":
                psi = p.get("azimuth", 0.0)
                D = p.get("angular_dispersion", 0.0)
                thin.append((e.z, EV_KICK, [D * math.cos(psi), D * math.sin(psi)], e.name + "/dispersion"))
                f = p.get("focal_length", np.inf)
                if np.isfinite(f) and f != 0:
                    thin.append((e.z + 1e-12, EV_LENS, [1.0 / f, c[0], c[1]], e.name))
            elif e.model == "ideal_lens":
                f = p.get("focal_length", np.inf)
                if np.isfinite(f) and f != 0:
                    thin.append((e.z, EV_LENS, [1.0 / f, c[0], c[1]], e.name))
        self.rounds = np.array(rounds, float).reshape(-1, 16)
        self.steps = np.array(steps, float).reshape(-1, 4)
        self.multis = np.array(multis, float).reshape(-1, 9)
        self.wiens = np.array(wiens, float).reshape(-1, 7)
        self.intervals = np.array(intervals, float).reshape(-1, 3)
        self._par_intervals = self.intervals.copy()
        self._par_intervals[:, 2] *= self.paraxial_step_factor
        self.thin = sorted(thin, key=lambda t: t[0])
        self.phi0 = float(sc.source.start_potential)
        lens_ev = [(t[0], t[2][0]) for t in self.thin if t[1] == EV_LENS]
        self.lens_ev = np.array(lens_ev, float).reshape(-1, 2)

    # ------------------------------------------------------------------ axial quantities
    def axial_potential(self, z) -> np.ndarray:
        z = np.atleast_1d(z)
        return np.array([_axial_U(zz, self.phi0, self.steps)[0] for zz in z])

    def axial_field(self, z) -> np.ndarray:
        z = np.atleast_1d(z)
        return np.array([_fields(0.0, 0.0, zz, self.rounds, self.phi0, self.steps, self.multis, self.wiens)[2]
                         for zz in z])

    def field_at(self, x, y, z):
        return _fields(float(x), float(y), float(z), self.rounds, self.phi0, self.steps, self.multis, self.wiens)

    def energy_at(self, z) -> float:
        """Kinetic energy [eV] of a nominal electron on axis at z."""
        return float(self.axial_potential(z)[0])

    def wavelength_at(self, z) -> float:
        return wavelength(self.energy_at(z))

    def kappa(self, z, dE=0.0) -> float:
        """Busch / Larmor coefficient eta Bz / (2 sqrt(phi_hat)) at z [1/m]."""
        U = self.energy_at(z) + dE
        return ETA * float(self.axial_field(z)[0]) / (2 * math.sqrt(phi_hat(U)))

    # ------------------------------------------------------------------ tracing
    def _events(self, planes: Sequence[Tuple[float, str]], z0: float, apertures: bool = True):
        ev, lab = [], []
        items = [(z, EV_RECORD, [], l) for z, l in planes]
        if apertures:
            items += [t for t in self.thin]
        else:
            items += [t for t in self.thin if t[1] in (EV_KICK, EV_LENS)]
        items = [t for t in items if t[0] >= z0 - 1e-15]
        items.sort(key=lambda t: (t[0], t[1] == EV_RECORD))
        for z, typ, prm, l in items:
            row = np.zeros(8)
            row[0], row[1] = z, typ
            row[2:2 + len(prm)] = prm
            ev.append(row)
            lab.append(l)
        return np.array(ev).reshape(-1, 8), lab

    def trace(self, rays: Rays, planes=None, apertures: bool = True, method: Optional[str] = None,
              z_end: Optional[float] = None, atol=None) -> TraceResult:
        """Trace ``rays`` from rays.z0.  ``planes``: list of z values or (z, label)
        tuples where the ray states are recorded (thin elements are always
        recorded).  Default planes: sample and detectors."""
        sc = self.scope
        if planes is None:
            planes = []
            if sc.sample is not None:
                planes.append((sc.sample.z, "sample"))
            for d in sc.detectors:
                planes.append((d.z, d.name))
        planes = [(p, f"z={p * 1e3:.3f}mm") if np.isscalar(p) else (float(p[0]), str(p[1])) for p in planes]
        if z_end is not None:
            planes.append((z_end, "end"))
        ev, lab = self._events(planes, rays.z0, apertures)
        meth = {"dopri5": 0, "rk4": 1, "euler": 2}[method or self.method]
        t0 = time.perf_counter()
        out, alive, nst = trace_kernel(np.ascontiguousarray(rays.states, float), np.ascontiguousarray(rays.dE, float),
                                       float(rays.z0), ev, self.intervals, self.rounds, self.phi0, self.steps,
                                       self.multis, self.wiens, meth, self.rtol,
                                       self.atol_x if atol is None else atol[0],
                                       self.atol_v if atol is None else atol[1], bool(apertures))
        return TraceResult(ev[:, 0].copy(), lab, out, alive, rays, time.perf_counter() - t0, nst)

    def trajectories(self, rays: Rays, z_grid=None, n: int = 1500, apertures: bool = True,
                     z_max: Optional[float] = None) -> TraceResult:
        """Trace and record the rays on a dense z grid (for plots)."""
        sc = self.scope
        z1 = z_max if z_max is not None else max([d.z for d in sc.detectors] + [e.z for e in sc.elements])
        if z_grid is None:
            # dense where fields are, sparse elsewhere
            zz = [np.linspace(rays.z0, z1, n)]
            for e in sc.elements:
                zz.append(e.z + np.linspace(-1, 1, 41) * max(e.params.get("half_width", 0.002) * 4, 0.002))
            for z in [sc.sample.z] if sc.sample else []:
                zz.append(z + np.linspace(-1, 1, 41) * 0.002)
            z_grid = np.unique(np.concatenate(zz))
            z_grid = z_grid[(z_grid >= rays.z0) & (z_grid <= z1)]
        return self.trace(rays, planes=[(z, "") for z in z_grid], apertures=apertures)

    # ------------------------------------------------------------------ ray bundles
    def _paraxial_map(self, z0: float, z1: float, dE: float = 0.0, eps_x: float = 1e-11, eps_t: float = 1e-9,
                      ref=None):
        """Linear 4x4 map (kinetic slopes) z0 -> z1 from the full tracer
        (central differences about the reference ray ``ref`` (default: axis),
        no apertures).  The perturbations are tiny (pm / nrad) so that even
        at magnifications ~1e6 all rays stay paraxial; the absolute
        tolerances are scaled down accordingly."""
        S = np.zeros((9, 4))
        if ref is not None:
            S[:] = np.asarray(ref, float)
        h = np.array([eps_x, eps_x, eps_t, eps_t])
        for i in range(4):
            S[1 + 2 * i, i] += h[i]
            S[2 + 2 * i, i] -= h[i]
        r = self.trace(Rays(z0, S, np.full(9, dE), np.ones(9), np.zeros((9, 2))), planes=[(z1, "out")],
                       apertures=False, atol=(1e-24, 1e-22))
        o, _ = r.at("out")
        M = np.empty((4, 4))
        for i in range(4):
            M[:, i] = (o[1 + 2 * i] - o[2 + 2 * i]) / (2 * h[i])
        return M, o[0]

    def point_source_rays(self, limit: str, n_grid: int = 15, n_rim: int = 48, dE: float = 0.0,
                          source_xy=(0.0, 0.0), fill: float = 1.0, z0: Optional[float] = None) -> Rays:
        """Pure state: rays from one point of the virtual source that fill the
        limiting aperture ``limit`` (element name) uniformly on an n_grid x n_grid
        Cartesian grid plus n_rim rays on the rim.  Launch coordinates u are
        normalised aperture coordinates (|u| <= 1).  Ray 0 is the chief ray."""
        sc = self.scope
        z0 = sc.source.z if z0 is None else z0
        ap = sc.element(limit)
        Rap = ap.params.get("diameter", 2 * ap.params.get("width", 1e-5)) / 2 * fill
        M, ref = self._paraxial_map(z0, ap.z, dE)
        xs = np.asarray(source_xy, float)
        g = np.linspace(-1, 1, n_grid)
        U = [(0.0, 0.0)] + [(a, b) for a in g for b in g if 0 < a * a + b * b <= 1.0 + 1e-9]
        ang = np.linspace(0, 2 * np.pi, n_rim, endpoint=False)
        U += [(math.cos(t) * 0.999, math.sin(t) * 0.999) for t in ang]
        U = np.array(U)
        target = U * Rap + ap.center[:2]
        # x_ap = M[:2,:2] xs + M[:2,2:] t + ref  ->  t
        T = np.linalg.solve(M[:2, 2:], (target - ref[:2] - M[:2, :2] @ xs).T).T
        S = np.hstack([np.tile(xs, (len(U), 1)), T])
        n = len(U)
        return Rays(z0, S, np.full(n, dE), np.ones(n), U, pure=True,
                    info=dict(limit=limit, n_grid=n_grid, n_rim=n_rim, aperture_radius=Rap,
                              rim=slice(n - n_rim, n), grid=slice(1, n - n_rim)))

    def parallel_rays(self, z0: float, radius: float, n_grid: int = 15, n_rim: int = 0,
                      tilt=(0.0, 0.0), dE: float = 0.0) -> Rays:
        """Pure state: a bundle of parallel rays (plane wave) of given radius at z0
        (e.g. rays leaving the specimen for imaging analysis)."""
        g = np.linspace(-1, 1, n_grid)
        U = np.array([(0.0, 0.0)] + [(a, b) for a in g for b in g if 0 < a * a + b * b <= 1 + 1e-9])
        S = np.hstack([U * radius, np.tile(np.asarray(tilt, float), (len(U), 1))])
        return Rays(z0, S, np.full(len(U), dE), np.ones(len(U)), U, pure=True)

    def object_point_rays(self, z0: float, theta_max: float, n_grid: int = 11, n_rim: int = 0,
                          xy=(0.0, 0.0), dE: float = 0.0) -> Rays:
        """Rays from one object point at z0 with slopes on a disc of radius theta_max."""
        g = np.linspace(-1, 1, n_grid)
        U = [(0.0, 0.0)] + [(a, b) for a in g for b in g if 0 < a * a + b * b <= 1 + 1e-9]
        ang = np.linspace(0, 2 * np.pi, n_rim, endpoint=False)
        U += [(math.cos(t), math.sin(t)) for t in ang]
        U = np.array(U)
        S = np.hstack([np.tile(np.asarray(xy, float), (len(U), 1)), U * theta_max])
        return Rays(z0, S, np.full(len(U), dE), np.ones(len(U)), U, pure=True)

    def beam_rays(self, limit: str, n: int = 20000, energy_spread: Optional[float] = None,
                  source_size: Optional[float] = None, seed: int = 1, fill: float = 1.05,
                  z0: Optional[float] = None) -> Rays:
        """Mixed state (Monte Carlo): Gaussian virtual source (FWHM ``source_size``)
        and Gaussian energy distribution (FWHM ``energy_spread``), angles
        filling the limiting aperture.  The aperture itself clips the bundle."""
        sc = self.scope
        z0 = sc.source.z if z0 is None else z0
        rng = np.random.default_rng(seed)
        es = sc.source.energy_spread if energy_spread is None else energy_spread
        ss = sc.source.virtual_source_size if source_size is None else source_size
        ap = sc.element(limit)
        Rap = ap.params.get("diameter", 2 * ap.params.get("width", 1e-5)) / 2 * fill
        M, ref = self._paraxial_map(z0, ap.z)
        xs = rng.normal(0, ss / 2.3548, (n, 2))
        dE = rng.normal(0, es / 2.3548, n)
        r = np.sqrt(rng.random(n))
        t = rng.random(n) * 2 * np.pi
        U = np.stack([r * np.cos(t), r * np.sin(t)], 1)
        target = U * Rap + ap.center[:2]
        T = np.linalg.solve(M[:2, 2:], (target - ref[:2] - xs @ M[:2, :2].T).T).T
        S = np.hstack([xs, T])
        return Rays(z0, S, dE, np.ones(n), U, pure=False,
                    info=dict(energy_spread=es, source_size=ss, limit=limit))

    # ------------------------------------------------------------------ paraxial design
    def paraxial(self, z0: float, zs, r0: float, rp0: float, dE: float = 0.0) -> np.ndarray:
        """Paraxial (Larmor frame) ray r(z): returns (len(zs), 3) = r, r', Larmor angle."""
        zs = np.atleast_1d(np.asarray(zs, float))
        order = np.argsort(zs)
        res = paraxial_kernel(float(r0), float(rp0), float(z0), zs[order], self.lens_ev, self._par_intervals, dE,
                              self.rounds, self.phi0, self.steps, self.wiens)
        out = np.empty_like(res)
        out[order] = res
        return out

    def _object_z(self, e: Element) -> float:
        sc = self.scope
        rays = e.excitation.get("rays")
        if rays is None:
            rays = "imaging" if (sc.sample is not None and e.z > sc.sample.z) else "illumination"
        return sc.sample.z if rays == "imaging" else sc.source.z

    def _condition(self, e: Element) -> Optional[float]:
        """Residual of the excitation condition of element e (current strength)."""
        mode = e.excitation.get("mode", "fixed")
        sc = self.scope
        if mode in ("focus", "crossover", "parallel"):
            zt = sc.z_of(e.excitation["target"]) + float(e.excitation.get("offset", 0.0))
            z0 = self._object_z(e)
            r0, rp0 = (1.0, 0.0) if mode == "crossover" else (0.0, 1.0)
            o = self.paraxial(z0, [zt], r0, rp0)[0]
            return o[1] if mode == "parallel" else o[0]
        if mode == "virtual_focus":
            # the beam leaving the field region appears to come from (or to go to) a crossover at the
            # target: straight-line extrapolation of the axial ray from the reference plane (default:
            # the specimen) crosses the axis at the target (defocused illumination)
            zt = sc.z_of(e.excitation["target"]) + float(e.excitation.get("offset", 0.0))
            zr = sc.z_of(e.excitation.get("reference", "sample"))
            o = self.paraxial(self._object_z(e), [zr], 0.0, 1.0)[0]
            return o[0] + o[1] * (zt - zr)
        if mode == "focal_length":
            return self.focal_length(e) - float(e.excitation["target"])
        return None

    def focal_length(self, e: Element) -> float:
        """Image-side focal length of element e alone (other elements switched off,
        constant potential at the element)."""
        if e.model in ("ideal_lens", "thin_prism"):
            return e.params.get("focal_length", np.inf)
        saved = [(x, x.params.copy()) for x in self.scope.elements]
        try:
            for x in self.scope.elements:
                if x is not e and x.strength_key and x.model not in ("electrostatic_steps",):
                    if x.model in ("ideal_lens", "thin_prism"):
                        x.params["focal_length"] = np.inf
                    else:
                        x.params[x.strength_key] = 0.0
            U_e = self.energy_at(e.z)
            self.refresh()
            if e.model in ("glaser", "multipole"):
                # magnetic lens alone in a field-free region at its local beam energy
                # (no overlap with electrostatic fields such as the booster exit)
                self.phi0 = U_e
                self.steps = np.zeros((0, 4))
                self.wiens = np.zeros((0, 7))
            a = e.params.get("half_width", e.params.get("electrode_length", 0.01))
            K = e.params.get("tail_cutoff", 20.0)
            z0, z1 = e.z - K * a - 1e-3, e.z + K * a + 1e-3
            o = self.paraxial(z0, [z1], 1.0, 0.0)[0]
            f = -1.0 / o[1] if o[1] != 0 else np.inf
        finally:
            for x, p in saved:
                x.params = p
            self.refresh()
        return f

    def _search_range(self, e: Element):
        rng = e.excitation.get("search_range")
        if rng is not None:
            return float(rng[0]), float(rng[1])
        U = self.energy_at(e.z)
        if e.model == "glaser":
            sgn = 1.0 if (e.strength or 1.0) >= 0 else -1.0
            # field for which k^2 = eta^2 B^2 a^2 / (4 phi_hat) ~ 6
            Bmax = math.sqrt(6.0 * 4 * phi_hat(U)) / (ETA * e.params["half_width"])
            return 1e-6 * sgn, Bmax * sgn
        if e.model == "einzel":
            return -0.95 * U if (e.strength or -1) < 0 else 1e-3, (-1e-3 if (e.strength or -1) < 0 else 5 * U)
        if e.model in ("ideal_lens", "thin_prism"):
            return 1e-6, 1e3            # optical power [1/m]
        raise ValueError(f"no search range for {e.name}")

    def solve_element(self, e: Element, n_scan: int = 80, verbose: bool = False) -> float:
        """Solve the excitation condition of element ``e`` for its strength.
        The weakest solution (first sign change from zero excitation) is taken."""
        power = e.model in ("ideal_lens", "thin_prism")

        def setp(p):
            if power:
                e.params["focal_length"] = 1.0 / p
            else:
                e.params[e.strength_key] = p
            self.refresh()

        def f(p):
            setp(p)
            return self._condition(e)

        lo, hi = self._search_range(e)
        if e.excitation.get("mode") == "focal_length" and e.model == "glaser":
            # analytic start: thin-lens estimate 1/f = eta^2/(4 phi_hat) int B^2 = eta^2 B^2 pi a/(8 phi_hat)
            U = self.energy_at(e.z)
            ft = float(e.excitation["target"])
            B = math.sqrt(8 * phi_hat(U) / (ETA ** 2 * math.pi * e.params["half_width"] * ft))
            lo, hi = 0.3 * B * np.sign(hi), min(3 * B, abs(hi)) * np.sign(hi)
        grid = np.geomspace(abs(lo), abs(hi), n_scan) * np.sign(hi) if lo * hi > 0 else np.linspace(lo, hi, n_scan)
        vals = []
        prev = None
        root = None
        for p in grid:
            v = f(p)
            vals.append(v)
            if prev is not None and np.sign(v) != np.sign(prev[1]) and np.isfinite(v) and np.isfinite(prev[1]):
                # avoid sign changes through a pole (focal length jumps)
                root = brentq(f, prev[0], p, xtol=1e-14 * max(abs(p), 1e-12), rtol=1e-12, maxiter=200)
                break
            prev = (p, v)
        if root is None:
            raise RuntimeError(f"no solution for {e.name} ({e.excitation}) in [{lo:g}, {hi:g}]")
        setp(root)
        if verbose:
            print(f"  {e.name:18s} {e.excitation.get('mode'):12s} -> {e.strength_key} = {e.strength:.6g}")
        return root

    def solve_design(self, passes: int = 3, verbose: bool = True, order: Optional[List[str]] = None,
                     exclude: Sequence[str] = ()):
        """Solve all excitation conditions (sequentially, ``passes`` sweeps).
        Elements are processed in z order (or ``order``); elements in ``exclude``
        (e.g. lenses used as corrector-tuning knobs) keep their excitation."""
        els = [e for e in self.scope.elements if e.excitation.get("mode", "fixed") != "fixed"
               and e.name not in exclude]
        if order is not None:
            els = [self.scope.element(n) for n in order]
        else:
            els.sort(key=lambda e: (e.excitation.get("priority", 0), e.z))
        t0 = time.time()
        for k in range(passes):
            old = [e.strength for e in els]
            for e in els:
                self.solve_element(e, verbose=verbose and k == passes - 1)
            change = max([abs(e.strength - o) / max(abs(o), 1e-30) for e, o in zip(els, old)] + [0])
            if change < 1e-10:
                break
        if verbose:
            print(f"design solved ({len(els)} conditions, {time.time() - t0:.1f} s, last relative change {change:.1e})")
        return {e.name: e.strength for e in els}

    # ------------------------------------------------------------------ first-order properties
    def transfer(self, z0: float, z1: float, dE: float = 0.0) -> Dict:
        """4x4 transfer matrices (kinetic and canonical slopes) about the axis."""
        Mk, ref = self._paraxial_map(z0, z1, dE)
        k0, k1 = self.kappa(z0, dE), self.kappa(z1, dE)
        J = np.array([[0.0, -1.0], [1.0, 0.0]])

        def T(k):
            M = np.eye(4)
            M[2:, :2] = -k * J            # p = x' - kappa J x
            return M
        Mc = T(k1) @ Mk @ np.linalg.inv(T(k0))
        # energy normalisation of the momenta: p_can * sqrt(phi_hat) is conserved
        s0 = math.sqrt(phi_hat(self.energy_at(z0) + dE))
        s1 = math.sqrt(phi_hat(self.energy_at(z1) + dE))
        Mn = Mc.copy()
        Mn[:2, 2:] *= 1.0 / s0
        Mn[2:, :2] *= s1
        Mn[2:, 2:] *= s1 / s0
        Q = Mn[:2, 2:]
        sym = None
        if abs(np.linalg.det(Q)) > 1e-30:
            P = np.linalg.solve(Q, Mn[:2, :2])
            sym = float(np.linalg.norm(P - P.T) / max(np.linalg.norm(P), 1e-300))
        return dict(M_kin=Mk, M_can=Mc, M_norm=Mn, offset=ref, z0=z0, z1=z1, dE=dE,
                    kappa=(k0, k1), symplectic_error=sym, wavelength_in=wavelength(self.energy_at(z0) + dE),
                    wavelength_out=wavelength(self.energy_at(z1) + dE))

    def magnification(self, z_obj: float, z_img: float) -> Dict:
        tr = self.transfer(z_obj, z_img)
        A = tr["M_kin"][:2, :2]
        M = math.copysign(math.sqrt(abs(np.linalg.det(A))), np.trace(A) if abs(np.trace(A)) > 0 else 1)
        rot = math.degrees(math.atan2(A[1, 0] - A[0, 1], A[0, 0] + A[1, 1]))
        return dict(M=M, rotation_deg=rot, A=A, B=tr["M_kin"][:2, 2:])

    def cardinal(self, e: Element) -> Dict:
        """Focal length and focal-point positions of element e alone (Larmor frame)."""
        f = self.focal_length(e)
        return dict(focal_length=f)

    # ------------------------------------------------------------------ aberrations
    def imaging_aberrations(self, z_obj: float, z_img: float, theta_max: float, n_grid: int = 11,
                            max_order: int = 5, dE: float = 0.0, xy=(0.0, 0.0)) -> Dict:
        """Object-referred wave aberrations of the imaging z_obj -> z_img for an
        object point ``xy``.  Ray error at the image divided by the (2x2)
        lateral magnification = grad W(theta)."""
        rays = self.object_point_rays(z_obj, theta_max, n_grid, 24, xy=xy, dE=dE)
        res = self.trace(rays, planes=[(z_img, "img")], apertures=False)
        o, al = res.at("img")
        tr = self.transfer(z_obj, z_img, dE)
        A = tr["M_kin"][:2, :2]
        ref = o[0, :2]
        ok = al & np.all(np.isfinite(o), 1)
        eps = np.linalg.solve(A, (o[ok, :2] - ref).T).T
        th = rays.states[ok, 2:] - rays.states[0, 2:]
        coef, rms = ab.fit(th, eps, max_order=max_order, exclude=("C01_a", "C01_b"))
        return dict(coef=coef, rms=rms, haider=ab.to_haider(coef), A=A, z_obj=z_obj, z_img=z_img,
                    theta_max=theta_max, wavelength=wavelength(self.energy_at(z_obj) + dE),
                    magnification=self.magnification(z_obj, z_img))

    def chromatic(self, z_obj: float, z_img: float, theta_max: float, dE: float = 1.0, **kw) -> Dict:
        """Cc from the change of the object-referred defocus with energy:
        C1(dE) - C1(0) = -Cc dE / E* ... reported as Cc = -dC1/(dE/E)."""
        a0 = self.imaging_aberrations(z_obj, z_img, theta_max, dE=0.0, **kw)
        ap = self.imaging_aberrations(z_obj, z_img, theta_max, dE=+dE, **kw)
        am = self.imaging_aberrations(z_obj, z_img, theta_max, dE=-dE, **kw)
        E = self.energy_at(z_obj)
        dC1 = (ap["coef"]["C10_a"] - am["coef"]["C10_a"]) / 2
        # relativistic chromatic parameter kappa = dE/E (1+eps E)/(1+2 eps E)
        k = dE / E * (1 + EPS * E) / (1 + 2 * EPS * E)
        return dict(Cc=float(-dC1 / k), dC1_per_eV=float(dC1 / dE), C1=a0["coef"]["C10_a"])

    def probe_aberrations(self, limit: str, z_plane: Optional[float] = None, n_grid: int = 15,
                          max_order: int = 5, dE: float = 0.0, source_xy=(0.0, 0.0)) -> Dict:
        """Aberrations of a focused probe at z_plane (default: sample) from a
        point source and a limiting aperture: ray position error vs slope."""
        sc = self.scope
        z_plane = sc.sample.z if z_plane is None else z_plane
        rays = self.point_source_rays(limit, n_grid=n_grid, dE=dE, source_xy=source_xy)
        res = self.trace(rays, planes=[(z_plane, "p")], apertures=False)
        o, al = res.at("p")
        chief = o[0]
        g = rays.info["grid"]
        th = o[g, 2:] - chief[2:]
        dxy = o[g, :2] - chief[:2]
        coef, rms = ab.fit(th, dxy, max_order=max_order, exclude=("C01_a", "C01_b"))
        rim = o[rays.info["rim"], 2:] - chief[2:]
        c_rim = rim.mean(0)
        alpha = float(np.mean(np.hypot(*(rim - c_rim).T)))
        return dict(coef=coef, rms=rms, haider=ab.to_haider(coef), alpha=alpha, chief=chief, z=z_plane,
                    wavelength=wavelength(self.energy_at(z_plane) + dE), rays=rays, out=o)

    # ------------------------------------------------------------------ corrector
    def tune_corrector(self, hexapoles: Sequence[str], z_obj: float, z_img: float, theta_max: float,
                       C3_target: float = 0.0, C1_target: Optional[float] = None, knobs: Sequence[str] = (),
                       null_A2: bool = True, null_D4: Optional[bool] = None, n_grid: int = 9,
                       max_nfev: int = 300, verbose: bool = True) -> Dict:
        """Tune a two-hexapole (Rose / CEOS CETCOR-type) image corrector, as an
        operator would do with the corrector software:

        1. common hexapole pole field H such that the object-referred C3 of
           the imaging z_obj -> z_img equals ``C3_target`` (C3(H) = C3_0 - k H^2,
           secondary aberration of the thick hexapoles);
        2. Levenberg-Marquardt adjustment of
           x = [H, complex excitation of hexapole 2 (strength + azimuth),
           relative excitations of the ``knobs`` (e.g. a transfer lens and a
           coupling lens at intermediate image planes, the objective)]
           to null the three-fold astigmatism A2, (``null_D4``) the fourth-order
           three-lobe aberration D4, and to keep C3 = C3_target and
           (if C1_target is given or the objective is a knob) C1 = C1_target.

        Returns the settings and the final aberration coefficients."""
        from scipy.optimize import least_squares
        hs = [self.scope.element(n) for n in hexapoles]
        kn = [self.scope.element(n) for n in knobs]
        base = {e.name: e.strength for e in kn}
        null_D4 = (len(kn) >= 2) if null_D4 is None else null_D4
        if C1_target is None and any(e.role == "objective" for e in kn):
            C1_target = 0.0
        az0 = hs[0].params.get("azimuth", 0.0)

        def aberr():
            return self.imaging_aberrations(z_obj, z_img, theta_max, n_grid=n_grid, max_order=5)["coef"]

        def setx(H, d2=(0.0, 0.0), k=()):
            hs[0].params["pole_field"] = H
            hs[0].params["azimuth"] = az0
            for h in hs[1:-1]:
                h.params["pole_field"] = H
                h.params["azimuth"] = az0
            if len(hs) > 1:
                C = H * (1 + d2[0] + 1j * d2[1]) * np.exp(-3j * az0)
                hs[-1].params["pole_field"] = float(abs(C))
                hs[-1].params["azimuth"] = float(-np.angle(C) / 3)
            for e, v in zip(kn, k):
                e.strength = base[e.name] * (1 + v)
            self.refresh()

        # --- 1. C3 by the common hexapole strength
        H0 = abs(hs[0].params.get("pole_field", 0.0)) or 2e-3
        setx(0.0)
        c0 = aberr()["C30_a"]
        setx(H0)
        c1 = aberr()["C30_a"]
        kq = (c0 - c1) / H0 ** 2
        if kq <= 0:
            raise RuntimeError("hexapoles do not reduce C3 (check orientation / transfer optics)")
        H = math.sqrt(max((c0 - C3_target) / kq, 0.0))
        setx(H)
        co = aberr()
        if verbose:
            print(f"  C3 without hexapoles {c0 * 1e3:.4f} mm -> hexapole field {H * 1e3:.4f} mT: "
                  f"C3 = {co['C30_a'] * 1e6:.3f} um, |A2| = {np.hypot(co['C23_a'], co['C23_b']) * 1e9:.1f} nm, "
                  f"|D4| = {np.hypot(co['C43_a'], co['C43_b']) / 4 * 1e6:.1f} um")
        # --- 2. joint Levenberg-Marquardt
        nfev = [0]

        def res(x):
            setx(H * (1 + x[0]), x[1:3], x[3:])
            c = aberr()
            nfev[0] += 1
            r = [(c["C30_a"] - C3_target) / 1e-7]
            if null_A2:
                r += [c["C23_a"] / 1e-9, c["C23_b"] / 1e-9]
            if null_D4:
                r += [c["C43_a"] / 1e-6, c["C43_b"] / 1e-6]
            if C1_target is not None:
                r += [(c["C10_a"] - C1_target) / 1e-9]
            return np.array(r)

        nx = 3 + len(kn)
        xs = np.array([1e-2, 1e-2, 1e-2] + [1e-5 if e.role == "objective" else 1e-3 for e in kn])
        r0 = res(np.zeros(nx))
        if len(r0) < nx:                    # under-determined: drop the knobs
            kn = []
            nx = 3
            xs = xs[:3]
        t0 = time.time()
        sol = least_squares(res, np.zeros(nx), method="lm" if len(r0) >= nx else "trf", x_scale=xs,
                            diff_step=1e-4, max_nfev=max_nfev)
        x = sol.x
        setx(H * (1 + x[0]), x[1:3], x[3:])
        co = aberr()
        out = dict(pole_field=H * (1 + x[0]), hexapole_2=(hs[-1].params["pole_field"], hs[-1].params["azimuth"]),
                   knobs={e.name: (base[e.name], e.strength) for e in kn}, C3_uncorrected=c0,
                   C3=co["C30_a"], coef=co, haider=ab.to_haider(co), nfev=nfev[0], seconds=time.time() - t0)
        if verbose:
            print(f"  after {nfev[0]} evaluations ({out['seconds']:.0f} s): C3 = {co['C30_a'] * 1e6:.3f} um, "
                  f"|A2| = {np.hypot(co['C23_a'], co['C23_b']) * 1e9:.2f} nm, "
                  f"|D4| = {np.hypot(co['C43_a'], co['C43_b']) / 4 * 1e6:.2f} um, C1 = {co['C10_a'] * 1e9:.3f} nm")
            for e in kn:
                print(f"     knob {e.name}: {base[e.name]:.6g} -> {e.strength:.6g} ({(e.strength / base[e.name] - 1) * 100:+.3f} %)")
        return out

    # ------------------------------------------------------------------ energy filtering
    def energy_filter_statistics(self, rays: Rays, plane: str) -> Dict:
        """Transmission vs energy for a mixed-state bundle traced to ``plane``."""
        res = self.trace(rays, planes=[(self.scope.z_of(plane) if plane in [e.name for e in self.scope.elements]
                                        or plane == "sample" else plane, "p")])
        _, al = res.at("p")
        dE = rays.dE
        bins = np.linspace(dE.min(), dE.max(), 41)
        h_all, _ = np.histogram(dE, bins)
        h_ok, _ = np.histogram(dE[al], bins)
        return dict(bins=bins, all=h_all, transmitted=h_ok, fraction=float(al.mean()),
                    fwhm_in=float(2.3548 * dE.std()), fwhm_out=float(2.3548 * dE[al].std()) if al.sum() > 2 else 0.0)

    # ------------------------------------------------------------------ reports
    def element_table(self) -> List[Dict]:
        rows = []
        for e in self.scope.elements:
            row = dict(name=e.name, model=e.model, z_mm=e.z * 1e3, energy_eV=self.energy_at(e.z))
            if e.strength_key:
                row[e.strength_key] = e.strength
            if e.model == "glaser" and e.strength:
                row["NI_At"] = math.pi * e.params["half_width"] * e.strength / MU0
                try:
                    row["f_mm"] = self.focal_length(e) * 1e3
                except Exception:
                    pass
            rows.append(row)
        return rows
