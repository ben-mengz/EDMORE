"""Cookbook 5 (TEM Workbench): image contrast against defocus.

Copy this file into the TEM Workbench: New function -> paste over the template -> Save. Or put the file in the app's
data folder under workbench/tem/ and press Reload. The beam must be on (Column -> Prepare column).
"""
import numpy as np

from tem_twin3.workbench import Param, function


@function("Imaging", "Defocus contrast curve (cookbook)",
          span_nm=Param(4000.0, 100.0, 20000.0, help="total defocus range, nm"),
          steps=Param(9, 3, 31, help="number of images"))
def defocus_contrast(ctx, span_nm=4000.0, steps=9):
    """Take one image per defocus step through span_nm around the current defocus, plot contrast (std / mean)
    against defocus, show the image with the most contrast, and restore the defocus."""
    optics = ctx.m.optics
    start = optics.defocus
    values = np.linspace(-span_nm / 2, span_nm / 2, int(steps))
    contrast, frames = [], []
    try:
        for i, df in enumerate(values):
            ctx.check()
            optics.defocus = start + df * 1e-9
            frame, _ = ctx.acquire(exposure=0.2)
            contrast.append(float(frame.std() / max(frame.mean(), 1e-9)))
            frames.append(frame)
            ctx.progress((i + 1) / len(values), "defocus %+.0f nm" % df)
    finally:
        optics.defocus = start
    best = int(np.argmax(contrast))
    ctx.plot(values, [contrast], title="Contrast against defocus", xlabel="defocus change (nm)", ylabel="std / mean")
    ctx.image(frames[best], title="Most contrast: %+.0f nm" % values[best])
    return {"most_contrast_at_nm": float(values[best]), "contrast": round(contrast[best], 4), "defocus_restored": True}
