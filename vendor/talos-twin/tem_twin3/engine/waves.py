"""abTEM exit waves as the specimen: the page's EWAVE block (setExitWave ... ewBfTable).

tem_twin3/exitwave.py computes a thickness series of one periodic slab of the crystal with abTEM (and tilt series of
it). With a wave selected, the crystalline parts of the specimen use it instead of the twin's own crystal model:
world() reports where the specimen is crystalline and how thick, exit_wave() takes the abTEM wave at that thickness
(linear between the stored thicknesses) and position, band-limited to the live grid. Diffraction spots and the
bright-field thickness contrast of crystal films come from the same waves.

The messages are the ones the server sends to the page (exitwave.page_payload, exitwave.tilt_payload).
"""

import base64
import math

import numpy as np

from .jsmath import O, js_round


def dec(b64):
    return np.frombuffer(base64.b64decode(b64), dtype=np.float32)


class Waves:
    def __init__(self, col):
        self.col = col
        self.E = None                    # the selected wave (the page's EWAVE)
        self.ver = 0                     # EW_VER: part of the cache keys
        self.band = {}                   # px key -> {tilt index: band-limited series}
        self.fetch = None                # callable(k) -> tilt message, for tilts that are not here yet
        self.warned_kv, self.warned_thick, self.warned_tilt = None, False, False

    @property
    def on(self):
        return self.E is not None

    # ------------------------------------------------------------------ messages from the server
    def set(self, msg):
        """setExitWave: a wave was selected (or switched off)."""
        col = self.col
        if msg.get("error"):
            col.log("Exit wave: " + str(msg["error"]))
        if "active" not in msg:
            return
        self.ver += 1
        self.band.clear()
        self.warned_kv, self.warned_thick, self.warned_tilt = None, False, False
        col.clear_caches()
        if not msg["active"]:
            if self.E:
                col.log("Exit wave off: the twin's own crystal model")
            self.E = None
            return
        T = list(msg.get("thicknesses_nm") or [0])
        tilts = [list(v) for v in (msg.get("tilts_mrad") or [[0, 0]])]
        tmax = max(math.hypot(v[0], v[1]) for v in tilts)
        tstep = min(math.hypot(v[0], v[1]) for v in tilts if v[0] or v[1]) if len(tilts) > 1 else 0
        E = self.E = O(name=msg["active"], nt=msg.get("nt") or 1, T=T, tilts=tilts, tmax=tmax, tstep=tstep, Lx=msg["Lx_nm"],
                       Ly=msg["Ly_nm"], kv=msg["kv"], meta=msg.get("meta") or {}, data={}, failed=set(), grid=None)
        G = (msg.get("meta") or {}).get("tilt_grid")
        if G:                                              # square tilt dataset: direct lookup instead of a search
            m = G["max_index"]
            w = 2 * m + 1
            idx = np.full(w * w, -1, dtype=np.int64)
            for k, v in enumerate(tilts):
                idx[(js_round(v[0] / G["step_mrad"]) + m) * w + js_round(v[1] / G["step_mrad"]) + m] = k
            E.grid = O(step=G["step_mrad"], m=m, w=w, idx=idx)
            E.tmax = m * G["step_mrad"]
        self.store_tilt(msg)
        deg = tmax * 0.180 / math.pi
        col.log(f"Exit wave {msg['active']}: the crystalline parts of the specimen now use this abTEM wave" +
                (f"; stage and beam tilt pick the nearest of {len(tilts)} tilts (up to {deg:.1f}°)" if len(tilts) > 1
                 else " (zone axis only: tilt is not applied)"))
        SAMPLE = col.SAMPLE
        if SAMPLE.film.type != "crystal" and not SAMPLE.particles:
            col.log("Exit wave: this specimen has no crystal film or particles; load the CIF as a film or nanoparticles")

    def store_tilt(self, msg):
        """ewStoreTilt: one tilt of the selected wave."""
        E = self.E
        if E is None or msg.get("k") is None:
            return
        k = int(msg["k"])
        if msg.get("error"):
            if not E.failed:
                self.col.log("Exit wave: " + str(msg["error"]))
            E.failed.add(k)
            return
        n = int(msg["n"])
        E.data[k] = O(n=n, re=dec(msg["re"]).reshape(E.nt, n, n), im=dec(msg["im"]).reshape(E.nt, n, n),
                      spots=msg.get("spots") or {"g": [], "I": []})
        if len(E.data) > 80:
            for j in list(E.data):
                if j != 0 and j != k:
                    del E.data[j]
                    for b in self.band.values():
                        b.pop(j, None)
                    break
        if k != 0:
            self.ver += 1
            for b in self.band.values():
                b.pop(k, None)
            self.col.clear_caches()

    # ------------------------------------------------------------------ tilt, thickness
    def tilt_k(self, tx, ty):
        """ewTiltK: index of the stored tilt nearest to the beam direction (crystal frame, mrad); arrays allowed."""
        E = self.E
        tx, ty = np.asarray(tx, dtype=np.float64), np.asarray(ty, dtype=np.float64)
        if len(E.tilts) == 1:
            return np.zeros(tx.shape, dtype=np.int64)
        tl = np.asarray(E.tilts, dtype=np.float64)
        if E.grid:
            g = E.grid
            i, j = np.floor(tx / g.step + 0.5).astype(np.int64), np.floor(ty / g.step + 0.5).astype(np.int64)
            k = g.idx[(np.clip(i, -g.m, g.m) + g.m) * g.w + np.clip(j, -g.m, g.m) + g.m]
            k = np.where(k < 0, 0, k)
            out = (np.abs(i) > g.m) | (np.abs(j) > g.m)
        else:
            d = (tl[:, 0].reshape((-1,) + (1,) * tx.ndim) - tx) ** 2 + (tl[:, 1].reshape((-1,) + (1,) * tx.ndim) - ty) ** 2
            k = np.argmin(d, axis=0)
            out = np.hypot(tx, ty) > E.tmax + E.tstep
        if np.any(out) and not self.warned_tilt:
            self.warned_tilt = True
            worst = float(np.max(np.hypot(tx, ty)[out] if tx.ndim else np.hypot(tx, ty)))
            self.col.log(f"Exit wave: the crystal is tilted {worst * 0.180 / math.pi:.1f}° off the zone axis, the series goes to "
                         f"{E.tmax * 0.180 / math.pi:.1f}° (the outermost tilt is used)")
        k = np.asarray(k, dtype=np.int64)
        for q in np.unique(k):
            q = int(q)
            if q in E.data:
                continue
            if self.fetch and q not in E.failed:           # the page asks the server and uses the nearest tilt meanwhile
                try:
                    self.store_tilt(self.fetch(q))
                except Exception as ex:                    # noqa: BLE001 - e.g. a tilt that is still being computed
                    self.store_tilt({"k": q, "error": str(ex)})
            if q not in E.data:                            # the nearest tilt that is here
                sel = k == q
                have = list(E.data)
                dd = np.stack([(tl[j, 0] - tx) ** 2 + (tl[j, 1] - ty) ** 2 for j in have])
                k = np.where(sel, np.asarray(have)[np.argmin(dd, axis=0)], k)
        return k

    def thick(self, t):
        """ewThick: index and weight between the stored thicknesses; arrays allowed."""
        E = self.E
        T, nt = np.asarray(E.T, dtype=np.float64), E.nt
        t = np.asarray(t, dtype=np.float64)
        if nt == 1:
            return np.zeros(t.shape, dtype=np.int64), np.zeros(t.shape)
        if np.any(t > T[nt - 1] + 0.5) and not self.warned_thick:
            self.warned_thick = True
            self.col.log(f"Exit wave: the specimen is {float(np.max(t)):.1f} nm thick here, the series ends at {T[nt - 1]:.1f} nm "
                         "(the thickest wave is used)")
        i = np.clip(np.searchsorted(T, t, side="right") - 1, 0, nt - 2)
        f = np.clip((t - T[i]) / np.maximum(T[i + 1] - T[i], 1e-9), 0, 1)
        top = t >= T[nt - 1]
        return np.where(top, nt - 2, i), np.where(top, 1.0, f)

    # ------------------------------------------------------------------ the wave on the live grid
    def band_limited(self, px, k):
        """ewBandLimited: tilt k's thickness series, band-limited to just below the Nyquist frequency of px."""
        key = f"{px:.5g}"
        if key not in self.band:
            if len(self.band) > 3:
                del self.band[next(iter(self.band))]
            self.band[key] = {}
        BM = self.band[key]
        if k in BM:
            return BM[k]
        E = self.E
        D = E.data[k]
        n, kc = D.n, 0.45 / px
        f = np.fft.fftfreq(n, d=1.0 / n)                   # 0 .. n/2-1, -n/2 .. -1
        kk = np.sqrt((f[None, :] / E.Lx) ** 2 + (f[:, None] / E.Ly) ** 2) / kc
        w = np.where(kk >= 1, 0.0, 0.5 + 0.5 * np.cos(math.pi * (kk - 0.75) / 0.25))      # cosine roll-off 0.75-1 kc
        w = np.where(kk > 0.75, w, 1.0)
        psi = np.fft.ifft2(np.fft.fft2(D.re.astype(np.float64) + 1j * D.im.astype(np.float64), axes=(1, 2)) * w, axes=(1, 2))
        b = O(re=psi.real.astype(np.float32), im=psi.imag.astype(np.float32), n=n)
        if len(BM) > 40:
            del BM[next(iter(BM))]
        BM[k] = b
        return b

    def sample(self, px, k, x, y, t):
        """ewSample: the wave of tilt k at the crystal-frame points (x, y) nm and thickness t (arrays) -> complex."""
        E, col = self.E, self.col
        ht = col.S.ht
        if abs((ht or 200) - E.kv) > 1 and self.warned_kv != ht:
            self.warned_kv = ht
            col.log(f"Exit wave {E.name} was computed at {E.kv} kV, the twin runs at {ht} kV")
        out = np.zeros(x.shape, dtype=np.complex128)
        it, ft = self.thick(t)
        for q in np.unique(k):
            sel = k == q
            B = self.band_limited(px, int(q))
            n = B.n
            fx, fy = x[sel] / E.Lx * n, y[sel] / E.Ly * n
            fx, fy = fx - np.floor(fx / n) * n, fy - np.floor(fy / n) * n
            x0, y0 = np.minimum(n - 1, fx.astype(np.int64)), np.minimum(n - 1, fy.astype(np.int64))
            ax, ay = fx - x0, fy - y0
            x1, y1 = (x0 + 1) % n, (y0 + 1) % n
            w00, w10, w01, w11 = (1 - ax) * (1 - ay), ax * (1 - ay), (1 - ax) * ay, ax * ay
            i1, f = it[sel], ft[sel]
            i2 = np.minimum(i1 + 1, E.nt - 1)

            def at(A, o):
                A = A.astype(np.float64, copy=False)
                return A[o, y0, x0] * w00 + A[o, y0, x1] * w10 + A[o, y1, x0] * w01 + A[o, y1, x1] * w11
            r1, m1 = at(B.re, i1), at(B.im, i1)
            r2, m2 = at(B.re, i2), at(B.im, i2)
            out[sel] = (r1 + (r2 - r1) * f) + 1j * (m1 + (m2 - m1) * f)
        return out

    # ------------------------------------------------------------------ crystal film: spots, bright field
    def beam_world(self):
        """Beam direction relative to the zone axis in the world frame (mrad): the page's EW_W."""
        S, tr = self.col.S, self.col.tilt_rad()
        return O(x=tr.b * 1000 + S.btilt.x, y=tr.a * 1000 + S.btilt.y)

    def film_k(self):
        """ewFilmK: tilt index of the crystal film for the current stage / beam tilt."""
        col = self.col
        S, F, tr = col.S, col.SAMPLE.film, col.tilt_rad()
        mis = F.get("misorient_mrad") or O(x=0, y=0)
        o = -(F.get("orientation_deg") or 0) * math.pi / 180
        bx, by, c, s = tr.b * 1000 + S.btilt.x + mis.x, tr.a * 1000 + S.btilt.y + mis.y, math.cos(o), math.sin(o)
        return int(self.tilt_k(bx * c - by * s, bx * s + by * c))

    def diffraction(self, thick, th):
        """ewDiffraction: spots of the crystal film from the abTEM series (mrad, screen frame); th = crystal_tilt()."""
        E, col = self.E, self.col
        lam, F, D = col.lam(), col.SAMPLE.film, E.data[self.film_k()]
        o = (F.get("orientation_deg") or 0) * math.pi / 180 - th.rot
        c, s = math.cos(o), math.sin(o)
        it, ft = self.thick(thick)
        it, ft = int(it), float(ft)
        I1, I2 = D.spots["I"][it], D.spots["I"][min(it + 1, E.nt - 1)]
        return [{"x": (g[0] * c - g[1] * s) * lam * 1000, "y": (g[0] * s + g[1] * c) * lam * 1000, "I": I1[k] + (I2[k] - I1[k]) * ft}
                for k, g in enumerate(D.spots["g"])]

    def bf_table(self):
        """ewBfTable: bright-field fraction vs thickness (beams inside the objective aperture)."""
        E, col = self.E, self.col
        S, D, lam = col.S, E.data[self.film_k()], col.lam()
        ap, dz, frac = col.OBJS[S.obj.size].r, 0.5, []
        inA = [math.hypot(g[0], g[1]) * lam * 1000 <= ap for g in D.spots["g"]]
        t = dz
        while t <= E.T[E.nt - 1] + 1e-9:
            it, ft = self.thick(t)
            it, ft = int(it), float(ft)
            I1, I2 = D.spots["I"][it], D.spots["I"][min(it + 1, E.nt - 1)]
            f = 0
            for k, a in enumerate(inA):
                if a:
                    f += I1[k] + (I2[k] - I1[k]) * ft
            frac.append(f)
            t += dz
        return O(dz=dz, frac=frac)
