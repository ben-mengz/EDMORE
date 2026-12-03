"""Cookbook 5 (SEM Workbench): sweep the working distance, score each frame, and go to the sharpest one.

Copy this file into the SEM Workbench: New function -> paste over the template -> Save. Or put the file in the app's
data folder under workbench/sem/ and press Reload.
"""
import numpy as np

from sem_twin.workbench import Param, function


@function("Imaging", "Focus sweep (cookbook)",
          span_um=Param(100.0, 5.0, 500.0, help="total sweep around the current WD, µm"),
          steps=Param(11, 3, 31, help="number of frames"))
def focus_sweep(ctx, span_um=100.0, steps=11):
    """Step the working distance through span_um around the current value, score each frame by its mean gradient,
    plot the curve, and set the sharpest WD."""
    start = ctx.get("AP_WD")
    wds = start + np.linspace(-span_um / 2, span_um / 2, int(steps)) * 1e-6
    scores = []
    for i, wd in enumerate(wds):
        ctx.check()                                    # lets the Stop button end the sweep
        ctx.set("AP_WD", float(wd))
        frame, _ = ctx.acquire(store=1)
        scores.append(float(np.mean(np.abs(np.diff(frame, axis=1)))))
        ctx.progress((i + 1) / len(wds), "WD %.4f mm" % (wd * 1e3))
    index = int(np.argmax(scores))
    best = float(wds[index])
    if index in (0, len(wds) - 1):
        ctx.log("The sharpest frame is at the end of the sweep: run again with a larger span.")
    ctx.set("AP_WD", best)
    ctx.plot(wds * 1e3, [scores], title="Sharpness against working distance", xlabel="WD (mm)", ylabel="mean gradient")
    frame, pixel = ctx.acquire(store=1)
    ctx.image(frame, title="At the sharpest WD", pixel_size=pixel)
    return {"start_wd_mm": round(start * 1e3, 4), "best_wd_mm": round(best * 1e3, 4), "moved_um": round((best - start) * 1e6, 1)}
