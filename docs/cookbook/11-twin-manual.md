# 11. User manual of the digital twins

[Cookbook](README.md) · Previous: [10. Vendor-like UI layouts of the twins](10-ui-layouts.md)

This chapter is the user manual of the two twins: what each part of their pages does, how to bring the microscope to
a first image, how to set how well the column is aligned and how much it drifts, and where each twin can be reached
from (page, Python, Workbench, MCP). The other recipes go deeper into single topics; this chapter links to them.

| Twin | Stands for | Direct API | Page | Workbench | MCP server |
|---|---|---|---|---|---|
| TEM | Thermo Fisher Titan 300 (3217) or Talos F200X | OpenScript `7524` | app window, or `http://127.0.0.1:8770/` | `http://127.0.0.1:8780/` | `http://127.0.0.1:8000/mcp` |
| SEM | ZEISS GeminiSEM 500 | SmartSEM EM API `8300` | app window, or `http://127.0.0.1:8310/` | `http://127.0.0.1:8320/` | `http://127.0.0.1:8001/mcp` |

These are the default ports; **Twins & ports** in the control panel changes them.

## Contents

- [One microscope, many views](#one-microscope-many-views)
- [The twin cards on Overview](#the-twin-cards-on-overview)
- [TEM twin](#tem-twin): [first image](#tem-first-image), [the page](#the-tem-page), [the tabs](#the-tem-tabs),
  [column stability](#column-stability-how-much-the-column-drifts),
  [FEG registers](#feg-registers), [drift, hysteresis and distortion](#drift-hysteresis-and-distortion),
  [checking your alignment](#checking-your-alignment), [specimens](#specimens), [images and files](#images-and-files),
  [free lens control](#free-lens-control)
- [SEM twin](#sem-twin): [the page](#the-sem-page), [the tabs](#the-sem-tabs), [misalignment and drift](#sem-misalignment-and-drift)
- [Vendor-like layouts and floating panels](#vendor-like-layouts-and-floating-panels)
- [Scripting the twin-only settings](#scripting-the-twin-only-settings)
- [Python Workbench and its /twin page](#python-workbench-and-its-twin-page)
- [MCP tools](#mcp-tools)
- [Good to know](#good-to-know)

## One microscope, many views

Each twin computes its microscope in its own Python process. A twin page, in the app's window or in a browser, is a
view of that microscope: it shows the live image and sends what you press back to the twin. So:

- Every page shows the same microscope. Change the magnification in a browser page and the app's window follows.
- Closing a twin window loses nothing. **Open twin** shows the same microscope again.
- OpenScript or EM API scripts, the Workbench, the MCP tools (and so the assistant) change the same microscope you see.
- **Stop twin** on the twin's card, or quitting the app, ends the simulation. The next start begins from the start-up
  state again (holder out, valves closed on the TEM; ready to image on the SEM).

## The twin cards on Overview

Control panel → **Overview** has one card per twin:

| On the card | What it does |
|---|---|
| Status and ports | green when the twin runs; every port with its address |
| **Open twin** | opens the twin's window (also `Cmd+Shift+T` / `Cmd+Shift+S`, `Ctrl` on Windows) |
| **Python Workbench** | opens the twin's Workbench ([below](#python-workbench-and-its-twin-page)) |
| **Edit MCP tools** | opens the Workbench's **MCP tools** tab ([recipe 2](2-mcp.md#change-the-tools-the-assistant-gets)) |
| **Start twin** / **Stop twin** | starts or ends the twin, its Workbench and its MCP server |
| **Microscope** (TEM only) | Titan 300 (3217) or Talos F200X. Changing it restarts the TEM twin |
| **UI layout**, **Floating panels** | the look of the twin window ([recipe 10](10-ui-layouts.md)); a change reloads only the page |

## TEM twin

The TEM twin is `tem_twin3` by Manish Kumar and Meng Zhao, calibrated to a real Talos F200X (field of view, image
rotation, image shift response, stage, condenser crossover, screen current; see [Digital twins](../digital-twin.md)).
In the app it offers TEM imaging and diffraction; STEM and EDS are switched off.

### TEM: first image

The twin starts cold, as a real column after a holder exchange:

1. **Column** tab (or **Specimen** tab) → **Insert holder**. The airlock pumps first, then the holder goes in.
2. Wait until **Vacuum** reads **Ready**, then **Column valves** → **Open**.
3. **Beam** → **Beam on**. The high tension is already at the instrument's value (300 kV Titan, 200 kV Talos).
4. **Imaging** tab: choose a magnification (ranges **LM**, **Mi**, **SA**, **Mh**), and spread or focus the beam with
   **Illumination** → **Brightness · Intensity (C2)**.
5. **Camera** tab → **Search** or **Preview** for a live view, **Acquire** for one image.

The same in one call: the Workbench function **Column → Prepare column**, the MCP tool `specimen_holder` then
`beam_control`, or [recipe 1](1-digital-twins.md)'s `tem_first_image.py`.

### The TEM page

![The TEM twin page in its own layout (Titan 300, 59 kx, camera in Search): top bar, tabs, the Imaging tab, the live view, the acquired images and the alignment procedure](images/manual-tem-page.png)

The page has five parts, from the top:

**1. Top bar: the twin's own settings** (things a real microscope does not have):

![Top bar: step size, Ray view, Guide cues, Simulate drift, New misalignment, Column stability, Segmentation, Python workbench, Acquired images](images/manual-tem-topbar.png)

| Control | What it does |
|---|---|
| **Step size** Fine / Coarse | how far one click on an arrow, or one wheel step, moves a control |
| **Ray view** | the live ray diagram beside the controls while you align |
| **Guide cues** | highlights the controls of the current step of the alignment procedure |
| **Simulate drift** | one random kick to the column ([below](#drift-hysteresis-and-distortion)) |
| **New misalignment** | a new, randomly misaligned column ([below](#drift-hysteresis-and-distortion)) |
| **Column stability** | how much the column drifts ([below](#column-stability-how-much-the-column-drifts)) |
| **Segmentation** | overlay of hole / carbon / particle on the live image ([below](#checking-your-alignment)) |
| **Python workbench** | opens the twin's Workbench ([below](#python-workbench-and-its-twin-page)) |
| **Acquired images** | shows or hides the list of acquired images beside the live view |

**2. Tabs:** the microscope's functions, one tab per group ([next section](#the-tem-tabs)).

**3. Live view:** the fluorescent screen or the camera, with mode, magnification, high tension, spot, beam size and
camera state written on it, and the screen current at the top right. Below it a status line: beam centroid, beam
radius, ellipticity, what is under the screen centre (hole, carbon, particle), the specimen and the seed of the hidden
misalignment. The mouse wheel over the magnification or the intensity steps it.

**4. Alignment procedure** (right): a 20-step checklist from *Insert the specimen holder* to *Set Scherzer focus and
acquire*. The current step is open and says what to do; a step ticks itself when the twin sees it done (**Back**,
**Skip step** below the list). With **Guide cues** on, the controls of that step are highlighted. Under it the **Log**.

<img src="images/manual-tem-alignment-procedure.png" width="340" alt="Alignment procedure: steps 1-4 ticked, step 5 'Centre the beam with beam shift' open with its instructions">

**5. Acquired images:** every image you acquired, as a vertical list of thumbnails beside the live view; a click
opens the [image viewer](#images-and-files). Drag the grip under the live view to make it taller or shorter and the
bar between the two to set the list's width; **⇄** swaps their sides, **×** hides the list (the **Acquired images**
button in the header shows it again). See [cookbook 10](10-ui-layouts.md#live-view-and-image-list).

### The TEM tabs

The X / Y pads have four arrows and a knob in the middle that you drag, like the multifunction knobs of a real
column.

**Specimen.** Holder in / out (with the airlock and the pressures), the specimen in the holder, and the specimen
builders ([Specimens](#specimens)).

![Specimen tab](images/manual-tem-tab-spec.png)

**Column.** Holder, **High tension**, **Beam on**, **Spot size** 1-9, **Column valves**, **Vacuum** (gun, column and
projection pressures), the **FEG registers** ([below](#feg-registers)), **Normalize** the lenses, **Drift &
hysteresis** and **Image rotation & distortion** on / off ([below](#drift-hysteresis-and-distortion)), and the
OpenScript link (*Engine view*: this page is a view of the twin's engine).

<img src="images/manual-tem-tab-column.png" width="720" alt="Column tab with the FEG register 'Perfect align' selected">

**Illumination.** **Brightness · Intensity (C2)**: spread the beam or focus it to a spot (the crossover is near 0.48
at spot 3). **Beam shift** moves it on the screen.

<img src="images/manual-tem-tab-illum.png" width="600" alt="Illumination tab: intensity slider and the beam shift pad">

**Apertures.** Choose **Condenser (C2)**, **Objective** or **Selected area (SA)**, its **Size**, **Insert** /
**Retract**, and centre it with the pad.

![Apertures tab](images/manual-tem-tab-ap.png)

**Stigmators.** **Condenser**, **Objective** or **Diffraction** stigmator, on the pad.

<img src="images/manual-tem-tab-stig.png" width="370" alt="Stigmators tab">

**Direct alignments.** Pick what the pad moves: gun tilt, gun shift, condenser lens centre (C2), beam tilt pivot
points X and Y, rotation centre, coma-free alignment X and Y, diffraction alignment (projector). The wobbler that
belongs to a step runs while it is selected, as on the microscope.

<img src="images/manual-tem-tab-dir.png" width="370" alt="Direct alignments tab: pad and the selector">

**Stage.** X / Y pad, height Z (− Z / + Z), tilt α and β (double tilt), **α = β = 0** and the **Reset** buttons
(Z = 0 is the stage zero, not the eucentric height of the specimen).

![Stage tab](images/manual-tem-tab-stage.png)

**Imaging.** **Imaging** / **Diffraction**; magnification (ranges **LM**, **Mi**, **SA**, **Mh**, − / +) or camera
length; **Objective focus** (− focus, + focus, **Eucentric focus**); fluorescent screen **Inserted · SmartCam** /
**Lifted · Ceta** and the display; **Camera view** (full field, or 1:1 camera pixels); **Wobbler** (image, focus,
HT); **Live FFT**; **Beam stop**; **Acquire**.

![Imaging tab](images/manual-tem-tab-imaging.png)

**Camera.** The BM-Ceta (Ceta 16M, 4096 × 4096, 14 µm pixels): **Search** / **Preview** / **Stop** live modes,
readout area, exposure and binning for Search, Preview and Acquire, frames summed (low, medium, high dose), **Image
correction** (dark + gain corrected, or raw with bias and fixed pattern), contrast (auto, black, white, gamma, show
saturation), the histogram in counts per pixel and frame, and **Acquire**.

![Camera tab](images/manual-tem-tab-cam.png)

**Ray diagram.** First-order rays through the column, driven by the live controls: x–z, y–z or both, animations
(focus wobble, beam-tilt wobble, intensity sweep), rays per fan, **Show the hidden misalignments**, scattered beams,
**Save SVG / PNG**. The table on the right lists every error the rays show.

![Ray diagram tab: the Titan column in x-z and y-z with the hidden misalignments shown](images/manual-tem-tab-rays.png)

**Ground truth**, **Scripting** and **Controls**: the hidden misalignments ([below](#checking-your-alignment)), the
page's JavaScript API (`TEM.get()`, `TEM.set(...)`, `TEM.acquire()`, ... with units), and a hardware control panel
in the browser (WebHID: connect it and assign its knobs and buttons to twin functions).

### Column stability: how much the column drifts

The **Column stability** selector at the top of the page sets
how much the column moves by itself. It changes only the drift: specimen and stage drift, thermal relaxation, lens
hysteresis, HT drift and gun drift ([next sections](#drift-hysteresis-and-distortion)). The column's hidden
misalignment and the controls stay as they are, so whatever you aligned stays aligned; from then on it drifts away at
the chosen rate.

In a vendor-like layout the page's top bar is hidden: Column stability is in **Tools → Twin settings (misalignment,
drift, guide cues)**, together with Simulate drift and New misalignment
([picture](#vendor-like-layouts-and-floating-panels)).

| Column stability | Specimen drift (nm/s) | Settling after a stage move (nm/s) | Random walk (nm/√s) | Thermal relaxation after a mag change | Lens hysteresis | HT drift (ppm/√min) | Gun drift (gun-tilt units/√min) |
|---|---|---|---|---|---|---|---|
| perfect (no drift) | 0 | 0 | 0 | none | none | 0 | 0 |
| slightly off (default) | 0.003 | 0.2 | 0.005 | 3 nm, 120 s | × 0.5 | 0.05 | 0.002 |
| realistic (real Talos) | 0.005 | 0.3 | 0.02 | 10 nm, 180 s | × 1 | 0.15 | 0.005 |
| poor | 0.01 | 0.5 | 0.05 | 25 nm, 240 s | × 1.8 | 0.4 | 0.015 |
| very poor | 0.03 | 1 | 0.12 | 60 nm, 300 s | × 3 | 1 | 0.04 |

The twin starts at *slightly off* (settings file: `startup.column_stability`). *Realistic* is what the real Talos F200X
showed: minutes of settling after a magnification change. Lens hysteresis × 1 means about 6 nm of objective focus,
a few nm of C2 beam position and a few per mille of the field for the magnification.

How far the column itself is off is a separate thing: **New misalignment** draws a new misaligned column, and the
**FEG registers** below put the gun and condenser controls on it. From a script, a level can also move the hidden
misalignment ([Scripting the twin-only settings](#scripting-the-twin-only-settings)).

### FEG registers

As on the microscope, an FEG register stores the preliminary alignment you do once, so you can recall it instead of
aligning again: high tension, spot size, intensity, gun tilt, gun shift, the C2 aperture (size, in or out, centring),
the condenser stigmator and the beam shift.

**Column** tab → **FEG registers**:

| Control | What it does |
|---|---|
| the list | the built-in registers first, then yours |
| **Recall** | puts the register's values on the controls |
| **Delete** | deletes one of your registers |
| **at start-up** | recalls this register every time the twin starts |
| name + **Save current** | stores the current values under that name |

Two built-in registers are always there. They are made for the column as it is when you recall them, so they work
after **New misalignment** too:

| Built-in register | What it does |
|---|---|
| **Perfect align** | puts gun tilt, gun shift, the C2 aperture (inserted and centred), the C2 stigmator and the beam shift exactly on this column's hidden misalignment. The alignment procedure ticks those steps |
| **Almost perfect** | the same, but each a little off (about twice the tolerance of each alignment step), always the same way for one column: something left to correct |

They leave high tension, spot size and intensity as they are, and they cannot be deleted or set for start-up. Your own
registers are kept by the twin server in `tem_twin_data/feg_registers.json` in your home folder, so they survive a
restart of the twin and of the app.

After large lens changes, normalize the lenses before you recall a register ([why](#drift-hysteresis-and-distortion)).

A good way to practise one alignment step: **Perfect align**, then **Column stability: very poor**, and watch the
aligned column drift away; or **Almost perfect**, and find what is left.

Every vendor-like layout has the registers on its high-tension panel, under that maker's names:

| Layout | Panel | Previous / next | Recall |
|---|---|---|---|
| JEOL-like | High Voltage Control (Align File) | ◀ ▶ | **Load** |
| Hitachi-like | HV/Filament operation | ▼ ▲ | **Recall** |
| Zeiss-like | Gun | < > | **Restore** |
| Thermo-like | FEG Control (FEG Registers) | < > | **Set** |

![The FEG registers on the high-tension panel of the JEOL-, Hitachi-, Zeiss- and Thermo-like layouts, each showing 'Perfect align'](images/manual-feg-registers-vendor.png)

### Drift, hysteresis and distortion

What moves by itself in the twin, as on a real TEM. How much of each: **Column stability** above.

| Effect | What you see | Set by |
|---|---|---|
| Specimen drift | the picture creeps steadily (nm/s) | Column stability (`creep`) |
| Stage settling | after a stage move the picture keeps moving and slows down over about 30 s | Column stability (`settleV`) |
| Stage random walk | small random steps of the picture | Column stability (`walk`) |
| Thermal relaxation | after a magnification change the picture, the focus and the beam move for minutes, then settle | Column stability (`therm`: amount in nm, time constant in s) |
| Lens hysteresis | the objective focus (about 6 nm), the beam position (C2) and the magnification depend on which way you came; **Normalize** clears it | Column stability (`hyst`: a factor) |
| HT drift | the focus wanders slowly (chromatic, over tens of minutes) | Column stability (`htDrift`) |
| Gun drift | the gun tilt wanders, the screen current falls off; correct it with gun tilt | Column stability (`gunDrift`) |
| Image rotation and distortion | the picture turns from one magnification step to the next, with barrel and spiral distortion, as measured on the Talos | **Image rotation & distortion** |

- **Column** tab → **Drift & hysteresis** **On** / **Off** switches all drift and hysteresis off at once (the
  misalignment stays). Use it to test an algorithm without drift first.
- **Image rotation & distortion** **On** / **Off** does the same for the projector rotation and distortion.
- **Normalize after large lens changes.** Lens hysteresis is simulated: after free lens control, a large
  magnification or intensity excursion, the beam can sit a little off centre even after recalling **Perfect align**,
  as on a real column: the register sets the controls, not the remanence of the lenses. Press **Normalize** (Column
  tab → Lenses), then recall the register again: the beam is centred. In the vendor-like layouts Normalize is on the
  mode panel (JEOL-like **NTRL**, Hitachi-like **Lens reset**, Zeiss-like **Lens Normalise**, Thermo-like
  **Normalize All**); from a script it is `twin.normalize`. With **Drift & hysteresis Off** there is no hysteresis
  to clear.
- **Simulate drift** (top bar) gives the column one random kick: beam shift, C2 aperture, condenser stigmator, gun
  tilt, eucentric height, rotation centre and objective stigmator move a little. The controls stay where they are;
  the twin logs "Drift applied to the column". Correct it as you would on the microscope.
- **New misalignment** (top bar) draws a completely new, random, misaligned column (a new seed, shown in the status
  line) and starts the alignment procedure from the first step.

### Checking your alignment

- **Ground truth** tab → **Show**: every hidden misalignment the twin generated, its error now and the tolerance of
  that alignment step (green: within tolerance, red: not yet). An operator or an algorithm only sees the screen; this
  tab is for checking your work.

![Ground truth tab: each hidden error with its tolerance, green within tolerance, red still to do](images/manual-tem-tab-truth.png)

- **Guide cues** highlights the controls of the current step of the alignment procedure.
- **Ray diagram** with **Show the hidden misalignments** shows where the beam really goes.
- **Segmentation** (top bar) overlays the region classes on the live image: blue hole, green carbon film, red
  particle. The model is **Otsu** (no training), a **Pixel classifier** or **U-Net** (train them in the Workbench,
  category *Segmentation*), or **Ground truth**.
- From a script: `twin.metrics` (OpenScript) or the MCP tool `twin_ground_truth` give the same numbers as JSON.

### Specimens

**Specimen** tab. The default specimen is Au nanoparticles on holey carbon on a Cu grid. You can instead:

- **Load a crystal from CIF**: the twin then images it live (diffraction, HRTEM fringes, thickness and tilt). Choose
  how it is mounted: **Film**, **Particles**, **Defects**, **Polycrystal** or **Powder**, with zone axis, thickness,
  wedge, size, coverage, dislocations, stacking faults, bend contours, surface layer, grain size and texture, as the
  form offers, then **Load into the twin**.
- **Multiscale specimen (server)**: composite specimens the size of a whole grid (particles on holey or lacey carbon,
  wedges, bicrystals, amorphous and polycrystalline films). The live view shows a coarse model at once and the
  computed image when the controls are still (frame: grey coarse, amber computing, green computed).
- **Exit wave from abTEM (live)**: precomputed abTEM exit waves for the crystalline parts; focus, stigmators, beam
  tilt and the objective aperture still act live.
- **Atomistic simulation**: one HRTEM image of the CIF crystal with the twin's current optics (built-in multislice or
  abTEM). The result goes to **Acquired images**.

### Images and files

![The image viewer: a 4096 × 4096 BM-Ceta image with histogram, black / white / gamma and the metadata](images/manual-tem-image-viewer.png)

A click on an acquired image opens the viewer: **Fit**, **1:1**, **4:1**, pan and zoom, black / white / gamma,
histogram, **FFT**, the metadata, and **Save TIFF** (raw counts, metadata in the ImageDescription tag), **Save PNG**,
**Save NeXus** (NXem with every twin parameter). **Upload the acquired images to NOMAD** sends the session's images as
NeXus files to a NOMAD upload (needs a NOMAD API token). Images that the MCP tools take go to the app's **Data** panel.

### Free lens control

For challenge 2.4 the TEM twin can swap its camera to a Titan column with a hidden as-built geometry, where you set
every lens and deflector yourself. It has no button: a script (`twin.column`) or the MCP tool `free_lens_control`
switches it on and off. While it is on, every TEM page shows a banner with the values you set and the hidden column's
last image, and the twin's own controls are locked. See [recipe 9](9-free-lens-control.md).

## SEM twin

The SEM twin is `sem_twin`, a ZEISS GeminiSEM 500 (Gemini 2 column, Schottky FEG, beam booster), calibrated to a real
GeminiSEM and scripted through the SmartSEM Remote API. It starts ready to image: vacuum OK, EHT on, 5 kV.

### The SEM page

![The SEM twin page in its own layout: top bar, the Column tab on the left, the live image of the tin-ball stub and the acquired images on the right](images/manual-sem-page.png)

- **Top bar:** **Step size** Fine / Coarse, **Ray view**, **Guide cues**, **Simulate drift**, **New misalignment**,
  **Workbench**, the API state (port and number of clients) and, in a browser, **UI layout**.
- **Live image** on the right, with EHT, WD, magnification, detector, scan speed and the probe current on it. Mouse:
  wheel = magnification, Shift+wheel = focus (Ctrl: fine), Alt+wheel = stigmator (Alt+Shift: Y), double-click or
  S+click = move that point to the centre. **Acquire** takes one frame at the store resolution and scan speed.
- Under it the state line (EHT, probe current, aperture, WD, magnification, pixel size, probe size, dwell, stage,
  tilt, vacuum) and **Acquired images**.

### The SEM tabs

**Column.** Chamber vacuum **Pump** / **Vent**, **EHT on** / **off** (the run-up shows), **Gun valve**, beam
blanking, vacuum mode (high vacuum, NanoVP), the column's numbers (source, beam booster, Cs / Cc, convergence, depth of
field), then **EHT** (a value or presets 0.5 to 30 kV), **Aperture**, **Probe current** (a value, the slider, **High
current**) and the probe size with its four parts (source, diffraction, spherical, chromatic).

<img src="images/manual-sem-tab-column.png" width="520" alt="SEM Column tab">

**Align.** Focus (working distance), stigmator X / Y, stigmator centring X / Y, the wobbler (off, focus, stig X,
stig Y), aperture alignment X / Y (kept per aperture) with the focus wobbler (**Wobble**, **Fast**). Each says what
to look for in the image.

<img src="images/manual-sem-tab-align.png" width="520" alt="SEM Align tab">

**Stage.** X / Y pad, click to move (**max** distance, **Flip X / Y**, **Calibrate**), **Go to** X Y Z T R, **Stop**,
Z steps (the twin refuses to bring the specimen within 0.5 mm of the pole piece), tilt 0 / 30 / 45 / 52 / 70°.

<img src="images/manual-sem-tab-stage.png" width="520" alt="SEM Stage tab">

**Scan.** Magnification (÷2, ÷1.25, ×1.25, ×2 or a value) and scan rotation, scan speed, store resolution, freeze
(end of frame, now) and unfreeze, beam shift; detector (InLens, SE2, ESB), brightness, contrast and **Auto**.

<img src="images/manual-sem-tab-scan.png" width="520" alt="SEM Scan tab">

**Specimen.** The holder's eight 12.7 mm stubs in two rows (stage x/y in mm). Row y 65: calibration grid (45),
tin balls on carbon (65, full spheres), Au particles on carbon (85), silk paper (105, cylindrical fibres). Row y 45, fully 3-D specimens for tilt
series and 3-D reconstruction: SiO2 spheres with some Au cores (45), MgO cubes 1–8 µm (65), Al2O3 fracture surface
(85), pollen-like polystyrene spheres carrying small silica spheres (105). Every surface has a multiscale texture (fine roughness and a few larger bumps and pits). Tilt and rotation pivot about the centre of
the stub surface, so a point off the centre moves and changes working distance when you tilt; **Specimen variant** gives another arrangement of the same specimens. Every point of a
specimen is a function of its position, so a place looks the same whenever you come back.

<img src="images/manual-sem-tab-spec.png" width="520" alt="SEM Specimen tab">

**Ray diagram.** Rays through a schematic Gemini column (source, condenser, aperture, beam booster, scan coils,
objective), with animations (focus wobble, scan, probe-current sweep) and the signal electrons.

<img src="images/manual-sem-tab-rays.png" width="520" alt="SEM Ray diagram tab">

**Ground truth** and **Scripting**: the hidden misalignments (defocus, astigmatism, aperture offset, stigmator
centring, drift since the last stage move, ...), and every control as a SmartSEM Remote API call with the **API call
log** of each click, ready to copy into a script.

<img src="images/manual-sem-tab-truth.png" width="520" alt="SEM Ground truth tab">

The auto functions (auto focus + stigmation, focus only, coarse search, calibrate, auto brightness / contrast, align
aperture, abort) are in the vendor-like layouts' **Auto functions** panel, in the Workbench, and in the MCP tools
`auto_function` and `align`. The SEM Workbench's **Alignments** view has a page per alignment step with **Check** and
**Align** ([recipe 5](5-workbench.md)).

### SEM: misalignment and drift

- **New misalignment** draws a new hidden astigmatism, aperture and stigmator misalignment (it asks first).
- **Simulate drift** switches the SEM's drift on and off: thermal drift of the specimen and settling after stage
  moves. It is on when the twin starts.
- **Ground truth** shows what is off (above); the MCP tool `ground_truth` and the EM API call `TwinTruth()` give it to scripts.
- The SEM has no column stability selector: its misalignment is one level, drawn from the seed.

## Vendor-like layouts and floating panels

Both pages can look like a JEOL, Hitachi, Zeiss, Thermo Fisher (and on the SEM Tescan) operator interface, or a
random mix, with docked or floating panels. Every control is on a panel there, under that maker's name. The twin-only
settings of the top bar are under **Tools → Twin settings (misalignment, drift, guide cues)**, a window that holds
the same controls (Column stability included):

![TEM twin, Zeiss-like layout, with Tools → Twin settings open: step size, ray view, guide cues, simulate drift, new misalignment, column stability, segmentation, Python workbench](images/twin-tem-settings-window.png)

The page's own tabs (for example the Column tab with **Drift & hysteresis**) are under **Window → Expert tabs (twin
page)**. The layouts, the menus and where each control is: [recipe 10](10-ui-layouts.md) and its
[control table](10-ui-layouts-controls.md).

## Scripting the twin-only settings

Everything above can be set from a script, so a test or a benchmark starts from a known column. On the TEM through
OpenScript's configuration call. Unlike the page's menu, `"level"` alone also sets the hidden misalignment to that
level's share of the seed's full misalignment, measured from where the controls are now (so `perfect` aligns the
column to the controls); add `"mis": {"keep": true}` to change only the drift, as the menu does. The levels'
names are `perfect`, `slight`, `realistic`, `poor`, `severe`.

```python
cfg = microscope.service.openscript.server.configuration
cfg.get_value('twin.state={"level": "realistic", "mis": {"keep": true}}')   # Column stability: drift only
cfg.get_value('twin.state={"level": "poor"}')                 # misalignment AND drift of the level together
cfg.get_value('twin.state={"mis": {"creep": 0, "therm": {"amp": 20, "tau": 300}}}')   # single numbers ("custom")
cfg.get_value('twin.state={"drift": false}')                  # Drift & hysteresis off
cfg.get_value('twin.state={"projector": false}')              # Image rotation & distortion off
cfg.get_value("twin.state")                                   # the settings and the misalignment now, as JSON
cfg.get_value("twin.randomize=42")                            # New misalignment, reproducible
cfg.get_value("twin.metrics")                                 # ground truth, as JSON
cfg.get_value("twin.normalize")                               # Normalize the lenses
```

On the SEM through the EM API client: `sem.TwinRandomize(seed)`, `sem.TwinSet("drift", False)` and `sem.TwinTruth()`.
Every API with its parameters: [TEM API](reference/tem-api.md), [SEM API](reference/sem-api.md).

## Python Workbench and its /twin page

Each twin's Workbench (**Python Workbench** on its card) lists every microscope function as a short Python script
that you can run, read, edit and copy; you can write your own functions and expose them to the assistant as MCP tools.
Its **Alignments** view has one page per alignment step. All of it: [recipe 5](5-workbench.md).

Each Workbench also serves the twin page at **`/twin`**: `http://127.0.0.1:8780/twin` (TEM) and
`http://127.0.0.1:8320/twin` (SEM). It forwards to a view of the running twin, so it is one more view of the same
microscope, for a browser on this computer. It takes the same options as the page (`?skin=zeiss&float=1&seed=3`, see
[recipe 10](10-ui-layouts.md#more-options-in-a-browser)).

## MCP tools

The assistant, and any MCP client such as Claude Code or Codex, drives the twins through their MCP servers:

- `tem_twin` (18 tools): `microscope_status`, `list_magnifications`, `acquire_image`, `measure_beam`,
  `set_magnification`, `set_optics`, `move_stage`, `set_deflector`, `set_stigmator`, `aperture`, `beam_control`,
  `specimen_holder`, `run_auto_function`, `twin_ground_truth`, `twin_randomize`, `free_lens_control`,
  `list_workbench_functions`, `run_workbench_function`; 19 optional asyncroscopy tools (`OpenScriptMicroscope_*`, off by default).
- `sem_twin` (15 tools): `microscope_status`, `smartsem_get`, `list_parameters`, `acquire_image`, `set_beam`,
  `set_imaging`, `move_stage`, `auto_function`, `align`, `smartsem_set`, `smartsem_execute`, `ground_truth`,
  `column_physics`, `new_misalignment`, `go_to_stub`.

Every picture a tool returns lands in the app's **Data** panel. Every tool with its arguments:
[MCP tools reference](reference/mcp-tools.md). Connecting another client and changing the tools: [recipe 2](2-mcp.md).

## Good to know

- **Saved across restarts:** your FEG registers, your Workbench functions and MCP tool edits, the layout chosen on
  the cards. **Not saved:** the microscope's state (stage, lenses, misalignment). Each start begins from the twin's
  start-up state with the same seed, so the same column.
- If a TEM control does nothing, check whether free lens control is on (a banner at the top of the page): it locks the
  twin until `{"stop": true}`.
- If a TEM page says it is offline, the twin is stopped or restarting: **Start twin** on its card.
- The twins are simulations. A workflow that works on a twin has not been shown to work on a microscope; the APIs are
  the real ones, so the same script runs on the microscope with another host and port.
