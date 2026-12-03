"""
Exit-wave library (twin only): precomputed abTEM exit waves of crystals (Prof. Koch's hrtem_calc.py), imaged with the
twin's live objective lens. With a wave selected, the crystalline parts of the loaded specimen (crystal film, or the
particles on a zone axis) use the abTEM wave at their own thickness: live view, camera images and diffraction.

    get_value('twin.exitwave')                                         # status and stored waves
    get_value('twin.exitwave={"compute": {"cif": "Si3N4.cif", "zone": [0,0,1], "thickness_nm": 5}}')
    get_value('twin.exitwave={"import": "simulations/sim_focal_series.nxs"}')
    get_value('twin.exitwave={"use": "<name>"}')                       # or {"use": "off"}
"""
import base64
import os

import numpy as np

from tem_twin3.workbench import function, Param


def _show(ctx, r, title):
    n = r["n"]
    a = np.frombuffer(base64.b64decode(r["data"]), dtype=np.float32).reshape(n, n)
    ctx.image(a, title, pixel_size=r["px_nm"] * 1e-9)
    if r.get("warning"):
        ctx.log("Note: " + r["warning"])


@function("Sample", "Exit-wave specimen from CIF (abTEM)", twin_only=True,
          cif=Param("", help="CIF file on this computer (NOMAD, COD, ...); quotes from Copy as path are fine"),
          form=Param("Nanoparticles", choices=["Nanoparticles", "Single-crystal film"]),
          zone=Param("001", help="zone axis [uvw] along the beam (particles on a zone axis and the film use it)"),
          size_nm=Param("6-19", help="particles: diameter range in nm"),
          coverage=Param(0.5, 0.05, 0.95, help="particles: fraction of the carbon covered"),
          film_nm=Param(30.0, 2, 200, unit="nm", help="film: thickness"),
          max_thickness_nm=Param(0.0, 0, 200, unit="nm", help="thickest wave of the series (0: largest particle, or film x 1.3)"),
          step_nm=Param(2.0, 0.5, 10, unit="nm", help="thickness step of the series"),
          tilt_max_deg=Param(0.0, 0, 15, unit="deg", help="alpha/beta tilt dataset: +- this around the zone axis "
                             "(0: zone axis only, about a minute). 10 deg in 1 deg steps = 441 abTEM runs, about 2 h; "
                             "resumable: run again with the same values to continue"),
          tilt_step_deg=Param(1.0, 0.1, 5, unit="deg"),
          fov_nm=Param(4.0, 2, 15, unit="nm", help="slab size (periodic, tiled)"))
def exit_wave_specimen(ctx, cif="", form="Nanoparticles", zone="001", size_nm="6-19", coverage=0.5, film_nm=30.0,
                       max_thickness_nm=0.0, step_nm=2.0, tilt_max_deg=0.0, tilt_step_deg=1.0, fov_nm=4.0):
    """Loads the CIF into the twin (particles on holey carbon, or a single-crystal film with a wedge), computes a
    thickness series of abTEM exit waves for the same zone axis (one multislice run, about a minute), and selects it:
    every crystal point is then imaged from the real exit wave at its own thickness, with the twin's live lens."""
    import re
    path = str(cif).strip().strip('"').strip("'")
    if not os.path.isfile(path):
        raise ValueError("CIF file not found: %s" % path)
    z = [int(v) for v in (re.split(r"[\s,]+", zone.strip("[]")) if re.search(r"[\s,]", zone) else re.findall(r"-?\d", zone))]
    part = form.startswith("Nano")
    if part:
        lo, hi = [float(v) for v in re.findall(r"[\d.]+", size_nm)[:2]] if "-" in size_nm else (float(size_nm),) * 2
        spec = {"path": path, "name": os.path.basename(path), "form": "particles", "zone": z, "d_min_nm": lo, "d_max_nm": hi,
                "coverage": coverage}
        tmax = max_thickness_nm or hi
    else:
        spec = {"path": path, "name": os.path.basename(path), "form": "film", "zone": z, "thickness_nm": film_nm}
        tmax = max_thickness_nm or film_nm * 1.3
    r = ctx.twin("cif", spec)
    ctx.log("Loaded into the twin: %s" % r.get("sample", spec["name"]))
    if tilt_max_deg > 0:
        n = (2 * int(round(tilt_max_deg / tilt_step_deg)) + 1) ** 2
        ctx.log("abTEM tilt dataset: alpha and beta +-%.1f deg in %.2f deg steps (%d tilts), 0-%.0f nm in %.1f nm steps, zone [%s]"
                % (tilt_max_deg, tilt_step_deg, n, tmax, step_nm, " ".join(map(str, z))))
        j = ctx.twin("exitwave", {"tilt_dataset": {"cif": path, "zone": z, "max_thickness_nm": tmax, "step_nm": step_nm,
                                                  "tilt_max_deg": tilt_max_deg, "tilt_step_deg": tilt_step_deg, "fov_nm": fov_nm}})
        last = None
        while not j["done"]:
            if ctx.stopped():
                ctx.twin("exitwave", {"job": j["id"], "stop": True})
            ctx.progress(j["progress"], j["text"])
            if j["text"] != last and j["text"].startswith("tilt") and j["text"].split()[1].endswith("0"):
                ctx.log(j["text"])
            last = j["text"]
            import time
            time.sleep(3)
            j = ctx.twin("exitwave", {"job": j["id"]})
        if j["error"]:
            raise RuntimeError("tilt series: " + j["error"])
        m = j["result"]
        ctx.log("Stored: %s (%d tilts x %d thicknesses, %d atoms, %.0f s)" % (m["name"], len(m["tilts_mrad"]),
                                                                            len(m["thicknesses_nm"]), m["n_atoms"], m["seconds"]))
    else:
        ctx.log("abTEM thickness series 0-%.0f nm in %.1f nm steps, zone [%s] ... about a minute" % (tmax, step_nm, " ".join(map(str, z))))
        m = ctx.twin("exitwave", {"series": {"cif": path, "zone": z, "max_thickness_nm": tmax, "step_nm": step_nm, "fov_nm": fov_nm}})
        ctx.log("Stored: %s (%d thicknesses, %d atoms, %.0f s)" % (m["name"], len(m["thicknesses_nm"]), m["n_atoms"], m["seconds"]))
    ctx.twin("exitwave", {"use": m["name"]})
    ctx.log("Selected. Go to high magnification (about 200 kx and up) with an aligned column to see the lattice.")
    return {"specimen": r.get("sample"), "wave": m["name"], "thicknesses (nm)": m["thicknesses_nm"]}


@function("Sample", "Exit wave from CIF (abTEM)", twin_only=True,
          cif=Param("", help="CIF file on this computer (e.g. downloaded from NOMAD or COD)"),
          zone=Param("001", help="zone axis [uvw] along the beam"),
          thickness_nm=Param(5.0, 0.5, 100, unit="nm"),
          fov_nm=Param(4.0, 1, 30, unit="nm", help="slab size (periodic, tiled to any field)"),
          phonons=Param(0, 0, 20, help="frozen-phonon configurations (0: static lattice)"),
          use_now=Param(True, help="select the wave for camera images right away"))
def exit_wave_from_cif(ctx, cif="", zone="001", thickness_nm=5.0, fov_nm=4.0, phonons=0, use_now=True):
    """One exit wave at one thickness (hrtem_calc.build_specimen + abTEM, at the twin's high tension), stored in the
    library. In the specimen it is used for every crystal point whatever its thickness; for thickness-dependent
    contrast use Exit-wave specimen from CIF."""
    import re
    z = [int(v) for v in (re.split(r"[\s,]+", zone.strip("[]")) if re.search(r"[\s,]", zone) else re.findall(r"-?\d", zone))]
    ctx.log("Computing the exit wave (abTEM) ... this takes seconds to a minute")
    m = ctx.twin("exitwave", {"compute": {"cif": cif, "zone": z, "thickness_nm": thickness_nm, "fov_nm": fov_nm,
                                          "phonons": int(phonons)}})
    ctx.log("Stored: %s (%s, %.2f nm, %g kV, %d atoms, %.0f s)" % (m["name"], m["formula"], m["thickness_nm"], m["kv"],
                                                                  m["n_atoms"], m["seconds"]))
    if use_now:
        ctx.twin("exitwave", {"use": m["name"]})
        _show(ctx, ctx.twin("exitwave", {"image": {"n": 512, "field_nm": 8}}), "%s with the twin's optics" % m["name"])
    return {"wave": m["name"], "selected": bool(use_now)}


@function("Sample", "Exit wave from an abTEM result (.nxs)", twin_only=True,
          nxs=Param("", help="hrtem_calc result (.nxs), e.g. ...\\exercise1-main\\simulations\\sim_focal_series.nxs; quotes from Copy as path are fine. A stored exit wave (.npz) is added to the library as it is"),
          use_now=Param(True))
def exit_wave_from_nxs(ctx, nxs="", use_now=True):
    """Takes material, orientation and thickness from an hrtem_calc .nxs file and recomputes the exit wave as a
    periodic slab at the twin's high tension (the stored wave is cropped to the field of view, so it cannot be tiled)."""
    ctx.log("Reading %s ..." % nxs)
    m = ctx.twin("exitwave", {"import": nxs})
    ctx.log("Stored: %s (from %g kV in the file -> %g kV)" % (m["name"], m.get("original_kv", 0), m["kv"]))
    if use_now:
        ctx.twin("exitwave", {"use": m["name"]})
        _show(ctx, ctx.twin("exitwave", {"image": {"n": 512, "field_nm": 8}}), "%s with the twin's optics" % m["name"])
    return {"wave": m["name"], "selected": bool(use_now)}


@function("Sample", "Use exit wave", twin_only=True,
          name=Param("", help="name from the library (empty: list the library); 'off' = the twin's own crystal model"))
def use_exit_wave(ctx, name=""):
    """Selects a stored exit wave (or series) for the crystalline parts of the loaded specimen, or switches back to
    the twin's own crystal model. The Specimen tab of the twin page has the same menu."""
    st = ctx.twin("exitwave")
    if not name:
        ctx.table([{"name": w["name"], "formula": w.get("formula"), "zone": w.get("zone"), "thickness (nm)": w.get("thickness_nm"),
                    "kV": w.get("kv"), "atoms": w.get("n_atoms")} for w in st["waves"]], "Exit-wave library: " + st["library"])
        return {"active": st["active"]}
    r = ctx.twin("exitwave", {"use": name})
    return {"active": r["active"]}


@function("Sample", "HRTEM from the exit wave", twin_only=True,
          field_nm=Param(8.0, 1, 500, unit="nm"), pixels=Param(512, choices=[256, 512, 1024]),
          thickness_nm=Param(0.0, 0, 200, unit="nm", help="series: this thickness (0: the thickest)"))
def hrtem_from_exit_wave(ctx, field_nm=8.0, pixels=512, thickness_nm=0.0):
    """Noise-free image of the selected exit wave with the twin's current objective lens, the whole field being
    crystal: change focus, stigmators or beam tilt in the twin and run again."""
    r = ctx.twin("exitwave", {"image": {"n": int(pixels), "field_nm": field_nm, "thickness_nm": thickness_nm or None}})
    _show(ctx, r, "%s · %.0f nm" % (r["name"], r["field_nm"]))
    return {"wave": r["name"], "field (nm)": r["field_nm"], "pixel (nm)": round(r["px_nm"], 4)}
