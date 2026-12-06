"""Ray diagram of the twin's column: the page's COL block (columnSetup ... columnReport).

First-order (paraxial) ray tracing with thin-lens, deflector, quadrupole and aperture transfer steps on rays
(x, x', y, y'), in the spirit of TemGym (Landers et al.). The column is schematic: z positions are not to scale,
lateral distances and angles are exaggerated so that misalignments of a few µm or mrad become visible. Every element
takes its strength and its error from the twin's controls and hidden misalignments.

report() answers the "column" bridge command: the diagram as SVG and PNG and the beam at the key planes. The SVG is the
page's, character for character; the PNG is drawn here with Pillow (the page uses its canvas), so its pixels differ.

In STEM the camera length maps scattering angles onto the detector annuli (r = CL x theta).
"""

import base64
import io
import math
import re
from decimal import ROUND_HALF_UP, Decimal

from .core import js_num, DET_ORDER
from .jsmath import O, clamp, hyp, sub

Z = O(gun=20, gdef=58, c1=125, c2=225, c2ap=247, cstig=270, def1=305, def2=342, spec=400, obj=450, sa=560, shift=585,
      int=620, dp=680, proj=710, haadf=745, screen=766, det=800)
ZEND, W = 820, 42            # drawing height (mm of schematic column) and half width (mm)
KT = 0.004                   # diagram rad per mrad of beam tilt / scattering angle (TEM)
UM = 0.6                     # diagram mm per µm of beam position at the specimen
G = 1.15                     # diagram mm per mm of detector radius (STEM)
ZSPEC = 0.5                  # diagram mm per µm of specimen height / per 1000 nm of objective focus
# the page reads these from its style sheet (default theme)
COLOURS = O(ink="#dde4ec", mut="#8a97a7", line="#465363", acc="#e6ad48", sc="#5ac8e6", bad="#e5534b", det="#9b7be0", bg="#1f262f")


def fixed(v, d):
    """JavaScript toFixed: the exact value of the double, rounded half up."""
    s = str(Decimal(float(v)).quantize(Decimal(1).scaleb(-d), rounding=ROUND_HALF_UP))
    return "0" + s[2:] if s.startswith("-0") and float(s) == 0 else s


def num(v, d):
    """+(v.toFixed(d)) as a number."""
    f = float(fixed(v, d))
    return int(f) if f.is_integer() else f


class ColumnDiagram:
    def __init__(self, col, on_screen):
        self.col = col
        self.on_screen = on_screen           # callable: the screen is in the beam path
        self.opt = O(rays=15, errors=True, view="both", scatter=True)

    # ------------------------------------------------------------------ the column for the current state
    def setup(self):
        col = self.col
        S, Hd, LENS = col.S, col.H, col.LENS
        m = col.model()
        st, on = col.stem_on(), S.ht > 0 and S.beam and S.valves
        E = self.opt.errors
        z0 = (lambda v: v) if E else (lambda v: O(x=0, y=0))
        # gun: source position (gun shift), cone direction (gun tilt)
        gunE, gsE = z0(sub(S.gun, Hd.gun)), z0(sub(S.gshift, Hd.gs))
        # C1: crossover below C1 (stronger at higher spot number)
        v1 = 46 - (S.spot - 1) * 24 / 8
        u1 = Z.c1 - Z.gun
        f1, zX1 = 1 / (1 / u1 + 1 / v1), Z.c1 + v1
        # C2: second crossover above (+) / below (-) the specimen
        if st:                                              # STEM: probe defocus
            zcS = -60 * math.tanh(((m.dfEff if E else S.dfc) + col.STEM.kI * (S.bright - col.XO)) / 2500)
        else:
            lmf = LENS.lmIllum if m.lm else 1
            zc = LENS.Kc2 * lmf * lmf * (S.bright / 100 - col.XO / 100)
            zcS = 125 * math.tanh(zc / 4e6)
        zX2 = Z.spec - zcS
        u2, v2 = Z.c2 - zX1, zX2 - Z.c2
        f2 = 1 / (1 / u2 + 1 / v2)
        # C2 aperture (offset: 1 unit = 20 µm -> 2 mm), condenser stigmator (quadrupole)
        ap = col.C2S[S.c2.size] if S.c2["in"] else None
        apOff = z0(sub(S.c2, col.ap_centre("c2")))
        ce = z0(sub(S.c2stig, Hd.cs))
        q, qth = 0.012 * hyp(ce), math.atan2(ce.y, ce.x) / 2
        # beam deflector pair: tilt off the objective axis and shift at the specimen
        tilt = O(x=S.btilt.x + col.DW.x, y=S.btilt.y + col.DW.y)
        tau = sub(tilt, Hd.tau) if E else tilt
        ppxE, ppyE, bsE = z0(sub(S.ppx, Hd.ppx)), z0(sub(S.ppy, Hd.ppy)), z0(sub(S.bs, Hd.bs))
        shNm = O(x=bsE.x * 2500 + LENS.pivot * (ppxE.x * tilt.x + ppyE.x * tilt.y),
                 y=bsE.y * 2500 + LENS.pivot * (ppxE.y * tilt.x + ppyE.y * tilt.y))
        Sh, T = O(x=shNm.x / 1000 * UM, y=shNm.y / 1000 * UM), O(x=tau.x * KT, y=tau.y * KT)
        dA, dB = Z.spec - Z.def1, Z.spec - Z.def2

        def kick(a):
            k1 = (Sh[a] - dB * T[a]) / (dA - dB)
            return [k1, T[a] - k1]
        # specimen height (1 µm -> 0.5 mm) and objective focus (1000 nm -> 0.5 mm): in focus when dfEff = 0
        zE = m.zE if E else 0
        zs = Z.spec - clamp(zE * ZSPEC, -14, 14)
        dfc = S.dfLM if m.lm else S.dfc
        zf = Z.spec + clamp(dfc / 1000 * ZSPEC, -14, 14) - (col.HYST.obj / 1000 * ZSPEC if E and S.drift else 0)
        fo = 1 / (1 / (Z.obj - zf) + 1 / (Z.sa - Z.obj))
        zBFP = Z.obj + fo
        objE, objIn = z0(sub(S.obj, col.ap_centre("obj"))), bool(S.obj["in"] and not m.lm)
        saE, projE = z0(sub(S.sa, col.ap_centre("sa"))), z0(sub(S.proj, Hd.proj))
        diff = st or S.mode == "diff"
        # projector system: image (SA plane) or diffraction (BFP) onto the dp plane, then the screen / detectors
        uI, vI = Z.int - (zBFP if diff else Z.sa), Z.dp - Z.int
        fi = 1 / (1 / uI + 1 / vI)
        fp = 1 / (1 / (Z.proj - Z.dp) + 1 / (Z.screen - Z.proj))
        return O(m=m, st=st, on=on, gunE=gunE, gsE=gsE, f1=f1, zX1=zX1, f2=f2, zX2=zX2, zcS=zcS, ap=ap, apOff=apOff, q=q,
                 qth=qth, ce=ce, kx=kick("x"), ky=kick("y"), tau=tau, Sh=Sh, zs=zs, zf=zf, fo=fo, zBFP=zBFP, objE=objE,
                 objIn=objIn, saE=saE, projE=projE, diff=diff, fi=fi, fp=fp, kS=KT, screenIn=self.on_screen(), bsE=bsE,
                 ppxE=ppxE, ppyE=ppyE, zE=zE, dfc=dfc, tilt=tilt)

    def trace(self, c, r0, from_spec=False, stop_at_spec=False):
        """One ray; O(pts=[[z, x, y]...], end="ok"|"ap"|"bore"|"spec"|"screen", x, y, tx, ty, z)."""
        col = self.col
        S = col.S
        st = O(x=r0["x"], tx=r0["tx"], y=r0["y"], ty=r0["ty"], z=r0["z"])
        pts = [[st.z, st.x, st.y]]

        def go(z1):
            st.x += st.tx * (z1 - st.z)
            st.y += st.ty * (z1 - st.z)
            st.z = z1
            pts.append([st.z, st.x, st.y])

        def lens(zz, f, bore=W * 0.95):
            go(zz)
            if abs(st.x) > bore or abs(st.y) > bore:
                return False
            st.tx -= st.x / f
            st.ty -= st.y / f
            return True

        def apert(zz, r, o):
            go(zz)
            return math.hypot(st.x - o.x, st.y - o.y) <= r

        def out(end, det=None):
            return O(pts=pts, end=end, x=st.x, y=st.y, tx=st.tx, ty=st.ty, z=st.z, det=det)

        def on_det(d):                                      # detector radii (mm) of the twin's scanning detectors
            R, r = col.STEM.dets[d].rings, math.hypot(st.x, st.y) / G
            return R[0][0] <= r <= R[-1][1]
        sd = S.stem.det
        if not from_spec:
            if not lens(Z.c1, c.f1):
                return out("bore")
            if not lens(Z.c2, c.f2):
                return out("bore")
            if c.ap and not apert(Z.c2ap, c.ap.d * 0.06, O(x=c.apOff.x * 2, y=c.apOff.y * 2)):
                return out("ap")
            go(Z.cstig)
            if c.q:
                cs, sn = math.cos(c.qth), math.sin(c.qth)
                u, v = st.x * cs + st.y * sn, -st.x * sn + st.y * cs
                tu, tv = -c.q * u, c.q * v
                st.tx += tu * cs - tv * sn
                st.ty += tu * sn + tv * cs
            go(Z.def1)
            st.tx += c.kx[0]
            st.ty += c.ky[0]
            go(Z.def2)
            st.tx += c.kx[1]
            st.ty += c.ky[1]
            go(c.zs)
            if stop_at_spec:
                return out("spec")
        if not lens(Z.obj, c.fo):
            return out("bore")
        if c.objIn:
            k = c.fo * KT
            if not apert(c.zBFP, col.OBJS[S.obj.size].r * k, O(x=c.objE.x * k, y=c.objE.y * k)):
                return out("ap")
        if S.sa["in"] and not c.st and not apert(Z.sa, col.SAS[S.sa.size].d * 0.045, O(x=c.saE.x * 0.45, y=c.saE.y * 0.45)):
            return out("ap")
        go(Z.shift)
        st.tx += c.projE.x * 0.03
        st.ty += c.projE.y * 0.03
        if not lens(Z.int, c.fi, 1e9):
            return out("bore")
        if not lens(Z.proj, c.fp, 1e9):
            return out("bore")
        if c.st:
            go(Z.haadf)
            if sd.HAADF["in"] and on_det("HAADF"):
                return out("det", "HAADF")
        if c.screenIn:
            go(Z.screen)
            return out("screen")
        go(Z.det)
        if c.st:
            for d in DET_ORDER:
                if d != "HAADF" and sd.get(d) and sd[d]["in"] and (not col.STEM.dets[d].get("panther") or S.stem.panther) and on_det(d):
                    return out("det", d)
        return out("ok")

    def camera_length(self, c, starts, axis):
        """columnCL (STEM): the probe cone at the specimen sets the angle scale (BF-disc edge = alpha); the projector is
        then set so that a scattering angle theta lands at r = CL x theta on the lower detector plane."""
        k, mid = ("tx" if axis == "x" else "ty"), starts[len(starts) // 2]
        edge = max([abs(h[k] - mid[k]) for h in starts] + [0])
        c.kS = edge / (c.m.alpha * 1000) if edge > 0 and c.m.alpha > 0 else KT
        fp, scr = c.fp, c.screenIn
        c.fp, c.screenIn = 1e12, False
        tr = self.trace(c, {"z": c.zs, "x": 0, "y": 0, "tx": 1e-3, "ty": 0}, from_spec=True)
        c.fp, c.screenIn = fp, scr
        pp = next((p for p in tr.pts if abs(p[0] - Z.proj) < 1e-9), None)
        if not pp:
            return
        xp, D = pp[1], Z.det - Z.proj
        target = self.col.cl_mm() * G * 1e-3 / c.kS * 1e-3
        den = D * xp
        inv = (xp + D * tr.tx - target) / den if den else math.inf
        if math.isfinite(inv) and abs(inv) > 1e-6:
            c.fp = 1 / inv

    def rays(self, c, axis):
        """All rays of one view (axis "x" or "y"): the illumination fan from the gun, Bragg beams from the specimen."""
        S = self.col.S
        n, em, rays, starts = self.opt.rays, 0.022, [], []
        gx, gy, sx, sy = c.gunE.x * 0.012, c.gunE.y * 0.012, c.gsE.x * 1.2, c.gsE.y * 1.2
        for i in range(n):
            u = 0 if n == 1 else -1 + 2 * i / (n - 1)
            tr = self.trace(c, {"z": Z.gun, "x": sx, "y": sy, "tx": gx + (em * u if axis == "x" else 0),
                                "ty": gy + (em * u if axis == "y" else 0)}, stop_at_spec=True)
            if tr.end != "spec":
                rays.append(O(pts=tr.pts, kind="ill", end=tr.end))
            else:
                starts.append(tr)
        if c.st and starts:
            self.camera_length(c, starts, axis)
        for h in starts:
            tr = self.trace(c, {"z": h.z, "x": h.x, "y": h.y, "tx": h.tx, "ty": h.ty}, from_spec=True)
            rays.append(O(pts=h.pts + tr.pts[1:], kind="ill", end=tr.end))
        # scattered rays from the illuminated specimen: Bragg beams (TEM) or scattering angles towards the detectors (STEM)
        if self.opt.scatter and starts and c.on and S.spec:
            angs = [a * c.kS for a in (18, 35, 60, 110, 170)] if c.st else [k * (c.m.thetaG or 10) * KT for k in (1, 2)]
            step = max(1, len(starts) // 4)
            for h in ([starts[len(starts) // 2]] if c.st else [s for i, s in enumerate(starts) if i % step == 1]):
                for a in angs:
                    for s in (-1, 1):
                        tr = self.trace(c, {"z": h.z, "x": h.x, "y": h.y, "tx": h.tx + (s * a if axis == "x" else 0),
                                            "ty": h.ty + (s * a if axis == "y" else 0)}, from_spec=True)
                        rays.append(O(pts=tr.pts, kind="sc", end=tr.end))
        return rays

    def planes(self, c):
        """Beam centroid and width at the key planes (for the Workbench / scripts)."""
        n, em, out = 41, 0.022, {}
        for name, z in (("c2_aperture", Z.c2ap), ("specimen", c.zs), ("back_focal_plane", c.zBFP), ("sa_plane", Z.sa), ("screen", Z.screen)):
            xs, ys = [], []
            for i in range(n):
                u = -1 + 2 * i / (n - 1)
                for ax in ("x", "y"):
                    tr = self.trace(c, {"z": Z.gun, "x": c.gsE.x * 1.2, "y": c.gsE.y * 1.2, "tx": c.gunE.x * 0.012 + (em * u if ax == "x" else 0),
                                        "ty": c.gunE.y * 0.07 + (em * u if ax == "y" else 0)})
                    for k in range(1, len(tr.pts)):          # interpolate the ray where it crosses z
                        a, b = tr.pts[k - 1], tr.pts[k]
                        if a[0] <= z + 1e-9 and b[0] >= z - 1e-9:
                            w = (z - a[0]) / (b[0] - a[0]) if b[0] > a[0] else 0
                            xs.append(a[1] + w * (b[1] - a[1]))
                            ys.append(a[2] + w * (b[2] - a[2]))
                            break
            mean = lambda a: sum(a) / (len(a) or 1)
            out[name] = {"z_mm": num(z, 2), "rays": len(xs), "centre_mm": [num(mean(xs), 3), num(mean(ys), 3)],
                         "half_width_mm": num(0.5 * (max(xs) - min(xs)), 3) if xs else 0}
        return out

    # ------------------------------------------------------------------ drawing: a list of primitives
    def ops(self, Wpx, Hpx, view=None, compact=False):
        col = self.col
        S = col.S
        c, ops, K = self.setup(), [], COLOURS
        vw, cp = view or self.opt.view, bool(compact)
        views = ["x", "y"] if vw == "both" else [vw]
        gutL, gutR, top, bot, gap = (74 if cp else 118), (4 if cp else 8), 20, 14, (12 if cp else 26)
        pw, ph = (Wpx - gutL - gutR - gap * (len(views) - 1)) / len(views), Hpx - top - bot
        pyz = lambda z: top + z / ZEND * ph
        ops.append({"t": "rect", "x": 0, "y": 0, "w": Wpx, "h": Hpx, "fill": K.bg})
        gun = f"Gun ({col.GUN})"
        SHORT = {gun: "Gun", "C2 aperture": "C2 ap.", "Cond. stigmator": "C. stig", "Beam deflectors": "Deflectors",
                 "Obj. aperture": "Obj. ap.", "SA aperture": "SA ap.", "Image plane": "Image pl.", "Diffr. shift": "Diff. shift",
                 "Intermediate": "Interm.", "BF / DF / Ceta": "BF/DF/Ceta"}

        def lab(z, s, s2=None):
            ops.append({"t": "text", "x": 3 if cp else 6, "y": pyz(z) + 4, "s": SHORT.get(s, s) if cp else s, "c": K.ink,
                        "size": 10 if cp else 11.5})
            if s2 and (not cp or re.search(r"intensity|Z |focus|µm|CL ", s2)):
                ops.append({"t": "text", "x": 3 if cp else 6, "y": pyz(z) + (14 if cp else 17), "s": s2, "c": K.mut,
                            "size": 8.5 if cp else 10})
        lab(Z.gun, gun, f"spot {js_num(S.spot)}")
        lab(Z.c1, "C1 lens")
        lab(Z.c2, "C2 lens", f"intensity {fixed(S.bright, 1)} %")
        lab(Z.c2ap + 10, "C2 aperture", c.ap.n if c.ap else "out")
        if not cp:
            lab(Z.cstig + 9, "Cond. stigmator")
        lab(Z.def1, "Beam deflectors", "shift / tilt")
        lab(c.zs - 6, "Specimen", f"Z {fixed(S.stage.z, 2)} µm")
        lab(Z.obj + 8, "Objective", f"focus {js_num(math.floor(S.dfc + 0.5))} nm")
        if c.objIn:
            lab(c.zBFP + 12, "Obj. aperture", col.OBJS[S.obj.size].n.split("·")[-1].strip())
        if S.sa["in"] and not c.st:
            lab(Z.sa + 8, "SA aperture", col.SAS[S.sa.size].n)
        else:
            lab(Z.sa - 2, "Image plane")
        lab(Z.shift + 4, "Diffr. shift" if c.diff else "Image shift")
        lab(Z.int, "Intermediate", f"CL {js_num(col.cl_mm() if c.st else S.tem_cl_mm)} mm" if c.diff else "image")
        lab(Z.proj, "Projector")
        if c.st:
            lab(Z.haadf - 4, "HAADF")
        lab(Z.screen, "Screen", "in" if c.screenIn else "lifted")
        lab(Z.det, "BF / DF / Ceta" if c.st else "BM-Ceta")
        for vi, ax in enumerate(views):
            x0 = gutL + vi * (pw + gap)
            cx = x0 + pw / 2
            pxx = lambda v: cx + v / W * (pw / 2)
            ops.append({"t": "text", "x": cx, "y": 12, "s": "x–z view" if ax == "x" else "y–z view", "c": K.mut, "size": 11, "align": "center"})
            ops.append({"t": "line", "pts": [[cx, pyz(0)], [cx, pyz(ZEND)]], "c": K.line, "w": 1, "dash": [3, 4]})      # optic axis

            def hl(z, w, cc, lw=1.5, dash=None):
                ops.append({"t": "line", "pts": [[pxx(-w), pyz(z)], [pxx(w), pyz(z)]], "c": cc, "w": lw, "dash": dash})

            def lensG(z, w=W * 0.9):
                ops.append({"t": "ellipse", "cx": cx, "cy": pyz(z), "rx": w / W * pw / 2, "ry": 4.5, "c": K.mut, "w": 1.2})
                ops.append({"t": "line", "pts": [[pxx(-w), pyz(z) - 7], [pxx(-w), pyz(z) + 7]], "c": K.mut, "w": 3})
                ops.append({"t": "line", "pts": [[pxx(w), pyz(z) - 7], [pxx(w), pyz(z) + 7]], "c": K.mut, "w": 3})

            def apG(z, r, o):
                ops.append({"t": "line", "pts": [[pxx(-W), pyz(z)], [pxx(max(-W, o - r)), pyz(z)]], "c": K.ink, "w": 3.5})
                ops.append({"t": "line", "pts": [[pxx(min(W, o + r)), pyz(z)], [pxx(W), pyz(z)]], "c": K.ink, "w": 3.5})

            def coil(z):
                for s in (-1, 1):
                    ops.append({"t": "rect", "x": pxx(s * W * 0.86) - 4, "y": pyz(z) - 5, "w": 8, "h": 10, "fill": "none", "stroke": K.mut})
            pick = lambda v: v.x if ax == "x" else v.y
            ops.append({"t": "line", "pts": [[pxx(-5), pyz(4)], [pxx(0), pyz(Z.gun)], [pxx(5), pyz(4)]], "c": K.mut, "w": 1.5})      # gun
            coil(Z.gdef)
            lensG(Z.c1)
            lensG(Z.c2)
            if c.ap:
                apG(Z.c2ap, c.ap.d * 0.06, pick(c.apOff) * 2)
            for s in (-1, 1):
                ops.append({"t": "ellipse", "cx": pxx(s * W * 0.8), "cy": pyz(Z.cstig), "rx": 5, "ry": 5, "c": K.mut, "w": 1})
            coil(Z.def1)
            coil(Z.def2)
            # specimen (+ eucentric plane, dashed) and focused object plane
            ops.append({"t": "line", "pts": [[pxx(-W * 0.45), pyz(Z.spec)], [pxx(W * 0.45), pyz(Z.spec)]], "c": K.line, "w": 1, "dash": [2, 3]})
            if S.spec:
                ops.append({"t": "rect", "x": pxx(-W * 0.38), "y": pyz(c.zs) - 2, "w": W * 0.76 / W * pw / 2 * 1, "h": 4, "fill": K.mut})
            if not c.st and S.mode == "img":
                ops.append({"t": "line", "pts": [[pxx(-W * 0.3), pyz(c.zf)], [pxx(W * 0.3), pyz(c.zf)]], "c": K.acc, "w": 1, "dash": [1, 3]})
            lensG(Z.obj)
            if c.objIn:
                k = c.fo * KT
                apG(c.zBFP, col.OBJS[S.obj.size].r * k, pick(c.objE) * k)
            else:
                ops.append({"t": "line", "pts": [[pxx(-W * 0.25), pyz(c.zBFP)], [pxx(W * 0.25), pyz(c.zBFP)]], "c": K.line, "w": 1, "dash": [1, 3]})
            if S.sa["in"] and not c.st:
                apG(Z.sa, col.SAS[S.sa.size].d * 0.045, pick(c.saE) * 0.45)
            coil(Z.shift)
            lensG(Z.int)
            rays = self.rays(c, ax)       # sets c.fp (STEM camera length) before the projector is drawn
            lensG(Z.proj)
            if c.st:
                def ring(z, d, lit):
                    R = col.STEM.dets[d].rings
                    r1, r2 = R[0][0] * G, R[-1][1] * G
                    for s in (-1, 1):
                        xa, xb = pxx(s * r1), pxx(s * min(r2, W))
                        ops.append({"t": "rect", "x": min(xa, xb), "y": pyz(z) - 3, "w": abs(xb - xa) or 2, "h": 6,
                                    "fill": K.det if lit else "none", "stroke": K.det})
                ring(Z.haadf, "HAADF", S.stem.det.HAADF["in"])
                if not c.screenIn:
                    for d in DET_ORDER:
                        if d != "HAADF" and S.stem.det.get(d) and S.stem.det[d]["in"] and (not col.STEM.dets[d].get("panther") or S.stem.panther):
                            ring(Z.det, d, True)
            hl(Z.screen, W * 0.92, K.ink if c.screenIn else K.line, 2.5 if c.screenIn else 1, None if c.screenIn else [5, 4])
            if not c.st or not c.screenIn:
                hl(Z.det, W * 0.35, K.mut, 2)
            ops.append({"t": "clip", "x": x0, "y": top, "w": pw, "h": ph})
            if c.on:
                for r in rays:
                    pts = [[pxx(clamp(p[1] if ax == "x" else p[2], -W * 20, W * 20)), pyz(p[0])] for p in r.pts]
                    sc = r.kind == "sc"
                    ops.append({"t": "line", "pts": pts, "c": K.sc if sc else K.acc, "w": 0.9 if sc else 1.1, "a": 0.75 if sc else 0.85})
                    if r.end in ("ap", "bore"):
                        ops.append({"t": "dot", "x": pts[-1][0], "y": pts[-1][1], "r": 2.2, "fill": K.bad})
                    if r.end == "det":
                        ops.append({"t": "dot", "x": pts[-1][0], "y": pts[-1][1], "r": 2.2, "fill": K.det})
            ops.append({"t": "unclip"})
        if not c.on:
            ops.append({"t": "text", "x": Wpx / 2 + gutL / 2, "y": Hpx / 2, "s": "Beam off: switch on HT, valves and beam", "c": K.mut,
                        "size": 13, "align": "center"})
        if not cp:
            ops.append({"t": "text", "x": Wpx - 6, "y": Hpx - 4, "c": K.mut, "size": 9.5, "align": "right",
                        "s": f"schematic · lateral ×≈{js_num(math.floor(1e3 * UM + 0.5))} (beam position), angles exaggerated"})
        return ops, c

    @staticmethod
    def svg(ops, Wd, Hd):
        e = lambda s: str(s).replace("&", "&amp;").replace("<", "&lt;")
        f = lambda v: js_num(num(v, 2))
        out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{js_num(Wd)}" height="{js_num(Hd)}" viewBox="0 0 {js_num(Wd)} {js_num(Hd)}" '
               'font-family="IBM Plex Sans, Helvetica, Arial, sans-serif">']
        nclip = 0
        for o in ops:
            t = o["t"]
            if t == "clip":
                nclip += 1
                out.append(f'<clipPath id="cp{nclip}"><rect x="{f(o["x"])}" y="{f(o["y"])}" width="{f(o["w"])}" height="{f(o["h"])}"/></clipPath>'
                           f'<g clip-path="url(#cp{nclip})">')
                continue
            if t == "unclip":
                out.append("</g>")
                continue
            a = f' opacity="{js_num(o["a"])}"' if o.get("a") is not None else ""
            d = f' stroke-dasharray="{" ".join(js_num(v) for v in o["dash"])}"' if o.get("dash") else ""
            if t == "rect":
                stroke = f' stroke="{o["stroke"]}"' if o.get("stroke") else ""
                out.append(f'<rect x="{f(o["x"])}" y="{f(o["y"])}" width="{f(o["w"])}" height="{f(o["h"])}" fill="{o.get("fill") or "none"}"{stroke}/>')
            elif t == "line":
                pts = " ".join(f(p[0]) + "," + f(p[1]) for p in o["pts"])
                out.append(f'<polyline points="{pts}" fill="none" stroke="{o["c"]}" stroke-width="{js_num(o.get("w") or 1)}"{a}{d}/>')
            elif t == "ellipse":
                out.append(f'<ellipse cx="{f(o["cx"])}" cy="{f(o["cy"])}" rx="{f(o["rx"])}" ry="{f(o["ry"])}" fill="none" stroke="{o["c"]}" '
                           f'stroke-width="{js_num(o.get("w") or 1)}"/>')
            elif t == "dot":
                out.append(f'<circle cx="{f(o["x"])}" cy="{f(o["y"])}" r="{js_num(o["r"])}" fill="{o["fill"]}"/>')
            elif t == "text":
                anchor = {"center": "middle", "right": "end"}.get(o.get("align"), "start")
                out.append(f'<text x="{f(o["x"])}" y="{f(o["y"])}" font-size="{js_num(o.get("size") or 11)}" fill="{o["c"]}" '
                           f'text-anchor="{anchor}">{e(o["s"])}</text>')
        out.append("</svg>")
        return "\n".join(out)

    @staticmethod
    def png(ops, Wd, Hd):
        """The primitives drawn with Pillow (base64 PNG)."""
        from PIL import Image, ImageDraw, ImageFont
        img = Image.new("RGB", (int(Wd), int(Hd)), COLOURS.bg)
        fonts = {}

        def font(size):
            if size not in fonts:
                try:
                    fonts[size] = ImageFont.truetype("DejaVuSans.ttf", int(round(size)))
                except OSError:
                    fonts[size] = ImageFont.load_default()
            return fonts[size]
        layer, clip = img, None
        d = ImageDraw.Draw(layer, "RGBA")

        def rgba(c, a=1.0):
            c = c.lstrip("#")
            return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4)) + (int(round(255 * a)),)
        for o in ops:
            t = o["t"]
            if t == "clip":
                clip = (o["x"], o["y"], o["x"] + o["w"], o["y"] + o["h"])
                layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
                d = ImageDraw.Draw(layer, "RGBA")
            elif t == "unclip":
                box = tuple(int(round(v)) for v in clip)
                part = layer.crop(box)
                img.paste(part, box[:2], part)
                layer, clip = img, None
                d = ImageDraw.Draw(layer, "RGBA")
            elif t == "rect":
                box = [o["x"], o["y"], o["x"] + o["w"], o["y"] + o["h"]]
                if o.get("fill") and o["fill"] != "none":
                    d.rectangle(box, fill=rgba(o["fill"]))
                if o.get("stroke"):
                    d.rectangle(box, outline=rgba(o["stroke"]), width=1)
            elif t == "line":
                pts, col_, w = [tuple(p) for p in o["pts"]], rgba(o["c"], o.get("a", 1.0)), max(1, int(round(o.get("w") or 1)))
                if o.get("dash"):
                    on_, off = o["dash"][0], o["dash"][1]
                    for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
                        L = math.hypot(x2 - x1, y2 - y1)
                        s = 0.0
                        while s < L:
                            e_ = min(L, s + on_)
                            d.line([(x1 + (x2 - x1) * s / L, y1 + (y2 - y1) * s / L), (x1 + (x2 - x1) * e_ / L, y1 + (y2 - y1) * e_ / L)], fill=col_, width=w)
                            s += on_ + off
                else:
                    d.line(pts, fill=col_, width=w)
            elif t == "ellipse":
                d.ellipse([o["cx"] - o["rx"], o["cy"] - o["ry"], o["cx"] + o["rx"], o["cy"] + o["ry"]], outline=rgba(o["c"]),
                          width=max(1, int(round(o.get("w") or 1))))
            elif t == "dot":
                d.ellipse([o["x"] - o["r"], o["y"] - o["r"], o["x"] + o["r"], o["y"] + o["r"]], fill=rgba(o["fill"]))
            elif t == "text":
                anchor = {"center": "ms", "right": "rs"}.get(o.get("align"), "ls")
                fnt = font(o.get("size") or 11)
                try:
                    d.text((o["x"], o["y"]), o["s"], fill=rgba(o["c"]), font=fnt, anchor=anchor)
                except (ValueError, UnicodeEncodeError):      # the built-in bitmap font: no anchors, Latin-1 only
                    d.text((o["x"], o["y"] - 10), o["s"].encode("latin-1", "replace").decode("latin-1"), fill=rgba(o["c"]), font=fnt)
        buf = io.BytesIO()
        img.save(buf, "PNG")
        return base64.b64encode(buf.getvalue()).decode("ascii")

    # ------------------------------------------------------------------ the "column" bridge command
    def report(self, opts=None):
        opts = opts or {}
        saved = O(self.opt)
        for k in ("rays", "errors", "view", "scatter"):
            if k in opts:
                self.opt[k] = opts[k]
        try:
            Wc = opts.get("width") or 1200
            Hc = math.floor(Wc * (0.92 if self.opt.view == "both" else 1.25) + 0.5)
            ops, c = self.ops(Wc, Hc)
            mode = "STEM" if c.st else ("TEM diffraction" if self.col.S.mode == "diff" else "TEM imaging")
            return {"svg": self.svg(ops, Wc, Hc), "png": self.png(ops, Wc, Hc), "planes": self.planes(c), "mode": mode,
                    "errors_shown": self.opt.errors}
        finally:
            self.opt = saved
