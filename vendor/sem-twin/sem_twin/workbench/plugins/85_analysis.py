"""Analysis: power spectrum, signal-to-noise, particle sizes, drift."""
import numpy as np

from sem_twin.workbench import function, Param


@function("Analysis", "Power spectrum (FFT)", scan_rate=Param(4, 0, 15))
def power_spectrum(ctx, scan_rate=4):
    """The FFT shows resolution (how far out the signal reaches) and astigmatism (an elliptical, not round, halo)."""
    img, px = ctx.acquire(scan_rate=scan_rate)
    a = img - img.mean()
    a *= np.outer(np.hanning(a.shape[0]), np.hanning(a.shape[1]))
    F = np.abs(np.fft.fftshift(np.fft.fft2(a))) ** 2
    ctx.image(img, "image", pixel_size=px)
    ctx.image(np.log1p(F), "power spectrum (log)", cmap="inferno")
    # radial average and the frequency where the signal reaches the noise floor
    h, w = F.shape
    yy, xx = np.indices(F.shape)
    r = np.hypot((xx - w / 2) / w, (yy - h / 2) / h)            # cycles per pixel
    bins = np.linspace(0, 0.5, 120)
    idx = np.digitize(r.ravel(), bins)
    prof = np.array([F.ravel()[idx == i].mean() if np.any(idx == i) else np.nan for i in range(1, len(bins))])
    f = 0.5 * (bins[1:] + bins[:-1])
    floor = np.nanmedian(prof[-20:])
    above = np.where(prof > 3 * floor)[0]
    cut = f[above[-1]] if len(above) else np.nan
    ctx.plot(f / px * 1e-9, [np.log10(prof)], "radial power", "spatial frequency (1/nm)", "log10 power")
    return {"pixel (nm)": px * 1e9, "signal to (nm)": (px / cut * 1e9) if cut else None}


@function("Analysis", "Signal-to-noise (two frames)", scan_rate=Param(4, 0, 15))
def snr(ctx, scan_rate=4):
    """SNR from the correlation of two frames of the same field (Frank & Al-Ali); drift lowers it."""
    a, px = ctx.acquire(scan_rate=scan_rate)
    b, _ = ctx.acquire(scan_rate=scan_rate)
    a, b = a - a.mean(), b - b.mean()
    rho = float((a * b).sum() / np.sqrt((a * a).sum() * (b * b).sum()))
    return {"correlation": rho, "SNR": rho / max(1 - rho, 1e-9), "dwell (us)": ctx.m.Get("AP_PIXEL_DWELL", 0)[1] * 1e6
            if ctx.m.Get("AP_PIXEL_DWELL", 0)[0] == 0 else "?"}


@function("Analysis", "Particle sizes", threshold=Param(0.0, 0, 255, help="0: Otsu"), min_px=Param(6, 1, 1000),
          scan_rate=Param(5, 0, 15))
def particles(ctx, threshold=0.0, min_px=6, scan_rate=5):
    """Threshold (Otsu), connected components, equivalent-circle diameters."""
    import cv2
    img, px = ctx.acquire(scan_rate=scan_rate)
    u8 = cv2.GaussianBlur(img.astype(np.uint8), (0, 0), 1.0)
    if threshold:
        _, bw = cv2.threshold(u8, threshold, 255, cv2.THRESH_BINARY)
    else:
        _, bw = cv2.threshold(u8, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    n, lab, stats, _ = cv2.connectedComponentsWithStats(bw)
    areas = stats[1:, cv2.CC_STAT_AREA]
    areas = areas[areas >= min_px]
    d = 2 * np.sqrt(areas / np.pi) * px * 1e9
    ctx.image(img, "image", pixel_size=px)
    ctx.image(bw, "particles (threshold)")
    if len(d):
        hist, edges = np.histogram(d, bins=min(30, max(5, len(d) // 5)))
        ctx.plot(0.5 * (edges[1:] + edges[:-1]), [hist], "size distribution", "diameter (nm)", "count")
    return {"particles": int(len(d)), "mean diameter (nm)": float(d.mean()) if len(d) else None,
            "median (nm)": float(np.median(d)) if len(d) else None, "area fraction": float((bw > 0).mean())}


@function("Analysis", "Drift measurement", frames=Param(5, 2, 50), interval_s=Param(2.0, 0, 60, unit="s"))
def drift(ctx, frames=5, interval_s=2.0):
    """Image shift between successive frames (phase correlation) -> drift rate."""
    import cv2
    a, px = ctx.acquire(store=1)
    t, xs, ys = [0.0], [0.0], [0.0]
    import time
    t0 = time.time()
    for i in range(frames - 1):
        ctx.sleep(interval_s)
        b, _ = ctx.acquire(store=1)
        (dx, dy), _ = cv2.phaseCorrelate(a.astype(np.float32), b.astype(np.float32))
        t.append(time.time() - t0)
        xs.append(dx * px * 1e9)
        ys.append(dy * px * 1e9)
    ctx.plot(t, [xs, ys], "drift", "time (s)", "shift (nm)", labels=["x", "y"])
    rate = np.hypot(xs[-1], ys[-1]) / max(t[-1], 1e-9)
    return {"drift rate (nm/s)": float(rate), "total (nm)": [xs[-1], ys[-1]]}
