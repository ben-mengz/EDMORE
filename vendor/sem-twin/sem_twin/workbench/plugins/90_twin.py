"""Sample and twin-only tools: ground truth, misalignments, specimen, benchmarks."""
import numpy as np

from sem_twin.specimen import STUBS as _STUBS
from sem_twin.workbench import function, Param

STUBS = {name: (x_mm * 1e-3, y_mm * 1e-3) for name, x_mm, y_mm, _r in _STUBS}   # every stub of the holder (two rows)


@function("Sample", "Go to stub", twin_only=True, stub=Param("tin_balls", choices=list(STUBS)),
          seed=Param(1, 1, 1000, help="specimen variant"))
def go_to_stub(ctx, stub="tin_balls", seed=1):
    ctx.twin("specimen_seed", seed)
    _, _, z, t, r, m = ctx.stage()
    ctx.move_stage(STUBS[stub][0], STUBS[stub][1], z, t, r, m)
    return {"stub": stub, "seed": seed}


@function("Sample", "Ground truth", twin_only=True)
def ground_truth(ctx):
    """What the twin hides: defocus, astigmatism, aperture and stigmator misalignment."""
    t = ctx.truth()
    return {k: v for k, v in t.items() if not isinstance(v, dict)}


@function("Sample", "New misalignment", twin_only=True, seed=Param(0, 0, 10 ** 9, help="0: random"))
def randomize(ctx, seed=0):
    ctx.m.TwinRandomize(seed or int(np.random.randint(1, 10 ** 9)))
    t = ctx.truth()
    return {"hidden astigmatism (%)": t["hidden_stig"], "hidden aperture (%)": t["hidden_aperture"],
            "hidden stigmator centring (%)": t["hidden_stig_centring"]}


@function("Sample", "Twin switches", twin_only=True, wobble=Param("off", choices=["off", "focus", "stig_x", "stig_y"]),
          drift=Param(True), time_scale=Param(0.1, 0.001, 1, help="1: real-time frame times"))
def switches(ctx, wobble="off", drift=True, time_scale=0.1):
    ctx.twin("wobble", wobble)
    ctx.twin("drift", drift)
    ctx.twin("time_scale", time_scale)
    return {"wobble": wobble, "drift": drift, "time scale": time_scale}


@function("Sample", "Benchmark auto focus", twin_only=True, trials=Param(5, 1, 50),
          offset_um=Param(3.0, 0.1, 100, unit="um", help="random defocus before each trial, up to +-"),
          command=Param("CMD_AUTO_FOCUS_FINE", choices=["CMD_AUTO_FOCUS_FINE", "CMD_FOCUS_STIG"]))
def bench_autofocus(ctx, trials=5, offset_um=3.0, command="CMD_AUTO_FOCUS_FINE"):
    """Defocus at random, run the auto function, compare with the ground truth."""
    rows = []
    for k in range(trials):
        ctx.check()
        ctx.progress(k / trials)
        t = ctx.truth()
        d0 = float(np.random.uniform(-offset_um, offset_um))
        ctx.set("AP_WD", t["true_wd_m"] + d0 * 1e-6)
        ctx.execute(command)
        ctx.sleep(0.3)
        ctx.wait("DP_AUTO_FN_STATUS", "Busy", timeout=600)
        t = ctx.truth()
        rows.append({"trial": k + 1, "start (um)": round(d0, 3), "after (um)": round(t["defocus_m"] * 1e6, 3),
                     "depth of field (um)": round(t["depth_of_field_m"] * 1e6, 3)})
    err = [abs(r["after (um)"]) for r in rows]
    ctx.plot([r["trial"] for r in rows], [[r["start (um)"] for r in rows], [r["after (um)"] for r in rows]],
             "defocus before / after", "trial", "um", labels=["before", "after"])
    ctx.log("median |defocus| after: %.3f um" % float(np.median(err)))
    return rows
