"""
Exit-wave library: precomputed abTEM exit waves of crystals, imaged with the twin's live objective lens.

The specimen part (multislice through the crystal) is computed once per material, zone axis and thickness, with
Prof. Koch's hrtem_calc.py (NOMAD / CIF -> oriented periodic slab -> abTEM). The twin then forms the HRTEM image of
the stored wave with its current optics at every acquisition: true defocus, two- and three-fold astigmatism, Cs,
beam tilt (coma), focal and angular spread, objective aperture (the same lens model as the twin page,
atomistic.chi_env). Computing a wave takes seconds to a minute; imaging it takes a fraction of a second.

    lib = library()                                      # stored waves
    e = compute("Si3N4.cif", zone=[0, 0, 1], thickness_nm=5)          # needs hrtem_calc.py + abTEM
    e = import_nxs("sim_focal_series.nxs")              # Koch's output: recomputed periodic, at the twin's kV
    use(e["name"])                                       # BM-Ceta images at HR magnifications now show this crystal
    r = image(o)                                         # o = twin optics (link.call("optics"))
    s = compute_series("Si3N4.cif", zone=[0, 0, 1], max_thickness_nm=20, step_nm=2)   # exit-wave specimen

Exit-wave specimen: with a wave selected, the twin page puts it into the crystalline parts of the loaded specimen
(single-crystal film, or the particles that lie on a zone axis), each point at its own projected thickness (a
thickness series: one abTEM run with exit planes) and each particle with its own in-plane rotation and shift.
Holes, carbon and particle edges stay. Diffraction spots and bright-field thickness contrast of crystal films come
from the same waves.

AutoScript (twin only): configuration.get_value('twin.exitwave') / 'twin.exitwave={"use": "<name>"}' / ...
Files: <library>/<name>.npz  (psi complex64 [x, y] or a series [thickness, x, y], meta: extent_A, kv, thicknesses_nm, ...)
"""
import glob
import json
import logging
import math
import os
import sys
import time
from pathlib import Path

import numpy as np

log = logging.getLogger("tem_twin.exitwave")
MAX_FIELD_NM = 500.0               # largest field of the stand-alone image() (whole field = crystal)
_state = {"active": None, "entry": None}
_listeners = []                    # called with the page payload whenever the selected wave changes (twin page live view)


# ------------------------------------------------------------------------------------------- locations
def library_dir():
    from . import settings
    d = (settings.get().get("exit_waves") or {}).get("library") or ""
    p = Path(d).expanduser() if d else Path.home() / "tem_twin_data" / "exitwaves"
    if d and not p.is_absolute():                    # relative: inside the twin folder (e.g. "exitwaves")
        p = Path(__file__).resolve().parent.parent / p
    p.mkdir(parents=True, exist_ok=True)
    return p


def _hrtem_calc():
    """Prof. Koch's hrtem_calc module: importable, or found via exit_waves: hrtem_calc_path in twin_settings.yaml."""
    try:
        import hrtem_calc
        return hrtem_calc
    except ImportError:
        pass
    from . import settings
    d = (settings.get().get("exit_waves") or {}).get("hrtem_calc_path") or ""
    for cand in [d]:
        if cand:
            folder = Path(cand).expanduser()
            folder = folder.parent if cand.endswith(".py") else folder
            if not folder.is_absolute():                     # relative: inside the twin folder
                folder = Path(__file__).resolve().parent.parent / folder
            folder = str(folder)
            if (Path(folder) / "hrtem_calc.py").exists():
                sys.path.insert(0, folder)
                import hrtem_calc
                return hrtem_calc
    raise RuntimeError("hrtem_calc.py (Prof. Koch, exercise1) not found: set exit_waves: hrtem_calc_path in "
                       "twin_settings.yaml to the folder that contains it")


# ------------------------------------------------------------------------------------------- library
def library():
    out = []
    for d in sorted(library_dir().glob("*/meta.json")):              # tilt datasets: one file per tilt
        try:
            meta = json.loads(d.read_text())
            done = len(list(d.parent.glob("tilt_*.npy")))
            meta.update(name=d.parent.name, file=str(d.parent), tilts_done=done)
            out.append(meta)
        except Exception as ex:
            out.append({"name": d.parent.name, "file": str(d.parent), "error": str(ex)})
    for f in sorted(library_dir().glob("*.npz")):
        try:
            with np.load(f, allow_pickle=False) as z:
                meta = json.loads(str(z["meta"]))
            meta.update(name=f.name[:-4], file=str(f))
            out.append(meta)
        except Exception as ex:
            out.append({"name": f.stem, "file": str(f), "error": str(ex)})
    return out


def _save(name, psi, sampling_A, meta):
    f = library_dir() / (name + ".npz")
    np.savez_compressed(f, psi=psi.astype(np.complex64), meta=json.dumps(meta, default=str))
    return f


def load(name):
    f = _path(name)
    d = f if (f / "meta.json").exists() else library_dir() / str(name)
    if (d / "meta.json").exists():                                    # tilt dataset: tilts are read on demand
        meta = json.loads((d / "meta.json").read_text())
        meta.update(name=d.name, file=str(d), dataset=str(d))
        return {"psi": None, **meta}
    if f.suffix.lower() != ".npz":
        f = library_dir() / (str(name) + ".npz")
    with np.load(f, allow_pickle=False) as z:
        meta = json.loads(str(z["meta"]))
        psi = z["psi"].astype(np.complex128)
    meta.update(name=f.name[:-4], file=str(f))
    return {"psi": psi, **meta}


def _path(p):
    """A path as typed or pasted: strip spaces and the quotes Windows 'Copy as path' adds."""
    return Path(str(p).strip().strip('"').strip("'").strip())


def _safe(s):
    return "".join(c if c.isalnum() or c in "-_." else "_" for c in str(s))


def compute(cif, zone=(0, 0, 1), thickness_nm=5.0, kv=200.0, fov_nm=4.0, mode="zone axis", sampling_A=0.05,
            slice_A=2.0, phonons=0, name=None, progress=None):
    """Exit wave of a CIF crystal (periodic slab covering ~fov_nm) with hrtem_calc + abTEM, stored in the library."""
    hc = _hrtem_calc()
    from ase.io import read
    t0 = time.time()
    cif = _path(cif)
    atoms = read(str(cif))
    if progress:
        progress(0.05, "building the slab")
    spec, info = hc.build_specimen(atoms, list(zone), mode, float(thickness_nm), float(fov_nm))
    if progress:
        progress(0.15, "abTEM multislice (%d atoms)" % len(spec))
    r = hc.run_abtem(spec, float(kv) * 1e3, sampling_A=sampling_A, slice_thickness_A=slice_A, n_phonons=int(phonons))
    psi = np.asarray(r["psi"])
    psi_mean = psi.mean(0) if psi.ndim == 3 else psi           # frozen phonons: mean wave (coherent part)
    Lx, Ly = float(spec.cell[0, 0]), float(spec.cell[1, 1])
    formula = atoms.get_chemical_formula(mode="hill", empirical=True)
    name = _safe(name or "%s_%s_%gnm_%gkV" % (formula, "".join(str(int(v)) for v in zone), round(info["thickness_nm"], 2), kv))
    meta = {"formula": formula, "cif": str(cif), "zone": list(zone), "mode": mode, "kv": float(kv),
            "thickness_nm": float(info["thickness_nm"]), "sampling_A": [float(v) for v in r["sampling"]],
            "extent_A": [Lx, Ly], "repetitions": list(info["repetitions"]), "n_atoms": int(len(spec)),
            "phonons": int(phonons), "slice_A": slice_A, "seconds": round(time.time() - t0, 1),
            "created": time.strftime("%Y-%m-%dT%H:%M:%S"), "source": "hrtem_calc.build_specimen + run_abtem (abTEM)",
            "periodic": True}
    _save(name, psi_mean, r["sampling"], meta)
    log.info("exit wave %s: %s, %.1f s", name, psi_mean.shape, meta["seconds"])
    meta["name"] = name
    return meta


def _fourier_resize(psi, n):
    """Periodic complex wave [x, y] -> n x n samples over the same slab (Fourier crop / pad, same band)."""
    n1, n2 = psi.shape
    W = np.fft.fftshift(np.fft.fft2(psi))
    out = np.zeros((n, n), np.complex128)
    m1, m2, d = min(n, n1), min(n, n2), n // 2
    out[d - m1 // 2:d - m1 // 2 + m1, d - m2 // 2:d - m2 // 2 + m2] = \
        W[n1 // 2 - m1 // 2:n1 // 2 - m1 // 2 + m1, n2 // 2 - m2 // 2:n2 // 2 - m2 // 2 + m2]
    return np.fft.ifft2(np.fft.ifftshift(out)) * (n * n) / (n1 * n2)


def compute_series(cif, zone=(0, 0, 1), max_thickness_nm=20.0, step_nm=2.0, kv=200.0, fov_nm=4.0, mode="zone axis",
                   sampling_A=0.05, slice_A=2.0, phonons=0, n_store=256, name=None, progress=None):
    """Thickness series for the exit-wave specimen: one abTEM multislice through the thickest slab, exit waves every
    ~step_nm (abTEM exit planes), each stored Fourier-resampled to n_store x n_store over the periodic slab."""
    hc = _hrtem_calc()
    import abtem
    from ase.io import read
    t0 = time.time()
    cif = _path(cif)
    atoms = read(str(cif))
    spec, info = hc.build_specimen(atoms, list(zone), mode, float(max_thickness_nm), float(fov_nm))
    if progress:
        progress(0.1, "abTEM multislice through %.1f nm (%d atoms)" % (info["thickness_nm"], len(spec)))
    every = max(1, int(round(float(step_nm) * 10 / float(slice_A))))
    pot_atoms = abtem.FrozenPhonons(spec, num_configs=int(phonons), sigmas=0.08, seed=1) if phonons else spec
    pot = abtem.Potential(pot_atoms, sampling=sampling_A, slice_thickness=slice_A, parametrization="lobato",
                          projection="infinite", exit_planes=every)
    w = abtem.PlaneWave(energy=float(kv) * 1e3, normalize=False).multislice(pot).compute()
    a = np.asarray(w.array)
    if phonons:
        a = a.mean(0)                                                 # coherent (mean) wave per thickness
    z_A = [float(v) for v in w.axes_metadata[-3].values]
    stack = np.stack([_fourier_resize(a[i], n_store) for i in range(a.shape[0])])
    Lx, Ly = float(spec.cell[0, 0]), float(spec.cell[1, 1])
    formula = atoms.get_chemical_formula(mode="hill", empirical=True)
    name = _safe(name or "%s_%s_0-%gnm_%gkV" % (formula, "".join(str(int(v)) for v in zone), round(info["thickness_nm"]), kv))
    meta = {"formula": formula, "cif": str(cif), "zone": list(zone), "mode": mode, "kv": float(kv), "series": True,
            "thickness_nm": float(info["thickness_nm"]), "thicknesses_nm": [round(z / 10, 4) for z in z_A],
            "sampling_A": [Lx / n_store, Ly / n_store], "extent_A": [Lx, Ly], "repetitions": list(info["repetitions"]),
            "n_atoms": int(len(spec)), "phonons": int(phonons), "slice_A": slice_A, "seconds": round(time.time() - t0, 1),
            "created": time.strftime("%Y-%m-%dT%H:%M:%S"), "periodic": True,
            "source": "hrtem_calc.build_specimen + abTEM multislice with exit planes"}
    _save(name, stack, meta["sampling_A"], meta)
    log.info("exit-wave series %s: %d thicknesses to %.1f nm, %.1f s", name, len(z_A), info["thickness_nm"], meta["seconds"])
    meta["name"] = name
    return meta


def compute_tilt_series(cif, zone=(0, 0, 1), max_thickness_nm=20.0, step_nm=2.0, tilt_max_deg=2.0, tilt_step_deg=0.5,
                        kv=200.0, fov_nm=4.0, mode="zone axis", sampling_A=0.05, slice_A=2.0, n_store=128, name=None,
                        progress=None, stopped=None):
    """Thickness series on a grid of beam tilts around the zone axis (crystal frame, |tilt| <= tilt_max_deg): the
    twin picks the nearest tilt for the film and for every particle, so stage tilt (and beam tilt) change the
    dynamical scattering. One abTEM potential, one multislice run per tilt."""
    hc = _hrtem_calc()
    import abtem
    from ase.io import read
    t0 = time.time()
    cif = _path(cif)
    atoms = read(str(cif))
    spec, info = hc.build_specimen(atoms, list(zone), mode, float(max_thickness_nm), float(fov_nm))
    every = max(1, int(round(float(step_nm) * 10 / float(slice_A))))
    if progress:
        progress(0.02, "abTEM potential: %d atoms, %.1f nm" % (len(spec), info["thickness_nm"]))
    pot = abtem.Potential(spec, sampling=sampling_A, slice_thickness=slice_A, parametrization="lobato",
                          projection="infinite", exit_planes=every).build().compute()
    st, mx = math.radians(float(tilt_step_deg)) * 1e3, math.radians(float(tilt_max_deg)) * 1e3      # mrad
    m = int(math.floor(mx / st + 1e-9))
    tilts = sorted([(i * st, j * st) for i in range(-m, m + 1) for j in range(-m, m + 1) if math.hypot(i, j) * st <= mx + 1e-9],
                   key=lambda v: (round(math.hypot(*v), 6), v))                    # zone axis first
    stack, z_A = [], None
    for k, (tx, ty) in enumerate(tilts):
        if stopped and stopped():
            raise RuntimeError("stopped")
        w = abtem.PlaneWave(energy=float(kv) * 1e3, normalize=False, tilt=(tx, ty)).multislice(pot).compute()
        a = np.asarray(w.array)
        z_A = z_A or [float(v) for v in w.axes_metadata[-3].values]
        stack.append(np.stack([_fourier_resize(a[i], n_store) for i in range(a.shape[0])]).astype(np.complex64))
        if progress:
            el = time.time() - t0
            progress(0.05 + 0.93 * (k + 1) / len(tilts), "tilt %d of %d (%.1f, %.1f mrad) · %.0f s, about %.0f s left" % (
                k + 1, len(tilts), tx, ty, el, el / (k + 1) * (len(tilts) - k - 1)))
    stack = np.stack(stack)                                                   # [tilt, thickness, x, y]
    Lx, Ly = float(spec.cell[0, 0]), float(spec.cell[1, 1])
    formula = atoms.get_chemical_formula(mode="hill", empirical=True)
    name = _safe(name or "%s_%s_0-%gnm_tilt%gdeg_%gkV" % (formula, "".join(str(int(v)) for v in zone),
                                                         round(info["thickness_nm"]), tilt_max_deg, kv))
    meta = {"formula": formula, "cif": str(cif), "zone": list(zone), "mode": mode, "kv": float(kv), "series": True,
            "thickness_nm": float(info["thickness_nm"]), "thicknesses_nm": [round(z / 10, 4) for z in z_A],
            "tilts_mrad": [[round(a, 4), round(b, 4)] for a, b in tilts], "tilt_max_deg": float(tilt_max_deg),
            "tilt_step_deg": float(tilt_step_deg), "sampling_A": [Lx / n_store, Ly / n_store], "extent_A": [Lx, Ly],
            "repetitions": list(info["repetitions"]), "n_atoms": int(len(spec)), "slice_A": slice_A,
            "seconds": round(time.time() - t0, 1), "created": time.strftime("%Y-%m-%dT%H:%M:%S"), "periodic": True,
            "source": "hrtem_calc.build_specimen + abTEM multislice, tilted plane waves, exit planes"}
    _save(name, stack, meta["sampling_A"], meta)
    log.info("exit-wave tilt series %s: %d tilts x %d thicknesses, %.0f s", name, len(tilts), len(z_A), meta["seconds"])
    meta["name"] = name
    return meta


def compute_tilt_dataset(cif, zone=(0, 0, 1), max_thickness_nm=20.0, step_nm=2.0, tilt_max_deg=10.0, tilt_step_deg=1.0,
                         kv=200.0, fov_nm=4.0, mode="zone axis", sampling_A=0.05, slice_A=2.0, n_store=128, name=None,
                         progress=None, stopped=None):
    """Tilt dataset for live alpha/beta tilting: a square grid of beam tilts (crystal frame, +-tilt_max_deg in
    tilt_step_deg) around the zone axis, each a thickness series, one file per tilt in <library>/<name>/. Resumable:
    tilts already on disk are skipped, so an interrupted run continues where it stopped."""
    hc = _hrtem_calc()
    import abtem
    from ase.io import read
    t0 = time.time()
    cif = _path(cif)
    atoms = read(str(cif))
    spec, info = hc.build_specimen(atoms, list(zone), mode, float(max_thickness_nm), float(fov_nm))
    formula = atoms.get_chemical_formula(mode="hill", empirical=True)
    name = _safe(name or "%s_%s_0-%gnm_tilt%gdeg_step%gdeg_%gkV" % (formula, "".join(str(int(v)) for v in zone),
                                                                  round(info["thickness_nm"]), tilt_max_deg, tilt_step_deg, kv))
    d = library_dir() / name
    d.mkdir(parents=True, exist_ok=True)
    st = math.radians(float(tilt_step_deg)) * 1e3
    m = int(round(float(tilt_max_deg) / float(tilt_step_deg)))
    tilts = sorted([(i * st, j * st) for i in range(-m, m + 1) for j in range(-m, m + 1)],
                   key=lambda v: (round(math.hypot(*v), 6), v))                   # zone axis first
    Lx, Ly = float(spec.cell[0, 0]), float(spec.cell[1, 1])
    meta_f = d / "meta.json"
    meta = json.loads(meta_f.read_text()) if meta_f.exists() else {}
    meta.update({"formula": formula, "cif": str(cif), "zone": list(zone), "mode": mode, "kv": float(kv), "series": True,
                 "thickness_nm": float(info["thickness_nm"]), "tilts_mrad": [[round(a, 4), round(b, 4)] for a, b in tilts],
                 "tilt_grid": {"step_mrad": round(st, 6), "max_index": m}, "tilt_max_deg": float(tilt_max_deg),
                 "tilt_step_deg": float(tilt_step_deg), "sampling_A": [Lx / n_store, Ly / n_store], "extent_A": [Lx, Ly],
                 "repetitions": list(info["repetitions"]), "n_atoms": int(len(spec)), "slice_A": slice_A, "periodic": True,
                 "source": "hrtem_calc.build_specimen + abTEM multislice, tilted plane waves, exit planes; one file per tilt"})
    todo = [k for k in range(len(tilts)) if not (d / ("tilt_%04d.npy" % k)).exists()]
    if progress:
        progress(0.01, "%d of %d tilts to compute; abTEM potential (%d atoms)" % (len(todo), len(tilts), len(spec)))
    every = max(1, int(round(float(step_nm) * 10 / float(slice_A))))
    pot = None
    for c, k in enumerate(todo):
        if stopped and stopped():
            raise RuntimeError("stopped (resumable: run again to continue)")
        if pot is None:
            pot = abtem.Potential(spec, sampling=sampling_A, slice_thickness=slice_A, parametrization="lobato",
                                  projection="infinite", exit_planes=every).build().compute()
        tx, ty = tilts[k]
        w = abtem.PlaneWave(energy=float(kv) * 1e3, normalize=False, tilt=(tx, ty)).multislice(pot).compute()
        a = np.asarray(w.array)
        if "thicknesses_nm" not in meta:
            meta["thicknesses_nm"] = [round(float(v) / 10, 4) for v in w.axes_metadata[-3].values]
            meta_f.write_text(json.dumps(meta))
        arr = np.stack([_fourier_resize(a[i], n_store) for i in range(a.shape[0])]).astype(np.complex64)
        tmp = d / ("tilt_%04d.tmp.npy" % k)
        np.save(tmp, arr)
        os.replace(tmp, d / ("tilt_%04d.npy" % k))                       # complete files only
        if progress:
            el = time.time() - t0
            progress((c + 1) / len(todo), "tilt %d of %d (%.1f, %.1f deg) · %.0f min, about %.0f min left" % (
                len(tilts) - len(todo) + c + 1, len(tilts), math.degrees(tx / 1e3), math.degrees(ty / 1e3), el / 60,
                el / (c + 1) * (len(todo) - c - 1) / 60))
    meta.update(complete=True, seconds=round(time.time() - t0, 1), created=meta.get("created") or time.strftime("%Y-%m-%dT%H:%M:%S"))
    meta_f.write_text(json.dumps(meta))
    meta["name"] = name
    return meta


# ------------------------------------------------------------------------------------------- background jobs
_jobs = {}


def start_job(kind, **kw):
    """Long computations (tilt series) in a thread; twin.exitwave={"job": id} reports progress."""
    import threading
    jid = "%s-%d" % (kind, int(time.time() * 1000))
    job = {"id": jid, "kind": kind, "progress": 0.0, "text": "starting", "done": False, "error": None, "result": None,
           "stop": False}
    _jobs[jid] = job

    def prog(f, text=None):
        job["progress"] = float(f)
        if text:
            job["text"] = text

    def run():
        try:
            fn = {"tilt_series": compute_tilt_series, "tilt_dataset": compute_tilt_dataset, "series": compute_series}[kind]
            job["result"] = fn(progress=prog, **({"stopped": lambda: job["stop"]} if kind != "series" else {}), **kw)
            job["text"] = "done"
        except Exception as ex:
            log.warning("exit-wave job %s: %s", jid, ex)
            job["error"] = str(ex)
        job["done"] = True
    threading.Thread(target=run, daemon=True).start()
    return {k: v for k, v in job.items() if k != "stop"}


def job(jid, stop=False):
    j = _jobs.get(jid)
    if j is None:
        raise ValueError("no such job: %s" % jid)
    if stop:
        j["stop"] = True
    return {k: v for k, v in j.items() if k != "stop"}


def _tilt(e, k):
    """Thickness series [thickness, x, y] of tilt k (any file kind; datasets read the tilt's own file)."""
    if e.get("dataset"):
        f = Path(e["dataset"]) / ("tilt_%04d.npy" % int(k))
        if not f.exists():
            raise FileNotFoundError("tilt %d of %s is not computed yet" % (k, e["name"]))
        return np.load(f)
    return _stack4(e)[int(k)]


def _stack4(e):
    """psi as [tilt, thickness, x, y] for every file kind (single wave, thickness series, tilt series)."""
    p = e["psi"]
    return p[None, None] if p.ndim == 2 else p[None] if p.ndim == 3 else p


def spots(e, g_max=12.0, rel=2e-5):
    """Diffraction spots of a wave (or series): g (1/nm, crystal frame) and |psi_g|^2 per thickness. The slab is
    periodic, so every reflection is one FFT bin."""
    psi = e["psi"] if e["psi"].ndim == 3 else e["psi"][None] if e["psi"].ndim == 2 else e["psi"][0]
    nt, n1, n2 = psi.shape
    Lx, Ly = e["extent_A"][0] / 10.0, e["extent_A"][1] / 10.0
    I = np.abs(np.fft.fft2(psi, axes=(1, 2))) ** 2 / (n1 * n2) ** 2
    gx = np.fft.fftfreq(n1, 1.0 / n1)[:, None] / Lx * np.ones((1, n2))
    gy = np.fft.fftfreq(n2, 1.0 / n2)[None, :] / Ly * np.ones((n1, 1))
    keep = (gx ** 2 + gy ** 2 <= g_max ** 2) & (I.max(0) > rel)
    order = np.argsort(-I.max(0)[keep])[:400]
    G = np.stack([gx[keep], gy[keep]], 1)[order]
    return {"g": np.round(G, 5).tolist(), "I": np.round(I[:, keep][:, order], 7).tolist()}


def import_nxs(path, kv=None, progress=None):
    """Use an hrtem_calc result (.nxs): its stored exit wave is cropped to the field of view (not periodic), so the
    wave is recomputed from the same CIF, orientation and thickness as a periodic slab, at the twin's kV."""
    import h5py
    path = _path(path)
    if path.suffix.lower() == ".npz":                    # already an exit wave: add it to the library as it is
        e = load(path)
        if path.parent.resolve() != library_dir().resolve():
            _save(e["name"], e.pop("psi"), e["sampling_A"], {k: v for k, v in e.items() if k not in ("name", "file", "psi")})
        return {k: v for k, v in load(e["name"]).items() if k != "psi"}
    if path.suffix.lower() not in (".nxs", ".h5", ".hdf5", ".nx5"):
        raise ValueError("expected an hrtem_calc result (.nxs) or an exit wave (.npz), got %s" % path.name)
    with h5py.File(path, "r") as f:
        md = json.loads(f["entry1/metadata_json"][()])
        kv_file = float(f["entry1/instrument/voltage"][()]) / 1e3
    cif = Path(md["cif"].replace("\\", "/"))
    for base in (path.parent, path.parent.parent, Path.cwd()):
        if (base / cif).exists():
            cif = base / cif
            break
    if not cif.exists():
        raise FileNotFoundError("CIF of this simulation not found (%s); keep the structures folder next to simulations"
                                % md["cif"])
    sp = md["spec_info"]
    kv = float(kv or 200.0)
    name = "%s_%s_%gnm_%gkV" % (cif.stem.split("_")[0], "".join(str(int(v)) for v in md["direction"]),
                                round(sp["thickness_nm"], 2), kv)
    meta = compute(cif, zone=md["direction"], thickness_nm=sp["thickness_nm"], kv=kv, fov_nm=md.get("fov_nm", 4.0),
                   mode=md.get("direction_mode", "zone axis"), sampling_A=float(np.mean(md.get("sampling_A", [0.05]))),
                   slice_A=md.get("slice_thickness_A", 2.0), phonons=md.get("frozen_phonons", 0), name=name,
                   progress=progress)
    meta.update(imported_from=str(path), original_kv=kv_file)
    e = load(meta["name"])
    _save(meta["name"], e.pop("psi"), meta["sampling_A"], {k: v for k, v in meta.items() if k not in ("name", "file")})
    return meta


# ------------------------------------------------------------------------------------------- active wave
def use(name):
    if name in (None, "", "off", False):
        _state.update(active=None, entry=None)
    else:
        e = load(name)
        _state.update(active=e["name"], entry=e)
    _notify()
    return status()


def on_change(fn):
    """fn(payload) whenever the selected wave changes (the twin page shows it in its live view)."""
    _listeners.append(fn)


def _notify():
    if not _listeners:
        return
    try:
        msg = page_payload()
    except Exception as ex:
        log.warning("exit wave for the page: %s", ex)
        return
    for fn in list(_listeners):
        try:
            fn(msg)
        except Exception as ex:
            log.warning("exit wave listener: %s", ex)


def page_payload(n=256):
    """The selected wave for the twin page: Fourier-resampled to n x n over one periodic slab (rows = y, columns = x),
    so the page's own live lens (hrImage) images it every frame. Plus the library list for the page's menu."""
    import base64
    waves = [{"name": w["name"], "formula": w.get("formula"), "zone": w.get("zone"), "thickness_nm": w.get("thickness_nm"),
              "kv": w.get("kv"), "series": bool(w.get("series")), "tilts": len(w.get("tilts_mrad") or [0])}
             for w in library() if "error" not in w]
    e = _state["entry"]
    if e is None:
        return {"type": "exitwave", "active": None, "waves": waves}
    meta = {k: v for k, v in e.items() if k not in ("psi", "file")}
    out = {"type": "exitwave", "active": e["name"], "waves": waves, "nt": len(e.get("thicknesses_nm") or [0]),
           "thicknesses_nm": e.get("thicknesses_nm") or [e.get("thickness_nm", 0)], "tilts_mrad": e.get("tilts_mrad") or [[0.0, 0.0]],
           "Lx_nm": e["extent_A"][0] / 10.0, "Ly_nm": e["extent_A"][1] / 10.0, "kv": float(e.get("kv", 200)), "meta": meta}
    out.update(tilt_payload(0, n, e))
    return out


def tilt_payload(k, n=256, e=None):
    """One tilt of the selected wave for the page: thickness series Fourier-resampled to n x n (rows = y) + spots."""
    import base64
    e = e or _state["entry"]
    if e is None:
        raise ValueError("no exit wave selected")
    psi = _tilt(e, k)
    n = min(n, psi.shape[-1]) if psi.shape[-1] >= 64 else n                # tilt series are stored at 128
    W = np.stack([_fourier_resize(p, n).T for p in psi])
    b64 = lambda a: base64.b64encode(np.ascontiguousarray(a, dtype=np.float32).tobytes()).decode()
    return {"k": int(k), "n": n, "re": b64(W.real), "im": b64(W.imag), "spots": spots({"psi": psi, "extent_A": e["extent_A"]})}


def status():
    e = _state["entry"]
    return {"active": _state["active"], "max_field_nm": MAX_FIELD_NM, "library": str(library_dir()),
            "entry": {k: v for k, v in e.items() if k != "psi"} if e else None}


def active():
    return _state["entry"]


# ------------------------------------------------------------------------------------------- imaging
def image(o, n_out=512, field_nm=None, entry=None, thickness_nm=None):
    """HRTEM intensity (incident = 1) of the exit wave with the twin's objective lens o (twin page optics dict); the
    whole field is crystal. For a series: the thickness nearest thickness_nm (default: the thickest)."""
    from .atomistic import chi_env
    from .cif_service import _resample
    e = entry or _state["entry"]
    if e is None:
        raise ValueError("no exit wave selected (twin.exitwave={\"use\": name})")
    psi = e["psi"] if e["psi"] is not None else _tilt(e, 0)
    if psi.ndim == 4:
        psi = psi[0]                                                    # zone axis
    if psi.ndim == 3:
        ts = np.array(e["thicknesses_nm"])
        psi = psi[int(np.argmin(abs(ts - float(thickness_nm)))) if thickness_nm else len(ts) - 1]
    sx, sy = e["sampling_A"]
    n1, n2 = psi.shape
    W = np.fft.fft2(psi)
    Kx = np.fft.fftfreq(n1, d=sx / 10.0)[:, None] * np.ones((1, n2))       # 1/nm, specimen frame
    Ky = np.fft.fftfreq(n2, d=sy / 10.0)[None, :] * np.ones((n1, 1))
    orient = float(o.get("orient_rad", 0.0))
    c, s = math.cos(orient), math.sin(orient)
    KX, KY = Kx * c - Ky * s, Kx * s + Ky * c                              # screen frame (as atomistic.hrtem)
    lam = o["lam_nm"]
    kmax = 2.0 / 3.0 * min(1.0 / (2 * sx / 10.0), 1.0 / (2 * sy / 10.0))   # anti-aliasing band limit
    keep = KX ** 2 + KY ** 2 <= kmax ** 2
    if o.get("obj_in"):
        off = np.array(o.get("obj_off_mrad", [0, 0])) - np.array(o.get("tau_mrad", [0, 0]))
        keep &= (KX * lam * 1e3 - off[0]) ** 2 + (KY * lam * 1e3 - off[1]) ** 2 <= o["obj_r_mrad"] ** 2
    x, env = chi_env(KX, KY, o)
    arr = np.abs(np.fft.ifft2(W * np.exp(-1j * x) * env * keep)) ** 2      # periodic image over the slab
    field = float(field_nm or min(o.get("field_nm", 8.0), MAX_FIELD_NM))
    out = _resample(arr, tuple(e["extent_A"]), int(n_out), field, -orient)
    warn = None
    if abs(float(e.get("kv", 200)) - float(o.get("ht_kv", 200))) > 1:
        warn = "exit wave computed at %g kV, the twin runs at %g kV" % (e["kv"], o.get("ht_kv", 200))
    return {"image": out, "px_nm": field / n_out, "field_nm": field, "name": e["name"], "warning": warn}


if __name__ == "__main__":
    # Tilt dataset from the command line (resumable; run it again after an interruption):
    #   python -m tem_twin3.exitwave dataset --cif Si3N4.cif --zone 0 0 1 --tilt-max 10 --tilt-step 1 --max-thickness 20
    import argparse
    ap = argparse.ArgumentParser(prog="python -m tem_twin3.exitwave")
    ap.add_argument("what", choices=["dataset"])
    ap.add_argument("--cif", required=True)
    ap.add_argument("--zone", type=int, nargs=3, default=[0, 0, 1])
    ap.add_argument("--tilt-max", type=float, default=10.0, help="deg, square grid +- this")
    ap.add_argument("--tilt-step", type=float, default=1.0, help="deg")
    ap.add_argument("--max-thickness", type=float, default=20.0, help="nm")
    ap.add_argument("--step", type=float, default=2.0, help="nm between stored thicknesses")
    ap.add_argument("--kv", type=float, default=200.0)
    ap.add_argument("--fov", type=float, default=4.0, help="nm slab size")
    ap.add_argument("--library", help="output folder (default: exit_waves: library in twin_settings.yaml)")
    ap.add_argument("--hrtem-calc", help="folder with hrtem_calc.py (default: exit_waves: hrtem_calc_path)")
    a = ap.parse_args()
    from . import settings
    ew = settings.get().setdefault("exit_waves", {})
    if a.library:
        ew["library"] = a.library
    if a.hrtem_calc:
        ew["hrtem_calc_path"] = a.hrtem_calc
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    r = compute_tilt_dataset(a.cif, zone=a.zone, max_thickness_nm=a.max_thickness, step_nm=a.step, tilt_max_deg=a.tilt_max,
                             tilt_step_deg=a.tilt_step, kv=a.kv, fov_nm=a.fov,
                             progress=lambda f, t: print("%5.1f %%  %s" % (100 * f, t), flush=True))
    print("done:", r["name"], "in", library_dir())
