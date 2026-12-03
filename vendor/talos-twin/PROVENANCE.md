# Provenance

This folder is the Talos twin of EDMORE `main-dev` (`client/packages/plugin-talos/twin` at 8761762, 2026-11-28:
calibrated to the real Talos F200X, misalignment levels, beam-tilt autofocus fix) plus the AutoScript client wheels
from `plugin-talos/wheels`. The Microscopy Hackathon 3 app runs it instead of the `vendor/tem-alignment-twin`
submodule (desktop/scripts/prepare-payload.mjs). The notes below are the original ones from main-dev.

Hackathon change (2026-11-30): `tem_twin3/autofunctions.py` objective auto-stigmator leaves the stigmator unchanged
and reports `is_reliable=False` when its response calibration is unreliable, and never ends worse than it started
(it stepped blind before and could raise the astigmatism several times).

Hackathon changes (2026-12-02):

- `tem_twin3/mcp_server.py`: `microscope_status` reads each deflector and stigmator on its own and reports `null` for
  one the twin refuses (the calibrated twin refuses the diffraction stigmator outside diffraction, as the Talos does),
  instead of failing the whole status.
- `tem_twin3/web/tem-alignment-twin.html`: Manish Kumar's fix for the wraparound at the edge of HR images, from the
  unmerged `fix-hr-edge-wraparound` branch of `ManishKumarDhillon/tem-alignment-twin`.

## From main-dev

- Source: `ManishKumarDhillon/tem-alignment-twin` (TEM Alignment Twin, Manish Kumar and Zhao Meng, HU Berlin).
- Commit: `95f56a7a4b00aa2ff390a97a19c83c3efa8b6ace 2026-11-06 Merge pull request #10 from ManishKumarDhillon/nexus-nomad-export`
- SHA-256 of the copied parts: `64a72ccffa99add6de59754eac7046c667fb56971cb4e6dbd54aa5bab9f3f128`
- Copied: `tem_twin3/`, `instruments/`, `nexus/`, `twin_settings.yaml` (no caches), with the local changes below.
- `wheels/`: the AutoScript TEM client wheels (Thermo Fisher, licensed; private repository only). The app installs
  them into its Python runtime.

Refresh from EDMORE main-dev: copy `client/packages/plugin-talos/twin/` (without `sync.mjs`, `README.md`) and
`client/packages/plugin-talos/wheels/` here, then re-apply the hackathon change above.

## Local changes (not yet in tem-alignment-twin)

Port these upstream before the next `sync.mjs`, which would overwrite them (`--check` reports a difference until then).

- 2026-11-24, robust auto functions for the real Talos F200X: new `tem_twin3/autoscript_compat.py`; `autoalign.py`
  (beam size through the C2 lens on two-condenser columns, pivot-point names from the server, gun-write probe,
  current focus / blanking calls, camera check), `workbench/plugins/65_auto_functions.py` and `mcp_server.py`
  (fallback to AutoAligner steps for undocumented auto functions), `workbench/alignment_tabs.py` (pivot names),
  `handlers.py` / `stem_handlers.py` / `autofunctions.py` (check_only_mode, beam_diameter_change_allowed,
  maximum_focus_change, `server.beam_diameter_call` / `TEM_TWIN_NO_BEAM_DIAMETER`), `settings.py` and
  `twin_settings.yaml` (`auto_align.beam_size`, `auto_align.pivot_parameters`, `server.beam_diameter_call`).
  Tests: `python/tests/test_autoscript_compat.py`, `python/tests/test_twin_autofunctions.py`.
- 2026-11-24, the twin's AutoScript server answers like the measured Talos F200X: new `tem_twin3/server_profile.py`
  (hooked into the dispatcher in `handlers.py`; refusals sent as ApplicationServerException with the Talos texts),
  `instruments/talos_f200x.yaml` (`autoscript.server`, measured magnification steps, apertures, stage limits),
  `instrument.py` (reset on profile change), `handlers.py` (Aperture_SET in µm or m, FluCam / BM-Ceta frames of at
  least 512 px), `stem_handlers.py`; `autoalign.py` / `autoscript_compat.py` (licence errors, aperture units, fixed C2,
  512 px frames, field of view from the frame, `goto_mag(at_least=True)`), workbench plugins 10, 20, 30, 62, 64, 88,
  `mcp_server.py`, `user_alignments.py`.
- 2026-11-28, the beam moves a little with the intensity (C2), as seen on the real Talos F200X: `web/tem-alignment-twin.html`
  (`S.ishift`, nm at the specimen per unit of intensity, added to the beam position in `model()`; TEM only),
  `__main__.py` / `settings.py` / `twin_settings.yaml` (`startup.intensity_beam_shift_nm`, default 2000: a sweep through
  the crossover keeps the beam on the screen below 500 kx and takes it off above; `TEM_TWIN_INTENSITY_SHIFT_NM`); `handlers.py` (`twin.state` also sets `ishift`, for tests).
- 2026-11-28, the twin calibrated to the real Talos F200X (each number with its source):
  `instruments/talos_f200x_calibration.yaml` (named by `talos_f200x.yaml` `calibration:`), new `tem_twin3/calibration.py`;
  `web/tem-alignment-twin.html` (`CAL`, bridge command `calibrate` / `applyCalibration`: field per step, image rotation
  per step, image shift moves the picture (gain and turn), stage-Z walk and hidden stage error `S.calStage` in
  `viewOrigin`, `LENS.spotI`, `XO` now a `let`, scenario beam offsets in `model()`, aligned start); `handlers.py`
  (`Specimen.Stage.MoveToPixel`, stage backlash and scale in `_stage_move`, objective stigmator through the Talos
  response matrix, configuration keys `twin.calibration` and `twin.scenario`); `instrument.py` (half field from the
  calibration, `calibration` in the summary); `server_profile.py` (`RunRotationCenterAlignment` refused without the JPD
  licence); `__main__.py` (`_apply_calibration` once the page is connected). New `scenarios/talos10_58k_to_190k.yaml`.
  `TEM_TWIN_CALIBRATION=off` gives the twin as before. Tests: `python/tests/test_twin_calibration.py`,
  `python/tests/test_twin_talos10_replay.py`.
- 2026-11-28, misalignment physics and levels (Meng: the Talos's problems should come from the misalignment):
  `web/tem-alignment-twin.html` (`MIS`, `MIS_LEVELS`, `applyLevel` / bridge commands `misalign` and `misstate`, the
  alignment selector in the header; C2 lens off axis `H.cax` against the condenser alignment `S.calign` with
  `LENS.cax` / `LENS.gsC2` in `model()` when `S.ishift` is null; thermal relaxation `THERM`, stage random walk, HT and
  gun drift, level-scaled hysteresis in `updateRealism`; HT drift in `dfEff`; Direct alignment "Condenser lens
  centre"; metrics); `handlers.py` (`twin.state` keys `level`, `mis`, `licence`, `calign`; `optics.alignments`
  elements CondenserLensCenter, RotationCenter, GunShift, GunTilt); `server_profile.py` (licence profile `open` /
  `real_talos`); `autofunctions.py` (`rotation_center` measures its 2x2 response first: the calibrated image rotation
  made the old one diverge); `settings.py` / `twin_settings.yaml` / `__main__.py` (`server.licence_profile`,
  `startup.alignment_level`, `startup.misalignment`, `intensity_beam_shift_nm: auto`). Tests:
  `python/tests/test_twin_misalignment.py`.
- 2026-11-28, beam-tilt autofocus on the calibrated twin (`tem_twin3/autofunctions.py`): the picture shift is turned
  back by the step's image rotation (calibrated ~ -94 deg: the x-only reading measured nothing and walked away), both
  tilt axes are measured, frames are flattened and weighted by the part lit in both (a small or moving beam no longer
  sets the shift), and the wobble starts at ~1 pixel per mrad of tilt (max 10 mrad; frames move by whole pixels).
