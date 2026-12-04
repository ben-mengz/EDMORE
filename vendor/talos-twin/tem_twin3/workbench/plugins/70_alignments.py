"""
Alignments: the twin's ground truth and misalignment, and saved alignments (store and load the aligned column).

The hackathon app has no automatic alignment (Meng 2026-12-04): the AutoScript aligner's steps and "Auto align (all
steps)" are not Workbench functions here. Align with the twin page's tabs or with your own scripts.
"""
from tem_twin3.workbench import function, Param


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
          note=Param("", help="e.g. 200 kV, Au grid, aligned by hand"),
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
