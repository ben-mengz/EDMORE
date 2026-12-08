"""
Multiscale specimens: a specimen is a JSON-serialisable spec dict and the stack of components built from it.

    sp = build({"type": "particles_on_support", "seed": 7,
                "support": {"kind": "lacey", "thickness_nm": 15},
                "particles": [{"material": "MgO", "shape": "cube", "size_nm": {"a": 20}, "size_cv": 0.25,
                               "number_per_um2": 8, "orientation": "facet"}]})
    sp.describe(); sp.truth(x0, y0, x1, y1)          # everything that is in a region (particles, grains, defects)

Specimen types (see build() and EXAMPLES):
    single_crystal        wedge (thin edge across about half the grid), ion-milled disc with perforation(s), or a
                          uniform film / flake; bending, dislocations, stacking faults, amorphous surface layers
    bicrystal             two crystals of different orientation (and material) glued face to face (epoxy layer of
                          given width) or bonded (glue_nm = 0), common wedge / ion-milled thickness
    particles_on_support  Cu grid (200 mesh), holey / lacey / quantifoil / continuous carbon (optionally with an
                          ultrathin layer), one or more particle populations (cubes, spheres, core-shell, needles,
                          rods, tubes, nanotubes, platelets, triangles, ...) from CIF files
    film_on_grid          a thin piece of material on the grid: amorphous (a-C, a-Si, a-Si3N4, metallic glass, with
                          optional nearly crystalline regions), polycrystalline (e.g. a high-entropy alloy) or a
                          single-crystal flake; tears / holes, thickness variation, bending
    powder                a composite powder on a support: several phases (CIFs), each with its fraction (by volume
                          or number), shape and size; optional agglomeration
    polycrystal           bulk polycrystal thinned to a wedge / ion-milled disc (or on a grid): phases with volume
                          fractions, log-normal grain size, texture, grain-boundary complexions, segregation

Coordinates: nm, specimen frame, origin at the centre of the 3 mm disc; z along the beam.
"""

import copy
import json
import math

import numpy as np

from . import components as C
from . import fields as fl
from . import geometry as geo
from .context import LayerOut, check
from .defects import DefectField
from .materials import material

UM = 1000.0


class Specimen:
    def __init__(self, spec, components, name=None, radius_nm=1.525e6, info=None):
        self.spec = spec
        self.components = components                    # in the order the beam meets them does not matter
        self.name = name or spec.get("name") or spec.get("type", "specimen")
        self.seed = int(spec.get("seed", 0))
        self.radius = radius_nm
        self.info = info or {}

    # ------------------------------------------------------------------ rendering
    def render_window(self, ctx):
        n = ctx.win.n
        psi = None
        outs = []
        for comp in self.components:
            check()
            o = comp.render(ctx)
            outs.append((comp, o))
            psi = C._mul(psi, o.psi)
        if psi is None:
            psi = np.ones((n, n), np.complex64)
        inc = None
        for k, (comp, o) in enumerate(outs):
            if o.inc is None:
                continue
            att = np.ones((n, n), np.float32)
            for j, (_, p) in enumerate(outs):
                if j != k and p.psi is not None:
                    att = att * np.abs(p.psi) ** 2
            inc = o.inc * att if inc is None else inc + o.inc * att
        cls = np.zeros((n, n), np.uint8)
        inst = np.zeros((n, n), np.int32)
        thick = np.zeros((n, n), np.float32)
        maps, objects = {}, []
        prio = {"amorphous": 0, "crystal": 1, "polycrystal": 1, "particles": 2, "grid": 3}
        for comp, o in sorted(outs, key=lambda co: prio.get(getattr(co[0], "kind", ""), 1)):
            if o.cls is not None:
                m = o.cls > 0
                cls[m] = o.cls[m]
                if o.inst is not None:
                    inst[m] = o.inst[m]
            if o.thick is not None:
                thick += o.thick
            for key, val in o.maps.items():
                if key.startswith("_"):
                    maps[key] = maps.get(key, 0) + val
                else:
                    maps[key] = val
            objects += o.objects
        return {"psi": psi.astype(np.complex64), "inc": inc, "cls": cls, "inst": inst, "thick": thick, "maps": maps,
                "objects": objects}

    # ------------------------------------------------------------------ ground truth
    def truth(self, x0, y0, x1, y1, grain_sampling=256):
        """Everything in the rectangle (specimen nm): particles (with size, shape, orientation), grains (phase,
        orientation, size), defects (dislocations, stacking faults), plus the specimen description."""
        out = {"region_nm": [x0, y0, x1, y1]}
        for comp in self.components:
            if isinstance(comp, C.Particles):
                out["particles"] = comp.particles(x0, y0, x1, y1)
            if isinstance(comp, C.Polycrystal):
                out["grains"] = comp.grains_in(x0, y0, x1, y1, n=grain_sampling)
            if isinstance(comp, C.CrystalDomains):
                ds = []
                for dom in comp.domains:
                    if dom.defects is None:
                        continue
                    for d in dom.defects.near(x0, y0, x1, y1, margin=0.0):
                        dd = d.describe()
                        dd["domain"] = dom.name
                        ds.append(dd)
                out["defects"] = ds
        return out

    def find_particles(self, x, y, radius_nm=5000.0, population=None, min_size_nm=0.0):
        """Particles within radius_nm of (x, y), nearest first (as dicts with position, size, orientation)."""
        out = []
        for comp in self.components:
            if isinstance(comp, C.Particles):
                for p in comp.in_rect(x - radius_nm, y - radius_nm, x + radius_nm, y + radius_nm):
                    d = math.hypot(p.x - x, p.y - y)
                    if d <= radius_nm and (population is None or p.pop.name == population or p.pop.idx == population) \
                            and p.extent >= min_size_nm:
                        out.append((d, p.describe()))
        return [p for _, p in sorted(out, key=lambda t: t[0])]

    def find_defects(self, x, y, radius_nm=5000.0):
        """Dislocations and stacking faults within radius_nm of (x, y), nearest first."""
        out = []
        for comp in self.components:
            if isinstance(comp, C.CrystalDomains):
                for dom in comp.domains:
                    if dom.defects is None:
                        continue
                    for d in dom.defects.near(x - radius_nm, y - radius_nm, x + radius_nm, y + radius_nm, margin=0):
                        dd = d.describe()
                        dd["domain"] = dom.name
                        out.append((math.hypot(dd["x_nm"] - x, dd["y_nm"] - y), dd))
        return [d for _, d in sorted(out, key=lambda t: t[0])]

    def thickness_at(self, x, y):
        """Total material thickness (nm) at specimen points (untilted)."""
        x, y = np.atleast_1d(np.asarray(x, float)), np.atleast_1d(np.asarray(y, float))
        t = np.zeros(x.shape)
        for comp in self.components:
            if isinstance(comp, C.AmorphousLayer):
                t += comp.thickness_fn(x, y, 1.0)
            elif isinstance(comp, (C.CrystalDomains, C.Polycrystal)):
                t += comp.thickness.thickness(x, y, 1.0)
            elif isinstance(comp, C.GridBars):
                t = np.where(comp.grid.bar_cover(x, y, 1.0) > 0.5, np.inf, t)
        return t

    def find_thickness(self, t_nm, x=0.0, y=0.0, radius_nm=50_000.0, tol=0.15, samples=20000):
        """A specimen point near (x, y) where the thickness is t_nm ± tol·t_nm (e.g. thin regions of a wedge)."""
        rng = np.random.default_rng(self.seed)
        r = radius_nm * np.sqrt(rng.random(samples))
        a = rng.random(samples) * 2 * math.pi
        X, Y = x + r * np.cos(a), y + r * np.sin(a)
        t = self.thickness_at(X, Y)
        ok = np.nonzero(np.abs(t - t_nm) <= tol * t_nm)[0]
        if not len(ok):
            return None
        k = ok[np.argmin(r[ok])]
        return float(X[k]), float(Y[k])

    def describe(self):
        return {"name": self.name, "seed": self.seed, "spec": self.spec, "components": [c.describe() for c in self.components],
                **self.info}

    def to_json(self):
        return json.dumps(self.spec)

    def __repr__(self):
        return "Specimen(%r, %d components)" % (self.name, len(self.components))


# ============================================================================================== builders
def _thickness_map(g, seed, default_kind="wedge"):
    g = dict(g or {})
    kind = g.pop("kind", default_kind)
    if "slope_nm_per_um" in g:
        g["slope"] = g.pop("slope_nm_per_um") / UM
    return geo.ThicknessMap(kind=kind, seed=seed, **g)


def _bending(b, seed, tag="bend", period=None):
    if not b:
        return None
    b = dict(b)
    return geo.Bending(seed=seed, rms_mrad=float(b.get("rms_mrad", 3.0)), length_um=float(b.get("length_um", 2.0)),
                       period=period, tag=tag)


def _grid(g, seed):
    if g is None or g is False:
        return None
    g = {} if g is True else dict(g)
    return geo.Grid(**g)


def _surface_layers(spec, thick_fn, seed, comps):
    """Amorphous surface layers (FIB damage, contamination) on a crystal: thickness on both surfaces."""
    sl = spec.get("surface_layer")
    if not sl:
        return
    mat = sl.get("material", {"amorphous": "C"})
    tl = float(sl.get("thickness_nm", 2.0))

    def tf(X, Y, px, thick_fn=thick_fn, tl=tl):
        t = thick_fn(X, Y, px)
        return np.where(t > 0.05, 2 * tl, 0.0) * np.clip(t / 0.5, 0, 1)
    comps.append(C.AmorphousLayer(mat, tf, seed=seed + 11, name="surface layer", cls="crystal", scale_nm=300.0, t_nominal=2 * tl, tag=3))


def single_crystal(spec):
    seed = int(spec.get("seed", 0))
    mat = material(spec.get("material", "Si"))
    th = _thickness_map(spec.get("thickness", {"kind": "wedge", "slope_nm_per_um": 40, "t_max": 300}), seed)
    bend = _bending(spec.get("bending", {"rms_mrad": 4.0, "length_um": 3.0}), seed)
    zone = spec.get("zone", [0, 0, 1])
    dom = C.CrystalDomain(mat, zone, spec.get("inplane_deg", 0.0), seed=seed, domain=0,
                          misorientation_mrad=spec.get("misorientation_mrad", (0.0, 0.0)))
    dd = spec.get("defects", {})
    if dd:
        dom.defects = DefectField(mat, dom.R_c, seed=seed, dislocation_density_per_um2=dd.get("dislocations_per_um2", 0.0),
                                  fault_density_per_um2=dd.get("stacking_faults_per_um2", 0.0),
                                  fault_radius_nm=tuple(dd.get("fault_radius_nm", (40.0, 250.0))),
                                  thickness=lambda X, Y: th.thickness(X, Y, 1.0), domain=0,
                                  character=tuple(dd.get("character", ("edge", "screw", "mixed"))))
    comps = [C.CrystalDomains([dom], th, bend, seed=seed, model=spec.get("model", "auto"))]
    _surface_layers(spec, th.thickness, seed, comps)
    g = _grid(spec.get("grid"), seed)
    if g is not None:
        comps.append(C.GridBars(g))
    return Specimen(spec, comps, name=spec.get("name", "%s single crystal [%s]" % (mat.name, "".join(str(v) for v in zone))))


def bicrystal(spec):
    seed = int(spec.get("seed", 0))
    th = _thickness_map(spec.get("thickness", {"kind": "ion_milled", "slope_nm_per_um": 40, "t_max": 300}), seed)
    bend = _bending(spec.get("bending", {"rms_mrad": 3.0, "length_um": 3.0}), seed)
    it = spec.get("interface", {})
    ang = math.radians(it.get("angle_deg", 90.0))           # direction of the interface line
    off = np.array(it.get("offset_um", (0.0, 0.0))) * UM
    nrm = np.array([-math.sin(ang), math.cos(ang)])            # normal of the interface (towards crystal A)
    glue = float(it.get("glue_nm", 50.0))
    rough = fl.MultiField(seed, "interface-rough", [2 * UM, 0.4 * UM], [it.get("roughness_nm", 8.0), it.get("roughness_nm", 8.0) / 3])

    def side(X, Y):
        return (X - off[0]) * nrm[0] + (Y - off[1]) * nrm[1] + rough(X, Y)

    A, B = spec.get("a", {}), spec.get("b", {})
    domA = C.CrystalDomain(A.get("material", "Si"), A.get("zone", [1, 1, 0]), A.get("inplane_deg", 0.0), seed=seed, domain=0,
                           region=lambda X, Y: side(X, Y) - glue / 2, name="A: %s" % A.get("material", "Si"))
    domB = C.CrystalDomain(B.get("material", A.get("material", "Si")), B.get("zone", [0, 0, 1]), B.get("inplane_deg", 17.0), seed=seed,
                           domain=1, region=lambda X, Y: -side(X, Y) - glue / 2, name="B: %s" % B.get("material", A.get("material", "Si")))
    for dom, dd in ((domA, A.get("defects")), (domB, B.get("defects"))):
        if dd:
            dom.defects = DefectField(dom.mat, dom.R_c, seed=seed + dom.domain, dislocation_density_per_um2=dd.get("dislocations_per_um2", 0.0),
                                      fault_density_per_um2=dd.get("stacking_faults_per_um2", 0.0),
                                      thickness=lambda X, Y: th.thickness(X, Y, 1.0), domain=dom.domain)
    glue_layer = None
    if glue > 0:
        gm = it.get("glue_material", {"amorphous": "epoxy"})
        layer = C.AmorphousLayer(gm, lambda X, Y, px: th.thickness(X, Y, px), seed=seed + 5, name="glue", cls="interface",
                                 scale_nm=300.0, t_nominal=50.0, tag=5)
        glue_layer = (layer, lambda X, Y: glue / 2 - np.abs(side(X, Y)))
    comps = [C.CrystalDomains([domA, domB], th, bend, seed=seed, model=spec.get("model", "auto"), glue=glue_layer)]
    _surface_layers(spec, th.thickness, seed, comps)
    g = _grid(spec.get("grid"), seed)
    if g is not None:
        comps.append(C.GridBars(g))
    return Specimen(spec, comps, name=spec.get("name", "bicrystal %s / %s" % (domA.name, domB.name)))


def _support(spec, seed):
    s = dict(spec.get("support", {"kind": "holey"}) or {"kind": "continuous"})
    mat = s.pop("material", {"amorphous": "C"})
    kind = s.pop("kind", "holey")
    for k in ("hole_d_um",):
        if k in s and not isinstance(s[k], (list, tuple)):
            s[k] = (s[k], s[k])
    sup = geo.Support(kind=kind, seed=seed, **s)
    return sup, mat


def particles_on_support(spec):
    seed = int(spec.get("seed", 0))
    grid = _grid(spec.get("grid", {"mesh": 200}), seed)
    sup, smat = _support(spec, seed)
    feat = {"holey": sup.dmin / 2, "quantifoil": sup.dmax / 2, "lacey": None,             # strand coverage is analytic (Support.cover)
            "continuous": None}[sup.kind]
    comps = [C.AmorphousLayer(smat, sup.thickness, seed=seed, name="support (%s)" % sup.kind, cls="film", scale_nm=150.0,
                              t_nominal=sup.t0, tag=1, feature_nm=feat, mean_fn=sup.mean_thickness, cell_nm=sup.feature_scale() or None,
                              geom=sup)]
    pops = spec.get("particles", [])
    if pops:
        comps.append(C.Particles(pops, support=sup, grid=grid, seed=seed))
    if grid is not None:
        comps.append(C.GridBars(grid))
    sp = Specimen(spec, comps, name=spec.get("name", "particles on %s carbon" % sup.kind))
    sp.info["support"] = sup.describe()
    return sp


def film_on_grid(spec):
    seed = int(spec.get("seed", 0))
    grid = _grid(spec.get("grid", {"mesh": 200}), seed)
    f = dict(spec.get("film", {}))
    structure = f.get("structure", "amorphous")
    th = _thickness_map(dict({"kind": "film", "t0": f.get("thickness_nm", 30.0), "hole_density": f.get("tears", 0.15),
                              "hole_d_um": f.get("tear_d_um", (1.0, 8.0)), "variation": f.get("thickness_rms", 0.08)},
                             **f.get("thickness", {})), seed, "film")
    comps = []
    if structure == "amorphous":
        cr = f.get("crystallites")
        comps.append(C.AmorphousLayer(f.get("material", {"amorphous": "Si3N4"}), th.thickness, seed=seed, name="amorphous film",
                                      cls="film", scale_nm=300.0, crystallites=cr, t_nominal=th.t0, tag=2, geom=th))
    elif structure == "polycrystal":
        grains = C.Grains(seed, f.get("grain_size_nm", 40.0), f.get("size_cv", 0.35), phases=f.get("phases", [(f.get("material", "HEA"), 1.0)]),
                          texture=f.get("texture"))
        comps.append(C.Polycrystal(grains, th, _bending(f.get("bending", {"rms_mrad": 6.0, "length_um": 1.0}), seed),
                                   complexion=f.get("complexion"), segregation=f.get("segregation"), seed=seed))
    elif structure in ("crystal", "single_crystal", "flake"):
        dom = C.CrystalDomain(f.get("material", "MoS2"), f.get("zone", [0, 0, 1]), f.get("inplane_deg", 0.0), seed=seed)
        comps.append(C.CrystalDomains([dom], th, _bending(f.get("bending", {"rms_mrad": 8.0, "length_um": 1.5}), seed), seed=seed))
    else:
        raise ValueError("film structure must be amorphous, polycrystal or crystal")
    if grid is not None:
        comps.append(C.GridBars(grid))
    return Specimen(spec, comps, name=spec.get("name", "%s film on grid" % structure))


def polycrystal(spec):
    seed = int(spec.get("seed", 0))
    th = _thickness_map(spec.get("thickness", {"kind": "ion_milled", "slope_nm_per_um": 30, "t_max": 250}), seed)
    tiling = spec.get("tiling", "global")
    period = float(spec.get("tile_nm", 0)) if tiling == "periodic" else None
    grains = C.Grains(seed, spec.get("grain_size_nm", 60.0), spec.get("size_cv", 0.4), phases=spec.get("phases", [("Fe_bcc", 1.0)]),
                      texture=spec.get("texture"), period=period)
    comps = [C.Polycrystal(grains, th, _bending(spec.get("bending", {"rms_mrad": 8.0, "length_um": 1.0}), seed, period=period),
                           complexion=spec.get("complexion"), segregation=spec.get("segregation"), seed=seed)]
    _surface_layers(spec, th.thickness, seed, comps)
    g = _grid(spec.get("grid"), seed)
    if g is not None:
        comps.append(C.GridBars(g))
    return Specimen(spec, comps, name=spec.get("name", "polycrystal (%s)" % ", ".join(m.name for m, _ in grains.phases)))


def particle_size(shape, size_nm, aspect=None):
    """Size dict of a particle shape from one characteristic size (nm) and, for elongated or flat shapes, an aspect
    ratio (rod / needle / tube / nanotube: length / diameter; platelet / triangle / disc: diameter / thickness)."""
    if isinstance(size_nm, dict):
        return dict(size_nm)
    d = float(size_nm)
    if shape in ("cube", "octahedron", "cuboctahedron", "truncated_octahedron"):
        return {"a": d}
    if shape == "cuboid":
        return {"a": d, "b": d, "c": d * (aspect or 1.0)}
    if shape == "ellipsoid":
        return {"a": d, "b": d, "c": d / (aspect or 1.0)}
    if shape in ("rod", "needle"):
        return {"d": d, "L": d * (aspect or 8.0)}
    if shape == "tube":
        return {"d": d, "d_inner": 0.5 * d, "L": d * (aspect or 8.0)}
    if shape == "nanotube":
        return {"d": d, "walls": max(1, int(d / 1.5)), "L": d * (aspect or 100.0)}
    if shape in ("platelet", "triangle", "disc"):
        return {"d": d, "t": d / (aspect or 6.0)}
    if shape == "core_shell":
        return {"d": d, "shell": d / 6}
    return {"d": d}


def powder(spec):
    """A powder of several phases dispersed on a support: a composite of crystalline phases, each from a CIF (or a
    built-in material), with its own fraction, shape and size.

    phases          [[material, fraction], ...] or [{"material": ..., "fraction": f, "shape": ..., "size_nm": ...,
                    "aspect": ..., "size_cv": ..., "orientation": ...}, ...]
    fraction_basis  "volume" (default: the fractions are volume / mass-free fractions of the powder) or "number"
    number_per_um2  particles per µm² of the grid area, all phases together
    shape, size_nm, aspect, size_cv, orientation, clustering   defaults for the phases (clustering > 0: each phase
                    forms agglomerates)
    support         as for particles_on_support (holey / lacey / quantifoil / continuous)"""
    phases = []
    for ph in spec.get("phases", []):
        if not isinstance(ph, dict):
            ph = {"material": ph[0], "fraction": ph[1] if len(ph) > 1 else 1.0}
        phases.append(ph)
    if not phases:
        raise ValueError("a powder needs at least one phase")
    pops = []
    for ph in phases:
        shape = ph.get("shape", spec.get("shape", "sphere"))
        size = particle_size(shape, ph.get("size_nm", spec.get("size_nm", 20.0)), ph.get("aspect", spec.get("aspect")))
        pops.append({"material": ph["material"], "shape": shape, "size_nm": size,
                     "size_cv": ph.get("size_cv", spec.get("size_cv", 0.3)),
                     "orientation": ph.get("orientation", spec.get("orientation", "random")),
                     "clustering": ph.get("clustering", spec.get("clustering", 0.0)),
                     "over_holes": ph.get("over_holes", shape in ("needle", "rod", "tube", "nanotube", "platelet", "triangle", "disc")),
                     **({"name": ph["name"]} if "name" in ph else {})})
    f = np.array([max(0.0, float(ph.get("fraction", 1.0))) for ph in phases])
    if f.sum() <= 0:
        raise ValueError("the phase fractions must not all be zero")
    if spec.get("fraction_basis", "volume") == "volume":
        vol = np.array([S_volume(p["shape"], p["size_nm"]) * math.exp(3 * p["size_cv"] ** 2) for p in pops])
        f = f / vol
    f = f / f.sum()
    ntot = float(spec.get("number_per_um2", 20.0))
    for p, fi in zip(pops, f):
        p["number_per_um2"] = ntot * float(fi)
    sub = dict(spec, type="particles_on_support", particles=pops)
    sp = particles_on_support(sub)
    sp.spec = spec
    if "name" not in spec:
        sp.name = "powder: " + " + ".join(_mat_name(ph["material"]) for ph in phases)
    return sp


def S_volume(shape, size):
    from .structures import shape_volume
    if shape == "nanotube":
        return size["L"] * math.pi * size["d"] * 0.34 * size.get("walls", 1)
    return shape_volume(shape, size)


def _mat_name(m):
    if isinstance(m, dict):
        return str(m.get("name") or m.get("cif") or m.get("amorphous") or "phase")
    return str(m)


BUILDERS = {"powder": powder, "single_crystal": single_crystal, "bicrystal": bicrystal, "particles_on_support": particles_on_support,
            "film_on_grid": film_on_grid, "polycrystal": polycrystal}


def build(spec):
    """Specimen from a spec dict (or the name of one of the EXAMPLES, or a JSON string)."""
    if isinstance(spec, str):
        spec = copy.deepcopy(EXAMPLES[spec]) if spec in EXAMPLES else json.loads(spec)
    spec = copy.deepcopy(spec)
    t = spec.get("type")
    if t not in BUILDERS:
        raise ValueError("specimen type must be one of %s" % ", ".join(BUILDERS))
    return BUILDERS[t](spec)


# ============================================================================================== examples
EXAMPLES = {
    "Au_on_holey_carbon": {
        "type": "particles_on_support", "seed": 1, "name": "Au nanoparticles on holey carbon (200 mesh Cu)",
        "support": {"kind": "holey", "thickness_nm": 20},
        "particles": [{"material": "Au", "shape": "sphere", "size_nm": {"d": 8}, "size_cv": 0.3, "number_per_um2": 60,
                       "orientation": "random"}]},
    "MgO_cubes_on_lacey": {
        "type": "particles_on_support", "seed": 2, "name": "MgO cubes on lacey carbon",
        "support": {"kind": "lacey", "thickness_nm": 40, "hole_um": 1.0, "strand_nm": 40, "filled_fraction": 0.04},
        "particles": [{"material": "MgO", "shape": "cube", "size_nm": {"a": 25}, "size_cv": 0.35, "number_per_um2": 6,
                       "orientation": "facet", "tilt_sd_deg": 2.0}]},
    "MgO_small_cubes": {
        "type": "particles_on_support", "seed": 8, "name": "small MgO cubes (at most 20 nm) on thin lacey carbon",
        "support": {"kind": "lacey", "thickness_nm": 8, "hole_um": 1.0, "strand_nm": 40, "filled_fraction": 0.04},
        "particles": [{"material": "MgO", "shape": "cube", "size_nm": {"a": 14}, "size_cv": 0.25, "size_max_nm": 20,
                       "number_per_um2": 6, "orientation": "facet", "tilt_sd_deg": 2.0}]},
    "FeOx_core_shell": {
        "type": "particles_on_support", "seed": 3, "name": "Fe2O3/FeO core-shell particles on holey carbon",
        "support": {"kind": "holey", "thickness_nm": 15},
        "particles": [{"shape": "core_shell", "core": "Fe2O3", "shell": "FeO", "size_nm": {"d": 16, "shell": 3},
                       "size_cv": 0.2, "number_per_um2": 25, "orientation": "random"}]},
    "nanotubes_on_lacey": {
        "type": "particles_on_support", "seed": 4, "name": "multi-wall carbon nanotubes on lacey carbon",
        "support": {"kind": "lacey", "thickness_nm": 30},
        "particles": [{"material": "graphite", "shape": "nanotube", "size_nm": {"d": 3.0, "walls": 4, "L": 600}, "size_cv": 0.25,
                       "number_per_um2": 1.5, "orientation": "flat", "over_holes": True}]},
    "needles_on_holey": {
        "type": "particles_on_support", "seed": 5, "name": "ZnO needles on holey carbon (use a crocidolite / chrysotile CIF from COD for asbestos)",
        "support": {"kind": "holey", "thickness_nm": 20},
        "particles": [{"material": "ZnO", "shape": "needle", "size_nm": {"d": 25, "L": 900}, "size_cv": 0.3, "number_per_um2": 0.8,
                       "orientation": "flat", "over_holes": True}]},
    "Ag_nanoprisms": {
        "type": "particles_on_support", "seed": 6, "name": "Ag nanoprisms and hBN flakes on ultrathin carbon / lacey",
        "support": {"kind": "lacey", "thickness_nm": 30, "ultrathin_nm": 3},
        "particles": [{"material": "Ag", "shape": "triangle", "size_nm": {"d": 60, "t": 8}, "size_cv": 0.25, "number_per_um2": 3,
                       "orientation": "flat", "axis_uvw": [1, 1, 1], "over_holes": True},
                      {"material": "hBN", "shape": "platelet", "size_nm": {"d": 300, "t": 3}, "size_cv": 0.4, "number_per_um2": 0.4,
                       "orientation": "flat", "over_holes": True}]},
    "MgO_Au_ZnO_powder": {
        "type": "powder", "seed": 7, "name": "composite powder: MgO cubes + Au spheres + ZnO rods on holey carbon",
        "support": {"kind": "holey", "thickness_nm": 20}, "number_per_um2": 40, "fraction_basis": "number",
        "phases": [{"material": "MgO", "fraction": 0.4, "shape": "cube", "size_nm": 30, "orientation": "facet"},
                   {"material": "Au", "fraction": 0.3, "shape": "sphere", "size_nm": 10},
                   {"material": "ZnO", "fraction": 0.3, "shape": "rod", "size_nm": 15, "aspect": 5}]},
    "Si_wedge_dislocations": {
        "type": "single_crystal", "seed": 10, "name": "Si [110] wedge with dislocations and stacking faults",
        "material": "Si", "zone": [1, 1, 0], "inplane_deg": 10,
        "thickness": {"kind": "wedge", "slope_nm_per_um": 60, "t_max": 400, "edge_um": [0, 0], "edge_dir_deg": 0},
        "bending": {"rms_mrad": 5.0, "length_um": 3.0},
        "defects": {"dislocations_per_um2": 2.0, "stacking_faults_per_um2": 0.5},
        "surface_layer": {"material": {"amorphous": "Si"}, "thickness_nm": 1.5}},
    "SrTiO3_ion_milled": {
        "type": "single_crystal", "seed": 11, "name": "SrTiO3 [001] ion-milled disc",
        "material": "SrTiO3", "zone": [0, 0, 1],
        "thickness": {"kind": "ion_milled", "slope_nm_per_um": 30, "t_max": 300, "holes": 2, "hole_radius_um": [4, 12], "spread_um": 30},
        "bending": {"rms_mrad": 3.0, "length_um": 4.0}, "defects": {"dislocations_per_um2": 0.5}},
    "Si_bicrystal_glued": {
        "type": "bicrystal", "seed": 12, "name": "Si [110] / Si [001] glued face to face (epoxy)",
        "a": {"material": "Si", "zone": [1, 1, 0]}, "b": {"material": "Si", "zone": [0, 0, 1], "inplane_deg": 20},
        "interface": {"angle_deg": 90, "offset_um": [0, 0], "glue_nm": 40},
        "thickness": {"kind": "wedge", "slope_nm_per_um": 50, "t_max": 300, "edge_dir_deg": 90}},
    "aSiN_membrane": {
        "type": "film_on_grid", "seed": 20, "name": "amorphous Si3N4 film on a Cu grid",
        "film": {"structure": "amorphous", "material": {"amorphous": "Si3N4"}, "thickness_nm": 20, "tears": 0.05}},
    "aC_nanocrystalline": {
        "type": "film_on_grid", "seed": 21, "name": "amorphous carbon with nearly crystalline (graphitic) regions",
        "film": {"structure": "amorphous", "material": {"amorphous": "C"}, "thickness_nm": 8,
                 "crystallites": {"material": "graphite", "fraction": 0.08, "d_nm": [1.0, 2.5]}}},
    "metallic_glass": {
        "type": "film_on_grid", "seed": 22, "name": "Cu50Zr50 metallic glass foil",
        "film": {"structure": "amorphous", "material": {"amorphous": "CuZr"}, "thickness_nm": 25, "tears": 0.1}},
    "HEA_film": {
        "type": "film_on_grid", "seed": 23, "name": "CrMnFeCoNi high-entropy alloy film (polycrystalline)",
        "film": {"structure": "polycrystal", "material": "HEA", "thickness_nm": 40, "grain_size_nm": 60, "size_cv": 0.4,
                 "bending": {"rms_mrad": 8, "length_um": 1.0}}},
    "Si3N4_ceramic_IGF": {
        "type": "polycrystal", "seed": 30, "name": "β-Si3N4 / Al2O3 ceramic with amorphous intergranular films",
        "phases": [["Si3N4_beta", 0.8], ["Al2O3", 0.2]], "grain_size_nm": 150, "size_cv": 0.5,
        "complexion": {"material": {"amorphous": "SiO2"}, "width_nm": 1.0},
        "thickness": {"kind": "ion_milled", "slope_nm_per_um": 30, "t_max": 250}},
    "steel_P_segregation": {
        "type": "polycrystal", "seed": 31, "name": "ferritic steel with P segregation at grain boundaries",
        "phases": [["Fe_bcc", 1.0]], "grain_size_nm": 250, "size_cv": 0.4,
        "segregation": {"element": "P", "replaces": "Fe", "fraction": 0.3, "width_nm": 0.6, "delta_V0": 6.0},
        "bending": {"rms_mrad": 12, "length_um": 0.8},
        "thickness": {"kind": "ion_milled", "slope_nm_per_um": 25, "t_max": 250}},
}
