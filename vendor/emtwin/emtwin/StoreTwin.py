"""
StoreTwin - store a digital-twin run as a NeXus (HDF5) file following NXem
=============================================================================

Layout (NXem application definition, definitions v2026.01; extensions marked *)::

    / (NXroot: file_name, file_time, creator, NeXus_version, HDF5_Version, default)
    /entry1 (NXentry, definition = NXem)
        start_time, end_time, title, experiment_description
        column_reference_frame (NXcoordinate_system)
        measurement/instrument (NXem_instrument)       <- the microscope configuration exactly as read by
            ...                                          MicroscopeBuilder (solved excitations written back),
                                                         so the file is itself a valid configuration file
        sample (NXsample)                               <- + *atom_positions / *atom_species of the model
        simulation (NXem_simulation)
            program1..n (NXprogram: emtwin, numba, abTEM, ASE, TEMGYM Advanced)
            config (NXparameters)                       <- integrator, tolerances, grids, coherence modes
            results (NXprocess)
                design (NXparameters)                   <- solved element strengths
                first_order (NXparameters)              <- magnification, camera length, Cs, Cc, ...
                <name>_aberrations (NXprocess)          <- NXaberration groups c_n_m (Krivanek) with
                                                           magnitude / angle (+ Haider names as alias)
                rays (NXdata)                           <- ray states at the recorded planes
                diagram (NXdata)                        <- rendered diagram (RGB image + PNG bytes)
                wave_<name> (NXdata)                    <- complex waves (incident, exit, image, ...)
                detector_<name> (NXdata)                <- detector intensities
                energy_distribution (NXdata)
                wigner (NXdata)
        citeID (NXcite)

``load_twin`` reads the file back (configuration via MicroscopeBuilder,
results as nested dicts / arrays).
"""
from __future__ import annotations

import datetime as _dt
import io
import os
from typing import Dict, List, Optional

import numpy as np

from . import aberrations as ab
from .MicroscopeBuilder import Microscope, _h5_write, _h5_read, load_tree, build
from . import __version__

NEXUS_VERSION = "v2026.01"


def _q(v, u):
    return {"value": v, "@units": u}


def _now():
    return _dt.datetime.now(_dt.timezone.utc).astimezone().isoformat(timespec="seconds")


def nxdata_wave(wave, label: Optional[str] = None) -> Dict:
    """NXdata group for a CoherentWave (complex signal, axes x, y in m)."""
    x, y = wave.coords()
    return {"@NX_class": "NXdata", "@signal": "wave", "@axes": ["x", "y"], "@x_indices": 0, "@y_indices": 1,
            "title": label or wave.label,
            "wave": {"value": np.asarray(wave.array, np.complex128), "@long_name": "complex wave function psi(x, y)",
                     "@units": "NX_UNITLESS"},
            "intensity": {"value": np.abs(wave.array) ** 2, "@units": "NX_UNITLESS"},
            "x": _q(x, "m"), "y": _q(y, "m"), "energy": _q(float(wave.energy), "eV"),
            "wavelength": _q(float(wave.wavelength), "m"), "z": _q(float(wave.z), "m"),
            "representation": str(wave.meta.get("representation", ""))}


def nxdata_image(img: np.ndarray, title: str, pixel_size=None, units="counts", npix=None, roi=None,
                 log_signal: bool = True) -> Dict:
    """NXdata for a detector image.  With ``pixel_size`` (and the detector size ``npix``
    and region of interest ``roi`` = (i0, i1, j0, j1)) the axes x, y are the pixel-centre
    positions on the detector in mm (detector centre = 0), otherwise pixel indices.
    ``log_signal`` adds log10(intensity) as auxiliary signal (useful default for
    diffraction patterns with a strong direct beam)."""
    img = np.asarray(img, float)
    nx, ny = img.shape[:2]
    i0, j0 = (roi[0], roi[2]) if roi is not None else (0, 0)
    d = {"@NX_class": "NXdata", "@signal": "intensity", "@axes": ["x", "y"], "@x_indices": 0, "@y_indices": 1,
         "title": title, "intensity": {"value": img, "@units": units, "@long_name": f"intensity [{units}]",
                                       "@interpretation": "image"},
         "i": np.arange(i0, i0 + nx), "j": np.arange(j0, j0 + ny)}
    if pixel_size is not None:
        px = np.ravel(pixel_size)
        Nx, Ny = npix if npix is not None else (nx, ny)
        d["x"] = {"value": (np.arange(i0, i0 + nx) - (Nx - 1) / 2) * px[0] * 1e3, "@units": "mm",
                  "@long_name": "x on the detector [mm]"}
        d["y"] = {"value": (np.arange(j0, j0 + ny) - (Ny - 1) / 2) * px[-1] * 1e3, "@units": "mm",
                  "@long_name": "y on the detector [mm]"}
        d["pixel_size"] = _q(list(px), "m")
    else:
        d["@axes"] = ["i", "j"]
        d.pop("@x_indices"), d.pop("@y_indices")
        d["@i_indices"], d["@j_indices"] = 0, 1
    if log_signal:
        pos = img[np.isfinite(img) & (img > 0)]
        floor = float(pos.min()) if pos.size else 1e-30
        d["intensity_log10"] = {"value": np.log10(np.where(np.isfinite(img) & (img > 0), img, floor)),
                                "@long_name": "log10(intensity)", "@interpretation": "image"}
        d["@auxiliary_signals"] = ["intensity_log10"]
    return d


def aberration_group(coef: Dict[str, float], title: str, extra: Optional[Dict] = None) -> Dict:
    """NXprocess with one NXaberration per Krivanek coefficient (magnitude, angle);
    the Haider/Rose name is stored as alias (cf. NXcorrector_cs tableau)."""
    g = {"@NX_class": "NXprocess", "description": title}
    haider = {}
    for (n, m), (h, s) in ab.HAIDER.items():
        haider[(n, m)] = h
    for (n, m) in ab.TERMS:
        a = coef.get(f"C{n}{m}_a")
        if a is None:
            continue
        b = coef.get(f"C{n}{m}_b", 0.0)
        mag = float(np.hypot(a, b)) if m > 0 else float(a)
        ang = float(np.arctan2(b, a) / m) if m > 0 else 0.0
        g[f"c_{n}_{m}"] = {"@NX_class": "NXaberration", "magnitude": _q(mag, "m"), "angle": _q(ang, "rad"),
                           "name": f"C{n},{m}", "alias": haider.get((n, m), "")}
    if extra:
        g.update(extra)
    return g


def figure_to_nxdata(fig, title="diagram", dpi=120) -> Dict:
    """Rasterise a matplotlib figure into an NXdata group (RGB array + PNG bytes)."""
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=dpi)
    png = buf.getvalue()
    import matplotlib.image as mpimg
    buf.seek(0)
    rgb = (mpimg.imread(buf)[..., :3] * 255).astype(np.uint8)
    return {"@NX_class": "NXdata", "@signal": "image", "@axes": ["row", "column", "."], "title": title,
            "image": {"value": rgb, "@interpretation": "rgb-image"},
            "png": {"value": np.frombuffer(png, np.uint8), "@mime_type": "image/png"},
            "row": np.arange(rgb.shape[0]), "column": np.arange(rgb.shape[1])}


def rays_group(trace, title="ray states at recorded planes", max_rays: int = 5000) -> Dict:
    n = min(trace.states.shape[1], max_rays)
    return {"@NX_class": "NXdata", "@signal": "states", "@axes": ["z", ".", "."], "title": title,
            "states": {"value": trace.states[:, :n], "@long_name": "x, y [m], x', y' [rad] (kinetic slopes)"},
            "alive": trace.alive[:, :n].astype(np.int8), "z": _q(trace.z, "m"),
            "plane_labels": [str(l) or "-" for l in trace.labels],
            "dE": _q(trace.rays.dE[:n], "eV"), "launch_u": trace.rays.u[:n],
            "pure_state": bool(trace.rays.pure)}


class TwinStore:
    """Collects everything of one twin run and writes it as NeXus/HDF5."""

    def __init__(self, scope: Microscope, title: Optional[str] = None):
        self.scope = scope
        self.start = _now()
        self.title = title
        self.results: Dict = {"@NX_class": "NXprocess", "description": "results of the emtwin digital-twin run"}
        self.config: Dict = {"@NX_class": "NXparameters"}
        self.sample_extra: Dict = {}
        self.default: Optional[str] = None

    def set_default(self, name: str):
        """Make results/<name> (an NXdata group) the default plot of the file: the
        @default attributes form the chain / -> entry -> simulation -> results -> name."""
        self.default = name

    # ---------------------------------------------------------------------------- adders
    def add_config(self, **kw):
        for k, v in kw.items():
            self.config[k] = v

    def add_design(self, rs):
        g = {"@NX_class": "NXparameters", "description": "element strengths (solved excitation conditions)"}
        units = {"peak_field": "T", "voltage": "V", "pole_field": "T", "magnetic_field": "T", "focal_length": "m"}
        for e in self.scope.elements:
            k = e.strength_key
            if k and e.strength is not None:
                g[e.name] = {"value": float(e.strength), "@units": units.get(k, ""), "@parameter": k,
                             "@mode": e.excitation.get("mode", "fixed")}
        self.results["design"] = g

    def add_parameters(self, name: str, values: Dict, description: str = ""):
        g = {"@NX_class": "NXparameters", "description": description}
        for k, v in values.items():
            if isinstance(v, tuple) and len(v) == 2 and isinstance(v[1], str):
                g[k] = _q(v[0], v[1])
            elif isinstance(v, (int, float, str, bool, list, np.ndarray, np.floating, np.integer)):
                g[k] = v
        self.results[name] = g

    def add_aberrations(self, name: str, coef: Dict, description: str, extra: Optional[Dict] = None):
        self.results[f"{name}_aberrations"] = aberration_group(coef, description, extra)

    def add_rays(self, name: str, trace, title: str = ""):
        self.results[f"rays_{name}"] = rays_group(trace, title or f"rays: {name}")

    def add_diagram(self, fig, name: str = "diagram", title: str = "electron-optical diagram"):
        self.results[name] = figure_to_nxdata(fig, title)

    def add_wave(self, name: str, wave, title: str = ""):
        self.results[f"wave_{name}"] = nxdata_wave(wave, title)

    def add_image(self, name: str, img, title: str, pixel_size=None, units="electrons", npix=None, roi=None,
                  log_signal: bool = True):
        self.results[f"detector_{name}"] = nxdata_image(img, title, pixel_size, units, npix, roi, log_signal)

    def add_array(self, name: str, arrays: Dict, title: str, signal: str):
        g = {"@NX_class": "NXdata", "@signal": signal, "title": title}
        for k, v in arrays.items():
            g[k] = v
        self.results[name] = g

    def add_specimen(self, specimen):
        at = specimen.atoms
        self.sample_extra = {
            "atom_positions": {"value": np.asarray(at.positions) * 1e-10, "@units": "m",
                               "@description": "atom positions of the simulated supercell (emtwin extension)"},
            "atom_species": [str(s) for s in at.get_chemical_symbols()],
            "unit_cell_abc": _q([float(at.cell[0, 0]) * 1e-10, float(at.cell[1, 1]) * 1e-10,
                                 float(at.cell[2, 2]) * 1e-10], "m"),
            "simulation_grid": {"@NX_class": "NXparameters", "gpts": list(specimen.gpts),
                                "sampling": _q(list(specimen.sampling), "m"),
                                "num_slices": int(specimen.info.get("num_slices", 0)),
                                "potential": "abTEM Potential, Lobato parametrization, infinite projection"}}

    # ---------------------------------------------------------------------------- write
    def tree(self) -> Dict:
        sc = self.scope
        sc.update_tree()
        root = {k: v for k, v in sc.tree.items()}
        entry = dict(root[sc.entry])
        entry["start_time"] = self.start
        entry["end_time"] = _now()
        if self.title:
            entry["title"] = self.title
        if self.sample_extra:
            for k, g in entry.items():
                if isinstance(g, dict) and g.get("@NX_class") == "NXsample":
                    g2 = dict(g)
                    g2.update(self.sample_extra)
                    entry[k] = g2
        import numba
        progs = {"program1": {"value": "emtwin", "@version": __version__,
                              "@url": "digital twin of electron microscopes (MicroscopeBuilder/RaySim/DisplayConfig/"
                                      "WaveSim/StoreTwin/TwinSim)"},
                 "program2": {"value": "numba", "@version": numba.__version__}}
        try:
            import abtem
            import ase
            progs["program3"] = {"value": "abTEM", "@version": abtem.__version__, "@url": "https://abtem.github.io"}
            progs["program4"] = {"value": "ASE", "@version": ase.__version__}
        except ImportError:
            pass
        progs["program5"] = {"value": "TEMGYM Advanced (field models, extended; Euler integrator replaced by "
                                      "Runge-Kutta)", "@url": "https://github.com/AMCLab/TEMGYMAdvanced"}
        sim = {"@NX_class": "NXem_simulation"}
        for k, v in progs.items():
            sim[k] = {"@NX_class": "NXprogram", "program": v}
        sim["config"] = self.config
        sim["results"] = self.results
        if self.default:
            entry["@default"] = "simulation"
            sim["@default"] = "results"
            self.results["@default"] = self.default
        entry["simulation"] = sim
        entry["cite1"] = {"@NX_class": "NXcite", "author": "D. Landers, I. Clancy, R. E. Dunin-Borkowski, D. Weber, "
                                                            "A. A. Stewart",
                          "doi": "10.1016/j.ultramic.2023.113738",
                          "description": "TEMGYM Advanced: NumPy/Numba accelerated ray tracing of electron optics"}
        entry["cite2"] = {"@NX_class": "NXcite", "author": "J. Madsen, T. Susi", "doi": "10.12688/openreseurope.13015.2",
                          "description": "abTEM: ab initio transmission electron microscopy image simulation"}
        root[sc.entry] = entry
        root["@NX_class"] = "NXroot"
        root["@default"] = sc.entry
        root["@creator"] = f"emtwin {__version__} StoreTwin"
        root["@NeXus_version"] = NEXUS_VERSION
        root["@file_time"] = _now()
        return root

    def write(self, path: str) -> str:
        import h5py
        root = self.tree()
        root["@file_name"] = os.path.basename(path)
        root["@HDF5_Version"] = h5py.version.hdf5_version
        if os.path.exists(path):
            os.remove(path)
        with h5py.File(path, "w") as f:
            _h5_write(f, root)
        return path


def store_configuration(scope: Microscope, path: str) -> str:
    """Write only the (updated) configuration as YAML / JSON / HDF5."""
    return scope.save(path)


def load_twin(path: str):
    """Read a stored twin: returns (Microscope, results dict)."""
    tree = load_tree(path)
    m = build(tree)
    m.source_file = os.path.basename(path)
    res = tree[m.entry].get("simulation", {}).get("results", {})
    return m, res


def summarize_file(path: str, max_depth: int = 4) -> str:
    """Text listing of the groups / datasets of a NeXus file."""
    import h5py
    lines = []

    def visit(name, obj):
        depth = name.count("/")
        if depth > max_depth:
            return
        ind = "  " * depth
        if isinstance(obj, h5py.Group):
            lines.append(f"{ind}{name.split('/')[-1]}/ ({obj.attrs.get('NX_class', '')})")
        else:
            u = obj.attrs.get("units", "")
            lines.append(f"{ind}{name.split('/')[-1]}  {obj.shape} {obj.dtype}" + (f" [{u}]" if u else ""))
    with h5py.File(path, "r") as f:
        f.visititems(visit)
    return "\n".join(lines)
