"""Multiscale specimens (tem_twin3/multiscale) in the engine: the page's MSV block (msWorld ... msEvent).

The server's multiscale engine sends coarse specimen maps (intensity transmission, phase, class, thickness) around the
field of view, which world() samples. When the controls have been still for MS_SETTLE ms the properly computed image
of exactly the current field is asked for; it replaces the live frame until something changes. The precomputed
neighbouring stage tilts of a computed view are used while tilting.

The requests and answers are the page's own messages (msmap, msimg, mstilt, mserr), so the server side is unchanged.
`send` is the page's linkSend: EngineLink points it at the server's event handler. A map is waited for (the page's
frame loop shows it a moment later; an engine has no loop that would render again), images arrive in the background.
"""

import base64
import math
import threading

import numpy as np

from .jsmath import O, js_round

# class codes of specimen.world() (specimen.CLASSES), and one more for a multiscale specimen's particles: the page
# calls them "particle", which its class map counts as particles and its truth map as film
VAC, OUTSIDE, RIM, BAR, HOLE, FILM, SERVER_PARTICLE = 0, 1, 2, 3, 4, 5, 8
CODE = {"hole (vacuum)": HOLE, "vacuum": VAC, "outside the grid": OUTSIDE, "Cu grid bar": BAR, "Cu grid rim": RIM,
        "particle": SERVER_PARTICLE}


def js(v):
    """A value as JavaScript prints it inside a joined key."""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v)

N = 256
FFT_PX = 0.0977                          # nm: pixel of the 1:1 camera region of interest (the page's FFT_PX)
MS_SETTLE, MS_TIMEOUT, MS_MAPN, MS_MAPF = 300, 180000, 384, 2      # coarse map: 384² over 2× the field
MAP_WAIT_S = 30.0


def f32(b):
    return np.frombuffer(base64.b64decode(b), dtype=np.float32)


def u8(b):
    return np.frombuffer(base64.b64decode(b), dtype=np.uint8)


def fx(v, d):
    """JavaScript toFixed for the keys."""
    return f"{v:.{d}f}"


class Multi:
    def __init__(self, col, now=None):
        self.col = col
        self.now = now or col.clock          # ms, as performance.now()
        self.send = None                     # callable(msg): the page's linkSend
        self.optics = None                   # callable() -> the page's twinOptics()
        self.tilt_step, self.tilt_ring = 0.5, 1          # the Specimen tab's fields (their defaults)
        self.lock = threading.RLock()
        self.arrived = threading.Condition(self.lock)
        self.spec = -1                       # counts the samples set after the start (the page's MSV.spec)
        self.reset()

    def reset(self):
        """A new sample (setSample)."""
        with self.lock:
            self.maps, self.img, self.roi, self.tilts, self.tiltNear = [], None, None, getattr(self, "tilts", []), None
            self.mapBusy = self.imgBusy = self.roiBusy = 0
            self.key, self.since, self.optKey, self.state, self.err = "", 0, "", "coarse", ""
            self.spec += 1

    # ------------------------------------------------------------------ world
    def world(self, wx, wy, px):
        """msWorld: the specimen at the points (wx, wy) from the best map that covers each point."""
        shape = wx.shape
        t, ph, tkF = np.ones(shape), np.zeros(shape), np.zeros(shape)
        cls = np.full(shape, VAC, dtype=np.int16)            # no map here: "vacuum"
        label = np.full(shape, -1, dtype=np.int64)           # index into `labels` (the page's _cls)
        opq, pid = np.zeros(shape, dtype=bool), np.zeros(shape, dtype=np.int64)
        tkP = np.zeros(shape)
        with self.lock:
            maps, optKey = list(self.maps), self.optKey
        pick = np.full(shape, -1, dtype=np.int64)            # per point: the finest map for these optics, else the finest
        best_px = np.full(shape, np.inf)
        any_px, anyi = np.full(shape, np.inf), np.full(shape, -1, dtype=np.int64)
        for i, mp in enumerate(maps):
            h = (mp.n / 2 - 1) * mp.px
            inside = (np.abs(wx - mp.cx) <= h) & (np.abs(wy - mp.cy) <= h)
            if mp.k == optKey:
                b = inside & (mp.px < best_px)
                pick[b], best_px[b] = i, mp.px
            a = inside & (mp.px < any_px)
            anyi[a], any_px[a] = i, mp.px
        pick = np.where(pick >= 0, pick, anyi)               # a map for other optics is better than nothing meanwhile
        labels = []
        for i, mp in enumerate(maps):
            sel = pick == i
            if not np.any(sel):
                continue
            n = mp.n
            gx, gy = (wx[sel] - mp.cx) / mp.px + (n - 1) / 2, (mp.cy - wy[sel]) / mp.px + (n - 1) / 2
            x0 = np.clip(np.floor(gx), 0, n - 2).astype(np.int64)
            y0 = np.clip(np.floor(gy), 0, n - 2).astype(np.int64)
            ax, ay, b = np.clip(gx - x0, 0, 1), np.clip(gy - y0, 0, 1), y0 * n + x0

            def bl(A):
                A = A.astype(np.float64, copy=False)
                return (A[b] * (1 - ax) + A[b + 1] * ax) * (1 - ay) + (A[b + n] * (1 - ax) + A[b + n + 1] * ax) * ay
            t[sel], ph[sel], tkF[sel] = np.maximum(0, bl(mp.t)), bl(mp.ph), bl(mp.thick)
            q = np.floor(gy + 0.5).astype(np.int64) * n + np.floor(gx + 0.5).astype(np.int64)
            c = np.where((q >= 0) & (q < n * n), mp.cls[np.clip(q, 0, n * n - 1)], 0)
            c = np.where(c == 0, mp.cls[b], c).astype(np.int16)        # `cls[q] || cls[b]`
            lab = ["particle" if k == 2 else ((mp.names[k] if k < len(mp.names) else None) or "support film") for k in range(256)]
            cls[sel] = np.array([CODE.get(v, FILM) for v in lab], dtype=np.int16)[c]
            label[sel] = len(labels) + c
            labels += lab
            opq[sel] = c == 3
            part = c == 2
            tkP[sel] = np.where(part, tkF[sel], 0)
            pid[sel] = np.where(part, 1, 0)
        return O(t=t, ph=ph, cls=cls, inCrys=np.zeros(shape, dtype=bool), tkF=tkF, tkP=tkP, opq=opq, lat=np.zeros(shape),
                 phn=np.zeros(shape), pid=pid, part=None, ewT=None, ewX=None, ewY=None, ewK=None, label=label, labels=labels)

    @staticmethod
    def class_label(w, index):
        """The page's _cls at one point of a world() result."""
        k = int(w.label.flat[index])
        return "vacuum" if k < 0 else w.labels[k]

    # ------------------------------------------------------------------ maps
    def opt_key(self, m):
        S = self.col.S
        return "|".join([js(S.obj["in"]), js(S.obj.size), fx(S.obj.x, 1), fx(S.obj.y, 1), js(S.ht), fx(S.stage.a or 0, 2),
                         fx(S.stage.b or 0, 2), fx(m.tau.x, 0), fx(m.tau.y, 0), js(m.lm)])

    def maps_wanted(self, m):
        """msMaps: a map at least as fine as the frame pixel, covering the field with margin; one request in flight."""
        col = self.col
        S = col.S
        with self.lock:
            self.optKey = self.opt_key(m)
            VO, field = col.view_origin(), col.stem_fov() if col.stem_on() else 2 * col.MAGS[S.mag].R
            pxt = field / N
            ok = any(mp.k == self.optKey and mp.px <= 1.7 * pxt and mp.px >= pxt / 12 and
                     abs(VO.x - mp.cx) + 0.8 * field < (mp.n / 2 - 1) * mp.px and
                     abs(VO.y - mp.cy) + 0.8 * field < (mp.n / 2 - 1) * mp.px for mp in self.maps)
            if ok or (self.mapBusy and self.now() - self.mapBusy < MS_TIMEOUT) or not self.send:
                return
            self.mapBusy = self.now() or 1e-9
            msg = {"type": "msmap", "k": self.optKey, "centre": [VO.x, VO.y], "field": MS_MAPF * field, "n": MS_MAPN,
                   "optics": self.optics()}
            have = len(self.maps)
        self.send(msg)
        with self.arrived:                                   # the engine has no frame loop to show the map later
            self.arrived.wait_for(lambda: len(self.maps) != have or not self.mapBusy, timeout=MAP_WAIT_S)

    # ------------------------------------------------------------------ computed images
    def image_key(self, m, df, roi=False):
        col = self.col
        S, VO, P, tr = col.S, col.view_origin(), col.proj_params(), col.tilt_rad()
        px = FFT_PX if roi else 2 * col.MAGS[S.mag].R / N
        cx, cy = VO.x + df * m.tau.x * 1e-3, VO.y + df * m.tau.y * 1e-3
        ex = _exp2
        head = ["roi" if roi else "full", js(S.mag)]
        opt = [fx(df, 0), fx(m.ast.x, 2), fx(m.ast.y, 2), fx(m.tau.x, 2), fx(m.tau.y, 2), fx(m.objE.x, 2), fx(m.objE.y, 2),
               js(S.obj["in"]), js(S.obj.size), js(S.ht)]
        tail = [ex(m.illum), fx(m.delta, 2), fx(P.rot, 4), js(S.spec), str(self.spec), js(m.lm)]
        key = "|".join(head + [str(js_round(cx / px * 2)), str(js_round(cy / px * 2))] + opt +
                       [fx(S.stage.a or 0, 2), fx(S.stage.b or 0, 2)] + tail)
        # the same view at any stage tilt (prefetched tilts): off the eucentric height the view walks by z·sin(tilt)
        tkey = "|".join(head + [str(js_round((cx - m.zE * 1000 * math.sin(tr.b)) / px * 2)),
                                str(js_round((cy - m.zE * 1000 * math.sin(tr.a)) / px * 2))] + opt + tail + [str(N)])
        return O(cx=cx, cy=cy, key=key, tkey=tkey)

    def request(self, m, df):
        """msRequest (full field): the computed image for this view if it is here; asks for it once the view is still."""
        col = self.col
        S = col.S
        k, now = self.image_key(m, df), self.now()
        with self.lock:
            if k.key != self.key:
                self.key, self.since = k.key, now
            have = self.img.data if self.img and self.img.key == k.key else None
            ask = have is None and self.send and now - self.since > MS_SETTLE and not (self.imgBusy and now - self.imgBusy < MS_TIMEOUT)
            if ask:
                self.imgBusy = now or 1e-9
        if ask:
            o = self.optics()
            o["df_nm"] = df
            self.send({"type": "msimg", "key": k.key, "roi": False, "n": N, "field": 2 * col.MAGS[S.mag].R, "centre": [k.cx, k.cy],
                       "optics": o, "tkey": k.tkey, "tilt_step": self.tilt_step, "tilt_ring": self.tilt_ring, "ze_nm": m.zE * 1000})
        return have

    def near_tilt(self, m, df):
        """msNearTilt: the precomputed image of this view at the stage tilt nearest to the current one."""
        S = self.col.S
        k, a, b = self.image_key(m, df), S.stage.a or 0, S.stage.b or 0
        best, bd = None, 1e9
        with self.lock:
            for t in self.tilts:
                if t.tkey != k.tkey:
                    continue
                d = max(abs(t.a - a), abs(t.b - b))
                if d < bd:
                    bd, best = d, t
        return best if best is not None and bd <= 0.5 * self.tilt_step + 1e-6 else None

    def live(self, m, on, dfExtra, wobShift):
        """msLive: the computed image (N x N, relative to vacuum) for the frame being rendered, or None."""
        S = self.col.S
        self.maps_wanted(m)
        if not on or S.mode != "img" or self.col.stem_on() or not S.spec:
            self.state = "coarse"
            return None
        steady = not dfExtra and not wobShift                # no wobbler running
        data = self.request(m, m.dfEff) if steady else None
        near = self.near_tilt(m, m.dfEff) if data is None and steady else None
        self.tiltNear = near
        self.state = "computed" if data is not None else "tilt" if near else ("computing" if self.imgBusy and steady else "coarse")
        return data if data is not None else (near.data if near else None)

    # ------------------------------------------------------------------ answers from the server
    def event(self, msg):
        """msEvent."""
        col = self.col
        kind = msg.get("type")
        with self.arrived:
            if kind == "mserr":
                self.err = msg.get("error") or ""
                if msg.get("kind") == "msmap":
                    self.mapBusy = 0
                elif msg.get("kind") == "msroi":
                    self.roiBusy = 0
                else:
                    self.imgBusy = 0
                col.log("multiscale: " + self.err)
            elif kind == "msmap":
                self.mapBusy = 0
                self.maps.append(O(k=msg["k"], n=msg["n"], px=msg["px"], cx=msg["cx"], cy=msg["cy"], t=f32(msg["t"]), ph=f32(msg["ph"]),
                                   thick=f32(msg["thick"]), cls=u8(msg["cls"]), names=msg["names"]))
                del self.maps[:-8]
                col.SAMPLE_VER += 1
                col.clear_caches()
            elif kind == "mstilt":
                self._tilt(msg, msg.get("_arr") if msg.get("_arr") is not None else f32(msg["data"]))
            elif kind == "msimg":
                data = f32(msg["data"])
                slot = O(key=msg.get("key"), data=data, lod=msg.get("lod"), seconds=msg.get("seconds"))
                if msg.get("roi"):
                    self.roiBusy, self.roi = 0, slot
                else:
                    self.imgBusy, self.img = 0, slot
                    if msg.get("tkey"):
                        self._tilt(msg, data)
            self.arrived.notify_all()

    def _tilt(self, msg, data):
        self.tilts = [t for t in self.tilts if not (t.tkey == msg["tkey"] and t.a == msg["a"] and t.b == msg["b"])]
        self.tilts.append(O(tkey=msg["tkey"], a=msg["a"], b=msg["b"], data=data, lod=msg.get("lod"), seconds=msg.get("seconds")))
        del self.tilts[:-24]


def _exp2(v):
    """JavaScript toExponential(2)."""
    if v == 0:
        return "0.00e+0"
    s = f"{v:.2e}"                                           # 1.23e-05 -> 1.23e-5
    mant, e = s.split("e")
    return f"{mant}e{'+' if int(e) >= 0 else '-'}{abs(int(e))}"
