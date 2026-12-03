"""
Sample (twin only): load a different specimen into the digital twin.

The twin models a weak-phase specimen: phase = sigma(E) * V0 * t (V0 = mean inner potential, t = projected
thickness; Kirkland ch. 5) and absorption exp(-mu t). Polycrystalline particles give Debye rings; a single-crystal
film gives Bragg spots and lattice fringes. Ring and spot positions come from the lattice (d = a / sqrt(h²+k²+l²)
for cubic crystals) and their strengths from the kinematic structure factor |F(hkl)|² with an approximate
electron form factor. Add your own material to MATERIALS, or write a new Sample function (New function -> Sample).
"""
import itertools
import math

import numpy as np

from tem_twin3.workbench import function, Param

# lattice constant a (nm), structure, atomic numbers, mean inner potential V0 (V)
MATERIALS = {
    "Au": dict(a=0.40782, structure="fcc", Z=[79], V0=28.0),
    "Ag": dict(a=0.40853, structure="fcc", Z=[47], V0=20.7),
    "Pt": dict(a=0.39242, structure="fcc", Z=[78], V0=30.0),
    "Pd": dict(a=0.38907, structure="fcc", Z=[46], V0=24.0),
    "Cu": dict(a=0.36149, structure="fcc", Z=[29], V0=23.5),
    "Ni": dict(a=0.35240, structure="fcc", Z=[28], V0=22.0),
    "Al": dict(a=0.40495, structure="fcc", Z=[13], V0=13.0),
    "Fe (bcc)": dict(a=0.28665, structure="bcc", Z=[26], V0=21.0),
    "W": dict(a=0.31652, structure="bcc", Z=[74], V0=30.0),
    "Si": dict(a=0.54310, structure="diamond", Z=[14], V0=12.6),
    "Ge": dict(a=0.56579, structure="diamond", Z=[32], V0=14.7),
    "MgO": dict(a=0.42112, structure="rocksalt", Z=[12, 8], V0=13.0),
    "NaCl": dict(a=0.56402, structure="rocksalt", Z=[11, 17], V0=8.0),
    "CeO2": dict(a=0.54110, structure="fluorite", Z=[58, 8], V0=17.0),
    "ZrO2 (cubic)": dict(a=0.50900, structure="fluorite", Z=[40, 8], V0=16.0),
}

_FCC = [(0, 0, 0), (0, .5, .5), (.5, 0, .5), (.5, .5, 0)]
BASES = {   # list of (fractional position, index into Z)
    "fcc": [(p, 0) for p in _FCC],
    "bcc": [((0, 0, 0), 0), ((.5, .5, .5), 0)],
    "diamond": [(p, 0) for p in _FCC] + [((p[0] + .25, p[1] + .25, p[2] + .25), 0) for p in _FCC],
    "rocksalt": [(p, 0) for p in _FCC] + [((p[0] + .5, p[1], p[2]), 1) for p in _FCC],
    "fluorite": [(p, 0) for p in _FCC] + [((p[0] + q, p[1] + q, p[2] + q), 1) for p in _FCC for q in (.25, .75)],
}


def form_factor(Z, s):
    """Approximate electron scattering factor (arbitrary units) at s = 1/(2d) in 1/nm: f ~ Z^0.75 exp(-0.05 s²)."""
    return Z ** 0.75 * math.exp(-0.05 * s * s)


def structure_factor(mat, hkl):
    s = 1 / (2 * mat["a"] / math.sqrt(sum(h * h for h in hkl)))
    F = 0j
    for pos, zi in BASES[mat["structure"]]:
        F += form_factor(mat["Z"][zi], s) * np.exp(2j * math.pi * sum(h * x for h, x in zip(hkl, pos)))
    return F


def rings(mat, d_min=0.1, n_max=8):
    """Debye rings of a polycrystal: [{d (nm), I (relative)}], I ~ multiplicity x |F|² / g (kinematic)."""
    fam = {}
    r = int(math.ceil(mat["a"] / d_min)) + 1
    for hkl in itertools.product(range(-r, r + 1), repeat=3):
        n2 = sum(h * h for h in hkl)
        if n2 == 0:
            continue
        d = mat["a"] / math.sqrt(n2)
        if d < d_min:
            continue
        F = structure_factor(mat, hkl)
        if abs(F) < 1e-3:
            continue
        key = tuple(sorted(abs(h) for h in hkl))
        e = fam.setdefault(key, {"d": d, "I": 0.0, "hkl": "".join(str(h) for h in sorted((abs(h) for h in hkl), reverse=True))})
        e["I"] += abs(F) ** 2 * d                   # summed over the family = multiplicity x |F|², divided by g = 1/d
    out = sorted(fam.values(), key=lambda e: -e["d"])[:n_max]
    top = max(e["I"] for e in out)
    for e in out:
        e["I"] = round(float(e["I"] / top), 4)
        e["d"] = round(e["d"], 5)
    return out


def _min_angle(mat, f1, f2):
    """Smallest angle (deg) between members of two {hkl} families."""
    best = 90.0
    for a in set(itertools.permutations(f1)):
        for sa in itertools.product((1, -1), repeat=3):
            v1 = np.array(a) * sa
            for b in set(itertools.permutations(f2)):
                for sb in itertools.product((1, -1), repeat=3):
                    v2 = np.array(b) * sb
                    c = abs(v1 @ v2) / (np.linalg.norm(v1) * np.linalg.norm(v2))
                    ang = math.degrees(math.acos(min(1, c)))
                    if 1 < ang < best:
                        best = ang
    return best


def zone_fringes(mat, zone, d_min=0.11, n_max=6):
    """Reflections of a crystal viewed along a zone axis [uvw]: [{d, amp_per_nm, ang (deg in plane), hkl}].
    Fourier coefficient of the potential V_g = V0 |F(g)| / F(0) (V0 = mean inner potential = V at g = 0); a +-g pair
    gives 2 V_g cos(2 pi g.r), i.e. a phase of 2 sigma V_g per nm (sigma = 0.00729 rad/(V nm) at 200 kV)."""
    u = np.array(zone, float)
    u /= np.linalg.norm(u)
    e1 = np.cross(u, [0, 0, 1] if abs(u[2]) < 0.9 else [1, 0, 0])
    e1 /= np.linalg.norm(e1)
    e2 = np.cross(u, e1)
    r = int(math.ceil(mat["a"] / d_min)) + 1
    found = {}
    for hkl in itertools.product(range(-r, r + 1), repeat=3):
        if hkl == (0, 0, 0) or abs(np.dot(hkl, zone)) > 1e-9:
            continue
        d = mat["a"] / math.sqrt(sum(h * h for h in hkl))
        if d < d_min:
            continue
        F = abs(structure_factor(mat, hkl))
        if F < 1e-3:
            continue
        g = np.array(hkl, float)
        ang = math.degrees(math.atan2(g @ e2, g @ e1)) % 180          # +g and -g give the same fringe
        key = (round(d, 4), round(ang, 1))
        found[key] = {"d": round(d, 5), "F": F, "ang": round(ang, 2), "hkl": "".join(str(h) for h in hkl)}
    out = sorted(found.values(), key=lambda e: (-e["F"] * e["d"], -e["d"]))[:n_max]
    F0 = abs(structure_factor(mat, (1e-9, 0, 0)))                     # ~ F(g -> 0)
    return [{"d": e["d"], "amp_per_nm": round(float(2 * 0.00729 * mat["V0"] * e["F"] / F0), 4), "ang": e["ang"],
             "hkl": e["hkl"]} for e in out]


def particle_spec(material, d_min, d_max, coverage, film_nm):
    mat = MATERIALS[material]
    rg = rings(mat)
    f1 = tuple(sorted((int(c) for c in rg[0]["hkl"]), reverse=True))
    fr = [{"d": rg[0]["d"], "amp": 0.5, "ang": 0}]
    if len(rg) > 1:
        f2 = tuple(sorted((int(c) for c in rg[1]["hkl"]), reverse=True))
        fr.append({"d": rg[1]["d"], "amp": 0.35, "ang": round(_min_angle(mat, f1, f2), 2)})
    return {
        "name": "%s nanoparticles on carbon" % material,
        "film": {"type": "amorphous", "name": "amorphous carbon", "thickness_nm": film_nm, "V0": 9,
                 "absorb_per_nm": 0.009, "holes": 0.78},
        "particles": {"name": material, "V0": mat["V0"], "absorb_per_nm": round(0.045 * (mat["V0"] / 28) ** 1.5, 4),
                      "scatter": round(mat["V0"] / 28, 3), "d_min_nm": d_min, "d_max_nm": d_max, "coverage": coverage,
                      "zone_fraction": 0.7, "fringes": fr, "rings": [{"d": r["d"], "I": r["I"]} for r in rg]},
    }


@function("Sample", "Nanoparticles on carbon", twin_only=True,
          material=Param("Au", choices=list(MATERIALS)),
          d_min_nm=Param(6.0, 1, 100, unit="nm", help="smallest particle diameter"),
          d_max_nm=Param(19.0, 1, 200, unit="nm", help="largest particle diameter"),
          coverage=Param(0.5, 0.05, 0.95, step=0.05, help="fraction of the film area with particles (roughly)"),
          film_nm=Param(20.0, 2, 100, unit="nm", help="carbon support thickness"))
def nanoparticles(ctx, material="Au", d_min_nm=6.0, d_max_nm=19.0, coverage=0.5, film_nm=20.0):
    """Polycrystalline nanoparticles of a cubic material on holey amorphous carbon. Ring d-spacings and intensities
    are computed from the crystal structure; particles on a zone axis show the two strongest fringe sets."""
    spec = particle_spec(material, d_min_nm, max(d_max_nm, d_min_nm), coverage, film_nm)
    ctx.table([{"hkl": r["hkl"], "d (nm)": r["d"], "I": r["I"]} for r in rings(MATERIALS[material])], "Debye rings")
    s = ctx.twin_sample(spec)
    return {"loaded": s["name"]}


@function("Sample", "Single-crystal film", twin_only=True,
          material=Param("Si", choices=list(MATERIALS)),
          zone=Param("110", choices=["100", "110", "111", "211", "310"], help="zone axis [uvw] along the beam"),
          thickness_nm=Param(30.0, 2, 300, unit="nm", help="thickness at x = 0"),
          wedge_nm_per_um=Param(20.0, 0, 200, unit="nm/µm", help="thickness gradient along x (FIB lamella wedge): thickness fringes"),
          rotation_deg=Param(0.0, -180, 180, unit="deg", help="in-plane rotation"),
          misorientation_mrad=Param(0.0, -50, 50, unit="mrad", help="crystal tilted off the zone axis (along y); tilt the stage back"))
def crystal_film(ctx, material="Si", zone="110", thickness_nm=30.0, wedge_nm_per_um=20.0, rotation_deg=0.0,
                 misorientation_mrad=0.0):
    """A single-crystal film (e.g. a FIB lamella) near a zone axis. The twin images it by multislice: dynamical
    diffraction (spot intensities change with thickness and tilt, Laue circle), thickness fringes in bright field
    with a small objective aperture, and HRTEM lattice images that change with thickness and tilt."""
    mat = MATERIALS[material]
    z = [int(c) for c in zone]
    fr = zone_fringes(mat, z)
    ctx.table([{"hkl": f["hkl"], "d (nm)": f["d"], "angle (deg)": f["ang"], "2σV_g (rad/nm)": f["amp_per_nm"]} for f in fr],
              "reflections in [%s]" % zone)
    spec = {"name": "%s [%s] crystal, %g nm" % (material, zone, thickness_nm), "grid": False,
            "film": {"type": "crystal", "name": "%s [%s]" % (material, zone), "thickness_nm": thickness_nm,
                     "V0": mat["V0"], "absorb_per_nm": round(0.045 * (mat["V0"] / 28) ** 1.5 / 2, 4), "holes": 0.0,
                     "wedge_nm_per_um": wedge_nm_per_um, "slice_nm": 0.2, "misorient_mrad": {"x": 0, "y": misorientation_mrad},
                     "orientation_deg": rotation_deg,
                     "fringes": [{"d": f["d"], "amp": round(f["amp_per_nm"] * thickness_nm, 4), "ang": f["ang"]} for f in fr]},
            "particles": None}
    s = ctx.twin_sample(spec)
    return {"loaded": s["name"]}


@function("Sample", "Amorphous film", twin_only=True,
          kind=Param("carbon", choices=["carbon", "silicon nitride", "silicon oxide"]),
          thickness_nm=Param(20.0, 2, 200, unit="nm"), holes=Param(True))
def amorphous_film(ctx, kind="carbon", thickness_nm=20.0, holes=True):
    """Amorphous support film only (ideal for objective astigmatism and Thon-ring work)."""
    V0 = {"carbon": 9.0, "silicon nitride": 15.0, "silicon oxide": 11.0}[kind]
    spec = {"name": "%s film, %g nm" % (kind, thickness_nm),
            "film": {"type": "amorphous", "name": "amorphous " + kind, "thickness_nm": thickness_nm, "V0": V0,
                     "absorb_per_nm": round(0.009 * V0 / 9, 4), "holes": 0.78 if holes else 0.0},
            "particles": None}
    return {"loaded": ctx.twin_sample(spec)["name"]}


@function("Sample", "Default sample (Au on holey carbon)", twin_only=True)
def default_sample(ctx):
    """Restore the twin's standard specimen: Au nanoparticles on holey amorphous carbon on a Cu grid."""
    return {"loaded": ctx.twin_sample("default")["name"]}


@function("Sample", "Current sample", twin_only=True)
def current_sample(ctx):
    """Show the specimen description the twin is using."""
    s = ctx.twin_sample()
    ctx.text(__import__("json").dumps(s, indent=2), "sample description (JSON)")
    return {"name": s["name"]}
