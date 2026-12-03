"""
Your own alignment steps, run after the built-in ones by AutoAligner.run() and shown in the workbench's
Alignments view.  Edit this file in the workbench (it reloads on save).

Each step is a function(aligner, fix) -> StepResult(step_id, status, text) with status "ok", "fixed", "out" or
"err".  aligner.get / .set / .execute are SmartSEM API calls, aligner.frame() acquires a frame, aligner.shift(a, b)
measures an image shift and aligner.sharpness(img) a focus measure.

Example (disabled):

    from sem_twin.autoalign import StepResult

    def check_beam_shift(al, fix):
        bx, by = float(al.get("AP_BEAMSHIFT_X")), float(al.get("AP_BEAMSHIFT_Y"))
        ok = abs(bx) < 20 and abs(by) < 20
        if not ok and fix:
            al.set("AP_BEAMSHIFT_X", 0.0); al.set("AP_BEAMSHIFT_Y", 0.0)
            return StepResult("beamshift", "fixed", "beam shift reset to 0")
        return StepResult("beamshift", "ok" if ok else "out", "beam shift %.1f, %.1f %%" % (bx, by))

    STEPS = [{"id": "beamshift", "name": "Beam shift in range", "function": check_beam_shift, "enabled": True}]
"""

STEPS = []
