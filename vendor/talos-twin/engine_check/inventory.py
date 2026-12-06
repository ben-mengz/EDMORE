"""Which of the twin page's functions are in the Python engine, and which of those the golden check exercises.

    python engine_check/inventory.py          # writes engine_check/INVENTORY.md

Every `function` of tem_twin3/web/tem-alignment-twin.html is listed in exactly one group. "Ported" is found from
the code (same name in snake_case, or the ALIAS table); "checked" means the Python function ran inside a golden
scenario whose results agree with the page (run with a profiler here). The other groups are assigned by the
rules below, written after reading each function; a function that matches no rule is reported as UNSORTED and
makes the script fail, so a new page function cannot be missed.
"""
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE))
PAGE = ROOT / "tem_twin3" / "web" / "tem-alignment-twin.html"
ENGINE = ROOT / "tem_twin3" / "engine"

# page function -> where its work is done in Python when the name differs
ALIAS = {
    "hash": "hash3", "fft2": "numpy.fft (specimen.multislice, imaging.hr_image)", "fft1": "numpy.fft",
    "b64f32": "b64", "b64OfTyped": "b64", "bridgeCommand": "command", "apInterp": "apply_column",
    "truthClass": "truth_map", "loop": "update_realism", "apNear": "apply_column", "nearestIdx": "sync", "diffField": "tem_diff_half",
    "autoBeamShift": "auto.beamshift", "autoBeam": "auto.beam", "autoBeamCore": "auto.beam_core", "autoGun": "auto.gun",
    "autoStig": "auto.c2stig", "findBeam": "auto.find_beam", "needBeam": "auto.need_beam", "settle": "auto.settle",
    "msWorld": "multi.world", "msOptKey": "multi.opt_key", "msMaps": "multi.maps_wanted", "msImageKey": "multi.image_key",
    "msRequest": "multi.request", "msNearTilt": "multi.near_tilt", "msLive": "multi.live", "msEvent": "multi.event",
    "msF32": "multi.f32", "msU8": "multi.u8",
    "columnSetup": "column.setup", "columnTrace": "column.trace", "columnRays": "column.rays", "columnPlanes": "column.planes",
    "columnOps": "column.ops", "opsToSVG": "column.svg", "opsToCanvas": "column.png", "columnReport": "column.report",
    "setExitWave": "waves.set", "ewStoreTilt": "waves.store_tilt", "ewDec": "waves.dec", "ewTiltK": "waves.tilt_k",
    "ewBandMap": "waves.band_limited", "ewBandLimited": "waves.band_limited", "ewThick": "waves.thick", "ewSample": "waves.sample",
    "ewFilmK": "waves.film_k", "ewDiffraction": "waves.diffraction", "ewBfTable": "waves.bf_table",
    "stemProbe": "stem.probe", "probeOTF": "stem.probe_otf", "stemMaterials": "stem.materials", "stemContext": "stem.context",
    "stemTile": "stem.tile", "stemTileSync": "stem.tile", "stemCompute": "stem.compute", "stemCentre": "stem.centre",
    "stemAcquire": "stem.acquire", "stemPattern": "stem.pattern", "stemLive": "stem.live", "stemKey": "stem.key",
    "stemLiveChans": "stem.live_chans", "stemAutoCB": "stem.auto_cb", "detGO": "stem.det_go", "arealAt": "stem.areal_map",
    "columnCL": "column.camera_length", "colDetRings": "column.on_det", "stemSetOn": "core.stem_set_on",
}
NOT_SAME = {"tick"}          # same name, other thing: the page's tick only yields to the browser
GROUPS = [   # (title, note, regex on the page function name)
    ("STEM in the page only (display, the page's own acquisitions, its STEM Auto align)",
     "The live scan lines with noise, the DPC colour wheel, thumbnails, the spectrum plot and EMSA download, the page's "
     "own STEM acquisitions and its STEM Auto align tab (operator procedures). With a server, AutoScript gets the "
     "expected signals from the engine (stem_signals, stem_eds, ported above) and tem_twin3/stem.py and "
     "stem_handlers.py add the counting noise, the analog gain / offset, the DPC / iDPC / dDPC composites and the EDS "
     "counts in Python.",
     r"^(stem|eds|seg|dpc|idpc)|^(detOut|frameTime|meanSharp|paintScan|emsa|buildStemUI|bindStemStage|renderStemAlign|"
     r"syncStem|compositeImage)$"),
    ("Specimen tab of the page (stays in the page)",
     "Forms that build a specimen description (polycrystal, powder, defects, phases, multiscale JSON) and send it to "
     "the server, and the multiscale status display. The specimens themselves are computed in Python "
     "(tem_twin3/multiscale, cif_service.py); how the engine uses them is ported, see above.",
     r"^ms|^ph[A-Z]|^(polySpec|powderSpec|defSpec|onSpecEvent|bindSpec|syncSpec)$"),
    ("The page's Auto align tab (not ported: operator procedures, not physics)",
     "They drive the microscope through the same controls a user has, for the page's own Auto align tab. With a "
     "server the same procedures run in tem_twin3/autoalign.py and autofunctions.py over AutoScript. The four routines "
     "AutoScript reaches through the `auto` command (beam shift, beam / C2 aperture, gun, condenser stigmator) are "
     "ported, see above.",
     r"^auto|^measure|^(maxSearch|parabolaStep|centralSpot|apertureDisc|apertureRef|discCentre|centreAperture|"
     r"centreOnStructure|findBeam|beamTiltFocus|xcorrShift|sharpness|fshift|refFilmSpot|standardFocus|solve3|needBeam|"
     r"guard|settle|remoteAlign|blur5|apWant|apUm|pxNm|CTF_D|HANN128|HANN256|DISC_PTS|buildSteps|checkSteps|codeSteps|refreshSteps|visibleSteps|renderAlignList|showCode|highlight|"
     r"setEngine|imageShift|ctfModels|simulateDrift)$"),
    ("Display, controls and file export (stay in the page)",
     "Drawing, panels, buttons, the image viewer, downloads, NeXus export dialogs. No microscope state is computed here.",
     r"^(bind|draw|render|show|iv|nxs|update|build|fill|toggle|set|step|sync)[A-Z]|UI$|^(acqState|addToGallery|"
     r"askApertures|bilinear|cachePut|camOverlay|cameraRoi|cetaAcquire|controlSync|download|downloadBlob|fegApi|fegFill|"
     r"fegRefresh|fftTab|grab|holdRepeat|hud|knobStep|liveCrop|makePad|markTabCues|nudge|nudgeKey|onLinkEvent|"
     r"openViewer|overlays|pct|poisson|randn|press|regionAtCentre|saBlocks|smartCam|statusBar|tiff16|toDisplay|"
     r"truthTable|zipStore|tick|drawColumn|columnExport|colReadout|action|apObj|brightToKnob|knobToBright|camGeom|canDiff|canScreen|download_|esc|escA|f1|f2|"
     r"fmtAng|fmtLen|fmtPa|fx0|imgName|nativeCounts|pctF|pixelView|readoutFrac|sameList|temOnly|CRC_T)$"),
]


def snake(name):
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()


def page_functions():
    """Named functions, and the arrow functions defined in top-level const / let statements."""
    text = PAGE.read_text(encoding="utf-8")
    arrow = r"\s*([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?(?:\([^()]*\)|[A-Za-z_$][\w$]*)\s*=>"
    names = re.findall(r"^\s*(?:async\s+)?function\s+([A-Za-z_$][\w$]*)\s*\(", text, re.M)
    for line in text.split("\n"):
        if re.match(r"(const|let|var)\s", line):
            names += re.findall(r"(?:^(?:const|let|var)|[,;])" + arrow, line)
    return sorted({n for n in names if n not in ("$", "target")}, key=str.lower)


def engine_defs():
    """{function name: module} and the set of "module.name"."""
    out, full = {}, set()
    for f in sorted(ENGINE.glob("*.py")):
        for name in re.findall(r"^\s*def (\w+)\(", f.read_text(encoding="utf-8"), re.M):
            out.setdefault(name, f.stem)
            full.add(f.stem + "." + name)
    return out, full


def executed_in_golden():
    """Engine functions that ran inside golden scenarios that agree with the page."""
    import golden_check as G
    seen = set()

    def prof(frame, event, arg):
        if event == "call" and str(ENGINE) in frame.f_code.co_filename:
            seen.add(Path(frame.f_code.co_filename).stem + "." + frame.f_code.co_name)
    ok = 0
    sys.setprofile(prof)
    try:
        for sc, gold in zip(G.SCENARIOS, G.GOLDEN):
            G.test_engine_matches_page(sc, gold)
            ok += 1
        G.test_start_position()
    finally:
        sys.setprofile(None)
    return seen, ok, sum(len(s["steps"]) for s in G.SCENARIOS)


def main():
    fns, (defs, full) = page_functions(), engine_defs()
    ran, n_sc, n_steps = executed_in_golden()
    ported, rest = [], []
    for f in fns:
        py = None if f in NOT_SAME else ALIAS.get(f) or (snake(f) if snake(f) in defs else f if f in defs else None)
        (ported if py else rest).append((f, py))
    groups, unsorted = [[] for _ in GROUPS], []
    for f, _ in rest:
        for k, (_, _, rx) in enumerate(GROUPS):
            if re.search(rx, f):
                groups[k].append(f)
                break
        else:
            unsorted.append(f)
    rows, n_checked = [], 0
    for f, py in sorted(ported, key=lambda r: r[0].lower()):
        name = py.split(" ")[0]
        name = name if name in full else (defs[name] + "." + name) if name in defs else name
        where = ("engine/%s.py `%s`" % tuple(name.split("."))) if name in full else py
        checked = name in ran or name.startswith("numpy")
        n_checked += checked
        rows.append("| `%s` | %s | %s |" % (f, where, "yes" if checked else "**no**"))
    L = ["# Page physics in the Python engine: inventory", "",
         "Written by `python engine_check/inventory.py`; do not edit by hand.", "",
         "The twin page (`tem_twin3/web/tem-alignment-twin.html`) has %d functions. %d are in the Python engine; %d of "
         "those ran inside the golden check (%d scenarios, %d steps, every value compared with the page). "
         "%d are STEM display or the page's own STEM procedures, %d are operator procedures or display code that the engine does not need."
         % (len(fns), len(ported), n_checked, n_sc, n_steps, sum(len(g) for g in groups[:1]), sum(len(g) for g in groups[1:])),
         "", "## Ported", "", "| Page function | Python | Ran in a passing golden scenario |", "|---|---|---|"] + rows
    for (title, note, _), g in zip(GROUPS, groups):
        L += ["", "## %s" % title, "", note, "", "%d functions: %s" % (len(g), ", ".join("`%s`" % f for f in sorted(g, key=str.lower)))]
    used = {p.split(" ")[0].split(".")[-1] for _, p in ported}
    extra = sorted(n for n in full if n.split(".")[1] not in used and not n.split(".")[1].startswith("_"))
    L += ["", "## Engine functions with no page function of the same name", "",
          "Page code that is not a named function (the `TEM` object, top-level blocks, `bridgeCommand` cases) and helpers.", "",
          ", ".join("`%s`%s" % (n, "" if n in ran else " (not run by the check)") for n in extra)]
    if unsorted:
        L += ["", "## UNSORTED", "", ", ".join(unsorted)]
    (HERE / "INVENTORY.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    print("page %d | ported %d (checked %d) | %s | unsorted %d" % (len(fns), len(ported), n_checked,
          " ".join(str(len(g)) for g in groups), len(unsorted)))
    if unsorted:
        print("UNSORTED:", " ".join(unsorted))
        raise SystemExit(1)


if __name__ == "__main__":
    main()
