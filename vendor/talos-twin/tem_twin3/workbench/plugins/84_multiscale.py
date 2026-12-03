"""
Multiscale specimens (tem_twin3/multiscale): composite samples that look like a whole 3 mm TEM specimen - grids with
holey / lacey carbon and nanoparticles, wedge or ion-milled single crystals with dislocations, glued bicrystals,
amorphous and polycrystalline films, ceramics with grain-boundary films - imaged by the server for the twin's live
optics.  The same from any AutoScript script:

    cfg = microscope.service.autoscript.server.configuration
    cfg.get_value("twin.msample=MgO_cubes_on_lacey")        # an example (twin.mexamples lists them) or a JSON spec
    cfg.get_value("twin.mtruth")                             # ground truth of the last image
    cfg.get_value("twin.msample=off")
"""
import base64
import json

import numpy as np

from tem_twin3.workbench import function, Param


def _examples(ctx=None):
    try:
        from tem_twin3.multiscale import EXAMPLES
        return sorted(EXAMPLES)
    except Exception:
        return ["Au_on_holey_carbon"]


@function("Sample", "Multiscale specimen", twin_only=True,
          example=Param("MgO_cubes_on_lacey", choices=_examples, help="example specimen (ignored when a JSON spec is given)"),
          spec_json=Param("", kind="text", help="optional specimen spec (JSON), see tem_twin3/multiscale/specimen.py"),
          seed=Param(-1, -1, 2**31 - 1, help="-1: the example's seed; any other value gives a new random specimen"))
def multiscale_specimen(ctx, example="MgO_cubes_on_lacey", spec_json="", seed=-1):
    """Loads a multiscale specimen: the twin page shows the illumination only (its own specimen is set to vacuum) and
    every camera image, diffraction pattern and STEM image acquired through AutoScript is computed by the server for
    this specimen, at the level of detail the magnification needs (atomic resolution only for 1.3 × the field of
    view).  The same specimen position always looks the same."""
    from tem_twin3.multiscale import EXAMPLES
    spec = json.loads(spec_json) if spec_json.strip() else dict(EXAMPLES[example])
    if int(seed) >= 0:
        spec["seed"] = int(seed)
    st = ctx.twin("msample", spec)
    d = ctx.twin("mdescribe")
    ctx.table([{"component": c.get("type"), "details": json.dumps({k: v for k, v in c.items() if k != "type"}, default=str)[:300]}
               for c in d.get("components", [])], d.get("name", ""))
    return {"active": st.get("active"), "name": st.get("name")}


@function("Sample", "Multiscale specimen off", twin_only=True)
def multiscale_off(ctx):
    """Back to the twin page's own specimen."""
    return ctx.twin("msample", "off")


@function("Sample", "Multiscale ground truth", twin_only=True,
          exposure=Param(0.5, 0.01, 10, unit="s"), size=Param(512, choices=[256, 512, 1024, 2048]))
def multiscale_truth(ctx, exposure=0.5, size=512):
    """Acquires a camera image and shows what is really in it: class labels (vacuum, film, particle, grid, crystal,
    interface, grain boundary, defect), thickness, and the particles / grains / defects with their sizes and
    orientations."""
    img, px = ctx.acquire(exposure=exposure, size=int(size))
    ctx.image(img, "camera", pixel_size=px)
    tr = ctx.twin("mtruth")
    if not tr or "labels" not in tr:
        return {"note": "no multiscale specimen active (Sample > Multiscale specimen)"}
    n = tr["n"]
    lab = np.frombuffer(base64.b64decode(tr["labels"]), np.uint8).reshape(n, n)
    th = np.frombuffer(base64.b64decode(tr["thickness"]), np.float32).reshape(n, n)
    ctx.image(lab.astype(float), "labels: " + ", ".join("%s=%s" % kv for kv in tr["names"].items()), cmap="viridis")
    ctx.image(th, "thickness (nm)", cmap="magma")
    objs = (tr.get("last") or {}).get("objects") or {}
    if objs.get("particles"):
        ctx.table([{k: p[k] for k in ("id", "material", "shape", "x_nm", "y_nm", "equivalent_diameter_nm", "euler_bunge_deg")}
                   for p in objs["particles"]], "particles in the field")
    if objs.get("defects"):
        ctx.table([{k: d.get(k) for k in ("id", "type", "character", "x_nm", "y_nm", "burgers_nm", "plane_normal")} for d in objs["defects"]],
                  "defects in the field")
    if objs.get("grains"):
        ctx.table(objs["grains"][:200], "grains in the field")
    return {"lod": (tr.get("last") or {}).get("lod"), "pixel (nm)": (tr.get("last") or {}).get("px_nm")}
