"""
make_talos_config.py - NeXus (NXem) configuration files of the Talos F200X for emtwin, with imperfections
=========================================================================================================

Writes three YAML files, one per operating mode of the Talos that the TEM Alignment Twin 3 models:

    talos_f200x_tem.yaml          TEM imaging, parallel illumination, image on the BM-Ceta
    talos_f200x_diffraction.yaml  selected-area diffraction (projector images the objective back focal plane)
    talos_f200x_stem.yaml         STEM: convergent probe formed by the objective pre-field, far field on the camera

Column (all modes): 200 kV X-FEG, gun lens, accelerator, gun deflector, C1 (spot size) / C2 (intensity),
C2 aperture, condenser stigmator, beam deflectors, S-TWIN-type objective (TEM: Cs = 1.2 mm as in the twin),
objective aperture, objective stigmator, image deflectors, SA aperture, diffraction / intermediate / P1 / P2,
fluorescent screen (FluCam) and BM-Ceta. Imperfections as in make_gemini_imperfections_config.py (emtwin):
Jiles-Atherton hysteresis of seven lens yokes, motorised C2 / objective / SA aperture mechanisms
(backlash, repeatability, drift, hole calibration error).

Structure: NeXus NXem application definition with the EM base classes (NXem_instrument, NXebeam_column,
NXelectromagnetic_lens, NXaperture, NXdeflector, NXsource, NXdetector, NXem_optical_system, NXsample);
positions as NXtransformations; emtwin extensions optics_model / geometry inside the elements.
Helpers follow configs/make_titan_config.py of emtwin. All positions, field widths, coil and yoke
parameters are ESTIMATES.

    python make_talos_config.py [path/to/emtwin]      # default: EDMORE's own emtwin (vendor/emtwin)
"""
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if len(sys.argv) > 1:                       # folder with a development copy of emtwin (default: EDMORE's vendor/emtwin)
    sys.path.insert(0, sys.argv[1])
else:
    sys.path.insert(0, os.path.join(HERE, "..", "..", "emtwin"))

import numpy as np  # noqa: E402

from emtwin import MicroscopeBuilder as MB  # noqa: E402
from emtwin.RaySim import RaySim, phi_hat  # noqa: E402


# Nominal magnification followed by DL, IL, P1 and P2 peak fields in tesla at 200 kV.
LM_FIELDS_200_KV = [
    [25, 0.1708366218, 0.2608429531, 0.2431844981, 0.2077229454],
    [34, 0.1688272815, 0.2673765575, 0.2487135461, 0.2152669365],
    [46, 0.1670230705, 0.2746242902, 0.2549045352, 0.2232814775],
    [62, 0.1653939839, 0.2826256323, 0.2617893351, 0.2318250544],
    [84, 0.1638788407, 0.2916776158, 0.2696245288, 0.2412134398],
    [115, 0.1624492877, 0.3020720320, 0.2786671385, 0.2517300089],
    [155, 0.1612087788, 0.3129931920, 0.2882083145, 0.2625554390],
    [210, 0.1600536394, 0.3252338681, 0.2989414695, 0.2744863850],
    [280, 0.1590494742, 0.3379739635, 0.3101493535, 0.2867337991],
    [380, 0.1580699340, 0.3528381593, 0.3232675117, 0.3008597525],
    [520, 0.1571466116, 0.3697060298, 0.3382042387, 0.3167340447],
    [700, 0.1563399317, 0.3873845164, 0.3539148543, 0.3332456758],
    [940, 0.1555970468, 0.4067853253, 0.3712239913, 0.3512674805],
    [1250, 0.1549248369, 0.4276057453, 0.3898840955, 0.3705400895],
    [1700, 0.1542405883, 0.4527977490, 0.4125906278, 0.3938220920],
    [2300, 0.1535975364, 0.4810106750, 0.4382072175, 0.4199141586],
]


def Tz(z_mm):
    return {"@NX_class": "NXtransformations",
            "z": {"value": float(z_mm), "@units": "mm", "@transformation_type": "translation",
                  "@vector": [0, 0, 1], "@depends_on": "."}}


def q(v, u):
    return {"value": v, "@units": u}


def lens(name, z, a, B, mode="fixed", target=None, rays=None, K=20.0, label=None, role=None, description=None,
         bore=None, outer=None, height=None, search=None):
    exc = {"@NX_class": "NXparameters", "mode": mode}
    if target is not None:
        exc["target"] = target
    if rays:
        exc["rays"] = rays
    if search is not None:
        exc["search_range"] = search
    g = {"@NX_class": "NXelectromagnetic_lens", "name": name, "type": "single"}
    if description:
        g["description"] = description
    g.update({"depends_on": "transformations/z", "transformations": Tz(z),
              "optics_model": {"@NX_class": "NXparameters", "model": "glaser", "role": role or "",
                               "half_width": q(a, "mm"), "peak_field": q(B, "T"), "tail_cutoff": K, "excitation": exc},
              "geometry": {"@NX_class": "NXparameters", "bore_radius": q(bore or 2.5 * a, "mm"),
                           "outer_radius": q(outer or 12 * a, "mm"), "height": q(height or 6 * a, "mm"),
                           "label": label or name}})
    return g


def deflector(name, z, order, label, description=None, r0=2.0, L=10.0, d=2.0):
    om = {"@NX_class": "NXparameters", "model": "multipole", "order": order}
    if order == 1:
        om.update({"field_x": q(0.0, "mT"), "field_y": q(0.0, "mT")})
    else:
        om.update({"pole_field": q(0.0, "mT"), "reference_radius": q(r0, "mm"), "azimuth": q(0.0, "deg")})
    om.update({"length": q(L, "mm"), "fringe": q(d, "mm")})
    g = {"@NX_class": "NXdeflector", "name": name, "type": {1: "dipole", 2: "quadrupole"}[order]}
    if description:
        g["description"] = description
    g.update({"depends_on": "transformations/z", "transformations": Tz(z), "optics_model": om,
              "geometry": {"@NX_class": "NXparameters", "bore_radius": q(2 * r0, "mm"),
                           "poles": 8 if order == 2 else 4, "length": q(L, "mm"), "label": label}})
    return g


def aperture(z, diam_um, description, label):
    return {"@NX_class": "NXaperture", "description": description, "shape": "circle", "size": q(diam_um, "um"),
            "material": "Pt", "depends_on": "transformations/z", "transformations": Tz(z),
            "geometry": {"@NX_class": "NXparameters", "outer_radius": q(5.0, "mm"), "label": label}}


# ------------------------------------------------------------------ imperfections (as make_gemini_imperfections_config.py)
def hysteresis(turns, l_core, gap, ratio, Ms=1.7e6, a=200.0, k=80.0, c=0.3, alpha=2e-4, material="annealed soft iron"):
    return {"@NX_class": "NXparameters", "model": "jiles_atherton", "material": material,
            "description": "magnetic circuit of the lens yoke: N I = H l_core + H_gap gap, r (H + M) = H_gap; "
                           "Glaser peak field B0 = mu0 H_gap gap / (pi a) (emtwin.Imperfections.HystereticLens)",
            "turns": float(turns), "core_length": q(l_core * 1e3, "mm"), "gap": q(gap * 1e3, "mm"),
            "area_ratio": float(ratio), "Ms": q(Ms, "A/m"), "a": q(a, "A/m"), "k": q(k, "A/m"), "c": float(c),
            "alpha": float(alpha)}


def positioner(mech, axis, backlash_um, rep_um, drift_um, limit_um):
    return {"@NX_class": "NXpositioner", "name": f"{mech} aperture mechanism {axis} drive",
            "description": "motorised aperture mechanism (estimate)",
            "value": q(0.0, "um"), "target_value": q(0.0, "um"), "tolerance": q(rep_um, "um"),
            "soft_limit_min": q(-limit_um, "um"), "soft_limit_max": q(limit_um, "um"),
            "backlash": q(backlash_um, "um"), "repeatability": q(rep_um, "um"),
            "drift_per_move": q(drift_um, "um"), "anti_backlash": False}


def holes(diams_um, pitch_um, cal_err_um):
    g = {"@NX_class": "NXparameters",
         "description": "apertures of the mechanism: index, nominal centre (strip coordinates), diameter",
         "calibration_error": q(cal_err_um, "um")}
    for i, d in enumerate(diams_um):
        g[f"hole_{i}"] = {"@NX_class": "NXparameters", "index": i, "position": q([i * pitch_um, 0.0], "um"),
                          "diameter": q(float(d), "um")}
    return g


# Instrument values the twin's live model reads (tem_twin3/nexus_params.py): objective aberrations and stage limits
OBJ_ABERRATIONS = {"@NX_class": "NXaberration_model", "model": "uncorrected objective (Krivanek notation)",
                   "description": "Target S-TWIN aberrations for the twin's TEM image phase",
                   "c_3_0": {"@NX_class": "NXaberration", "name": "spherical aberration Cs", "magnitude": q(1.2, "mm")},
                   "c_c": {"@NX_class": "NXaberration", "name": "chromatic aberration Cc", "magnitude": q(1.4, "mm")}}


def stage_axis(name, lo, hi, unit, desc):
    return {"@NX_class": "NXpositioner", "name": name, "description": desc, "value": q(0.0, unit),
            "soft_limit_min": q(lo, unit), "soft_limit_max": q(hi, unit)}


STAGE_AXES = {"positioner_x": stage_axis("x", -1000.0, 1000.0, "um", "stage x (twin: specimen.stage x)"),
              "positioner_y": stage_axis("y", -1000.0, 1000.0, "um", "stage y"),
              "positioner_z": stage_axis("z", -375.0, 375.0, "um", "stage z (height)"),
              "positioner_alpha": stage_axis("alpha", -70.0, 70.0, "deg", "alpha tilt"),
              "positioner_beta": stage_axis("beta", -30.0, 30.0, "deg", "beta tilt (double-tilt holder)")}

# twin values: C2 50 / 70 / 150 um, objective 10 / 20 / 40 um, SA 10 / 40 / 100 / 200 um
APERTURES = {"c2_aperture": ([50.0, 70.0, 150.0], 1500.0, (1.0, 1.0), 0.3, 0.02, 0.5),
             "objective_aperture": ([10.0, 20.0, 40.0], 1000.0, (1.0, 1.0), 0.2, 0.02, 0.3),
             "sa_aperture": ([10.0, 40.0, 100.0, 200.0], 1500.0, (1.5, 1.5), 0.3, 0.02, 0.5)}
#            lens                  turns  core (m) gap (m) area ratio
YOKES = {"c1_lens":              (1500, 0.25, 8e-3, 2.0),
         "c2_lens":              (1500, 0.25, 8e-3, 2.0),
         "objective_lens":       (2500, 0.30, 4e-3, 3.0),
         "diffraction_lens":     (1500, 0.20, 8e-3, 2.0),
         "intermediate_lens":    (1500, 0.20, 8e-3, 2.0),
         "projector_lens_1":     (1500, 0.20, 8e-3, 2.0),
         "projector_lens_2":     (1500, 0.20, 8e-3, 2.0)}


def build_tree(p):
    col = {"@NX_class": "NXebeam_column", "operation_mode": "TEM imaging, parallel illumination, Mi range"}
    col["electron_source"] = {
        "@NX_class": "NXsource", "probe": "electron", "type": "Schottky field emitter (X-FEG)",
        "emitter_type": "schottky", "emitter_material": "ZrO/W(100)",
        "voltage": q(200.0, "kV"), "extraction_voltage": q(4.5, "kV"),
        "depends_on": "transformations/z", "transformations": Tz(0.0),
        "optics_model": {"@NX_class": "NXparameters", "model": "virtual_point_source",
                         "start_potential": q(4500.0, "V"), "energy_spread": q(0.8, "eV"),
                         "virtual_source_size": q(15.0, "nm"), "brightness": q(1.0e8, "A/cm^2/sr/kV")}}
    col["gun_lens"] = {
        "@NX_class": "NXelectromagnetic_lens", "name": "gun lens (electrostatic, einzel type)", "type": "single",
        "description": "electrostatic gun lens of the X-FEG; forms the gun crossover in front of the accelerator "
                       "(estimate)",
        "voltage": q(-1000.0, "V"), "depends_on": "transformations/z", "transformations": Tz(35.0),
        "optics_model": {"@NX_class": "NXparameters", "model": "einzel", "role": "gun lens",
                         "electrode_length": q(6.0, "mm"), "fringe": q(1.5, "mm"), "voltage": q(-1000.0, "V"),
                         "excitation": {"@NX_class": "NXparameters", "mode": "focus", "rays": "illumination",
                                        "target": q(110.0, "mm"), "search_range": q([-1.0, -4000.0], "V")}},
        "geometry": {"@NX_class": "NXparameters", "bore_radius": q(1.5, "mm"), "outer_radius": q(10.0, "mm"),
                     "height": q(10.0, "mm"), "electrodes": 3, "label": "gun lens"}}
    col["accelerator"] = {
        "@NX_class": "NXelectromagnetic_lens", "name": "accelerator", "type": "single",
        "description": "multi-stage accelerator 4.5 kV -> 200 kV (six electrodes, estimate)",
        "voltage": q(195.5, "kV"), "depends_on": "transformations/z", "transformations": Tz(150.0),
        "optics_model": {"@NX_class": "NXparameters", "model": "electrostatic_steps", "role": "accelerator",
                         "step_positions": q([0.0, 50.0, 100.0, 150.0, 200.0, 250.0], "mm"),
                         "step_widths": q([8.0] * 6, "mm"), "step_potentials": q([195500.0 / 6] * 6, "V")},
        "geometry": {"@NX_class": "NXparameters", "shape": "tube", "length": q(250.0, "mm"),
                     "bore_radius": q(5.0, "mm"), "outer_radius": q(40.0, "mm"), "label": "accelerator"}}
    col["gun_deflector"] = deflector("gun shift / gun tilt deflector", 440.0, 1, "gun shift/tilt",
                                     "twin: Gun tilt and Gun shift (direct alignments)")
    col["c1_lens"] = lens("C1 condenser lens", 560.0, 8.0, 0.1, "focus", q(p["t_c1"], "mm"), "illumination",
                          role="condenser", label="C1",
                          description="first condenser lens: spot size (twin: spot 1-11, demagnified crossover)")
    col["c2_lens"] = lens("C2 condenser lens", 700.0, 8.0, 0.1, "parallel", "sample", "illumination",
                          role="condenser", label="C2",
                          description="second condenser lens: intensity (twin: Brightness); parallel illumination")
    col["c2_aperture"] = aperture(720.0, 50.0, "C2 condenser aperture (mechanism with 50 / 70 / 150 um)", "C2 aperture")
    col["condenser_stigmator"] = deflector("condenser stigmator", 840.0, 2, "C stig", "twin: Stigmators > Condenser")
    col["beam_deflector_upper"] = deflector("beam shift / tilt deflector (upper)", 870.0, 1, "beam defl. 1",
                                            "twin: Beam shift, Beam tilt, pivot points (with the lower deflector)")
    col["beam_deflector_lower"] = deflector("beam shift / tilt deflector (lower)", 900.0, 1, "beam defl. 2")
    col["objective_lens"] = lens(
        "objective lens (S-TWIN type)", 1000.0, p["a_obj"], 1.9, "focus", "sa_aperture", "imaging",
        role="objective", label="objective",
        description="S-TWIN-type objective, specimen in the pre-field; Glaser model, half width chosen for "
                    "Cs = 1.2 mm at 200 kV as in the twin (estimate)",
        bore=2.5, outer=60.0, height=40.0, search=q([1.0, 2.8], "T"))
    col["objective_aperture"] = aperture(p["z_oap"], 40.0, "objective aperture (back focal plane; mechanism "
                                                           "with 10 / 20 / 40 um)", "objective aperture")
    col["objective_stigmator"] = deflector("objective stigmator", 1015.0, 2, "obj stig", "twin: Stigmators > Objective")
    col["image_deflector_upper"] = deflector("image shift deflector (upper)", 1035.0, 1, "image shift 1",
                                             "twin: Image shift / diffraction shift (projector alignment)")
    col["image_deflector_lower"] = deflector("image shift deflector (lower)", 1055.0, 1, "image shift 2")
    col["sa_aperture"] = aperture(p["z_sa"], 40.0, "selected-area aperture (first image plane; mechanism with "
                                                   "10 / 40 / 100 / 200 um)", "SA aperture")
    col["diffraction_lens"] = lens("diffraction lens", p["z_dl"], 5.0, 0.1, "focus", q(p["t_dl"], "mm"), "imaging",
                                   role="projector", label="DL",
                                   description="twin: Diffraction mode / camera length (diffraction focus)")
    col["intermediate_lens"] = lens("intermediate lens", p["z_il"], 5.0, 0.1, "focus", q(p["t_il"], "mm"),
                                    "imaging", role="projector", label="IL")
    col["projector_lens_1"] = lens("projector lens P1", p["z_p1"], 5.0, 0.1, "focus", q(p["t_p1"], "mm"), "imaging",
                                   role="projector", label="P1")
    col["projector_lens_2"] = lens("projector lens P2", p["z_p2"], 5.0, 0.1, "focus", "viewing_screen", "imaging",
                                   role="projector", label="P2")
    for name, (d, pitch, bl, rep, drift, cal) in APERTURES.items():       # aperture drives
        ap = col[name]
        ap["positioner_x"] = positioner(name.split("_")[0].upper() if name != "objective_aperture" else "objective",
                                        "x", bl[0], rep, drift, 6000.0)
        ap["positioner_y"] = positioner(name.split("_")[0].upper() if name != "objective_aperture" else "objective",
                                        "y", bl[1], rep, drift, 6000.0)
        ap["holes"] = holes(d, pitch, cal)
    for name, (n, lc, gap, r) in YOKES.items():                             # lens hysteresis
        col[name]["optics_model"]["hysteresis"] = hysteresis(n, lc, gap, r)

    inst = {"@NX_class": "NXem_instrument", "name": "Thermo Fisher Talos F200X (TEM Alignment Twin 3)", "type": "tem",
            "location": "digital twin (emtwin); same instrument as the AutoScript-controlled TEM Alignment Twin 3",
            "fabrication": {"@NX_class": "NXfabrication", "vendor": "Thermo Fisher Scientific", "model": "Talos F200X",
                            "capability": ["X-FEG", "S-TWIN objective", "BM-Ceta", "SmartCam (FluCam)", "STEM",
                                           "AutoScript TEM"]},
            "ebeam_column": col,
            "optics": {"@NX_class": "NXem_optical_system", "probe": "parallel", "defocus": q(0.0, "nm"),
                       "semi_convergence_angle": q(0.1, "mrad")},
            "viewing_screen": {"@NX_class": "NXdetector", "type": "fluorescent screen",
                               "description": "fluorescent screen, imaged by the SmartCam (twin: Flucam); the image "
                                              "plane of the projector",
                               "x_pixel_size": q(60.0, "um"), "y_pixel_size": q(60.0, "um"),
                               "number_of_pixels": [1024, 1024], "depends_on": "transformations/z",
                               "transformations": Tz(p["z_screen"])},
            "bm_ceta": {"@NX_class": "NXdetector", "type": "CMOS",
                        "description": "Thermo Fisher BM-Ceta 16M (4k x 4k, 14 um pixels) below the screen "
                                       "(twin: BM-Ceta)",
                        "x_pixel_size": q(14.0, "um"), "y_pixel_size": q(14.0, "um"),
                        "number_of_pixels": [4096, 4096], "depends_on": "transformations/z",
                        "transformations": Tz(p["z_cam"])},
            "stage": {"@NX_class": "NXmanipulator", "design": "CompuStage, single / double tilt",
                      "alias": "specimen stage", "tilt1": q(0.0, "deg"), "tilt2": q(0.0, "deg"), **STAGE_AXES}}
    entry = {"@NX_class": "NXentry", "definition": "NXem",
             "title": "Talos F200X (200 kV, uncorrected) - digital twin with aperture-drive and lens-hysteresis models",
             "experiment_description": "200 kV, parallel illumination, TEM imaging onto the screen / BM-Ceta",
             "column_reference_frame": {"@NX_class": "NXcoordinate_system", "alias": "column", "type": "cartesian",
                                        "handedness": "right_handed", "origin": "virtual electron source (X-FEG)",
                                        "z_direction": "direction of electron travel (down the column)"},
             "measurement": {"@NX_class": "NXem_measurement", "instrument": inst},
             # emtwin's wave simulation builds MoS2 specimens (WaveSim.mos2_specimen); the twin's default
             # specimen (Au particles on holey carbon) has no emtwin counterpart yet
             "sample": {"@NX_class": "NXsample", "name": "MoS2 monolayer", "is_simulation": True,
                        "physical_form": "2D crystal (monolayer, 2H polytype)", "chemical_formula": "MoS2",
                        "atom_types": "Mo, S", "thickness": q(0.65, "nm"),
                        "depends_on": "transformations/z", "transformations": Tz(p["z_sample"]),
                        "structure": {"@NX_class": "NXparameters", "kind": "2H",
                                      "lattice_constant": q(3.19, "angstrom"), "layer_thickness": q(3.19, "angstrom"),
                                      "rotation": q(0.0, "deg")}}}
    col["objective_lens"]["aberrations"] = OBJ_ABERRATIONS
    return {"@NX_class": "NXroot", "@default": "entry1", "@creator": "make_talos_config.py (emtwin format)",
            "entry1": entry}


DEFAULT = dict(t_c1=575.0, a_obj=2.0, z_sample=998.771, z_oap=1001.81, z_sa=1100.0, z_dl=1180.0, t_dl=1260.0,
               z_il=1280.0, t_il=1380.0, z_p1=1400.0, t_p1=1500.0, z_p2=1520.0, z_screen=1900.0, z_cam=1950.0)
MODES = {
    "tem": dict(title="TEM imaging, parallel illumination", operation="TEM imaging, parallel illumination, Mi range",
                p={}),
    "diffraction": dict(title="selected-area electron diffraction", operation="TEM diffraction (SAED), parallel "
                        "illumination", p={}),
    # STEM: the specimen sits in the middle of the objective gap, where the pre-field forms the probe
    "stem": dict(title="STEM, convergent probe", operation="STEM (microprobe), probe formed by the objective "
                 "pre-field, far field (Ronchigram / CBED) on the camera", p=dict(z_sample=1000.0)),
}


RETRACTED_UM = 3000.0       # an aperture taken out of the beam: the bore of the mechanism, not a hole


def _exc(mode, rays, target, search=None):
    e = {"@NX_class": "NXparameters", "mode": mode, "rays": rays, "target": target}
    if search is not None:
        e["search_range"] = q(search, "T")
    return e


def apply_mode(tree, mode, p):
    """Excitation conditions and optical-system description of one operating mode."""
    inst = tree["entry1"]["measurement"]["instrument"]
    col = inst["ebeam_column"]
    col["operation_mode"] = MODES[mode]["operation"]
    tree["entry1"]["title"] = "Talos F200X (200 kV) digital twin - %s, with aperture-drive and lens-hysteresis " \
                              "models" % MODES[mode]["title"]
    if mode == "tem":
        settings = []
        for kv in (120, 200):
            rigidity_ratio = math.sqrt(phi_hat(kv * 1e3) / phi_hat(200e3))
            for mag, *fields in LM_FIELDS_200_KV:
                settings.append([kv, mag, *(round(field * rigidity_ratio, 10) for field in fields)])
        inst["optics"]["low_magnification_program"] = {
            "@NX_class": "NXparameters",
            "condenser_crossover_offset": q(-12.0, "mm"),
            "lenses": ["diffraction_lens", "intermediate_lens", "projector_lens_1", "projector_lens_2"],
            "settings": settings,
        }
    if mode in ("diffraction", "stem"):         # objective aperture retracted, as on the microscope
        col["objective_aperture"]["size"] = q(RETRACTED_UM, "um")
        col["objective_aperture"]["description"] = "objective aperture: retracted (mechanism with 10 / 20 / 40 um)"
    if mode in ("diffraction", "stem"):         # every projector lens images the back focal plane ("crossover")
        for name, target in (("diffraction_lens", q(p["t_dl"], "mm")), ("intermediate_lens", q(p["t_il"], "mm")),
                             ("projector_lens_1", q(p["t_p1"], "mm")), ("projector_lens_2", "viewing_screen")):
            col[name]["optics_model"]["excitation"] = _exc("crossover", "imaging", target, [0.02, 2.0])
    if mode == "diffraction":
        col["sa_aperture"]["description"] += "; inserted: selects the diffracting area"
        inst["optics"] = {"@NX_class": "NXem_optical_system", "probe": "parallel",
                          "semi_convergence_angle": q(0.1, "mrad"), "defocus": q(0.0, "nm")}
        inst["optics"]["camera_length_program"] = {
            "@NX_class": "NXparameters",
            "lenses": ["diffraction_lens", "intermediate_lens", "projector_lens_1", "projector_lens_2"],
            # kV, mm, then peak fields in tesla. Fitted to the diffraction plane at the camera.
            "settings": [
                [120, 250, 0.128449029, 0.1901791343, 0.2130336454, 0.2225784064],
                [200, 250, 0.1603888755, 0.315407417, 1.107873844, 0.2105161286],
            ],
        }
        tree["entry1"]["experiment_description"] = "200 kV, parallel illumination, selected-area diffraction " \
                                                   "pattern on the screen / BM-Ceta"
    if mode == "stem":
        col["c2_lens"]["optics_model"]["excitation"] = _exc("parallel", "illumination", q(985.0, "mm"))
        col["c2_lens"]["description"] = "second condenser lens: near-parallel beam into the objective pre-field"
        col["objective_lens"]["optics_model"]["excitation"] = _exc("focus", "illumination", "sample", [0.5, 4.0])
        col["objective_lens"]["description"] = "S-TWIN-type objective; STEM: the pre-field focuses the probe on " \
                                               "the specimen (specimen in the middle of the gap; estimate)"
        inst["optics"] = {"@NX_class": "NXem_optical_system", "probe": "convergent", "defocus": q(0.0, "nm")}
        tree["entry1"]["experiment_description"] = "200 kV STEM probe on the specimen; far-field intensity " \
                                                   "(Ronchigram / CBED) on the BM-Ceta"
    return tree


def design(mode="tem", p=None, verbose=False):
    p = dict(DEFAULT, **MODES[mode]["p"], **(p or {}))
    m = MB.build(apply_mode(build_tree(p), mode, p))
    rs = RaySim(m)
    rs.solve_design(verbose=verbose)
    return p, m, rs


def objective_aberrations(m, rs, theta=10e-3):
    """Cs and Cc of the objective (sample -> SA aperture plane, object referred)."""
    zs, zi = m.sample.z, m.element("sa_aperture").z
    ab = rs.imaging_aberrations(zs, zi, theta, max_order=3)
    cc = rs.chromatic(zs, zi, theta, max_order=3)
    return ab["coef"].get("C30_a", float("nan")), cc["Cc"]


def fill_optics(mode, m, rs):
    """NXem_optical_system values that follow from the solved column (magnification, camera length,
    semi-convergence angle, Cs), as NeXus fields."""
    opt = m.tree["entry1"]["measurement"]["instrument"]["optics"]
    zs, zd = m.sample.z, m.detector("bm_ceta").z
    info = {}
    if mode == "tem":
        cs, cc = objective_aberrations(m, rs)
        M = rs.transfer(zs, zd)["M_kin"]
        mag = float(np.sqrt(abs(np.linalg.det(M[:2, :2]))))
        opt["magnification"] = q(round(mag, 1), "")
        info = dict(Cs_mm=cs * 1e3, Cc_mm=cc * 1e3, magnification=mag)
    else:
        M = rs.transfer(zs, zd)["M_can"]
        L = float(np.sqrt(abs(np.linalg.det(M[:2, 2:]))))
        opt["camera_length"] = q(round(L * 1e3, 1), "mm")
        info = dict(camera_length_mm=L * 1e3)
    if mode == "stem":
        pa = rs.probe_aberrations("c2_aperture", max_order=3, n_grid=9)
        opt["semi_convergence_angle"] = q(round(pa["alpha"] * 1e3, 3), "mrad")
        info.update(semi_angle_mrad=pa["alpha"] * 1e3, probe_Cs_mm=pa["coef"].get("C30_a", float("nan")) * 1e3)
    return info


HEADER = """# =====================================================================================
# Thermo Fisher Talos F200X (200 kV, uncorrected) - %(title)s
# Digital-twin configuration, NeXus NXem application definition with the EM base classes
# (NXem_instrument / NXebeam_column / NXelectromagnetic_lens / NXaperture / NXdeflector /
# NXsource / NXdetector / NXem_optical_system / NXsample), written as YAML for emtwin:
#   group = mapping with "@NX_class";  field = value  or  {value: ..., "@units": ...}
#   positions: NXtransformations chains (depends_on); column frame: origin = virtual source
#   of the X-FEG, +z = direction of electron travel.  emtwin extensions inside the elements:
#   optics_model (field model, excitation condition, hysteresis), geometry (drawing).
# Imperfection models (estimates):
#   * Jiles-Atherton hysteresis of the C1, C2, objective, diffraction, intermediate and projector
#     lens yokes (annealed soft iron Ms = 1.7e6 A/m, a = 200 A/m, k = 80 A/m)
#   * motorised C2 (50/70/150 um), objective (10/20/40 um) and SA (10/40/100/200 um) aperture
#     mechanisms: backlash, repeatability, drift per move, hole calibration error (NXpositioner)
# Same instrument as the AutoScript-controlled TEM Alignment Twin 3 (tem_twin3.fullsim uses
# these files for the optional full simulation).  Generated by nexus/make_talos_config.py.
# Solved with emtwin.RaySim: %(solved)s
# Element strengths are the solved values; emtwin re-solves them on loading.
# All positions, field widths, coil and yoke parameters are ESTIMATES.
# Objective (TEM): a single Glaser field gives Cs = 1.21 mm (twin 1.2 mm) but Cc = 2.2 mm
# (twin 1.4 mm); a measured or FEM field of the S-TWIN would give both.
# =====================================================================================
"""

if __name__ == "__main__":
    import time
    for mode in MODES:
        t0 = time.time()
        p, m, rs = design(mode)
        info = fill_optics(mode, m, rs)
        m.update_tree()
        out = os.path.join(HERE, "talos_f200x_%s.yaml" % mode)
        MB.save_tree(m.tree, out)
        solved = ", ".join("%s %.3g" % (k, v) for k, v in info.items())
        body = open(out).read()
        with open(out, "w") as f:
            f.write(HEADER % dict(title=MODES[mode]["title"], solved=solved) + body)
        MB.build(out)                                    # reads back
        print("%-12s %s  (%.0f s) -> %s" % (mode, solved, time.time() - t0, os.path.basename(out)))
