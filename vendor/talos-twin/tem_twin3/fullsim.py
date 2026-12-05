# SPDX-License-Identifier: GPL-3.0-only
# This file contains or uses code that Hüseyin Çelik contributed under the GNU General Public License v3.0
# (tem-alignment-twin, commit 70dcc14). It is therefore distributed under GPL-3.0, not under EDMORE's Apache-2.0;
# see vendor/emtwin/LICENSE.GPL-3.0 and vendor/emtwin/NOTICE.
"""
Optional full simulation of the twin's current state with emtwin (Koch group).

The twin's own fast model stays the default for everything (live view, AutoScript, alignments). On request,
this module hands the *current* state of the twin to emtwin, which

  1. builds the selected instrument column from a NeXus NXem configuration,
  2. traces rays with a Runge-Kutta (Dormand-Prince 5(4)) integrator through the field models of TEMGYM Advanced,
  3. reconstructs the illuminating wave and propagates it through a specimen (abTEM multislice),
     or projects a reference grid with geometric bright-field optics in low magnification,
  4. forms the image or diffraction pattern at the camera,
  5. writes everything as a NeXus/HDF5 file (NXem; shareable via NOMAD).

What is taken from the twin: operating mode (TEM imaging / diffraction / STEM), high tension, C2 / objective / SA
apertures (size, in or out), the true defocus (objective focus + specimen-height error), objective astigmatism,
beam tilt off the coma-free axis (coma) and the objective-aperture offset, and the camera readout size. The twin's
state at that moment is stored in /entry1/measurement/event1 (NXem_event_data), its hidden misalignments in
/entry1/measurement/event1/twin_state.

Full simulation uses a reference specimen (MoS2 for multislice), with no condenser misalignments or drift.

    from tem_twin3 import fullsim
    ok, why = fullsim.available()
    r = fullsim.run(state)          # state: fullsim.twin_state(microscope) or the server-side equivalent

Requires emtwin and its dependencies (numba, scipy, h5py, abtem, ase); see INSTALL.md, "Full simulation".
"""
from __future__ import annotations

import json
import math
import os
import sys
import time
from pathlib import Path

import numpy as np

from . import instrument

NEXUS_DIR = Path(__file__).resolve().parent.parent / "nexus"
CONFIGS = {"tem": "talos_f200x_tem.yaml", "diffraction": "talos_f200x_diffraction.yaml",
           "stem": "talos_f200x_stem.yaml"}
C2_UM, OBJ_UM, SA_UM = [50, 70, 150], [10, 20, 40], [10, 40, 100, 200]
RETRACTED_UM = 3000.0           # objective / SA aperture out of the beam
C2_OUT_UM = 300.0               # C2 aperture out: the beam is limited further up (gun / C1 crossover); a wider
                                # opening sends rays outside the range of the third-order field expansion
CETA_PIXEL_M, CETA_NPIX = 14e-6, 4096
TEM_WAVE_FIT_ANGLE = 20e-3


PROFILE_KEYS = {"tem": "tem_imaging", "diffraction": "tem_diffraction", "stem": "stem"}


def config_file(mode, cfg=None):
    """Resolve the mode-specific model, with the historical fallback for legacy profiles."""
    profile = instrument.current()
    key = PROFILE_KEYS.get(mode)
    if key is None:
        raise ValueError("Unknown full-simulation mode: %s" % mode)
    models = profile.get("nexus") or {}
    model = models.get(key)
    if model:
        path = NEXUS_DIR.parent / Path(model).expanduser()
    elif models or profile.get("column_geometry"):
        raise ValueError("%s has no full-simulation column for %s" % (profile["name"], mode))
    else:
        cfg = cfg if cfg is not None else _settings()
        path = Path(cfg.get("configs_dir") or NEXUS_DIR) / CONFIGS[mode]
    if not path.is_file():
        raise FileNotFoundError("Full-simulation column not found: %s" % path)
    return path


def _settings():
    try:
        from . import settings
        return settings.get().get("full_simulation", {})
    except Exception:
        return {}


def _import_emtwin():
    """EDMORE's own emtwin (vendor/emtwin); full_simulation.emtwin_path only for a development copy elsewhere."""
    path = _settings().get("emtwin_path")
    if path and str(path) not in sys.path and os.path.isdir(str(path)):
        sys.path.insert(0, str(path))
        import emtwin  # noqa: F401
    else:
        from . import edmore_emtwin
        edmore_emtwin.load()
    from emtwin.TwinSim import TwinSim
    from emtwin import MicroscopeBuilder as MB
    from emtwin.RaySim import Rays
    return TwinSim, MB, Rays


def available():
    """(True, version info) if emtwin and its dependencies import, else (False, reason)."""
    try:
        _import_emtwin()
        import abtem
        return True, "emtwin + abTEM %s" % abtem.__version__
    except Exception as ex:
        return False, ("the full simulation needs emtwin (part of EDMORE, vendor/emtwin) and abTEM: %s. "
                       "pip install abtem ase numba" % ex)


# ------------------------------------------------------------------ the twin's state
def mode_of(S):
    if S.get("stem", {}).get("on") or str(S.get("optical_mode", "")).lower() == "stem":
        return "stem"
    return "diffraction" if S.get("mode") == "diff" else "tem"


def _q(v, u):
    return {"value": v, "@units": u}


def _set(group, key, value, units):
    group[key] = _q(value, units)


def _apertures(state, mode, column, low_mag=False):
    """Share aperture insertion and diameter conversion between tracing and export."""
    sizes_by_name = column.get("apertures_um") or {}
    legacy_lm = mode == "tem" and state.get("lm") and not low_mag
    for key, name, defaults in (("c2", "c2_aperture", C2_UM), ("obj", "objective_aperture", OBJ_UM),
                                ("sa", "sa_aperture", SA_UM)):
        sizes = sizes_by_name.get("objective" if key == "obj" else key, defaults)
        a = state["S"].get(key) or {}
        inserted = bool(a.get("in")) and not (key == "obj" and legacy_lm)
        if inserted:
            index = int(a.get("size", 0))
            if not 0 <= index < len(sizes):
                raise ValueError("%s aperture index %d outside the instrument's table" % (key, index))
            um = sizes[index]
        elif key == "c2":
            um = max(sizes) if mode == "stem" else C2_OUT_UM
        else:
            um = RETRACTED_UM
        yield name, inserted, float(um)


def _configure_diffraction_projector(inst, state, kv):
    """Apply a projector excitation program before emtwin solves the column."""
    optics = inst["optics"]
    program = optics.pop("camera_length_program", None)
    if program is None:
        return None
    profile = instrument.current()
    mm = instrument.tem_camera_length(state["S"], profile)
    names = program["lenses"]
    matches = [row[2:] for row in program["settings"] if row[0] == kv and row[1] == mm]
    if not matches and not profile.get("nexus"):
        return None                                # legacy profiles borrowing another instrument's column
    if len(matches) != 1:
        raise ValueError(f"{profile['name']}: no unique projector setting for {mm:g} mm at {kv:g} kV")
    fields = matches[0]
    if len(fields) != len(names) or not np.isfinite(fields).all() or any(v < 0 for v in fields):
        raise ValueError(f"{profile['name']}: invalid projector fields for {mm:g} mm at {kv:g} kV")
    for name, field in zip(names, fields):
        model = inst["ebeam_column"][name]["optics_model"]
        _set(model, "peak_field", float(field), "T")
        model["excitation"] = {"@NX_class": "NXparameters", "mode": "fixed"}
    _set(optics, "camera_length", float(mm), "mm")
    return float(mm)


def _configure_low_magnification(tree, state):
    """Set up the lens program for the active TEM magnification step."""
    from . import fullsim_lm

    inst = tree["entry1"]["measurement"]["instrument"]
    program = inst["optics"].pop("low_magnification_program", None)
    nominal = state.get("magnification")
    if not state.get("lm") or nominal is None or program is None:
        return False
    kv = float(state["S"].get("ht") or inst["ebeam_column"]["electron_source"]["voltage"]["value"])
    fields = [row[2:] for row in program["settings"] if row[0] == kv and row[1] == nominal]
    profile = instrument.current()
    if not fields and not profile.get("nexus"):
        return False
    if len(fields) != 1 or len(fields[0]) != len(program["lenses"]) or \
            not np.isfinite(fields[0]).all() or any(v < 0 for v in fields[0]):
        raise ValueError(f"{profile['name']}: no valid LM projector setting for {nominal:g}× at {kv:g} kV")
    fullsim_lm.configure(tree, program, fields[0])
    return True


def configure_tree(tree, state, mode, size, column=None, low_mag=False):
    """Put the twin's settings into the NeXus tree (before the design is solved)."""
    S, fs = state["S"], state.get("fullsim", {})
    inst = tree["entry1"]["measurement"]["instrument"]
    col = inst["ebeam_column"]
    column = instrument.column_parameters() if column is None else column
    src = col["electron_source"]
    model_kv = float(src["voltage"]["value"])
    kv = float(S.get("ht") or model_kv)
    if abs(kv - model_kv) > 1e-6:
        _set(src, "voltage", kv, "kV")
        acc = col["accelerator"]["optics_model"]
        start = float(src["optics_model"]["start_potential"]["value"])
        n = len(acc["step_potentials"]["value"])
        acc["step_potentials"] = _q([(kv * 1e3 - start) / n] * n, "V")
        _set(col["accelerator"], "voltage", (kv * 1e3 - start) / 1e3, "kV")
    for name, inserted, um in _apertures(state, mode, column, low_mag):
        _set(col[name], "size", um, "um")
        col[name]["description"] = ("%s: %g um inserted" % (name.replace("_", " "), um)) if inserted else \
            "%s: retracted" % name.replace("_", " ")
    if mode == "tem":
        _set(inst["optics"], "defocus", float(fs.get("defocus_nm", 0.0)), "nm")
        energy_fwhm = column.get("energy_spread_ev")
        if energy_fwhm is not None:
            _set(src["optics_model"], "energy_spread", float(energy_fwhm), "eV")
            if "energy_spread" in src:
                _set(src, "energy_spread", float(energy_fwhm), "eV")
    det = inst["bm_ceta"]                                     # camera readout (binning) as acquired by the twin
    camera = column.get("camera") or {}
    px = camera.get("pixel_um", CETA_PIXEL_M * 1e6) * camera.get("pixels", CETA_NPIX) / size
    _set(det, "x_pixel_size", px, "um")
    _set(det, "y_pixel_size", px, "um")
    det["number_of_pixels"] = [int(size), int(size)]
    return tree


def _calibrate_stigmator(tw, z_img, theta=5e-3):
    """Response of the objective astigmatism A1 (complex, m) to the objective stigmator: K0 at azimuth 0 and
    K45 at azimuth 45 deg, per tesla of pole field."""
    rs, st = tw.rs, tw.scope.element("objective_stigmator")
    zs = tw.sample_z

    def a1():
        c = rs.imaging_aberrations(zs, z_img, theta, max_order=2)["coef"]
        return complex(c.get("C12_a", 0.0), c.get("C12_b", 0.0))
    p0, az0 = st.params["pole_field"], st.params["azimuth"]
    base = a1()
    out = []
    for az in (0.0, math.pi / 4):
        st.params["pole_field"], st.params["azimuth"] = 1e-3, az
        rs.refresh()
        out.append((a1() - base) / 1e-3)
    st.params["pole_field"], st.params["azimuth"] = p0, az0
    rs.refresh()
    return base, out[0], out[1]


def apply_aberrations(tw, state, mode, log, low_mag=False):
    """After the design solve: objective astigmatism (stigmator), beam tilt off the coma-free axis (both beam
    deflectors, no shift at the specimen), objective-aperture offset."""
    fs = state.get("fullsim", {})
    rs, sc = tw.rs, tw.scope
    _, _, Rays = _import_emtwin()
    done = {}
    if mode == "tem" and not low_mag and fs.get("A1_nm"):
        z_img = sc.element("sa_aperture").z
        base, K0, K45 = _calibrate_stigmator(tw, z_img)
        target = fs["A1_nm"] * 1e-9 * complex(math.cos(2 * math.radians(fs["A1_deg"])),
                                              math.sin(2 * math.radians(fs["A1_deg"]))) - base
        M = np.array([[K0.real, K45.real], [K0.imag, K45.imag]])
        X, Y = np.linalg.solve(M, [target.real, target.imag])          # X = p cos 2az, Y = p sin 2az
        st = sc.element("objective_stigmator")
        st.params["pole_field"], st.params["azimuth"] = float(math.hypot(X, Y)), float(math.atan2(Y, X) / 2)
        rs.refresh()
        c = rs.imaging_aberrations(tw.sample_z, z_img, 5e-3, max_order=2)["coef"]
        a1 = complex(c.get("C12_a", 0.0), c.get("C12_b", 0.0))
        done["objective_astigmatism_nm"] = [round(abs(a1) * 1e9, 2), round(math.degrees(np.angle(a1)) / 2, 1)]
        done["objective_astigmatism_twin_nm"] = [round(fs["A1_nm"], 2), round(fs["A1_deg"], 1)]
    tilt = np.array(fs.get("tilt_mrad", [0.0, 0.0]), float) * 1e-3
    if np.hypot(*tilt) > 1e-6:
        up, lo = sc.element("beam_deflector_upper"), sc.element("beam_deflector_lower")
        knobs = [(up, "field_x"), (up, "field_y"), (lo, "field_x"), (lo, "field_y")]

        def chief():
            r = Rays(0.0, np.zeros((1, 4)), np.zeros(1), np.ones(1), np.zeros((1, 2)))
            o, _ = rs.trace(r, planes=[(tw.sample_z, "s")], apertures=False).at("s")
            return o[0, :4]
        step = 2e-6                                                # T: ~0.5 mrad of tilt, well inside the linear range
        for _ in range(3):                                         # Newton steps: tilt as wanted, no shift
            c0 = chief()
            J = np.zeros((4, 4))
            for j, (e, k) in enumerate(knobs):
                e.params[k] += step
                rs.refresh()
                J[:, j] = (chief() - c0) / step
                e.params[k] -= step
            rs.refresh()
            if not np.isfinite(J).all() or not np.isfinite(c0).all():
                raise RuntimeError("beam-tilt calibration failed (chief ray %s, response %s)" % (c0, J.tolist()))
            dk = np.linalg.lstsq(J, np.r_[0.0, 0.0, tilt] - c0, rcond=None)[0]
            for (e, k), d in zip(knobs, dk):
                e.params[k] += float(d)
            rs.refresh()
        c1 = chief()
        done["beam_tilt_mrad"] = [float(c1[2] * 1e3), float(c1[3] * 1e3)]
        done["beam_shift_at_specimen_nm"] = float(np.hypot(c1[0], c1[1]) * 1e9)
    off = np.array(fs.get("objOff_mrad", [0.0, 0.0]), float) * 1e-3
    oap = sc.element("objective_aperture")
    if mode == "tem" and not low_mag and np.hypot(*off) > 1e-7 and oap.params.get("diameter", 1) < 1e-3:
        T = rs.transfer(tw.sample_z, oap.z)["M_can"]
        oap.center = np.array(oap.center, float)
        oap.center[:2] = T[:2, 2:] @ off                           # angle at the specimen -> position in the BFP
        rs.refresh()
        done["objective_aperture_offset_um"] = [float(v * 1e6) for v in oap.center[:2]]
    if done:
        log("  twin state applied: " + ", ".join("%s %s" % (k, v) for k, v in done.items()))
    return done


def _tem_wave_calibration(tw, column, first_order):
    """Calibrate imaging phase at the specimen using the twin's optical targets."""
    cs_mm, cc_mm = column.get("cs_mm"), column.get("cc_mm")
    if "Cs" not in first_order or (cs_mm is None and cc_mm is None):
        return None, {}
    rs, zs, zd = tw.rs, tw.sample_z, tw.detector.z
    ray_cs = float(first_order["Cs"][0])
    ray_slope = rs.chromatic(zs, zd, TEM_WAVE_FIT_ANGLE, n_grid=11, max_order=5)["dC1_per_eV"]
    # The profile's Cc uses the kinetic-energy convention: dC1/dE = -Cc/E.
    image_cs = ray_cs if cs_mm is None else float(cs_mm) * 1e-3
    image_slope = ray_slope if cc_mm is None else -float(cc_mm) * 1e-3 / rs.energy_at(zs)

    def phase_correction(energy_offset_ev):
        return {"C30_a": image_cs - ray_cs, "C10_a": (image_slope - ray_slope) * energy_offset_ev}

    data = {
        "ray_cs": (ray_cs * 1e3, "mm"),
        "image_cs": (image_cs * 1e3, "mm"),
        "ray_defocus_per_energy": (ray_slope * 1e9, "nm/eV"),
        "image_defocus_per_energy": (image_slope * 1e9, "nm/eV"),
        "source_energy_spread_fwhm": (tw.scope.source.energy_spread, "eV"),
    }
    return phase_correction, data


def _event_group(f, state, mode, config, applied, column):
    """/entry1/measurement/event1 (NXem_event_data): the instrument state that changes during a session."""
    import h5py
    meas = f["entry1/measurement"]
    n = 1
    while "event%d" % n in meas:
        n += 1
    ev = meas.create_group("event%d" % n)
    ev.attrs["NX_class"] = "NXem_event_data"
    ev["start_time"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    ins = ev.create_group("instrument")
    ins.attrs["NX_class"] = "NXem_instrument"
    S, fs = state["S"], state.get("fullsim", {})
    opt = ins.create_group("optics")
    opt.attrs["NX_class"] = "NXem_optical_system"

    def fld(g, k, v, u=None):
        g[k] = v
        if u:
            g[k].attrs["units"] = u
    low_mag = applied.get("imaging_range") == "LM"
    fld(opt, "operation_mode", "TEM low magnification" if low_mag else
        {"tem": "TEM imaging", "diffraction": "selected-area diffraction", "stem": "STEM"}[mode])
    if low_mag:
        fld(opt, "magnification", applied["magnification"])
        fld(opt, "nominal_magnification", applied["nominal_magnification"])
        fld(opt, "pixel_size_at_specimen", applied["pixel_size_at_specimen_m"], "m")
    elif state.get("magnification"):
        fld(opt, "magnification", float(state["magnification"]))
    if "camera_length_mm" in applied:
        fld(opt, "camera_length", applied["camera_length_mm"], "mm")
    fld(opt, "defocus", applied["defocus_nm"] if low_mag else float(fs.get("defocus_nm", 0.0)), "nm")
    src = ins.create_group("ebeam_column")
    src.attrs["NX_class"] = "NXebeam_column"
    es = src.create_group("electron_source")
    es.attrs["NX_class"] = "NXsource"
    fld(es, "voltage", float(S.get("ht") or 0), "kV")
    for name, inserted, um in _apertures(state, mode, column, low_mag):
        g = src.create_group(name)
        g.attrs["NX_class"] = "NXaperture"
        fld(g, "description", "inserted" if inserted else "retracted")
        if inserted:
            fld(g, "size", um, "um")
    st = S.get("stage") or {}
    stg = ins.create_group("stage")
    stg.attrs["NX_class"] = "NXmanipulator"
    for k, u, s in (("x", "um", 1e-3), ("y", "um", 1e-3), ("z", "um", 1.0)):
        if k in st:
            fld(stg, k, float(st[k]) * s, u)
    tws = ev.create_group("twin_state")
    tws.attrs["NX_class"] = "NXcollection"
    fld(tws, "description", "TEM Alignment Twin 3: hidden misalignments (ground truth) and the values handed "
                            "to emtwin")
    fld(tws, "metrics_json", json.dumps(state.get("metrics", {})))
    fld(tws, "applied_json", json.dumps(applied))
    fld(tws, "configuration_file", str(config))
    return ev.name


def run(state, mode=None, size=None, out_dir=None, n_energy=None, extent_nm=None, log=print):
    """Full simulation of the twin state ``state`` = {"S": page state, "fullsim": {...}, "metrics": {...},
    "magnification": ..., "lm": bool}. Returns dict(file, image, pixel_size_m, mode, seconds, ...)."""
    from . import fullsim_lm

    TwinSim, MB, _ = _import_emtwin()
    cfg = _settings()
    mode = mode or mode_of(state["S"])
    size = int(size or cfg.get("camera_size", 512))
    out_dir = Path(out_dir or cfg.get("output_dir") or (Path.home() / "tem_twin_data" / "fullsim"))
    out_dir.mkdir(parents=True, exist_ok=True)
    config = config_file(mode, cfg)
    t0 = time.time()
    column = instrument.column_parameters()
    tree = MB.load_tree(str(config))
    inst = tree["entry1"]["measurement"]["instrument"]
    optics = inst["optics"]
    nominal = state.get("magnification")
    low_mag = mode == "tem" and _configure_low_magnification(tree, state)
    configure_tree(tree, state, mode, size, column, low_mag)
    requested_mm = None
    if mode == "diffraction":
        kv = float(inst["ebeam_column"]["electron_source"]["voltage"]["value"])
        requested_mm = _configure_diffraction_projector(inst, state, kv)
    # Intentional defocus can move the camera away from the paraxial image plane while staying in TEM imaging.
    sim_options = {"imaging": True} if mode == "tem" and not low_mag else {}
    tw = TwinSim(tree, verbose=False, **sim_options)
    tw.scope.source_file = str(config)
    tw.setup(set_defocus=not low_mag)
    if mode == "tem" and not low_mag and state.get("field_nm"):
        # the twin's magnification: the YAML projector gives a fixed magnification; at high magnification the
        # projector only enlarges the image (its aberrations are negligible), so the simulated camera pixel is
        # scaled to cover the same specimen area as one pixel of the twin's frame
        T = tw.rs.transfer(tw.sample_z, tw.scope.detector("bm_ceta").z)["M_kin"]
        M_col = float(np.sqrt(abs(np.linalg.det(T[:2, :2]))))
        det = tw.scope.detector("bm_ceta")
        px_twin = state["field_nm"] * 1e-9 / size
        det.pixel_size = np.array([px_twin * M_col] * 2)
        log("  twin field %.1f nm on %d px: camera pixel %.3g um at column magnification %.0f"
            % (state["field_nm"], size, px_twin * M_col * 1e6, M_col))
    applied = apply_aberrations(tw, state, mode, log, low_mag)
    if requested_mm is not None:
        # The specimen lies in the objective field; diffraction maps canonical angles.
        matrix = tw.rs.transfer(tw.sample_z, tw.detector.z)["M_can"]
        lengths_mm = np.linalg.svd(matrix[:2, 2:], compute_uv=False) * 1e3
        if not np.allclose(lengths_mm, requested_mm, rtol=0.01) or np.linalg.norm(matrix[:2, :2], ord=2) > 0.01:
            raise RuntimeError(f"Projector did not form a focused diffraction plane at {requested_mm:g} mm")
        applied["camera_length_mm"] = float(lengths_mm.mean())
        log("  camera length: %.3f mm (selected %g mm)" % (applied["camera_length_mm"], requested_mm))
    det = tw.scope.detector("bm_ceta")
    if low_mag:
        defocus = float(state.get("fullsim", {}).get("defocus_nm", 0.0))
        defocus_nm = fullsim_lm.focus(tw, nominal, defocus)
        img, magnification = fullsim_lm.image(tw, state)
        pixel_m = float(det.pixel_size[0] / magnification)
        field_um = pixel_m * det.npix[0] * 1e6
        _set(optics, "magnification", magnification, "")
        _set(optics, "defocus", defocus_nm, "nm")
        applied.update(imaging_range="LM", nominal_magnification=float(nominal), magnification=magnification,
                       defocus_nm=defocus_nm, focus_lens=fullsim_lm.FOCUS_LENS, field_of_view_um=field_um,
                       pixel_size_at_specimen_m=pixel_m)
        log(f"  LM: {magnification:.2f}× at the camera, {field_um:.1f} µm field, {defocus_nm:+.0f} nm defocus")
        roi = None
    else:
        trace = tw.trace()
        wave_options = {}
        if mode == "tem" and not state.get("lm"):
            phase_correction, calibration = _tem_wave_calibration(tw, column, trace["first_order"])
            if phase_correction is not None:
                wave_options.update(phase_correction=phase_correction, theta_fit=TEM_WAVE_FIT_ANGLE)
                # With a monochromator, use the traced energy distribution at the specimen.
                if not any(isinstance(g, dict) and g.get("@NX_class") == "NXmonochromator"
                           for g in inst["ebeam_column"].values()):
                    wave_options["energy_fwhm"] = tw.scope.source.energy_spread
                tw.store.add_parameters("image_aberration_calibration", calibration,
                                        "Ray-traced and applied wave-phase coefficients at the specimen")
                applied["image_aberration_calibration"] = {
                    key: {"value": value, "units": units} for key, (value, units) in calibration.items()
                }
                log("  image phase: Cs %.4g → %.4g mm, dC1/dE %.4g → %.4g nm/eV" %
                    (calibration["ray_cs"][0], calibration["image_cs"][0],
                     calibration["ray_defocus_per_energy"][0], calibration["image_defocus_per_energy"][0]))
        w = tw.waves(n_energy=int(n_energy or cfg.get("coherence_modes", 5)),
                     extent=float(extent_nm or cfg.get("specimen_extent_nm", 8.0)) * 1e-9, **wave_options)
        img, roi = np.asarray(w["image"], float), w.get("roi")
    stamp = time.strftime("%Y%m%d_%H%M%S")
    if low_mag:
        stamp += f"_{time.time_ns() % 10**9:09d}"
    out = out_dir / ("twin_%s_%s.nxs" % ("lm" if low_mag else mode, stamp))
    tw.save(str(out), default_view="detector_low_magnification" if low_mag else "auto")
    import h5py
    with h5py.File(out, "a") as f:
        ev = _event_group(f, state, mode, config, applied, column)
    log("  full simulation (%s): %.0f s, %s" % (mode, time.time() - t0, out))
    return dict(file=str(out), image=img, pixel_size_m=float(det.pixel_size[0]), mode=mode, roi=roi,
                seconds=time.time() - t0, config=str(config), event=ev, applied=applied)


def twin_state_from_server(t):
    """The state dictionary from inside the AutoScript server (handlers: t = TwinMicroscope)."""
    S = t.S()
    m = t.link.call("metrics")
    from .handlers import MAGS
    magnification, label, _, half_field_nm = MAGS[S["mag"]]
    imaging = S.get("mode") == "img"
    return {"S": S, "fullsim": m.get("fullsim", {}), "metrics": m,
            "magnification": magnification if imaging else None,
            "field_nm": 2 * half_field_nm if imaging else None, "lm": label == "LM"}
