"""
Ray diagram of the twin's column (twin only): first-order ray tracing through a schematic Talos column (gun, C1, C2,
C2 aperture, condenser stigmator, beam deflectors, specimen, objective with its aperture, SA aperture, image /
diffraction shift, intermediate and projector lenses, screen, Ceta and the STEM detectors), driven by the live controls
and the hidden misalignments. The same diagram is drawn live in the twin page's "Ray diagram" tab.

    r = json.loads(microscope.service.autoscript.server.configuration.get_value(
        'twin.column={"view": "both", "errors": true, "rays": 15}'))
    r["svg"], r["png"] (base64), r["planes"] (beam centre / half width at the key planes, schematic mm), r["mode"]
"""
import base64
import time

import numpy as np

from tem_twin3.workbench import function, Param


@function("Column", "Ray diagram (twin)", twin_only=True,
          view=Param("both", choices=["both", "x", "y"], help="x–z, y–z or both side views"),
          errors=Param(True, help="draw the hidden misalignments (False: the ideal column)"),
          rays=Param(15, choices=[9, 15, 25, 41], help="rays per fan"),
          scattered=Param(True, help="Bragg beams (TEM) / scattering angles towards the detectors (STEM)"),
          save_svg=Param(True, help="save the diagram as SVG in ~/tem_twin_data"))
def ray_diagram(ctx, view="both", errors=True, rays=15, scattered=True, save_svg=True):
    """Draws the column with rays for the current state and reports where the beam is at the C2 aperture, specimen,
    back focal plane, SA (image) plane and screen. Lateral distances and angles are exaggerated (schematic)."""
    r = ctx.twin("column", {"view": view, "errors": bool(errors), "rays": int(rays), "scatter": bool(scattered)})
    import cv2
    img = cv2.imdecode(np.frombuffer(base64.b64decode(r["png"]), np.uint8), cv2.IMREAD_COLOR)[:, :, ::-1]
    ctx.image(img, "Ray diagram · %s%s" % (r["mode"], "" if errors else " · ideal column"))
    rows = [["plane", "z (mm)", "rays", "centre x, y (mm)", "half width (mm)"]]
    for name, p in r["planes"].items():
        rows.append([name.replace("_", " "), p["z_mm"], p["rays"], "%+.2f, %+.2f" % tuple(p["centre_mm"]), p["half_width_mm"]])
    ctx.table(rows, "Beam at the key planes (schematic units)")
    out = {"mode": r["mode"]}
    if save_svg:
        path = ctx.data_dir / ("ray_diagram_%s.svg" % time.strftime("%Y%m%d-%H%M%S"))
        path.write_text(r["svg"])
        out["svg"] = str(path)
    return out
