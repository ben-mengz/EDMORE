"""Stage: absolute / relative moves, stubs, mosaics, tilt series."""
import numpy as np

from sem_twin.workbench import function, Param


@function("Stage", "Move to", x_mm=Param(65.0, 0, 130, unit="mm"), y_mm=Param(65.0, 0, 130, unit="mm"),
          z_mm=Param(35.0, 0, 50, unit="mm"), t_deg=Param(0.0, -4, 70, unit="deg"), r_deg=Param(0.0, 0, 360, unit="deg"))
def move_to(ctx, x_mm=65.0, y_mm=65.0, z_mm=35.0, t_deg=0.0, r_deg=0.0):
    """MoveStage in metres / degrees; waits for DP_STAGE_IS = Idle."""
    m = ctx.stage()[5]
    ctx.move_stage(x_mm * 1e-3, y_mm * 1e-3, z_mm * 1e-3, t_deg, r_deg, m)
    x, y, z, t, r, m = ctx.stage()
    return {"x (mm)": x * 1e3, "y (mm)": y * 1e3, "z (mm)": z * 1e3, "tilt": t, "rotation": r}


@function("Stage", "Move by", dx_um=Param(10.0, -50000, 50000, unit="um"), dy_um=Param(0.0, -50000, 50000, unit="um"))
def move_by(ctx, dx_um=10.0, dy_um=0.0):
    x, y, z, t, r, m = ctx.stage()
    ctx.move_stage(x + dx_um * 1e-6, y + dy_um * 1e-6, z, t, r, m)
    return {"x (mm)": ctx.stage()[0] * 1e3, "y (mm)": ctx.stage()[1] * 1e3}


@function("Stage", "Mosaic", nx=Param(3, 1, 10), ny=Param(3, 1, 10), overlap=Param(0.15, 0, 0.5),
          scan_rate=Param(3, 0, 15))
def mosaic(ctx, nx=3, ny=3, overlap=0.15, scan_rate=3):
    """Tiles around the current position, stitched by stage coordinates (drift shows as seams)."""
    x0, y0, z, t, r, m = ctx.stage()
    code, fw = ctx.m.Get("AP_WIDTH", 0)
    if code != 0:
        fw = 0.114 / ctx.get("AP_MAG")                 # SmartSEM: field width = 114 mm / magnification
    tiles = []
    first = None
    for j in range(ny):
        for i in range(nx):
            ctx.check()
            ctx.progress((j * nx + i) / (nx * ny), "tile %d,%d" % (j, i))
            x = x0 + (i - (nx - 1) / 2) * (1 - overlap) * fw
            y = y0 - (j - (ny - 1) / 2) * (1 - overlap) * fw * 0.75
            ctx.move_stage(x, y, z, t, r, m)
            img, px = ctx.acquire(scan_rate=scan_rate, store=1)
            tiles.append((x, y, img))
            first = first or (img.shape, px)
    ctx.move_stage(x0, y0, z, t, r, m)
    (h, w), px = first
    xs, ys = [q[0] for q in tiles], [q[1] for q in tiles]
    W = int(round((max(xs) - min(xs)) / px)) + w
    H = int(round((max(ys) - min(ys)) / px)) + h
    canvas = np.zeros((H, W))
    for x, y, img in tiles:
        c, rr = int(round((x - min(xs)) / px)), int(round((max(ys) - y) / px))
        canvas[rr:rr + h, c:c + w] = img
    ctx.image(canvas, "mosaic %d x %d" % (nx, ny), pixel_size=px)
    ctx.save(canvas.astype(np.uint8), "mosaic")
    return {"tiles": len(tiles), "size (px)": "%d x %d" % (W, H), "pixel (nm)": px * 1e9}


@function("Stage", "Tilt series", start=Param(0.0, -4, 70, unit="deg"), stop=Param(45.0, -4, 70, unit="deg"),
          steps=Param(4, 2, 30), refocus=Param(True, help="auto focus at every tilt"))
def tilt_series(ctx, start=0.0, stop=45.0, steps=4, refocus=True):
    x, y, z, t0, r, m = ctx.stage()
    out = []
    for a in np.linspace(start, stop, steps):
        ctx.check()
        ctx.move_stage(x, y, z, float(a), r, m)
        if refocus:
            ctx.execute("CMD_AUTO_FOCUS_FINE")
            ctx.sleep(0.3)
            ctx.wait("DP_AUTO_FN_STATUS", "Busy", timeout=300)
        img, px = ctx.acquire(store=1)
        ctx.image(img, "tilt %.1f deg" % a, pixel_size=px)
        out.append({"tilt": float(a), "WD (mm)": ctx.get("AP_WD") * 1e3})
    ctx.move_stage(x, y, z, t0, r, m)
    return out
