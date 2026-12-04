"""
Segmentation: find holes, carbon film and particles in camera frames, and use them to automate
"align on the carbon film, acquire on the particle".

Methods (tem_twin3/segmentation.py): otsu (classical, no training), pixel (learned per-pixel classifier, numpy only),
unet (PyTorch U-Net, optional). The twin labels every image exactly (twin.classmap), so it generates training data
and scores the segmentation; on a real microscope the same functions run with a model trained on the twin.
The live camera view in the left panel has a "segment" switch that overlays the classes on every frame.
"""
import json
import math
import time

import numpy as np

from autoscript_tem_microscope_client.structures import StagePosition

from tem_twin3 import autoscript_compat as compat
from tem_twin3 import segmentation as seg
from tem_twin3.autofunctions import image_shift
from tem_twin3.workbench import function, Param

LEGEND = "blue = hole (vacuum), green = carbon film, red = particle, untinted = dark (outside the beam / grid bar)"


# ----------------------------------------------------------------------------- helpers
def _set_mag(ctx, nominal):
    o = ctx.m.optics
    vals = list(o.magnification.available_values)
    v = min(vals, key=lambda v: abs(math.log(v.nominal / max(float(nominal), 1))))
    o.magnification.value = v
    return v


def _px_nm(ctx, img_px_m):
    return float(img_px_m) * 1e9


def _show(ctx, a, lab, title, px=None, targets=None):
    rgb = seg.overlay(a, lab)
    if targets:
        rgb = seg.draw_targets(rgb, targets)
    ctx.image(rgb, title, pixel_size=px)


def _move_to(st, x, y):
    st.absolute_move(StagePosition(x=float(x), y=float(y)))


# ----------------------------------------------------------------------------- segmentation
@function("Segmentation", "Segment image",
          method=Param("otsu", choices=seg.METHODS, help="otsu: classical; pixel: learned classifier; unet: PyTorch U-Net"),
          exposure=Param(0.2, 0.001, 10, unit="s"), size=Param(256, choices=[256, 512, 1024], kind="int"),
          compare_ground_truth=Param(True, help="twin only: score against the exact labels"))
def segment_image(ctx, method="otsu", exposure=0.2, size=256, compare_ground_truth=True):
    """Acquire a frame and label every pixel as hole, carbon film, particle or dark. On the twin the result is
    scored against the exact labels (pixel accuracy and intersection-over-union per class)."""
    a, px = ctx.acquire(exposure=exposure, size=int(size))
    t0 = time.perf_counter()
    lab = seg.segment(a, method)
    ms = (time.perf_counter() - t0) * 1e3
    _show(ctx, a, lab, "%s segmentation · %s" % (method, LEGEND), px)
    out = {"method": method, "time (ms)": round(ms, 1), "pixel size (nm)": round(px * 1e9, 3)}
    out.update({"fraction " + k: v for k, v in seg.fractions(lab).items()})
    if compare_ground_truth and ctx.is_twin:
        gt = seg.ground_truth(ctx.m, a.shape[0])
        if gt is not None:
            ctx.image(seg.overlay(a, gt), "ground truth (twin)", pixel_size=px)
            out.update(seg.score(lab, gt))
    return out


@function("Segmentation", "What is under the beam (FFT check)", exposure=Param(0.5, 0.01, 10, unit="s"))
def fft_check(ctx, exposure=0.5):
    """Classify the field from its power spectrum: amorphous (Thon rings: carbon film, good for focus and
    stigmation), crystalline (Bragg spots: a particle or crystal) or vacuum / featureless. Use at high
    magnification (≥ 125 kx), where amorphous carbon shows Thon rings."""
    a, px = ctx.acquire(exposure=exposure)
    r = seg.fft_check(a, px * 1e9)
    ctx.image(a, "frame", pixel_size=px)
    w = np.outer(np.hanning(a.shape[0]), np.hanning(a.shape[1]))
    ctx.image(np.abs(np.fft.fftshift(np.fft.fft2((a / a.mean() - 1) * w))) ** 2, "power spectrum", log=True, cmap="inferno")
    if ctx.is_twin:
        gt = seg.ground_truth(ctx.m, a.shape[0])
        if gt is not None:
            r.update({"twin: " + k: v for k, v in seg.fractions(gt).items() if v > 0})
    return r


# ----------------------------------------------------------------------------- training data and training
@function("Segmentation", "Generate training data", twin_only=True,
          n_images=Param(60, 4, 2000, help="labelled images to acquire"),
          mag_min=Param(5700.0, 1000, 400000, help="lowest nominal magnification"),
          mag_max=Param(43000.0, 1000, 400000, help="highest nominal magnification"),
          exposure_min=Param(0.05, 0.001, 5, unit="s"), exposure_max=Param(1.0, 0.001, 10, unit="s"),
          defocus_jitter_nm=Param(3000.0, 0, 50000, unit="nm", help="random defocus around the current one"),
          area_um=Param(600.0, 1, 1000, unit="µm", help="random stage positions within ± this of the start"),
          clear=Param(False, help="delete the existing training images first"))
def generate_training_data(ctx, n_images=60, mag_min=5700.0, mag_max=43000.0, exposure_min=0.05, exposure_max=1.0,
                           defocus_jitter_nm=3000.0, area_um=600.0, clear=False):
    """The twin as a labelled-data generator: random stage positions, magnifications, exposures and defoci; every
    image is saved with its exact labels (twin.classmap) to tem_twin_data/segmentation/train. The stage,
    magnification and defocus are restored afterwards."""
    folder = seg.data_dir() / "train"
    folder.mkdir(parents=True, exist_ok=True)
    if clear:
        for f in folder.glob("*.npz"):
            f.unlink()
    o, st = ctx.m.optics, ctx.m.specimen.stage
    p0, mag0, df0 = st.position, o.magnification.value, o.defocus
    vals = [v for v in o.magnification.available_values if mag_min <= v.nominal <= mag_max]
    if not vals:
        raise ValueError("no magnification step between %g and %g" % (mag_min, mag_max))
    rng = np.random.default_rng(int(time.time()))
    counts = np.zeros(len(seg.CLASSES))
    shown = 0
    skipped = 0
    try:
        k = 0
        while k < int(n_images):
            ctx.check()
            _move_to(st, p0.x + rng.uniform(-1, 1) * area_um * 1e-6, p0.y + rng.uniform(-1, 1) * area_um * 1e-6)
            mv = vals[rng.integers(len(vals))]
            o.magnification.value = mv
            o.defocus = df0 + rng.uniform(-1, 1) * defocus_jitter_nm * 1e-9
            exp = float(np.exp(rng.uniform(np.log(exposure_min), np.log(exposure_max))))
            a, px = ctx.acquire(exposure=exp)
            lab = seg.ground_truth(ctx.m, a.shape[0])
            if lab is None:
                raise RuntimeError("the twin did not return labels (reload the twin page after updating twin 3)")
            if (lab == seg.DARK).mean() > 0.7 and skipped < 5 * n_images:     # mostly grid bar: take another position
                skipped += 1
                continue
            np.savez_compressed(folder / ("%s_%04d.npz" % (time.strftime("%Y%m%d-%H%M%S"), k)), image=a.astype(np.float32),
                                labels=lab, px_nm=px * 1e9, mag=mv.nominal, exposure=exp)
            counts += np.bincount(lab.ravel(), minlength=len(seg.CLASSES))
            if shown < 3 and (lab == seg.PARTICLE).any() and (lab == seg.HOLE).any():
                ctx.image(seg.overlay(a, lab), "example %d: %s, %.3g s" % (k + 1, mv.label, exp), pixel_size=px)
                shown += 1
            ctx.progress((k + 1) / n_images, "image %d/%d" % (k + 1, n_images))
            k += 1
    finally:
        _move_to(st, p0.x, p0.y)
        o.magnification.value = mag0
        o.defocus = df0
    total = len(seg.list_samples(folder))
    out = {"images added": int(n_images), "positions skipped (grid bar)": skipped,
           "images in the training folder": total, "folder": str(folder)}
    out.update({"pixels " + c: "%.1f %%" % (100 * counts[i] / counts.sum()) for i, c in enumerate(seg.CLASSES)})
    return out


def _split(samples, test_frac=0.2):
    n_test = max(1, int(round(len(samples) * test_frac)))
    return samples[:-n_test], samples[-n_test:]


def _benchmark(ctx, test, methods):
    rows = []
    for meth in methods:
        try:
            accs, ious, t = [], [], 0.0
            for a, gt in test:
                t0 = time.perf_counter()
                lab = seg.segment(a, meth)
                t += time.perf_counter() - t0
                s = seg.score(lab, gt)
                accs.append(s["pixel accuracy"])
                ious.append(s["mean IoU"])
            rows.append({"method": meth, "pixel accuracy": round(float(np.mean(accs)), 4),
                         "mean IoU": round(float(np.mean(ious)), 3), "ms / frame": round(1e3 * t / len(test), 1)})
        except Exception as ex:
            rows.append({"method": meth, "pixel accuracy": None, "mean IoU": None, "ms / frame": None, "note": str(ex)[:80]})
    ctx.table(rows, "held-out images (%d)" % len(test))
    return rows


@function("Segmentation", "Train pixel classifier",
          hidden=Param(32, 4, 256, help="hidden units"), epochs=Param(40, 5, 500),
          pixels_per_class=Param(40000, 1000, 500000), test_fraction=Param(0.2, 0.05, 0.5))
def train_pixel_classifier(ctx, hidden=32, epochs=40, pixels_per_class=40000, test_fraction=0.2):
    """Train the per-pixel classifier (a small neural network on multi-scale filter features, numpy only) on the
    labelled images from "Generate training data". The last images are held out and all methods are scored on them."""
    samples = seg.load_samples()
    if len(samples) < 4:
        return {"error": "need at least 4 labelled images: run Generate training data first"}
    train, test = _split(samples, test_fraction)
    ctx.log("features from %d training images..." % len(train))
    X, y = seg.pixel_dataset(train, int(pixels_per_class))
    ctx.log("training on %d pixels (%s)" % (len(y), ", ".join("%s %d" % (c, (y == k).sum()) for k, c in enumerate(seg.CLASSES))))
    mdl = seg.PixelMLP(X.shape[1], int(hidden)).fit(X, y, epochs=int(epochs), log=ctx.log, check=ctx.check)
    mdl.save(seg.pixel_model_path())
    rows = _benchmark(ctx, test, ["otsu", "pixel"])
    a, gt = test[0]
    ctx.image(seg.overlay(a, seg.segment(a, "pixel")), "held-out example: pixel classifier")
    ctx.image(seg.overlay(a, gt), "held-out example: ground truth")
    return {"model": str(seg.pixel_model_path()), "training images": len(train), "test images": len(test),
            "test mean IoU (pixel)": rows[1]["mean IoU"], "test mean IoU (otsu)": rows[0]["mean IoU"]}


@function("Segmentation", "Train U-Net (PyTorch)",
          epochs=Param(30, 1, 1000), batch=Param(8, 1, 64), base_channels=Param(16, 4, 64),
          lr=Param(0.002, 1e-5, 0.1), test_fraction=Param(0.2, 0.05, 0.5))
def train_unet(ctx, epochs=30, batch=8, base_channels=16, lr=0.002, test_fraction=0.2):
    """Train a small U-Net on the labelled images (needs PyTorch: python -m pip install torch). Flips and 90°
    rotations augment the data. The model is saved to tem_twin_data/segmentation/unet.pt and used by method
    "unet" everywhere, including the live overlay. On a CPU expect roughly a minute per epoch for 100 images."""
    try:
        import torch
        import torch.nn.functional as F
    except ImportError:
        return {"error": "PyTorch is not installed. In the twin's environment run: python -m pip install torch"}
    samples = seg.load_samples()
    if len(samples) < 4:
        return {"error": "need at least 4 labelled images: run Generate training data first"}
    train, test = _split(samples, test_fraction)
    X = np.stack([seg.unet_input(a) for a, _ in train])[:, None]
    Y = np.stack([l for _, l in train]).astype(np.int64)
    freq = np.bincount(Y.ravel(), minlength=len(seg.CLASSES)) + 1
    wts = torch.tensor((freq.sum() / freq) ** 0.5, dtype=torch.float32)
    wts /= wts.mean()
    torch.manual_seed(0)
    net = seg.build_unet(int(base_channels))
    opt = torch.optim.AdamW(net.parameters(), lr=lr, weight_decay=1e-4)
    sched = torch.optim.lr_scheduler.OneCycleLR(opt, max_lr=lr, total_steps=int(epochs) * max(1, -(-len(X) // int(batch))))
    Xt, Yt = torch.from_numpy(X), torch.from_numpy(Y)
    losses = []
    for ep in range(int(epochs)):
        net.train()
        perm = torch.randperm(len(Xt))
        tot = 0.0
        for s in range(0, len(Xt), int(batch)):
            ctx.check()
            b = perm[s:s + int(batch)]
            xb, yb = Xt[b], Yt[b]
            k = int(torch.randint(0, 4, (1,)))
            xb, yb = torch.rot90(xb, k, (2, 3)), torch.rot90(yb, k, (1, 2))
            if torch.rand(1) < 0.5:
                xb, yb = xb.flip(3), yb.flip(2)
            xb = xb * (0.8 + 0.4 * torch.rand(len(xb), 1, 1, 1))      # brightness jitter
            loss = F.cross_entropy(net(xb), yb, weight=wts)
            opt.zero_grad()
            loss.backward()
            opt.step()
            sched.step()
            tot += loss.item() * len(b)
        losses.append(tot / len(Xt))
        ctx.progress((ep + 1) / epochs, "epoch %d/%d · loss %.4f" % (ep + 1, epochs, losses[-1]))
        if ep % 5 == 4 or ep == epochs - 1:
            ctx.log("epoch %d: loss %.4f" % (ep + 1, losses[-1]))
    net.eval()
    seg.save_unet(net, base_channels)
    ctx.plot(np.arange(1, len(losses) + 1), [losses], "training loss", "epoch", "cross entropy")
    rows = _benchmark(ctx, test, ["otsu", "pixel", "unet"])
    a, gt = test[0]
    ctx.image(seg.overlay(a, seg.segment(a, "unet")), "held-out example: U-Net")
    ctx.image(seg.overlay(a, gt), "held-out example: ground truth")
    return {"model": str(seg.unet_model_path()), "training images": len(train), "test images": len(test),
            "test mean IoU (unet)": rows[2]["mean IoU"]}


@function("Segmentation", "Benchmark methods", test_images=Param(20, 1, 1000, help="latest labelled images to score on"))
def benchmark(ctx, test_images=20):
    """Score every available method on the most recent labelled images (accuracy, mean IoU, time per frame).
    Run Generate training data again first to score on images the models have not seen."""
    samples = seg.load_samples()
    if not samples:
        return {"error": "no labelled images: run Generate training data first"}
    return _benchmark(ctx, samples[-int(test_images):], seg.METHODS)


# ----------------------------------------------------------------------------- stage calibration and targets
def calibrate_stage(ctx, step_frac=0.1, exposure=0.2):
    """Image shift (pixels, x right / y up) per metre of stage x and y at the current magnification, measured
    by moving the stage twice and cross-correlating. Returns the 2x2 matrix and the pixel size."""
    st = ctx.m.specimen.stage
    p0 = st.position
    a0, px = ctx.acquire(exposure=exposure)
    d = step_frac * a0.shape[0] * px
    cols = []
    try:
        for dx, dy in ((d, 0.0), (0.0, d)):
            _move_to(st, p0.x + dx, p0.y + dy)
            ctx.sleep(0.2)
            a1, _ = ctx.acquire(exposure=exposure)
            s = np.array(image_shift(a0, a1))
            cols.append(s / d)
    finally:
        _move_to(st, p0.x, p0.y)
    B = np.column_stack(cols)                              # pixels of content motion per metre of stage
    return B, px


def stage_offset(B, p_px):
    """Stage move (m) that brings the content at pixel offset p (x right, y up, from the centre) to the centre."""
    return np.linalg.solve(B, -np.asarray(p_px, float))


@function("Segmentation", "Calibrate stage to image", exposure=Param(0.2, 0.01, 5, unit="s"),
          step_fraction=Param(0.1, 0.03, 0.2, help="stage step as a fraction of the field of view"))
def calibrate(ctx, exposure=0.2, step_fraction=0.1):
    """Measure how the image moves when the stage moves (rotation, scale, handedness) at this magnification:
    needed to turn positions in the image into stage coordinates. Done automatically by the automation."""
    B, px = calibrate_stage(ctx, step_fraction, exposure)
    nominal_px = 1 / (px)                                  # pixels per metre if the image were not rotated
    ang = math.degrees(math.atan2(-B[1, 0], -B[0, 0]))     # a feature moves opposite to the stage
    sc = math.sqrt(abs(np.linalg.det(B))) / nominal_px
    path = seg.data_dir() / "stage_calibration.json"
    cal = json.loads(path.read_text()) if path.exists() else {}
    cal[ctx.m.optics.magnification.value.label] = {"B_px_per_m": B.tolist(), "pixel_size_m": px, "t": time.time()}
    path.write_text(json.dumps(cal, indent=1))
    return {"magnification": ctx.m.optics.magnification.value.label, "image rotation vs stage (deg)": round(ang, 2),
            "scale (stage / pixel size)": round(sc, 4), "mirrored": bool(np.linalg.det(B) < 0), "saved": str(path)}


@function("Segmentation", "Find particles and carbon patches",
          method=Param("otsu", choices=seg.METHODS), exposure=Param(0.3, 0.01, 10, unit="s"),
          align_mag=Param(205000.0, 1000, 2e6, help="nominal magnification of the alignments (its field must fit on carbon)"),
          acquire_mag=Param(205000.0, 1000, 2e6, help="nominal magnification of the acquisitions"),
          max_hop_um=Param(3.0, 0.1, 50, unit="µm", help="carbon patch at most this far from the particle"),
          n_targets=Param(5, 1, 50), min_particle_nm2=Param(2000.0, 0, 1e7, unit="nm²"))
def find_targets(ctx, method="otsu", exposure=0.3, align_mag=205000.0, acquire_mag=205000.0, max_hop_um=3.0,
                 n_targets=5, min_particle_nm2=2000.0):
    """At the current (search) magnification: segment the frame, pick particle targets (largest regions first) and,
    for each, the nearest carbon patch that holds the whole alignment field with no hole or particle in it."""
    a, px = ctx.acquire(exposure=exposure)
    lab = seg.segment(a, method)
    mag = ctx.m.optics.magnification.value.nominal
    fov = a.shape[0] * px * 1e9
    t = seg.find_targets(lab, px * 1e9, fov * mag / align_mag, fov * mag / acquire_mag, max_hop_um * 1e3,
                         int(n_targets), min_particle_nm2)
    _show(ctx, a, lab, "targets: red cross = particle, green circle = carbon patch for the alignments", px, t)
    return [{"#": k + 1, "particle (nm from centre)": x["particle_nm"], "area (nm²)": x["particle_area_nm2"],
             "carbon patch (nm)": x["carbon_nm"], "hop (nm)": x["hop_nm"], "patch radius (nm)": x["patch_radius_nm"],
             "patch big enough": x["patch_ok"]} for k, x in enumerate(t)] or {"targets": "none found"}


# ----------------------------------------------------------------------------- the automation
@function("Segmentation", "Align on carbon, acquire on particles",
          method=Param("otsu", choices=seg.METHODS, help="segmentation of the search image"),
          search_mag=Param(20000.0, 1000, 2e6, help="nominal magnification of the search image"),
          align_mag=Param(205000.0, 1000, 2e6, help="nominal magnification of the focus on carbon"),
          acquire_mag=Param(205000.0, 1000, 2e6, help="nominal magnification of the acquisitions"),
          n_targets=Param(3, 1, 50), defocus_nm=Param(-300.0, -5000, 5000, unit="nm", help="defocus set on carbon"),
          stigmate=Param(True, help="objective auto-stigmator on the carbon patch (at stig_mag)"),
          stig_mag=Param(1050000.0, 125000, 2e6, help="nominal magnification of the stigmation (Thon rings)"),
          stig_accept_nm=Param(10.0, 1, 200, unit="nm", help="a stigmation that reports more astigmatism left than this "
                                                             "is undone"),
          beam_diameter_um=Param(1.4, 0.0, 200, unit="µm", help="near-parallel beam for the alignments and acquisitions "
                                                                "(0 = leave the illumination as it is)"),
          eucentric=Param(False, help="eucentric height (stage Z) on each carbon patch; only needed on uneven grids "
                                       "(set it once before, e.g. by hand in the twin page)"),
          rotation_centre=Param(False, help="rotation-centre alignment on the carbon patch"),
          search_exposure=Param(0.3, 0.01, 10, unit="s"), acquire_exposure=Param(1.0, 0.01, 30, unit="s"),
          acquire_size=Param(1024, choices=[256, 512, 1024, 2048, 4096], kind="int"),
          max_hop_um=Param(3.0, 0.1, 50, unit="µm"), min_particle_nm2=Param(2000.0, 0, 1e7, unit="nm²"),
          focus_guard_nm=Param(3000.0, 100, 50000, unit="nm", help="an autofocus that moves the focus further than this "
                                                                     "is undone (lost correlation)"),
          patch_check=Param("transmission", choices=["transmission", "fft", "none"],
                            help="verify the beam is on bare carbon before aligning: transmission (count rate vs a hole), "
                                 "fft (Thon rings, real microscopes) or none"))
def carbon_align_particle_acquire(ctx, method="otsu", search_mag=20000.0, align_mag=205000.0, acquire_mag=205000.0,
                                  n_targets=3, defocus_nm=-300.0, stigmate=True, stig_mag=1050000.0, stig_accept_nm=10.0,
                                  beam_diameter_um=1.4,
                                  eucentric=False, rotation_centre=False, search_exposure=0.3, acquire_exposure=1.0,
                                  acquire_size=1024, max_hop_um=3.0, min_particle_nm2=2000.0, focus_guard_nm=3000.0,
                                  patch_check="transmission"):
    """1. Search image at search_mag, segmented into hole / carbon / particle.
    2. Stage calibrated against the image (two small moves).
    3. Vacuum reference: the count rate in the largest hole at align_mag (for the transmission check).
    4. For each particle target: go to its carbon patch at align_mag, check that the beam is on bare carbon
       (transmission = count rate / vacuum rate must match the carbon of the search image), then optionally
       eucentric height and rotation centre, beam-tilt autofocus to the defocus, the objective auto-stigmator at
       stig_mag and a final autofocus (AutoScript auto functions). Then go to the particle at acquire_mag and
       acquire. The particle never sees the alignment dose. An autofocus that jumps further than focus_guard_nm,
       or a stigmation that reports itself unreliable, is undone.
    5. Back to the start position and search magnification. Images are saved in tem_twin_data.
    On the twin the alignment quality and what was really under the beam are reported from the ground truth."""
    from autoscript_tem_microscope_client.enumerations import FocusMethod
    from autoscript_tem_microscope_client.structures import (RunBeamTiltAutoFocusSettings,
                                                             RunObjectiveAutoStigmatorSettings)
    m, o, st = ctx.m, ctx.m.optics, ctx.m.specimen.stage
    p0, mag0 = st.position, o.magnification.value
    bd0 = None
    if beam_diameter_um > 0 and not compat.has_beam_diameter(m):
        ctx.log("no beam_diameter on this microscope (two condenser lenses): the beam size is left as it is")
        beam_diameter_um = 0
    af = m.auto_functions

    def high_mag(nominal):                                 # alignment / acquisition magnification, near-parallel beam
        v = _set_mag(ctx, nominal)
        if beam_diameter_um > 0:
            o.beam_diameter = beam_diameter_um * 1e-6
        return v
    rows = []
    try:
        # 1. search
        sv = _set_mag(ctx, search_mag)
        ctx.log("search at %s" % sv.label)
        a, px = ctx.acquire(exposure=search_exposure)
        lab = seg.segment(a, method)
        fov = a.shape[0] * px * 1e9
        targets = seg.find_targets(lab, px * 1e9, fov * sv.nominal / align_mag, fov * sv.nominal / acquire_mag,
                                   max_hop_um * 1e3, int(n_targets), min_particle_nm2)
        _show(ctx, a, lab, "search %s: targets (red) and carbon patches (green)" % sv.label, px, targets)
        if ctx.is_twin:
            gt = seg.ground_truth(m, a.shape[0])
            if gt is not None:
                ctx.log("search segmentation vs ground truth: %s" % seg.score(lab, gt))
        if not targets:
            return {"result": "no particle found in the search image"}
        if beam_diameter_um > 0:
            bd0 = o.beam_diameter
        # 2. stage calibration at the search magnification
        B, _ = calibrate_stage(ctx, 0.1, search_exposure)
        ctx.log("stage calibration (px per µm): %s" % np.round(B * 1e-6, 3).tolist())
        c = (a.shape[1] - 1) / 2.0, (a.shape[0] - 1) / 2.0
        to_stage = lambda p: stage_offset(B, (p[0] - c[0], -(p[1] - c[1])))
        # 3. vacuum reference in the most open hole (transmission check); expected carbon transmission from the search image
        rate0, t_carbon = None, None
        if patch_check == "transmission":
            hole = (lab == seg.HOLE).astype(np.uint8)
            if hole.any() and (lab == seg.CARBON).any():
                import cv2
                hd = cv2.distanceTransform(hole, cv2.DIST_L2, 5)
                hj, hi = np.unravel_index(np.argmax(hd), hd.shape)
                t_carbon = float(np.median(a[lab == seg.CARBON]) / np.median(a[lab == seg.HOLE]))
                dh = to_stage((hi, hj))
                _move_to(st, p0.x + dh[0], p0.y + dh[1])
                high_mag(align_mag)
                ctx.sleep(0.3)
                r0, _ = ctx.acquire(exposure=0.5)
                rate0 = float(r0.mean() / 0.5)
                ctx.log("vacuum reference: %.4g counts/s per pixel in a hole; carbon transmission in the search image %.3f"
                        % (rate0, t_carbon))
                _set_mag(ctx, search_mag)
                if bd0 is not None:
                    o.beam_diameter = bd0
            else:
                ctx.log("no hole and carbon in the search image for a vacuum reference: patches are not checked")
                patch_check = "none"
        # 4. targets
        for k, t in enumerate(targets):
            ctx.check()
            ctx.progress(k / len(targets), "target %d/%d" % (k + 1, len(targets)))
            row = {"#": k + 1, "particle (nm)": t["particle_nm"], "carbon patch (nm)": t["carbon_nm"]}
            if not t["carbon_px"]:
                row["result"] = "skipped: no carbon patch within %.1f µm" % max_hop_um
                rows.append(row)
                continue
            # --- carbon patch: alignments
            dc = to_stage(t["carbon_px"])
            _move_to(st, p0.x + dc[0], p0.y + dc[1])
            high_mag(align_mag)
            ctx.sleep(0.3)
            b, bpx = ctx.acquire(exposure=0.5)
            reject = None
            if patch_check == "transmission":
                T = float(b.mean() / 0.5) / rate0
                row["patch transmission"] = round(T, 3)
                if abs(T - t_carbon) > max(0.04, 0.3 * (1 - t_carbon)):
                    reject = "transmission %.3f, carbon is %.3f (%s)" % (T, t_carbon, "hole" if T > t_carbon else "particle / thicker")
            elif patch_check == "fft":
                chk = seg.fft_check(b, bpx * 1e9)
                row["patch FFT"] = chk["kind"]
                if chk["kind"] != "amorphous":
                    reject = "FFT shows %s" % chk["kind"]
            if ctx.is_twin:
                g = seg.ground_truth(m, b.shape[0])
                if g is not None:
                    row["twin: carbon under the beam"] = "%.0f %%" % (100 * (g == seg.CARBON).sum() / max(1, (g != seg.DARK).sum()))
            if reject:
                row["result"] = "skipped: not bare carbon (%s)" % reject
                rows.append(row)
                ctx.image(b, "target %d: carbon patch rejected" % (k + 1), pixel_size=bpx)
                _set_mag(ctx, search_mag)
                if bd0 is not None:
                    o.beam_diameter = bd0
                continue
            done = []
            if eucentric:
                o.focus = 0.0
                af.run_beam_tilt_auto_focus(RunBeamTiltAutoFocusSettings(camera_detector=ctx.camera,
                                                                         focus_method=FocusMethod.STAGE_Z,
                                                                         maximum_iterations=6))
                done.append("eucentric")
            if rotation_centre:
                af.run_rotation_center_alignment()
                done.append("rotation centre")

            def autofocus():
                d0 = o.defocus
                r = af.run_beam_tilt_auto_focus(RunBeamTiltAutoFocusSettings(camera_detector=ctx.camera,
                                                                             iterate_to_defocus=defocus_nm * 1e-9))
                if abs(o.defocus - d0) > focus_guard_nm * 1e-9:
                    o.defocus = d0
                    return "focus undone (jump %.1f µm)" % (abs(float(r.defocus or 0) - defocus_nm * 1e-9) * 1e6)
                return "focus"
            done.append(autofocus())
            if stigmate:
                s0 = o.stigmators.objective_stigmator
                high_mag(stig_mag)
                ctx.sleep(0.2)
                r = af.run_objective_auto_stigmator(RunObjectiveAutoStigmatorSettings(camera_detector=ctx.camera))
                left = float(getattr(r, "astigmatism", 0.0) or 0.0) * 1e9
                if not getattr(r, "is_reliable", True):
                    o.stigmators.objective_stigmator = s0
                    done.append("stigmator unreliable: undone")
                elif left > stig_accept_nm:
                    o.stigmators.objective_stigmator = s0
                    done.append("stigmator left %.0f nm (> %.0f): undone" % (left, stig_accept_nm))
                else:
                    done.append("stigmator (%.1f nm left)" % left)
                high_mag(align_mag)
                ctx.sleep(0.2)
                done.append(autofocus())
            row["aligned on carbon"] = ", ".join(done)
            if ctx.is_twin:
                mt = ctx.twin("metrics")
                row["twin: defocus (nm)"] = round(mt["defocus_nm"], 1)
                row["twin: astigmatism (nm)"] = round(mt["objStig_nm"], 1)
            # --- particle: acquisition
            dp = to_stage(t["particle_px"])
            _move_to(st, p0.x + dp[0], p0.y + dp[1])
            qv = high_mag(acquire_mag)
            ctx.sleep(0.3)
            img, ipx = ctx.acquire(exposure=acquire_exposure, size=int(acquire_size))
            ctx.image(img, "target %d: particle at %s (aligned on carbon %.2f µm away)" % (k + 1, qv.label, t["hop_nm"] / 1e3),
                      pixel_size=ipx)
            row["saved"] = ctx.save(img, "particle_%02d" % (k + 1))
            if ctx.is_twin:
                g = seg.ground_truth(m, 256)
                if g is not None:
                    row["twin: particle in the field"] = "%.0f %%" % (100 * (g == seg.PARTICLE).mean())
            row["result"] = "acquired"
            rows.append(row)
            _set_mag(ctx, search_mag)
            if bd0 is not None:
                o.beam_diameter = bd0
    finally:
        _move_to(st, p0.x, p0.y)
        o.magnification.value = mag0
        if bd0 is not None:
            o.beam_diameter = bd0
    ctx.progress(1.0, "done")
    return rows
