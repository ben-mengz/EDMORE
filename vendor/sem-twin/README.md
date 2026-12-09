# GeminiSEM Twin

> **In the Microscopy Hackathon app this is the digital twin only.** The parts below about the real microscope (the
> "Real microscope" switch, SmartSEM over COM, the NI card, the Python Workbench, the twin's own MCP server) are not
> carried here; see [PROVENANCE.md](PROVENANCE.md). The app starts the twin for you: see docs/digital-twin.md.

A digital twin of a **ZEISS GeminiSEM 500** (Gemini 2 column, Schottky FEG, beam booster, 0.02–30 kV) for
practising and automating SEM work: focus, stigmation, aperture alignment, detectors, stage mosaics, image
acquisition. It is the SEM counterpart of the Talos *TEM Alignment Twin*: there, scripts use Thermo Fisher's
AutoScript and only host / port change; here, scripts use ZEISS's **SmartSEM Remote API** and only the
`Dispatch` line changes.

```python
# on the GeminiSEM PC                                # with the twin
import win32com.client                               from sem_twin.client import Dispatch
sem = win32com.client.Dispatch("CZ.EMApiCtrl.1")     sem = Dispatch("CZ.EMApiCtrl.1")
sem.InitialiseRemoting()                             sem.InitialiseRemoting()
sem.Get("AP_MAG", 0)[1]                              sem.Get("AP_MAG", 0)[1]          # same script from here on
```

## The ZEISS API (what AutoScript is for the Talos)

ZEISS has no AutoScript-like Python package. The GeminiSEM is scripted through the **SmartSEM Remote API**, a
Windows COM / ActiveX control:

| | Thermo Fisher Talos | ZEISS GeminiSEM |
|---|---|---|
| API | AutoScript TEM (`autoscript_tem_microscope_client`) | SmartSEM Remote API, COM ProgID `CZ.EMApiCtrl.1` (`CZEMApi.ocx`) |
| Transport | TCP (ORC protocol), port 7521 | COM on the SmartSEM PC (Remote API client for other PCs) |
| From Python | `TemMicroscopeClient().connect(host, port)` | `win32com.client.Dispatch("CZ.EMApiCtrl.1")` (pywin32) |
| Style | object tree: `microscope.optics.magnification` | flat names: `Get("AP_MAG")`, `Set("AP_WD", v)`, `Execute("CMD_…")` |
| Licence / docs | AutoScript licence, wheels | SmartSEM Remote API licence from ZEISS; manual and parameter list come with it; check with the *SmartSEM API Test* application |

Calls (return values as win32com gives them):

| Call | Returns | Notes |
|---|---|---|
| `InitialiseRemoting()` | `0` | connect |
| `Get(name, 0)` | `(code, value)` | `AP_*` analogue parameters (SI units: m, V, A), `DP_*` states as text |
| `Set(name, value)` | `(code, value)` | value as `str` or `VARIANT(pythoncom.VT_R4, v)` |
| `Execute(cmd)` | `code` | `CMD_BEAM_ON`, `CMD_AUTO_FOCUS_FINE`, `CMD_SCANRATE5`, `CMD_FREEZE_ALL` … |
| `Grab(x, y, w, h, reduction, file)` | `code` | saves the image |
| `GetStagePosition()` | `(code, x, y, z, t, r, m)` | metres, degrees |
| `MoveStage(x, y, z, t, r, m)` | `code` | poll `Get("DP_STAGE_IS")` until `"Idle"` |
| `GetLimits(name)` | `(code, low, high)` | |
| `ClosingControl()` | `0` | disconnect |

The call signatures and every name marked *verified* in [sem_twin/catalog.py](sem_twin/catalog.py) come from
open-source code that drives real ZEISS SEMs with this API
([SBEMimage](https://github.com/SBEMimage/SBEMimage), `src/sem/SEM_SmartSEM.py`). The other names follow the
SmartSEM naming scheme but are **not confirmed**. The same applies to the non-zero error-code numbers. Check them
against the parameter list of your SmartSEM version and correct `catalog.py`.

## Run

Windows, first time: double-click `Windows\setup.bat` (creates `.venv` here, installs `requirements.txt`, runs the
tests). By hand:

```
python -m pip install -r requirements.txt
python -m sem_twin      # EM API 127.0.0.1:8300 · twin page http://127.0.0.1:8310 · workbench http://127.0.0.1:8320
```

| Port | What | Setting in `twin_settings.yaml` |
|---|---|---|
| 8300 | EM API (drop-in client, COM shim, workbench, MCP) | `server: api_port` |
| 8310 | twin page | `server: page_port` |
| 8320 | Python workbench | `server: workbench_port` |
| 8001 | MCP over HTTP (optional; stdio needs no port) | `--http-port` |

Windows: double-click `Windows\start_sem_twin.bat`. It uses `.venv` in this folder if it exists (made by
`setup.bat`), then the Talos twin's `.venv` next to it, and otherwise the `python` on your PATH. Settings are in `twin_settings.yaml` (ports, seed, start with EHT on, drift, time
scale). The instrument is defined in `instruments/geminisem_500.yaml` (EHT range, apertures, probe-current range,
Cs / Cc, resolution spec, magnification, store resolutions, scan-rate dwell times, detectors, stage limits). Copy
that file to model another ZEISS FE-SEM.

### Three ways to connect

1. **Drop-in client** (any OS): `from sem_twin.client import Dispatch`, as above.
2. **Same script on both machines**: `from sem_twin.client import connect; sem = connect()`. On the GeminiSEM PC
   this returns the real control; on any other PC it returns the twin (`SEM_TWIN=1` forces the twin).
3. **Real COM object** (Windows, no admin rights): `python -m sem_twin.com_server --register`, then
   `win32com.client.Dispatch("CZ.EMApiCtrl.Twin")`. On a PC **without** SmartSEM, `--register --as-real` also
   answers to `CZ.EMApiCtrl.1`, so third-party software that hard-codes the ProgID (e.g. SBEMimage) runs against
   the twin unchanged. If the real control is registered, this option refuses to replace it.
   `--unregister` removes everything (HKCU only).

## What the twin models

- **Column** (`column_model` in `twin_settings.yaml`):
  - **`emtwin`** (default): the probe comes from ray tracing the GeminiSEM 500 column (`instruments/geminisem_500_column.yaml`:
    Schottky source, condenser, aperture strip, beam booster, Gemini objective) with emtwin (EDMORE's
    `vendor/emtwin`). emtwin gives, for every EHT, condenser excitation, aperture and WD:
    - the convergence angle;
    - the source demagnification;
    - the probe's Cs and Cc.

    The probe itself is computed by wave optics (aperture, defocus, Cs, chromatic spread, Gaussian source image); its
    d50 is `AP_PROBE_SIZE`. The model is scaled to the SmartSEM calibration of the real instrument: 7.46 mrad with the
    20 µm aperture at 20 kV and WD 5 mm, the measured probe current against EHT, and the profile's Cs and Cc. Setting
    `AP_IPROBE` makes the twin find the condenser excitation that gives this current with the chosen aperture and
    high-current mode. `AP_TWIN_CONDENSER` (twin only) sets the condenser directly. Calibration: the measured
    angle (7.46 mrad, 20 µm aperture, 20 kV) sets emtwin's angle scale, and the data-sheet 0.6 nm at 15 kV sets its
    source-image scale. Currents are on SmartSEM's `AP_IPROBE` scale, which the detector noise is calibrated to.
    The beam booster retards the beam in the gap below the pole piece, so Cs and Cc fall at low kV. Typical best
    probes: 0.47 nm at 30 kV, 0.57 nm at 15 kV, 0.8 nm at 5 kV, 1.2 nm at 2 kV, 1.4 nm at 1 kV (data sheet 1.1 nm).
    See `sem_twin/emtwin_column.py`.
  - **`first-order`**: source image, diffraction, Cs and Cc blur added in quadrature, calibrated to 0.6 nm at
    15 kV and 1.1 nm at 1 kV (`sem_twin/column.py`).

  With both models, the aperture limits the probe current (7–120 µm), *high current* is modelled, and the beam
  booster acts below 20 kV.
- **Hidden misalignments**:
  - Astigmatism, which depends a little on EHT and aperture. An astigmatic probe has two line foci, so
    through-focus images stretch in perpendicular directions.
  - Aperture centring, per aperture hole. A misaligned aperture moves the image with focus, which the focus
    wobbler shows.
  - Stigmator centring (`AP_STIG_ALIGN_X/Y`, a name not confirmed on SmartSEM). The image moves when the
    stigmator changes, which the stigmator wobbler shows.
- **Specimens** on an eight-stub holder in two rows (12.7 mm stubs), each a deterministic function of position, so you
  can revisit any spot at any magnification. Coordinates are stage x/y in mm:
  - 45/65: Si calibration grid (10 µm squares, 500 nm Au dots, 100 µm crosses)
  - 65/65: tin balls on carbon, 7 nm–8 µm
  - 85/65: Au nanoparticles on carbon
  - 105/65: handmade silk paper (`paper.py`)
  - 45/45: SiO2 spheres, 120–300 nm, in hexagonal domains with a partial second layer; 15 % have an Au core
  - 65/45: MgO cubes 1–8 µm, lognormal sizes, corner-truncated, some Cu2O
  - 85/45: fracture surface of polycrystalline Al2O3 (Voronoi grains 1–4 µm, intergranular facets, cleaved and
    pulled-out grains, buried ZrO2 inclusions and ZrO2 grains on the facets)
  - 105/45: "pollen": polystyrene spheres 0.5–0.9 µm covered with SiO2 bumps and 4 nm AuPd
- **Fully 3-D specimens and stage tilt** (`scene3d.py`). The four second-row stubs are 3-D scenes, and any stub is
  rendered through the same path when the stage is tilted or rotated. The beam is cast through the scene (spheres
  and polyhedra are rasterised with a z-buffer, the fracture is walked cell by cell), so tilted views show sides,
  occlusion and the larger depth range. The tilt and rotation axes pivot about the centre of the stub surface, so
  a point off the centre moves sideways and changes working distance when the stage tilts. Every surface carries
  a fine texture, which blurs with defocus like the rest of the image (per-pixel defocus from the local depth).
  Signals: SE1 by the secant law, BSE by Reuter's η(Z) and Arnal's tilt law, weighted over an information depth of
  0.15 × the Kanaya–Okayama range per layer (coating, body, buried core or inclusion). Low kV is therefore surface
  sensitive and high kV sees buried material (Boughorbel et al., Microsc. Microanal. 18 S2, 2012), while the
  probe is larger at low kV. ET shadowing from the detector direction, and the four-segment aBSD (azimuths 45, 135,
  225, 315°, 62° elevation) with directional contrast and shadowing for shape-from-shading.
- **Detectors** (also `aBSD`: the annular 4-segment backscatter detector, segment by `DP_ABSD_SEGMENT`, with hidden
  segment gains):
  - InLens: SE1, edge and tilt contrast.
  - SE2: Everhart–Thornley, shadowing, SE2 haze over the Kanaya–Okayama range.
  - ESB: Z contrast, low signal.
  - AsB.
  - STEM.
- **Image formation**: shot noise from probe current × dwell × collection efficiency; brightness and contrast;
  stage tilt (foreshortening and the focus gradient across the field); scan rotation; beam shift; thermal drift
  and settling after stage moves.
- **Timing**: EHT run-up, pump-down, stage speed, frame time from store resolution × dwell, and *freeze at end of
  frame*. `time_scale` speeds all of these up.
- **Auto functions**: `CMD_AUTO_FOCUS_FINE`, `CMD_AUTO_STIG` and `CMD_FOCUS_STIG` measure scans of the twin, as
  on the microscope. They report `DP_AUTO_FN_STATUS = "Busy"` while running. They fail on a field without
  structure, and they cannot see astigmatism at low magnification.
- **Ground truth** (twin only): `sem.TwinTruth()` returns the true WD and defocus, the hidden and residual
  astigmatism, the aperture misalignment, the probe size and the electrons per pixel.
  `sem.TwinRandomize(seed)` sets a new misalignment.
- **Lens calculation** (twin only, emtwin column). Parameters (`Get`/`Set`):
  - `AP_TWIN_CONDENSER`: condenser excitation, 0.3–30; 1.0 = 20 mT at 30 kV, scaled with the beam momentum.
  - Read-only: `AP_TWIN_ALPHA` (convergence semi-angle, rad), `AP_TWIN_CS` and `AP_TWIN_CC` (m),
    `AP_TWIN_SOURCE_IMAGE` (m) and `DP_TWIN_COLUMN_MODEL`.

  `sem.TwinColumn()` returns the probe of the present state (condenser, angle, source image, current and its
  range, Cs, Cc, d50, d59). `sem.TwinColumn({"kv": 5, "aperture": 1, "current_A": 1e-10, "defocus_nm": 50})` gives
  the same for other settings without changing the twin. The keys are `kv`, `aperture`, `high_current`,
  `condenser` or `current_A`, `wd_mm`, `defocus_nm` and `astig_nm`. The first call at a new EHT traces the
  condenser range, which takes about 4 s.

## Twin page

`http://127.0.0.1:8310` is laid out like the Talos twin. It has function tabs:

- **Column**: vacuum, EHT, blanking, the column numbers.
- **Beam**: EHT, aperture, probe current, the probe-size contributions.
- **Aperture**: aperture alignment pad and focus wobbler.
- **Focus & stigmation**: focus, stigmator and stigmator-centring pads; wobblers for focus, stig X and stig Y.
- **Detectors**: signal A, brightness and contrast, auto brightness/contrast.
- **Scan**: magnification, scan speed, store resolution, freeze, beam shift, scan rotation.
- **Stage**: X/Y pad, go to, Z, tilt.
- **Specimen**: the eight stubs and the specimen variant.
- **Ray diagram**: see below.
- **Auto functions**: the SmartSEM auto commands.
- **Ground truth**: the hidden misalignments.
- **Scripting**: the same actions as Python code, and the full API call log.

Below the tabs:

- The **live image** with a HUD and scale bar.
- **Acquire**, which freezes at the end of the frame and Grabs into `images/`. Acquired frames appear in a gallery.
- A **live ray diagram** dock.
- An **imaging procedure** checklist that ticks off the steps from the twin's state and marks the tab to go to.
- The API call log.

Mouse controls on the image:

| Action | Effect |
|---|---|
| Wheel | magnification |
| Shift+wheel | focus |
| Alt+wheel | stigmator |
| Double-click | centre the point under the cursor |

### Ray diagram

The ray diagram shows first-order rays through a schematic Gemini column, in x–z and y–z views:

- Schottky source, extractor, anode with the beam booster.
- Condenser, with the crossover position set by the probe current: the fraction of the beam that passes the
  aperture.
- Aperture, drawn off-centre by the hidden misalignment, with stopped rays marked.
- EsB and InLens detectors.
- Double-deflection scan coils.
- Magnetic and electrostatic objective.
- The specimen at the true WD, with the focus plane.

Astigmatism puts the focus at different heights in the two views (the line foci). An inset shows the probe
cone, the depth of field and the defocus at the specimen. Signal electrons are drawn to the active detector.

The diagram can animate:

- a focus wobble;
- the scan;
- a probe-current sweep.

You can also switch the misalignments off to see the ideal column.

## Python workbench

`http://127.0.0.1:8320` (started with the twin; on its own: `python -m sem_twin.workbench`) is the Talos workbench
ported to the SmartSEM API:

- **Functions view**: every microscope function is a Python script in `sem_twin/workbench/plugins/`. You can edit
  and save a script in the browser, and it reloads at once. **New function** creates a plugin from a template in
  `plugins/`.
- **Categories**: Column, Beam, Imaging, Detectors, Scan, Stage, Auto functions, Alignments, Acquisition, Analysis,
  Sample. Among the functions:
  - through-focus series and stigmator map;
  - detector comparison;
  - stage mosaic and tilt series;
  - power spectrum, SNR from two frames, particle sizes, drift;
  - auto-focus benchmark against the ground truth.
- **Alignments view**: one tab per step. Each tab shows the manual procedure, nudge pads, a live image and the
  Python code. Check measures only; Align corrects. **Run all steps** runs every step in order, and **Saved
  alignments** stores and loads alignments in `~/sem_twin_data/alignments`; one can be marked to load at start.

The steps are in [sem_twin/autoalign.py](sem_twin/autoalign.py) and use only API calls plus image analysis, so they
run on the GeminiSEM too:

| Step | How it is measured | How it is corrected |
|---|---|---|
| focus | sharpness at WD ± 2 depths of field | CMD_AUTO_FOCUS_FINE |
| **aperture** | image shift over a focus wobble (phase correlation) | AP_APERTURE_ALIGN_X/Y from a measured 2 × 2 response matrix |
| **stigmator centring** | image shift over a stigmator wobble | AP_STIG_ALIGN_X/Y |
| astigmatism | sharpness gain from ±1 % stigmator | CMD_AUTO_STIG, then focus |
| brightness / contrast | grey-level histogram | AP_CONTRAST, AP_BRIGHTNESS |

Add your own steps in [sem_twin/user_alignments.py](sem_twin/user_alignments.py). On the microscope PC, run
`python -m sem_twin.workbench --microscope` to use `CZ.EMApiCtrl.1`.

## MCP server

The MCP server gives an LLM the microscope as tools.

**Reading:**

- `microscope_status`
- `acquire_image`: returns the picture, with an optional FFT.
- `smartsem_get`
- `list_parameters`

**Changing:**

- `set_beam`
- `set_imaging`
- `move_stage`
- `auto_function`
- `align`: the image-based steps, or `check_only`.
- `smartsem_set` / `smartsem_execute`: only names from the catalogue. Vent and EHT off need `confirm`.

**Twin only:**

- `ground_truth`
- `column_physics`
- `new_misalignment`
- `go_to_stub`

How to run it:

```
python -m sem_twin.mcp_server                    # stdio; starts the twin if it is not running
python -m sem_twin.mcp_server --transport http   # http://127.0.0.1:8001/mcp  (Windows\start_sem_mcp.bat)
python -m sem_twin.mcp_server --read-only        # look, do not touch
python -m sem_twin.mcp_server --microscope       # on the GeminiSEM PC: CZ.EMApiCtrl.1
```

Claude Desktop / Claude Code (`mcpServers` entry):

```json
"geminisem-twin": {
  "command": "<folder>\\.venv\\Scripts\\python.exe",
  "args": ["-m", "sem_twin.mcp_server"],
  "cwd": "<folder>"
}
```

Replace `<folder>` with the full path of this folder (backslashes doubled).

## Examples

| File | |
|---|---|
| `examples/01_connect.py` | Get / Set / limits / error codes |
| `examples/02_autofocus_and_acquire.py` | defocus + astigmatism → auto focus, auto stig → acquire the way SBEMimage does (freeze at end of frame, poll `DP_FROZEN`, `Grab`), checked against the ground truth |
| `examples/03_tile_mosaic.py` | 3 × 3 stage mosaic with overlap, stitched by stage position |
| `examples/04_same_script_twin_or_microscope.py` | one script for both machines |

There are two test files:

- `python tests/test_api.py` covers:
  - call shapes and error codes;
  - the EHT cycle;
  - stage limits and pole-piece protection;
  - freeze + Grab;
  - auto focus / stig convergence;
  - the COM shim through real IDispatch with `VARIANT` arguments.
- `python tests/test_tools.py` covers:
  - the optics status and the stigmator-centring physics;
  - convergence of the aperture and stigmator-centring alignments;
  - the workbench: plugins load and functions run;
  - the workbench HTTP API;
  - the MCP tools, including read-only mode and the vent guard.

## Before using a script on the microscope

The twin limits the stage and protects the pole piece, but the real GeminiSEM is the reference. First run each
script with the stage away from the pole piece and at low current. Then check the parameter names your SmartSEM
version accepts.
