"""
Optional full simulation of the twin's current state with emtwin (Koch group).

The twin's own fast model stays the default for everything (live view, AutoScript, alignments). On request,
this module hands the *current* state of the twin to emtwin, which

  1. builds the Talos column from a NeXus NXem configuration (nexus/talos_f200x_{tem,diffraction,stem}.yaml),
  2. traces rays with a Runge-Kutta (Dormand-Prince 5(4)) integrator through the field models of TEMGYM Advanced,
  3. turns the ray bundle at the specimen into the illuminating wave (Wigner / eikonal),
  4. transmits it through the specimen (abTEM multislice) and propagates it to the camera,
  5. writes everything as a NeXus/HDF5 file (NXem; shareable via NOMAD).

What is taken from the twin: operating mode (TEM imaging / diffraction / STEM), high tension, C2 / objective / SA
apertures (size, in or out), the true defocus (objective focus + specimen-height error), objective astigmatism,
beam tilt off the coma-free axis (coma) and the objective-aperture offset, and the camera readout size. The twin's
state at that moment is stored in /entry1/measurement/event1 (NXem_event_data), its hidden misalignments in
/entry1/measurement/event1/twin_state.

Not (yet) carried over: the specimen (emtwin simulates a MoS2 monolayer), condenser misalignments, drift.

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

NEXUS_DIR = Path(__file__).resolve().parent.parent / "nexus"
CONFIGS = {"tem": "talos_f200x_tem.yaml", "diffraction": "talos_f200x_diffraction.yaml",
           "stem": "talos_f200x_stem.yaml"}
C2_UM, OBJ_UM, SA_UM = [50, 70, 150], [10, 20, 40], [10, 40, 100, 200]
RETRACTED_UM = 3000.0           # objective / SA aperture out of the beam
C2_OUT_UM = 300.0               # C2 aperture out: the beam is limited further up (gun / C1 crossover); a wider
                                # opening sends rays outside the range of the third-order field expansion
CETA_PIXEL_M, CETA_NPIX = 14e-6, 4096


PROFILE_KEYS = {"tem": "tem_imaging", "diffraction": "tem_diffraction", "stem": "stem"}


def config_file(mode, cfg=None):
    """NeXus file of the column for a mode: the one the instrument profile names (instruments/*.yaml, nexus:),
    else full_simulation.configs_dir (or nexus/) with the Talos F200X file name."""
    try:
        from . import instrument
        f = (instrument.current().get("nexus") or {}).get(PROFILE_KEYS[mode])
        if f:
            p = Path(f).expanduser()
            p = p if p.is_absolute() else NEXUS_DIR.parent / p
            if p.exists():
                return p
    except Exception:
        pass
    cfg = cfg if cfg is not None else _settings()
    return Path(cfg.get("configs_dir") or NEXUS_DIR) / CONFIGS[mode]


def _settings():
    try:
        from . import settings
        return settings.get().get("full_simulation", {})
    except Exception:
        return {}


def _import_emtwin():
    path = _settings().get("emtwin_path")
    if path and str(path) not in sys.path and os.path.isdir(str(path)):
        sys.path.insert(0, str(path))
    import emtwin  # noqa: F401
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
        return False, ("emtwin is not installed (%s). See INSTALL.md, 'Full simulation': pip install the emtwin "
                       "folder, or set full_simulation.emtwin_path in twin_settings.yaml." % ex)


# ------------------------------------------------------------------ the twin's state
def mode_of(S):
    if S.get("stem", {}).get("on") or str(S.get("optical_mode", "")).lower() == "stem":
        return "stem"
    return "diffraction" if S.get("mode") == "diff" else "tem"


def _q(v, u):
    return {"value": v, "@units": u}


def _set(group, key, value, units):
    group[key] = _q(value, units)


def configure_tree(tree, state, mode, size):
    """Put the twin's settings into the NeXus tree (before the design is solved)."""
    S, fs = state["S"], state.get("fullsim", {})
    inst = tree["entry1"]["measurement"]["instrument"]
    col = inst["ebeam_column"]
    kv = float(S.get("ht") or 200)
    if abs(kv - 200) > 1e-6:                                  # high tension: source and accelerator stages
        src = col["electron_source"]
        _set(src, "voltage", kv, "kV")
        acc = col["accelerator"]["optics_model"]
        start = float(src["optics_model"]["start_potential"]["value"])
        n = len(acc["step_potentials"]["value"])
        acc["step_potentials"] = _q([(kv * 1e3 - start) / n] * n, "V")
        _set(col["accelerator"], "voltage", (kv * 1e3 - start) / 1e3, "kV")
    lm = state.get("lm", False)
    for key, name, sizes in (("c2", "c2_aperture", C2_UM), ("obj", "objective_aperture", OBJ_UM),
                             ("sa", "sa_aperture", SA_UM)):
        a = S.get(key) or {}
        inserted = bool(a.get("in")) and not (key == "obj" and lm)
        um = sizes[int(a.get("size", 0))] if inserted else (C2_OUT_UM if key == "c2" else RETRACTED_UM)
        if key == "c2" and not inserted and mode == "stem":
            um = float(max(C2_UM))           # STEM needs a C2 aperture (it sets the probe angle): the largest one
        _set(col[name], "size", float(um), "um")
        col[name]["description"] = ("%s: %g um inserted" % (name.replace("_", " "), um)) if inserted else \
            "%s: retracted" % name.replace("_", " ")
    if mode == "tem":
        _set(inst["optics"], "defocus", float(fs.get("defocus_nm", 0.0)), "nm")
    det = inst["bm_ceta"]                                     # camera readout (binning) as acquired by the twin
    px = CETA_PIXEL_M * CETA_NPIX / size
    _set(det, "x_pixel_size", px * 1e6, "um")
    _set(det, "y_pixel_size", px * 1e6, "um")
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


def apply_aberrations(tw, state, mode, log):
    """After the design solve: objective astigmatism (stigmator), beam tilt off the coma-free axis (both beam
    deflectors, no shift at the specimen), objective-aperture offset."""
    fs = state.get("fullsim", {})
    rs, sc = tw.rs, tw.scope
    _, _, Rays = _import_emtwin()
    done = {}
    if mode == "tem" and fs.get("A1_nm"):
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
    if mode == "tem" and np.hypot(*off) > 1e-7 and oap.params.get("diameter", 1) < 1e-3:
        T = rs.transfer(tw.sample_z, oap.z)["M_can"]
        oap.center = np.array(oap.center, float)
        oap.center[:2] = T[:2, 2:] @ off                           # angle at the specimen -> position in the BFP
        rs.refresh()
        done["objective_aperture_offset_um"] = [float(v * 1e6) for v in oap.center[:2]]
    if done:
        log("  twin state applied: " + ", ".join("%s %s" % (k, v) for k, v in done.items()))
    return done


def _event_group(f, state, mode, config, applied):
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
    fld(opt, "operation_mode", {"tem": "TEM imaging", "diffraction": "selected-area diffraction",
                                "stem": "STEM"}[mode])
    if state.get("magnification"):
        fld(opt, "magnification", float(state["magnification"]))
    fld(opt, "defocus", float(fs.get("defocus_nm", 0.0)), "nm")
    src = ins.create_group("ebeam_column")
    src.attrs["NX_class"] = "NXebeam_column"
    es = src.create_group("electron_source")
    es.attrs["NX_class"] = "NXsource"
    fld(es, "voltage", float(S.get("ht") or 0), "kV")
    for key, name, sizes in (("c2", "c2_aperture", C2_UM), ("obj", "objective_aperture", OBJ_UM),
                             ("sa", "sa_aperture", SA_UM)):
        a = S.get(key) or {}
        g = src.create_group(name)
        g.attrs["NX_class"] = "NXaperture"
        fld(g, "description", "inserted" if a.get("in") else "retracted")
        if a.get("in"):
            fld(g, "size", float(sizes[int(a.get("size", 0))]), "um")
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
    TwinSim, MB, _ = _import_emtwin()
    cfg = _settings()
    mode = mode or mode_of(state["S"])
    size = int(size or cfg.get("camera_size", 512))
    out_dir = Path(out_dir or cfg.get("output_dir") or (Path.home() / "tem_twin_data" / "fullsim"))
    out_dir.mkdir(parents=True, exist_ok=True)
    config = config_file(mode, cfg)
    t0 = time.time()
    tree = configure_tree(MB.load_tree(str(config)), state, mode, size)
    tw = TwinSim(tree, verbose=False)
    tw.scope.source_file = str(config)
    tw.setup()
    if mode == "tem" and state.get("field_nm"):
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
    applied = apply_aberrations(tw, state, mode, log)
    tw.trace()
    tw.waves(n_energy=int(n_energy or cfg.get("coherence_modes", 5)),
             extent=float(extent_nm or cfg.get("specimen_extent_nm", 8.0)) * 1e-9)
    out = out_dir / ("twin_%s_%s.nxs" % (mode, time.strftime("%Y%m%d_%H%M%S")))
    tw.save(str(out))
    import h5py
    with h5py.File(out, "a") as f:
        ev = _event_group(f, state, mode, config, applied)
    w = tw.results["waves"]
    img = np.asarray(w["image"], float)
    det = tw.scope.detector("bm_ceta")
    log("  full simulation (%s): %.0f s, %s" % (mode, time.time() - t0, out))
    return dict(file=str(out), image=img, pixel_size_m=float(det.pixel_size[0]), mode=mode, roi=w.get("roi"),
                seconds=time.time() - t0, config=str(config), event=ev, applied=applied)


def twin_state_from_server(t):
    """The state dictionary from inside the AutoScript server (handlers: t = TwinMicroscope)."""
    S = t.S()
    m = t.link.call("metrics")
    mags = None
    try:
        from .handlers import MAGS
        mags = MAGS[S["mag"]][0] if S.get("mode") == "img" else None
    except Exception:
        pass
    field = None
    try:
        from .handlers import MAGS
        field = 2 * MAGS[S["mag"]][3] if S.get("mode") == "img" else None   # nm, full field of the twin's frame
    except Exception:
        pass
    return {"S": S, "fullsim": m.get("fullsim", {}), "metrics": m, "magnification": mags, "field_nm": field,
            "lm": bool(m.get("fullsim", {}).get("lm"))}
