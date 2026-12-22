# Provenance

Licence (2026-12-16): Apache License 2.0 like the rest of EDMORE, see [LICENSE](LICENSE) and [NOTICE](NOTICE); the
AutoScript wheels in `wheels/` keep Thermo Fisher's licence.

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
- `tem_twin3/web/tem-alignment-twin.html`: the live camera view starts on "Full field", as on main-dev since a7e7406
  (2026-12-01).
- `tem_twin3/web/tem-alignment-twin.html`: Manish Kumar's fix for the wraparound at the edge of HR images, from the
  unmerged `fix-hr-edge-wraparound` branch of `ManishKumarDhillon/tem-alignment-twin`.

Hackathon change (2026-12-02, Meng): the TEM twin stands for the Titan 300 (3217) by default.

- Merged the unmerged PR #14 of `ManishKumarDhillon/tem-alignment-twin` (`feat/modular-titan-column`, 70dcc14, by
  hueseyincelik): Titan profile `instruments/titan_3217.yaml` with its NeXus files, TEM camera lengths, low
  magnification optics (`tem_twin3/fullsim_lm.py`), image-phase calibration of the full simulation. Its
  `emtwin_koch/` changes were first left out; since the hackathon change of 2026-12-04 they are in EDMORE's own
  emtwin (`vendor/emtwin`, see its README and NOTICE). Conflicts resolved in `handlers.py`,
  `instrument.py` and the twin page (keeping the local changes).
- `instruments/titan_3217.yaml` (hackathon additions): STEM and EDS, the scanning detectors and STEM camera lengths of
  the Talos F200X; the Talos AutoScript server behaviour (`autoscript.server`, without its magnification and camera
  length tables, which hold Talos steps); the Talos calibration `talos_f200x_calibration.yaml`, with the Talos
  magnification table as `calibration_table`. So every call and misalignment level of the Talos twin works the same.
- `tem_twin3/calibration.py`: reads `calibration_table` when the profile has no measured `table`, and scales the
  BM-Ceta field by the nearest Talos step's calibrated / nominal ratio for steps the table does not have.
- `tem_twin3/__main__.py`: the calibrated start magnification falls back to the nearest step of the column.
- `twin_settings.yaml`: `instrument: titan_3217`. The app chooses the instrument under Twins & ports
  (`--instrument`).

Hackathon change (2026-12-03, Meng): no STEM mode. Both profiles (`titan_3217`, `talos_f200x`) offer only TEM
imaging and diffraction (the twin then refuses STEM and EDS calls and hides them on the page and in the workbench).
The MCP server drops `stem_mode`, `stem_detector`, `acquire_stem`, `eds_spectrum` and the asyncroscopy scanning tools
(`set_scan_settings`, `acquire_scanned_image`, `place_beam`, `set_fov`, `get_fov`): 32 tools remain.

Hackathon change (2026-12-06, Meng): STEM is back. Both profiles list `stem` and `eds` again (the Talos F200X STEM and
EDS values, also for the Titan; not calibrated against either microscope). The MCP server has `stem_mode`,
`stem_detector`, `acquire_stem`, `eds_spectrum` and the asyncroscopy scanning tools again (22 tools, 41 with
asyncroscopy's); `stem_mode` no longer reads `optics.beam_diameter`, which a two-condenser server refuses. The
vendor-like layouts (`web/skins.js`) have STEM scan, STEM detector and EDS panels. The engine's STEM scan of more than
256 pixels keeps the probe's tails inside each tile's overlap (`engine/stem.py`, `Stem.compute`), so the tiles no longer
show.

Hackathon change (2026-12-21, Manish): **openscript** (`openscript/`), our own client with the AutoScript TEM API
names, so the twin and its tools run without the AutoScript wheels. The twin's port 7524 serves openscript clients
(`tem_twin3/api_server.py`, recognised by their greeting) and, when the wheels are installed, the AutoScript client as
before (`orc_server.py`). The handlers take their types from `tem_twin3/api_backend.py` (the vendor's when installed,
else openscript's); `TwinApiError` moved to `tem_twin3/api_errors.py`. The workbench, MCP server, auto-align, gate,
engine checks and cookbook examples import openscript. `TEM_TWIN_CALL_LOG=file` logs every call for debugging;
`TEM_TWIN_OPENSCRIPT_ONLY=1` ignores installed wheels. See `openscript/README.md`.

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

Hackathon change (2026-12-04): emtwin in EDMORE and free lens control.

- The full simulation (`tem_twin3/fullsim.py`) and `nexus/make_talos_config.py` import EDMORE's own emtwin
  (`vendor/emtwin`, through `tem_twin3/edmore_emtwin.py`); `full_simulation.emtwin_path` is only for a development copy.
- `tem_twin3/column_oracle/` (from `challenges/column-reverse-engineering`) and `tem_twin3/column_mode.py`: free lens
  control of a hidden as-built Titan column through the configuration call `twin.column`; BM-Ceta acquisitions come
  from that column while it is on. MCP tool `free_lens_control`.

- Goniometer backlash: an alpha or beta tilt that reverses loses 0.02-0.08 deg (`calibration.Stage.tilt`;
  `TEM_TWIN_TILT_BACKLASH="lo,hi"` in degrees, `0` off), next to the x/y backlash of the Talos calibration.
- `TEM_TWIN_WAVE_CACHE` (default 3): exit waves kept by the multiscale engine; 1 for machines with 8 GB of memory
  (an atomic-level window holds about 1 GB).
- UI layouts of the page (`web/uikit.js`, `web/uikit.css`: the layout engine, the same files as in the SEM twin;
  `web/skins.js`: this page's panels), chosen with the pull-down "UI layout" in the page header, `?skin=` or
  `--skin`: `twin` (its own), `jeol`, `hitachi`, `zeiss`, `tfs` (vendor-like looks after the vendors' user manuals:
  the same controls in different styles and places, with a classic menu bar), `random` (their panels mixed,
  `&seed=N`). In the vendor-like layouts the page's own tabs are hidden (Window > Expert tabs). `?float=1` /
  `--floating`: every control group is a floating window, none is docked (moved by the title bar, closed with x,
  reopened from View or a pop-up list); they open where the layout docks its panels, stacked from its side (Window > Arrange floating panels puts them back). No instrument model is named. Also `?minsize=WxH` and `?title=`.
- `twin.holdertype=DoubleTilt|SingleTilt` (or `TEM_TWIN_HOLDER`): the loaded holder; the Titan profile's default is single tilt (no beta).
- Licence: everything here, `tem_twin3/fullsim.py` included, is under Apache-2.0 (see `vendor/emtwin/NOTICE`).
- Multiscale specimens: optional `size_max_nm` per particle population (no particle larger), and a new example
  `MgO_small_cubes` (MgO cubes of at most 20 nm on lacey carbon) for HRTEM demos with little memory.

- `TEM_TWIN_LEAN=1` (multiscale/twin_bridge.py): the live page renders at the meso level only, tilt prefetch is off
  and camera waves are not cached. The 660 kx atomic frame of a particle still needs about 5.5 GB, because the
  instrument's image rotation enlarges the computed window; use a machine with 16 GB for atomic frames.
- `MgO_small_cubes`: thin (8 nm) lacey support, 6 cubes per µm².
