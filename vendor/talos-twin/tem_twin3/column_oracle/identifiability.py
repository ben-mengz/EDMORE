"""
Which hidden parameters can a given set of experiments determine? A Fisher-information (Cramer-Rao) analysis on the
public nominal column.

The model is the oracle's physics with the nominal design (``NominalModel``): you choose a set of command settings
(an experiment design) and the noise of what you can measure in the images; ``fisher`` returns the smallest
standard deviation any unbiased estimator can reach for every hidden parameter of a level, and the correlations
between them. Use it to plan experiments before spending acquisitions on the oracle, and to back up the
well / coarse / not-identifiable map of your submission.

Observables per setting (all of them can be measured from camera images of the calibration specimen, with and
without the specimen and in image or diffraction conditions):

    beam position at the specimen (x, y)        illuminated area against the grating
    beam tilt at the specimen (x, y)            shift of the diffraction pattern
    beam position on the camera (x, y)          specimen out
    illuminated radius, convergence angle       image of the grating / diffraction-disc size
    spot radius on the camera                   specimen out
    magnification, rotation, defocus            grating period and direction, image sharpness / defocus series
                                                (defocus to 2 nm or 1 % of its value, whichever is larger)
"""
from __future__ import annotations

import math
from typing import Dict, List, Sequence

import numpy as np

from .oracle import ColumnOracle, LEVELS, PRIOR, LENSES_ALL, DEFLECTORS_ALL, CAMERA

NOISE = {"beam_spec_px": 2.0, "tilt_rad": 1e-5, "beam_cam_m": 28e-6, "radius_rel": 0.01, "conv_rel": 0.02,
         "spot_rel": 0.01, "mag_rel": 1e-3, "rotation_rad": 1e-3, "defocus_m": 2e-9,
         "defocus_rel": 0.01}


class NominalModel(ColumnOracle):
    """The oracle's physics with every hidden parameter at its nominal value (or values you set)."""

    def __init__(self, level="L1", **kw):
        super().__init__(level, seed=0, **kw)
        self.truth_values = {n: {k: self.public_nominal[n].get(k, 0.0) for k in v} | (
            {"hysteresis": 0.0} if "hysteresis" in v else {}) for n, v in self.truth_values.items()}
        for n, v in self.truth_values.items():
            if "gain" in v:
                v["gain"] = 1.0
        self.base = {(n, k): v for n, d in self.truth_values.items() for k, v in d.items()}
        self._apply_static()

    def set_params(self, values: Dict[tuple, float]):
        for (n, k), v in values.items():
            self.truth_values[n][k] = v
        self._apply_static()
        self._cache.clear()

    def observables(self, noise=NOISE):
        """Observables of the present command setting, with their 1-sigma noise."""
        self._apply_commands()
        rs, sc = self.rs, self.scope
        z_spec, z_cam = sc.sample.z, sc.detector(CAMERA).z
        rays = rs.point_source_rays("c2_aperture", n_grid=1, n_rim=8)
        tr = rs.trace(rays, planes=[(z_spec, "spec"), (z_cam, "cam")], apertures=False)
        s, _ = tr.at("spec"); c, _ = tr.at("cam")
        Mk, _ = rs._paraxial_map(z_spec, z_cam)
        A, B = Mk[:2, :2], Mk[:2, 2:]
        M = math.sqrt(abs(np.linalg.det(A)))
        rot = math.atan2(A[1, 0] - A[0, 1], A[0, 0] + A[1, 1])
        dfoc = np.linalg.solve(A, B)[0, 0]
        r_spec = np.sqrt(np.mean(np.sum((s[1:, :2] - s[0, :2]) ** 2, 1)))
        a_spec = np.sqrt(np.mean(np.sum((s[1:, 2:] - s[0, 2:]) ** 2, 1)))
        r_cam = np.sqrt(np.mean(np.sum((c[1:, :2] - c[0, :2]) ** 2, 1)))
        px = noise["beam_spec_px"] * 14e-6 / M
        y = [s[0, 0], s[0, 1], s[0, 2], s[0, 3], c[0, 0], c[0, 1], math.log(r_spec), math.log(a_spec),
             math.log(r_cam), math.log(M), rot, dfoc]
        sg = [px, px, noise["tilt_rad"], noise["tilt_rad"], noise["beam_cam_m"], noise["beam_cam_m"],
              noise["radius_rel"], noise["conv_rel"], noise["spot_rel"], noise["mag_rel"], noise["rotation_rad"],
              max(noise["defocus_m"], noise["defocus_rel"] * abs(dfoc))]
        return np.array(y), np.array(sg)


def default_design(level="L1", rich=True) -> List[dict]:
    """Command settings: every hidden lens stepped, every hidden deflector excited alone and with its neighbours
    changed. Each setting is {"lens": {name: excitation}, "deflector": {name: (x, y)}}."""
    L = LEVELS[level]
    steps = (-0.1, -0.03, 0.03, 0.1) if rich else (-0.03, 0.03)
    out = [dict(lens={}, deflector={})]
    for n in L["lenses"]:
        for s in steps:
            out.append(dict(lens={n: 1 + s}, deflector={}))
    near = {"gun_deflector": ["c1_lens", "c2_lens"], "beam_deflector_upper": ["c3_lens", "mini_condenser"],
            "beam_deflector_lower": ["c3_lens", "mini_condenser"],
            "image_deflector_upper": ["diffraction_lens", "intermediate_lens"],
            "image_deflector_lower": ["diffraction_lens", "intermediate_lens"]}
    test = {"gun_deflector": 0.6, "beam_deflector_upper": 3.0, "beam_deflector_lower": 3.0,
            "image_deflector_upper": 0.3, "image_deflector_lower": 0.3}
    for d in L["deflectors"]:
        for xy in ((test[d], 0.0), (0.0, test[d])):
            out.append(dict(lens={}, deflector={d: xy}))
            if rich:
                for n in near[d]:
                    for s in (-0.1, 0.1):
                        out.append(dict(lens={n: 1 + s}, deflector={d: xy}))
    return out


STEP = {"z_mm": 0.1, "half_width_mm": 0.05, "gain": 1e-3, "hysteresis": 1e-4, "gain_mT_per_unit": 1e-3,
        "rotation_deg": 0.2}


def _run(model, design, noise):
    ys, ss = [], []
    for st in design:
        model.reset()
        for n, v in st["lens"].items():
            model.set_lens(n, v)
        for n, v in st["deflector"].items():
            model.set_deflector(n, *v)
        y, s = model.observables(noise)
        ys.append(y); ss.append(s)
    return np.concatenate(ys), np.concatenate(ss)


def fisher(level="L1", design: Sequence[dict] = None, noise=NOISE, model: NominalModel = None, verbose=True):
    """Cramer-Rao bounds (posterior with the prior of the challenge) for every hidden parameter of ``level``."""
    model = model or NominalModel(level)
    design = design if design is not None else default_design(level)
    keys = sorted(model.base)
    y0, sig = _run(model, design, noise)
    J = np.zeros((len(y0), len(keys)))
    for j, k in enumerate(keys):
        h = STEP[k[1]]
        model.set_params({k: model.base[k] + h}); yp, _ = _run(model, design, noise)
        model.set_params({k: model.base[k] - h}); ym, _ = _run(model, design, noise)
        model.set_params({k: model.base[k]})
        J[:, j] = (yp - ym) / (2 * h)
        if verbose:
            print("\r%d/%d parameters" % (j + 1, len(keys)), end="", flush=True)
    if verbose:
        print()
    from .score import prior_sigma
    prior = np.array([prior_sigma(k[1], model.public_nominal[k[0]]) for k in keys])
    ok = np.isfinite(y0) & np.all(np.isfinite(J), 1) & np.isfinite(sig)   # drop settings where rays are lost
    J, sig, y0 = J[ok], sig[ok], y0[ok]
    Jw = J / sig[:, None]
    C = np.linalg.inv(Jw.T @ Jw + np.diag(1 / prior ** 2))
    std = np.sqrt(np.diag(C))
    R = C / np.outer(std, std)
    rows = []
    for k, s, p in zip(keys, std, prior):
        r = s / p
        rows.append(dict(parameter="%s.%s" % k, crb=float(s), prior=float(p), ratio=float(r),
                         verdict="well" if r < 0.1 else "coarse" if r < 0.5 else "not"))
    return dict(rows=rows, correlation=R, keys=["%s.%s" % k for k in keys], n_settings=len(design),
                n_observables=len(y0))
