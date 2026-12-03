"""Low-magnification image formation with the objective switched off."""
from __future__ import annotations

import numpy as np


FOCUS_LENS = "diffraction_lens"
SAMPLE_NAME = "Copper mesh with perforated carbon support"


def configure(tree, program, fields):
    entry = tree["entry1"]
    inst = entry["measurement"]["instrument"]
    col = inst["ebeam_column"]
    for name, field in zip(["objective_lens", *program["lenses"]], [0.0, *fields]):
        model = col[name]["optics_model"]
        model["peak_field"] = {"value": float(field), "@units": "T"}
        model["excitation"] = {"@NX_class": "NXparameters", "mode": "fixed"}
    col["operation_mode"] = "TEM low magnification"
    col["c2_lens"]["optics_model"]["excitation"] = {
        "@NX_class": "NXparameters", "mode": "focus", "rays": "illumination",
        "target": "c2_aperture", "offset": program["condenser_crossover_offset"],
    }
    inst["optics"]["operation_mode"] = "TEM low magnification"
    inst["optics"]["probe"] = "divergent"
    inst["optics"].pop("semi_convergence_angle", None)
    entry["experiment_description"] = "Low-magnification bright-field projection on the BM-Ceta"
    sample = entry["sample"]
    entry["sample"] = {
        key: sample[key] for key in ("@NX_class", "depends_on", "transformations") if key in sample
    } | {"name": SAMPLE_NAME, "is_simulation": True, "physical_form": "mesh and perforated film"}


def focus(tw, nominal, defocus_nm):
    """Set object-referred defocus with the diffraction lens alone."""
    from scipy.optimize import brentq

    rs, zs, zd = tw.rs, tw.sample_z, tw.detector.z
    lens = tw.scope.element(FOCUS_LENS)

    def transfer():
        matrix = rs.transfer(zs, zd)["M_kin"]
        A, B = matrix[:2, :2], matrix[:2, 2:]
        # A^-1 B is the effective distance from the specimen to the conjugate plane.
        return A, np.linalg.solve(A, B)

    A, axial_shift = transfer()
    if not np.allclose(np.linalg.svd(A, compute_uv=False), nominal, rtol=0.005) or \
            np.linalg.norm(axial_shift, ord=2) > 0.5e-6:
        raise RuntimeError(f"LM projector did not form a focused {nominal:g}× image at the camera")
    target = defocus_nm * 1e-9
    if abs(np.trace(axial_shift) / 2 - target) > 1e-9:
        field = lens.strength

        def residual(field_t):
            lens.strength = field_t
            rs.refresh()
            return np.trace(transfer()[1]) / 2 - target

        lo, hi = field * 0.95, field * 1.05
        if residual(lo) * residual(hi) > 0:
            raise ValueError(f"LM defocus {defocus_nm:g} nm is outside the diffraction-lens focus range")
        lens.strength = brentq(residual, lo, hi, xtol=1e-12)
        rs.refresh()
        _, axial_shift = transfer()
    return float(np.trace(axial_shift) / 2 * 1e9)


def image(tw, state):
    """Return a first-order bright-field image of the reference mesh and its lateral magnification.

    The direct beam and a small-angle scattered component are projected separately,
    using the same condenser and post-specimen aperture geometry as the ray trace.
    """
    from .multiscale.geometry import Grid, Support

    rs, sc, det = tw.rs, tw.scope, tw.detector
    zs, zg = tw.sample_z, sc.source.z
    incident, chief = rs._paraxial_map(zg, zs)
    source_angle_from_position = np.linalg.inv(incident[:2, 2:])
    incident_slope = incident[2:, 2:] @ source_angle_from_position
    outgoing, camera_chief = rs._paraxial_map(zs, det.z, ref=chief, eps_x=1e-9, eps_t=1e-7)
    A, B = outgoing[:2, :2], outgoing[:2, 2:]
    projection = A + B @ incident_slope
    inverse = np.linalg.inv(projection)
    magnification = float(np.sqrt(abs(np.linalg.det(projection))))

    x, y = ((np.arange(n) - (n - 1) / 2) * pixel for n, pixel in zip(det.npix, det.pixel_size))
    detector_xy = np.stack(np.meshgrid(x, y, indexing="ij"), axis=-1)
    detector_xy = detector_xy @ det.R[:2, :2].T + det.center[:2]
    direct_xy = (detector_xy - camera_chief[:2]) @ inverse.T  # relative to the chief ray at the specimen
    stops = []
    for ap in sc.elements:
        if ap.model != "aperture" or ap.z >= det.z:
            continue
        if ap.z < zs:
            matrix, aperture_chief = rs._paraxial_map(zg, ap.z)
            pos = matrix[:2, 2:] @ source_angle_from_position
            ang = np.zeros((2, 2))
        else:
            matrix, aperture_chief = rs._paraxial_map(zs, ap.z, ref=chief, eps_x=1e-9, eps_t=1e-7)
            ang = matrix[:2, 2:]
            pos = matrix[:2, :2] + ang @ incident_slope
        stops.append((pos.T, ang, aperture_chief[:2] - ap.center[:2], ap.params["diameter"] / 2))

    grid = Grid()
    support = Support(kind="quantifoil", pitch_um=4.0, hole_d_um=(2.0, 2.0))
    px_nm = det.pixel_size[0] * 1e9 / magnification
    stage = state["S"].get("stage") or {}
    shift_nm = chief[:2] * 1e9 + np.array([stage.get("x", 0.0), stage.get("y", 0.0)])

    def transmission(angle, scattered):
        xy = direct_xy - inverse @ B @ angle
        passed = np.ones(xy.shape[:-1], dtype=bool)
        for pos, ang, offset, radius in stops:
            ap_xy = xy @ pos + ang @ angle + offset
            passed &= np.sum(ap_xy**2, axis=-1) <= radius**2
        X, Y = np.moveaxis(xy * 1e9 + shift_nm, -1, 0)
        mesh = 1 - grid.bar_cover(X, Y, px_nm)
        film = support.cover(support.film_sd(X, Y), px_nm) * ~grid.outside(X, Y)
        return passed * mesh * (0.15 * film if scattered else 1 - 0.25 * film)

    out = transmission(np.zeros(2), scattered=False)
    # Three-node quadrature for the near-axis scattered component within the paraxial range.
    angles = np.sqrt(3) * 0.4e-3 * np.array([-1, 0, 1])
    weights = (1 / 6, 2 / 3, 1 / 6)
    for ax, wx in zip(angles, weights):
        for ay, wy in zip(angles, weights):
            out += wx * wy * transmission(np.array([ax, ay]), scattered=True)

    # Also export a numerical ray trace through the configured fields and stops.
    rays = rs.point_source_rays(tw.illumination_aperture(), n_grid=17, n_rim=48)
    traced = rs.trace(rays, planes=[(zs, "sample"), (det.z, det.name)])
    tw.store.add_rays("pure_state", traced, "Illumination bundle through the LM column")
    tw.store.add_design(rs)
    tw.store.add_image("low_magnification", out, "Low magnification at the BM-Ceta",
                       det.pixel_size, "relative incident intensity", det.npix, log_signal=False)
    return out, magnification
