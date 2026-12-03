"""
Analysis: image measurements built on numpy only (scipy is used when installed).
"""
import math

import numpy as np

from tem_twin3.workbench import function, Param


def radial_profile(a, center=None):
    n0, n1 = a.shape
    cy, cx = center if center is not None else (n0 / 2, n1 / 2)
    y, x = np.indices(a.shape)
    r = np.hypot(x - cx, y - cy).astype(int)
    s = np.bincount(r.ravel(), a.ravel())
    c = np.bincount(r.ravel())
    return s / np.maximum(c, 1)


def label(mask):
    """Connected components (4-neighbour). scipy.ndimage.label when available, else a numpy union-find."""
    try:
        from scipy import ndimage
        lab, n = ndimage.label(mask)
        return lab, n
    except ImportError:
        pass
    h, w = mask.shape
    parent = list(range(h * w + 1))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    idx = np.arange(1, h * w + 1).reshape(h, w) * mask
    for j in range(h):
        for i in range(w):
            if not mask[j, i]:
                continue
            for jj, ii in ((j - 1, i), (j, i - 1)):
                if jj >= 0 and ii >= 0 and mask[jj, ii]:
                    a, b = find(idx[j, i]), find(idx[jj, ii])
                    if a != b:
                        parent[max(a, b)] = min(a, b)
    roots = np.array([find(v) if v else 0 for v in idx.ravel()]).reshape(h, w)
    uniq = {v: k + 1 for k, v in enumerate(sorted(set(roots.ravel()) - {0}))}
    return np.vectorize(lambda v: uniq.get(v, 0))(roots), len(uniq)


def smooth(a, r=2):
    k = np.ones(2 * r + 1) / (2 * r + 1)
    a = np.apply_along_axis(lambda v: np.convolve(v, k, "same"), 1, a)
    return np.apply_along_axis(lambda v: np.convolve(v, k, "same"), 0, a)


@function("Analysis", "Lattice spacings from the FFT",
          exposure=Param(1.0, 0.01, 10, unit="s"), size=Param(1024, choices=[256, 512, 1024, 2048]),
          n_peaks=Param(6, 1, 20), min_d_nm=Param(0.09, 0.05, 2, unit="nm"))
def lattice_spacings(ctx, exposure=1.0, size=1024, n_peaks=6, min_d_nm=0.09):
    """Find the strongest peaks in the power spectrum of an HRTEM image and convert them to lattice spacings
    d = 1/|g|. A fringe is only recorded if d > 2 pixels (Nyquist): at 1.5 Mx use 1024 px or more for Au(111).
    Compare with the d-spacings of the sample (Sample -> Current sample)."""
    a, px = ctx.acquire(exposure=exposure, size=size)
    n = a.shape[0]
    w = np.outer(np.hanning(n), np.hanning(n))
    ps = np.abs(np.fft.fftshift(np.fft.fft2((a - a.mean()) * w))) ** 2
    lp = np.log1p(ps)
    bg = smooth(lp, 6)
    ex = lp - bg
    y, x = np.indices(ex.shape)
    r = np.hypot(x - n / 2, y - n / 2)
    gmax = 1 / (min_d_nm * 1e-9) * px * n
    ex[(r < 6) | (r > min(gmax, n / 2 - 6))] = 0
    peaks = []
    e = ex.copy()
    for _ in range(n_peaks * 2):
        j, i = np.unravel_index(np.argmax(e), e.shape)
        if e[j, i] <= 0:
            break
        g = math.hypot(i - n / 2, j - n / 2) / (px * n)          # 1/m
        peaks.append({"d (nm)": round(1e9 / g, 4), "angle (deg)": round(math.degrees(math.atan2(n / 2 - j, i - n / 2)) % 180, 1),
                      "strength": round(float(e[j, i]), 2)})
        e[max(0, j - 4):j + 5, max(0, i - 4):i + 5] = 0
        jj, ii = n - j, n - i                                     # Friedel mate
        e[max(0, jj - 4):jj + 5, max(0, ii - 4):ii + 5] = 0
        if len(peaks) >= n_peaks:
            break
    ctx.image(a, "image", pixel_size=px)
    ctx.image(lp, "power spectrum (log)", cmap="inferno")
    ctx.log("Nyquist limit: d > %.3f nm" % (2 * px * 1e9))
    return peaks


@function("Analysis", "Particle size distribution",
          exposure=Param(0.5, 0.01, 10, unit="s"), dark_particles=Param(True, help="particles darker than the support"),
          min_px=Param(6, 1, 1000, help="ignore blobs smaller than this many pixels"))
def particle_sizes(ctx, exposure=0.5, dark_particles=True, min_px=6):
    """Segment particles by Otsu thresholding of a smoothed image, label connected regions and report their
    equivalent-circle diameters."""
    a, px = ctx.acquire(exposure=exposure)
    s = smooth(a, 1)
    hist, edges = np.histogram(s, 256)
    p = hist / hist.sum()
    w0 = np.cumsum(p)
    mu = np.cumsum(p * edges[:-1])
    sb = (mu[-1] * w0 - mu) ** 2 / (w0 * (1 - w0) + 1e-12)
    thr = edges[np.argmax(sb)]
    mask = s < thr if dark_particles else s > thr
    lab, n = label(mask)
    sizes = np.bincount(lab.ravel())[1:]
    keep = sizes[sizes >= min_px]
    d_nm = 2 * np.sqrt(keep / math.pi) * px * 1e9
    ctx.image(a, "image", pixel_size=px)
    ctx.image(lab * (np.isin(lab, np.nonzero(np.bincount(lab.ravel()) >= min_px)[0]) & (lab > 0)), "segmentation", cmap="viridis")
    if len(d_nm):
        h, e = np.histogram(d_nm, bins=min(20, max(3, len(d_nm) // 2)))
        ctx.plot((e[:-1] + e[1:]) / 2, [h], "particle diameters", "diameter (nm)", "count")
    return {"threshold": round(float(thr), 3), "particles": int(len(d_nm)),
            "mean diameter (nm)": round(float(d_nm.mean()), 3) if len(d_nm) else None,
            "std (nm)": round(float(d_nm.std()), 3) if len(d_nm) else None}


@function("Analysis", "Diffraction ring analysis",
          exposure=Param(0.3, 0.01, 10, unit="s"), camera_length_m=Param(0.25, 0.01, 5, unit="m"),
          camera_pixel_um=Param(14.0, 1, 100, unit="µm", help="physical camera pixel at 256 px binning"))
def ring_analysis(ctx, exposure=0.3, camera_length_m=0.25, camera_pixel_um=14.0):
    """Acquire a diffraction pattern, compute its radial profile about the central beam and convert ring radii to
    d-spacings (d = λL / R). On the twin the pattern is calibrated in mrad, so the angle is read directly."""
    o = ctx.m.optics
    was = str(o.projector_mode)
    o.projector_mode = "Diffraction"
    try:
        o.beam_stopper.retract()
        a, px = ctx.acquire(exposure=exposure)
    finally:
        o.projector_mode = was
    n = a.shape[0]
    w = np.clip(a - 0.5 * a.max(), 0, None)
    y, x = np.indices(a.shape)
    cy, cx = (y * w).sum() / w.sum(), (x * w).sum() / w.sum()
    prof = radial_profile(a, (cy, cx))
    lp = np.log1p(prof)
    bg = np.convolve(lp, np.ones(9) / 9, "same")
    ex = lp - bg
    kv = float(ctx.m.source.acceleration_voltage.value) / 1e3
    lam = 1.22639 / math.sqrt(kv * 1e3 * (1 + 0.97845e-6 * kv * 1e3))      # nm
    mrad_per_px = px * 1e3 if ctx.is_twin else camera_pixel_um * 1e-6 / camera_length_m * 1e3
    rows = []
    for r in range(4, len(ex) - 2):
        if ex[r] > 0.08 and ex[r] == max(ex[r - 2:r + 3]):
            th = r * mrad_per_px * 1e-3
            rows.append({"radius (px)": r, "angle (mrad)": round(th * 1e3, 2), "d (nm)": round(lam / th, 4) if th else None,
                         "contrast": round(float(ex[r]), 3)})
    ctx.image(a, "diffraction pattern (log)", log=True, cmap="inferno")
    ctx.plot(np.arange(len(prof)) * mrad_per_px, [lp], "radial profile (log)", "scattering angle (mrad)", "log intensity")
    return rows


@function("Analysis", "Defocus and astigmatism (Thon rings)",
          exposure=Param(0.2, 0.05, 10, unit="s"), frames=Param(4, 1, 16),
          cs_mm=Param(1.2, 0.0, 5.0, unit="mm", help="spherical aberration of the objective"))
def thon_rings(ctx, exposure=0.2, frames=4, cs_mm=1.2):
    """Fit the Thon rings of amorphous material: in 24 directions the ring positions are matched to
    sin²(π λ Δf k² + π Cs λ³ k⁴ / 2); a cos 2θ fit of Δf(θ) gives the mean defocus and the two-fold astigmatism.
    Works best at high magnification about 1 µm underfocus (8-9 rings inside Nyquist)."""
    from tem_twin3.autofunctions import fit_astigmatism, fit_defocus_map, power_spectrum
    imgs = []
    for _ in range(frames):
        a, px = ctx.acquire(exposure=exposure)
        imgs.append(a)
    kv = float(ctx.m.source.acceleration_voltage.value)
    lam = 1.22639 / math.sqrt(kv * (1 + 0.97845e-6 * kv))
    P = power_spectrum(imgs)
    theta, d, q = fit_defocus_map(P, px * 1e9, lam, cs_nm=cs_mm * 1e6)
    ctx.image(P, "power spectrum (log)", log=True, cmap="inferno")
    ctx.plot(np.degrees(theta), [d], "defocus seen per direction", "direction (deg)", "defocus (nm)")
    fit = fit_astigmatism(theta, d, q)
    if fit is None:
        return {"result": "no readable Thon rings (move to amorphous film, go to ~1 µm underfocus at Mh)"}
    df0, ab, rms = fit
    return {"defocus (nm)": round(df0, 1), "astigmatism amplitude (nm)": round(float(np.hypot(*ab)), 2),
            "astigmatism axis (deg)": round(math.degrees(0.5 * math.atan2(ab[1], ab[0])) % 180, 1),
            "fit rms (nm)": round(rms, 1), "pixel size (nm)": round(px * 1e9, 4)}


@function("Analysis", "Zemlin tableau (coma, three-fold astigmatism)",
          tilt_mrad=Param(10.0, 2, 20, unit="mrad", help="beam-tilt amplitude of the tableau"),
          directions=Param(8, 4, 16, help="tilt azimuths"),
          frames=Param(3, 1, 8), exposure=Param(0.2, 0.05, 2, unit="s"),
          cs_mm=Param(1.2, 0.0, 5.0, unit="mm"))
def zemlin_tableau(ctx, tilt_mrad=10.0, directions=8, frames=3, exposure=0.2, cs_mm=1.2):
    """Diffractogram tableau: power spectra of amorphous film under beam tilts tau around a cone. Each spectrum gives
    the apparent defocus C1(tau) and two-fold astigmatism A1(tau); with omega = lambda*k (complex) and
        C1(tau) = C1 + 4 Re(B2 tau) + 2 C3 |tau|^2,     A1(tau) = A1 + 2 conj(B2) tau + 2 A2 conj(tau) + C3 tau^2
    a least-squares fit gives axial coma B2 and three-fold astigmatism A2 (Krivanek / Zemlin; Kirkland ch. 3).
    Use Mh magnification on amorphous carbon about 1 µm underfocus. The beam tilt is restored afterwards."""
    from autoscript_tem_microscope_client.structures import Point
    from tem_twin3.autofunctions import fit_astigmatism, fit_defocus_map, power_spectrum
    m = ctx.m
    d = m.optics.deflectors
    kv = float(m.source.acceleration_voltage.value)
    lam = 1.22639 / math.sqrt(kv * (1 + 0.97845e-6 * kv))
    c3 = cs_mm * 1e6
    base = d.beam_tilt
    df_set = float(m.optics.defocus) * 1e9            # prior for the untilted defocus (sign of the Thon rings)
    taus = [0j] + [tilt_mrad * 1e-3 * np.exp(2j * np.pi * i / directions) for i in range(directions)]
    rows, spectra = [], []
    try:
        for i, tau in enumerate(taus):
            ctx.check()
            d.beam_tilt = Point(base.x + tau.real, base.y + tau.imag)
            imgs = []
            for _ in range(frames):
                a, px = ctx.acquire(exposure=exposure)
                imgs.append(a)
            P = power_spectrum(imgs)
            spectra.append(np.log1p(P))
            # search window: around the untilted defocus + the Cs-induced shift 2 C3 |tau|^2 (Thon rings alone
            # cannot tell over- from underfocus, so a wide window can lock onto the wrong sign)
            pred = (rows[0]["C1"] if rows else df_set) + 2 * c3 * abs(tau) ** 2
            lo, hi = pred - 700.0, max(pred + 700.0, pred - 300.0)
            theta, dd, q = fit_defocus_map(P, px * 1e9, lam, cs_nm=c3, dmin=lo, dmax=hi)
            fit = fit_astigmatism(theta, dd, q)
            if fit is not None:
                rows.append({"tau": tau, "C1": fit[0], "A1": complex(fit[1][0], fit[1][1]), "rms": fit[2]})
            ctx.progress((i + 1) / len(taus), "tilt %d/%d" % (i + 1, len(taus)))
    finally:
        d.beam_tilt = base
    # tableau montage: centre = no tilt, ring = tilted
    n = spectra[0].shape[0] // 2
    crop = [s[n // 2:n // 2 + n, n // 2:n // 2 + n] for s in spectra]
    G = 3 * n
    mont = np.full((G, G), float(np.median(crop[0])))
    mont[n:2 * n, n:2 * n] = crop[0]
    for c, tau in zip(crop[1:], taus[1:]):
        ang = np.angle(tau)
        cx, cy = int(n + n * np.cos(ang)), int(n - n * np.sin(ang))
        mont[cy:cy + n, cx:cx + n] = c
    ctx.image(mont, "Zemlin tableau (log power spectra; centre = untilted)", cmap="inferno")
    if len(rows) < 5:
        return {"result": "too few readable spectra (%d): use amorphous film, Mh, ~1 µm underfocus" % len(rows)}
    # least squares for [C1, A1r, A1i, B2r, B2i, A2r, A2i]
    X, y = [], []
    for r in rows:
        t = r["tau"]
        X.append([1, 0, 0, 4 * t.real, -4 * t.imag, 0, 0]); y.append(r["C1"] - 2 * c3 * abs(t) ** 2)
        z = r["A1"] - c3 * t * t
        X.append([0, 1, 0, 2 * t.real, 2 * t.imag, 2 * t.real, 2 * t.imag]); y.append(z.real)
        X.append([0, 0, 1, 2 * t.imag, -2 * t.real, -2 * t.imag, 2 * t.real]); y.append(z.imag)
    p, res, *_ = np.linalg.lstsq(np.array(X), np.array(y), rcond=None)
    B2, A2 = complex(p[3], p[4]), complex(p[5], p[6])
    ctx.table([{"tilt (mrad)": round(abs(r["tau"]) * 1e3, 1), "azimuth (deg)": round(math.degrees(np.angle(r["tau"])), 0),
                "C1 (nm)": round(r["C1"], 1), "|A1| (nm)": round(abs(r["A1"]), 1)} for r in rows], "measured")
    out = {"C1 (nm)": round(p[0], 1), "A1 (nm)": round(abs(complex(p[1], p[2])), 1),
           "B2 axial coma (nm)": round(abs(B2), 0),
           "coma-free tilt correction (mrad)": [round(-B2.real / c3 * 1e3 / 1, 3), round(-B2.imag / c3 * 1e3, 3)],
           "A2 three-fold astigmatism (nm)": round(abs(A2), 0),
           "A2 azimuth (deg)": round(math.degrees(np.angle(A2)) / 3, 1)}
    if ctx.is_twin:
        t = ctx.twin("metrics")
        out["twin: true A2 (nm)"] = round(t.get("threefoldAstig_nm", 0), 0)
        out["twin: true coma-free offset (mrad)"] = round(t.get("comaFree_mrad", 0), 3)
    return out
