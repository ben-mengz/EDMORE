"""
Illumination: condenser system (spot size = C1, intensity = C2), beam diameter, gun and beam deflectors,
condenser stigmator, and a camera-based beam measurement.

Units at the AutoScript interface: beam shift in m, beam tilt in rad, gun tilt / gun shift and stigmators in
logical units (-1..1), intensity 0..1 (C2 excitation; the twin's crossover is at 0.45).
"""
import math

import numpy as np
from autoscript_tem_microscope_client.structures import Point

from tem_twin3 import autoscript_compat as compat
from tem_twin3.workbench import function, Param


@function("Illumination", "Spot size", spot=Param(3, 1, 9, step=1, help="C1 excitation; larger = smaller probe, less current"))
def spot_size(ctx, spot=3):
    """Spot size sets the C1 demagnification of the source: each step makes the probe ~0.7x smaller and the
    current ~0.55x lower (twin model)."""
    ctx.m.optics.spot_size_index = int(spot)
    return {"spot size": int(ctx.m.optics.spot_size_index),
            "screen current (nA)": round(float(ctx.m.detectors.screen.measure_current()) * 1e9, 4)}


@function("Illumination", "Intensity (C2)",
          intensity=Param(0.6, 0.0, 1.0, step=0.0005, help="C2 excitation; crossover at the specimen ≈ 0.45 on the twin"),
          relative=Param(False, help="add to the current value instead of setting it"))
def intensity(ctx, intensity=0.6, relative=False):
    """Set the C2 lens excitation (Intensity knob). Moving away from crossover spreads the beam; the spread
    radius grows linearly with the distance from crossover (crossover displacement x cone angle)."""
    o = ctx.m.optics
    o.intensity = float(np.clip((o.intensity if relative else 0) + intensity, 0, 1))
    return {"intensity": round(float(o.intensity), 5), "beam diameter (µm)": compat.beam_diameter_um(ctx.m)}


@function("Illumination", "Beam diameter",
          diameter_um=Param(5.0, 0.01, 60, unit="µm", help="illuminated diameter at the specimen"))
def beam_diameter(ctx, diameter_um=5.0):
    """Set the illuminated area directly (AutoScript computes the C2 excitation, over-focus side)."""
    o = ctx.m.optics
    if not compat.has_beam_diameter(ctx.m):
        raise RuntimeError(compat.NO_BEAM_DIAMETER)
    o.beam_diameter = diameter_um * 1e-6
    return {"beam diameter (µm)": round(float(o.beam_diameter) * 1e6, 3), "intensity": round(float(o.intensity), 5)}


@function("Illumination", "Focus beam to crossover")
def focus_beam(ctx):
    """Converge the beam to its smallest spot (C2 crossover in the specimen plane)."""
    o = ctx.m.optics
    if not compat.has_beam_diameter(ctx.m):
        raise RuntimeError(compat.NO_BEAM_DIAMETER)
    o.beam_diameter = 0.0
    return {"beam diameter (µm)": round(float(o.beam_diameter) * 1e6, 4), "intensity": round(float(o.intensity), 5)}


@function("Illumination", "Spread beam over the field",
          fraction=Param(1.3, 0.05, 5, help="illuminated diameter / field of view"))
def spread_beam(ctx, fraction=1.3):
    """Spread the beam to a multiple of the current field of view (e.g. 1.3 = evenly lit screen)."""
    if not compat.has_beam_diameter(ctx.m):
        raise RuntimeError(compat.NO_BEAM_DIAMETER)
    a, px = ctx.acquire(exposure=0.02)
    fov = px * a.shape[1]
    ctx.m.optics.beam_diameter = fraction * fov
    return {"field of view (µm)": round(fov * 1e6, 3), "beam diameter (µm)": round(ctx.m.optics.beam_diameter * 1e6, 3)}


def _deflector(ctx, name, x, y, relative, scale):
    d = ctx.m.optics.deflectors
    p = getattr(d, name)
    nx, ny = (p.x + x * scale, p.y + y * scale) if relative else (x * scale, y * scale)
    setattr(d, name, Point(nx, ny))
    p = getattr(d, name)
    return {"x": round(p.x / scale, 5), "y": round(p.y / scale, 5)}


@function("Illumination", "Beam shift", x=Param(0.0, unit="nm"), y=Param(0.0, unit="nm"), relative=Param(True))
def beam_shift(ctx, x=0.0, y=0.0, relative=True):
    """Move the beam on the specimen (condenser deflectors, nm)."""
    return _deflector(ctx, "beam_shift", x, y, relative, 1e-9)


@function("Illumination", "Beam tilt", x=Param(0.0, unit="mrad"), y=Param(0.0, unit="mrad"), relative=Param(True))
def beam_tilt(ctx, x=0.0, y=0.0, relative=True):
    """Tilt the beam at the specimen (mrad). Pure tilt only when the pivot points are aligned."""
    return _deflector(ctx, "beam_tilt", x, y, relative, 1e-3)


@function("Illumination", "Gun tilt", x=Param(0.0, step=0.01), y=Param(0.0, step=0.01), relative=Param(True))
def gun_tilt(ctx, x=0.0, y=0.0, relative=True):
    """Gun tilt (logical units) steers the beam from the gun onto the column axis: maximises the current."""
    r = _deflector(ctx, "gun_tilt", x, y, relative, 1.0)
    r["screen current (nA)"] = round(float(ctx.m.detectors.screen.measure_current()) * 1e9, 4)
    return r


@function("Illumination", "Gun shift", x=Param(0.0, step=0.01), y=Param(0.0, step=0.01), relative=Param(True))
def gun_shift(ctx, x=0.0, y=0.0, relative=True):
    """Gun shift (logical units) moves the source laterally: aligned when the spot stays put between spot sizes."""
    return _deflector(ctx, "gun_shift", x, y, relative, 1.0)


@function("Illumination", "Condenser stigmator", x=Param(0.0, step=0.01), y=Param(0.0, step=0.01), relative=Param(True))
def condenser_stigmator(ctx, x=0.0, y=0.0, relative=True):
    """Condenser stigmator (logical units): makes the spread beam round."""
    s = ctx.m.optics.stigmators
    p = s.condenser_stigmator
    s.condenser_stigmator = Point(p.x + x, p.y + y) if relative else Point(x, y)
    p = s.condenser_stigmator
    return {"x": round(p.x, 5), "y": round(p.y, 5)}


@function("Illumination", "Measure the beam",
          exposure=Param(0.02, 0.001, 5, unit="s"))
def measure_beam(ctx, exposure=0.02):
    """Camera measurement of the lit area: centroid (field half-widths, x right, y up), radius and ellipticity
    from the pixels above 25 % of the peak, and the screen current."""
    a, px = ctx.acquire(exposure=exposure)
    peak = np.percentile(a, 99.95)
    ys, xs = np.nonzero(a > 0.25 * peak)
    ctx.image(a, "camera", pixel_size=px)
    if len(xs) < 4:
        return {"beam": "not found (blanked, valves closed or far off the field)"}
    n = a.shape[0]
    u, v = (xs + 0.5) / (n / 2) - 1, 1 - (ys + 0.5) / (n / 2)
    c = np.array([u.mean(), v.mean()])
    l1, l2 = sorted(np.linalg.eigvalsh(np.cov(np.vstack([u - c[0], v - c[1]]))), reverse=True)
    return {"centroid x": round(c[0], 4), "centroid y": round(c[1], 4),
            "radius (half field)": round(2 * math.sqrt((l1 + l2) / 2), 4),
            "radius (µm)": round(2 * math.sqrt((l1 + l2) / 2) * px * n / 2 * 1e6, 3),
            "ellipticity": round(1 - math.sqrt(max(l2, 1e-12) / max(l1, 1e-12)), 4),
            "screen current (nA)": round(float(ctx.m.detectors.screen.measure_current()) * 1e9, 4)}
