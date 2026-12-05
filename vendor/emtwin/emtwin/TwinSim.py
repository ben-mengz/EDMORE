# SPDX-License-Identifier: GPL-3.0-only
# This file contains or uses code that Hüseyin Çelik contributed under the GNU General Public License v3.0
# (tem-alignment-twin, commit 70dcc14). It is therefore distributed under GPL-3.0, not under EDMORE's Apache-2.0;
# see vendor/emtwin/LICENSE.GPL-3.0 and vendor/emtwin/NOTICE.
"""
TwinSim - build, trace, image and store a digital twin from one configuration file
====================================================================================

    twin = TwinSim("configs/geminisem500_timepix3.yaml")
    res = twin.run("geminisem500_MoS2.nxs")

Steps of ``run`` (each also callable on its own):

1. ``setup``      MicroscopeBuilder reads YAML / JSON / HDF5-NeXus; RaySim solves
                  all excitation conditions (focus, crossover, parallel,
                  focal_length); a Cs corrector with a ``tuning`` recipe is
                  tuned (C3, A2, D4); the defocus of NXem_optical_system is set
                  with the objective excitation.
2. ``diagram``    DisplayConfig: 3-D and 2-D diagrams with traced rays, true-scale
                  ray plot.
3. ``trace``      Runge-Kutta (DOPRI5) tracing to the detector: pure-state
                  bundle, Monte-Carlo mixed-state beam (energy spread, source
                  size, all apertures / slits), first-order properties and
                  aberrations (probe or imaging), energy distribution after the
                  monochromator / filter.
4. ``waves``      WaveSim: rays at the specimen -> Wigner/eikonal -> coherent
                  wave on the abTEM grid; MoS2 monolayer multislice; propagation
                  of the exit wave through the post-specimen optics to the
                  detector (far field: Collins with the ray-traced angle map;
                  image plane: object-referred aberrations + magnification);
                  incoherent sum over coherence modes (partial coherence).
5. ``store``      StoreTwin: NeXus/HDF5 (NXem) with configuration, diagram,
                  rays, aberrations, waves and detector images.
"""
from __future__ import annotations

import math
import time
from typing import Callable, Dict, List, Optional

import numpy as np

from . import aberrations as ab
from .MicroscopeBuilder import build, Microscope, field_value, get_path, is_group
from .RaySim import RaySim, wavelength, Rays
from .WaveSim import WaveSim, CoherentWave
from .StoreTwin import TwinStore
from . import DisplayConfig as DC


class TwinSim:
    def __init__(self, config, method: str = "dopri5", rtol: float = 1e-10, verbose: bool = True,
                 imaging: Optional[bool] = None):
        self.scope: Microscope = build(config)
        self.rs = RaySim(self.scope, method=method, rtol=rtol)
        self.ws = WaveSim(self.rs)
        self.store = TwinStore(self.scope)
        self.verbose = verbose
        self._imaging = imaging
        self.results: Dict = {}
        self.figures: Dict = {}
        self.store.add_config(integrator={"value": method, "@description": "adaptive Dormand-Prince 5(4)"
                                          if method == "dopri5" else method},
                              rtol=rtol, atol_position=_q(self.rs.atol_x, "m"), atol_slope=self.rs.atol_v,
                              field_expansion="third-order Laplace series (TEMGYM Advanced)",
                              configuration_file=str(self.scope.source_file))

    def log(self, *a):
        if self.verbose:
            print(*a)

    # ------------------------------------------------------------------ helpers
    @property
    def sample_z(self):
        return self.scope.sample.z

    @property
    def detector(self):
        return self.scope.detectors[-1]

    def illumination_aperture(self) -> str:
        aps = [e for e in self.scope.elements if e.model == "aperture" and e.z < self.sample_z]
        return aps[-1].name

    def is_imaging(self) -> bool:
        """Use the declared mode, or infer imaging from the specimen-to-detector transfer."""
        if self._imaging is not None:
            return self._imaging
        tr = self.rs.transfer(self.sample_z, self.detector.z)
        A = np.linalg.norm(tr["M_kin"][:2, :2])
        B = np.linalg.norm(tr["M_kin"][:2, 2:])
        return bool(B / A < 1e-6)

    def _corrector(self):
        col = get_path(self.scope.tree, self.scope.column_path)
        for k, g in col.items():
            if is_group(g) and g["@NX_class"] == "NXcorrector_cs" and is_group(g.get("tuning")):
                return k, g
        return None, None

    # ------------------------------------------------------------------ 1. setup
    def setup(self, tune: bool = True, set_defocus: bool = True):
        t0 = time.time()
        self.log(self.scope.summary())
        self.log("\nsolving the excitation conditions ...")
        self.results["design"] = self.rs.solve_design(verbose=self.verbose)
        name, cg = self._corrector()
        if tune and cg is not None:
            tun = cg["tuning"]
            tab = cg.get("tableau", {})
            C3t = field_value(tab.get("c_3", {}).get("magnitude"), default=0.0) if is_group(tab) else 0.0
            plane = field_value(tun.get("measurement_plane"), default=self.detector.name)
            th = field_value(tun.get("theta_max"), default=10e-3)
            self.log(f"\ntuning the Cs corrector '{name}' (target C3 = {C3t * 1e6:.2f} um) ...")
            r = self.rs.tune_corrector(list(tun["hexapoles"]), self.sample_z, self.scope.z_of(plane), th,
                                       C3_target=C3t, knobs=list(tun.get("knobs", [])),
                                       null_A2=bool(tun.get("null_A2", True)), null_D4=tun.get("null_D4"),
                                       verbose=self.verbose)
            self.results["corrector"] = r
            cg["applied"] = True
            # re-focus the optics behind the corrector (the knob lenses keep their tuned excitation)
            self.log("re-solving the conditions of the other elements after the tuning ...")
            self.rs.solve_design(passes=2, verbose=False, exclude=list(tun.get("knobs", [])))
        dfc = self.scope.optics.get("defocus", None)
        if set_defocus and dfc is not None and self.is_imaging():
            self.set_defocus(float(dfc))
        self.results["setup_seconds"] = time.time() - t0
        self.store.add_design(self.rs)
        return self.results["design"]

    def set_defocus(self, C1: float, theta: float = 10e-3, element: Optional[str] = None):
        """Set the object-referred defocus C1 of the imaging (sample -> detector)
        by the objective excitation (as the focus knob of the microscope)."""
        from scipy.optimize import brentq
        obj = self.scope.element(element) if element else [e for e in self.scope.elements if e.role == "objective"][0]
        B0 = obj.strength
        zs, zd = self.sample_z, self.detector.z

        def f(rel):
            obj.strength = B0 * (1 + rel)
            self.rs.refresh()
            return self.rs.imaging_aberrations(zs, zd, theta, n_grid=7, max_order=3)["coef"]["C10_a"] - C1
        f0 = f(0.0)
        h = 1e-6
        d = (f(h) - f0) / h
        rel = -f0 / d
        lo, hi = rel - abs(rel) - 1e-7, rel + abs(rel) + 1e-7
        while f(lo) * f(hi) > 0:
            lo, hi = lo - (hi - lo), hi + (hi - lo)
        rel = brentq(f, lo, hi, xtol=1e-14)
        f(rel)
        self.log(f"defocus set to C1 = {C1 * 1e9:.2f} nm: {obj.name} {B0:.7g} -> {obj.strength:.7g} "
                 f"({rel * 1e6:+.3f} ppm)")
        self.results["defocus"] = dict(C1=C1, element=obj.name, relative_change=rel)

    # ------------------------------------------------------------------ 2. diagram
    def diagram(self, n_rim: int = 12, theta_imaging: Optional[float] = None, show: bool = False):
        lim = self.illumination_aperture()
        ill = DC.display_rays(self.rs, "illumination", limit=lim, n_rim=n_rim)
        traces = [ill]
        if self.scope.kind == "tem" or self.is_imaging():
            img = DC.display_rays(self.rs, "imaging", theta=theta_imaging or 12e-3, n_rim=n_rim)
            traces.append(img)
        self.display_traces = traces
        f3, _, _ = DC.draw_column(self.scope, traces)
        f2, _, _ = DC.draw_column_2d(self.scope, traces)
        ft, _ = DC.plot_rays_true_scale(self.scope, traces, rs=self.rs)
        self.figures.update(diagram_3d=f3, diagram_2d=f2, rays_true_scale=ft)
        self.store.add_diagram(f3, "diagram_3d", "3-D schematic of the configured column with traced rays")
        self.store.add_diagram(f2, "diagram_2d", "2-D schematic with true element positions and rays")
        self.store.add_diagram(ft, "rays_true_scale", "ray distance from the axis vs true z")
        self.store.add_rays("diagram_illumination", ill, "rim rays (illumination) used for the diagram")
        if len(traces) > 1:
            self.store.add_rays("diagram_imaging", traces[1], "rim rays from the axial specimen point")
        return self.figures

    # ------------------------------------------------------------------ 3. ray tracing
    def trace(self, n_beam: int = 20000, seed: int = 1):
        sc, rs = self.scope, self.rs
        zs, zd = self.sample_z, self.detector.z
        lim = self.illumination_aperture()
        out = {}
        # pure state through the column to the detector
        pure = rs.point_source_rays(lim, n_grid=15, n_rim=48)
        tp = rs.trace(pure, planes=[(zs, "sample"), (zd, self.detector.name)])
        out["pure_trace"] = tp
        self.store.add_rays("pure_state", tp, "pure-state bundle (one source point, nominal energy) filling "
                                              f"the aperture '{lim}'")
        # mixed state (Monte-Carlo beam)
        t0 = time.time()
        mb = rs.beam_rays(lim, n=n_beam, seed=seed)
        tm = rs.trace(mb, planes=[(zs, "sample"), (zd, self.detector.name)])
        out["beam_trace"] = tm
        out["beam_seconds"] = time.time() - t0
        self.log(f"\nMonte-Carlo beam: {n_beam} rays traced in {out['beam_seconds']:.1f} s "
                 f"({np.mean(tm.nsteps):.0f} DOPRI5 steps/ray); fraction passing all apertures/slits up to the "
                 f"specimen {tm.transmission('sample'):.4f}, up to the detector {tm.transmission():.4f}")
        self.store.add_rays("mixed_state", tm, "Monte-Carlo mixed-state beam (energy spread, source size)")
        # first-order and aberrations
        fo = {}
        if self.is_imaging():
            th = 10e-3
            ia = rs.imaging_aberrations(zs, zd, 2 * th, n_grid=11, max_order=5)
            cc = rs.chromatic(zs, zd, th, n_grid=7, max_order=3)
            mg = rs.magnification(zs, zd)
            fo.update(magnification=(abs(mg["M"]), ""), image_rotation=(mg["rotation_deg"], "deg"),
                      Cs=(ia["coef"]["C30_a"], "m"), C5=(ia["coef"]["C50_a"], "m"), Cc=(cc["Cc"], "m"),
                      defocus=(ia["coef"]["C10_a"], "m"),
                      pixel_size_at_specimen=(self.detector.pixel_size[0] / abs(mg["M"]), "m"))
            out["imaging_aberrations"] = ia
            self.store.add_aberrations("imaging", ia["coef"], "object-referred wave aberrations of the imaging "
                                                              "specimen -> detector (RaySim, Krivanek C_nm)")
            self.log("\nimaging aberrations (object referred):\n" + ab.table(ia["coef"]))
            self.log(f"  |M| = {abs(mg['M']):.4g}, rotation {mg['rotation_deg']:.1f} deg, Cc = {cc['Cc'] * 1e3:.3f} mm")
        else:
            pa = rs.probe_aberrations(lim, max_order=3, n_grid=15)
            cc = rs.chromatic(zs, zs + 1e-9, 1e-3) if False else None
            tr = rs.transfer(zs, zd)
            sv = np.linalg.svd(tr["M_can"][:2, 2:], compute_uv=False)
            fo.update(semi_convergence_angle=(pa["alpha"], "rad"), Cs_probe=(pa["coef"]["C30_a"], "m"),
                      defocus=(pa["coef"]["C10_a"], "m"), camera_length=(float(sv.mean()), "m"),
                      detector_angle_per_pixel=(self.detector.pixel_size[0] / float(sv.mean()), "rad"))
            # probe chromatic aberration: focus shift per eV
            p1 = rs.probe_aberrations(lim, max_order=3, n_grid=9, dE=+1.0)
            p2 = rs.probe_aberrations(lim, max_order=3, n_grid=9, dE=-1.0)
            E = rs.energy_at(zs)
            fo["Cc_probe"] = (-(p1["coef"]["C10_a"] - p2["coef"]["C10_a"]) / 2 * E, "m")
            out["probe_aberrations"] = pa
            self.store.add_aberrations("probe", pa["coef"], "wave aberrations of the probe at the specimen "
                                                            "(RaySim, Krivanek C_nm)",
                                       extra={"semi_convergence_angle": {"value": pa["alpha"], "@units": "rad"}})
            if abs(pa["coef"]["C10_a"]) > 1e-4:
                self.log(f"\nilluminating beam strongly defocused (probe-aberration fit not meaningful); "
                         f"apparent crossover / defocus: see NXem_optical_system; total slope spread of the rim rays "
                         f"(incl. the azimuthal Larmor/Busch component) {pa['alpha'] * 1e3:.3f} mrad")
            else:
                self.log(f"\nprobe: semi-convergence angle {pa['alpha'] * 1e3:.3f} mrad, aberrations:\n" + ab.table(pa["coef"]))
            self.log(f"  camera length (specimen -> {self.detector.name}) {sv.mean() * 1e3:.2f} mm"
                     + ("" if abs(pa["coef"]["C10_a"]) > 1e-4 else f", Cc(probe) = {fo['Cc_probe'][0] * 1e3:.3f} mm"))
        # energy distribution at the specimen (monochromator) and at the detector
        ed = self.ws.energy_distribution(lim, plane=None, n=n_beam, seed=seed + 1)
        out["energy_at_sample"] = ed
        fo["energy_spread_at_sample_fwhm"] = (ed.get("fwhm", float("nan")), "eV")
        fo["beam_transmission_to_sample"] = (ed["transmission"], "")
        self.log(f"energy spread: source {ed['fwhm_in']:.3f} eV FWHM -> at the specimen {ed.get('fwhm', 0):.3f} eV "
                 f"(transmission {ed['transmission']:.4f})")
        bins = np.linspace(ed["dE_all"].min(), ed["dE_all"].max(), 61)
        h0, _ = np.histogram(ed["dE_all"], bins)
        h1, _ = np.histogram(ed["dE"], bins)
        self.store.add_array("energy_distribution", {"dE": {"value": 0.5 * (bins[1:] + bins[:-1]), "@units": "eV"},
                                                     "source": h0, "at_sample": h1, "@axes": ["dE"]},
                             "energy distribution of the source and of the electrons reaching the specimen",
                             "at_sample")
        self.store.add_parameters("first_order", fo, "first-order properties and key aberrations from RaySim")
        out["first_order"] = fo
        self.results["trace"] = out
        return out

    # ------------------------------------------------------------------ 4. waves
    def waves(self, extent: float = 5e-9, sampling: Optional[float] = None, n_energy: int = 5, n_source: int = 1,
              roi_half: Optional[int] = None, theta_fit: float = 20e-3, store_modes: int = 1,
              objective_aperture: Optional[float] = None, energy_fwhm: Optional[float] = None,
              phase_correction: Optional[Callable[[float], Dict[str, float]]] = None):
        """Propagate the specimen wave, with optional imaging coefficients added per energy offset.

        An explicit energy_fwhm samples a Gaussian of that width in eV.
        """
        sc, rs, ws = self.scope, self.rs, self.ws
        imaging = self.is_imaging()
        E = rs.energy_at(self.sample_z)
        lam = wavelength(E)
        if sampling is None:
            # Nyquist for the detector angles / imaging aperture
            if imaging:
                sampling = 0.025e-9
            else:
                tr = rs.transfer(self.sample_z, self.detector.z)
                tmax = ws._detector_theta_max(self.detector, tr["M_can"][:2, 2:])
                sampling = lam / (2.2 * tmax)
            sampling = float(min(max(sampling, 0.01e-9), 0.05e-9))
        t0 = time.time()
        spec = ws.mos2_specimen(extent=extent, sampling=sampling)
        self.store.add_specimen(spec)
        self.log(f"\nMoS2 specimen: {spec.info['n_atoms']} atoms, {spec.gpts[0]}x{spec.gpts[1]} grid, "
                 f"sampling {spec.sampling[0] * 1e12:.1f} pm, {spec.info['num_slices']} slices")
        # coherence modes: energies from the transmitted energy distribution (monochromator!)
        ed = self.results.get("trace", {}).get("energy_at_sample")
        lim = self.illumination_aperture()
        if energy_fwhm is None and ed is not None and "samples" in ed and n_energy > 1:
            q = (np.arange(n_energy) + 0.5) / n_energy
            es = (np.quantile(ed["dE"], q) - 0 * np.mean(ed["dE"]), np.full(n_energy, 1.0 / n_energy))
            modes = ws.coherence_modes(energy_samples=es, n_source=n_source)
        else:
            modes = ws.coherence_modes(energy_fwhm=energy_fwhm, n_energy=n_energy, n_source=n_source)
        des = ", ".join("%+.3f" % e for e in sorted({round(m["dE"], 6) for m in modes}))
        self.log(f"{len(modes)} coherence modes (energies dE = {des} eV"
                 + (f", {n_source}x{n_source} source points)" if n_source > 1 else ")"))
        det = self.detector
        roi = None
        if imaging:
            tr0 = ws.imaging_transfer(self.sample_z, det.z, theta_fit)
            M = math.sqrt(abs(np.linalg.det(tr0["A"])))
            P = det.R.T @ (np.r_[tr0["image_origin"], det.z] - det.center)
            ci = int(round(P[0] / det.pixel_size[0] + (det.npix[0] - 1) / 2))
            cj = int(round(P[1] / det.pixel_size[1] + (det.npix[1] - 1) / 2))
            h = roi_half or max(2, int(0.5 * extent * M / det.pixel_size[0] * 1.05))
            roi = (max(ci - h, 0), min(ci + h, det.npix[0]), max(cj - h, 0), min(cj + h, det.npix[1]))
        img = 0.0
        stored = {}
        amap_cache = {}
        # the stored ('nominal') mode: energy closest to the mean, source point closest to the axis
        k_nom = int(np.argmin([abs(m["dE"]) + 1e9 * math.hypot(*m["source_xy"]) for m in modes]))
        if imaging and objective_aperture is None:
            # angular acceptance of the imaging optics (objective aperture etc.) from traced rays
            acc = ws.angle_map(self.sample_z, det.z, 2 * theta_fit, n_grid=41, deg=3)
            if np.isfinite(acc["acceptance"]):
                objective_aperture = acc["limit"]
                self.log(f"objective aperture acceptance (from rays): {acc['acceptance'] * 1e3:.2f} mrad")
        for k, md in enumerate(modes):
            inc, info = ws.incident_wave(spec, limit=lim, dE=md["dE"], source_xy=md["source_xy"])
            ex = ws.transmit(inc, spec)
            if imaging:
                tr = ws.imaging_transfer(self.sample_z, det.z, theta_fit, dE=md["dE"])
                extra = phase_correction(md["dE"]) if phase_correction is not None else None
                d = ws.image_to_detector(ex, det, md["dE"], tr, objective_aperture=objective_aperture,
                                         roi=roi, extra_coef=extra)
            else:
                key = md["dE"]
                if key not in amap_cache:
                    tr = rs.transfer(self.sample_z, det.z, md["dE"])
                    detector_angle = ws._detector_theta_max(det, tr["M_can"][:2, 2:])
                    nyquist_angle = ex.wavelength / (2 * min(ex.sampling))
                    tmax = min(detector_angle, nyquist_angle)
                    amap_cache[key] = ws.angle_map(self.sample_z, det.z, tmax, md["dE"], det=det,
                                                   x0=inc.origin, refine_pupil=True)
                d = ws.far_field_to_detector(ex, det, md["dE"], amap=amap_cache[key])
            img = img + md["weight"] * np.nan_to_num(d["intensity"])
            if k == k_nom:
                stored["nominal"] = dict(incident=inc, exit=ex, detector=d, info=info)
        self.log(f"wave simulation: {time.time() - t0:.1f} s")
        nom = stored["nominal"]
        res = dict(specimen=spec, modes=modes, image=img, roi=roi, imaging=imaging, **nom)
        # coherent single-mode detector image too
        res["image_coherent"] = nom["detector"]["intensity"]
        # Wigner function of the incident wave (x cut) and ray phase space
        inc = nom["incident"]
        cut = inc.array[:, inc.gpts[1] // 2]
        Wd, xw, tw = ws.wigner_1d(cut, inc.sampling[0], inc.wavelength)
        rays = rs.point_source_rays(lim, n_grid=41, n_rim=0)
        rx, rp, _ = ws.ray_phase_space(rays, self.sample_z, cut=inc.sampling[1] * 2 if not imaging else None)
        res["wigner"] = dict(W=Wd, x=xw + inc.origin[0], theta=tw, ray_x=rx, ray_p=rp)
        # store
        self.store.add_wave("incident", nom["incident"], "coherent incident wave at the specimen (from rays)")
        self.store.add_wave("exit", nom["exit"], "exit wave after the MoS2 monolayer (abTEM multislice)")
        if imaging:
            self.store.add_wave("image_object_coordinates", nom["detector"]["image_wave"],
                                "aberrated image wave in object coordinates")
            if phase_correction is not None:
                self.store.add_aberrations("image_transfer", nom["detector"]["coef"],
                                           "Applied image transfer coefficients of the nominal energy mode")
        units = "relative to the incident plane wave" if imaging else "electrons per pixel (per incident electron)"
        self.store.add_image("coherent", nom["detector"]["intensity"], f"coherent detector image ({det.name})",
                             det.pixel_size, units, det.npix, roi, log_signal=not imaging)
        self.store.add_image("partially_coherent", img, f"partially coherent detector image ({det.name}), "
                                                        f"{len(modes)} modes", det.pixel_size, units, det.npix, roi,
                             log_signal=not imaging)
        if roi is not None:
            self.store.results["detector_partially_coherent"]["roi"] = list(roi)
        self.store.add_array("wigner", {"W": Wd, "x": {"value": xw + inc.origin[0], "@units": "m"},
                                        "theta": {"value": tw, "@units": "rad"},
                                        "ray_x": {"value": rx, "@units": "m"}, "ray_theta": {"value": rp, "@units": "rad"},
                                        "@axes": ["x", "theta"]},
                             "Wigner function of the incident wave (x cut) and ray phase-space samples", "W")
        self.store.add_config(coherence_modes={"value": len(modes)}, specimen_extent=_q(list(spec.extent), "m"),
                              specimen_sampling=_q(list(spec.sampling), "m"))
        self.results["waves"] = res
        return res

    # ------------------------------------------------------------------ 5. store / run
    DEFAULT_VIEWS = ("detector_diffraction_pattern", "detector_partially_coherent", "detector_coherent",
                     "diagram_3d")

    def save(self, path: str, default_view: Optional[str] = "auto") -> str:
        """Write the NeXus file.  ``default_view``: name of the NXdata group in
        /entry/simulation/results that NeXus viewers show on opening (the
        @default chain / -> entry -> simulation -> results -> name).  'auto' (default)
        selects the detector image (diffraction pattern / partially coherent /
        coherent image, in this order; the 3-D diagram if no detector image was
        computed), unless a default was already set with store.set_default();
        None writes no default plot."""
        if default_view == "auto":
            if self.store.default is None:
                for name in self.DEFAULT_VIEWS:
                    if name in self.store.results:
                        self.store.set_default(name)
                        break
        elif default_view is not None:
            if default_view not in self.store.results:
                raise KeyError(f"no result group '{default_view}' (available: "
                               f"{[k for k in self.store.results if not k.startswith('@')]})")
            self.store.set_default(default_view)
        else:
            self.store.default = None
        p = self.store.write(path)
        self.log(f"\nNeXus file written: {p}" + (f" (default view: {self.store.default})" if self.store.default else ""))
        return p

    def run(self, output: Optional[str] = None, diagram: bool = True, **wave_kw) -> Dict:
        self.setup()
        if diagram:
            self.diagram()
        self.trace()
        self.waves(**wave_kw)
        if output:
            self.results["file"] = self.save(output)
        return self.results


def _q(v, u):
    return {"value": v, "@units": u}
