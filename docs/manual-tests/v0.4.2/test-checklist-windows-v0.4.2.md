# Windows test checklist, Microscopy Hackathon 3 v0.4.2

What to test: `Microscopy-Hackathon-3-Setup-0.4.2.exe` (Windows 11 or 10, x64). This list covers every change since v0.4.1.
Tick each item. If one fails, write down what you saw and take a screenshot. Copy the prompts for the app's assistant exactly as written.
Please send back this file with your results and the screenshots.

`<app python>` is the command you get from Control panel → **Twins & ports** → **Your own Python scripts** → **Copy**. In PowerShell, put `&` in front of it.
`<EDMORE>` is a checkout of https://github.com/ben-mengz/EDMORE (`git clone https://github.com/ben-mengz/EDMORE`, branch `main`).
`tem_camlog_check.py` is attached with this checklist.

---

## 0. Install: keep only one version

| # | What to do | Expected | Result |
|---|---|---|---|
| 0.1 | If an older version is installed: quit it (tray icon → Quit, or Ctrl+Q), then uninstall it in Settings → Apps | Task Manager shows no `Microscopy Hackathon 3` and no twin `python.exe` | ☐ |
| 0.2 | Delete the data folder `%APPDATA%\Microscopy Hackathon 3` (for a clean start) | The folder is gone | ☐ |
| 0.3 | Double-click the installer | SmartScreen says "Windows protected your PC": **More info → Run anyway** installs it (the installer is not signed) | ☐ |
| 0.4 | Start the app from the Start menu. Time it until both cards on the Overview (TEM and SEM) are green | It starts. Note the seconds (the first start installs the Python runtime, a few minutes is normal) | ☐ |
| 0.5 | Open **About** (app menu or tray icon) | Version 0.4.2 and the contributors; the App line is Meng Zhao, Manish Kumar, Christoph T. Koch | ☐ |
| 0.6 | PowerShell: `& <app python> -c "import abtem, ase, playwright, cv2, numba, pytest, jupyterlab, emtwin; print('ok')"` | Prints `ok` | ☐ |
| 0.7 | PowerShell: `& <app python> -m pip --version` and `& <app python> -m pip show opencv-python` | Both print a version (pip was missing before; OpenCV is now the `opencv-python` package) | ☐ |

## 1. A Python installed on the computer must not break the app

This was a real bug on Windows with Anaconda: the twins stopped and the SEM MCP server said "server support is not installed".

| # | What to do | Expected | Result |
|---|---|---|---|
| 1.1 | Quit the app (Ctrl+Q). In PowerShell: `$env:PYTHONHOME="C:\nonexistent"; $env:PYTHONPATH="C:\nonexistent"; & "<install folder>\Microscopy Hackathon 3.exe"` (`<install folder>` is the folder you chose in the installer; for a per-user install it is `%LOCALAPPDATA%\Programs\Microscopy Hackathon 3`) | Both cards turn green; TEM and SEM both take images | ☐ |
| 1.2 | If Anaconda or another Python is installed and on PATH: start the app normally from the Start menu | Both cards green; Control panel → MCP servers → **Check connections** shows TEM 22 tools and SEM 15 tools | ☐ |

## 2. App

| # | What to do | Expected | Result |
|---|---|---|---|
| 2.1 | Open the TEM twin window, then the workspace, then click the TEM twin window again. Minimise everything and click the taskbar icon (or start the app again from the Start menu) | The window used last (TEM twin) comes back, not always the workspace | ☐ |
| 2.1b | Open the control panel and close it with its × button | Only the control panel closes; the app keeps running (tray icon still there) | ☐ |
| 2.2 | Overview → TEM card → layout list | It has the new **Nion Swift-like** layout; the others are still there | ☐ |

## 3. TEM twin (Titan 300, the default)

First insert the holder, open the valves and unblank the beam (or run cookbook 1: `& <app python> <EDMORE>\docs\cookbook\examples\tem_first_image.py`).

| # | What to do | Expected | Result |
|---|---|---|---|
| 3.1 | Right after the start, open the Column stability menu | **slightly off** is selected; there is no "as started" entry any more | ☐ |
| 3.2 | Right after the start, Z = 0, any SA magnification | The image is sharp (in focus at Z = 0) | ☐ |
| 3.3 | Column stability → **perfect**, wait a few seconds | No drift, and no residual misalignment (the beam is centred) | ☐ |
| 3.4 | **In the app's TEM window** (not a browser): Imaging tab → **Screen resolution**: 512, then 1024, then 256 | The window reloads each time; same field, finer image at more pixels; at 1024 about 3 frames per second or less is normal. Choose 1024, quit (Ctrl+Q) and restart: the window is still at 1024 | ☐ |
| 3.5 | At 1024, Acquire an image | It works, no error; the image appears in the acquired list | ☐ |
| 3.6 | At about 1 Mx (Mh range), drag the focus slider quickly back and forth, then use the mouse wheel on it | The image keeps up (it used to lag by seconds at high magnification). The slider covers only a window around the current focus and recentres when released; the wheel steps the focus | ☐ |
| 3.7 | At about 1 Mx, click Stage Z ± a few times | Small Z steps (nanometres, not 0.2 µm); a short drift after each move, then it settles; the image shifts a little with Z | ☐ |
| 3.8 | At about 20 kx, press the stage arrows → ← ↑ ↓ | The view moves in the arrow's direction on screen (it used to be turned by 90°) | ☐ |
| 3.9 | At about 1 Mx, drag the C2 Intensity slider slowly through crossover, then turn the knob back and forth in small steps | Smooth drag; the beam converges to a small disc (about 5 nm at spot 3); no flat bands or square corner on the screen near crossover; small back-and-forth turns do not make the beam jump between two places | ☐ |
| 3.10 | Load MgO cubes, go to about 1–1.5 Mx; while the twin says it is computing, change the magnification | The new setting takes effect at once; the old computation is cancelled; controls stay responsive | ☐ |
| 3.11 | At about 1 Mx on an MgO cube | Atomic detail appears (5–12 s the first time, about 1 s after that) | ☐ |
| 3.11b | MgO cubes at about 59 kx with Screen resolution 1024, then 512; leave it alone | The image finishes computing (about 12 s at 1024, about 3 s at 512); it does not stay on "computing…" | ☐ |
| 3.12 | With Column stability "slightly off", leave the view alone for a minute | The image pans with the drift without recomputing every time | ☐ |
| 3.13 | Switch the TEM layout to **Nion Swift-like** | Data Panel with acquired images on the left, black live display in the middle, foldable panels on the right (Camera Control, Scan Control, Magnification, Focus, Stage, Apertures, ...). HT, magnification, focus and Acquire work | ☐ |
| 3.13b | In every TEM layout (TEM Twin, JEOL, Hitachi, Zeiss, Thermo, Nion Swift-like, Random) tick **Floating panels** | Only one column of panels opens at the start (Camera, Magnification, Focus, Mode, Column), at one side; the live view stays free; the image list opens at the other edge; other panels open from the **View** menu; **Window → Arrange** lays them out | ☐ |
| 3.14 | In an empty folder: `& <app python> tem_camlog_check.py` | Prints `limits`, `3 frames logged` and one line per frame with `full_well_fraction` and `overexposed: false`; the third frame (condensed beam, 18 frames) has a clearly higher dose | ☐ |
| 3.15 | Ask the assistant: `Switch the TEM twin to diffraction, condense the beam onto a single MgO cube, acquire a camera image and tell me the camera length and the pixel size.` | A nano-beam diffraction pattern (spots) appears in the Data panel within a few seconds. The answer gives a camera length (mm) and a pixel size in 1/nm, no magnification; the Data panel scale bar is in 1/nm | ☐ |
| 3.16 | Overview → TEM card: switch to Talos F200X, then back to Titan 300 | Both start, the card turns green | ☐ |

## 4. SEM twin (GeminiSEM 500)

| # | What to do | Expected | Result |
|---|---|---|---|
| 4.1 | SEM page → Specimen tab; click spheres, then pollen | Two rows of stub buttons, eight in total: calibration grid, tin balls, gold on carbon, paper; spheres, cubes, fracture, pollen. The highlighted button follows the stub the stage is on (also after the assistant's `go_to_stub` and the Workbench's Go to stub) | ☐ |
| 4.2 | Holder panel in each vendor layout (Zeiss, Thermo, JEOL, Hitachi, Tescan, Random) | Each has eight holder buttons | ☐ |
| 4.2b | Scan tab → live view resolution 384 × 288, 768 × 576, 1536 × 1152; quit and restart | All work; the choice is kept | ☐ |
| 4.2c | On pollen, drag the magnification or focus, then stop | While dragging: grey "preview" badge (fewer pixels, follows the controls); after stopping: amber "computing… N s", then green "computed (N s)" | ☐ |
| 4.3 | Go to spheres, cubes, fracture and pollen; grab an image of each (pick a magnification where you can see them) | All look 3-D: spheres, cubes, a fracture surface with grains, spheres covered with small bumps. About 1–2 s per frame; fracture about 6 s | ☐ |
| 4.4 | On pollen, tilt the stage to 40°, then change the rotation | You see sides and occlusion; things near the stub centre stay in view (the stage pivots about the stub surface) | ☐ |
| 4.5 | Tilt the first-row tin balls and paper to 40° | Tin balls are full spheres and paper fibres are cylinders, 3-D when tilted | ☐ |
| 4.6 | Spheres at 1 kV and at 20 kV with a BSE / aBSD detector | At 20 kV some spheres show a bright Au core; at 1 kV they do not (low kV only sees the surface) | ☐ |
| 4.7 | Focus at high magnification | Every surface has fine texture, so you can tell when it is in focus | ☐ |
| 4.8 | Ask the assistant: `Move the SEM to the pollen stub, tilt the stage to 40 degrees, grab an image, then tilt back to 0 and grab another one.` | It uses `go_to_stub` and `move_stage`; both images go to the Data panel; the tilted one looks 3-D | ☐ |
| 4.9 | SEM Workbench → **Go to stub** | All eight stubs are listed and work | ☐ |
| 4.10 | Control panel → MCP servers → Check connections | TEM 22 tools, SEM 15 tools | ☐ |
| 4.11 | In every SEM layout tick **Floating panels** | Only one column opens at the start (Scan, Focus, Magnification, Gun, Detectors); the live view stays free | ☐ |

## 5. The app's Python runs the challenges and the cookbook

| # | What to do | Expected | Result |
|---|---|---|---|
| 5.1 | In `<EDMORE>`: `& <app python> -m pytest challenges\column-reverse-engineering\tests -q` | All 8 pass; none hangs (one hung on macOS in the first build). Note the time | ☐ |
| 5.2 | A three-line script: `from playwright.sync_api import sync_playwright`, open `http://127.0.0.1:8310/` with `channel="msedge"` and save a screenshot | Edge opens the SEM page and the screenshot is saved (no browser is bundled; it uses Edge or Chrome on the computer) | ☐ |
| 5.3 | `& <app python> <EDMORE>\scripts\check_sem_stubs.py` | Four lines, all PASS | ☐ |
| 5.4 | Cookbook 1 (`tem_first_image.py`, `sem_first_image.py`) and cookbook 5 (SEM focus sweep in the Workbench) | As before; the SEM best WD is about 5.407 mm | ☐ |

## 6. Quit

| # | What to do | Expected | Result |
|---|---|---|---|
| 6.1 | Ctrl+Q (or tray icon → Quit) | No app, python or node process left in Task Manager | ☐ |
