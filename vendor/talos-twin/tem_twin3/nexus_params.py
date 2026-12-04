"""
Instrument parameters from a NeXus NXem file (YAML, JSON or HDF5 tree as in nexus/talos_f200x_*.yaml).

The instrument profile (instruments/<name>.yaml) names the NeXus files of its column:

    nexus:
      tem_imaging: nexus/talos_f200x_tem.yaml
      tem_diffraction: nexus/talos_f200x_diffraction.yaml
      stem: nexus/talos_f200x_stem.yaml

At start the twin reads the first of them (tem_imaging first) and takes from it, where present:

    ebeam_column/electron_source        voltage (kV), optics_model/energy_spread (eV)
    ebeam_column/objective_lens         aberrations/c_3_0/magnitude (Cs; 0 or negative for a corrected column),
                                        aberrations/c_5_0/magnitude (C5), aberrations/c_c/magnitude (Cc)
    ebeam_column/probe_corrector        aberrations/c_3_0, c_5_0  (NXcorrector_cs: residual Cs / C5 of the STEM probe)
    ebeam_column/image_corrector        aberrations/c_3_0, c_5_0  (NXcorrector_cs: replaces the objective's for TEM)
    ebeam_column/c2_aperture            holes/hole_*/diameter      (sizes offered for the C2 aperture)
    ebeam_column/objective_aperture     holes/hole_*/diameter
    ebeam_column/sa_aperture            holes/hole_*/diameter
    instrument/bm_ceta                  number_of_pixels, x_pixel_size
    instrument/viewing_screen           x_pixel_size (SmartCam pixel on the screen)
    instrument/stage                    positioner_{x,y,z,alpha,beta}/soft_limit_min, soft_limit_max

Whatever the file does not have keeps the twin's built-in Talos value; every value taken is logged.

    python -m tem_twin3.nexus_params nexus/talos_f200x_tem.yaml     # prints what the twin would take
"""
import json
import logging
import math
from pathlib import Path

log = logging.getLogger("tem_twin.nexus")
ROOT = Path(__file__).resolve().parent.parent

_UNIT = {  # to SI
    "m": 1.0, "mm": 1e-3, "um": 1e-6, "µm": 1e-6, "micron": 1e-6, "nm": 1e-9, "angstrom": 1e-10, "A": 1e-10,
    "rad": 1.0, "mrad": 1e-3, "deg": math.pi / 180, "degree": math.pi / 180,
    "V": 1.0, "kV": 1e3, "MV": 1e6, "eV": 1.0, "keV": 1e3,
}


def _si(node, default_unit=None):
    """A NeXus field ({value, @units} or a plain value) in SI units, or None."""
    if node is None:
        return None
    if isinstance(node, dict):
        if "value" not in node:
            return None
        v, u = node["value"], node.get("@units", default_unit)
    else:
        v, u = node, default_unit
    f = _UNIT.get(str(u), 1.0) if u else 1.0
    if isinstance(v, (list, tuple)):
        return [float(x) * f for x in v]
    try:
        return float(v) * f
    except (TypeError, ValueError):
        return None


def _load(path):
    path = Path(path)
    if path.suffix.lower() in (".h5", ".hdf5", ".nxs", ".nx5"):
        try:                                              # emtwin's reader keeps attributes as "@..." keys
            from . import edmore_emtwin
            edmore_emtwin.load()
            from emtwin.MicroscopeBuilder import load_tree
            return load_tree(str(path))
        except Exception:
            import h5py

            def rd(g):
                out = {"@" + k: (v.decode() if isinstance(v, bytes) else v) for k, v in g.attrs.items()}
                for k, v in g.items():
                    out[k] = rd(v) if isinstance(v, h5py.Group) else {"value": v[()].tolist() if hasattr(v[()], "tolist") else v[()],
                                                                      **{"@" + a: b for a, b in v.attrs.items()}}
                return out
            with h5py.File(path, "r") as f:
                return rd(f)
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".json":
        return json.loads(text)
    import yaml
    return yaml.safe_load(text)


def _instrument(tree):
    entry = tree.get("entry1") or next((v for v in tree.values() if isinstance(v, dict) and v.get("@NX_class") == "NXentry"), {})
    meas = entry.get("measurement") or {}
    return meas.get("instrument") or entry.get("instrument") or {}


def _holes(ap):
    h = (ap or {}).get("holes") or {}
    out = []
    for k in sorted(h, key=lambda k: (h[k].get("index", 0) if isinstance(h[k], dict) else 0, k)):
        if isinstance(h[k], dict) and "diameter" in h[k]:
            d = _si(h[k]["diameter"], "um")
            if d:
                out.append(round(d * 1e6, 3))
    if not out and ap and "size" in ap:                   # a fixed aperture: one size
        d = _si(ap["size"], "um")
        out = [round(d * 1e6, 3)] if d else []
    return out


def read(path):
    """The twin parameters found in a NeXus file (missing ones are left out)."""
    path = Path(path)
    if not path.is_absolute():
        path = ROOT / path
    tree = _load(path)
    ins = _instrument(tree)
    col = ins.get("ebeam_column") or {}
    p = {"file": str(path)}
    src = col.get("electron_source") or {}
    if "voltage" in src:
        p["high_tension_kv"] = round(_si(src["voltage"], "kV") / 1e3, 3)
    es = (src.get("optics_model") or {}).get("energy_spread")
    if es is None:
        es = src.get("energy_spread")
    if es is not None:
        p["energy_spread_ev"] = _si(es, "eV")
    ab = (col.get("objective_lens") or {}).get("aberrations") or {}
    cs = (ab.get("c_3_0") or {}).get("magnitude")
    c5 = (ab.get("c_5_0") or {}).get("magnitude")
    cc = (ab.get("c_c") or {}).get("magnitude")
    if cs is not None:
        p["cs_mm"] = _si(cs, "mm") * 1e3
    if c5 is not None:
        p["c5_mm"] = _si(c5, "mm") * 1e3
    if cc is not None:
        p["cc_mm"] = _si(cc, "mm") * 1e3
    for grp, pre in (("image_corrector", ""), ("probe_corrector", "probe_")):     # aberration correctors (residuals)
        cab = (col.get(grp) or {}).get("aberrations") or {}
        for key, name in (("c_3_0", "cs_mm"), ("c_5_0", "c5_mm")):
            v = (cab.get(key) or {}).get("magnitude")
            if v is not None:
                p[pre + name] = _si(v, "mm") * 1e3
    aps = {}
    for key, name in (("c2", "c2_aperture"), ("objective", "objective_aperture"), ("sa", "sa_aperture")):
        h = _holes(col.get(name))
        if h:
            aps[key] = h
    if aps:
        p["apertures_um"] = aps
    cam = ins.get("bm_ceta")
    if cam:
        c = {}
        if "number_of_pixels" in cam:
            n = cam["number_of_pixels"]
            n = n.get("value", n) if isinstance(n, dict) else n
            c["pixels"] = int(n[0] if isinstance(n, (list, tuple)) else n)
        if "x_pixel_size" in cam:
            c["pixel_um"] = _si(cam["x_pixel_size"], "um") * 1e6
        if c:
            p["camera"] = c
    scr = ins.get("viewing_screen")
    if scr and "x_pixel_size" in scr:
        p["screen_pixel_um"] = round(_si(scr["x_pixel_size"], "um") * 1e6, 6)
    stg = ins.get("stage") or {}
    lim = {}
    for ax, key in (("x", "positioner_x"), ("y", "positioner_y"), ("z", "positioner_z"), ("a", "positioner_alpha"),
                    ("b", "positioner_beta")):
        g = stg.get(key) or {}
        lo, hi = _si(g.get("soft_limit_min")), _si(g.get("soft_limit_max"))
        if lo is not None and hi is not None:
            lim[ax] = [lo, hi]                            # m / rad
    if lim:
        p["stage_limits"] = lim
    return p


def for_profile(prof):
    """Parameters for an instrument profile: from its first NeXus file (tem_imaging first), or {}."""
    nx = (prof or {}).get("nexus") or {}
    for key in ("tem_imaging", "tem", "tem_diffraction", "stem"):
        if nx.get(key):
            break
    else:
        key = next(iter(nx), None)
    if not key:
        return {}
    try:
        return read(nx[key])
    except Exception as ex:
        log.warning("NeXus file %s not read: %s (the twin keeps its built-in values)", nx[key], ex)
        return {"error": str(ex), "file": str(nx[key])}


def apply(p):
    """Set the AutoScript-side values (apertures, camera, stage limits, Cs) from p; the page gets the rest."""
    if not p or "error" in p:
        return []
    if p.get("nexus_error"):
        log.warning("NeXus %s not read (%s): the profile's column values are used", p.get("nexus_file"), p["nexus_error"])
    from . import handlers, camera, autofunctions
    done = []
    sizes = {"c2": handlers.C2_SIZES_UM, "objective": handlers.OBJ_SIZES_UM, "sa": handlers.SA_SIZES_UM}
    for k, um in (p.get("apertures_um") or {}).items():
        sizes[k][:] = [float(u) for u in um]               # in place: APERTURES uses the same lists
        done.append("%s aperture %s um" % (k, "/".join("%g" % u for u in um)))
    c = p.get("camera") or {}
    if c.get("pixels"):
        camera.NATIVE = int(c["pixels"])
    if c.get("pixel_um"):
        camera.PIXEL_M = float(c["pixel_um"]) * 1e-6
        handlers.CAMERA_PIXEL_M = camera.PIXEL_M
    if c:
        done.append("camera %d px x %.3g um" % (camera.NATIVE, camera.PIXEL_M * 1e6))
    if p.get("screen_pixel_um"):
        handlers.FLU_PIXEL_M = float(p["screen_pixel_um"]) * 1e-6
    for ax, (lo, hi) in (p.get("stage_limits") or {}).items():
        handlers.STAGE_LIMITS[ax] = (float(lo), float(hi))
    if p.get("stage_limits"):
        f = lambda ax, v: "%g um" % (v * 1e6) if ax in "xyz" else "%g deg" % math.degrees(v)
        done.append("stage " + ", ".join("%s %s..%s" % (ax, f(ax, lo), f(ax, hi)) for ax, (lo, hi) in p["stage_limits"].items()))
    if p.get("cs_mm") is not None:                     # 0 or negative: an aberration-corrected column
        autofunctions.CS_NM = p["cs_mm"] * 1e6
        done.append("Cs %g mm" % p["cs_mm"])
    if p.get("c5_mm"):
        done.append("C5 %g mm" % p["c5_mm"])
    if p.get("probe_cs_mm") is not None or p.get("probe_c5_mm") is not None:
        done.append("STEM probe Cs %g mm, C5 %g mm" % (p.get("probe_cs_mm", p.get("cs_mm", 1.2)), p.get("probe_c5_mm", 0.0)))
    if p.get("cc_mm") is not None:
        done.append("Cc %g mm" % p["cc_mm"])
    if p.get("energy_spread_ev") is not None:
        done.append("energy spread %g eV FWHM" % p["energy_spread_ev"])
    return done


if __name__ == "__main__":
    import sys
    from pprint import pprint
    pprint(read(sys.argv[1] if len(sys.argv) > 1 else "nexus/talos_f200x_tem.yaml"))
