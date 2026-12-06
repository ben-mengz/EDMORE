"""The page's observe-only routines that AutoScript runs through the "auto" bridge command.

AutoFunctions.RunBeamCentering and RunApertureCentering (C2) ask the twin for "beamshift" and "beam"; "gun" and
"c2stig" are the other two the command offers. They work as an operator does: change a control, look at the screen
(settle = two frames, then observe), never read the hidden misalignment.

The page's other alignment procedures (its Auto align tab) are not here: with a server they run in
tem_twin3/autoalign.py over AutoScript.
"""

import math



def hyp(c):
    return math.hypot(c["x"], c["y"])


class Routines:
    def __init__(self, engine):
        self.eng = engine
        self.busy = False

    # ------------------------------------------------------------------ helpers
    def settle(self):
        eng = self.eng
        eng.frame()
        eng.frame()
        return eng.img.observe()

    def need_beam(self):
        S = self.eng.col.S
        if not S.ht or not S.beam:
            raise ValueError("turn the high tension and beam on first")
        S.mode, S.wob = "img", "off"

    def find_beam(self):
        """If the focused spot is off the screen, find it with a spread beam first, as an operator would."""
        col = self.eng.col
        S = col.S
        col.beam_frac(0.03)
        o = self.settle()
        it = 0
        while it < 8 and o["current"] < 2e-4:
            # spread progressively; as a last resort pull the C2 aperture so the beam covers more of the screen
            w = None
            for f in (0.6, 1.4):
                col.beam_frac(f)
                w = self.settle()
                if w["current"] >= 2e-4:
                    break
            pulled = False
            if w["current"] < 2e-4 and S.c2["in"]:
                S.c2["in"] = False
                pulled = True
                w = self.settle()
            if w["current"] < 2e-4:
                if pulled:
                    S.c2["in"] = True
                raise ValueError("no beam on the screen even with a spread beam and no C2 aperture; check gun tilt")
            S.bs.x -= 1.2 * w["centroid"]["x"]
            S.bs.y -= 1.2 * w["centroid"]["y"]
            if pulled:
                S.c2["in"] = True
            col.beam_frac(0.03)
            o = self.settle()
            it += 1
        if o["current"] < 2e-4:
            raise ValueError("could not bring the focused beam onto the screen")

    # ------------------------------------------------------------------ routines
    def beam(self):
        """autoBeam: centre the beam and the C2 aperture at SA magnification (the Tecnai C2 procedure)."""
        col = self.eng.col
        S = col.S
        self.need_beam()
        saveMag, saveBright = S.mag, S.bright
        S.mag = col.MI.sa
        try:
            self.find_beam()
            self.beam_core()
        finally:
            S.mag, S.bright = saveMag, saveBright
            col.sync()

    def beam_core(self, useC2=True):
        col = self.eng.col
        S = col.S
        if useC2 and not S.c2["in"]:
            S.c2["in"] = True
            col.log("inserted C2 aperture")

        def clampv(x, y, lim):
            n = math.hypot(x, y)
            return (x * lim / n, y * lim / n) if n > lim else (x, y)
        # calibrate the beam-shift response on the focused spot
        col.beam_frac(0.03)
        o = self.settle()
        c0 = o["centroid"]
        S.bs.x += 0.1
        o1 = self.settle()
        S.bs.x -= 0.1
        gBs = (o1["centroid"]["x"] - c0["x"]) / 0.1
        if not (0.3 < gBs < 3):
            gBs = 1                                          # implausible: use the nominal calibration
        gAp = None
        for it in range(16):
            col.beam_frac(0.03)
            o = self.settle()
            if o["current"] < 2e-4:
                self.find_beam()
                o = self.settle()
            dx, dy = clampv(o["centroid"]["x"] / gBs, o["centroid"]["y"] / gBs, 0.5)
            S.bs.x -= dx
            S.bs.y -= dy
            if not useC2:
                o = self.settle()
                if o["current"] >= 2e-4 and hyp(o["centroid"]) < 0.004 and it > 0:
                    break
                continue
            col.beam_frac(0.94)
            o = self.settle()
            if o["current"] < 2e-4:
                continue
            if gAp is None:
                s0 = o["centroid"]
                S.c2.x += 0.05
                oc = self.settle()
                S.c2.x -= 0.05
                gAp = (oc["centroid"]["x"] - s0["x"]) / 0.05
                if not (0.2 < gAp < 2):
                    gAp = 0.85
            dx, dy = clampv(o["centroid"]["x"] / gAp, o["centroid"]["y"] / gAp, 0.3)
            S.c2.x -= dx
            S.c2.y -= dy
            o = self.settle()
            col.log(f"  iter {it + 1}: spread-beam offset {hyp(o['centroid']):.3f}")
            if hyp(o["centroid"]) < 0.004 and it > 1:
                break
        col.beam_frac(0.03)
        f = self.settle()
        if f["current"] >= 2e-4:
            S.bs.x -= f["centroid"]["x"] / gBs
            S.bs.y -= f["centroid"]["y"] / gBs

    def gun(self):
        """autoGun: gun tilt for the highest screen current."""
        col = self.eng.col
        S = col.S
        self.need_beam()
        best, d, it = self.settle()["current"], 0.12, 0
        while it < 24 and d > 0.005:
            improved = False
            for ax, sg in (("x", 1), ("x", -1), ("y", 1), ("y", -1)):
                S.gun[ax] += sg * d
                c = self.settle()["current"]
                if c > best * 1.0005:
                    best, improved = c, True
                else:
                    S.gun[ax] -= sg * d
            if not improved:
                d /= 2
            it += 1
        col.log(f"  screen current {best:.2f} nA")

    def c2stig(self):
        """autoStig: condenser stigmator for a round beam. Coarse far from crossover (the ellipse stays well defined
        for a large error), then fine closer to crossover where the ellipse is more sensitive."""
        col = self.eng.col
        S = col.S
        self.need_beam()
        save = S.bright

        def search(d, dmin, iters):
            best, it = self.settle()["ellipticity"], 0
            while it < iters and d > dmin:
                improved = False
                for ax, sg in (("x", 1), ("x", -1), ("y", 1), ("y", -1)):
                    S.c2stig[ax] += sg * d
                    e = self.settle()["ellipticity"]
                    if e < best:
                        best, improved = e, True
                    else:
                        S.c2stig[ax] -= sg * d
                if not improved:
                    d /= 2
                it += 1
            return best
        col.beam_frac(0.6)
        search(0.2, 0.02, 30)
        col.beam_frac(0.18)
        best = search(0.03, 0.002, 30)
        col.log(f"  ellipticity {best:.3f}")
        S.bright = save

    def beamshift(self):
        """autoBeamShift: centre the focused spot with the beam shift; returns the remaining offset."""
        col = self.eng.col
        S = col.S
        self.need_beam()
        save, saveMag = S.bright, S.mag
        S.mag = col.MI.sa
        try:
            self.find_beam()
            o = self.settle()
            c0 = o["centroid"]
            S.bs.x += 0.1
            o1 = self.settle()
            S.bs.x -= 0.1
            g = (o1["centroid"]["x"] - c0["x"]) / 0.1 or 1
            for _ in range(4):
                o = self.settle()
                S.bs.x -= o["centroid"]["x"] / g
                S.bs.y -= o["centroid"]["y"] / g
            o = self.settle()
            col.log(f"  spot offset {hyp(o['centroid']):.3f}")
            return hyp(o["centroid"])
        finally:
            S.bright, S.mag = save, saveMag
            col.sync()

    # ------------------------------------------------------------------ the "auto" bridge command
    def run(self, name):
        col = self.eng.col
        S = col.S
        if self.busy:
            raise ValueError("another alignment routine is running")
        self.busy = True
        try:
            col.log(f"AutoScript {name}: start")
            offset = 0
            if name == "beamshift":
                offset = self.beamshift()
            elif name == "beam":
                self.beam()
                m0, b0 = S.mag, S.bright
                S.mag = col.MI.sa
                col.beam_frac(0.94)
                offset = hyp(self.settle()["centroid"])
                S.mag, S.bright = m0, b0
                col.sync()
            elif name == "gun":
                self.gun()
            elif name == "c2stig":
                self.c2stig()
            else:
                raise ValueError("unknown routine " + str(name))
            col.log(f"AutoScript {name}: done")
            return {"ok": offset < 0.02, "offset": offset, "log": "\n".join(col.messages[:-9:-1])}
        finally:
            self.busy = False
            col.sync()
