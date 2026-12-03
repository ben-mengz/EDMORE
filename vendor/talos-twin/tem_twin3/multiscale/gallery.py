"""
Image gallery of the multiscale examples: for each example a 3 × 3 panel of TEM images at three magnifications
(columns) — the coarse specimen model of the live view, the computed image (infinite dose) and the same with a
finite dose (Poisson noise).  Used by examples/multiscale_gallery.ipynb.

    from tem_twin3.multiscale import gallery
    s = gallery.series("MgO_cubes_on_lacey")          # dict with the images and the imaging parameters
    gallery.plot(s)

The field of view follows the twin's magnification table (half field = 5·10⁷ nm / M, as in handlers.MAGS).
"""
import base64
import math
import time

import numpy as np

from . import twin_bridge as tb
from .engine import Engine
from .specimen import EXAMPLES, build
from .wave import default_optics

MAGS = (5_000, 50_000, 1_000_000)
PIXELS = {5_000: 512, 50_000: 512, 1_000_000: 1024}           # 1 Mx: 0.1 nm pixels, atomic level of detail
# lens settings per magnification: defocus and objective aperture (a 10 mrad aperture ~ 40 µm on a Talos)
LENS = {5_000: dict(df_nm=-2000.0, obj_in=True, obj_r_mrad=10.0),
        50_000: dict(df_nm=-500.0, obj_in=True, obj_r_mrad=10.0),
        1_000_000: dict(df_nm=-66.0, obj_in=False, obj_r_mrad=10.0)}   # Scherzer focus -1.2 (Cs λ)^½ at 200 kV
COLUMN = dict(kv=200, Cs_mm=1.2, alpha_mrad=0.2, Cc_mm=1.4, dE_eV=0.8)
DOSE = 500.0                                                     # electrons per pixel (bottom row)
# computation window: 1.1 × the field (+ the lens's delocalisation) and at most 3072² samples, which keeps the
# 1000 kx images at the atomic level of detail (0.04 nm sampling) within about 3 GB
ENGINE = dict(margin=1.1, n_max=3072)
COARSE_N = 384                                                   # the live view's coarse map: 384² over 2 fields


def field_nm(M):
    return 2 * 5e7 / M


def optics(M):
    L = LENS[M]
    return default_optics(df_nm=L["df_nm"], obj_in=L["obj_in"], obj_r_mrad=L["obj_r_mrad"], field_nm=field_nm(M), **COLUMN)


def parameters():
    """The imaging parameters as rows (for a table)."""
    rows = []
    for M in MAGS:
        o, L = optics(M), LENS[M]
        rows.append({"magnification": "%g kx" % (M / 1000), "field of view": _len(field_nm(M)),
                     "pixels": "%d²" % PIXELS[M], "pixel size": _len(field_nm(M) / PIXELS[M]),
                     "defocus": "%g nm" % L["df_nm"],
                     "objective aperture": ("%g mrad" % L["obj_r_mrad"]) if L["obj_in"] else "out",
                     "dose (bottom row)": "%g e⁻/pixel = %.3g e⁻/Å²" % (DOSE, DOSE / (field_nm(M) / PIXELS[M] * 10) ** 2)})
    return rows


def column():
    o = optics(MAGS[0])
    return {"high tension": "%g kV" % COLUMN["kv"], "Cs": "%g mm" % COLUMN["Cs_mm"], "Cc": "%g mm" % COLUMN["Cc_mm"],
            "energy spread": "%g eV" % COLUMN["dE_eV"], "focal spread": "%.2f nm" % o["delta_nm"],
            "illumination semi-angle": "%g mrad" % COLUMN["alpha_mrad"], "stage tilt": "0°, 0°",
            "astigmatism / coma": "none (aligned column)"}


def _len(nm):
    return "%.3g µm" % (nm / 1000) if nm >= 1000 else ("%.3g nm" % nm if nm >= 1 else "%.3g Å" % (nm * 10))


# what to centre the series on, per specimen type (class codes of the ground truth)
_WANT = {"particles_on_support": [2], "powder": [2], "single_crystal": [7, 4], "bicrystal": [5, 4],
         "film_on_grid": [1, 4], "polycrystal": [6, 4]}
_CLS = {1: "support / film", 2: "particle", 4: "crystal", 5: "interface", 6: "grain boundary", 7: "defect"}


def choose_centre(eng, spec_type, starts=((0.0, 0.0), (20000.0, 15000.0), (-30000.0, 10000.0))):
    """A place for the series near the given starting points: a particle, a defect, the interface or a grain
    boundary in thin material (5 … 120 nm), from the ground truth of a 5 kx view, refined at 50 kx (and on the
    particle's own centre), so that the 1000 kx view shows it."""
    if spec_type in ("particles_on_support", "powder"):
        return _particle_centre(eng, starts)
    c, what = _find(eng, spec_type, starts, 5_000)
    if what is None:
        return c, what
    c2, w2 = _find(eng, spec_type, (c,), 50_000)
    if w2 is not None:
        c, what = c2, w2
    if what == "particle":
        f = field_nm(50_000) / 4
        ps = eng.specimen.truth(c[0] - f, c[1] - f, c[0] + f, c[1] + f).get("particles", [])
        if ps:
            p = min(ps, key=lambda q: math.hypot(q["x_nm"] - c[0], q["y_nm"] - c[1]))
            c = (float(p["x_nm"]), float(p["y_nm"]))
    return c, what


def _particle_centre(eng, starts):
    """The particle nearest to a starting point, preferring one that lies on the support film (not over a hole)."""
    for c0 in starts:
        for f in (2000.0, 10000.0):
            ps = eng.specimen.truth(c0[0] - f, c0[1] - f, c0[0] + f, c0[1] + f).get("particles", [])
            if ps:
                p = min(ps, key=lambda q: math.hypot(q["x_nm"] - c0[0], q["y_nm"] - c0[1]))
                return (float(p["x_nm"]), float(p["y_nm"])), "particle"
    return starts[0], None


def _find(eng, spec_type, starts, M):
    n, f = 256, field_nm(M)
    o = optics(M)
    for c0 in starts:
        r = eng.image(o, c0, f, n, truth=True)
        lab, th = r["labels"], r["thickness_nm"]
        ii, jj = np.mgrid[:n, :n]
        d = np.hypot(ii - (n - 1) / 2, jj - (n - 1) / 2)
        for cls in _WANT.get(spec_type, [1, 4]):
            ok = (lab == cls) if cls == 2 else (lab == cls) & (th > 5) & (th < 120)
            if ok.any():
                i, j = np.unravel_index(np.argmin(np.where(ok, d, 1e9)), lab.shape)
                px = f / n
                return (float(c0[0] + (j - (n - 1) / 2) * px), float(c0[1] - (i - (n - 1) / 2) * px)), _CLS.get(cls, str(cls))
    return (0.0, 0.0), None


def coarse_model(eng, centre, M):
    """The coarse specimen model the twin page's live view starts from (transmission map from the server, before the
    computed image replaces it), cropped to the field of view."""
    tb._state.update(specimen=eng.specimen, engine=eng, enabled=True)
    m = tb._page_map({"optics": dict(optics(M), stage_deg=[0, 0]), "n": COARSE_N, "field": 2 * field_nm(M),
                      "centre": list(centre), "k": 0})
    t = np.frombuffer(base64.b64decode(m["t"]), np.float32).reshape(COARSE_N, COARSE_N)
    q = COARSE_N // 4
    return t[q:3 * q, q:3 * q].copy()


def series(name, seed=0, centre=None):
    """The 3 × 3 images of one example (EXAMPLES name)."""
    spec = EXAMPLES[name]
    sp = build(name)
    eng = Engine(sp, **ENGINE)
    what = None
    if centre is None:
        centre, what = choose_centre(eng, spec["type"])
    rng = np.random.default_rng(seed)
    out = {"name": name, "title": sp.name, "type": spec["type"], "centre_nm": centre, "centred_on": what, "images": {}}
    for M in MAGS:
        t0 = time.time()
        r = eng.image(optics(M), centre, field_nm(M), PIXELS[M], truth=False)
        ideal = r["image"]
        noisy = (rng.poisson(np.clip(ideal, 0, None) * DOSE) / DOSE).astype(np.float32)
        out["images"][M] = {"coarse": coarse_model(eng, centre, M), "ideal": ideal, "noisy": noisy, "lod": r["lod"],
                            "px_nm": r["px_nm"], "seconds": round(time.time() - t0, 1)}
    tb._state.update(specimen=None, engine=None, enabled=False)
    return out


def _series_worker(args):
    return series(*args)


def series_isolated(name, seed=0):
    """series() in a fresh process: crystals at atomic resolution take a few GB, freed again afterwards.  A process
    that runs out of memory raises RuntimeError (instead of waiting forever)."""
    import multiprocessing as mp
    from concurrent.futures import ProcessPoolExecutor
    from concurrent.futures.process import BrokenProcessPool
    with ProcessPoolExecutor(max_workers=1, mp_context=mp.get_context("spawn")) as ex:
        try:
            return ex.submit(_series_worker, (name, seed)).result()
        except BrokenProcessPool:
            raise RuntimeError("%s: the computation was stopped (out of memory?)" % name) from None


def plot(s, ax=None):
    """3 × 3 panel: columns = magnifications, rows = coarse model / infinite dose / DOSE e⁻ per pixel."""
    import matplotlib.pyplot as plt
    if ax is None:
        fig, ax = plt.subplots(3, 3, figsize=(12, 12.6))
    rows = (("coarse", "coarse model (live view)"), ("ideal", "computed, infinite dose"),
            ("noisy", "computed, %g e⁻/pixel" % DOSE))
    for c, M in enumerate(MAGS):
        im = s["images"][M]
        for r, (k, label) in enumerate(rows):
            a = im[k]
            lo, hi = np.percentile(a, [0.5, 99.5])
            if hi - lo < 1e-6:
                lo, hi = lo - 0.05, hi + 0.05
            ax[r, c].imshow(a, cmap="gray", vmin=lo, vmax=hi, interpolation="nearest" if k == "coarse" else "antialiased")
            ax[r, c].set_xticks([]); ax[r, c].set_yticks([])
            if r == 0:
                ax[r, c].set_title("%g kx · field %s" % (M / 1000, _len(field_nm(M))), fontsize=11)
            if c == 0:
                ax[r, c].set_ylabel(label, fontsize=11)
            if k == "ideal":
                ax[r, c].text(0.02, 0.02, "%s · %.1f s" % (im["lod"], im["seconds"]), transform=ax[r, c].transAxes, fontsize=8,
                              color="w", bbox=dict(facecolor="k", alpha=0.5, lw=0))
            _scalebar(ax[r, c], field_nm(M), a.shape[0])
            if M == MAGS[-1] and k != "coarse":
                _inset(ax[r, c], a, field_nm(M))
    t = "%s  (%s)\ncentre %.2f, %.2f µm%s" % (s["title"], s["name"], s["centre_nm"][0] / 1000, s["centre_nm"][1] / 1000,
                                              ", on a " + s["centred_on"] if s["centred_on"] else "")
    ax[0, 0].figure.suptitle(t, fontsize=12)
    ax[0, 0].figure.tight_layout()
    return ax


def _inset(a, img, field, width_nm=12.0):
    """The central width_nm of a high-resolution image at full resolution (the lattice is finer than the panel)."""
    n = img.shape[0]
    h = int(round(width_nm / field * n / 2))
    c = n // 2
    crop = img[c - h:c + h, c - h:c + h]
    lo, hi = np.percentile(crop, [0.5, 99.5])
    ins = a.inset_axes([0.02, 0.6, 0.38, 0.38])
    ins.imshow(crop, cmap="gray", vmin=lo, vmax=hi, interpolation="nearest")
    ins.set_xticks([]); ins.set_yticks([])
    for sp in ins.spines.values():
        sp.set_color("#e0b040")
    ins.text(0.04, 0.04, "centre %g nm" % width_nm, transform=ins.transAxes, color="w", fontsize=7,
             bbox=dict(facecolor="k", alpha=0.5, lw=0))
    x0 = c - h
    a.add_patch(__import__("matplotlib.patches", fromlist=["x"]).Rectangle((x0, x0), 2 * h, 2 * h, fill=False, ec="#e0b040", lw=1))


def _scalebar(a, field, n):
    L = 10 ** math.floor(math.log10(field / 4))
    for m in (5, 2, 1):
        if m * L <= field / 3:
            L = m * L
            break
    w = L / field * n
    a.plot([n * 0.95 - w, n * 0.95], [n * 0.94, n * 0.94], color="w", lw=3, solid_capstyle="butt")
    a.text(n * 0.95 - w / 2, n * 0.91, _len(L), color="w", ha="center", va="bottom", fontsize=9)
