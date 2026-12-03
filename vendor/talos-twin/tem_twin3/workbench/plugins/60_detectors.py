"""
Detectors: camera acquisition, power spectrum (FFT), diffraction pattern, screen current, time series.
"""
import numpy as np

from tem_twin3.workbench import function, Param


def power_spectrum(a):
    """Hann-windowed power spectrum, centred (log display recommended)."""
    n0, n1 = a.shape
    w = np.outer(np.hanning(n0), np.hanning(n1))
    f = np.fft.fftshift(np.fft.fft2((a - a.mean()) * w))
    return np.abs(f) ** 2


@function("Detectors", "Acquire image",
          exposure=Param(0.5, 0.001, 10, unit="s"), size=Param(256, choices=[256, 512, 1024, 2048, 4096]),
          save=Param(False, help="save as .npy and .png in ~/tem_twin_data"))
def acquire_image(ctx, exposure=0.5, size=256, save=False):
    """Acquire a camera image (counts). The twin returns Poisson-distributed electron counts."""
    a, px = ctx.acquire(exposure=exposure, size=size)
    ctx.image(a, "image, %.3g s" % exposure, pixel_size=px)
    out = {"pixel size (nm)": round(px * 1e9, 5), "field of view (nm)": round(px * a.shape[0] * 1e9, 2),
           "mean counts": round(float(a.mean()), 3), "max counts": float(a.max())}
    if save:
        out["file"] = ctx.save(a, "image")
    return out


@function("Detectors", "Power spectrum (FFT)", exposure=Param(1.0, 0.01, 10, unit="s"))
def fft(ctx, exposure=1.0):
    """Image and its power spectrum: Thon rings (defocus, astigmatism) and lattice reflections."""
    a, px = ctx.acquire(exposure=exposure)
    ps = power_spectrum(a)
    ctx.image(a, "image", pixel_size=px)
    ctx.image(ps, "power spectrum (log)", log=True, cmap="inferno")
    return {"Nyquist (1/nm)": round(1 / (2 * px * 1e9), 3)}


@function("Detectors", "Diffraction pattern",
          exposure=Param(0.2, 0.001, 10, unit="s"), beam_stop=Param(True, help="insert the beam stop first"))
def diffraction_pattern(ctx, exposure=0.2, beam_stop=True):
    """Switch to diffraction, acquire the pattern (log display) and switch back to imaging."""
    o = ctx.m.optics
    was = str(o.projector_mode)
    o.projector_mode = "Diffraction"
    stop = o.beam_stopper
    try:
        camera_length = o.camera_length.value.label
        (stop.insert if beam_stop else stop.retract)()
        a, px = ctx.acquire(exposure=exposure)
    finally:
        stop.retract()
        o.projector_mode = was
    ctx.image(a, "diffraction pattern (log)", log=True, cmap="inferno")
    return {"camera length": camera_length, "total counts": float(a.sum())}


@function("Detectors", "Screen current")
def screen_current(ctx):
    """Beam current on the viewing screen (nA)."""
    return {"screen current (nA)": round(float(ctx.m.detectors.screen.measure_current()) * 1e9, 5)}


@function("Detectors", "Time series", n=Param(10, 1, 200), exposure=Param(0.1, 0.001, 5, unit="s"),
          show_every=Param(5, 1, 100))
def time_series(ctx, n=10, exposure=0.1, show_every=5):
    """Acquire n frames, plot mean counts and frame-to-frame drift (phase correlation, pixels)."""
    frames, means, drift = [], [], [0.0]
    for i in range(n):
        ctx.check()
        a, px = ctx.acquire(exposure=exposure)
        means.append(float(a.mean()))
        if frames:
            f = np.fft.fft2(frames[-1]) * np.conj(np.fft.fft2(a))
            c = np.abs(np.fft.ifft2(f / (np.abs(f) + 1e-9)))
            j, k = np.unravel_index(np.argmax(c), c.shape)
            j, k = (j + a.shape[0] // 2) % a.shape[0] - a.shape[0] // 2, (k + a.shape[1] // 2) % a.shape[1] - a.shape[1] // 2
            drift.append(float(np.hypot(j, k)))
        frames = [a]
        if i % show_every == 0:
            ctx.image(a, "frame %d" % i, pixel_size=px)
        ctx.progress((i + 1) / n)
    ctx.plot(np.arange(n), [means], "mean counts per frame", "frame", "counts")
    ctx.plot(np.arange(n), [drift], "shift from the previous frame", "frame", "pixels")
    return {"frames": n, "mean counts": float(np.mean(means)), "max shift (px)": float(max(drift))}
