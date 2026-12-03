"""
A minimal stand-alone microscope around a multiscale specimen, for notebooks and tests without the twin page:

    tem = VirtualTEM(build("MgO_cubes_on_lacey"))
    tem.move_to(12_000, -3_500)                 # stage x, y in nm (the grid centre is 0, 0)
    tem.field_nm = 200                          # or tem.magnification = 400_000 (camera-referred, 4k × 14 µm Ceta)
    r = tem.image(n=1024, defocus_nm=-60)       # {"image", "labels", "instance", "thickness_nm", "objects", ...}
    d = tem.diffraction(radius_nm=500)          # selected-area pattern
    s = tem.stem(fov_nm=10, n=256)              # HAADF / BF / DF4 segments

Images are intensities relative to the incident beam (vacuum = 1); `dose` adds Poisson noise for a given number of
electrons per Å².
"""

import math

import numpy as np

from .engine import Engine
from .wave import default_optics, scherzer_nm

CAMERA_PIXEL_UM = 14.0
CAMERA_N = 4096


class VirtualTEM:
    def __init__(self, specimen, kv=200, Cs_mm=1.2, alpha_mrad=0.2, Cc_mm=1.4, dE_eV=0.8, **engine_kw):
        self.specimen = specimen
        self.engine = Engine(specimen, **engine_kw)
        self.kv = kv
        self.Cs_mm, self.alpha_mrad, self.Cc_mm, self.dE_eV = Cs_mm, alpha_mrad, Cc_mm, dE_eV
        self.x, self.y = 0.0, 0.0
        self.alpha, self.beta = 0.0, 0.0
        self.field_nm = 2000.0
        self.defocus_nm = 0.0
        self.A1_nm, self.phiA1 = 0.0, 0.0
        self.objective_aperture_mrad = None
        self.beam_tilt_mrad = (0.0, 0.0)
        self.rotation_deg = 0.0

    # ------------------------------------------------------------------ controls
    def move_to(self, x_nm, y_nm):
        self.x, self.y = float(x_nm), float(y_nm)

    def move_by(self, dx_nm, dy_nm):
        self.x += dx_nm
        self.y += dy_nm

    def tilt_to(self, alpha_deg=0.0, beta_deg=0.0):
        self.alpha, self.beta = float(alpha_deg), float(beta_deg)

    @property
    def magnification(self):
        return CAMERA_N * CAMERA_PIXEL_UM * 1e3 / self.field_nm

    @magnification.setter
    def magnification(self, m):
        self.field_nm = CAMERA_N * CAMERA_PIXEL_UM * 1e3 / float(m)

    def scherzer(self):
        return scherzer_nm(self.kv, self.Cs_mm)

    def optics(self, defocus_nm=None, aperture_mrad="keep", beam_tilt_mrad=None):
        ap = self.objective_aperture_mrad if aperture_mrad == "keep" else aperture_mrad
        o = default_optics(self.kv, self.defocus_nm if defocus_nm is None else defocus_nm, self.Cs_mm, self.A1_nm, self.phiA1,
                           alpha_mrad=self.alpha_mrad, Cc_mm=self.Cc_mm, dE_eV=self.dE_eV, obj_in=ap is not None,
                           obj_r_mrad=ap or 10.0, tau_mrad=beam_tilt_mrad or self.beam_tilt_mrad, field_nm=self.field_nm)
        return o

    # ------------------------------------------------------------------ acquisition
    def image(self, n=512, field_nm=None, defocus_nm=None, aperture_mrad="keep", beam_tilt_mrad=None, dose=None, seed=None,
              lod=None, truth=True):
        f = self.field_nm if field_nm is None else field_nm
        o = self.optics(defocus_nm, aperture_mrad, beam_tilt_mrad)
        r = self.engine.image(o, (self.x, self.y), f, n, rot_rad=math.radians(self.rotation_deg), stage_deg=(self.alpha, self.beta),
                              lod=lod, truth=truth)
        if dose:
            rng = np.random.default_rng(seed)
            px_A = r["px_nm"] * 10
            lam = np.clip(r["image"], 0, None) * dose * px_A * px_A
            r["counts"] = rng.poisson(lam).astype(np.float32)
            r["image_noisy"] = r["counts"] / (dose * px_A * px_A)
        r["stage_nm"] = (self.x, self.y)
        r["field_nm"] = f
        return r

    def diffraction(self, radius_nm=500.0, n=512, field_mrad=80.0, convergence_mrad=0.15):
        o = self.optics()
        c = (np.arange(n) - (n - 1) / 2) * field_mrad / n
        QX, QY = np.meshgrid(c, -c)
        psf = 1 / (1 + np.exp(np.clip((np.hypot(QX, QY) - max(convergence_mrad, field_mrad / n)) / (0.3 * field_mrad / n), -50, 50)))
        return self.engine.diffraction(o, (self.x, self.y), radius_nm, n, field_mrad, (self.alpha, self.beta), psf=psf)

    def stem(self, fov_nm=20.0, n=256, alpha_mrad=10.0, df_nm=0.0, src_nm=0.05, detectors=None, rot_deg=0.0, dwell_us=None,
             current_pA=50.0, seed=None):
        o = self.optics()
        o["stem"] = {"on": True, "alpha_mrad": alpha_mrad, "df_nm": df_nm, "A1_nm": 0.0, "phiA": 0.0, "src_nm": src_nm}
        dets = detectors or {"HAADF": (60.0, 200.0), "BF": (0.0, 5.0), "DF4/Segment1": (12.0, 40.0), "DF4/Segment2": (12.0, 40.0),
                             "DF4/Segment3": (12.0, 40.0), "DF4/Segment4": (12.0, 40.0)}
        r = self.engine.stem(o, (self.x, self.y), fov_nm, n, math.radians(rot_deg), (self.alpha, self.beta), dets)
        if dwell_us:
            rng = np.random.default_rng(seed)
            ne = current_pA * 1e-12 / 1.602e-19 * dwell_us * 1e-6
            r["counts"] = {k: rng.poisson(np.clip(v, 0, None) * ne).astype(np.float32) for k, v in r["E"].items()}
        return r

    def truth(self, field_nm=None):
        f = self.field_nm if field_nm is None else field_nm
        h = f / 2
        return self.specimen.truth(self.x - h, self.y - h, self.x + h, self.y + h)
