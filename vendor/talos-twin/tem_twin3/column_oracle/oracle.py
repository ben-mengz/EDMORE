"""
Column oracle: a TEM column whose as-built geometry is hidden, driven element by element, observed only through
camera images.

The nominal design (lens and deflector positions, pole-piece widths) is public: it is the NeXus column of the
Titan 300 twin in ``vendor/talos-twin/nexus/titan_3217_tem.yaml``. For every (level, seed) the oracle builds an
*as-built* copy whose parameters deviate from the design (positions by millimetres, field widths and gains by
per cent, deflector coils rotated, lens hysteresis at level L3). Participants change lens excitations and
deflector currents, insert or remove a calibration specimen, change the high tension slightly, and record camera
images. From those images they estimate the hidden parameters.

Physics: emtwin (Runge-Kutta ray tracing through Glaser lens fields and multipole deflectors, the model behind the
twin's full simulation). For each new set of commands the oracle traces a few hundred rays through the hidden
column and fits transfer maps (source -> specimen, specimen -> camera, including the linear chromatic terms).
If the camera map cannot meet its accuracy tolerance, the camera image uses a smaller sample traced directly
from the specimen instead.

Units at the API: lens excitation relative to the nominal design (1.0 = the excitation that focuses the nominal
column for TEM imaging); deflector commands in "units" (nominally 0.1 mT each); high-tension offset in volts;
lengths in the truth / submission in millimetres from the electron source.
"""
from __future__ import annotations

import copy
import hashlib
import itertools
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

import numpy as np

from .. import edmore_emtwin as _emtwin

NOMINAL_COLUMN = Path(__file__).resolve().parents[2] / "nexus" / "titan_3217_tem.yaml"   # the TEM twin's Titan column

LENSES_ALL = ["c1_lens", "c2_lens", "c3_lens", "mini_condenser", "objective_lens", "diffraction_lens",
              "intermediate_lens", "projector_lens_1", "projector_lens_2"]
DEFLECTORS_ALL = ["gun_deflector", "beam_deflector_upper", "beam_deflector_lower", "image_deflector_upper",
                  "image_deflector_lower"]

# What is hidden at each level (everything else is exactly the nominal design).
LEVELS = {
    "L1": dict(description="projection system: diffraction, intermediate and projector lenses, image deflectors",
               lenses=["diffraction_lens", "intermediate_lens", "projector_lens_1", "projector_lens_2"],
               deflectors=["image_deflector_upper", "image_deflector_lower"], apertures=[], hysteresis=False),
    "L2": dict(description="L1 + objective, C3, mini-condenser and beam deflectors",
               lenses=["c3_lens", "mini_condenser", "objective_lens", "diffraction_lens", "intermediate_lens",
                       "projector_lens_1", "projector_lens_2"],
               deflectors=["beam_deflector_upper", "beam_deflector_lower", "image_deflector_upper",
                           "image_deflector_lower"], apertures=[], hysteresis=False),
    "L3": dict(description="whole column: L2 + C1, C2, C2-aperture height, gun deflector, lens hysteresis",
               lenses=LENSES_ALL, deflectors=DEFLECTORS_ALL, apertures=["c2_aperture"], hysteresis=True),
}

# Prior spread of the as-built deviations (1 sigma; draws are truncated at 2.5 sigma). Also the scale of the score.
PRIOR = {"z_mm": 2.0, "half_width_rel": 0.15, "gain": 0.05, "hysteresis": 0.002,
         "deflector_gain_rel": 0.10, "rotation_deg": 5.0}
DEFLECTOR_UNIT_T = 1e-4                       # nominal field per command unit (0.1 mT)
LENS_RANGE = (0.0, 2.0)
DEFLECTOR_RANGE = 10.0                        # +/- units
HT_OFFSET_RANGE_V = 20.0
CAMERA = "bm_ceta"
I_NOMINAL_A = 1e-9                            # beam current through the C2 aperture at the nominal setting
EXPOSURE_UNIT_S = 5.0                         # budget: an exposure counts once per started 5 s beyond the first
MAX_ELECTRONS = 1_000_000                     # simulated electrons per image (more dose is scaled, with shot noise)
MAX_DIRECT_CAMERA_RAYS = 8192                # bound the cost of a direct camera acquisition
CAMERA_MAP_TOLERANCE_M = 1.5e-6              # about 0.1 camera pixel

# calibration specimen: cross grating (replica, 2160 lines/mm) on a gold crystal film in [001]
GRATING_PERIOD_M = 463e-9
GRATING_BAR_FRACTION = 0.35
CRYSTAL_D_M = 0.2039e-9                      # Au {200}
CRYSTAL_SCATTER_FRACTION = 0.25


def _truncnorm(rng, sigma, size=None, cut=2.5):
    x = rng.normal(0.0, 1.0, size)
    while np.any(np.abs(x) > cut):
        bad = np.abs(x) > cut
        if np.isscalar(x):
            x = rng.normal(0.0, 1.0)
        else:
            x[bad] = rng.normal(0.0, 1.0, int(bad.sum()))
    return sigma * x


def _monomials(nvar, deg):
    return [e for e in itertools.product(range(deg + 1), repeat=nvar) if sum(e) <= deg]


def _features(X, exps):
    deg = max(sum(e) for e in exps)
    pw = [[np.ones(X.shape[0])] for _ in range(X.shape[1])]
    for k in range(X.shape[1]):
        for _ in range(deg):
            pw[k].append(pw[k][-1] * X[:, k])
    out = np.empty((X.shape[0], len(exps)))
    for j, e in enumerate(exps):
        v = pw[0][e[0]]
        for k in range(1, len(e)):
            if e[k]:
                v = v * pw[k][e[k]]
        out[:, j] = v
    return out


@dataclass
class _Map:
    """Polynomial map: scaled inputs -> outputs (fitted to traced rays)."""
    exps: list
    chrom: bool
    coef: np.ndarray
    shift: np.ndarray
    scale: np.ndarray
    residual: float = 0.0

    def feats(self, X, dE):
        Xs = (X - self.shift) / self.scale
        F = _features(Xs, self.exps)
        if self.chrom:
            F = np.hstack([F, dE[:, None] * np.hstack([np.ones((len(dE), 1)), Xs])])
        return F

    def __call__(self, X, dE):
        return self.feats(X, dE) @ self.coef


@dataclass
class Element:
    name: str
    kind: str                       # lens | deflector | aperture
    hidden: bool
    command: object = None


def acquisition_cost(exposure_s: float = 0.01, binning: int = 8) -> float:
    """What one camera image costs from the acquisition budget, in full acquisitions: 1 / sqrt(binning) per started
    5 s of exposure beyond the first, i.e. max(1, floor(exposure_s / 5)) / sqrt(binning). An unbinned image of up to
    9.99 s costs 1, 10-14.99 s cost 2, 15 s cost 3; binning 4 halves the cost, binning 16 quarters it."""
    n = max(1, int(math.floor(float(exposure_s) / EXPOSURE_UNIT_S + 1e-9)))
    return n / math.sqrt(int(binning))


class ColumnOracle:
    """A hidden as-built column (``level``, ``seed``) and the element-level commands that drive it."""

    def __init__(self, level: str = "L1", seed: int = 1, column: Optional[str] = None, rtol: float = 1e-8,
                 verbose: bool = False):
        if level not in LEVELS:
            raise ValueError("level must be one of %s" % ", ".join(LEVELS))
        em = _emtwin.load()
        from emtwin.MicroscopeBuilder import build, load_tree
        from emtwin.RaySim import RaySim, wavelength
        self._wavelength = wavelength
        self._RaySim = RaySim
        self.level, self.seed, self.verbose = level, int(seed), verbose
        self.column_file = Path(column) if column else NOMINAL_COLUMN
        tree = load_tree(str(self.column_file))
        # nominal design: excitations solved once on the nominal column (TEM imaging), apertures below the
        # specimen retracted (objective / SA aperture out)
        self._nominal_scope = build(copy.deepcopy(tree))
        rs0 = RaySim(self._nominal_scope, rtol=rtol)
        rs0.solve_design(verbose=False)
        self._retract(self._nominal_scope)
        self.B_nominal = {n: float(self._nominal_scope.element(n).params["peak_field"]) for n in LENSES_ALL}
        self.public_nominal = self._public(self._nominal_scope)
        # hidden as-built column
        self.scope = build(copy.deepcopy(tree))
        self._retract(self.scope)
        self.rs = RaySim(self.scope, rtol=rtol)
        self.truth_values = self._draw_truth()
        self._apply_static()
        # commands
        self.lens = {n: 1.0 for n in LENSES_ALL}
        self.lens_dir = {n: 1 for n in LENSES_ALL}
        self.deflector = {n: (0.0, 0.0) for n in DEFLECTORS_ALL}
        self.specimen_in = True
        self.ht_offset_V = 0.0
        self.acquisitions = 0                           # camera images taken
        self.budget_used = 0.0                          # in full acquisitions (acquisition_cost)
        self._cache: Dict[str, dict] = {}
        self._I0_omega = self._maps()["omega"]          # current at the nominal setting = I_NOMINAL_A

    # ------------------------------------------------------------------ setup
    @staticmethod
    def _retract(scope):
        for n in ("objective_aperture", "sa_aperture"):
            try:
                scope.element(n).params["diameter"] = 0.02
            except Exception:
                pass

    def _public(self, scope):
        out = {}
        for e in scope.elements:
            if e.model in ("glaser",):
                out[e.name] = dict(kind="lens", z_mm=e.z * 1e3, half_width_mm=e.params["half_width"] * 1e3,
                                   gain=1.0, peak_field_T_at_1=self.B_nominal.get(e.name))
            elif e.name in DEFLECTORS_ALL:
                out[e.name] = dict(kind="deflector", z_mm=e.z * 1e3, gain_mT_per_unit=DEFLECTOR_UNIT_T * 1e3,
                                   rotation_deg=0.0)
            elif e.model == "aperture":
                out[e.name] = dict(kind="aperture", z_mm=e.z * 1e3, diameter_um=e.params["diameter"] * 1e6)
        return out

    def _draw_truth(self):
        h = int(hashlib.sha256(("%s|%d" % (self.level, self.seed)).encode()).hexdigest()[:12], 16)
        rng = np.random.default_rng(h)
        L = LEVELS[self.level]
        t = {}
        for n in L["lenses"]:
            nom = self.public_nominal[n]
            t[n] = dict(z_mm=nom["z_mm"] + float(_truncnorm(rng, PRIOR["z_mm"])),
                        half_width_mm=nom["half_width_mm"] * (1 + float(_truncnorm(rng, PRIOR["half_width_rel"]))),
                        gain=1.0 + float(_truncnorm(rng, PRIOR["gain"])))
            if L["hysteresis"]:
                t[n]["hysteresis"] = float(rng.uniform(0.0005, 0.005))
        for n in L["deflectors"]:
            nom = self.public_nominal[n]
            t[n] = dict(z_mm=nom["z_mm"] + float(_truncnorm(rng, PRIOR["z_mm"])),
                        gain_mT_per_unit=nom["gain_mT_per_unit"] * (1 + float(_truncnorm(rng, PRIOR["deflector_gain_rel"]))),
                        rotation_deg=float(_truncnorm(rng, PRIOR["rotation_deg"])))
        for n in L["apertures"]:
            t[n] = dict(z_mm=self.public_nominal[n]["z_mm"] + float(_truncnorm(rng, PRIOR["z_mm"])))
        return t

    def _apply_static(self):
        for n, v in self.truth_values.items():
            e = self.scope.element(n)
            e.z = v["z_mm"] * 1e-3
            e.center = np.array([e.center[0], e.center[1], e.z])
            if "half_width_mm" in v:
                e.params["half_width"] = v["half_width_mm"] * 1e-3

    def _true(self, n, key, default):
        return self.truth_values.get(n, {}).get(key, default)

    def _apply_commands(self):
        for n in LENSES_ALL:
            e = self.scope.element(n)
            h = self._true(n, "hysteresis", 0.0)
            e.params["peak_field"] = self.B_nominal[n] * self.lens[n] * self._true(n, "gain", 1.0) * (
                1 + h * self.lens_dir[n])
        for n in DEFLECTORS_ALL:
            e = self.scope.element(n)
            g = self._true(n, "gain_mT_per_unit", DEFLECTOR_UNIT_T * 1e3) * 1e-3
            r = math.radians(self._true(n, "rotation_deg", 0.0))
            x, y = self.deflector[n]
            bx, by = g * (x * math.cos(r) - y * math.sin(r)), g * (x * math.sin(r) + y * math.cos(r))
            e.params["field_y"], e.params["field_x"] = bx, -by      # field_y deflects along x
        self.rs.refresh()

    # ------------------------------------------------------------------ commands
    def elements(self) -> List[dict]:
        """Controllable elements, their kind, command range and whether they are hidden at this level."""
        L = LEVELS[self.level]
        hidden = set(L["lenses"]) | set(L["deflectors"]) | set(L["apertures"])
        out = []
        for n in LENSES_ALL:
            out.append(dict(name=n, kind="lens", command="excitation", range=list(LENS_RANGE), value=self.lens[n],
                            hidden=n in hidden))
        for n in DEFLECTORS_ALL:
            out.append(dict(name=n, kind="deflector", command="x, y units", range=[-DEFLECTOR_RANGE, DEFLECTOR_RANGE],
                            value=list(self.deflector[n]), hidden=n in hidden))
        out.append(dict(name="c2_aperture", kind="aperture", command=None, hidden="c2_aperture" in hidden))
        return out

    def nominal(self) -> dict:
        """The public design: positions, field widths and nominal gains of every element."""
        return copy.deepcopy(self.public_nominal)

    def set_lens(self, name: str, excitation: float):
        if name not in self.lens:
            raise KeyError("unknown lens %r" % name)
        v = float(np.clip(excitation, *LENS_RANGE))
        if v > self.lens[name]:
            self.lens_dir[name] = 1
        elif v < self.lens[name]:
            self.lens_dir[name] = -1
        self.lens[name] = v
        return v

    def set_deflector(self, name: str, x: float, y: float):
        if name not in self.deflector:
            raise KeyError("unknown deflector %r" % name)
        self.deflector[name] = (float(np.clip(x, -DEFLECTOR_RANGE, DEFLECTOR_RANGE)),
                                float(np.clip(y, -DEFLECTOR_RANGE, DEFLECTOR_RANGE)))
        return self.deflector[name]

    def set_specimen(self, inserted: bool):
        self.specimen_in = bool(inserted)
        return self.specimen_in

    def set_ht_offset(self, volts: float):
        self.ht_offset_V = float(np.clip(volts, -HT_OFFSET_RANGE_V, HT_OFFSET_RANGE_V))
        return self.ht_offset_V

    def reset(self):
        """All commands back to the nominal setting (the hidden column and any hysteresis stay)."""
        for n in LENSES_ALL:
            self.set_lens(n, 1.0)
        for n in DEFLECTORS_ALL:
            self.deflector[n] = (0.0, 0.0)
        self.specimen_in, self.ht_offset_V = True, 0.0

    def state(self) -> dict:
        return dict(level=self.level, seed=self.seed, lens=dict(self.lens),
                    deflector={k: list(v) for k, v in self.deflector.items()}, specimen_in=self.specimen_in,
                    ht_offset_V=self.ht_offset_V, acquisitions=self.acquisitions,
                    budget_used=round(self.budget_used, 6))

    # ------------------------------------------------------------------ transfer maps
    def _key(self):
        return repr((sorted(self.lens.items()), sorted(self.lens_dir.items()), sorted(self.deflector.items())))

    def _maps(self):
        k = self._key()
        if k in self._cache:
            return self._cache[k]
        self._apply_commands()
        from emtwin.RaySim import Rays
        sc, rs = self.scope, self.rs
        src, ap = sc.source, sc.element("c2_aperture")
        z_spec, z_cam = sc.sample.z, sc.detector(CAMERA).z
        sig_s, sig_E = src.virtual_source_size / 2.3548, max(src.energy_spread / 2.3548, 1e-3)
        dE_span = 3 * sig_E + HT_OFFSET_RANGE_V
        # --- source -> specimen, parametrised by the normalised C2-aperture coordinate u (|u| <= 1)
        M, ref = rs._paraxial_map(src.z, ap.z)
        Rap = ap.params["diameter"] / 2
        rng = np.random.default_rng(0)
        n_tr = 260
        r = np.sqrt(rng.random(n_tr)); t = rng.random(n_tr) * 2 * np.pi
        U = np.c_[r * np.cos(t), r * np.sin(t)]
        U[:24] = np.c_[np.cos(np.linspace(0, 2 * np.pi, 24, endpoint=False)), np.sin(np.linspace(0, 2 * np.pi, 24, endpoint=False))]
        S = rng.uniform(-3, 3, (n_tr, 2)) * sig_s
        dE = rng.uniform(-1, 1, n_tr) * dE_span
        T = np.linalg.solve(M[:2, 2:], (U * Rap + ap.center[:2] - ref[:2] - S @ M[:2, :2].T).T).T
        tr = rs.trace(Rays(src.z, np.hstack([S, T]), dE, np.ones(n_tr), U), planes=[(z_spec, "spec")], apertures=False)
        Y, _ = tr.at("spec")
        XA = np.hstack([U, S / max(sig_s, 1e-15)])
        mapA = self._fit(XA, dE / dE_span, Y, deg=3, shift=np.zeros(4), scale=np.ones(4), span=dE_span)
        omega = math.pi * Rap ** 2 / abs(np.linalg.det(M[:2, 2:]))      # source solid angle through the aperture
        # --- specimen -> camera, around the illuminated area and the angles that reach the camera
        Us = self._disc(rng, 4000)
        Ys = mapA(np.hstack([Us, rng.normal(0, 1, (4000, 2))]), np.zeros(4000))
        c0 = np.median(Ys, 0)
        R = float(np.percentile(np.hypot(*(Ys[:, :2] - c0[:2]).T), 99.5)) * 1.1 + 2e-10
        theta_B = self._wavelength(src.beam_energy) / CRYSTAL_D_M
        Th = float(np.percentile(np.hypot(*(Ys[:, 2:] - c0[2:]).T), 99.5)) + 1.15 * theta_B + 1e-5
        mapB = None
        for deg, n_b in ((3, 420), (5, 1100)):
            Xb = np.hstack([self._disc(rng, n_b) * R + c0[:2], self._disc(rng, n_b) * Th + c0[2:]])
            dEb = rng.uniform(-1, 1, n_b) * dE_span
            trb = rs.trace(Rays(z_spec, Xb, dEb, np.ones(n_b), np.zeros((n_b, 2))), planes=[(z_cam, "cam")],
                           apertures=False)
            Yb, _ = trb.at("cam")
            ok = np.all(np.isfinite(Yb), 1)
            n_coefficients = math.comb(4 + deg, deg) + 5  # spatial terms and the linear chromatic terms
            if int(0.85 * ok.sum()) < n_coefficients:
                continue
            m = self._fit(Xb[ok], dEb[ok] / dE_span, Yb[ok][:, :2], deg=deg, shift=c0,
                          scale=np.array([R, R, Th, Th]), span=dE_span, validate=True)
            if m.residual < CAMERA_MAP_TOLERANCE_M:
                mapB = m
                break
        if self.verbose:
            camera = "direct tracing" if mapB is None else "B residual %.2e m" % mapB.residual
            print("maps: A residual %.2e m, camera: %s" % (mapA.residual, camera))
        res = dict(A=mapA, B=mapB, omega=omega, sig_s=sig_s, sig_E=sig_E, z_cam=z_cam)
        if len(self._cache) > 64:
            self._cache.clear()
        self._cache[k] = res
        return res

    @staticmethod
    def _disc(rng, n):
        r = np.sqrt(rng.random(n)); t = rng.random(n) * 2 * np.pi
        return np.c_[r * np.cos(t), r * np.sin(t)]

    @staticmethod
    def _fit(X, dEs, Y, deg, shift, scale, span, validate=False):
        ok = np.all(np.isfinite(Y), 1)
        X, dEs, Y = X[ok], dEs[ok], Y[ok]
        exps = _monomials(X.shape[1], deg)
        m = _Map(exps=exps, chrom=True, coef=None, shift=np.asarray(shift, float), scale=np.asarray(scale, float))
        n = len(X)
        idx = np.arange(n)
        tr_i, va_i = (idx[: int(0.85 * n)], idx[int(0.85 * n):]) if validate else (idx, idx)
        F = m.feats(X[tr_i], dEs[tr_i])
        sc = np.abs(F).max(0) + 1e-300
        coef, *_ = np.linalg.lstsq(F / sc, Y[tr_i], rcond=None)
        m.coef = coef / sc[:, None]
        resid = m(X[va_i], dEs[va_i]) - Y[va_i]
        m.residual = float(np.sqrt(np.mean(resid[:, :2] ** 2)))
        m.span = span
        return m

    # ------------------------------------------------------------------ images
    def check_budget(self, budget: Optional[float], exposure_s: float = 0.01, binning: int = 8) -> float:
        """The cost of the next acquisition; RuntimeError if it does not fit into the budget (None: no budget)."""
        cost = acquisition_cost(exposure_s, binning)
        if budget is not None and self.budget_used + cost > float(budget) + 1e-9:
            raise RuntimeError("acquisition budget of %g full acquisitions: %.3f used, this one costs %.3f"
                               % (float(budget), self.budget_used, cost))
        return cost

    def acquire(self, exposure_s: float = 0.01, binning: int = 8, seed: Optional[int] = None) -> dict:
        """A camera image (counts) with the present commands. Returns image, pixel size, dose and its budget cost
        (acquisition_cost)."""
        binning = int(binning)
        if binning not in (1, 2, 4, 8, 16):
            raise ValueError("binning must be 1, 2, 4, 8 or 16")
        if not float(exposure_s) > 0:
            raise ValueError("exposure_s must be positive")
        cost = acquisition_cost(exposure_s, binning)
        maps = self._maps()
        A, B = maps["A"], maps["B"]
        # constant brightness: the current through the C2 aperture follows the source solid angle it accepts
        current = I_NOMINAL_A * maps["omega"] / self._I0_omega
        electrons = current * float(exposure_s) / 1.602176634e-19
        ray_limit = MAX_DIRECT_CAMERA_RAYS if B is None else MAX_ELECTRONS
        n = int(min(max(electrons, 1), ray_limit))
        w = electrons / n
        rng = np.random.default_rng(seed if seed is not None else self.acquisitions + 7919 * self.seed)
        U = self._disc(rng, n)
        S = rng.normal(0, 1, (n, 2))
        dE = rng.normal(0, maps["sig_E"], n) + self.ht_offset_V
        spec = A(np.hstack([U, S]), dE / A.span)
        keep = np.ones(n, bool)
        if self.specimen_in:
            fx = np.mod(spec[:, 0] / GRATING_PERIOD_M, 1.0) < GRATING_BAR_FRACTION
            fy = np.mod(spec[:, 1] / GRATING_PERIOD_M, 1.0) < GRATING_BAR_FRACTION
            keep = ~(fx | fy)
            th = self._wavelength(self.scope.source.beam_energy + self.ht_offset_V) / CRYSTAL_D_M
            sc = rng.random(n) < CRYSTAL_SCATTER_FRACTION
            d = rng.integers(0, 4, n)
            kick = np.array([[th, 0], [-th, 0], [0, th], [0, -th]])[d]
            spec[sc, 2:] += kick[sc]
        spec, dE = spec[keep], dE[keep]
        if B is None:
            from emtwin.RaySim import Rays

            # A cached transfer map does not restore the tracer's current lens and deflector settings.
            self._apply_commands()
            rays = Rays(self.scope.sample.z, spec, dE, np.ones(len(spec)), U[keep])
            trace = self.rs.trace(rays, planes=[(maps["z_cam"], "cam")], apertures=False)
            cam, alive = trace.at("cam")
            cam = cam[alive, :2]
        else:
            cam = B(spec, dE / B.span)
        cam = cam[np.isfinite(cam).all(axis=1)]
        npx = 4096 // binning
        px = 14e-6 * binning
        half = npx * px / 2
        iy = np.floor((half - cam[:, 1]) / px).astype(np.int64)
        ix = np.floor((cam[:, 0] + half) / px).astype(np.int64)
        on = (ix >= 0) & (ix < npx) & (iy >= 0) & (iy < npx)
        H = np.bincount(iy[on] * npx + ix[on], minlength=npx * npx).reshape(npx, npx).astype(float)
        img = rng.poisson(H * w) if w > 1.0 else H
        self.acquisitions += 1
        self.budget_used += cost
        return dict(image=np.asarray(img, np.uint32), pixel_size_m=px, binning=binning, exposure_s=float(exposure_s),
                    electrons=float(electrons), beam_current_A=float(current), cost=cost,
                    budget_used=round(self.budget_used, 6),
                    note="rows run downwards (-y), columns along +x; camera centre on the column axis")

    # ------------------------------------------------------------------ answers
    def hidden_parameters(self) -> Dict[str, List[str]]:
        """The parameters to estimate at this level (names only)."""
        return {n: sorted(v) for n, v in self.truth_values.items()}

    def truth(self, allow: bool = False) -> dict:
        """The hidden values. Practice seeds (< 1000) only, unless allow=True (organisers)."""
        if self.seed >= 1000 and not allow:
            raise PermissionError("truth is only available for practice seeds (< 1000)")
        return copy.deepcopy(self.truth_values)
