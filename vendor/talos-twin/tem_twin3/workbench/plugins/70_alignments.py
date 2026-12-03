"""
Alignments: every step of the AutoScript aligner (tem_twin3/autoalign.py and user_alignments.py) as its own
function, plus the full sequence. The code view of a step shows the step itself, so editing it edits
autoalign.py (built-in steps) or user_alignments.py (your steps); both are reloaded before the next run.
"""
import json

from tem_twin3 import autoalign
from tem_twin3.workbench import function, Param


def _register(sid, name, tol, fn, origin):
    src = fn or getattr(autoalign.AutoAligner, "step_" + sid)

    @function("Alignments", name, id="align." + sid, source=src,
              doc="%s\n\nTolerance: %s.\nCheck only (fix = false) measures and reports; fix = true corrects if out of "
                  "tolerance. Origin: %s." % (name, tol, origin),
              fix=Param(True, help="correct if out of tolerance (false: measure only)"))
    def step(ctx, fix=True):
        al = ctx.aligner(progress=lambda s, st, text: ctx.log("%s: %s · %s" % (s, st, text)))
        al.run(fix=fix, steps=[sid])
        st, text = al.results.get(sid, ("err", "did not run"))
        return {"step": name, "status": st, "result": text}
    return step


for _sid, _name, _tol, _fn, _origin, _enabled in autoalign.all_steps():
    _register(_sid, _name, _tol, _fn, _origin)


@function("Alignments", "Auto align (all steps)", source=autoalign.AutoAligner.run,
          fix=Param(True, help="false: check only (apertures as they are)"),
          steps=Param("", help="comma-separated step ids (empty: all enabled steps), e.g. beam,gun,z"),
          c2_aperture=Param("as is", choices=["as is", "none", "50", "70", "150"],
                            help="C2 aperture to align with (µm); as is = the current one, inserted"),
          objective_aperture=Param("none", choices=["none", "10", "20", "40", "as is"],
                                   help="objective aperture (µm): centred on the central beam after coma-free alignment"),
          sa_aperture=Param("none", choices=["none", "10", "40", "100", "200", "as is"],
                            help="SA aperture (µm): centred on the screen, then left in"),
          objective_at_high_mag=Param(False, help="keep the objective aperture in when the working magnification is "
                                                  "Mh (usually it is left out there)"))
def auto_align(ctx, fix=True, steps="", c2_aperture="as is", objective_aperture="none", sa_aperture="none",
               objective_at_high_mag=False):
    """Run the AutoScript aligner: each step measures its alignment from camera frames and corrects only what is out
    of tolerance. Choose the apertures to align with; 'none' aligns without that aperture (and leaves it out).
    Working conditions are restored afterwards (stage Z keeps its eucentric correction)."""
    rows = []
    al = ctx.aligner(progress=lambda s, st, text: (ctx.log("%s: %s · %s" % (s, st, text)),
                                                   st != "run" and rows.append({"step": s, "status": st, "result": text})))
    plan = autoalign.aperture_plan(c2_aperture, objective_aperture, sa_aperture, objective_at_high_mag)
    al.run(fix=fix, steps=[s.strip() for s in steps.split(",") if s.strip()] or None, apertures=plan)
    return rows


@function("Alignments", "Ground truth (twin)", twin_only=True)
def ground_truth(ctx):
    """Twin only: the hidden misalignments an alignment should drive to zero (for benchmarking; a real microscope
    has no such read-out)."""
    return ctx.twin("metrics")


@function("Alignments", "New misalignment (twin)", twin_only=True, danger=True,
          seed=Param(0, 0, 10 ** 9, help="0 = random"))
def randomize(ctx, seed=0):
    """Twin only: draw a new randomly misaligned column (reproducible with a seed)."""
    import time
    s = seed or int(time.time()) % 1000000
    ctx.twin("randomize", str(s))
    return ctx.twin("metrics")                       # includes the new seed


# ------------------------------------------------------------------ saved alignments (tem_twin3/alignment_store.py)
from tem_twin3 import alignment_store as store


def _saved_names(ctx):
    return [s["name"] for s in store.list_saved()]


@function("Alignments", "Save alignment", source=store.read_alignment,
          name=Param("my alignment", help="file name in ~/tem_twin_data/alignments"),
          note=Param("", help="e.g. 200 kV, Au grid, after full auto align"),
          include_stage_z=Param(True, help="also store the eucentric height of the current specimen"),
          load_at_start=Param(False, help="load this alignment automatically whenever the twin starts"))
def save_alignment(ctx, name="my alignment", note="", include_stage_z=True, load_at_start=False):
    """Store every alignment setting (gun tilt/shift, beam shift/tilt, diffraction shift, stigmators, pivot points,
    apertures, optionally stage Z) so the column can be restored later without aligning again."""
    path, d = store.save(ctx.m, name, note, include_stage_z)
    if load_at_start:
        store.set_startup(name)
    ctx.text(__import__("json").dumps(d, indent=2), "saved values")
    return {"file": path, "load at start": load_at_start}


@function("Alignments", "Load alignment", source=store.write_alignment,
          name=Param("", choices=_saved_names, help="a saved alignment"),
          only=Param("all", choices=["all"] + list(store.GROUPS), help="load only one group of settings"),
          force=Param(False, help="load even if it was saved for another misalignment / high tension"))
def load_alignment(ctx, name="", only="all", force=False):
    """Write a saved alignment back to the column. On the twin the file must belong to the current misalignment
    (its seed is stored); otherwise loading is refused unless force is set."""
    if not name:
        return {"result": "choose a saved alignment (Save alignment first)"}
    done, warn = store.load(ctx.m, name, None if only == "all" else [only], ctx.log, force)
    if ctx.is_twin:
        ctx.table(ctx.twin("metrics"), "ground truth after loading")
    return {"loaded": ", ".join(done), "warning": warn or "none"}
