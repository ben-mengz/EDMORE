"""Alignments: every step of sem_twin/autoalign.py (and your user_alignments.py) as a function, and Auto align."""
from sem_twin import autoalign
from sem_twin.workbench import function, Param


def _aligner(ctx):
    return autoalign.AutoAligner(ctx.m, log=ctx.log, progress=lambda s, st, t: ctx.progress(0.5, "%s: %s" % (s, st)),
                                 stop=lambda: ctx.stopped)


def _make(sid, name, tol, fn):
    def step(ctx, fix=True):
        r = _aligner(ctx).run_step(sid, fix)
        return {"status": r["status"], "result": r["result"], "tolerance": tol}
    step.__name__ = "align_" + sid
    step.__doc__ = "%s (tolerance: %s). fix=False measures only." % (name, tol)
    src = fn or getattr(autoalign.AutoAligner, "step_" + sid, None)
    function("Alignments", name, id="align." + sid, source=src, fix=Param(True, help="correct if out of tolerance"))(step)


for _sid, _name, _tol, _fn, _origin, _en in autoalign.all_steps():
    _make(_sid, _name, _tol, _fn)


@function("Alignments", "Auto align (all steps)", fix=Param(True, help="False: measure and report only"),
          steps=Param("", help="comma-separated step ids (empty: focus, aperture, stig_centre, stig, focus, bc)"))
def auto_align(ctx, fix=True, steps=""):
    """Measures every alignment in order and corrects what is out of tolerance. Use 10-50 kx on a specimen with
    structure in the whole field."""
    order = [s.strip() for s in steps.split(",") if s.strip()] or None
    res = _aligner(ctx).run(fix=fix, steps=order)
    if ctx.is_twin:
        t = ctx.truth()
        ctx.table({"defocus (um)": round(t["defocus_m"] * 1e6, 3), "residual astigmatism (%)": t["residual_stig"],
                   "residual aperture (%)": t["residual_aperture"],
                   "residual stigmator centring (%)": t["residual_stig_centring"]}, "twin ground truth after")
    return [dict(r) for r in res]
