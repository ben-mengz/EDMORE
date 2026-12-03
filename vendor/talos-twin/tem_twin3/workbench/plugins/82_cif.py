"""
CIF crystals and atomistic image simulation (twin only). The same functions are in the twin page's Specimen tab.

    microscope.service.autoscript.server.configuration.get_value('twin.cif={"path": "/path/SrTiO3.cif", "zone": [0,0,1]}')
    microscope.service.autoscript.server.configuration.get_value('twin.simulate={"mode": "auto", "thickness_nm": 8}')
"""
import base64

import numpy as np

from tem_twin3.workbench import function, Param


@function("Sample", "Crystal from CIF", twin_only=True,
          path=Param("", help="CIF file on this computer"),
          form=Param("film", choices=["film", "particles"], help="single-crystal film (lamella) or nanoparticles on carbon"),
          zone=Param("001", help="zone axis [uvw] along the beam, e.g. 001, 110, 1-10, 2 1 0"),
          thickness_nm=Param(30.0, 1, 500, unit="nm"), wedge_nm_per_um=Param(20.0, 0, 300, unit="nm/µm"),
          rotation_deg=Param(0.0, -180, 180, unit="deg"), misorientation_mrad=Param(0.0, -50, 50, unit="mrad"))
def crystal_from_cif(ctx, path="", form="film", zone="001", thickness_nm=30.0, wedge_nm_per_um=20.0, rotation_deg=0.0,
                     misorientation_mrad=0.0):
    """Loads any crystal structure from a CIF (cell, symmetry operators, atom sites, occupancies, U/B) into the twin:
    in-zone reflections with complex structure factors from electron scattering factors drive the live multislice,
    diffraction and HRTEM fringes; the composition drives EDS and STEM scattering."""
    r = ctx.twin("cif", {"path": path, "form": form, "zone": zone, "thickness_nm": thickness_nm,
                         "wedge_nm_per_um": wedge_nm_per_um, "rotation_deg": rotation_deg, "misorientation_mrad": misorientation_mrad})
    ctx.table([{"": k, "value": v} for k, v in r["summary"].items() if k != "cell"], "Crystal")
    ctx.table(r["reflections"], "Reflections in [%s]" % " ".join(str(v) for v in r["zone"]))
    return {"loaded": r["sample"]}


@function("Sample", "Atomistic simulation (CIF)", twin_only=True,
          mode=Param("auto", choices=["auto", "hrtem", "stem"], help="auto: HRTEM in TEM mode, STEM in STEM mode"),
          engine=Param("builtin", choices=["builtin", "abtem"]),
          thickness_nm=Param(0.0, 0, 100, unit="nm", help="0: the specimen thickness at the view centre (max 30 nm)"),
          pixels=Param(512, choices=[256, 512]), dose_e_A2=Param(0.0, 0, 1e6, unit="e/Å²", help="HRTEM shot noise (0: none)"))
def atomistic(ctx, mode="auto", engine="builtin", thickness_nm=0.0, pixels=512, dose_e_A2=0.0):
    """Multislice through the real atom positions of the loaded CIF crystal with the twin's live optics: HRTEM
    (defocus, Cs, astigmatism, coma, coherence, objective aperture) or STEM (probe and every inserted detector)."""
    r = ctx.twin("simulate", {"mode": mode, "engine": engine, "thickness_nm": thickness_nm or None, "n_out": int(pixels),
                              "dose_e_A2": dose_e_A2})
    n = r["n"]
    for name, b64 in r["images"].items():
        a = np.frombuffer(base64.b64decode(b64), dtype=np.float32).reshape(n, n)
        ctx.image(a, "%s · %s" % (name, r["info"]["structure"]), pixel_size=r["px_nm"] * 1e-9)
    info = r["info"]
    return {"mode": r["mode"], "thickness (nm)": round(info.get("thickness_nm", 0), 2), "seconds": info.get("seconds"),
            "supercell": info.get("cell"), "engine": info.get("engine")}
