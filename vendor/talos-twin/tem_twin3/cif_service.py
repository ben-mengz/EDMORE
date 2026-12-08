"""
CIF specimens and atomistic image simulation, shared by the twin page (WebSocket events from the Specimen tab),
AutoScript (configuration keys twin.cif / twin.simulate) and the workbench.

    load(link, {"text": cif, "name": "SrTiO3.cif", "form": "film", "zone": [0, 0, 1], "thickness_nm": 30, ...})
    simulate(link, {"mode": "auto" | "hrtem" | "stem", "engine": "builtin" | "abtem", "thickness_nm": 10, ...})

The loaded structure is kept here (one per server), so a simulation always uses the crystal the twin shows.
"""

import base64
import logging
import math
import threading

import numpy as np

from . import atomistic as at
from . import crystal as cr

log = logging.getLogger("tem_twin.cif")
_state = {"structure": None, "zone": None, "text": None, "name": None, "form": None, "cell": None}
_lock = threading.Lock()


def _zone(v):
    """[u v w] from a list or a string such as "110", "1 1 0", "1,-1,0" or "[1-10]"."""
    import re
    if isinstance(v, str):
        t = v.strip().strip("[]<>()")
        v = re.split(r"[\s,]+", t) if re.search(r"[\s,]", t) else re.findall(r"-?\d", t)
    z = [int(round(float(x))) for x in v]
    if len(z) != 3 or z == [0, 0, 0]:
        raise ValueError("zone axis must be three integers [u v w], not all zero")
    return z


def load(link, a):
    """Read a CIF, build the twin sample (single-crystal film or nanoparticles) and load it into the twin page."""
    text = a.get("text")
    if not text and a.get("path"):
        text = open(a["path"], encoding="utf-8", errors="replace").read()
    if not text:
        raise ValueError("no CIF text given")
    st = cr.Structure.from_cif(text, name=a.get("name"))
    form = a.get("form", "film")
    if form == "particles":
        zone = _zone(a["zone"]) if a.get("zone") else None
        spec = cr.particle_spec(st, float(a.get("d_min_nm", 6)), float(a.get("d_max_nm", 19)), float(a.get("coverage", 0.5)),
                                float(a.get("film_nm", 20)), zone=zone)
        zone = zone or cr._strong_zone(st)
    else:
        zone = _zone(a.get("zone", [0, 0, 1]))
        spec = cr.film_spec(st, zone, float(a.get("thickness_nm", 30)), float(a.get("wedge_nm_per_um", 20)),
                            float(a.get("rotation_deg", 0)), float(a.get("misorientation_mrad", 0)))
    if link is not None:
        link.call("sample", spec=spec)
    with _lock:
        _state.update(structure=st, zone=zone, text=text, name=a.get("name") or st.name, form=form, cell=None)
    refl = st.zone_reflections(zone, n_max=12)
    out = {"ok": True, "summary": st.summary(), "zone": zone, "form": form, "sample": spec["name"],
           "reflections": cr.reflection_table(refl), "rings": st.powder_rings()}
    log.info("CIF %s loaded: %s, zone %s (%s)", out["summary"]["name"], out["summary"]["formula"], zone, form)
    return out


def current():
    with _lock:
        st = _state["structure"]
        if st is None:
            return None
        return {"name": _state["name"], "zone": _state["zone"], "form": _state["form"], "summary": st.summary()}


def _cell():
    with _lock:
        st, zone = _state["structure"], _state["zone"]
        if st is None:
            raise ValueError("load a CIF crystal first (Specimen tab, or twin.cif)")
        if _state["cell"] is None or _state["cell"].zone != zone:
            _state["cell"] = at.SliceCell(st, zone)
        return _state["cell"]


def _b64(a):
    return base64.b64encode(np.ascontiguousarray(a, dtype=np.float32).tobytes()).decode()


def simulate(link, a, progress=None):
    """Atomistic HRTEM or STEM image of the loaded crystal with the twin's current optics."""
    cell = _cell()
    o = link.call("optics") if link is not None else a["optics"]
    mode = a.get("mode", "auto")
    if mode == "auto":
        mode = "stem" if o.get("stem", {}).get("on") else "hrtem"
    th = float(a.get("thickness_nm") or min(o.get("thickness_nm", 10.0), 30.0))
    engine = a.get("engine", "builtin")
    n_out = int(a.get("n_out", 256 if mode == "stem" else 512))
    info = {"structure": _state["name"], "zone": cell.zone, "cell": cell.describe(), "engine": engine}
    if engine == "abtem":
        if not at.abtem_available():
            raise ValueError("abTEM is not installed on the server (pip install abtem)")
        res = _abtem(cell, o, mode, th, n_out, a, progress)
    elif mode == "hrtem":
        res = at.hrtem(cell, o, th, n_out=n_out, field_nm=a.get("field_nm"), dose_e_A2=float(a.get("dose_e_A2", 0) or 0),
                       progress=progress)
        res["images"] = {"HRTEM": res.pop("image")}
    else:
        res = at.stem_images(cell, o, th, n_out=n_out, field_nm=a.get("field_nm"), progress=progress)
    imgs = res.pop("images")
    info.update({k: v for k, v in res.items()})
    info.update(mode=mode, optics={k: o.get(k) for k in ("ht_kv", "df_nm", "A1_nm", "tau_mrad", "illum_rad", "delta_nm", "obj_in")},
                probe=o.get("stem") if mode == "stem" else None)
    n = next(iter(imgs.values())).shape[0]
    return {"ok": True, "mode": mode, "n": n, "px_nm": res["px_nm"], "images": {k: _b64(v) for k, v in imgs.items()}, "info": info}


def _steps(progress, f0):
    """abTEM computes with dask: each dask task reports progress, so a Stop (progress raises) ends the computation at
    the next task instead of after the whole run."""
    import contextlib
    if progress is None:
        return contextlib.nullcontext()
    from dask.callbacks import Callback

    def pretask(key, dsk, state):
        n = len(state["ready"]) + len(state["running"]) + len(state["finished"]) + len(state["waiting"]) or 1
        progress(f0 + (0.95 - f0) * min(1.0, len(state["finished"]) / n))
    return Callback(pretask=pretask)


def _abtem(cell, o, mode, th, n_out, a, progress):
    """abTEM engine (frozen phonons): same structure and the twin's optics (defocus, Cs, two-fold astigmatism, focal and
    angular spread, objective aperture for HRTEM; convergence, probe defocus, condenser astigmatism and the inserted
    detectors for STEM). Beam tilt / coma are not passed on."""
    import abtem
    base, th0 = at.to_ase(cell)
    Lx, Ly = float(base.cell[0, 0]), float(base.cell[1, 1])
    reps = (max(1, int(math.ceil(30 / Lx))), max(1, int(math.ceil(30 / Ly))))
    nper = max(1, int(round(th * 10 / cell.L)))
    atoms = base * (reps[0], reps[1], nper)
    kv = o.get("ht_kv", 200)
    fph = int(a.get("phonons", 8))
    frozen = abtem.FrozenPhonons(atoms, num_configs=fph, sigmas=0.08, seed=1) if fph > 1 else atoms
    orient = o.get("orient_rad", 0.0)
    if mode == "hrtem":
        pot = abtem.Potential(frozen, sampling=0.05, slice_thickness=2.0)
        if progress:
            progress(0.1, "abTEM multislice")
        exit_wave = abtem.PlaneWave(energy=kv * 1e3).multislice(pot)
        coefs = {"C10": o["df_nm"] * 10, "C30": o["Cs_nm"] * 10, "C12": o["A1_nm"] * 10, "phi12": o["phiA1"] - orient - th0}
        if o.get("C5_nm"):
            coefs["C50"] = o["C5_nm"] * 10
        ctf = abtem.CTF(semiangle_cutoff=(o["obj_r_mrad"] if o.get("obj_in") else 1e3), focal_spread=o["delta_nm"] * 10,
                        angular_spread=o["illum_rad"] * 1e3, aberration_coefficients=coefs, energy=kv * 1e3)
        with _steps(progress, 0.1):
            img = exit_wave.apply_ctf(ctf).intensity().compute()
        arr = np.asarray(img.array)
        while arr.ndim > 2:
            arr = arr.mean(axis=0)
        field = a.get("field_nm") or min(o.get("field_nm", 8), 12)
        out = _resample(arr, (Lx * reps[0], Ly * reps[1]), n_out, field, -(orient) + 0.0 - th0)
        return {"images": {"HRTEM": out}, "px_nm": field / n_out, "thickness_nm": nper * cell.L / 10, "phonons": fph}
    sp = o["stem"]
    dets = [d for d in sp["dets"] if d.get("in")]
    if not dets:
        raise ValueError("no scanning detector inserted")
    pot = abtem.Potential(frozen, sampling=0.06, slice_thickness=2.0)
    pcs, pc5 = o.get("probe_Cs_nm", o["Cs_nm"]), o.get("probe_C5_nm", o.get("C5_nm", 0.0))   # probe corrector
    coefs = {"C10": sp["df_nm"] * 10, "C30": pcs * 10, "C12": sp.get("A1_nm", 0.0) * 10, "phi12": sp.get("phiA", 0.0) - orient - th0}
    if pc5:
        coefs["C50"] = pc5 * 10
    probe = abtem.Probe(energy=kv * 1e3, semiangle_cutoff=sp["alpha_mrad"], aberrations=coefs)
    detectors = [abtem.AnnularDetector(inner=d["inner_mrad"], outer=min(d["outer_mrad"], 300)) for d in dets]
    nyq = (12.2643 / math.sqrt(kv * 1e3 * (1 + 0.97848e-6 * kv * 1e3))) / (4 * sp["alpha_mrad"] * 1e-3)
    x0, y0 = Lx * (reps[0] // 2), Ly * (reps[1] // 2)
    scan = abtem.GridScan(start=(x0, y0), end=(x0 + Lx, y0 + Ly), sampling=min(nyq, 0.4))
    if progress:
        progress(0.1, "abTEM scan")
    with _steps(progress, 0.1):
        meas = probe.scan(pot, scan=scan, detectors=detectors).compute()
    meas = meas if isinstance(meas, (list, tuple)) else [meas]
    field = a.get("field_nm") or min(sp.get("fov_nm", 4.0), 8.0)
    imgs = {}
    srot = sp.get("rot_deg", 0.0) * math.pi / 180
    for d, m in zip(dets, meas):
        arr = np.asarray(m.array)
        while arr.ndim > 2:
            arr = arr.mean(axis=0)
        imgs[d["name"]] = _resample(arr, (Lx, Ly), n_out, field, -(orient - srot) - th0, interp="fourier")
    return {"images": imgs, "px_nm": field / n_out, "thickness_nm": nper * cell.L / 10, "phonons": fph}


def _resample(arr, L, n_out, field_nm, ang, interp="linear"):
    """Periodic image over a rectangle L = (Lx, Ly) Å (array axes x, y) -> n_out² screen pixels over field_nm; ang
    rotates screen coordinates into the array frame."""
    xs = (np.arange(n_out) - n_out / 2 + 0.5) * field_nm * 10 / n_out
    X, Y = np.meshgrid(xs, -xs)
    c, s = math.cos(ang), math.sin(ang)
    Xa, Ya = X * c - Y * s, X * s + Y * c
    fx, fy = (Xa / L[0]) % 1.0, (Ya / L[1]) % 1.0
    if interp == "fourier":                                  # band-limited scan: Fourier interpolation
        C = np.fft.fft2(arr) / arr.size
        hx = np.fft.fftfreq(arr.shape[0], 1 / arr.shape[0])
        hy = np.fft.fftfreq(arr.shape[1], 1 / arr.shape[1])
        out = np.zeros_like(fx)
        for i, h in enumerate(hx):
            for j, k in enumerate(hy):
                if abs(C[i, j]) > 1e-9 * abs(C[0, 0]):
                    out += np.real(C[i, j] * np.exp(2j * np.pi * (h * fx + k * fy)))
        return out.astype(np.float32)
    from scipy.ndimage import map_coordinates
    return map_coordinates(arr, [fx * arr.shape[0], fy * arr.shape[1]], order=1, mode="grid-wrap").astype(np.float32)
