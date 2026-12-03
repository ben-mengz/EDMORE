"""
Machine learning examples. They use numpy only, so they run anywhere; each shows where a real model
(scikit-learn, PyTorch, ONNX ...) plugs in. The twin is a convenient training-data generator: every image comes
with known settings (defocus, magnification, sample) and, through ctx.twin("metrics"), the true misalignments.
"""
import math
import time

import numpy as np

from tem_twin3.workbench import function, Param


def _features(a, nbins=48):
    """Rotationally averaged log power spectrum (normalised): a defocus-sensitive fingerprint of an image."""
    n = a.shape[0]
    w = np.outer(np.hanning(n), np.hanning(n))
    ps = np.abs(np.fft.fftshift(np.fft.fft2((a - a.mean()) * w))) ** 2
    y, x = np.indices(ps.shape)
    r = np.hypot(x - n / 2, y - n / 2)
    edges = np.linspace(0.08 * n / 2, 0.95 * n / 2, nbins + 1)
    idx = np.digitize(r.ravel(), edges) - 1
    ok = (idx >= 0) & (idx < nbins)
    prof = np.bincount(idx[ok], np.log(ps.ravel()[ok] + 1e-9), nbins) / np.maximum(np.bincount(idx[ok], minlength=nbins), 1)
    prof -= np.polyval(np.polyfit(np.arange(nbins), prof, 3), np.arange(nbins))     # keep the ring oscillation
    return prof / (prof.std() + 1e-9)


@function("Machine learning", "K-means segmentation",
          k=Param(3, 2, 8, help="number of classes"), exposure=Param(0.5, 0.01, 10, unit="s"),
          iterations=Param(30, 5, 200))
def kmeans_segmentation(ctx, k=3, exposure=0.5, iterations=30):
    """Unsupervised segmentation: k-means on per-pixel features (intensity, local mean, local contrast).
    Swap in sklearn.cluster.KMeans or a trained U-Net for real work."""
    a, px = ctx.acquire(exposure=exposure)
    box = lambda v, r: np.apply_along_axis(lambda q: np.convolve(q, np.ones(2 * r + 1) / (2 * r + 1), "same"), 0,
                                           np.apply_along_axis(lambda q: np.convolve(q, np.ones(2 * r + 1) / (2 * r + 1), "same"), 1, v))
    m1, m2 = box(a, 2), box(a * a, 2)
    feats = np.stack([a, m1, np.sqrt(np.clip(m2 - m1 * m1, 0, None))], -1).reshape(-1, 3)
    feats = (feats - feats.mean(0)) / (feats.std(0) + 1e-9)
    rng = np.random.default_rng(0)
    c = feats[rng.choice(len(feats), k, replace=False)]
    for _ in range(iterations):
        ctx.check()
        lab = np.argmin(((feats[:, None, :] - c[None]) ** 2).sum(-1), 1)
        new = np.array([feats[lab == j].mean(0) if np.any(lab == j) else c[j] for j in range(k)])
        if np.allclose(new, c):
            break
        c = new
    order = np.argsort(c[:, 1])                       # sort classes dark -> bright
    lab = np.argsort(order)[lab].reshape(a.shape)
    ctx.image(a, "image", pixel_size=px)
    ctx.image(lab, "k-means classes", cmap="viridis")
    return [{"class": j, "fraction": round(float((lab == j).mean()), 4)} for j in range(k)]


@function("Machine learning", "PCA patch denoising",
          exposure=Param(0.05, 0.001, 5, unit="s", help="short exposure = noisy image"),
          patch=Param(8, 4, 16), components=Param(8, 1, 64))
def pca_denoise(ctx, exposure=0.05, patch=8, components=8):
    """Denoise by projecting overlapping patches onto their leading principal components (a linear autoencoder).
    Compare with a long exposure of the same area."""
    a, px = ctx.acquire(exposure=exposure)
    n, p = a.shape[0], patch
    s = p // 2
    coords = [(j, i) for j in range(0, n - p + 1, s) for i in range(0, n - p + 1, s)]
    X = np.array([a[j:j + p, i:i + p].ravel() for j, i in coords])
    mu = X.mean(0)
    U, S, Vt = np.linalg.svd(X - mu, full_matrices=False)
    Xd = (U[:, :components] * S[:components]) @ Vt[:components] + mu
    out, wsum = np.zeros_like(a), np.zeros_like(a)
    for (j, i), v in zip(coords, Xd):
        out[j:j + p, i:i + p] += v.reshape(p, p)
        wsum[j:j + p, i:i + p] += 1
    out /= np.maximum(wsum, 1)
    ref, _ = ctx.acquire(exposure=exposure * 20)
    ref *= a.mean() / max(ref.mean(), 1e-9)
    ctx.image(a, "noisy input (%.3g s)" % exposure, pixel_size=px)
    ctx.image(out, "PCA denoised (%d components)" % components, pixel_size=px)
    ctx.image(ref, "reference (20x exposure)", pixel_size=px)
    rmse = lambda u: float(np.sqrt(np.mean((u - ref) ** 2)))
    ctx.plot(np.arange(1, min(40, len(S)) + 1), [S[:40] ** 2 / (S ** 2).sum()], "explained variance", "component", "fraction", log_y=True)
    return {"rmse input vs reference": round(rmse(a), 3), "rmse denoised vs reference": round(rmse(out), 3)}


@function("Machine learning", "Train defocus regressor",
          dmin_nm=Param(-2500.0, -10000, 0, unit="nm"), dmax_nm=Param(-200.0, -5000, 0, unit="nm"),
          n_train=Param(40, 10, 400), exposure=Param(0.2, 0.01, 2, unit="s"), ridge=Param(1.0, 0.0, 1000.0))
def train_defocus(ctx, dmin_nm=-2500.0, dmax_nm=-200.0, n_train=40, exposure=0.2, ridge=1.0):
    """Supervised learning with the microscope as data generator: acquire images at random known defoci,
    use the rotationally averaged power spectrum as features and fit a ridge regression. The model is saved and
    used by "Predict defocus". Use amorphous material at high magnification (e.g. Mh, carbon film)."""
    o = ctx.m.optics
    d0 = o.defocus
    rng = np.random.default_rng(int(time.time()))
    X, y = [], []
    try:
        for i in range(n_train):
            ctx.check()
            df = rng.uniform(dmin_nm, dmax_nm)
            o.defocus = df * 1e-9                      # absolute defocus (relative to the defocus-zero reference)
            a, px = ctx.acquire(exposure=exposure)
            X.append(_features(a))
            y.append(df)
            ctx.progress((i + 1) / n_train, "image %d/%d" % (i + 1, n_train))
    finally:
        o.defocus = d0
    X, y = np.array(X), np.array(y)
    Xb = np.column_stack([X, np.ones(len(X))])
    # leave-one-out-ish: 5-fold cross validation
    folds = np.arange(len(y)) % 5
    pred = np.zeros_like(y)
    for f in range(5):
        tr, te = folds != f, folds == f
        w = np.linalg.solve(Xb[tr].T @ Xb[tr] + ridge * np.eye(Xb.shape[1]), Xb[tr].T @ y[tr])
        pred[te] = Xb[te] @ w
    w = np.linalg.solve(Xb.T @ Xb + ridge * np.eye(Xb.shape[1]), Xb.T @ y)
    path = ctx.data_dir / "defocus_model.npz"
    np.savez(path, w=w, dmin=dmin_nm, dmax=dmax_nm, px=px, kv=float(ctx.m.source.acceleration_voltage.value))
    ctx.plot(y[np.argsort(y)], [y[np.argsort(y)], pred[np.argsort(y)]], "cross-validated prediction", "true defocus (nm)",
             "defocus (nm)", labels=["true", "predicted"])
    return {"training images": int(len(y)), "CV rms error (nm)": round(float(np.sqrt(np.mean((pred - y) ** 2))), 1),
            "model": str(path)}


@function("Machine learning", "Predict defocus", exposure=Param(0.2, 0.01, 2, unit="s"))
def predict_defocus(ctx, exposure=0.2):
    """Predict the current defocus from one image with the model trained by "Train defocus regressor"."""
    path = ctx.data_dir / "defocus_model.npz"
    if not path.exists():
        return {"error": "train the model first (Train defocus regressor)"}
    mdl = np.load(path)
    a, px = ctx.acquire(exposure=exposure)
    if abs(px - float(mdl["px"])) > 0.02 * px:
        ctx.log("warning: pixel size differs from training (%.4g vs %.4g nm)" % (px * 1e9, float(mdl["px"]) * 1e9))
    pred = float(np.append(_features(a), 1) @ mdl["w"])
    return {"predicted defocus (nm)": round(pred, 1),
            "defocus set on the microscope (nm)": round(float(ctx.m.optics.defocus) * 1e9, 1),
            "training range (nm)": [float(mdl["dmin"]), float(mdl["dmax"])]}


@function("Machine learning", "Run a PyTorch / ONNX model",
          model_path=Param("", help="TorchScript (.pt) or ONNX (.onnx) file; input 1x1xHxW float, output an image"),
          exposure=Param(0.5, 0.01, 10, unit="s"))
def run_model(ctx, model_path="", exposure=0.5):
    """Template for your own network: acquires an image, normalises it, runs the model and shows the output.
    Needs `pip install torch` or `pip install onnxruntime`."""
    a, px = ctx.acquire(exposure=exposure)
    x = ((a - a.mean()) / (a.std() + 1e-9)).astype(np.float32)[None, None]
    if not model_path:
        ctx.image(a, "input")
        return {"note": "give model_path to run a model; this template shows where it plugs in"}
    if model_path.endswith(".onnx"):
        import onnxruntime as ort
        sess = ort.InferenceSession(model_path)
        y = sess.run(None, {sess.get_inputs()[0].name: x})[0]
    else:
        import torch
        net = torch.jit.load(model_path).eval()
        with torch.no_grad():
            y = net(torch.from_numpy(x)).numpy()
    y = np.squeeze(y)
    ctx.image(a, "input", pixel_size=px)
    if y.ndim == 2:
        ctx.image(y, "model output")
        return {"output shape": list(y.shape)}
    return {"output": y.tolist() if y.size < 50 else "array %s" % (y.shape,)}
