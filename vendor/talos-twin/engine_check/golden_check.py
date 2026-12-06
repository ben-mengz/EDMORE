"""The Python engine against the twin page, number by number.

engine_check/golden.json holds what the page's own physics returns after every step of engine_check/scenarios.json
(written by engine_check/make_golden.js, which runs the page in headless Chromium). The same steps run here on
tem_twin3.engine and every value has to agree.
"""

import base64
import json
import math
from pathlib import Path

import numpy as np
import pytest

from tem_twin3.engine.core import Column
from tem_twin3.engine.jsmath import O, plain
from tem_twin3.engine.specimen import Specimen
from tem_twin3.engine.imaging import Imaging
from tem_twin3.engine.stem import Stem

Stem.PAGE_TILES = True      # the page tiles a large STEM scan with a fixed overlap; the engine widens it for a large probe
from tem_twin3.engine.link import Engine

HERE = Path(__file__).resolve().parent
GOLDEN = json.loads((HERE / "golden.json").read_text())
SCENARIOS = json.loads((HERE / "scenarios.json").read_text())
INSTRUMENTS = json.loads((HERE / "instruments.json").read_text())
WAVES = json.loads((HERE / "waves.json").read_text())

SKIP_S = set()               # parts of the page's state the engine does not have: none
REL, ABS = 1e-9, 1e-9
FRAME_TOL = 1e-5             # frames are float32 in the page


def differences(want, got, path="", rel=REL):
    """Paths where the engine's value differs from the page's (only keys the page has)."""
    if isinstance(want, dict):
        if not isinstance(got, dict):
            return [f"{path}: page has an object, engine {got!r}"]
        out = []
        for k, v in want.items():
            if k in SKIP_S:
                continue
            if k == "angle" and "ellipticity" in want and isinstance(got.get(k), (int, float)):
                # the long axis of the lit area: a direction (modulo pi), without meaning for a round one
                d = abs((v - got[k] + math.pi / 2) % math.pi - math.pi / 2)
                if isinstance(want["ellipticity"], float) and want["ellipticity"] > 1e-6 and d > 1e-4:
                    out.append(f"{path}.{k}: page {v!r}, engine {got[k]!r}")
                continue
            if k in ("gain", "offset") and ".stem.det." in "." + path + ".":
                # Auto contrast/brightness: from percentiles of a float32 image
                out += differences(v, got.get(k), f"{path}.{k}", max(rel, 1e-6))
                continue
            if k not in got:
                if v is None:
                    continue                        # JSON drops undefined; null and missing are the same here
                out.append(f"{path}.{k}: missing in the engine (page {v!r})")
            else:
                out += differences(v, got[k], f"{path}.{k}" if path else k, rel)
        return out
    if isinstance(want, list):
        if not isinstance(got, list) or len(got) != len(want):
            return [f"{path}: page {want!r}, engine {got!r}"]
        return [d for i, (a, b) in enumerate(zip(want, got)) for d in differences(a, b, f"{path}[{i}]", rel)]
    if want in ("Infinity", "-Infinity", "NaN") and isinstance(got, float):      # as make_golden.js writes them
        return [] if (math.isnan(got) if want == "NaN" else got == float(want.replace("Infinity", "inf"))) else [f"{path}: page {want}, engine {got!r}"]
    if isinstance(want, bool) or isinstance(got, bool) or want is None or isinstance(want, str):
        return [] if want == got else [f"{path}: page {want!r}, engine {got!r}"]
    if isinstance(got, (int, float)) and math.isclose(want, got, rel_tol=rel, abs_tol=ABS):
        return []
    return [f"{path}: page {want!r}, engine {got!r}"]


BINARY = {"data": np.float32, "cls": np.uint8, "inst": np.int32}
# Values that follow the wall clock (gauges), a text log, a picture
SKIP_RESULT = {"vacuum": {"gun_Pa", "projection_Pa", "column_Pa", "airlock"}, "holder": {"gun_Pa", "projection_Pa", "column_Pa", "airlock"},
               "auto": {"log"}, "column": {"png"}}
ARRAYS = ("E", "maps", "profiles", "images")      # STEM: one float32 array per channel / element


def command_differences(cmd, want, got):
    """A bridge command's result in the page and in the engine; arrays are compared value by value."""
    out = []
    if isinstance(want, dict) and isinstance(got, dict):
        want, got = dict(want), dict(got)
        for k in SKIP_RESULT.get(cmd, ()):
            want.pop(k, None)
            got.pop(k, None)
        for k, dtype in BINARY.items():
            if isinstance(want.get(k), (str, dict)) and k in got:
                if cmd == "classmap":
                    dtype = np.uint8
                ref, b = want.pop(k), np.frombuffer(base64.b64decode(got.pop(k)), dtype=dtype)
                if isinstance(ref, dict):                   # the reference keeps every 5th value of long arrays
                    if ref["count"] != b.size:
                        out.append(f"{k}: page {ref['count']} values, engine {b.size}")
                        continue
                    ref, b = ref["values"], b[::ref["every"]]
                a = np.frombuffer(base64.b64decode(ref), dtype=dtype)
                if a.shape != b.shape:
                    out.append(f"{k}: page {a.size} values, engine {b.size}")
                elif dtype == np.float32:
                    err = float(np.abs(a - b).max()) / max(float(np.abs(a).max()), 1e-30)
                    if err > FRAME_TOL:
                        out.append(f"{k}: largest difference {err:.3g} of the peak")
                elif (a != b).any():
                    out.append(f"{k}: {int((a != b).sum())} of {a.size} values differ")
        for k in ARRAYS:
            if isinstance(want.get(k), dict) and isinstance(got.get(k), dict):
                ref, mine = want.pop(k), got.pop(k)
                if set(ref) != set(mine):
                    out.append(f"{k}: page has {sorted(ref)}, engine {sorted(mine)}")
                for name in set(ref) & set(mine):
                    a, b = ref[name], np.frombuffer(base64.b64decode(mine[name]), dtype=np.float32)
                    if isinstance(a, dict):
                        if a["count"] != b.size:
                            out.append(f"{k}.{name}: page {a['count']} values, engine {b.size}")
                            continue
                        a, b = a["values"], b[::a["every"]]
                    a = np.frombuffer(base64.b64decode(a), dtype=np.float32)
                    if a.shape != b.shape:
                        out.append(f"{k}.{name}: page {a.size} values, engine {b.size}")
                        continue
                    err = float(np.abs(a - b).max()) / max(float(np.abs(a).max()), 1e-30)
                    if err > FRAME_TOL:
                        out.append(f"{k}.{name}: largest difference {err:.3g} of the peak ({float(np.abs(a).max()):.3g})")
    return out + differences(want, got, "result", rel=1e-6)


def run_step(col, step, img=None, eng=None):
    op = step["op"]
    if op == "randomize":
        r = col.randomize(step["seed"])
        col.sync()
        return r
    if op == "set":
        return col.set(step["patch"])
    if op == "dw":
        col.DW = O(x=step["x"], y=step["y"])
    elif op == "misalign":
        return col.apply_level(step["level"], step.get("params") or {})
    elif op == "realism":
        col.update_realism(step["t"])
    elif op == "normalize":
        col.reset_hyst()
        col.sync()
    elif op == "instrument":
        p = INSTRUMENTS[step["name"]]["profile"]
        if step.get("modes") or step.get("column"):          # the same instrument with other modes / column values
            p = dict(p, operation_modes=step.get("modes") or p["operation_modes"], column=dict(p.get("column") or {}, **(step.get("column") or {})))
        col.apply_instrument(p)
    elif op == "calibrate":
        return col.apply_calibration(INSTRUMENTS[step["name"]]["calibration"])
    elif op == "sample":
        col.set_sample(None if step["spec"] == "default" else step["spec"])
        col.sync()
    elif op == "wait":
        col.now += step["ms"]
        col.vac_watch()
    elif op == "render":
        img.render(step["t"])
    elif op == "cmd":
        col.vac_watch()
        if "clock" not in step:
            return plain(eng.command(step["cmd"], dict(step.get("args") or {})))
        now, t = eng.now, [step["clock"]]                # frames on a stepping clock, as make_golden.js gives the page

        def stepping():
            t[0] += 16
            return t[0]
        eng.now = stepping
        try:
            return plain(eng.command(step["cmd"], dict(step.get("args") or {})))
        finally:
            eng.now = now
    elif op == "dir":
        col.UI.dir = step["dir"]
    elif op == "exitwave":
        w = WAVES.get(step.get("wave") or "")
        eng.spec.waves.set(w["select"] if w else {"active": None})
        for m in (w["tilts"] if w else []):
            eng.spec.waves.store_tilt(m)
    elif op == "msmap":
        m, o, R, w = col.model(), col.view_origin(), col.MAGS[col.S.mag].R, WAVES["msmap"]
        eng.spec.multi.event(dict(w, k=step.get("k") or eng.spec.multi.opt_key(m), cx=o.x + step.get("dx", 0),
                                  cy=o.y + step.get("dy", 0), px=step["field"] * 2 * R / w["n"]))
    elif op == "msimg":
        m = col.model()
        k = eng.spec.multi.image_key(m, m.dfEff)
        eng.spec.multi.event(dict(WAVES["msimg"], key=k.key, tkey=k.tkey, a=col.S.stage.a or 0, b=col.S.stage.b or 0))
    elif op == "beam":
        col.beam_frac(step["frac"]) if step.get("frac") else col.beam_nm(step["nm"])
        col.sync()
    elif op not in ("world", "geom", "ms", "spots", "render", "mskeys"):
        raise ValueError(op)


def observe(col, result):
    m, D = col.model(), col.DRIFT
    return plain({
        "result": result, "S": col.get(), "model": m, "viewOrigin": col.view_origin(), "proj": col.proj_params(),
        "mis": col.mis_state(), "H": col.H, "seed": col.seed,
        "drift": {"x": D.x, "y": D.y, "vx": D.vx, "vy": D.vy, "settle": D.settle, "ht": D.ht, "gun": D.gun},
        "hyst": col.HYST, "therm": col.THERM, "mags": col.MAGS, "MI": col.MI, "lens": col.LENS, "xo": col.XO,
        "walk": col.intensity_walk(m), "sample": col.SAMPLE, "rings": [col.D_AU, col.I_AU],
        "consts": {"CS": col.CS, "C5": col.C5, "GUN": col.GUN, "STAGE_LIM": col.STAGE_LIM, "C2S": col.C2S, "OBJS": col.OBJS,
                   "SAS": col.SAS, "TEM_CLS": col.TEM_CLS},
        "apc": {k: col.ap_centre(k) for k in ("c2", "obj", "sa")}})


@pytest.mark.parametrize("scenario,golden", list(zip(SCENARIOS, GOLDEN)), ids=[s["name"] for s in SCENARIOS])
def test_engine_matches_page(scenario, golden):
    assert scenario["name"] == golden["name"]
    eng = Engine(clock=lambda: 1000.0)                  # the page renders its bridge frames at the browser's time;
    col, spec, img = eng.col, eng.spec, eng.img          # nothing in these scenarios depends on it
    col.now = 1.7e12
    col.clock = lambda: col.now
    col.VAC.t = 0
    problems = []
    for i, (step, want) in enumerate(zip(scenario["steps"], golden["steps"])):
        got = observe(col, run_step(col, step, img, eng))
        extra = want.pop("extra", None)
        if step["op"] == "cmd":
            problems += [f"step {i} ({step['cmd']}): {d}" for d in command_differences(step["cmd"], want.pop("result"), got.pop("result"))]
        problems += [f"step {i} ({step['op']}): {d}" for d in differences(want, got)]
        if extra is not None:
            problems += [f"step {i} ({step['op']}): {d}" for d in check_extra(col, spec, step, extra, img)]
    assert not problems, "\n".join(problems[:60]) + f"\n... {len(problems)} differences"


# ---------------------------------------------------------------------------------------------------------------------
# specimen: world(), geometry(), multislice
def f32(b):
    return np.frombuffer(base64.b64decode(b), dtype=np.float32)


def thin(a):
    return np.asarray(a, dtype=np.float32)[1::4, 2::4]


def check_extra(col, spec, step, want, img=None):
    """Differences between the page's and the engine's specimen results for one step."""
    op, out = step["op"], []
    if op == "world":
        pts = np.array(step["points"], dtype=np.float64)
        if step.get("rel"):                              # relative to the view origin
            o = col.view_origin()
            pts = pts + [o.x, o.y]
        w = spec.world(pts[:, 0], pts[:, 1], step["px"])
        name = (lambda i: spec.multi.class_label(w, i)) if col.SAMPLE.server else (lambda i: spec.class_name(int(w.cls[i])))
        for i, ref in enumerate(want):
            got = {"t": float(w.t[i]), "ph": float(w.ph[i]), "cls": name(i), "pid": int(w.pid[i]),
                   "tkF": float(w.tkF[i]), "tkP": float(w.tkP[i]), "lat": float(w.lat[i]), "phn": float(w.phn[i]),
                   "inCrys": bool(w.inCrys[i]), "opq": bool(w.opq[i])}
            out += differences(ref, got, f"world[{i}] at {step['points'][i]}")
    elif op == "mskeys":
        m = col.model()
        k = spec.multi.image_key(m, m.dfEff)
        out += differences(want, {"opt": spec.multi.opt_key(m), "key": k.key, "tkey": k.tkey}, "mskeys")
    elif op == "geom":
        o = col.view_origin()
        g = spec.geometry(o.x, o.y, col.MAGS[col.S.mag].R)
        bl = spec.box_blur(g.T, step.get("rx") or 3, step.get("ry") or 5)
        for name, got, ref, mean in (("T", g.T, f32(want["T"]), want["Tmean"]), ("blur", bl, f32(want["blur"]), want["blurMean"])):
            err = float(np.abs(thin(got).ravel() - ref).max())
            if err > 2e-6:
                out.append(f"geometry {name}: largest difference {err:.3g}")
            if abs(float(np.mean(got, dtype=np.float64)) - mean) > 1e-6:
                out.append(f"geometry {name} mean: page {mean}, engine {float(np.mean(got))}")
    elif op == "render":
        for name, got, ref, mean in (("clean", img.clean, f32(want["clean"]), want["cleanMean"]), ("raw", img.raw, f32(want["raw"]), want["rawMean"])):
            scale = max(float(np.abs(ref).max()), 1e-30)
            err = float(np.abs(thin(got).ravel() - ref).max()) / scale
            if err > FRAME_TOL:
                out.append(f"frame {name}: largest difference {err:.3g} of the peak ({scale:.3g})")
            gm = float(np.mean(got, dtype=np.float64))
            if abs(gm - mean) > FRAME_TOL * max(abs(mean), 1e-30):
                out.append(f"frame {name} mean: page {mean}, engine {gm}")
        if not math.isclose(img.screenCurrent, want["current"], rel_tol=FRAME_TOL, abs_tol=1e-30):
            out.append(f"screen current: page {want['current']}, engine {img.screenCurrent}")
        out += differences(want["observe"], img.observe(), "observe", rel=1e-4)
        out += differences(want["metrics"], img.metrics(), "metrics")
    elif op == "ms":
        o = step.get("opts") or {}
        m = spec.multislice(step["n"], step["px"], step["thick"], dz=o.get("dz"), ap=o.get("ap", 0), rec=o.get("rec", 0))
        out += differences({"N": want["N"], "dz": want["dz"], "frac": want["frac"]}, {"N": m.N, "dz": m.dz, "frac": m.frac}, "ms")
        for name, got, ref in (("re", m.psi.real, f32(want["re"])), ("im", m.psi.imag, f32(want["im"]))):
            err = float(np.abs(got.ravel() - ref).max())
            if err > 1e-5:
                out.append(f"multislice {name}: largest difference {err:.3g}")
        for a, b in zip(want["rec"], m.rec):
            if abs(a["u0"] - b["u0"]) > 1e-9 or abs(a["tot"] - b["tot"]) > 1e-9 or len(a["list"]) != len(b["list"]):
                out.append(f"multislice record: page u0 {a['u0']} tot {a['tot']} n {len(a['list'])}, engine {b['u0']} {b['tot']} {len(b['list'])}")
    elif op == "spots":
        got = spec.crystal_diffraction(step["thick"])
        ref = sorted(want["spots"], key=lambda s: (round(s["x"], 6), round(s["y"], 6)))
        got = sorted(got, key=lambda s: (round(s["x"], 6), round(s["y"], 6)))
        if len(ref) != len(got):
            out.append(f"spots: page {len(ref)}, engine {len(got)}")
        else:
            for a, b in zip(ref, got):
                if abs(a["x"] - b["x"]) > 1e-6 or abs(a["y"] - b["y"]) > 1e-6 or abs(a["I"] - b["I"]) > 1e-9:
                    out.append(f"spot: page {a}, engine {b}")
        out += differences(want["tilt"], plain(spec.crystal_tilt()), "crystalTilt")
        out += differences(want["site"], plain(spec.find_site()), "findSite")
        out += differences(want["film"], float(spec.film_thickness(step.get("x") or 0, step.get("y") or 0)), "filmThickness")
    return out


def test_start_position():
    """The stage starts where the page puts it (findSite)."""
    col = Column(clock=lambda: 1.7e12)
    site = Specimen(col).find_site()
    start = GOLDEN[0]["steps"][0]["S"]["stage"]
    assert abs(site.x - start["x"]) < 1e-9 and abs(site.y - start["y"]) < 1e-9
