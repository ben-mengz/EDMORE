"""
Full simulation of the twin's current state with emtwin (optional; twin only).

The twin's fast model is used everywhere else. This function hands the current state (mode, high tension,
apertures, true defocus, objective astigmatism, beam tilt off the coma-free axis, objective-aperture offset) to
emtwin, which builds the column from the instrument's NeXus configuration and traces rays to the camera.
Low magnification projects a reference mesh with geometric bright-field optics. Other modes reconstruct
the illuminating wave and transmit it through a MoS2 monolayer (abTEM). The result is a NeXus file.

    r = json.loads(microscope.service.autoscript.server.configuration.get_value("twin.fullsim"))
    r = json.loads(...get_value("twin.fullsim=stem,512"))           # mode and camera size
    r["file"] (NeXus), r["image_npy"], r["applied"] (the twin state as set in emtwin), r["seconds"]

Needs emtwin (see INSTALL.md, "Full simulation").
"""
import numpy as np

from tem_twin3.workbench import function, Param


@function("Column", "Full simulation (emtwin)", twin_only=True,
          mode=Param("as the twin", choices=["as the twin", "tem", "diffraction", "stem"],
                     help="operating mode; 'as the twin' takes the twin's current mode"),
          camera_size=Param(512, choices=[256, 512, 1024], help="BM-Ceta readout of the simulated frame"))
def full_simulation(ctx, mode="as the twin", camera_size=512):
    """Simulates the twin's current state with emtwin and writes a NeXus file.
    Select an LM magnification in the twin to run low-magnification imaging."""
    info = ctx.twin("fullsim?")
    if not info.get("available"):
        raise RuntimeError(info.get("info"))
    ctx.log("emtwin: %s. Simulating the current twin state ..." % info.get("info"))
    arg = ",".join(a for a in ((mode if mode != "as the twin" else ""), str(int(camera_size))) if a)
    r = ctx.twin("fullsim", arg)
    a = np.load(r["image_npy"])
    ok = np.isfinite(a) & (a > 0)
    low_mag = r["applied"].get("imaging_range") == "LM"
    if ok.any() and not low_mag:                    # show the simulated specimen patch
        (y0, x0), (y1, x1) = np.argwhere(ok).min(0), np.argwhere(ok).max(0) + 1
        a = a[y0:y1, x0:x1]
    log = r["mode"] != "tem"
    ctx.image(a, "emtwin · %s · %.0f s" % ("TEM LM" if low_mag else r["mode"], r["seconds"]),
              log=log, cmap="inferno" if log else "gray")
    for k, v in r["applied"].items():
        ctx.log("  %s: %s" % (k, v))
    ctx.log("NeXus file: %s" % r["file"])
    return {"file": r["file"], "mode": r["mode"], "seconds": r["seconds"], "configuration": r["configuration"]}
