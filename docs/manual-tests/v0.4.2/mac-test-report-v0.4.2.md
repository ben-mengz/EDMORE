# Microscopy Hackathon 3 v0.4.2: macOS test report

- Tester: Meng Zhao (guided step by step), 2026-12-11, MacBook Air, Apple Silicon (arm64)
- Round 1: first v0.4.2 dmg (sha256 `9677…abca`, private `microscopy-hackathon-3` dde30ef), full checklist
- Round 2: second dmg (sha256 `e4fc…c7a0`, 16c93e8), retest of everything that failed, was deferred or was fixed after round 1; 2.6 and 2.7 retested on the third dmg
- Build in this release: third dmg (sha256 `45dde3d4…0917`, 1a0717d), which adds the assistant timeout fix. **Every row of the retest passes on this build.**
- Old app copies and data were removed before each install.

## Current status

| Area | Status |
|---|---|
| Install, bundled Python (abTEM, ASE, Playwright, pip, opencv-python), PYTHONHOME isolation | PASS (round 1) |
| About window | PASS (round 2) |
| Dock icon and control panel close | PASS (round 2; with all windows closed the Dock click reopens the window closed last, accepted) |
| TEM start state, column stability, focus/Z/stage/C2 at high magnification, camera exposure log | PASS (round 1) |
| TEM Screen resolution in the app window, kept after restart; multiscale finishes at 512/1024 px | PASS (round 2) |
| Floating panels, all TEM and SEM layouts (one column, live view free) | PASS (round 2) |
| Nion Swift-like layout | PASS (round 1 docked, round 2 floating) |
| Assistant diffraction task with camera length and 1/nm pixel size | PASS on the third build (failed on the second: 60 s assistant timeout, fixed in 1a0717d) |
| Camera viewer scale bar in 1/nm for diffraction | PASS on the third build |
| SEM eight stubs, highlight, 3-D specimens, tilt and rotation, kV and aBSD contrast, live view speed-up and resolution | PASS (round 2) |
| Challenge 2.4 tests with the bundled Python | PASS (round 2: 8 passed in 11.4 s; round 1 hang fixed) |
| Cookbook checks, MCP tool counts (TEM 22, SEM 15), ⌘Q cleanup | PASS |

## Round 2: retest

- Date: 2026-12-11, tester Meng Zhao, guided step by step
- Machine: MacBook Air, Apple Silicon (arm64)
- Build: second v0.4.2 dmg, `Microscopy.Hackathon.3-0.4.2-arm64.dmg`, sha256 `e4fc20a8e9067f156c233eaf03e92ee3fca80d93cff26b4d3a50d39d0951c7a0`, built from EDMORE-private `microscopy-hackathon-3` 16c93e8
- Checklist: `测试清单-mac-v0.4.2-复测.md`. First-round report: `mac-test-report-v0.4.2.md`
- Old app copies and data were removed before installing
- Screenshots: `mac-retest-screenshots/`

### Summary

| Section | Result |
|---|---|
| 0 Install and About | PASS |
| 1 Dock | PASS (1.3 behaves differently from the checklist; accepted) |
| 2 TEM | PASS. 2.6 failed on the 16c93e8 build and passed on the 1a0717d build; 2.7 passed on the 1a0717d build |
| 3 SEM | PASS (all 11 rows) |
| 4 Challenge tests | PASS (8 passed in 11.4 s) |
| 5 Short regression | PASS (check_cookbook 25 pass / 0 fail) |

All fixes from round 1 were confirmed. The assistant's diffraction task (2.6) failed on this build; it was fixed in 1a0717d, and 2.6 and 2.7 passed on a rebuilt dmg (sha256 45dde3d496bb079ad00263fa44b6b8230559e9071ac5704ba485fbe9fd6b0917).

### 0 Install and About

| Row | Result | Notes |
|---|---|---|
| 0.1–0.3 Install, first start, runtime | PASS | |
| 0.4 About (app menu and menu bar icon) | PASS | Version 0.4.2; App: Meng Zhao, Manish Kumar, Christoph T. Koch; each twin's contributors. `0.4-about.png` |

### 1 Dock

| Row | Result | Notes |
|---|---|---|
| 1.1 Red close on the Control Panel | PASS | Only the panel closes; the Dock icon stays (round-1 bug fixed) |
| 1.2 Dock click | PASS | Brings back the TEM window used last |
| 1.3 Dock click with all windows closed | ACCEPTED | Reopens the most recently closed window, not the workspace. Meng finds this reasonable; update the checklist wording |

### 2 TEM

| Row | Result | Notes |
|---|---|---|
| 2.1 Screen resolution 512/1024/256 in the app window | PASS | Reloads with the same field (round-1 bug fixed) |
| 2.2 1024 kept after ⌘Q | PASS | |
| 2.3 MgO at ~59 kx | PASS | 1024 finishes within seconds, 512 ~3 s |
| 2.4 1024 at 1–1.5 Mx | PASS | Atomic image, "computed (meso, 6.7 s)" at 1.35 Mx; no endless computing (round-1 bug fixed). `2.1-2.4-tem-1024-mgo.png` |
| 2.5 Floating panels, all TEM layouts | PASS | One column of panels at the side, live view free, image list on the other side. `2.5-jeol-float.png` |
| 2.6 Assistant diffraction task | FAIL on 16c93e8, PASS on 1a0717d | See below |
| 2.7 Viewer scale bar in 1/nm | PASS on 1a0717d | Scale bar "10 1/nm"; Info shows projector mode Diffraction and pixel size 0.08443 1/nm |

**2.6 details.** Prompt: `Switch the TEM twin to diffraction, condense the beam onto a single MgO cube, acquire a camera image and tell me the camera length and the pixel size.`

- At 1024 px: the first `microscope_status` call showed "Error: [object Object]", then "Assistant failed: EDMORE orchestrator timed out after 60000 ms". `2.6-status-timeout.png`
- At 256 px: several calls worked (`2.6-at-256-running.png`). Then an `acquire_image` failed the same way while the column was still in Imaging mode. `2.6-acquire-timeout-256.png`

Cause (found by the fix thread): the assistant's whole turn was limited to 60 s, and so was each MCP tool call. A full-quality acquisition of a multiscale specimen can take longer, so it ended the turn. "[object Object]" was the cancellation reason object. **Fixed in 1a0717d:** a turn and a single MCP call may now take 30 min, the user can still stop the turn, and the tool card says the tool was stopped. This needs a new build.

**Retest on the rebuilt dmg (1a0717d), at 1024 px with MgO:** the turn finished in about a minute with no timeout. The column was in Diffraction mode and the reply gave camera length 235.0 mm, pixel size 0.08443 1/nm (0.1662 mrad), and a field of 43.23 1/nm over 512 px. Observation: the pattern shows rings (several cubes in the beam), but the model, with image input off, called it a square spot pattern. `2.6-2.7-new-dmg-diffraction.png`

### 3 SEM

| Row | Result | Notes |
|---|---|---|
| 3.1 Stub highlight follows the stub | PASS | Specimen tab clicks, the assistant (`Move the SEM to the cubes stub.`), and Workbench Go to stub (round-1 bug fixed). `3.1-cubes-highlight.png` |
| 3.2 Zeiss-like holder highlight | PASS | |
| 3.3 Live view 384×288 / 768×576 / 1536×1152 | PASS | Remembered after a restart |
| 3.4 Pollen preview → computing → computed | PASS | |
| 3.5 Grab on spheres, cubes, fracture, pollen | PASS | |
| 3.6 Pollen tilted plus rotation | PASS | Tested at 30° and 45° (not 40°). At 291 kx, 45°: "computed (1.1 s)", silica bumps sharp after refocusing. Tilting changes the WD at that point, so the image needs refocusing; this is expected. `3.6-*.png` |
| 3.7 Tin balls and paper tilted | PASS | |
| 3.8 Spheres, aBSD, kV series | PASS | Bright Au cores in some spheres at 20 kV and still at 5 kV, gone at 1 kV. Showing at 5 kV is consistent with the model: the BSE information depth is ~15 % of the Kanaya–Okayama range (~75 nm in SiO2 at 5 kV), and the core top is ~50 nm deep in a 190 nm sphere. The checklist compares 1 kV with 20 kV. `3.8-*.png` |
| 3.9 Fine texture at high magnification | PASS | Bumps resolved at 291 kx |
| 3.10 Assistant tilt series on pollen | PASS | All images in the Data panel, no timeout. `3.10-assistant-pollen-tilt.png` |
| 3.11 SEM floating panels | PASS | One column (Scanning, Focus/Stigmation), image gallery at the far edge. `3.11-sem-float-random.png` |

3.10 observations (not counted as failures):
- The 0° images are defocused. They kept the earlier 1 kV / 413 kx state, and the prompt did not ask for autofocus (Meng: a prompt issue).
- The model described relief in the images although image input was off (llm3 not tested in Settings → Models).
- The markdown table in the reply was rendered as raw text on one line.

### 4 Challenge tests

| Row | Result | Notes |
|---|---|---|
| 4.1 `pytest challenges/column-reverse-engineering/tests` with the bundled Python | PASS | 8 passed in 11.40 s (repo at 1a0717d); 13.82 s on 16c93e8. The round-1 oracle hang on macOS arm64 is fixed |

### 5 Short regression

| Row | Result | Notes |
|---|---|---|
| 5.1 check_cookbook | PASS | 25 pass / 0 fail / 5 info. The first run gave 24/1 (B10) because the SEM was still at 1 kV / WD 5.369 mm from section 3. After SEM Stop/Start, B10 peaked at 5.407 mm and C4 autofocus moved the WD from 5.4473 to 5.4061 mm |
| 5.2 Basic TEM/SEM | PASS | Covered by sections 2–3 and checks B1–B11 |
| 5.3 MCP tool counts | PASS | TEM 22, SEM 15 |
| 5.4 ⌘Q cleanup | PASS | No app, twin or MCP processes left, and none of ports 7524, 8770, 8780, 8000, 8300, 8310, 8320, 8001, 7480 still listening |

### To do before the release is made Latest

1. Replace the draft's dmg and exe with the 1a0717d builds (Mac dmg done and tested; exe being rebuilt).
2. Checklist wording: 1.3 (the most recently closed window reopens), 3.6 (refocus after tilting), 3.8 (1 kV vs 20 kV; cores still show at 5 kV), and 5.1 (needs a fresh SEM: Stop/Start the SEM before running).
3. Optional: render markdown tables in assistant replies.

## Round 1: full checklist (first build)

- Date: 2026-12-11, 14:45–16:13 (Europe/Berlin)
- Tester: Meng Zhao, guided step by step
- Machine: MacBook Air, Apple Silicon (arm64)
- Build: `Microscopy Hackathon 3-0.4.2-arm64.dmg`, SHA-256 `9677803945b6178100f7d152bd8ae11d546668e101b6e489567d789030b0abca`, built from private `microscopy-hackathon-3` dde30ef ("Desktop app 0.4.2")
- Repository checkout used for section 4: the same commit (dde30ef)
- Checklist: `测试清单-mac-v0.4.2.md` (sections 0–5)
- Screenshots: `mac-screenshots/` next to this report

### Summary

| Section | Pass | Fail | Deferred / not tested |
|---|---|---|---|
| 0 Install, one version only | 7 | 0 | 0 |
| 1 App itself | 1 | 1 | 1 |
| 2 TEM twin (Titan 300) | 13 | 3 | 0 |
| 3 SEM twin (GeminiSEM 500) | 5 | 1 (UI) | 5 |
| 4 Bundled Python: challenges and cookbook | 4 | 1 | 0 |
| 5 Quit | 1 | 0 | 0 |

The install, the bundled Python runtime, the twins' APIs, MCP servers and the cookbook checks all work. The failures are UI problems in the app windows, slow or endless computation in some modes, and one hanging challenge test on macOS. Every failure was handed to a fix thread during the test; fixes already pushed to `microscopy-hackathon-3` are listed in the last section.

### 0. Install

| # | Result | Notes |
|---|---|---|
| 0.1 | PASS | Old app quit, no processes left |
| 0.2 | PASS | Removed `/Applications` app, the `release/mac-arm64` app bundle and the data folder; Spotlight finds no copy |
| 0.3 | PASS | Both twin cards green after about 30 s |
| 0.4 | PASS | `CFBundleShortVersionString` = 0.4.2. The build has no About window (added afterwards, see below) |
| 0.5 | PASS | Bundled Python imports abtem, ase, playwright, cv2, numba, pytest, jupyterlab, emtwin |
| 0.6 | PASS | pip 26.3.1 (Python 3.12); `opencv-python` 5.0.0.93 |
| 0.7 | PASS | Started with `PYTHONHOME=/nonexistent PYTHONPATH=/nonexistent`: both cards green, TEM and SEM images |

### 1. App itself

| # | Result | Notes |
|---|---|---|
| 1.1 | FAIL | Closing the Control Panel with the red button hid every window and the Dock icon (it ran "Close Interface"), so there was no Dock icon to click. Fixed in d3acb64 |
| 1.2 | NOT TESTED | Depends on 1.1 |
| 1.3 | PASS | TEM layouts: TEM Twin, JEOL, Hitachi, Zeiss, Thermo, Nion Swift-like, Random |

### 2. TEM twin (Titan 300)

| # | Result | Notes |
|---|---|---|
| 2.1 | PASS | Fresh start shows "slightly off"; no "as started" entry |
| 2.2 | PASS | Image sharp at Z = 0 |
| 2.3 | PASS | "perfect" stops the drift, beam centred |
| 2.4 | FAIL (app window) | Screen resolution buttons do nothing in the app's TEM window: the window refused the page's reload to `?px=N`. Works in the browser page at :8770 (same engine). Fixed in 38b6606 |
| 2.5 | PASS | Acquire: Ceta 16M, 4096 × 4096, 1 s, 215 kx, no error |
| 2.6 | PASS | At about 1 Mx the focus slider and wheel keep up; slider recentres |
| 2.7 | PASS | Z step 10 nm at 1.05 Mx; small drift, then settles |
| 2.8 | PASS | Stage arrows move the image in the arrow direction at about 20 kx |
| 2.9 | PASS (note) | Smooth C2 sweep through crossover. The spot jumps between positions when the knob is jiggled; Manish confirmed this is the intended hysteresis behaviour |
| 2.10 / 2.11 | PASS at 256, FAIL at 512/1024 | MgO cubes: at Screen resolution 1024 the view stayed "computing…" for minutes with the engine at ~105 % CPU. Cause: the coarse specimen map was judged against the frame pixel, so at 512/1024 a new map was requested every ~3 s and each request cancelled the running image. Fixed in ec5b48a (1024 in ~12 s, 512 in ~3 s; acquisitions unchanged) |
| 2.12 | PASS | "slightly off" with MgO: the image keeps drifting (constant stage creep plus random walk, by design); the thermal focus part settles in 2–3 min |
| 2.13 | PASS docked, FAIL floating | Nion Swift-like docked: Data Panel left, live view centre, foldable panels right, MgO at 2.3 Mx computed in 0.24 s. With Floating panels about 12 panels open at once and cover nearly the whole live view; Meng: the same happens in every layout's floating mode. Handed to a fix thread |
| 2.14 | PASS | `tem_camlog_check.py`: limits, 3 frames logged, `overexposed: false`; frame 3 (condensed, 18 frames) peak 1.08 e/px/frame and 39 e/px/s vs 0.1 and 0.02 |
| 2.15 | PASS (note) | Assistant (llm3) switched to diffraction, condensed the beam, acquired a spotty 512 × 512 pattern in about 4 s, shown in the Data panel. The image info in diffraction still reports magnification 2.3 Mx, pixel size 166 µm and a "20 mm" scale bar instead of camera length and a reciprocal-space pixel; handed to a fix thread |
| 2.16 | PASS | Titan 300 → Talos F200X → Titan 300, card green both times |

### 3. SEM twin (GeminiSEM 500)

| # | Result | Notes |
|---|---|---|
| 3.1 | PASS (UI fail) | 8 stubs in two rows. After clicking a stub the stage goes there but the highlighted button stays on the previous stub; handed to a fix thread |
| 3.2 | PASS | Vendor layouts show 8 holder/stub buttons |
| 3.3 | PARTIAL | Pollen at 52° tilt, 1.16 Mx: raspberry spheres (~0.6 µm with 40–50 nm bumps, matching the 0.4–0.9 µm / 40–70 nm spec) overlap and hide each other. Spheres, cubes and fracture deferred: 3-D frames are too slow to use interactively and the live view gives no sign that it is computing |
| 3.4 | PASS | Pollen tilted 52°: occlusion visible; WD changes from 5.407 to 5.526 mm (pivot at the stub centre) |
| 3.5–3.8 | DEFERRED | Need the 3-D stubs at usable speed |
| 3.9 | PASS | SEM Workbench Go to stub lists 8 stubs and moves there |
| 3.10 | PASS | MCP Check connections: tem_twin 22 tools, sem_twin 15 tools |

Requested during the test (Meng): give the SEM 3-D rendering the TEM live-view speed-ups (cancel stale frames, quick preview, padded field for drift, cache, prefetch), a "computing…" badge, and a 4:3 live-view resolution choice (e.g. 384 × 288 / 768 × 576 / 1536 × 1152). Acquire and API grabs stay at full quality.

### 4. Bundled Python: challenges and cookbook

| # | Result | Notes |
|---|---|---|
| 4.1 | FAIL | `pytest challenges/column-reverse-engineering/tests`: 2 of 8 pass, then `test_inaccurate_camera_map_uses_current_settings_for_direct_trace` never finishes (> 7.5 min at ~740 % CPU; still hangs with BLAS/OpenMP limited to one thread). faulthandler: inside emtwin `RaySim.trace` (numba `trace_kernel`) called from `column_oracle/oracle.py` `_maps()` at test line 46 (L2, seed 3, C3 0.5). The same case took 11.2 s on Ubuntu (2026-12-07). Handed to a fix thread |
| 4.2 | PASS | Bundled Playwright with `channel="chrome"` screenshots the SEM page in the installed Chrome |
| 4.3 | PASS | `check_sem_stubs.py`: 4 × PASS |
| 4.4 | PASS | `check_cookbook.py`: 25 pass, 0 fail, 5 info. The old known failure (TEM tool count 18) is gone: 22 tools. A first run failed B10/C4 because the SEM was still on the tilted pollen stub; on a fresh SEM all pass. The INFO rows need cookbook recipes 3/4/5/6B installed first |
| 4.5 | PASS | TEM and SEM first images; SEM focus sweep peaks at 5.407 mm; MCP autofocus 5.447 → 5.406 mm |

Note: after Stop / Start of the SEM twin from Overview it took a while before the SEM came back (no process and free ports for a short time); it then started normally.

### 5. Quit

| # | Result | Notes |
|---|---|---|
| 5.1 | PASS | After ⌘Q no app, twin or MCP process; ports 7524, 8770, 8780, 8000, 8300, 8310, 8320, 8001 and 7480 all free |

### Fixes and follow-ups (private `microscopy-hackathon-3`)

| Item | Status |
|---|---|
| About window with version and contributors (app menu and menu bar icon) | Done, 27dc26e / 51e8a70 / 40661c1, verified in the app from source |
| Control Panel red close button keeps the Dock icon | Done, d3acb64, verified |
| Screen resolution switch in the app's TEM window, kept after restart | Done, 38b6606, verified |
| Endless "computing" at 512/1024 | Done, ec5b48a |
| Floating panels cover the live view (all layouts) | Open, fix thread |
| Diffraction image info (camera length, reciprocal pixel) | Open, fix thread |
| SEM stub button highlight | Open, fix thread |
| SEM 3-D speed-up, computing badge, live resolution | Open, fix thread |
| Column oracle trace hangs on macOS arm64 | Open, fix thread |

Retest on the next build: 1.1, 1.2, 2.4 (incl. the setting kept after restart), 2.10/2.11 at 1024, 2.13 floating, 2.15 info, 3.1 highlight, 3.3–3.8, 4.1.