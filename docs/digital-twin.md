# Digital twins

[Documentation home](../README.md) · [Architecture](architecture.md) · Next: [Ports, MCP servers and the MCP tools](twins-ports-and-tools.md)

The app has two digital twins: a simulated Thermo Fisher Titan 300 (TEM, this page's first part; a Talos F200X, chosen on the TEM card of Overview) and a simulated
ZEISS GeminiSEM 500 ([SEM digital twin](#sem-digital-twin), below). Both are simulations only.

The TEM Digital Twin is a simulated Thermo Fisher Titan 300 (3217) by default, or a Talos F200X, chosen on the TEM card of
**Overview**. The Titan profile (PR #14 of `tem-alignment-twin`) has its own 300 kV optics and borrows the Talos calibration below. It speaks the real AutoScript protocol, so a script written
for the twin runs on the microscope with a different host and port. It is `tem-alignment-twin` (tem_twin3), by Manish
Kumar and Zhao Meng, in the version calibrated to a real Talos F200X, carried in `vendor/talos-twin`
([provenance](../vendor/talos-twin/PROVENANCE.md)). This page covers how the app uses it.

## Contributors

| Twin | Contributors |
|---|---|
| SEM (GeminiSEM 500) | Manish Kumar, Meng Zhao, Christoph T. Koch |
| TEM, Titan 300 profile | Hüseyin Çelik, Tolga Wagner, Manish Kumar, Meng Zhao, Christoph T. Koch |
| TEM, Talos F200X profile | Manish Kumar, Meng Zhao, Jaqueline Leddin, Walid Hetaba, Christoph T. Koch |

The app shows the same names on each twin card of **Overview**; the TEM card follows the microscope chosen under
**Twins & ports**.

## Calibrated to a real Talos F200X

The numbers in `vendor/talos-twin/instruments/talos_f200x_calibration.yaml` come from runs on a real Talos F200X, and
the twin answers AutoScript the way that microscope does:

- **Two condenser lenses.** `optics.beam_diameter` is refused, as on the Talos ("only available on systems with three
  condenser lenses"). The beam size follows `optics.intensity` (C2), with the crossover near 0.4786 at spot 3.
- **Field of view, image rotation and image-shift response** per magnification step, stage backlash and Z walk, screen
  current per spot size, and the objective stigmator response, as measured.
- **Camera frames are at least 512 px**, and the stage reports `b = None` (single-tilt holder).
- **Column stability and misalignment levels:** the **Column stability** selector at the top of the twin page sets
  only how much the column drifts (specimen and stage drift, thermal relaxation, lens hysteresis, HT and gun drift),
  from `perfect` (no drift) through `slight`, `realistic`, `poor` to `severe`; the column's hidden misalignment and the
  controls stay as they are. `twin.state={"level": ...}` sets the misalignment and the drift of a level together
  (add `"mis": {"keep": true}` for drift only). The twin starts aligned, as the calibration measured it.
- **Built-in FEG registers:** every FEG panel offers **Perfect align** (gun tilt, gun shift, C2 aperture, C2
  stigmator and beam shift put on this column's misalignment) and **Almost perfect** (each a little off). Recall one
  after a new misalignment or a column stability change to practise from an aligned gun and condenser.
- Calls that need a Thermo Fisher development licence on the real microscope are open in the twin.

The twin's MCP tools handle the two-condenser column: `set_optics` sets the C2 intensity directly, and `measure_beam`
reports the beam size it gives.

## What it simulates

- Hidden, random column misalignments: gun, beam, apertures, condenser and objective astigmatism, eucentric height,
  rotation centre, plus lens hysteresis and drift
- TEM imaging and diffraction, STEM (HAADF, BF, DF, Panther segments, DPC) and Super-X EDS. STEM and EDS use the
  Talos F200X values and are not calibrated against a real microscope ([cookbook 1](cookbook/1-digital-twins.md#tem-stem-and-eds))
- A BM-Ceta camera model with noise, dose and detector response
- Specimens from built-in samples, CIF files, and precomputed exit waves

## Open it

Control panel → **Overview** → TEM card → **Open twin**, or the app menu or menu bar icon → **TEM digital twin**
(`Cmd+Shift+T`).

The twin starts cold, as the real instrument would be: insert the specimen holder, wait for the column vacuum, open the
column valves, and switch the beam on.

## How the app hosts it

The app starts the twin with its Python engine (`python -m tem_twin3 --engine python`): the microscope is computed in
the Python process, and every twin page (the app window, a browser at `http://127.0.0.1:8770/`, the Workbench's
`/twin`) is a view of it, as with the SEM twin.

| Action | What happens |
|---|---|
| Close the window | Nothing is lost: the microscope keeps running in the twin's process |
| Open it again | A new view of the same microscope |
| **Stop twin** | The server, its MCP server and its views end, and the microscope state is lost |
| Quit the app | Same as stop |

How to use every part of the page: [cookbook 11, user manual of the digital twins](cookbook/11-twin-manual.md).

The controller is [`desktop/twin.mjs`](../desktop/twin.mjs), with behaviour pinned by
[`desktop/tests/twin.test.mjs`](../desktop/tests/twin.test.mjs).

## Using it

- **The assistant** uses the twin's built-in MCP server `tem_twin` (port 8000). Its tools are the functions in
  `vendor/talos-twin/tem_twin3/mcp_server.py`, which you can change in the Workbench's [MCP tools tab](twins-ports-and-tools.md#edit-the-mcp-tools).
- **Another harness** connects to the same MCP server; see [Use the twins from another harness](twins-ports-and-tools.md#use-the-twins-from-another-harness).
- **Python** connects to the AutoScript port directly (7524 by default; change it under **Twins & ports**):

```python
from autoscript_tem_microscope_client import TemMicroscopeClient

microscope = TemMicroscopeClient()
microscope.connect("127.0.0.1", 7524)   # the twin; a real Talos uses its own host and port 7521
print(microscope.service.system.name)
```

Twin-only calls reveal the hidden state, which is useful for benchmarks:

```python
config = microscope.service.autoscript.server.configuration
config.get_value("twin.randomize=42")   # a new, reproducible misaligned column
config.get_value("twin.metrics")        # the true errors, as JSON
```

**Free lens control** (twin only): AutoScript has no call for single lens currents, so the twin offers them through
the same configuration call. `twin.column` switches to a Titan column whose as-built geometry is hidden (challenge 2.4,
[challenges/column-reverse-engineering](../challenges/column-reverse-engineering/README.md)). You set every lens and
deflector, and `acquire_camera_image` returns that column's BM-Ceta image, computed with emtwin (`vendor/emtwin`):

```python
config.get_value('twin.column={"start": {"level": "L1", "seed": 3}}')
config.get_value('twin.column={"lens": {"projector_lens_1": 1.02}, "deflector": {"image_deflector_upper": [2, 0]}}')
image = microscope.acquisition.acquire_camera_image(CameraType.BM_CETA, 512, 0.05)
config.get_value('twin.column={"stop": true}')   # back to the normal twin
```

The full simulation (`twin.fullsim`) and free lens control both use EDMORE's own copy of emtwin. Its only extra
packages, numba and abTEM, are part of the app's Python (abTEM needs macOS 14 or later on Apple Silicon).

Measured on an Apple Silicon laptop, one step of changing a stigmator and acquiring an image takes about 0.13 s at
512 px and 0.19 s at 1024 px. The simulated exposure time does not add real waiting.

## Python Workbench

**Python Workbench** on the TEM card opens the twin's Workbench (port 8780): every twin function as a Python script you
can edit and run. The Workbench runs any Python without a login, so its port stays on `127.0.0.1`.

## Limits in this app

- **The twin page keeps its own look.** It is a dense instrument panel in English, and it is not themed with the rest
  of the app.
- **The simulation is not saved** between runs of the app.
- **Twin results are not hardware results.** A workflow that succeeds on the twin has not been shown to work on a
  microscope.

## SEM digital twin

A simulated **ZEISS GeminiSEM 500** (Gemini 2 column, Schottky FEG, beam booster), scripted through the SmartSEM
Remote API the way the real one is. It is `sem_twin`, carried in `vendor/sem-twin`
([provenance](../vendor/sem-twin/PROVENANCE.md)). Its own README is
[vendor/sem-twin/README.md](../vendor/sem-twin/README.md).

**Twin only.** The app carries no code that reaches a real SEM: no SmartSEM (COM), no NI card, no switch to the real
microscope on the twin page. The MCP server's and Workbench's real-microscope options are refused.

### Open it

Control panel → **Overview** → SEM card → **Open twin**, or the app menu or menu bar icon → **SEM digital twin**
(`Cmd+Shift+S`). The same page is at `http://127.0.0.1:8310/` in a browser.

Unlike the TEM twin, the simulation lives in the Python process and the page is only a view: closing the window loses
nothing, and opening it again shows the same microscope. **Stop twin**, or quitting the app, ends the simulation.

### Using it

- **The assistant** uses the built-in MCP server `sem_twin` (port 8001), with tools such as `microscope_status`,
  `acquire_image`, `set_beam`, `set_imaging`, `move_stage`, `auto_function` and `align`. They are the functions in
  `vendor/sem-twin/sem_twin/mcp_server.py`, which you can change in the Workbench's [MCP tools tab](twins-ports-and-tools.md#edit-the-mcp-tools).
- **Another harness** connects to the same MCP server.
- **Python Workbench** on the SEM card (port 8320) runs every twin function as an editable script.
- **Python** connects to the EM API port directly (8300 by default):

```python
from sem_twin.client import Dispatch        # on a GeminiSEM PC: win32com.client.Dispatch
sem = Dispatch("CZ.EMApiCtrl.1", port=8300)
sem.InitialiseRemoting()
print(sem.Get("AP_MAG", 0)[1])
```
