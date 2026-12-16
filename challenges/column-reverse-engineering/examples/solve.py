"""
Template solution for challenge 2.4, Titan column reverse engineering (ML in Microscopy Hackathon 3).

The organisers run your uploaded solution on 3 secret seeds per level, against the column-oracle server:

    python -m tem_twin3.column_oracle.server --level L2 --seed <secret> --budget 3000 --time-limit 5400 &
    python solve.py --level L2 --seed <secret> --url http://127.0.0.1:8790 --out L2_<secret>.json --team "name"

so keep this command line: --level, --seed, --url, --out, --team. For practice, run the oracle in this process
(no server; truth available for seeds below 1000) and score the result:

    python solve.py --level L1 --seed 3 --local --out L1_3.json
    python -m mlm3.column_oracle.score L1_3.json           # or: python -m tem_twin3.column_oracle.score L1_3.json

Rules: talk to the column only through the calls of `col` below (set_lens, set_deflector, set_specimen,
set_ht_offset, reset, acquire, elements, nominal, hidden_parameters, info, state); truth() is for practice only
and refused on secret seeds. Your own model of the column from the public design (nominal()) is allowed.

Acquisition budget: 3000 full acquisitions per seed. One image costs max(1, floor(exposure_s / 5)) / sqrt(binning):
an unbinned image of up to 9.99 s costs 1, 10-14.99 s cost 2, 15 s cost 3; binning 4 costs 1/2, binning 16 costs
1/4. The server refuses an image that would exceed the budget; `Budget` below keeps count on your side.

Time limit: 1.5 h (5400 s) of wall clock per seed, counted from your first call to the column; after that the
server refuses every call but info(). Write your submission JSON before then: `col.time_left()` tells you how
much is left (this template writes a fallback submission first and overwrites it at the end).

As written, the template takes two example images and submits the public design with the prior uncertainty as
its estimate (score about 0.4): replace `estimate()` with your method.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

import numpy as np

# Prior spread of the as-built deviations (1 sigma), as published in the challenge README
PRIOR = {"z_mm": 2.0, "half_width_rel": 0.15, "gain": 0.05, "hysteresis": 0.002,
         "deflector_gain_rel": 0.10, "rotation_deg": 5.0}
GRATING_PERIOD_M = 463e-9                    # calibration specimen: cross grating
BUDGET = 3000.0                              # full acquisitions per seed in the final runs
TIME_LIMIT_S = 5400.0                        # wall clock per seed in the final runs (1.5 h)


def cost(exposure_s: float = 0.01, binning: int = 8) -> float:
    """Budget cost of one image, in full acquisitions."""
    return max(1, int(math.floor(float(exposure_s) / 5.0 + 1e-9))) / math.sqrt(int(binning))


class Budget:
    """Wraps the column: counts the budget and refuses an image that would not fit (the server does the same)."""

    def __init__(self, col, budget: float = BUDGET, time_limit_s: float = TIME_LIMIT_S):
        self.col, self.budget, self.used, self.images = col, float(budget), 0.0, 0
        self.time_limit_s, self.t0 = float(time_limit_s), time.time()

    def left(self) -> float:
        """Budget left, in full acquisitions."""
        return self.budget - self.used

    def time_left(self) -> float:
        """Seconds left of the wall-clock limit (counted from opening the column)."""
        return self.time_limit_s - (time.time() - self.t0)

    def acquire(self, exposure_s: float = 0.01, binning: int = 8) -> dict:
        c = cost(exposure_s, binning)
        if self.used + c > self.budget + 1e-9:
            raise RuntimeError("budget: %.2f of %.0f used, this image costs %.2f" % (self.used, self.budget, c))
        shot = self.col.acquire(exposure_s=exposure_s, binning=binning)
        self.used += c
        self.images += 1
        return shot

    def __getattr__(self, name):                 # every other call goes to the column unchanged
        return getattr(self.col, name)


def _find_packages():
    """Put MLM3_Challenges (mlm3) or EDMORE (tem_twin3) on the path: a folder above this file, or $EDMORE."""
    import os
    here = Path(__file__).resolve()
    for p in here.parents:
        if (p / "mlm3" / "column_oracle").is_dir() and str(p) not in sys.path:
            sys.path.insert(0, str(p))
        if (p / "vendor" / "talos-twin" / "tem_twin3").is_dir():
            sys.path.insert(0, str(p / "vendor" / "talos-twin"))
    if os.environ.get("EDMORE"):
        sys.path.append(str(Path(os.environ["EDMORE"]) / "vendor" / "talos-twin"))


def open_column(a):
    """The column: the organisers' server (--url) or the oracle in this process (--local, practice)."""
    _find_packages()
    if a.local:
        try:
            from mlm3.column_oracle import ColumnOracle               # MLM3_Challenges (uses EDMORE)
        except ImportError:
            from tem_twin3.column_oracle import ColumnOracle          # EDMORE
        return ColumnOracle(a.level, a.seed)
    try:
        from mlm3.column_oracle.client import ColumnClient
    except ImportError:
        from tem_twin3.column_oracle.client import ColumnClient
    u = urlparse(a.url)
    return ColumnClient(u.hostname or "127.0.0.1", u.port or 8790)


def prior_sigma(key: str, nom: dict) -> float:
    return {"z_mm": PRIOR["z_mm"], "half_width_mm": PRIOR["half_width_rel"] * nom.get("half_width_mm", 1.0),
            "gain": PRIOR["gain"], "hysteresis": PRIOR["hysteresis"],
            "gain_mT_per_unit": PRIOR["deflector_gain_rel"] * nom.get("gain_mT_per_unit", 0.1),
            "rotation_deg": PRIOR["rotation_deg"]}[key]


def nominal_value(key: str, nom: dict) -> float:
    return {"hysteresis": 0.0}.get(key, nom.get(key, 0.0))


def grating_period(img, px, pad=8):
    """Period (m on the camera) and direction (deg) of the grating from the power spectrum (example measurement)."""
    im = img.astype(float)
    im = (im - im.mean()) * np.hanning(im.shape[0])[:, None] * np.hanning(im.shape[1])[None, :]
    n = im.shape[0] * pad
    P = np.abs(np.fft.fftshift(np.fft.fft2(im, s=(n, n)))) ** 2
    c, r = n // 2, 3 * pad
    P[c - r:c + r + 1, c - r:c + r + 1] = 0
    j, i = np.unravel_index(np.argmax(P), P.shape)
    ky, kx = (j - c) / (n * px), (i - c) / (n * px)
    return 1 / np.hypot(kx, ky), np.degrees(np.arctan2(-ky, kx))


def estimate(col: Budget, level: str, log=print):
    """YOUR METHOD. Returns (estimates, identifiability):
    estimates[element][parameter] = [value, 1-sigma], identifiability["element.parameter"] = well|coarse|not
    (your own posterior sigma / prior sigma: < 0.10 well, 0.10-0.50 coarse, >= 0.50 not)."""
    hidden = col.hidden_parameters()                  # {element: [parameter, ...]}
    nom = col.nominal()                               # the public design
    log("hidden: %d parameters in %d elements" % (sum(map(len, hidden.values())), len(hidden)))

    # --- example experiment: magnification and image rotation from the grating (replace with your design) ---
    col.reset()
    col.set_lens("c3_lens", 0.5)                      # weaker C3: a wide, nearly parallel beam
    shot = col.acquire(exposure_s=0.01, binning=4)    # costs 1/2
    img, px = shot["image"].astype(float), shot["pixel_size_m"]
    c = img.shape[0] // 2
    period, angle = grating_period(img[c - 128:c + 128, c - 128:c + 128], px)
    log("grating on the camera: magnification %.0f, rotation %.1f deg (mod 90)" % (period / GRATING_PERIOD_M, angle))
    col.set_lens("intermediate_lens", 0.98)           # the same with the intermediate lens changed: one data point
    col.acquire(exposure_s=0.01, binning=4)
    col.reset()

    # --- the estimate: here the public design with the prior uncertainty ---------------------------------
    estimates, ident = {}, {}
    for el, params in hidden.items():
        for key in params:
            v, s = nominal_value(key, nom.get(el, {})), prior_sigma(key, nom.get(el, {}))
            estimates.setdefault(el, {})[key] = [float(v), float(s)]
            ident["%s.%s" % (el, key)] = "not"        # posterior = prior: nothing learned yet
    return estimates, ident


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--level", required=True, choices=["L1", "L2", "L3"])
    ap.add_argument("--seed", required=True, type=int)
    ap.add_argument("--url", default="http://127.0.0.1:8790", help="column-oracle server (final runs)")
    ap.add_argument("--local", action="store_true", help="run the oracle in this process (practice)")
    ap.add_argument("--out", default=None, help="submission JSON (default <level>_<seed>.json)")
    ap.add_argument("--team", default="team name")
    ap.add_argument("--budget", type=float, default=BUDGET)
    ap.add_argument("--time-limit", type=float, default=TIME_LIMIT_S, help="wall clock per seed, s")
    a = ap.parse_args(argv)

    t0 = time.time()
    col = Budget(open_column(a), a.budget, a.time_limit)
    out = Path(a.out or "%s_%d.json" % (a.level, a.seed))

    def write(estimates, ident):
        sub = {"team": a.team, "level": a.level, "seed": a.seed, "acquisitions": round(col.used, 3),
               "images": col.images, "seconds": round(time.time() - t0, 1),
               "estimates": estimates, "identifiability": ident}
        out.write_text(json.dumps(sub, indent=1))

    # a fallback first (the public design with the prior uncertainty), in case the method runs out of time
    hidden, nom = col.hidden_parameters(), col.nominal()
    write({el: {k: [nominal_value(k, nom.get(el, {})), prior_sigma(k, nom.get(el, {}))] for k in ps}
           for el, ps in hidden.items()}, {"%s.%s" % (el, k): "not" for el, ps in hidden.items() for k in ps})
    estimates, ident = estimate(col, a.level)
    write(estimates, ident)
    print("%s: %d images, %.2f of %.0f full acquisitions, %.0f of %.0f s" % (out, col.images, col.used, a.budget,
                                                                            time.time() - t0, a.time_limit))


if __name__ == "__main__":
    main()
