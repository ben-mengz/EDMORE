"""
Image-based auto functions for the twin. They only use camera frames and control changes, never the
twin's hidden misalignments, so they behave like the routines on a real instrument.

- Beam-tilt autofocus: tilting the beam by ±t shifts the image by ±Δf·t. The shift between the two
  images gives the defocus Δf, which is removed with the objective lens or, with
  focus_method="Stage_Z", with the stage height (eucentric focus).
- Rotation-centre alignment: wobbling the focus by ±Δ shifts the image by Δ·τ when the beam is
  tilted by τ from the objective axis. The shift gives τ, which is removed with beam tilt.
- Objective autostigmator: minimises the anisotropy of the Thon rings of amorphous carbon in the
  frame's power spectrum by coordinate descent on the objective stigmator.
"""

import logging

import math
import numpy as np
from autoscript_tem_microscope_client import structures as st

log = logging.getLogger("tem_twin.auto")


# ------------------------------------------------------------------ image helpers
def _window(n):
    w = np.hanning(n)
    return np.outer(w, w)


def image_shift(a, b):
    """Shift (dx, dy) in pixels, x right and y up, that moves the content of image a onto image b."""
    n = a.shape[0]
    c = slice(n // 4, 3 * n // 4)
    a = a[c, c]; b = b[c, c]
    w = _window(a.shape[0])
    A = np.fft.fft2((a - a.mean()) * w)
    B = np.fft.fft2((b - b.mean()) * w)
    R = B * np.conj(A)
    R /= np.abs(R) + 1e-12
    r = np.fft.ifft2(R).real
    m = r.shape[0]
    j, i = np.unravel_index(np.argmax(r), r.shape)

    def sub(v0, vm, vp):
        d = vm - 2 * v0 + vp
        return 0.0 if d == 0 else 0.5 * (vm - vp) / d
    dx = i + sub(r[j, i], r[j, (i - 1) % m], r[j, (i + 1) % m])
    dy = j + sub(r[j, i], r[(j - 1) % m, i], r[(j + 1) % m, i])
    dx = dx - m if dx > m / 2 else dx
    dy = dy - m if dy > m / 2 else dy
    return float(dx), float(-dy)          # rows run downwards; report y upwards


def _smooth(img, sigma_frac):
    n = img.shape[0]
    k = np.fft.fftfreq(n)
    g = np.exp(-2 * (math.pi * sigma_frac * n) ** 2 * (k[:, None] ** 2 + k[None, :] ** 2))
    return np.fft.ifft2(np.fft.fft2(img) * g).real


def _flat(img, sigma_frac=1 / 16.0):
    """(frame divided by its own smooth illumination - 1, weight of the evenly lit part). The edge of a beam that does
    not fill the field, and a beam that moves under the tilt wobble (pivot-point error), no longer dominate the
    correlation: the weight is 0 outside the lit part and falls off smoothly well inside its rim."""
    smooth = _smooth(img, sigma_frac)
    top = float(smooth.max()) or 1.0
    lit = smooth > 0.3 * top
    out = np.zeros_like(img)
    out[lit] = img[lit] / smooth[lit] - 1.0
    w = _smooth(np.clip((smooth / top - 0.45) / 0.3, 0.0, 1.0), sigma_frac / 2)
    return out, np.clip(w, 0.0, 1.0)


def _flat_pair(a, b):
    """Both frames flattened and weighted by the part lit in both (the same weight, so its edge does not pull the
    correlation towards no shift)."""
    (fa, wa), (fb, wb) = _flat(a), _flat(b)
    w = wa * wb
    return fa * w, fb * w


def _image_rotation(S):
    """Image rotation (rad) of the step: the calibrated one (Talos table, ~ -94 deg in SA), else ~0 (the page's own)."""
    from . import calibration
    from .handlers import MAGS
    try:
        r = calibration.rotation_deg(MAGS[S["mag"]][0])
    except Exception:            # noqa: BLE001 - no calibration
        r = None
    return math.radians(r) if r is not None else 0.0


def _frame(t, exposure=0.2):
    """Camera frame as electron counts for the exposure (the page gives electrons per second per pixel)."""
    img, info = t.link.frame()
    return np.random.poisson(np.clip(img, 0, None) * exposure).astype(np.float64), info


def _px_nm(info):
    from .handlers import MAGS
    return 2 * MAGS[info["S"]["mag"]][3] / info["w"]


# ------------------------------------------------------------------ beam-tilt autofocus
# Largest wobble tilt (mrad). The frames move by whole pixels, so at SA 7000 x (16.6 nm pixels) 3 mrad resolved only
# ~2.8 um of defocus and the routine walked away; 10 mrad resolves ~0.8 um there.
TILT_MAX = 10.0

def beam_tilt_autofocus(t, settings):
    S = t.S()
    if S["mode"] != "img":
        raise ValueError("Beam-tilt autofocus needs imaging mode")
    iters = int(settings.maximum_iterations) if settings and settings.maximum_iterations else 5
    target = (settings.iterate_to_defocus if settings and settings.iterate_to_defocus is not None else 0.0) / 1e-9
    use_stage = bool(settings and settings.focus_method == "Stage_Z")
    limit_nm = (settings.maximum_focus_change / 1e-9) if settings and settings.maximum_focus_change else None
    b0 = dict(S["btilt"])
    z0, f0 = S["stage"]["z"], S["dfc"]
    moved = 0.0                                     # nm of focus (or stage Z) changed so far
    # mrad: a 2 um defocus moves the picture ~4 px (the frames move by whole pixels), and 40 um stays inside the
    # correlation window (half the frame); 0.25 mrad at every magnification measured nothing at SA 46000 x
    from .handlers import MAGS
    tilt, df = float(np.clip(2 * MAGS[S["mag"]][3] / 512.0, 0.25, TILT_MAX)), 0.0
    for _ in range(iters):
        t.set(btilt={"x": b0["x"] + tilt, "y": b0["y"]}); ip, info = _frame(t)
        t.set(btilt={"x": b0["x"] - tilt, "y": b0["y"]}); im, _ = _frame(t)
        t.set(btilt=b0)
        hb = ip.shape[0] // 4 * 4
        b = ip[:hb, :hb].reshape(hb // 4, 4, hb // 4, 4).sum(axis=(1, 3))    # 4x4 binned: noise drops, structure stays
        mu = float(b.mean())
        if mu <= 0 or float(b.std()) < 1.2 * math.sqrt(mu):         # only shot noise: vacuum, hole or no beam
            raise ValueError("Beam-tilt autofocus: no specimen contrast in the field (hole, vacuum or no beam). "
                             "Move to an area with specimen and try again.")
        px = _px_nm(info)
        r = _image_rotation(S)
        # the shift turned back by the image rotation: along the tilt it is -Δf·2·tilt; across it, coma and noise
        # (measured on the calibrated twin, SA 46000 x: tilt x moves the picture along +y for a positive defocus)
        sx, sy = image_shift(*_flat_pair(im, ip))
        df_x = -(sx * math.cos(r) - sy * math.sin(r)) * px / (2 * tilt * 1e-3)
        # the same along y: two estimates; the frames move by whole pixels and a small lit disc is noisy, so the
        # one nearer the other's sign and the mean of both are used
        t.set(btilt={"x": b0["x"], "y": b0["y"] + tilt}); jp, _ = _frame(t)
        t.set(btilt={"x": b0["x"], "y": b0["y"] - tilt}); jm, _ = _frame(t)
        t.set(btilt=b0)
        sx, sy = image_shift(*_flat_pair(jm, jp))
        df_y = -(sx * math.sin(r) + sy * math.cos(r)) * px / (2 * tilt * 1e-3)
        df = 0.5 * (df_x + df_y) if df_x * df_y >= 0 else min(df_x, df_y, key=abs)   # disagreeing: the smaller step
        err = df - target
        if limit_nm is not None and abs(moved - err) > limit_nm:      # as AutoScript: never beyond maximum_focus_change
            t.set(btilt=b0)
            if use_stage:
                t.set(stage={"z": z0})
            else:
                t.set(dfc=f0)
            raise ValueError("Beam-tilt autofocus: the correction (%.2f um) is larger than maximum_focus_change "
                             "(%.2f um); nothing changed" % (abs(moved - err) / 1000.0, limit_nm / 1000.0))
        moved -= err
        if use_stage:
            t.set(stage={"z": t.S()["stage"]["z"] - err / 1000.0})
        else:
            want = t.S()["dfc"] - err
            t.set(dfc=want)
            got = t.S()["dfc"]
            if abs(got - want) > max(50.0, 0.01 * abs(want)):     # objective at the end of its range
                t.set(btilt=b0)
                raise ValueError("Beam-tilt autofocus: the specimen is %.1f um from focus, beyond the objective's range "
                                 "(defocus limited to %.1f um). Set the eucentric height first: run the autofocus with "
                                 "focus_method=FocusMethod.STAGE_Z and the objective at eucentric focus." % (err / 1000.0, got / 1000.0))
        log.info("beam-tilt autofocus (tilt %.2f mrad): measured %.0f nm, corrected %.0f nm with %s",
                 tilt, df, err, "stage Z" if use_stage else "objective")
        if abs(err) < max(10.0, 2 * px):
            break
        # next tilt: large enough for precision, small enough that the residual shift stays within ~20 px
        tilt = float(np.clip(20 * px / (2 * max(abs(err) * 0.3, 1.0) * 1e-3), 0.25, TILT_MAX))
    return st.RunBeamTiltAutoFocusResults(0.0, df * 1e-9, st.Point(0.0, 0.0))


# ------------------------------------------------------------------ rotation centre
def rotation_center(t, settings):
    """Beam tilt onto the rotation centre: the picture no longer moves under a focus wobble (dx = df * theta).
    The response of the wobble shift to the beam tilt is measured first (2x2), so the image rotation of the
    magnification step (large on a calibrated twin: the Talos table turns the picture by ~90 deg) does not matter."""
    iters = (settings.maximum_number_of_iterations if settings and settings.maximum_number_of_iterations else 6)
    S = t.S()
    if S["mode"] != "img":
        return st.RunRotationCenterAlignmentResults("Bad", "Rotation-centre alignment needs imaging mode")
    from .handlers import MAGS
    px_nm = 2 * MAGS[S["mag"]][3] / 256
    wob = float(np.clip(1500 * px_nm, 150, 4000))       # focus wobble (nm): ~3 px of image shift per mrad of tilt,
    # at most 4 um (a larger defocus blurs the picture into Fresnel fringes and the shift is no longer df x theta)

    def two(f):
        t.set(dfc=f)
        a, info = _frame(t)
        b, _ = _frame(t)
        return a + b, info

    def shift():                                        # picture shift (nm) between focus -wob and +wob
        f0 = t.S()["dfc"]
        ip, info = two(f0 + wob)
        im, _ = two(f0 - wob)
        t.set(dfc=f0)
        dx, dy = image_shift(im, ip)
        px = _px_nm(info)
        return np.array([dx * px, dy * px])

    def tilt(v=None):
        if v is None:
            b = t.S()["btilt"]
            return np.array([b["x"], b["y"]], float)
        t.set(btilt={"x": float(v[0]), "y": float(v[1])})

    b0 = tilt()
    s0 = shift()
    probe = 1.0                                         # mrad
    cols = []
    for e in (np.array([probe, 0.0]), np.array([0.0, probe])):
        tilt(b0 + e)
        cols.append((shift() - s0) / probe)
    tilt(b0)
    J = np.column_stack(cols)                           # nm of wobble shift per mrad of beam tilt
    log.info("rotation centre: wobble shift %s nm, response %s nm per mrad", np.round(s0, 1).tolist(), np.round(J, 1).tolist())
    if not np.isfinite(J).all() or abs(np.linalg.det(J)) < 1e-9:
        return st.RunRotationCenterAlignmentResults("Bad", "no response of the picture to the beam tilt")
    d = np.linalg.solve(J, s0)
    best = (float(np.hypot(*d)), b0)
    for _ in range(int(iters)):
        if np.hypot(*d) > 5:                            # mrad: one step at most
            d = d * 5 / np.hypot(*d)
        tilt(tilt() - 0.8 * d)                          # damped: the shift is measured on noisy frames
        d = np.linalg.solve(J, shift())
        log.info("rotation centre: residual beam tilt %.2f, %.2f mrad", *d)
        if np.hypot(*d) < best[0]:
            best = (float(np.hypot(*d)), tilt())
        if np.hypot(*d) < 0.05:
            break
    tilt(best[1])                                       # the tilt with the smallest measured residual
    d = np.array([best[0], 0.0])
    ok = np.hypot(*d) < 0.3
    return st.RunRotationCenterAlignmentResults("Good" if ok else "Improved",
                                                "Residual tilt %.2f mrad after correction" % np.hypot(*d))


# ------------------------------------------------------------------ objective autostigmator
LAMBDA_NM = {120: 0.003349, 200: 0.002508}
CS_NM = 1.2e6


def power_spectrum(frames):
    n = frames[0].shape[0]
    w = _window(n)
    P = np.zeros((n, n))
    for img in frames:
        P += np.abs(np.fft.fftshift(np.fft.fft2((img - img.mean()) * w))) ** 2
    return P / len(frames)


def fit_defocus_map(P, px_nm, lam, sectors=24, dmin=-3000.0, dmax=600.0, cs_nm=CS_NM):
    """Defocus seen along each direction of the power spectrum, from the Thon-ring positions.

    Returns sector angles (world frame, x right / y up) and the best-matching defocus per sector.
    """
    n = P.shape[0]
    c = n // 2
    jj, ii = np.indices(P.shape)
    kx = (ii - c) / (n * px_nm)
    ky = -(jj - c) / (n * px_nm)
    k = np.hypot(kx, ky)
    ang = np.mod(np.arctan2(ky, kx), np.pi)
    kmax = 0.5 / px_nm
    kb = np.linspace(0.28 * kmax, 0.95 * kmax, 90)        # rings 1-9 at ~1 µm underfocus and 1.5 Mx
    band = (k >= kb[0]) & (k < kb[-1])
    rb = np.clip(np.searchsorted(kb, k[band]) - 1, 0, len(kb) - 2)
    sb = np.clip((ang[band] / np.pi * sectors).astype(int), 0, sectors - 1)
    logP = np.log(P[band] + 1e-12)
    prof = np.zeros((sectors, len(kb) - 1)); cnt = np.zeros_like(prof)
    np.add.at(prof, (sb, rb), logP); np.add.at(cnt, (sb, rb), 1)
    prof /= np.maximum(cnt, 1)
    kc = 0.5 * (kb[1:] + kb[:-1])
    # remove the smooth background so only the ring oscillation remains
    from numpy.lib.stride_tricks import sliding_window_view
    pad = np.pad(prof, ((0, 0), (7, 7)), mode="edge")
    bg = sliding_window_view(pad, 15, axis=1).mean(axis=2)
    osc = prof - bg
    osc = (osc - osc.mean(axis=1, keepdims=True)) / (osc.std(axis=1, keepdims=True) + 1e-9)
    d = np.arange(dmin, dmax, 2.0)
    chi = np.pi * lam * d[:, None] * kc[None, :] ** 2 + 0.5 * np.pi * cs_nm * lam ** 3 * kc[None, :] ** 4
    model = np.sin(chi) ** 2
    model = (model - model.mean(axis=1, keepdims=True)) / (model.std(axis=1, keepdims=True) + 1e-9)
    score = osc @ model.T / osc.shape[1]                       # sectors × candidates
    best = d[np.argmax(score, axis=1)]
    quality = score.max(axis=1)
    theta = (np.arange(sectors) + 0.5) * np.pi / sectors
    return theta, best, quality


def fit_astigmatism(theta, d, q, qmin=0.2):
    """Robust fit of Δf(θ) = Δf0 + a·cos2θ + b·sin2θ to the per-direction defocus.

    Sectors with weak ring contrast, sectors that locked onto a different ring family (far from the median) and
    then residual outliers are rejected. Returns (Δf0, [a, b], rms) or None.
    """
    good = q > max(qmin, 0.5 * float(np.median(q)))
    if good.sum() < 8:
        return None
    good &= np.abs(d - np.median(d[good])) < 800.0
    if good.sum() < 8:
        return None
    keep = good.copy()
    for _ in range(5):
        X = np.column_stack([np.ones(keep.sum()), np.cos(2 * theta[keep]), np.sin(2 * theta[keep])])
        coef, *_ = np.linalg.lstsq(X, d[keep], rcond=None)
        r = coef[0] + coef[1] * np.cos(2 * theta) + coef[2] * np.sin(2 * theta) - d
        lim = max(15.0, 3.0 * 1.4826 * np.median(np.abs(r[keep])))
        new_keep = good & (np.abs(r) < lim)
        if new_keep.sum() < 8 or np.array_equal(new_keep, keep):
            break
        keep = new_keep
    rms = float(np.sqrt(np.mean(r[keep] ** 2)))
    return float(coef[0]), np.array(coef[1:]), rms


def measure_astigmatism(t, frames=4):
    imgs = []
    info = None
    for _ in range(frames):
        img, info = _frame(t)
        imgs.append(img)
    lam = LAMBDA_NM.get(int(info["S"]["ht"]), LAMBDA_NM[200])
    theta, d, q = fit_defocus_map(power_spectrum(imgs), _px_nm(info), lam)
    fit = fit_astigmatism(theta, d, q)
    if fit is None:
        return None
    return {"defocus": fit[0], "vec": fit[1], "residual": fit[2], "quality": float(q.mean())}


def objective_autostigmator(t, settings):
    S = t.S()
    from .handlers import MAGS
    if S["mode"] != "img" or MAGS[S["mag"]][3] > 400:     # needs the high-resolution (Thon ring) range
        return st.RunObjectiveAutoStigmatorResults(0.0, 0.0, 1.0, False)
    st0 = np.array([S["objstig"]["x"], S["objstig"]["y"]], float)
    f0 = S["dfc"]
    t.set(dfc=f0 - 1000)                                  # ~1 µm underfocus: several Thon rings inside Nyquist
    try:
        m0 = measure_astigmatism(t)
        if m0 is None:
            log.info("objective stigmator: no Thon rings found (move to amorphous film)")
            return st.RunObjectiveAutoStigmatorResults(0.0, 0.0, 1.0, False)
        # calibrate the stigmator response (measured astigmatism per stigmator step)
        step = 20.0
        cols = []
        for e in (np.array([step, 0.0]), np.array([0.0, step])):
            v = st0 + e
            t.set(objstig={"x": float(v[0]), "y": float(v[1])})
            mi = measure_astigmatism(t)
            cols.append(((mi["vec"] if mi else m0["vec"]) - m0["vec"]) / step)
        M = np.column_stack(cols)
        if not (0.3 < abs(np.linalg.det(M)) < 3 and np.linalg.cond(M) < 4):
            # No clear response (Thon rings too weak or dominated by other aberrations): leave the stigmator as it
            # was found and report the measurement as unreliable, instead of stepping blind.
            log.info("objective stigmator: calibration unreliable, stigmator left unchanged")
            t.set(objstig={"x": float(st0[0]), "y": float(st0[1])})
            amp = float(np.hypot(*m0["vec"]))
            return st.RunObjectiveAutoStigmatorResults(amp * 1e-9, float(np.arctan2(m0["vec"][1], m0["vec"][0]) / 2),
                                                       float(m0["residual"] * 1e-9), False)

        def step_from(vec):
            dv = -np.linalg.solve(M, vec)
            n = np.hypot(*dv)
            return dv * (100.0 / n) if n > 100.0 else dv   # never move more than 100 nm in one go

        cur = st0 + step_from(m0["vec"])
        t.set(objstig={"x": float(cur[0]), "y": float(cur[1])})
        m = measure_astigmatism(t)
        best = (np.hypot(*m0["vec"]), st0, m0)            # never leave the stigmator worse than it was found
        maxit = int(settings.maximum_iterations) if settings and settings.maximum_iterations else 3
        for _ in range(max(0, min(maxit, 3) - 1)):
            if m is not None and np.hypot(*m["vec"]) < best[0]:
                best = (np.hypot(*m["vec"]), cur.copy(), m)
            if m is None or np.hypot(*m["vec"]) < 3:
                break
            cur = cur + step_from(m["vec"])
            t.set(objstig={"x": float(cur[0]), "y": float(cur[1])})
            m = measure_astigmatism(t)
        if m is None or np.hypot(*m["vec"]) > best[0]:
            t.set(objstig={"x": float(best[1][0]), "y": float(best[1][1])})
            m = best[2]
    finally:
        t.set(dfc=f0)
    rem = m["vec"] if m else np.zeros(2)
    amp = float(np.hypot(*rem))
    orient = float(np.arctan2(rem[1], rem[0]) / 2)
    reliable = bool(m is not None and m["residual"] < 25)
    log.info("objective stigmator: initial %.1f nm, remaining %.1f nm (fit rms %.1f nm)",
             np.hypot(*m0["vec"]), amp, m["residual"] if m else -1)
    return st.RunObjectiveAutoStigmatorResults(amp * 1e-9, orient, float(m["residual"] * 1e-9 if m else 1.0), reliable)
