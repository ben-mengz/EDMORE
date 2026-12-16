"""
Image formation: scan geometry -> specimen (height, material) -> detector signal -> probe PSF -> shot noise ->
brightness / contrast -> 8-bit image, with the ground truth of every image.

Detector models (yields: SE delta(Z, E, tilt), BSE eta(Z) after Reuter, interaction range after Kanaya-Okayama):

    InLens  SE1 from the probe footprint: tilt (sec theta) and edge contrast, little shadowing, some SE2 haze
    SE2     Everhart-Thornley at the chamber side: shadowing towards the detector, SE2 from BSE over the
            interaction range (blurred at high kV)
    ESB     InLens energy-selective BSE: atomic-number contrast of low-loss BSE, almost no topography, low signal
    AsB     angle-selective BSE: Z contrast with some topography
    STEM    transmission through thin regions (mass-thickness contrast)
"""

import math

import cv2
import numpy as np

from . import specimen as spec
from . import scene3d

E = 1.602176634e-19
DET_EFF = {"InLens": 0.5, "SE2": 0.3, "ESB": 0.05, "AsB": 0.2, "STEM": 0.5, "aBSD": 0.06}
ABSD_SEGMENTS = ("A", "B", "C", "D")                 # annular 4-segment BSD below the pole piece: azimuth 45, 135, 225, 315 deg


def reuter_eta(z):
    return np.clip(-0.0254 + 0.016 * z - 1.86e-4 * z ** 2 + 8.3e-7 * z ** 3, 0.01, 0.6)


def ko_range_nm(z, a, rho, kv):
    return 27.6 * a * kv ** 1.67 / (z ** 0.889 * rho)


def _gauss(img, sigma_px):
    if sigma_px < 0.3:
        return img
    if sigma_px > 20:                                  # large blur: on a reduced image
        f = sigma_px / 10.0
        small = cv2.resize(img, (max(2, int(img.shape[1] / f)), max(2, int(img.shape[0] / f))),
                           interpolation=cv2.INTER_AREA)
        small = cv2.GaussianBlur(small, (0, 0), 10.0, borderType=cv2.BORDER_REFLECT)
        return cv2.resize(small, (img.shape[1], img.shape[0]), interpolation=cv2.INTER_LINEAR)
    return cv2.GaussianBlur(img, (0, 0), sigma_px, borderType=cv2.BORDER_REFLECT)


def blur_ellipse(img, su, sv, ang):
    """Anisotropic Gaussian blur (sigmas in pixels, angle in radians)."""
    m = max(su, sv)
    if m < 0.35:
        return img
    f = 1.0
    if m > 16:
        f = m / 8.0
        work = cv2.resize(img, (max(4, int(img.shape[1] / f)), max(4, int(img.shape[0] / f))),
                          interpolation=cv2.INTER_AREA)
        su, sv = su / f, sv / f
    else:
        work = img
    su, sv = max(su, 0.3), max(sv, 0.3)
    r = int(math.ceil(3 * max(su, sv)))
    yy, xx = np.mgrid[-r:r + 1, -r:r + 1].astype(np.float32)
    c, s = math.cos(ang), math.sin(ang)
    u = c * xx + s * yy
    v = -s * xx + c * yy
    k = np.exp(-0.5 * ((u / su) ** 2 + (v / sv) ** 2))
    k /= k.sum()
    out = cv2.filter2D(work, -1, k, borderType=cv2.BORDER_REFLECT)
    if f != 1.0:
        out = cv2.resize(out, (img.shape[1], img.shape[0]), interpolation=cv2.INTER_LINEAR)
    return out


def scan_grid(st, width, height, pixel_m, view_width=None):
    """World coordinates (nm) of every pixel and the in-plane coordinate v (nm, image up) for tilt."""
    p = pixel_m * 1e9
    j = (np.arange(width, dtype=np.float64) - width / 2 + 0.5) * p
    i = (height / 2 - np.arange(height, dtype=np.float64) - 0.5) * p
    u, v = np.meshgrid(j, i)
    t = math.radians(st.stage["t"])
    vs = v / max(math.cos(t), 0.05)                    # foreshortening of the tilted specimen
    cal = getattr(st, "cal", None) or {}
    sc = cal.get("scan") or {}                         # calibration: scan / stage rotation sense, fixed offset, mirror
    rot = float(sc.get("rotation_sign", 1.0)) * (st.scanrot_deg if st.scanrot_on else 0.0)
    phi = -math.radians(rot + float(sc.get("stage_r_sign", 1.0)) * st.stage["r"] + float(sc.get("offset_deg", 0.0)))
    if sc.get("mirror"):
        vs = -vs
    c, s = math.cos(phi), math.sin(phi)
    b = cal.get("beam_shift_nm_per_pct") or [[100.0, 0.0], [0.0, 100.0]]     # scan centre per % beam shift
    if cal.get("beam_shift_ref_field_um"):             # measured to scale with the field
        f = pixel_m * (view_width or width) * 1e6 / float(cal["beam_shift_ref_field_um"])
        b = [[b[0][0] * f, b[0][1] * f], [b[1][0] * f, b[1][1] * f]]
    err = getattr(st, "stage_err", None) or [0.0, 0.0]
    cx = st.stage["x"] * 1e9 + b[0][0] * st.beamshift_x + b[0][1] * st.beamshift_y + st.drift[0] + err[0] * 1e9
    cy = st.stage["y"] * 1e9 + b[1][0] * st.beamshift_x + b[1][1] * st.beamshift_y + st.drift[1] + err[1] * 1e9
    return cx + c * u - s * vs, cy + s * u + c * vs, v


def detector_signal(det, h, mat, pixel_nm, kv, tilt_deg):
    """Raw yield per incident electron (before collection efficiency)."""
    z = spec.MAT_Z[mat]
    gy, gx = np.gradient(h, pixel_nm)
    gy = -gy + math.tan(math.radians(tilt_deg))        # image rows run downwards; tilt about the x axis
    sec = np.minimum(np.sqrt(1.0 + gx * gx + gy * gy), 4.0)
    eta = reuter_eta(z) * (0.8 + 0.2 * np.sqrt(sec))
    delta = spec.MAT_SE[mat] * 0.6 * (kv + 0.3) ** -0.55
    present = mat > 0
    ok = present.any()
    zr = float(np.median(z[present])) if ok else 6.0
    ar = float(np.median(spec.MAT_A[mat][present])) if ok else 12.0
    rr = float(np.median(spec.MAT_RHO[mat][present])) if ok else 2.0
    rng_nm = ko_range_nm(zr, ar, rr, kv)
    rng_px = rng_nm / 4.0 / pixel_nm
    h32 = h.astype(np.float32)
    se_px = max((3.0 + 0.01 * rng_nm) / pixel_nm, 0.7)
    edge = np.clip((h32 - _gauss(h32, se_px)) / max(se_px * pixel_nm, 1.0), -1.0, 2.5)
    eta32 = eta.astype(np.float32)
    if det == "InLens":
        s = delta * sec ** 0.7 * (1 + 0.35 * edge) + 0.12 * _gauss(eta32, rng_px)
    elif det == "SE2":
        d = np.array([-0.82, 0.0, 0.57])               # detector at -x, 35 deg elevation
        lam = np.clip((-gx * d[0] - gy * d[1] + d[2]) / sec, 0.0, 1.0)
        s = 0.35 * delta * sec * (1 + 0.2 * edge) + _gauss(eta32, rng_px) * (0.4 + 0.8 * lam) + 0.15 * lam
    elif det == "ESB":
        s = _gauss((eta ** 1.3 * (1 + 0.05 * (sec - 1))).astype(np.float32), 0.1 * rng_px)
    elif det == "AsB":
        s = _gauss((eta * (0.7 + 0.3 * sec)).astype(np.float32), 0.25 * rng_px)
    elif det == "STEM":
        mt = np.clip(h, 0, None) * spec.MAT_RHO[mat] / (40.0 * kv)
        s = np.exp(-mt) * present
    else:
        s = delta * sec
    return np.asarray(s, dtype=np.float32) * present, rng_nm


def reference_level(det, kv):
    """Raw signal that maps to 40 % grey at contrast / brightness 50 %: flat carbon (SE) or flat tin (BSE)."""
    m = 2 if det in ("ESB", "AsB") else 1
    flat_h = np.zeros((8, 8))
    flat_m = np.full((8, 8), m, dtype=np.int8)
    s, _ = detector_signal(det, flat_h, flat_m, 10.0, kv, 0.0)
    return float(s.mean()) * (0.85 if m == 2 else 1.15) + 1e-6


def render(st, column, width, height, pixel_m, rng, wd_offset=0.0, reuse=False):
    """Image (uint8, height x width) of the current state and its ground truth. reuse: the live view may take the
    scan geometry of an earlier frame of the same view (only the probe differs); acquisitions always compute it."""
    pixel_m = pixel_m * float((getattr(st, "cal", None) or {}).get("field_scale", 1.0))  # true / SmartSEM's field
    p_nm = pixel_m * 1e9
    truth = {"pixel_size_m": pixel_m, "field_width_m": pixel_m * width}
    x, y, v = scan_grid(st, width, height, pixel_m)
    beam = st.beam_on and not st.blanked and st.vacuum_ok and st.volts > 10 and getattr(st, "gun_valve_open", True)
    if not beam:
        img = rng.normal(0.02, 0.01, (height, width)).astype(np.float32)
        truth.update(beam=False)
        return _to8(img, st), truth
    kv = st.volts / 1e3
    use3d = _use_scene3d(st) or st.detector == "aBSD"    # the aBSD segments come from the 3-D signal model
    hit = None
    if reuse and width * height <= GEOM_MAX_PX:
        gkey = geometry_key(st, width, height, pixel_m)
        cached = _geometry_get(gkey)
        if cached is None:                                # a field GEOM_PAD larger: drift moves the view inside it
            pw, ph = _padded(width, height)
            gx, gy, gv = scan_grid(st, pw, ph, pixel_m, view_width=width)
            g = _geometry(st, pw, ph, pixel_m, gx, gy, gv, kv, use3d, p_nm, view_width=width)
            cached = g + (tuple(st.drift),)
            _geometry_put(gkey, cached)
        hit = _drifted(cached, st, width, height, pixel_m, use3d)
    if hit is not None:                                   # same scan geometry: only the probe (focus, stigmation) differs
        raw, rng_nm, wd_true, h, mat, extra = hit
    else:
        raw, rng_nm, wd_true, h, mat, extra = _geometry(st, width, height, pixel_m, x, y, v, kv, use3d, p_nm)
    return _finish(st, column, width, height, pixel_m, rng, wd_offset, truth, raw, rng_nm, wd_true, h, mat, extra, kv)


# The specimen as the scan sees it (G-buffer, detector signals, true working distance of every pixel) does not depend on
# the probe: focus, stigmation and the wobbler only change the blur. As the TEM twin reuses the exit wave for a focal
# series, the last few are kept, so focusing a slow 3-D scene shows every step at once (Meng, 2026-12-11).
import collections as _collections
import threading as _threading

_GEOM = _collections.OrderedDict()
_GEOM_LOCK = _threading.Lock()
GEOM_CACHE = 3
GEOM_MAX_PX = 1536 * 1152                # live view sizes only
GEOM_PAD = 1.25                          # the kept geometry covers this much more field than the view (drift)


def geometry_key(st, width, height, pixel_m):
    """Everything the scan geometry depends on except the drift (the image is shifted for it, _drifted). The field
    changes a little with the working distance: within 0.2 % steps the same geometry is used."""
    p_nm = pixel_m * 1e9
    q = lambda v: round(float(v) / (0.5 * p_nm))
    err = getattr(st, "stage_err", None) or [0.0, 0.0]
    hid = getattr(st, "hidden", {}) or {}
    sc = (getattr(st, "cal", None) or {}).get("scan") or {}
    return repr((width, height, round(math.log(pixel_m) / 0.002), sorted((k, round(v, 12)) for k, v in st.stage.items()),
                 q(err[0] * 1e9), q(err[1] * 1e9), st.beamshift_x, st.beamshift_y,
                 st.scanrot_on, st.scanrot_deg, st.detector, getattr(st, "absd_segment", ""), round(st.volts, 3),
                 st.specimen_seed, st.profile_z_top, sorted(sc.items()), hid.get("bsd_gain"), hid.get("bsd_offset")))


def _geometry_get(key):
    with _GEOM_LOCK:
        hit = _GEOM.get(key)
        if hit is not None:
            _GEOM.move_to_end(key)
        return hit


def _geometry_put(key, value):
    with _GEOM_LOCK:
        _GEOM[key] = value
        while len(_GEOM) > GEOM_CACHE:
            _GEOM.popitem(last=False)


def geometry_cached(st, width, height, pixel_m):
    """Is the scan geometry of this view computed already (then a frame costs only the probe blur)?"""
    pixel_m = pixel_m * float((getattr(st, "cal", None) or {}).get("field_scale", 1.0))
    with _GEOM_LOCK:
        hit = _GEOM.get(geometry_key(st, width, height, pixel_m))
    if hit is None:
        return False
    use3d = _use_scene3d(st) or st.detector == "aBSD"
    return _drifted(hit, st, width, height, pixel_m, use3d) is not None


def _padded(width, height):
    pad = lambda n: n + 2 * int(round(n * (GEOM_PAD - 1.0) / 2))
    return pad(width), pad(height)


def _drifted(hit, st, width, height, pixel_m, use3d):
    """The view cut out of a kept (padded) geometry where the drift since it was computed has moved it (sub-pixel for
    the signal and the working distance, nearest pixel for the truth maps), or None when it drifted out."""
    raw, rng_nm, wd_true, h, mat, extra, d0 = hit
    pw, ph = raw.shape[1], raw.shape[0]
    px0, py0 = (pw - width) // 2, (ph - height) // 2
    dx, dy = st.drift[0] - d0[0], st.drift[1] - d0[1]                # nm, chamber frame
    p_nm = pixel_m * 1e9
    if dx == 0 and dy == 0:
        du = dv = 0.0
    else:                                   # pixel offsets (u right, v up) -> chamber: linear part of the scan
        if use3d:
            M = _scan_matrix(st, width, pixel_m)
        else:
            x0, y0, _ = scan_grid(st, 2, 2, pixel_m)
            M = np.array([[x0[0, 1] - x0[0, 0], x0[0, 0] - x0[1, 0]], [y0[0, 1] - y0[0, 0], y0[0, 0] - y0[1, 0]]]) / p_nm
        du, dv = np.linalg.solve(M, [dx, dy]) / p_nm                # pixels the specimen point under the beam moved
    ox, oy = px0 + du, py0 - dv                                     # top left of the view in the kept field
    if ox < 0 or oy < 0 or ox > pw - width - 1 or oy > ph - height - 1:
        return None
    T = np.float32([[1, 0, -ox], [0, 1, -oy]])
    warp = lambda a: cv2.warpAffine(np.ascontiguousarray(a, np.float32), T, (width, height), flags=cv2.INTER_LINEAR,
                                    borderMode=cv2.BORDER_REPLICATE)
    ix, iy = int(round(ox)), int(round(oy))
    cut = lambda a: a[iy:iy + height, ix:ix + width]
    if du == 0 and dv == 0:
        sig, wd = cut(raw), cut(wd_true)
    else:
        sig, wd = warp(raw), warp(wd_true).astype(np.float64)
    return (np.ascontiguousarray(sig), rng_nm, np.ascontiguousarray(wd), np.ascontiguousarray(cut(h)),
            np.ascontiguousarray(cut(mat)), {k: np.ascontiguousarray(cut(a)) for k, a in extra.items()})


def _scan_matrix(st, width, pixel_m):
    """The scan rotation / mirror matrix A of _gbuffer."""
    cal = getattr(st, "cal", None) or {}
    sc = cal.get("scan") or {}
    rot = float(sc.get("rotation_sign", 1.0)) * (st.scanrot_deg if st.scanrot_on else 0.0)
    phi = -math.radians(rot + float(sc.get("offset_deg", 0.0)))
    c, s = math.cos(phi), math.sin(phi)
    A = np.array([[c, -s], [s, c]])
    if sc.get("mirror"):
        A = A @ np.diag([1.0, -1.0])
    return A


def _geometry(st, width, height, pixel_m, x, y, v, kv, use3d, p_nm, view_width=None):
    extra = {}
    if use3d:
        # 3-D specimens, or any specimen under stage tilt / rotation: cast the beam through the scene, with the
        # holder pivoting about the centre of the stub surface (scene3d.py)
        gb, A = _gbuffer(st, width, height, pixel_m, view_width)
        scene3d.check()
        h = gb.w
        mat = np.where((gb.coat > 0) & (gb.coat_t > 1.0), gb.coat, gb.body).astype(np.int8)
        sig = scene3d.signals(gb, kv, p_nm, A)
        if st.detector == "aBSD":
            raw = absd_signal(sig["BSD"], st)
        else:
            raw = np.asarray(sig.get(st.detector, sig["InLens"]), np.float32)
        if gb.kind is not None and (gb.kind > 0).any():
            extra = {"_world_nm": gb.p.astype(np.float32), "_normal": gb.n.astype(np.float32)}
        present = mat > 0
        rng_nm = float(np.median(scene3d.ko_range_nm(gb.body[present].astype(np.int64), kv))) if present.any() else 0.0
        wd_true = st.profile_z_top - st.stage["z"] - h * 1e-9
    else:
        h, mat = spec.evaluate(x, y, p_nm, seed=st.specimen_seed)
        raw, rng_nm = detector_signal(st.detector, h, mat, p_nm, kv, st.stage["t"])   # yield per electron
        # true working distance of every pixel (m): stage Z, specimen height, tilt
        t = math.radians(st.stage["t"])
        wd_true = st.profile_z_top - st.stage["z"] - h * 1e-9 - v * math.tan(t) * 1e-9
    return raw, rng_nm, wd_true, h, mat, extra


def _finish(st, column, width, height, pixel_m, rng, wd_offset, truth, raw, rng_nm, wd_true, h, mat, extra, kv):
    centre = wd_true[height // 3: 2 * height // 3, width // 3: 2 * width // 3]
    wd_set = st.wd + wd_offset
    defocus_c = wd_set - float(np.median(centre))
    su, sv, ang, sx, sy = column.psf(st, defocus_c)
    if sx or sy:                                         # misaligned aperture / off-centre stigmator: the image moves
        dx, dy = sx / pixel_m, -sy / pixel_m
        raw = _shift(raw, dx, dy)
        # the per-pixel truth moves with it: each pixel shows the place the beam actually hit (scorers compare them)
        wd_true = _shift(np.asarray(wd_true, np.float32), dx, dy)
        h = _shift(np.asarray(h, np.float32), dx, dy)
        mat = _shift(np.asarray(mat), dx, dy, nearest=True)
        extra = {k: _shift(v, dx, dy, nearest=(k == "_normal")) if isinstance(v, np.ndarray) and v.ndim >= 2 else v
                 for k, v in extra.items()}
    if height >= 8:                                       # every pixel blurred at its own defocus
        raw = _depth_blur(raw, wd_true, wd_set, st, column, pixel_m)
    elif abs(st.stage["t"]) > 0.5 and height >= 24:       # tilted: focus changes from top to bottom
        bands = 6
        out = np.empty_like(raw)
        edges = np.linspace(0, height, bands + 1).astype(int)
        for b in range(bands):
            r0, r1 = edges[b], edges[b + 1]
            dz = wd_set - float(np.median(wd_true[r0:r1]))
            bu, bv, ba, _, _ = column.psf(st, dz)
            out[r0:r1] = blur_ellipse(raw, bu / pixel_m, bv / pixel_m, ba)[r0:r1]
        raw = out
    else:
        raw = blur_ellipse(raw, su / pixel_m, sv / pixel_m, ang)

    # shot noise: incident electrons per pixel x collection efficiency
    cal = getattr(st, "cal", None) or {}
    eff = dict(DET_EFF, **(cal.get("detector_efficiency") or {}))
    ne = st.current * st.dwell / E * eff.get(st.detector, 0.3)
    k = (cal.get("detected_electrons_per_incident") or {}).get(st.detector)
    if k:                                              # calibrated: mean detected electrons = k x incident electrons
        present = raw[raw > 0]
        ne = st.current * st.dwell / E * float(k) / max(float(present.mean()) if present.size else 1.0, 1e-6)
    ref = reference_level("AsB" if st.detector == "aBSD" else st.detector, kv)
    clean = np.clip(raw, 0, None) * ne                       # mean detected electrons per pixel (truth)
    if ne < 5e4:
        img = rng.poisson(np.clip(raw, 0, None) * ne).astype(np.float32) / ne
    else:
        img = raw
    img = img * (0.3 / ref)                                          # reference material: dark grey
    img = img + rng.normal(0, 0.01, img.shape).astype(np.float32)   # amplifier
    truth.update(beam=True, defocus_m=defocus_c, probe_fwhm_m=column.probe_size(st.volts, st.current, st.aperture, st.wd),
                 psf_sigma_m=(su, sv), astig_deg=math.degrees(ang), aperture_image_shift_m=(sx, sy),
                 interaction_range_m=rng_nm * 1e-9, electrons_per_pixel=ne,
                 true_wd_m=float(np.median(centre)), stub=spec.stub_at(st.stage["x"] * 1e3, st.stage["y"] * 1e3))
    truth.update(probe_d50_m=2.0 * math.sqrt(2.0 * math.log(2.0) * su * sv), detector=st.detector, eht_kv=kv,
                 wd_reported_m=float(st.wd), probe_current_A=float(st.current), dwell_s=float(st.dwell),
                 stage={k: float(v) for k, v in st.stage.items()})
    truth["_material"] = mat
    truth["_height_nm"] = h
    truth["_wd_true_m"] = np.asarray(wd_true, np.float32)
    truth["_clean"] = np.asarray(clean, np.float32)
    truth.update(extra)
    return _to8(img, st), truth


def absd_signal(bsd, st):
    """The annular BSD (DP_ABSD_SEGMENT: one segment A-D, or their sum "A+B+C+D"), with the segments' hidden gains
    and offsets (twin truth: bsd_gain, bsd_offset), as a calibration on flat ground or by segment pairs finds them."""
    hid = getattr(st, "hidden", {}) or {}
    g = hid.get("bsd_gain", (1.0, 1.0, 1.0, 1.0))
    o = hid.get("bsd_offset", (0.0, 0.0, 0.0, 0.0))
    seg = str(getattr(st, "absd_segment", "A+B+C+D")).upper().replace(" ", "")
    use = [k for k, n in enumerate(ABSD_SEGMENTS) if n in seg] or [0, 1, 2, 3]
    out = sum(g[k] * np.asarray(bsd[k], np.float32) + o[k] for k in use)
    return np.asarray(out, np.float32) / len(use)


def _use_scene3d(st):
    """3-D stubs always; the height-field stubs when the stage is tilted or rotated."""
    x, y = st.stage["x"] * 1e9, st.stage["y"] * 1e9
    name = scene3d.pivot_stub(x, y)[0]
    return name in scene3d.STUBS3D or abs(st.stage["t"]) > 0.01 or abs(((st.stage["r"] + 180.0) % 360.0) - 180.0) > 0.01


def _gbuffer(st, width, height, pixel_m, view_width=None):
    """G-buffer of the present view (scene3d): scan rotation, beam shift, drift and stage error as in scan_grid."""
    p = pixel_m * 1e9
    cal = getattr(st, "cal", None) or {}
    sc = cal.get("scan") or {}
    rot = float(sc.get("rotation_sign", 1.0)) * (st.scanrot_deg if st.scanrot_on else 0.0)
    phi = -math.radians(rot + float(sc.get("offset_deg", 0.0)))
    c, s = math.cos(phi), math.sin(phi)
    A = np.array([[c, -s], [s, c]])
    if sc.get("mirror"):
        A = A @ np.diag([1.0, -1.0])
    b = cal.get("beam_shift_nm_per_pct") or [[100.0, 0.0], [0.0, 100.0]]
    if cal.get("beam_shift_ref_field_um"):
        f = pixel_m * (view_width or width) * 1e6 / float(cal["beam_shift_ref_field_um"])
        b = [[b[0][0] * f, b[0][1] * f], [b[1][0] * f, b[1][1] * f]]
    err = getattr(st, "stage_err", None) or [0.0, 0.0]
    off = (b[0][0] * st.beamshift_x + b[0][1] * st.beamshift_y + st.drift[0] + err[0] * 1e9,
           b[1][0] * st.beamshift_x + b[1][1] * st.beamshift_y + st.drift[1] + err[1] * 1e9)
    X, Y = st.stage["x"] * 1e9, st.stage["y"] * 1e9
    name, cx, cy = scene3d.pivot_stub(X, Y)
    view = scene3d.View(stub=name, centre=(cx, cy), stage=(X, Y), tilt_deg=float(st.stage["t"]),
                        rot_deg=float(sc.get("stage_r_sign", 1.0)) * float(st.stage["r"]), width=width, height=height,
                        pixel_nm=p, A=A, off=off, seed=st.specimen_seed, detail_nm=p)
    return scene3d.render_gbuffer(view), A


def _depth_blur(raw, wd_true, wd_set, st, column, pixel_m, max_bins=10):
    """Every pixel blurred by the probe at its own defocus (bins of working distance)."""
    lo, hi = float(np.percentile(wd_true, 0.5)), float(np.percentile(wd_true, 99.5))
    s_lo = max(column.psf(st, wd_set - lo)[:2]); s_hi = max(column.psf(st, wd_set - hi)[:2])
    s_mid = max(column.psf(st, wd_set - 0.5 * (lo + hi))[:2])
    spread = max(s_lo, s_hi, s_mid) / max(min(s_lo, s_hi, s_mid), 1e-12)
    nb = 1 if spread < 1.3 else int(min(max_bins, max(2, math.ceil(math.log(spread) / math.log(1.3)))))
    if nb == 1:
        su, sv, ang, _, _ = column.psf(st, wd_set - 0.5 * (lo + hi))
        return blur_ellipse(raw, su / pixel_m, sv / pixel_m, ang)
    edges = np.linspace(lo, hi, nb + 1)
    which = np.clip(np.searchsorted(edges, wd_true, side="right") - 1, 0, nb - 1)
    out = np.empty_like(raw)
    for k in range(nb):
        scene3d.check()
        sel = which == k
        if not sel.any():
            continue
        su, sv, ang, _, _ = column.psf(st, wd_set - 0.5 * (edges[k] + edges[k + 1]))
        out[sel] = blur_ellipse(raw, su / pixel_m, sv / pixel_m, ang)[sel]
    return out


def _shift(img, dx, dy, nearest=False):
    """Move an image or a per-pixel map by (dx, dy) pixels (edges reflected); nearest=True for labels (material)."""
    a = np.asarray(img)
    work = a if a.dtype in (np.uint8, np.uint16, np.int16, np.float32, np.float64) else a.astype(np.float32)
    m = np.float32([[1, 0, dx], [0, 1, dy]])
    flags = cv2.INTER_NEAREST if nearest else cv2.INTER_LINEAR
    warp = lambda x: cv2.warpAffine(np.ascontiguousarray(x), m, (a.shape[1], a.shape[0]), flags=flags,
                                    borderMode=cv2.BORDER_REFLECT)
    out = np.stack([warp(work[..., k]) for k in range(a.shape[2])], -1) if a.ndim == 3 else warp(work)
    return out.astype(a.dtype, copy=False)


def _to8(img, st):
    bc = (getattr(st, "cal", None) or {}).get("brightness_contrast") or {}   # calibration: SmartSEM's B / C -> grey
    g = 2.0 ** ((st.contrast - 50.0) / float(bc.get("contrast_doubling_pct", 10.0)))
    out = 0.5 + (img - 0.4) * g * 1.2 + (st.brightness - 50.0) * float(bc.get("brightness_per_pct", 0.02))
    return (np.clip(out, 0, 1) * 255 + 0.5).astype(np.uint8)
