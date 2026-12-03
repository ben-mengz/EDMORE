"""
Segmentation of TEM images into dark (unlit / grid), hole (vacuum), support film (carbon) and particle regions,
and the helpers used to automate "align on carbon, acquire on the particle".

Three segmenters, all returning an integer label image with CLASSES:
    otsu   classical: smoothing, illumination flattening, three-level Otsu threshold with a separation test,
           clean-up. No training, microseconds per frame; fails when classes overlap in intensity.
    pixel  learned per-pixel classifier (numpy MLP on multi-scale filter features, ilastik style). Trained on
           images labelled by the twin (ground truth); runs on any computer, a few ms per 256-px frame.
    unet   small U-Net (PyTorch, optional: pip install torch). Best accuracy, needs more training data.

The twin supplies exact labels for every image (configuration key "twin.classmap"), so training data costs nothing.
Everything here uses AutoScript calls only (plus that twin-only key for labels), so the same code runs on a real
microscope with a model trained on the twin and/or on hand-labelled images.
"""

import glob
import json
import base64
import math
import os
import time
from pathlib import Path

import cv2
import numpy as np

CLASSES = ["dark", "hole", "carbon", "particle"]           # 0 unlit / grid bar, 1 vacuum, 2 support film, 3 particle
DARK, HOLE, CARBON, PARTICLE = range(4)
COLORS = np.array([[20, 20, 20], [70, 150, 255], [60, 200, 90], [255, 70, 50]], np.uint8)   # RGB per class
METHODS = ["otsu", "pixel", "unet"]


def data_dir():
    d = Path.home() / "tem_twin_data" / "segmentation"
    d.mkdir(parents=True, exist_ok=True)
    return d


# ============================================================================ ground truth (twin only)
def ground_truth(m, n=256):
    """Region labels of the current field from the twin (n×n, CLASSES); None on a real microscope.
    The twin's grid class (4) is merged into dark (0)."""
    try:
        r = json.loads(m.service.autoscript.server.configuration.get_value("twin.classmap=%d" % int(n)))
    except Exception:
        return None
    if not isinstance(r, dict) or "data" not in r:
        return None
    lab = np.frombuffer(base64.b64decode(r["data"]), np.uint8).reshape(r["n"], r["n"]).copy()
    lab[lab == 4] = DARK
    return lab


def score(pred, gt):
    """Pixel accuracy and intersection-over-union per class (classes present in either map)."""
    out = {"pixel accuracy": round(float((pred == gt).mean()), 4)}
    ious = []
    for k, name in enumerate(CLASSES):
        a, b = pred == k, gt == k
        u = (a | b).sum()
        if u == 0:
            continue
        iou = float((a & b).sum() / u)
        ious.append(iou)
        out["IoU " + name] = round(iou, 3)
    out["mean IoU"] = round(float(np.mean(ious)), 3) if ious else None
    return out


# ============================================================================ helpers
def _blur(a, s):
    return cv2.GaussianBlur(np.asarray(a, np.float32), (0, 0), float(s)) if s > 0 else np.asarray(a, np.float32)


def _border_dark(dark, min_frac=0.02):
    """Dark components that touch the image border and are large: outside the beam, or a grid bar."""
    n, cc, stats, _ = cv2.connectedComponentsWithStats(dark.astype(np.uint8), connectivity=8)
    h, w = dark.shape
    out = np.zeros_like(dark, bool)
    for k in range(1, n):
        x, y, bw, bh, area = stats[k]
        if area >= min_frac * h * w and (x == 0 or y == 0 or x + bw == w or y + bh == h):
            out |= cc == k
    return out


def flatten(a, mask):
    """Remove a smooth illumination gradient: fit a quadratic surface to log intensity over mask (robustly) and
    divide it out, keeping the mean level."""
    h, w = a.shape
    st = max(1, min(h, w) // 64)                          # fit on a coarse grid (a smooth surface needs few points)
    yy, xx = np.mgrid[0:h:st, 0:w:st]
    basis = lambda x, y: np.column_stack([np.ones_like(x), x, y, x * x, x * y, y * y])
    A = basis((xx / w - 0.5).ravel(), (yy / h - 0.5).ravel())
    la = np.log(np.clip(a[::st, ::st], 1e-6, None)).ravel()
    m0 = mask[::st, ::st].ravel()
    keep = m0.copy()
    if keep.sum() < 50:
        return a
    for _ in range(3):
        c, *_ = np.linalg.lstsq(A[keep], la[keep], rcond=None)
        r = la - A @ c
        s = np.std(r[keep]) + 1e-9
        keep = m0 & (np.abs(r) < 2.0 * s)
        if keep.sum() < 50:
            break
    YY, XX = np.mgrid[0:h, 0:w]
    surf = (basis((XX / w - 0.5).ravel(), (YY / h - 0.5).ravel()) @ c).reshape(h, w).astype(np.float32)
    return a / np.exp(surf - surf[mask].mean())


def multi_otsu(v, classes=3, bins=256):
    """Thresholds maximising the between-class variance (Otsu 1979, multi-level). Returns (thresholds, eta)."""
    v = np.asarray(v, np.float64).ravel()
    lo, hi = np.percentile(v, 0.1), np.percentile(v, 99.9)
    if hi <= lo:
        return [lo] * (classes - 1), 0.0
    hist, edges = np.histogram(np.clip(v, lo, hi), bins, (lo, hi))
    p = hist / hist.sum()
    c = 0.5 * (edges[:-1] + edges[1:])
    P = np.concatenate([[0], np.cumsum(p)])
    S = np.concatenate([[0], np.cumsum(p * c)])
    mt, vt = S[-1], (p * (c - S[-1]) ** 2).sum() + 1e-30

    def part(i, j):                                     # class of bins i..j-1: w * mu^2
        w = P[j] - P[i]
        return np.where(w > 0, (S[j] - S[i]) ** 2 / np.maximum(w, 1e-30), 0.0)
    if classes == 2:
        k = np.arange(1, bins)
        sb = part(0, k) + part(k, bins)
        i = int(np.argmax(sb))
        return [edges[k[i]]], float((sb[i] - mt * mt) / vt)
    i, j = np.meshgrid(np.arange(1, bins), np.arange(1, bins), indexing="ij")
    ok = j > i
    sb = np.where(ok, part(0, i) + part(i, j) + part(j, bins), -np.inf)
    a, b = np.unravel_index(np.argmax(sb), sb.shape)
    return [edges[a + 1], edges[b + 1]], float((sb[a, b] - mt * mt) / vt)


def clean(lab, k=5, min_area=0):
    """Majority-like clean-up: median filter on the label image, then small islands merged into their surround."""
    lab = cv2.medianBlur(lab.astype(np.uint8), k) if k > 1 else lab.astype(np.uint8)
    if min_area > 0:
        for c in range(len(CLASSES)):
            n, cc, stats, _ = cv2.connectedComponentsWithStats((lab == c).astype(np.uint8), connectivity=8)
            for q in range(1, n):
                if stats[q, 4] < min_area:
                    blob = cc == q
                    ring = cv2.dilate(blob.astype(np.uint8), np.ones((3, 3), np.uint8)).astype(bool) & ~blob
                    if ring.any():
                        lab[blob] = np.bincount(lab[ring], minlength=len(CLASSES)).argmax()
    return lab


# ============================================================================ 1. Otsu
def noise_sigma(a, mask=None):
    """Shot-noise standard deviation of a frame, from the spread of adjacent-pixel differences (robust: MAD)."""
    d = np.diff(np.asarray(a, np.float64), axis=1)
    if mask is not None:
        d = d[mask[:, 1:] & mask[:, :-1]]
    d = d.ravel()
    return float(1.4826 * np.median(np.abs(d - np.median(d))) / math.sqrt(2)) if d.size else 0.0


def segment_otsu(a, smooth=1.5, flat=True, min_sep=4.0, min_area=15, two_class="carbon/particle"):
    """Classical segmentation. Bright field: holes brightest, carbon in between, particles darkest.

    smooth     Gaussian sigma (px) before thresholding (shot noise)
    flat       divide out a smooth illumination gradient first
    min_sep    adjacent intensity classes whose means differ by less than this many noise standard deviations
               (of the smoothed frame) are merged: a field of one material is not split into three classes
    two_class  meaning of two classes that remain after merging: "carbon/particle" or "hole/carbon"
    """
    s = _blur(a, smooth)
    hi = np.percentile(s, 99.5)
    dark = _border_dark(s < 0.12 * hi)
    lab = np.full(s.shape, CARBON, np.uint8)
    lab[dark] = DARK
    lit = ~dark
    if lit.sum() < 100:
        return lab
    sig = noise_sigma(a, lit) / (2 * math.sqrt(math.pi) * max(smooth, 0.5))      # noise left after smoothing
    if flat:
        f = flatten(s, lit)
        sig *= float(np.mean(f[lit]) / max(np.mean(s[lit]), 1e-12))
        s = f
    v = s[lit]
    (t1, t2), _ = multi_otsu(v, 3)
    g = np.digitize(s, [t1, t2])                          # 0 dark-ish, 1 middle, 2 bright
    gl = g[lit]
    groups = [[0], [1], [2]]
    mean = lambda gs: float(np.mean(v[np.isin(gl, gs)])) if np.isin(gl, gs).any() else np.nan
    merged = True
    while merged and len(groups) > 1:                     # merge the closest adjacent pair while it is not separated
        merged = False
        seps = []
        for i in range(len(groups) - 1):
            m1, m2 = mean(groups[i]), mean(groups[i + 1])
            seps.append(0.0 if np.isnan(m1) or np.isnan(m2) else abs(m2 - m1) / (sig + 1e-12))
        i = int(np.argmin(seps))
        if seps[i] < min_sep:
            groups[i:i + 2] = [groups[i] + groups[i + 1]]
            merged = True
    if len(groups) == 3:
        names = [PARTICLE, CARBON, HOLE]
    elif len(groups) == 2:
        names = [PARTICLE, CARBON] if two_class.startswith("carbon") else [CARBON, HOLE]
    else:
        names = [CARBON]
    for gs, name in zip(groups, names):
        lab[lit & np.isin(g, gs)] = name
    return clean(lab, 5, min_area)


# ============================================================================ 2. per-pixel classifier (numpy MLP)
def features(a):
    """Per-pixel features (H, W, F): multi-scale smoothed intensity, local contrast, gradient, difference of
    Gaussians and image-level context. Intensities are relative to the frame's bright level, so dose cancels."""
    a = np.asarray(a, np.float32)
    ref = np.percentile(_blur(a, 2), 99.5) + 1e-6
    x = a / ref
    f = []
    gs = {s: _blur(x, s) for s in (1, 2, 4, 8, 16)}
    f += [gs[s] for s in (1, 2, 4, 8, 16)]
    for s in (2, 6):
        m1, m2 = _blur(x, s), _blur(x * x, s)
        f.append(np.sqrt(np.clip(m2 - m1 * m1, 0, None)) / (np.abs(m1) + 0.05))
    gx, gy = cv2.Sobel(gs[2], cv2.CV_32F, 1, 0), cv2.Sobel(gs[2], cv2.CV_32F, 0, 1)
    f.append(np.hypot(gx, gy))
    f.append(gs[2] - gs[8])
    f.append(gs[4] - gs[16])
    p10, p50, p90 = np.percentile(gs[4], [10, 50, 90])
    f.append(gs[4] - p50)
    f.append(np.full_like(x, p90 - p10))
    f.append(np.full_like(x, p50))
    return np.stack(f, -1).astype(np.float32)


class PixelMLP:
    """One-hidden-layer perceptron on standardised features, softmax over CLASSES."""

    def __init__(self, nf, hidden=32, seed=0):
        r = np.random.default_rng(seed)
        self.W1 = (r.standard_normal((nf, hidden)) * math.sqrt(2 / nf)).astype(np.float32)
        self.b1 = np.zeros(hidden, np.float32)
        self.W2 = (r.standard_normal((hidden, len(CLASSES))) * math.sqrt(1 / hidden)).astype(np.float32)
        self.b2 = np.zeros(len(CLASSES), np.float32)
        self.mu = np.zeros(nf, np.float32)
        self.sd = np.ones(nf, np.float32)

    def logits(self, X):
        h = np.maximum((X - self.mu) / self.sd @ self.W1 + self.b1, 0)
        return h @ self.W2 + self.b2

    def predict_image(self, a):
        F = features(a)
        h, w, nf = F.shape
        return self.logits(F.reshape(-1, nf)).argmax(1).reshape(h, w).astype(np.uint8)

    def fit(self, X, y, epochs=40, batch=1024, lr=3e-3, wd=1e-4, log=None, check=None):
        self.mu, self.sd = X.mean(0), X.std(0) + 1e-6
        Z = (X - self.mu) / self.sd
        params = [self.W1, self.b1, self.W2, self.b2]
        mom = [np.zeros_like(p) for p in params]
        vel = [np.zeros_like(p) for p in params]
        r = np.random.default_rng(1)
        t = 0
        for ep in range(epochs):
            if check:
                check()
            idx = r.permutation(len(Z))
            loss_sum = 0.0
            for s in range(0, len(Z), batch):
                b = idx[s:s + batch]
                xb, yb = Z[b], y[b]
                hpre = xb @ self.W1 + self.b1
                h = np.maximum(hpre, 0)
                z = h @ self.W2 + self.b2
                z -= z.max(1, keepdims=True)
                p = np.exp(z)
                p /= p.sum(1, keepdims=True)
                loss_sum += float(-np.log(p[np.arange(len(b)), yb] + 1e-9).sum())
                g = p
                g[np.arange(len(b)), yb] -= 1
                g /= len(b)
                gW2, gb2 = h.T @ g, g.sum(0)
                gh = (g @ self.W2.T) * (hpre > 0)
                gW1, gb1 = xb.T @ gh, gh.sum(0)
                t += 1
                for k, (pp, gg) in enumerate(zip(params, [gW1 + wd * self.W1, gb1, gW2 + wd * self.W2, gb2])):
                    mom[k] = 0.9 * mom[k] + 0.1 * gg
                    vel[k] = 0.999 * vel[k] + 0.001 * gg * gg
                    pp -= lr * (mom[k] / (1 - 0.9 ** t)) / (np.sqrt(vel[k] / (1 - 0.999 ** t)) + 1e-8)
            if log and (ep % 10 == 9 or ep == epochs - 1):
                log("epoch %d: loss %.4f" % (ep + 1, loss_sum / len(Z)))
        return self

    def save(self, path):
        np.savez(path, W1=self.W1, b1=self.b1, W2=self.W2, b2=self.b2, mu=self.mu, sd=self.sd)

    @classmethod
    def load(cls, path):
        d = np.load(path)
        m = cls(d["W1"].shape[0], d["W1"].shape[1])
        for k in ("W1", "b1", "W2", "b2", "mu", "sd"):
            setattr(m, k, d[k].astype(np.float32))
        return m


def pixel_model_path():
    return data_dir() / "pixel_classifier.npz"


BUNDLED_UNET = Path(__file__).resolve().parent.parent / "models" / "unet_twin.pt"


def unet_model_path():
    """The U-Net used by method "unet": a model trained in the workbench (~/tem_twin_data/segmentation/unet.pt) or
    the bundled one (twin_3/models/unet_twin.pt, trained on 520 twin images with examples/unet), whichever is newer."""
    own = data_dir() / "unet.pt"
    have = [q for q in (own, BUNDLED_UNET) if q.exists()]
    if not have:
        return own
    return max(have, key=lambda q: q.stat().st_mtime)


_cache = {}


def _cached(path, loader):
    p = str(path)
    mt = os.path.getmtime(p)
    hit = _cache.get(p)
    if hit and hit[0] == mt:
        return hit[1]
    obj = loader(p)
    _cache[p] = (mt, obj)
    return obj


# ============================================================================ 3. U-Net (PyTorch, optional)
def build_unet(base=16):
    import torch
    import torch.nn as nn

    def block(i, o):
        return nn.Sequential(nn.Conv2d(i, o, 3, padding=1), nn.BatchNorm2d(o), nn.ReLU(inplace=True),
                             nn.Conv2d(o, o, 3, padding=1), nn.BatchNorm2d(o), nn.ReLU(inplace=True))

    class UNet(nn.Module):
        def __init__(self):
            super().__init__()
            b = base
            self.e1, self.e2, self.e3 = block(1, b), block(b, 2 * b), block(2 * b, 4 * b)
            self.mid = block(4 * b, 8 * b)
            self.u3, self.d3 = nn.ConvTranspose2d(8 * b, 4 * b, 2, 2), block(8 * b, 4 * b)
            self.u2, self.d2 = nn.ConvTranspose2d(4 * b, 2 * b, 2, 2), block(4 * b, 2 * b)
            self.u1, self.d1 = nn.ConvTranspose2d(2 * b, b, 2, 2), block(2 * b, b)
            self.out = nn.Conv2d(b, len(CLASSES), 1)
            self.pool = nn.MaxPool2d(2)

        def forward(self, x):
            e1 = self.e1(x)
            e2 = self.e2(self.pool(e1))
            e3 = self.e3(self.pool(e2))
            m = self.mid(self.pool(e3))
            d3 = self.d3(torch.cat([self.u3(m), e3], 1))
            d2 = self.d2(torch.cat([self.u2(d3), e2], 1))
            d1 = self.d1(torch.cat([self.u1(d2), e1], 1))
            return self.out(d1)
    return UNet()


def unet_input(a):
    a = np.asarray(a, np.float32)
    return (a / (np.percentile(_blur(a, 2), 99.5) + 1e-6)).astype(np.float32)


def save_unet(net, base, path=None):
    import torch
    torch.save({"state": net.state_dict(), "base": int(base), "classes": CLASSES}, str(path or unet_model_path()))


def build_unet_twin(n_classes=4, base=16, depth=4, in_ch=2):
    """The U-Net of examples/unet/train_unet.py (4 levels, two input channels)."""
    import torch
    import torch.nn as nn
    import torch.nn.functional as F

    def block(i, o):
        return nn.Sequential(nn.Conv2d(i, o, 3, padding=1, bias=False), nn.BatchNorm2d(o), nn.ReLU(inplace=True),
                             nn.Conv2d(o, o, 3, padding=1, bias=False), nn.BatchNorm2d(o), nn.ReLU(inplace=True))

    class UNet(nn.Module):
        def __init__(self):
            super().__init__()
            ch = [base * 2 ** k for k in range(depth + 1)]
            self.down = nn.ModuleList([block(in_ch, ch[0])] + [block(ch[k], ch[k + 1]) for k in range(depth)])
            self.up = nn.ModuleList([nn.ConvTranspose2d(ch[k + 1], ch[k], 2, stride=2) for k in reversed(range(depth))])
            self.dec = nn.ModuleList([block(2 * ch[k], ch[k]) for k in reversed(range(depth))])
            self.head = nn.Conv2d(ch[0], n_classes, 1)

        def forward(self, x):
            skips = []
            for k, d in enumerate(self.down):
                x = d(x if k == 0 else F.max_pool2d(x, 2))
                skips.append(x)
            skips.pop()
            for u, d in zip(self.up, self.dec):
                x = d(torch.cat([u(x), skips.pop()], 1))
            return self.head(x)
    return UNet()


# twin-data U-Net classes (hole/vacuum, film, particle, grid) -> CLASSES (dark, hole, carbon, particle)
TWIN_UNET_TO_CLASSES = np.array([HOLE, CARBON, PARTICLE, DARK], np.uint8)
TWIN_UNET_ACQ_SIZE = 512          # its training images: 512 px BM-Ceta / HAADF frames


def load_unet(path=None):
    import torch
    d = torch.load(str(path or unet_model_path()), map_location="cpu")
    if "state_dict" in d:                                  # examples/unet/train_unet.py format
        net = build_unet_twin(len(d["classes"]), d["base"], in_ch=d.get("in_ch", 1))
        net.load_state_dict(d["state_dict"])
        net.twin_format = {"size": int(d["size"]), "in_ch": int(d.get("in_ch", 1))}
        return net.eval()
    net = build_unet(d["base"])
    net.load_state_dict(d["state"])
    return net.eval()


def twin_unet_input(a, size, in_ch=2):
    """Inputs as in examples/unet/train_unet.py: channel 0 log(1 + counts)/log(65536) (absolute level), channel 1 the
    image stretched between its 0.5 and 99.5 percentiles. Counts are first scaled to a 512-px frame of the same field
    (a smaller frame collects more electrons per pixel)."""
    a = np.clip(np.asarray(a, np.float32), 0, None) * (a.shape[0] / float(TWIN_UNET_ACQ_SIZE)) ** 2
    if a.shape[0] != size:
        a = cv2.resize(a, (size, size), interpolation=cv2.INTER_AREA if a.shape[0] > size else cv2.INTER_LINEAR)
    lo, hi = np.percentile(a, [0.5, 99.5])
    stretched = np.clip((a - lo) / max(hi - lo, 1e-6), 0, 1)
    if in_ch == 1:
        return stretched[None].astype(np.float32)
    return np.stack([np.log1p(a) / np.log(65536.0), stretched]).astype(np.float32)


def segment_unet(a, path=None):
    import torch
    net = _cached(path or unet_model_path(), load_unet)
    fmt = getattr(net, "twin_format", None)
    if fmt:
        h, w = np.asarray(a).shape[:2]
        x = twin_unet_input(a, fmt["size"], fmt["in_ch"])
        with torch.no_grad():
            y = net(torch.from_numpy(x)[None])[0].argmax(0).numpy().astype(np.uint8)
        y = TWIN_UNET_TO_CLASSES[y]
        if y.shape != (h, w):
            y = cv2.resize(y, (w, h), interpolation=cv2.INTER_NEAREST)
        return y
    x = unet_input(a)
    h, w = x.shape
    H, W = -(-h // 8) * 8, -(-w // 8) * 8                 # pad to a multiple of 8 (three poolings)
    xp = np.pad(x, ((0, H - h), (0, W - w)), mode="reflect")
    with torch.no_grad():
        y = net(torch.from_numpy(xp)[None, None])[0].argmax(0).numpy()[:h, :w]
    return y.astype(np.uint8)


# ============================================================================ dispatch
def segment(a, method="otsu", **kw):
    """Label image (uint8, CLASSES) of a camera frame with the chosen method."""
    if method == "otsu":
        return segment_otsu(a, **kw)
    if method == "pixel":
        p = kw.get("path") or pixel_model_path()
        if not Path(p).exists():
            raise FileNotFoundError("no pixel classifier yet: run Segmentation > Train pixel classifier")
        return clean(_cached(p, PixelMLP.load).predict_image(a), 3)
    if method == "unet":
        p = kw.get("path") or unet_model_path()
        if not Path(p).exists():
            raise FileNotFoundError("no U-Net yet: run Segmentation > Train U-Net (needs PyTorch)")
        try:
            import torch  # noqa: F401
        except ImportError:
            raise ImportError("U-Net needs PyTorch: in the twin_3 folder run  .venv\\Scripts\\python -m pip install torch"
                              "  (macOS: .venv/bin/python -m pip install torch), then restart the twin")
        return segment_unet(a, p)
    raise ValueError("method must be one of %s" % METHODS)


def overlay(a, lab, alpha=0.35, log=False):
    """RGB uint8 image: the frame in grey with the classes tinted (dark class left untinted)."""
    a = np.asarray(a, np.float64)
    if log:
        a = np.log1p(np.clip(a - a.min(), 0, None))
    lo, hi = np.percentile(a, 0.5), np.percentile(a, 99.5)
    g = np.clip((a - lo) / max(hi - lo, 1e-12), 0, 1)[..., None] * 255.0
    col = COLORS[lab].astype(np.float64)
    al = np.where(lab[..., None] == DARK, 0.0, alpha)
    rgb = g * (1 - al) + col * al
    edge = cv2.morphologyEx(lab, cv2.MORPH_GRADIENT, np.ones((3, 3), np.uint8)) > 0
    rgb[edge] = 0.4 * rgb[edge] + 0.6 * COLORS[lab][edge]
    return np.clip(rgb, 0, 255).astype(np.uint8)


def fractions(lab):
    return {CLASSES[k]: round(float((lab == k).mean()), 4) for k in range(len(CLASSES))}


# ============================================================================ training data
def list_samples(folder=None):
    return sorted(glob.glob(str(Path(folder or data_dir() / "train") / "*.npz")))


def load_samples(folder=None, limit=None):
    out = []
    for f in list_samples(folder)[:limit]:
        d = np.load(f)
        out.append((d["image"].astype(np.float32), d["labels"].astype(np.uint8)))
    return out


def pixel_dataset(samples, per_class=4000, seed=0):
    """Class-balanced pixel sample (X, y) from labelled images."""
    r = np.random.default_rng(seed)
    X, y = [], []
    for a, lab in samples:
        F = features(a)
        for k in range(len(CLASSES)):
            idx = np.flatnonzero(lab.ravel() == k)
            if len(idx) == 0:
                continue
            pick = r.choice(idx, min(len(idx), per_class // max(1, len(samples) // 10 + 1) + 50), replace=False)
            X.append(F.reshape(-1, F.shape[-1])[pick])
            y.append(np.full(len(pick), k, np.int64))
    X, y = np.concatenate(X), np.concatenate(y)
    counts = np.bincount(y, minlength=len(CLASSES))           # rebalance to at most per_class per class
    keep = np.concatenate([r.permutation(np.flatnonzero(y == k))[:per_class] for k in range(len(CLASSES)) if counts[k]])
    return X[keep], y[keep]


# ============================================================================ FFT check of the area under the beam
def fft_check(a, px_nm=None):
    """What is in the field, from the power spectrum of a high-magnification frame:
    "crystalline" (sharp Bragg peaks), "amorphous" (Thon-ring texture above the shot-noise floor) or
    "vacuum / featureless" (white shot noise only). Returns a dict with the measures used."""
    a = np.asarray(a, np.float64)
    n = min(a.shape)
    a = a[:n, :n]
    x = a / max(a.mean(), 1e-9) - 1.0
    w = np.outer(np.hanning(n), np.hanning(n))
    P = np.abs(np.fft.fftshift(np.fft.fft2(x * w))) ** 2
    yy, xx = np.indices(P.shape)
    r = np.hypot(xx - n / 2, yy - n / 2) / (n / 2)          # fraction of Nyquist
    floor = np.median(P[(r > 0.80) & (r < 0.95)]) + 1e-30
    band = (r > 0.08) & (r < 0.6)
    texture = float(np.median(P[band]) / floor)            # ~1 for white noise
    peak = float(np.max(P[(r > 0.08) & (r < 0.95)]) / np.median(P[(r > 0.08) & (r < 0.95)]))
    # azimuthal median per radius vs maximum: Bragg spots stand out of their own ring
    rb = np.minimum((r * 64).astype(int), 63)
    med = np.array([np.median(P[(rb == k) & (r < 0.95)]) if np.any((rb == k) & (r < 0.95)) else 0 for k in range(64)])
    mx = np.array([np.max(P[(rb == k) & (r < 0.95)]) if np.any((rb == k) & (r < 0.95)) else 0 for k in range(64)])
    spot = float(np.max((mx / np.maximum(med, 1e-30))[6:60]))
    contrast = float(np.std(_blur(a, 2)) / max(np.mean(a), 1e-9))
    if spot > 60 and peak > 60:
        kind = "crystalline"
    elif texture > 1.6:
        kind = "amorphous"
    else:
        kind = "vacuum / featureless"
    return {"kind": kind, "texture (band/floor)": round(texture, 2), "spot ratio": round(spot, 1),
            "contrast": round(contrast, 4)}


# ============================================================================ targets: particles and carbon patches
def find_targets(lab, px_nm, align_fov_nm, acquire_fov_nm=0.0, max_hop_nm=3000.0, n_max=5, min_particle_nm2=0.0,
                 margin=1.15):
    """Particle targets and, for each, the nearest carbon patch big enough for the alignment field.

    lab            labels of the search image (CLASSES), rows downwards
    px_nm          search-image pixel size
    align_fov_nm   field of view of the alignment magnification: the carbon patch must hold a disc of this
                   diameter (x margin) with no hole, particle or dark pixel
    acquire_fov_nm targets closer together than this are merged (one acquisition covers them)
    Returns a list of dicts (pixel coordinates x right, y down; offsets from the image centre in nm, y up)."""
    h, w = lab.shape
    c0 = np.array([(w - 1) / 2.0, (h - 1) / 2.0])
    carbon = (lab == CARBON).astype(np.uint8)
    carbon[0, :] = carbon[-1, :] = carbon[:, 0] = carbon[:, -1] = 0     # beyond the frame is unknown
    dist = cv2.distanceTransform(carbon, cv2.DIST_L2, 5)
    need = 0.5 * align_fov_nm * margin / px_nm
    safe = dist >= need
    relaxed = False
    if not safe.any():                                     # no patch that large: take the most open carbon
        safe = dist >= max(0.6 * need, dist.max() * 0.9) if dist.max() > 0 else safe
        relaxed = True
    sy, sx = np.nonzero(safe)
    part = (lab == PARTICLE).astype(np.uint8)
    n, cc, stats, cent = cv2.connectedComponentsWithStats(part, connectivity=8)
    pdist = cv2.distanceTransform(part, cv2.DIST_L2, 5)
    cands = []
    edge = max(4.0, 0.5 * acquire_fov_nm / px_nm)           # the acquisition field must lie inside the search image
    inner = np.zeros_like(part, bool)
    e = int(math.ceil(edge))
    inner[e:h - e, e:w - e] = True
    for k in range(1, n):
        area_nm2 = stats[k, 4] * px_nm * px_nm
        if area_nm2 < min_particle_nm2:
            continue
        blob = (cc == k) & inner
        if not blob.any():
            continue
        j, i = np.unravel_index(np.argmax(np.where(blob, pdist, -1)), blob.shape)   # deepest point of the region
        cands.append((stats[k, 4], i, j))
    cands.sort(reverse=True)
    out = []
    min_sep = acquire_fov_nm / px_nm
    for area, i, j in cands:
        if any(math.hypot(i - t["particle_px"][0], j - t["particle_px"][1]) < min_sep for t in out):
            continue
        if len(sx):
            d = np.hypot(sx - i, sy - j)
            q = int(np.argmin(d))
            hop = float(d[q] * px_nm)
            cp = (int(sx[q]), int(sy[q])) if hop <= max_hop_nm else None
        else:
            cp, hop = None, float("nan")
        to_nm = lambda p: [round(float((p[0] - c0[0]) * px_nm), 1), round(float(-(p[1] - c0[1]) * px_nm), 1)]
        out.append({"particle_px": (int(i), int(j)), "particle_nm": to_nm((i, j)), "particle_area_nm2": round(area * px_nm * px_nm),
                    "carbon_px": cp, "carbon_nm": to_nm(cp) if cp else None, "hop_nm": round(hop, 1),
                    "patch_radius_nm": round(float(dist[cp[1], cp[0]] * px_nm), 1) if cp else None,
                    "patch_ok": bool(cp) and not relaxed})
        if len(out) >= n_max:
            break
    return out


def draw_targets(rgb, targets):
    """Mark particle targets (red cross) and their carbon patches (green circle), joined by a line."""
    img = np.ascontiguousarray(rgb.copy())
    for k, t in enumerate(targets):
        p = tuple(int(v) for v in t["particle_px"])
        cv2.drawMarker(img, p, (255, 255, 255), cv2.MARKER_CROSS, 9, 2)
        cv2.drawMarker(img, p, (255, 40, 40), cv2.MARKER_CROSS, 7, 1)
        if t.get("carbon_px"):
            c = tuple(int(v) for v in t["carbon_px"])
            cv2.line(img, p, c, (255, 255, 0), 1)
            cv2.circle(img, c, 5, (255, 255, 255), 2)
            cv2.circle(img, c, 4, (40, 220, 60), 1)
        cv2.putText(img, str(k + 1), (p[0] + 4, p[1] - 4), cv2.FONT_HERSHEY_SIMPLEX, 0.35, (255, 255, 255), 1, cv2.LINE_AA)
    return img
