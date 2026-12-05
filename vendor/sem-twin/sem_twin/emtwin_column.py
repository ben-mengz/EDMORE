"""
GeminiSEM 500 probe from emtwin ray tracing (column_model: emtwin), rescaled to the SmartSEM calibration.

The first-order model in column.py adds the source image, diffraction, Cs and Cc blur of fixed formulas in quadrature.
This model traces rays instead. It uses emtwin (EDMORE's vendor/emtwin) through the GeminiSEM 500 column in
instruments/geminisem_500_column.yaml: Schottky source, condenser, aperture strip, beam booster and Gemini objective.
For every high tension, condenser excitation and working distance, emtwin gives:

* the convergence semi-angle per micrometre of aperture;
* the demagnification of the source;
* the spherical and chromatic aberration of the probe;
* the focus shift per change of objective excitation.

The probe is then computed by wave optics: aperture, defocus, Cs, chromatic defocus spread and the Gaussian source
image. Its d50 (the diameter that holds half of the current; it equals the FWHM of a Gaussian) is the twin's probe
size. The PSF of the images keeps the elliptical-Gaussian form of column.py, with this probe size, emtwin's
convergence angle for the geometric defocus and astigmatism blur, and the calibrated stigmator and aperture responses.

Four numbers tie emtwin to the real GeminiSEM 500:

* convergence semi-angle: 7.46 mrad (calibration checks.alpha_mrad, measured through focus on the instrument) with the
  20 um aperture at 20 kV and WD 5 mm. The measured state is taken in the middle of the condenser's operating branch
  (see branch()). emtwin's angles are multiplied by one factor, k_alpha (0.80).
* source image: the scale of emtwin's source image, SOURCE_SCALE (0.074 times a 20 nm virtual source), makes the best
  probe at 15 kV (the smallest d50 over the apertures and the condenser branch, beams clipped by the bore excluded)
  equal the data-sheet resolution of 0.6 nm (profile objective.resolution_spec_nm). The aberration and diffraction
  floor there is 0.57 nm, so the source image is small. fit_source_scale() recomputes it.
* probe current: relative changes follow the Lagrange invariant, I ~ d^2 alpha^2 (source image d, angle alpha).
  The scale is SmartSEM's AP_IPROBE: the reference state (20 um aperture, reference condenser) gives the calibrated
  probe current at every high tension (response.probe_current, row "0,Off"). The detector calibration (detected
  electrons per incident electron) was measured against AP_IPROBE, so images keep their calibrated noise. (With the
  gun's reduced brightness of 1e8 A/m^2/sr/V and this source image, the absolute currents would be about 100 times
  smaller.)
* Cs and Cc are scaled to the profile's objective values at WD 5 mm (1.3 mm, 1.6 mm), here at 15 kV and the
  reference condenser. emtwin supplies how they change with high tension, condenser and working distance.

Probe current is the SmartSEM control (AP_IPROBE). Like the Gemini, the twin finds the condenser excitation that gives
it with the chosen aperture and high-current mode, on the branch of the condenser where the current falls
monotonically with its excitation (branch()). The twin also lets you set the condenser directly
(AP_TWIN_CONDENSER: 1.0 = 20 mT peak field at 30 kV, scaled with the beam momentum, 0.3-30, both crossover branches).
AP_IPROBE then reads back the current that results.

Beam booster: the liner tube keeps the beam at EHT + 8 kV down to 1 mm below the objective's pole-piece exit, where
it is retarded to the landing energy. Fast through the magnetic field and retarded only in the gap above the
specimen, the beam sees Cs and Cc fall at low kV (1 kV: Cs 0.57 mm, Cc 0.53 mm), as in the Gemini objective. Best
probes: 1.4 nm at 1 kV (data sheet 1.1 nm), 1.2 nm at 2 kV, 0.8 nm at 5 kV, 0.57 nm at 15 kV, 0.47 nm at 30 kV.
"""
from __future__ import annotations

import copy
import logging
import math
import threading
from functools import lru_cache
from pathlib import Path

import numpy as np

from .column import Column

log = logging.getLogger("sem_twin.emtwin")

COLUMN_FILE = Path(__file__).resolve().parent.parent / "instruments" / "geminisem_500_column.yaml"
SOURCE_NM = 20.0                    # emtwin virtual source size (FWHM) before the calibration scale
SOURCE_SCALE = 0.0744422           # source-image scale from EmtwinColumn.fit_source_scale(): best probe at 15 kV = 0.6 nm
COND_REF_T = 0.02                   # condenser peak field (T) at excitation 1.0 and 30 kV (emtwin design value)
COND_RANGE = (0.3, 30.0)            # AP_TWIN_CONDENSER limits (the whole lens, both crossover branches)
BRANCH_GRID = 32                    # condenser points per high tension to find the operating branch
ALPHA_MAX = 0.03                    # rad: larger angles are cut by the objective bore
POLE_EXIT_MM = 255.5                # emtwin column: objective pole-piece exit; specimen z = exit + WD
REF_APERTURE, REF_KV, REF_WD_MM, ABERR_KV = 0, 20.0, 5.0, 15.0


def wavelength(kv):
    E = kv * 1e3
    return 6.62607015e-34 / math.sqrt(2 * 9.1093837e-31 * 1.602176634e-19 * E * (1 + 1.602176634e-19 * E /
                                                                                (2 * 9.1093837e-31 * 299792458.0 ** 2)))


class EmtwinColumn(Column):
    """Column with emtwin's probe. Same interface as column.Column, plus condenser control and probe details."""

    model = "emtwin"
    _st = None                                               # the twin's State, once bound

    def __init__(self, profile, column_file=None):
        super().__init__(profile)
        from . import edmore_emtwin
        edmore_emtwin.load()
        from emtwin.MicroscopeBuilder import load_tree
        self._lock = threading.RLock()
        cal = profile.get("_calibration") or {}
        checks, resp = cal.get("checks") or {}, cal.get("response") or {}
        pc = resp.get("probe_current") or {}
        row = pc.get("%d,Off" % REF_APERTURE)
        if not row:
            raise ValueError("the emtwin column needs the calibrated probe-current table (response.probe_current)")
        self.cal_kv, self.cal_I = [float(k) for k in pc["kv"]], [float(a) for a in row]
        self.alpha_ref_rad = float(checks.get("alpha_mrad", 7.45607)) * 1e-3
        self.table = None                                    # the current follows the condenser, not a table
        self.tree = load_tree(str(column_file or COLUMN_FILE))
        # the measured angle (20 um aperture, 20 kV, WD 5 mm) is taken in the middle of the condenser's branch
        c1, c2 = self.branch(REF_KV)
        self.cond_ref = round(math.sqrt(c1 * c2), 4)
        ref = self._raw(REF_KV, self.cond_ref, REF_WD_MM)
        self.k_alpha = self.alpha_ref_rad / (ref["alpha_per_um"] * self.apertures_um[REF_APERTURE])
        self.k_source = SOURCE_SCALE
        r = self._raw(ABERR_KV, self.cond_ref, REF_WD_MM)
        self.k_cs, self.k_cc = self.cs5 / r["Cs"], self.cc5 / r["Cc"]

    # ------------------------------------------------------------------ the twin's state
    def bind(self, st):
        """The twin's State: alpha() and probe_size() of the Column interface read high tension and HC from it."""
        self._st = st
        if getattr(st, "condenser", None) is None:
            st.condenser = None                              # None: follow AP_IPROBE (the Gemini's way)
        # start at the reference condenser excitation (the calibrated state) with the present aperture
        kv = round(max(st.volts or st.target_volts, 100.0) / 1e3, 3)
        st.current = self.probe(kv, self.cond_ref, st.aperture, st.high_current)["current_A"]

    def _table_current(self, kv):
        return float(np.interp(kv, self.cal_kv, self.cal_I))

    # ------------------------------------------------------------------ emtwin
    def _build(self, kv):
        from emtwin.MicroscopeBuilder import build
        from emtwin.RaySim import RaySim
        t = copy.deepcopy(self.tree)
        c = t["entry1"]["measurement"]["instrument"]["ebeam_column"]
        c["electron_source"]["voltage"] = {"value": float(kv), "@units": "kV"}
        c["electron_source"]["optics_model"]["start_potential"] = {"value": float(kv) * 1e3, "@units": "V"}
        c["electron_source"]["optics_model"]["energy_spread"] = {"value": self.dE, "@units": "eV"}
        b = self.booster_v if kv * 1e3 < self.booster_below_v else 0.0
        c["beam_booster"]["optics_model"]["step_potentials"] = {"value": [b, -b], "@units": "V"}
        sc = build(t)
        return sc, RaySim(sc, rtol=1e-8)

    def _raw(self, kv, cond, wd_mm):
        """emtwin quantities at (kV, condenser excitation, WD); a crossover right at the aperture is stepped over."""
        for step in (1.0, 1.002, 0.998, 1.01, 0.99):
            r = self._raw_exact(kv, round(cond * step, 4), wd_mm)
            if r is not None:
                return r
        raise ValueError("emtwin: no probe at condenser %.4g, %.4g kV" % (cond, kv))

    @lru_cache(maxsize=1024)
    def _raw_exact(self, kv, cond, wd_mm):
        try:
            r = self._trace(kv, cond, wd_mm)
        except (np.linalg.LinAlgError, ZeroDivisionError, FloatingPointError, ValueError):
            return None
        return r if all(np.isfinite(v) for v in r.values()) and r["alpha_per_um"] > 0 else None

    def _trace(self, kv, cond, wd_mm):
        """emtwin quantities at (kV, condenser excitation, WD the objective focuses on), about 0.1 s each."""
        kv, cond, wd_mm = float(kv), float(cond), float(wd_mm)
        with self._lock:
            sc, rs = self._build(kv)
            sc.sample.z = (POLE_EXIT_MM + wd_mm) * 1e-3
            booster_kv = self.booster_v / 1e3 if kv * 1e3 < self.booster_below_v else 0.0
            # the same command gives the same focal power: the field scales with the momentum in the column
            sc.element("condenser").params["peak_field"] = COND_REF_T * cond * math.sqrt((kv + booster_kv) / 30.0)
            ap = sc.element("aperture")
            ap.params["diameter"] = 10e-6
            rs.refresh()
            rs.solve_design(verbose=False)                   # the objective focuses on the specimen
            r = rs.point_source_rays("aperture", n_grid=1, n_rim=8)
            s, _ = rs.trace(r, planes=[(sc.sample.z, "s")], apertures=False).at("s")
            alpha = float(np.mean(np.hypot(s[1:, 2], s[1:, 3])))
            M, _ = rs._paraxial_map(sc.source.z, sc.sample.z)
            demag = math.sqrt(abs(np.linalg.det(M[:2, :2])))
            pa = rs.probe_aberrations("aperture", max_order=3, n_grid=7)
            p1 = rs.probe_aberrations("aperture", max_order=3, n_grid=5, dE=+1.0)
            p2 = rs.probe_aberrations("aperture", max_order=3, n_grid=5, dE=-1.0)
            cc = -(p1["coef"]["C10_a"] - p2["coef"]["C10_a"]) / 2 * kv * 1e3
            return dict(alpha_per_um=alpha / 10.0, demag=demag, Cs=float(pa["coef"]["C30_a"]), Cc=float(cc))

    # ------------------------------------------------------------------ probe parameters
    @staticmethod
    def _wd_key(wd_m):
        return round(max(float(wd_m) * 1e3, 0.5) * 4) / 4         # aberrations change slowly with WD: 0.25 mm steps

    def probe(self, kv, cond, aperture, high_current, wd_m=REF_WD_MM * 1e-3):
        """alpha (rad), source-image FWHM (m), current (A), Cs, Cc (m), wavelength (m) for a condenser excitation."""
        kv = max(float(kv), 0.1)
        cond = min(max(float(cond), COND_RANGE[0]), COND_RANGE[1])
        raw = self._raw(round(kv, 3), round(cond, 4), self._wd_key(wd_m))
        d_ap = self.apertures_um[int(aperture)]
        alpha = raw["alpha_per_um"] * d_ap * self.k_alpha
        d_src = SOURCE_NM * 1e-9 * raw["demag"] * self.k_source
        if high_current:
            d_src *= math.sqrt(self.hc_factor)
        I = self.Br * kv * 1e3 * math.pi ** 2 / 4 * d_src ** 2 * alpha ** 2
        if alpha > ALPHA_MAX:                                # crossover near the aperture: the objective bore limits
            I *= (ALPHA_MAX / alpha) ** 2
            alpha = ALPHA_MAX
        # on SmartSEM's AP_IPROBE scale (to which the detector calibration is tied): the reference state gives the
        # calibrated current at every high tension
        I *= self._table_current(kv) / self._ref_current_model(round(kv, 3))
        return dict(alpha=alpha, d_source_m=d_src, current_A=I, Cs=raw["Cs"] * self.k_cs, Cc=raw["Cc"] * self.k_cc,
                    wavelength=wavelength(kv), aperture_um=d_ap, kv=kv, condenser=cond, energy_spread_eV=self.dE)

    @lru_cache(maxsize=128)
    def _ref_current_model(self, kv):
        raw = self._raw(kv, self.cond_ref, REF_WD_MM)
        a = min(raw["alpha_per_um"] * self.apertures_um[REF_APERTURE] * self.k_alpha, ALPHA_MAX)
        d = SOURCE_NM * 1e-9 * raw["demag"] * self.k_source
        return self.Br * kv * 1e3 * math.pi ** 2 / 4 * d ** 2 * a ** 2

    def fit_source_scale(self, kv=15.0, target_nm=None, apertures=(1, 2, 3, 0, 4), n_cond=6):
        """The source-image scale that makes the best probe (smallest d50 over apertures and the condenser branch) at
        kv equal the data-sheet resolution (profile objective.resolution_spec_nm). Slow (a minute): its result is
        SOURCE_SCALE."""
        target = float(target_nm or (self.p["objective"].get("resolution_spec_nm") or {}).get(int(kv), 0.6)) * 1e-9
        c1, c2 = self.branch(kv)
        conds = np.round(np.geomspace(c1, c2, n_cond), 4)

        def best(k):                                       # beams clipped by the bore or above the gun's limit excluded
            self.k_source = k
            ps = [self.probe(kv, c, ap, False) for ap in apertures for c in conds]
            return min(probe_diameters(p)["d50_m"] for p in ps
                       if p["alpha"] < ALPHA_MAX * 0.999 and p["current_A"] <= self.i_max_total)
        lo, hi = 1e-3, 100.0
        for _ in range(30):
            mid = math.sqrt(lo * hi)
            lo, hi = (mid, hi) if best(mid) < target else (lo, mid)
        self.k_source = math.sqrt(lo * hi)
        EmtwinColumn._ref_current_model.cache_clear()       # it was filled with trial scales
        return self.k_source

    @lru_cache(maxsize=64)
    def branch(self, kv):
        """(c1, c2): the condenser range in which the probe current falls monotonically with the excitation.

        emtwin's condenser forms a crossover above the aperture from about 4 (in the units of AP_TWIN_CONDENSER) on.
        Just after it the beam overfills the objective bore; beyond it, a stronger condenser demagnifies the source
        more and the current falls until a second crossover approaches (about 15-20). The twin sets the probe
        current (AP_IPROBE) on this branch, like the Gemini's condenser. AP_TWIN_CONDENSER reaches the whole lens."""
        conds = np.round(np.geomspace(3.0, COND_RANGE[1], BRANCH_GRID), 4)
        rows = []
        for c in conds:                                       # current without the bore limit: (demag * alpha)^2
            try:
                r = self._raw(kv, c, REF_WD_MM)
                rows.append((c, (r["demag"] * r["alpha_per_um"]) ** 2))
            except ValueError:
                pass
        cs, I = (np.array(x) for x in zip(*rows))
        ip = int(np.argmax(I[:len(I) * 2 // 3]))              # current peak at the first crossover
        i1 = min(ip + 1, len(cs) - 1)
        i2 = i1
        while i2 + 1 < len(cs) and I[i2 + 1] < I[i2]:
            i2 += 1
        return float(cs[i1]), float(cs[i2])

    @lru_cache(maxsize=1024)
    def _cond_for(self, kv, aperture, high_current, current):
        """Condenser excitation on the operating branch that gives this probe current (at WD 5 mm)."""
        f = lambda c: math.log(self.probe(kv, c, aperture, high_current)["current_A"] / current)
        lo, hi = self.branch(kv)
        flo, fhi = f(lo), f(hi)
        if flo * fhi > 0:                                    # out of reach: the nearer end
            return lo if abs(flo) < abs(fhi) else hi
        for _ in range(40):                                  # bisection in log(condenser)
            mid = math.sqrt(lo * hi)
            fm = f(round(mid, 4))
            if abs(fm) < 1e-4 or hi / lo < 1.0005:
                return round(mid, 4)
            if (fm > 0) == (flo > 0):
                lo, flo = mid, fm
            else:
                hi = mid
        return round(math.sqrt(lo * hi), 4)

    def condenser(self, st=None):
        """The condenser excitation of the state: set directly (AP_TWIN_CONDENSER) or found from AP_IPROBE."""
        st = st or self._st
        if getattr(st, "condenser", None) is not None:
            return float(st.condenser)
        kv = round(max(st.volts or st.target_volts, 100.0) / 1e3, 3)
        return self._cond_for(kv, int(st.aperture), bool(st.high_current), float("%.4g" % max(st.current, 1e-15)))

    def state_probe(self, st=None):
        st = st or self._st
        kv = max(st.volts or st.target_volts, 100.0) / 1e3
        return self.probe(kv, self.condenser(st), st.aperture, st.high_current, st.wd)

    # ------------------------------------------------------------------ Column interface
    def current_range(self, aperture_index, high_current, volts):
        """Probe currents reachable on the condenser's operating branch (see branch())."""
        kv = round(max(float(volts), 100.0) / 1e3, 3)
        c1, c2 = self.branch(kv)
        a = self.probe(kv, c1, aperture_index, high_current)["current_A"]
        b = self.probe(kv, c2, aperture_index, high_current)["current_A"]
        return min(a, b, self.i_max_total), min(max(a, b), self.i_max_total)     # the gun's limit (profile)

    def alpha(self, aperture_index, wd_m):
        st = self._st
        if st is None:
            return super().alpha(aperture_index, wd_m)
        kv = max(st.volts or st.target_volts, 100.0) / 1e3
        return self.probe(kv, self.condenser(st), aperture_index, st.high_current, wd_m)["alpha"]

    def aberrations(self, wd_m):
        st = self._st
        if st is None:
            return super().aberrations(wd_m)
        p = self.probe(max(st.volts or st.target_volts, 100.0) / 1e3, self.condenser(st), st.aperture,
                       st.high_current, wd_m)
        return p["Cs"], p["Cc"]

    def probe_size(self, volts, current, aperture_index, wd_m):
        """d50 of the in-focus probe (m): wave optics with emtwin's angle, aberrations and source image."""
        st = self._st
        hc = bool(st.high_current) if st is not None else False
        kv = round(max(float(volts), 100.0) / 1e3, 3)
        if st is not None and getattr(st, "condenser", None) is not None:
            cond = float(st.condenser)
        else:
            cond = self._cond_for(kv, int(aperture_index), hc, float("%.4g" % max(current, 1e-15)))
        return self._d50(kv, cond, int(aperture_index), hc, self._wd_key(wd_m))

    @lru_cache(maxsize=256)
    def _d50(self, kv, cond, aperture, hc, wd_key):
        return probe_diameters(self.probe(kv, cond, aperture, hc, wd_key * 1e-3))["d50_m"] * self.probe_scale

    def optics(self, st):
        o = super().optics(st)
        p = self.state_probe(st)
        v = p["kv"] * 1e3
        e_eff = v + (self.booster_v if v < self.booster_below_v else 0.0)
        a = p["alpha"]
        o.update(model="emtwin", condenser=p["condenser"], alpha_mrad=a * 1e3, cs_mm=p["Cs"] * 1e3, cc_mm=p["Cc"] * 1e3,
                 source_image_nm=p["d_source_m"] * 1e9, probe_d50_nm=self.probe_size(v, st.current, st.aperture, st.wd) * 1e9,
                 probe_parts_nm={"source": p["d_source_m"] * 1e9, "diffraction": 0.61 * p["wavelength"] / a * 1e9,
                                 "spherical": 0.5 * p["Cs"] * a ** 3 * 1e9,
                                 "chromatic": p["Cc"] * a * self.dE / e_eff * math.sqrt(e_eff / v) * 1e9})
        return o


# ---------------------------------------------------------------------- probe intensity (wave optics)
def probe_kernel(p, defocus_m, dx_m, astig_m=(0.0, 0.0), n_max=1024):
    """2-D probe intensity (sum 1) on a grid of spacing dx_m, for a defocus and 2-fold astigmatism (A1 x, y; m).

    Wave optics (aperture, defocus, Cs, astigmatism), a chromatic defocus spread (Cc, energy spread; 5-point Gauss-
    Hermite average) and the Gaussian source image; geometric optics (a disc) when the defocused probe is far larger
    than the diffraction limit."""
    lam, a = p["wavelength"], p["alpha"]
    sig_E = p["energy_spread_eV"] / 2.3548
    dfc = p["Cc"] * sig_E / (p["kv"] * 1e3)
    A = math.hypot(*astig_m)
    geo = 2 * a * (abs(defocus_m) + A) + p["Cs"] * a ** 3 + 2 * a * dfc
    size = max(geo, p["d_source_m"] * 2.5, 1.22 * lam / a) * 2.5
    dx_w = lam / (4 * a)
    n_w = int(2 ** math.ceil(math.log2(max(64, size / dx_w))))
    if n_w <= n_max:
        n, d = n_w, dx_w
        k = np.fft.fftfreq(n, d)
        kx, ky = np.meshgrid(k, k)
        th = lam * np.hypot(kx, ky)
        ph = np.arctan2(ky, kx)
        ap = th <= a
        I = np.zeros((n, n))
        xs, ws = np.polynomial.hermite_e.hermegauss(5)
        ws = ws / ws.sum()
        A1 = astig_m[0] * np.cos(2 * ph) + astig_m[1] * np.sin(2 * ph)
        for xi, wi in zip(xs, ws):
            C1 = defocus_m + xi * dfc
            chi = 2 * np.pi / lam * (C1 * th ** 2 / 2 + A1 * th ** 2 / 2 + p["Cs"] * th ** 4 / 4)
            I += wi * np.abs(np.fft.ifft2(ap * np.exp(-1j * chi))) ** 2
        I = np.fft.fftshift(I)
        x = (np.arange(n) - n // 2) * d
    else:
        n = 512
        d = size / n
        x = (np.arange(n) - n // 2) * d
        X, Y = np.meshgrid(x, x)
        I = (X ** 2 + Y ** 2 <= max(a * abs(defocus_m), d) ** 2).astype(float)
    s = p["d_source_m"] / 2.3548
    k = np.fft.fftfreq(n, d)
    kx, ky = np.meshgrid(k, k)
    I = np.real(np.fft.ifft2(np.fft.fft2(np.fft.ifftshift(I)) * np.exp(-2 * np.pi ** 2 * s ** 2 * (kx ** 2 + ky ** 2))))
    I = np.fft.fftshift(np.clip(I, 0, None))
    m = min(max(int(math.ceil(n * d / dx_m)) | 1, 3), 2049)
    X, Y = np.meshgrid(x, x)
    ix = np.floor(X / dx_m + m / 2).astype(int)
    iy = np.floor(Y / dx_m + m / 2).astype(int)
    ok = (ix >= 0) & (ix < m) & (iy >= 0) & (iy < m)
    K = np.bincount((iy[ok] * m + ix[ok]).ravel(), weights=I[ok].ravel(), minlength=m * m).reshape(m, m)
    return K / K.sum()


def probe_diameters(p, defocus_m=0.0, astig_m=(0.0, 0.0)):
    """d50 and d59 (diameters that hold 50 % and 59 % of the current) of the probe, in m."""
    lam, a = p["wavelength"], p["alpha"]
    dx = min(lam / (4 * a), p["d_source_m"] / 8 + 1e-12)
    # the grid must hold the whole probe: a defocused probe is a disc of diameter 2 alpha |defocus| (probe_kernel
    # returns at most 2049 x 2049 points, which would otherwise crop it and give a too small diameter)
    ext = 2 * a * (abs(defocus_m) + math.hypot(*astig_m)) + p["Cs"] * a ** 3 + 2.5 * p["d_source_m"] + 1.22 * lam / a
    dx = max(dx, 2.5 * ext / 1500)
    K = probe_kernel(p, defocus_m, dx, astig_m)
    n = K.shape[0]
    x = (np.arange(n) - n // 2) * dx
    X, Y = np.meshgrid(x, x)
    cx, cy = (K * X).sum(), (K * Y).sum()
    r = np.hypot(X - cx, Y - cy).ravel()
    o = np.argsort(r)
    c = np.cumsum(K.ravel()[o])
    return dict(d50_m=2 * float(r[o][np.searchsorted(c, 0.5)]), d59_m=2 * float(r[o][np.searchsorted(c, 0.59)]))


def make_column(profile, model="emtwin"):
    """The column of the twin: emtwin's ray-traced probe, or the first-order model if asked for or if emtwin fails."""
    if str(model).lower() in ("emtwin", "ray", "raytrace", "ray-traced"):
        try:
            return EmtwinColumn(profile)
        except Exception as ex:                              # numba / emtwin missing: keep the twin running
            log.warning("emtwin column not available (%s); using the first-order column model", ex)
    col = Column(profile)
    col.model = "first-order"
    return col
