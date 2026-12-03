"""Imaging: magnification, focus, stigmators, detectors, scan, acquisition, through-focus series."""
import numpy as np

from sem_twin.workbench import function, Param

DETECTORS = ["InLens", "SE2", "ESB", "AsB", "STEM"]


def sharpness(img):
    """Isotropic focus measure: the weakest of four directional gradient energies (see sem_twin.autoalign)."""
    import cv2
    f = cv2.GaussianBlur(np.asarray(img, np.float32), (0, 0), 1.0)
    e = [((f[:, 1:] - f[:, :-1]) ** 2).mean(), ((f[1:, :] - f[:-1, :]) ** 2).mean(),
         ((f[1:, 1:] - f[:-1, :-1]) ** 2).mean() / 2, ((f[1:, :-1] - f[:-1, 1:]) ** 2).mean() / 2]
    return float(min(e))


@function("Imaging", "Set magnification", mag=Param(20000, 50, 2000000))
def set_mag(ctx, mag=20000):
    ctx.set("AP_MAG", str(int(mag)))           # SmartSEM takes the magnification as text
    return {"AP_MAG": ctx.get("AP_MAG"), "field width (um)": 114e3 / ctx.get("AP_MAG")}


@function("Imaging", "Set focus (WD)", wd_mm=Param(5.0, 0, 50, unit="mm"), relative_um=Param(0.0, -5000, 5000, unit="um",
          help="if not 0: change the WD by this much instead"))
def set_focus(ctx, wd_mm=5.0, relative_um=0.0):
    wd = ctx.get("AP_WD") + relative_um * 1e-6 if relative_um else wd_mm * 1e-3
    ctx.set("AP_WD", wd)
    return {"AP_WD (mm)": ctx.get("AP_WD") * 1e3}


@function("Imaging", "Set stigmators", x=Param(0.0, -100, 100, unit="%"), y=Param(0.0, -100, 100, unit="%"))
def set_stig(ctx, x=0.0, y=0.0):
    ctx.set("AP_STIG_X", x)
    ctx.set("AP_STIG_Y", y)
    return {"AP_STIG_X": ctx.get("AP_STIG_X"), "AP_STIG_Y": ctx.get("AP_STIG_Y")}


@function("Detectors", "Choose detector", detector=Param("InLens", choices=DETECTORS))
def set_detector(ctx, detector="InLens"):
    ctx.set("DP_DETECTOR_TYPE", detector)
    return {"DP_DETECTOR_TYPE": ctx.get("DP_DETECTOR_TYPE")}


@function("Detectors", "Brightness / contrast", brightness=Param(50.0, 0, 100, unit="%"), contrast=Param(50.0, 0, 100, unit="%"))
def set_bc(ctx, brightness=50.0, contrast=50.0):
    ctx.set("AP_BRIGHTNESS", brightness)
    ctx.set("AP_CONTRAST", contrast)
    return {"AP_BRIGHTNESS": ctx.get("AP_BRIGHTNESS"), "AP_CONTRAST": ctx.get("AP_CONTRAST")}


@function("Detectors", "Compare detectors", scan_rate=Param(4, 0, 15))
def compare_detectors(ctx, scan_rate=4):
    """The same field with every detector (restores the detector)."""
    d0 = ctx.get("DP_DETECTOR_TYPE")
    rows = []
    try:
        for d in DETECTORS:
            if ctx.m.Set("DP_DETECTOR_TYPE", d)[0] != 0:
                continue
            img, px = ctx.acquire(scan_rate=scan_rate, store=1)
            ctx.image(img, d, pixel_size=px)
            rows.append({"detector": d, "mean": float(img.mean()), "std": float(img.std()), "sharpness": sharpness(img)})
    finally:
        ctx.set("DP_DETECTOR_TYPE", d0)
    return rows


@function("Scan", "Scan speed and store", scan_rate=Param(5, 0, 15, help="CMD_SCANRATEn"),
          store=Param(0, 0, 6, help="DP_IMAGE_STORE index: 0 1024*768, 1 512*384, 2 2048*1536, 3 3072*2304, 4 4096*3072"))
def set_scan(ctx, scan_rate=5, store=0):
    ctx.execute("CMD_SCANRATE%d" % scan_rate)
    ctx.set("DP_IMAGE_STORE", store)
    return {"DP_SCANRATE": ctx.get("DP_SCANRATE"), "DP_IMAGE_STORE": ctx.get("DP_IMAGE_STORE"),
            "AP_FRAME_TIME (s; ms when calibrated to SmartSEM)": ctx.m.Get("AP_FRAME_TIME", 0)[1]}


@function("Acquisition", "Acquire image", scan_rate=Param(5, 0, 15), save=Param(True, help="save .npy/.png in ~/sem_twin_data"))
def acquire(ctx, scan_rate=5, save=True):
    """Freeze at end of frame, Grab, read the file: the SBEMimage way, works on the GeminiSEM."""
    img, px = ctx.acquire(scan_rate=scan_rate)
    ctx.image(img, "%s, %.0f x" % (ctx.get("DP_DETECTOR_TYPE"), ctx.get("AP_MAG")), pixel_size=px)
    if save:
        ctx.save(img.astype(np.uint8), "sem")
    return {"size": "%d x %d" % img.shape[::-1], "pixel size (nm)": px * 1e9, "mean": float(img.mean())}


@function("Imaging", "Through-focus series", range_um=Param(4.0, 0.05, 500, unit="um"), steps=Param(9, 3, 31),
          scan_rate=Param(3, 0, 15))
def focus_series(ctx, range_um=4.0, steps=9, scan_rate=3):
    """Images at WD +- range/2 and the focus measure; the WD is restored. Astigmatism shows as streaks in
    perpendicular directions on the two sides of focus."""
    wd0 = ctx.get("AP_WD")
    xs, ys = [], []
    try:
        for i, d in enumerate(np.linspace(-range_um / 2, range_um / 2, steps)):
            ctx.check()
            ctx.progress(i / steps, "WD %+.2f um" % d)
            ctx.set("AP_WD", wd0 + d * 1e-6)
            img, px = ctx.acquire(scan_rate=scan_rate, store=1)
            xs.append(d)
            ys.append(sharpness(img))
            if i in (0, steps // 2, steps - 1):
                ctx.image(img, "WD %+.2f um" % d, pixel_size=px)
    finally:
        ctx.set("AP_WD", wd0)
    ctx.plot(xs, [ys], "Focus measure", "WD change (um)", "sharpness")
    best = xs[int(np.argmax(ys))]
    return {"best WD change (um)": best, "WD restored (mm)": wd0 * 1e3}


@function("Imaging", "Stigmator map", span=Param(6.0, 0.5, 40, unit="%"), steps=Param(5, 3, 9), scan_rate=Param(3, 0, 15))
def stig_map(ctx, span=6.0, steps=5, scan_rate=3):
    """Focus measure on a grid of stigmator settings around the current one (a manual auto-stig).
    Sets the best grid point at the end."""
    x0, y0 = ctx.get("AP_STIG_X"), ctx.get("AP_STIG_Y")
    g = np.linspace(-span / 2, span / 2, steps)
    M = np.zeros((steps, steps))
    for j, dy in enumerate(g):
        for i, dx in enumerate(g):
            ctx.check()
            ctx.progress((j * steps + i) / steps ** 2)
            ctx.set("AP_STIG_X", x0 + dx)
            ctx.set("AP_STIG_Y", y0 + dy)
            M[j, i] = sharpness(ctx.acquire(scan_rate=scan_rate, store=1)[0])
    j, i = np.unravel_index(np.argmax(M), M.shape)
    ctx.set("AP_STIG_X", x0 + g[i])
    ctx.set("AP_STIG_Y", y0 + g[j])
    ctx.image(M[::-1], "focus measure (x: stig X, y: stig Y)", cmap="inferno")
    return {"best stig X": x0 + g[i], "best stig Y": y0 + g[j], "gain": float(M.max() / max(M[steps // 2, steps // 2], 1e-9))}
