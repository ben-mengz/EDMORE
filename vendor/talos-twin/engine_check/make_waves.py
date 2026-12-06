"""Writes waves.json: two small synthetic exit-wave sets in the format the server sends to the page
(exitwave.page_payload / tilt_payload), so the exit-wave code is checked without abTEM.

    python engine_check/make_waves.py

"list": 5 tilts found by search; "grid": a 3 x 3 square tilt dataset with direct lookup. 16 x 16 samples over a
0.8 x 0.6 nm cell, thicknesses 2 / 6 / 10 nm. The values are smooth made-up waves, not a real crystal.
"""
import base64
import json
from pathlib import Path

import numpy as np

N, T, L = 16, [2.0, 6.0, 10.0], (0.8, 0.6)


def b64(a):
    return base64.b64encode(np.ascontiguousarray(a, dtype=np.float32).tobytes()).decode()


def tilt(k, tx, ty, rng):
    y, x = np.mgrid[0:N, 0:N] / N
    psi = []
    for t in T:
        ph = 0.08 * t * (np.cos(2 * np.pi * (x + 0.01 * tx)) + np.cos(2 * np.pi * (y + 0.01 * ty)) + 0.5 * np.cos(2 * np.pi * (x + 2 * y)))
        amp = 1 - 0.01 * t * (1 + 0.3 * np.cos(2 * np.pi * (2 * x - y))) + 0.01 * rng.standard_normal((N, N))
        psi.append(amp * np.exp(1j * ph))
    psi = np.array(psi)
    g, I = [], [[] for _ in T]
    F = np.fft.fft2(psi, axes=(1, 2)) / N ** 2
    for j in range(-2, 3):
        for i in range(-2, 3):
            g.append([i / L[0], j / L[1]])
            for q in range(len(T)):
                I[q].append(float(abs(F[q, j % N, i % N]) ** 2))
    return {"k": k, "n": N, "re": b64(psi.real), "im": b64(psi.imag), "spots": {"g": g, "I": I}}


def wave(name, tilts, meta):
    rng = np.random.default_rng(len(tilts))
    msgs = [tilt(k, v[0], v[1], rng) for k, v in enumerate(tilts)]
    head = {"type": "exitwave", "active": name, "nt": len(T), "thicknesses_nm": T, "tilts_mrad": tilts, "Lx_nm": L[0], "Ly_nm": L[1],
            "kv": 200.0, "meta": dict(meta, formula="X", zone=[0, 0, 1])}
    head.update(msgs[0])
    return {"select": head, "tilts": msgs[1:]}


out = {"list": wave("list", [[0, 0], [5, 0], [-5, 0], [0, 5], [0, -5]], {}),
       "grid": wave("grid", [[4.0 * i, 4.0 * j] for i in (-1, 0, 1) for j in (-1, 0, 1)][4:5] +
                    [[4.0 * i, 4.0 * j] for i in (-1, 0, 1) for j in (-1, 0, 1) if (i, j) != (0, 0)],
                    {"tilt_grid": {"step_mrad": 4.0, "max_index": 1}})}
# a coarse multiscale specimen map (tem_twin3/multiscale/twin_bridge._page_map) and a computed image, 64 and 256 px
n = 64
y, x = np.mgrid[0:n, 0:n] / n
rng = np.random.default_rng(7)
cls = np.ones((n, n), dtype=np.uint8)                       # support film
cls[(x - 0.3) ** 2 + (y - 0.4) ** 2 < 0.02] = 0             # a hole
cls[(x - 0.7) ** 2 + (y - 0.6) ** 2 < 0.01] = 2             # a particle
cls[:, 56:] = 3                                             # a grid bar
cls[40:48, 8:24] = 4                                        # a crystal
t = np.where(cls == 0, 1.0, np.where(cls == 3, 0.02, 0.8 - 0.3 * (cls == 2) + 0.05 * np.cos(6 * np.pi * x))) + 0.01 * rng.standard_normal((n, n))
out["msmap"] = {"type": "msmap", "n": n, "t": b64(t), "ph": b64(0.5 * (cls > 0) + 0.2 * np.sin(4 * np.pi * y)),
                "thick": b64(np.where(cls == 0, 0, 20 + 30 * (cls == 2) + 5 * x)),
                "cls": base64.b64encode(cls.tobytes()).decode(),
                "names": ["hole (vacuum)", "support film", "particle", "Cu grid bar", "crystal", "interface / glue", "grain boundary", "defect"]}
yy, xx = np.mgrid[0:256, 0:256] / 256
out["msimg"] = {"type": "msimg", "roi": False, "n": 256, "lod": "meso", "seconds": 0.1,
                "data": b64(0.7 + 0.2 * np.cos(10 * np.pi * xx) * np.cos(6 * np.pi * yy))}
(Path(__file__).resolve().parent / "waves.json").write_text(json.dumps(out))
print("waves.json written")
