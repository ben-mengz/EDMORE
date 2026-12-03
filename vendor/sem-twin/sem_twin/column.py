"""
Gemini column model: probe current, convergence angle, probe size, defocus / astigmatism / aperture misalignment.

First-order electron optics, calibrated so the probe size at the best conditions meets the resolution in the
instrument profile (objective: resolution_spec_nm):

    d^2 = d_gun^2 + d_diffraction^2 + d_spherical^2 + d_chromatic^2           (quadrature sum, FWHM)

    d_gun = (2/pi) sqrt(I / (B_r V)) / alpha      source image for probe current I, reduced brightness B_r
    d_dif = 0.61 lambda / alpha
    d_sph = 0.5 Cs alpha^3
    d_chr = Cc alpha dE / E_eff                   E_eff: the Gemini beam booster keeps the beam at E + booster

All lengths in metres unless the name says otherwise.
"""

import math

E_CHARGE = 1.602176634e-19


def interp_current(kv, kvs, amps):
    """Probe current (A) at kv from a measured row; log-log between points, held at the ends."""
    pts = sorted((float(k), float(a)) for k, a in zip(kvs, amps) if a is not None and float(a) > 0)
    if not pts:
        return 1e-10
    if kv <= pts[0][0]:
        return pts[0][1]
    if kv >= pts[-1][0]:
        return pts[-1][1]
    for (k0, a0), (k1, a1) in zip(pts, pts[1:]):
        if k0 <= kv <= k1:
            f = math.log(kv / k0) / math.log(k1 / k0) if k1 > k0 else 0.0
            return math.exp(math.log(a0) + f * (math.log(a1) - math.log(a0)))
    return pts[-1][1]


def wavelength_m(volts):
    v = max(float(volts), 1.0)
    return 1.226e-9 / math.sqrt(v * (1 + 0.978e-6 * v))


class Column:
    def __init__(self, profile):
        self.p = profile
        obj = profile["objective"]
        self.apertures_um = [float(a) for a in profile["apertures_um"]]
        self.alpha_ref = obj["alpha_mrad_30um_wd5"] * 1e-3
        self.cs5 = obj["cs_mm_at_wd5"] * 1e-3
        self.cc5 = obj["cc_mm_at_wd5"] * 1e-3
        self.dE = float(profile["gun"]["energy_spread_eV"])
        self.Br = float(profile["gun"]["brightness_A_m2_sr_V"])     # float(): YAML reads 1.0e8 as text
        eht = profile["eht"]
        self.booster_v = eht.get("beam_booster_kv", 0.0) * 1e3
        self.booster_below_v = eht.get("booster_below_kv", 0.0) * 1e3
        pc = profile["probe_current_A"]
        self.i_min, self.i_max_total, self.i_per_um2 = (float(pc[k]) for k in ("min", "max", "per_um2_at_20kv"))
        self.hc_factor = profile.get("high_current_factor", 4.0)
        resp = (profile.get("_calibration") or {}).get("response") or {}
        self.alpha_scale = float(resp.get("alpha_scale", 1.0))       # convergence angle measured through focus
        self.table = resp.get("probe_current") or None                # measured AP_IPROBE per aperture / HC / kV
        from .calibration import mat
        self.stig_m = mat(resp.get("stigmator_sep_um_per_pct"), [[1.0, 0.0], [0.0, 1.0]])
        self.ap_k = mat(resp.get("aperture_shift_per_defocus_per_pct"), [[0.004, 0.0], [0.0, 0.004]])
        self.kq = float(resp.get("stig_centring_m_per_pct2", 1.5e-9))
        self.probe_scale = float(resp.get("probe_scale", 1.0))      # measured edge width / this model
        self._calib = self._calibrate(obj.get("resolution_spec_nm") or {})

    # ------------------------------------------------------------------ geometry
    def alpha(self, aperture_index, wd_m):
        d_um = self.apertures_um[aperture_index]
        wd_mm = max(wd_m * 1e3, 0.3)
        return self.alpha_ref * (d_um / 30.0) * (8.0 / (wd_mm + 3.0)) * self.alpha_scale

    def aberrations(self, wd_m):
        f = (max(wd_m * 1e3, 0.3) + 3.0) / 8.0
        return self.cs5 * f ** 2, self.cc5 * f

    def current_range(self, aperture_index, high_current, volts):
        """(min, max) probe current with this aperture."""
        if self.table:                                   # calibrated: SmartSEM's AP_IPROBE for this aperture and HC
            row = self.table.get("%d,%s" % (aperture_index, "On" if high_current else "Off"))
            if row:
                i = interp_current(volts / 1e3, self.table["kv"], row)
                return i, i
        d_um = self.apertures_um[aperture_index]
        imax = self.i_per_um2 * d_um ** 2 * (0.6 + 0.4 * min(volts, 30e3) / 20e3)
        if high_current:
            imax *= self.hc_factor
        imax = min(imax, self.i_max_total)
        return min(self.i_min, imax), imax

    # ------------------------------------------------------------------ probe
    def _raw_probe(self, volts, current, aperture_index, wd_m):
        a = self.alpha(aperture_index, wd_m)
        cs, cc = self.aberrations(wd_m)
        v = max(volts, 20.0)
        e_eff = v + (self.booster_v if v < self.booster_below_v else 0.0)
        d_gun = (2 / math.pi) * math.sqrt(max(current, 1e-15) / (self.Br * v)) / a
        d_dif = 0.61 * wavelength_m(v) / a
        d_sph = 0.5 * cs * a ** 3
        d_chr = cc * a * self.dE / e_eff * math.sqrt(e_eff / v)   # booster: smaller chromatic blur at low kV
        return math.sqrt(d_gun ** 2 + d_dif ** 2 + d_sph ** 2 + d_chr ** 2)

    def _best_raw(self, volts):
        return min(self._raw_probe(volts, 20e-12, i, 1.0e-3) for i in range(len(self.apertures_um)))

    def _calibrate(self, spec):
        pts = sorted((float(kv), float(nm) * 1e-9) for kv, nm in spec.items())
        return [(math.log(kv), math.log(nm / self._best_raw(kv * 1e3))) for kv, nm in pts]

    def _calib_factor(self, volts):
        if not self._calib:
            return 1.0
        x = math.log(max(volts, 20.0) / 1e3)
        pts = self._calib
        if x <= pts[0][0]:
            return math.exp(pts[0][1])
        if x >= pts[-1][0]:
            return math.exp(pts[-1][1])
        for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
            if x0 <= x <= x1:
                return math.exp(y0 + (y1 - y0) * (x - x0) / (x1 - x0))
        return 1.0

    def probe_size(self, volts, current, aperture_index, wd_m):
        """Probe diameter (FWHM, m) at best focus, no astigmatism."""
        return self._raw_probe(volts, current, aperture_index, wd_m) * self._calib_factor(volts) * self.probe_scale

    # ------------------------------------------------------------------ point spread function
    def psf(self, st, defocus_m):
        """Elliptical Gaussian PSF of the current state: (sigma_u, sigma_v, angle_rad, shift_x_m, shift_y_m).

        defocus_m = focus setting (AP_WD) - true distance to the specimen surface.
        Residual astigmatism (hidden + stigmator) separates the two line foci by +-A; the stigmator X / Y act on
        two orientations 45 degrees apart.  A misaligned aperture blurs (coma) and moves the image with focus.
        """
        a = self.alpha(st.aperture, st.wd)
        sig_p = self.probe_size(st.volts, st.current, st.aperture, st.wd) / 2.355
        ax = st.hidden["stig_x"] + st.stig_x
        ay = st.hidden["stig_y"] + st.stig_y
        m = self.stig_m                                        # line-focus separation (um) per % (calibration)
        vx, vy = m[0][0] * ax + m[0][1] * ay, m[1][0] * ax + m[1][1] * ay
        A = 0.5e-6 * math.hypot(vx, vy)                        # uncalibrated: 1 % stigmator ~ 1 um separation
        ang = 0.5 * math.atan2(vy, vx)
        su = math.hypot(sig_p, 0.5 * a * (defocus_m + A))
        sv = math.hypot(sig_p, 0.5 * a * (defocus_m - A))
        rx = st.hidden["ap_x"] + st.ap_align_x
        ry = st.hidden["ap_y"] + st.ap_align_y
        coma = 0.04e-9 * math.hypot(rx, ry) * (a / self.alpha_ref)  # nm-scale blur from an off-axis aperture
        su, sv = math.hypot(su, coma), math.hypot(sv, coma)
        k = self.ap_k                                          # image shift per defocus per % misalignment (2 x 2)
        # an off-centre stigmator also deflects: the image moves when the stigmator changes (stig wobble)
        qx = st.hidden.get("sa_x", 0.0) + getattr(st, "stig_align_x", 0.0)
        qy = st.hidden.get("sa_y", 0.0) + getattr(st, "stig_align_y", 0.0)
        kq = self.kq                                           # m per (% stigmator x % centring error)
        return (su, sv, ang, (k[0][0] * rx + k[0][1] * ry) * defocus_m + kq * st.stig_x * qx,
                (k[1][0] * rx + k[1][1] * ry) * defocus_m + kq * st.stig_y * qy)

    def optics(self, st):
        """Numbers for the ray diagram and the status: angles, probe contributions, misalignments."""
        a = self.alpha(st.aperture, st.wd)
        v = max(st.volts or st.target_volts, 20.0)
        cs, cc = self.aberrations(st.wd)
        e_eff = v + (self.booster_v if v < self.booster_below_v else 0.0)
        f = self._calib_factor(v) * self.probe_scale
        d_gun = (2 / math.pi) * math.sqrt(max(st.current, 1e-15) / (self.Br * v)) / a * f
        d_dif = 0.61 * wavelength_m(v) / a * f
        d_sph = 0.5 * cs * a ** 3 * f
        d_chr = cc * a * self.dE / e_eff * math.sqrt(e_eff / v) * f
        lo, hi = self.current_range(st.aperture, st.high_current, st.target_volts)
        ax = st.hidden["stig_x"] + st.stig_x
        ay = st.hidden["stig_y"] + st.stig_y
        return {"alpha_mrad": a * 1e3, "aperture_um": self.apertures_um[st.aperture],
                "current_fraction": min(st.current / hi, 1.0) if hi else 1.0, "i_max_pA": hi * 1e12,
                "cs_mm": cs * 1e3, "cc_mm": cc * 1e3,
                "booster_kv": (self.booster_v / 1e3) if v < self.booster_below_v else 0.0,
                "probe_parts_nm": {"source": d_gun * 1e9, "diffraction": d_dif * 1e9, "spherical": d_sph * 1e9,
                                   "chromatic": d_chr * 1e9},
                "astig_um": 0.5 * math.hypot(ax, ay), "astig_angle_deg": math.degrees(0.5 * math.atan2(ay, ax)),
                "astig_xy_um": [0.5 * ax, 0.5 * ay],
                "aperture_offset_pct": [st.hidden["ap_x"] + st.ap_align_x, st.hidden["ap_y"] + st.ap_align_y],
                "stig_centre_pct": [st.hidden.get("sa_x", 0.0) + st.stig_align_x,
                                    st.hidden.get("sa_y", 0.0) + st.stig_align_y]}
