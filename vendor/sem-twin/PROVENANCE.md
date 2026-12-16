# Provenance

The SEM digital twin (a simulated ZEISS GeminiSEM 500, package `sem_twin`), as the desktop app starts it
(`python -m sem_twin --no-browser --api-port … --page-port … --workbench-port …`, see desktop/sem-twin.mjs), with
its own MCP server (`desktop/runtime/twin_mcp.py sem_twin`, see desktop/main.mjs).

- Copied from `edmore-private` branch `main-dev` at `940eee003c3741eafa3cc26d2fcf98a3b8c3be09`,
  `client/packages/plugin-sem/twin` (last changed there in `1f7c675a3b08bd73ac36d6717b5620a7a15a9ee4`).
- That folder came from `SEM_Digital_Twin_handoff_2026-11-17.zip` (folder `SEM_Digital_Twin/`), received 2026-11-17,
  SHA-256 `bf844c22246e4c3df62f6122ac298d12d406a8fd9de58eefb2d1b5a5c6f3212e`, with later changes on main-dev.
- Differences from the ZEISS SmartSEM Remote API manual (state numbers, units, error codes) are not corrected here.

## Licence (2026-12-16)

This folder is under the Apache License, Version 2.0, like the rest of EDMORE: see [LICENSE](LICENSE) and
[NOTICE](NOTICE). The licence covers the twin's code only, not third-party trademarks or vendor screenshots.

## Local changes (2026-11-30): digital twin only

The Microscopy Hackathon app is a playground. It carries the simulation and nothing that reaches a real microscope:

- Not copied: `real.py` (the page's switch to SmartSEM), `hub.py` (the SEM device's hold on the real microscope),
  `extscan_hw.py` (the NI card), `com_server.py` (COM shim), `tests/`, `tools/`, `examples/`, `Windows/`.
- `instrument.py`: `TwinMode("sem")` answers that the app has only the digital twin.
- `extscan.py`: the external scan's `sem` backend is refused the same way.
- `client.py`: `connect()` returns the twin's control and never tries `win32com`.
- `web/sem-twin.html`: the "Real microscope" switches, the connect button and the assistant-access controls are hidden.

## Local changes (2026-12-02): MCP server and Workbench

The app now uses the twin's own MCP server and Workbench, copied from the same main-dev folder
(`origin/main-dev`, `client/packages/plugin-sem/twin`): `mcp_server.py`, `workbench/`, `autoalign.py`,
`user_alignments.py`.

- `mcp_server.py`: `--microscope` (the real GeminiSEM through `CZ.EMApiCtrl`) is refused with "This app has only the
  SEM digital twin".
- `workbench/server.py`: the Workbench's switch to the real microscope is refused the same way.
- `__main__.py`: the comment that the Workbench is not carried is gone; the app starts it on its own port.

## Local changes (2026-12-02): calibration to the real GeminiSEM

New in this copy (not on main-dev): the twin can be calibrated to the real SEM, as the Talos twin is to the Talos.

- `sem_twin/calibration.py`: reads the calibration file the profile names (`instruments/geminisem_500.yaml:
  calibration: geminisem_500_calibration.yaml`, made by `calibration/sem/semcal_analyze.py` at the repository root
  from a run of `calibration/sem/sem_calibration.ipynb` on the microscope). No file, or `SEM_TWIN_CALIBRATION=off`:
  the twin is exactly as before.
- `instrument.py`: the profile goes through `calibration.apply`; Get / Set / GetLimits answer as SmartSEM did
  (units, state texts, aliases, read-only constants, limits, magnification range against WD); frame time with line
  overhead; field width may depend on WD; hidden stage scale error and backlash; drift numbers; Grab region
  convention; probe current from the measured table.
- `column.py`: convergence-angle scale, measured probe-current table, stigmator / aperture / stigmator-centring
  responses as matrices, probe-size scale.
- `imaging.py`: beam shift as a matrix, scan / stage rotation sense, offset and mirror, hidden stage error, field
  scale, brightness / contrast response, detected electrons per incident electron.
- Every constant keeps its old value when the file does not set it.
- `workbench/plugins/30_imaging.py`: the frame-time read-back is labelled without a fixed unit.

Hackathon change (2026-12-04): emtwin column model.

- `sem_twin/emtwin_column.py`, `instruments/geminisem_500_column.yaml`: the probe from emtwin ray tracing of the
  GeminiSEM 500 column (EDMORE's `vendor/emtwin`), scaled to the SmartSEM calibration; `column_model: emtwin` in
  `twin_settings.yaml` (default; `first-order` keeps `sem_twin/column.py`).
- Twin-only API: `AP_TWIN_CONDENSER`, `AP_TWIN_ALPHA`, `AP_TWIN_CS`, `AP_TWIN_CC`, `AP_TWIN_SOURCE_IMAGE`,
  `DP_TWIN_COLUMN_MODEL`, `TwinColumn(settings)`; the MCP tool `column_physics` takes settings to evaluate.

- Beam booster in `instruments/geminisem_500_column.yaml`: the retarding step moved from 2 mm above to 1 mm below
  the objective's pole-piece exit, so that the beam is fast through the magnetic field; Cs and Cc now fall at low kV
  (best probe at 1 kV 1.4 nm instead of 3 nm). The source-image scale was refitted (0.6 nm at 15 kV).
- Gun valve: `DP_COLUMN_CHAMBER_VALVE` (Closed / Open; closes on venting, opens only at Vac OK); the beam reaches the
  specimen only when it is open. Column tab: "Open gun valve" / "Close gun valve".
- Page options `?minsize=WxH` and `?title=` (GUI-agent tests).
- UI layouts of the page (`web/uikit.js`, `web/uikit.css`: the layout engine, the same files as in the TEM twin;
  `web/skins.js`: this page's panels; served by `server.py`), chosen with the pull-down "UI layout" or `?skin=`:
  `twin` (its own), `zeiss` and `tescan` (vendor-like looks after the vendors' user manuals: menu bar, toolbar,
  docking panel and status bar, or a dark panel stack with an image toolbar and info panel), `random` (their panels
  mixed, `&seed=N`); `?float=1` makes every control group a floating window (none docked). No instrument model is named in these layouts. The
  inline `?minsize=` / `?title=` script moved into `uikit.js`.
- A fourth stub at x = 105 mm: handmade silk paper (`sem_twin/paper.py`, the same file as `mlm3/sem/paper.py` in
  MLM3_Challenges), a 3-D network of silk filaments and fibrils with striations down to about 10 nm; material 6 (silk)
  in `specimen.py`. Images like the SEM gallery of The Paper Project (paperproject.org/semgallery).
- `emtwin_column.probe_diameters`: the grid now holds the whole defocused probe (it was cropped at 2049 points, so
  the diameter far from focus came out too small and the depth of field too large).
- Stage error: the calibrated scale error (scale_mean 0.89, sigma 0.23, measured on short moves) now applies to the
  first 0.1 mm of a move only (response.stage.scale_range_m); a longer move ends within a few micrometres
  (long_move_sigma_m, 2 um). Before, a move between stubs (20 mm) could land 2-5 mm off, on the holder.
- Fully 3-D specimens (`sem_twin/scene3d.py`, new) on a second row of stubs at y = 45 mm: SiO2 spheres (some with Au
  cores), MgO/Cu2O cubes, a polycrystalline Al2O3 fracture surface (Voronoi grains with ZrO2 inclusions) and
  pollen-like PS spheres covered with SiO2 bumps; materials 7-13 in `specimen.py`. The beam is cast through the
  scene, so stage tilt and rotation show sides, occlusion and the depth range; the tilt and rotation pivot about the
  centre of the stub surface. Tilted or rotated views of the first-row stubs use the same path. Every surface has a
  fine texture; per-pixel defocus from the local depth (`imaging._depth_blur`). Signal models: SE1 secant law
  (Seiler 1983; Reimer 1993), BSE η(Z) after Reuter and the tilt law of Arnal et al. (1969), depth weighting over
  0.15 × the Kanaya–Okayama range (Goldstein et al. 2018), so low kV is surface sensitive and high kV sees buried
  layers (Boughorbel et al., Microsc. Microanal. 18 S2, 560, 2012); ET shadowing; four-segment aBSD after Reimer,
  Böngeler & Desai (1987) and Paluszyński & Słówko (2005). Approach as in ARTIMAGEN (Cizmar et al. 2008, 2013) and
  the virtual rough samples of Villarrubia, Tondare & Vladár (SPIE 9778, 2016). Truth surfaces for scoring:
  `scene3d.truth_points`, mesh I/O `save_ply` / `load_mesh`.
- Annular 4-segment BSD (`DP_DETECTOR_TYPE` aBSD; segment by `DP_ABSD_SEGMENT` A, B, C, D or A+B+C+D, a twin name not
  confirmed on SmartSEM) with hidden segment gains and offsets (`TwinTruth`: bsd_gain, bsd_offset), from the 3-D
  signal model; every frame is now blurred per pixel at its own defocus (also on the height-field stubs).
- For the MLM3 challenges, where the twin is option A of one SmartSEM command set (the harness is option B):
  `TwinLastTruth(fields)` (truth of the last grabbed frame with its per-pixel maps: material, height_nm, wd_true_m,
  clean electrons, world_nm, normal), `TwinProbe(defocus_m)` (probe d50 now, with the hidden astigmatism),
  `TwinSet("stage_error", bool)` (the calibrated stage error of moves, on by default), `stage_err_m` in `TwinTruth`.

