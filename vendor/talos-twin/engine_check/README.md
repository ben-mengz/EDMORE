# Checking the Python engine against the twin page

`tem_twin3/engine` is the TEM twin's physics in Python, ported from `tem_twin3/web/tem-alignment-twin.html`. These
files check that the two agree.

| File | What it is |
|---|---|
| `scenarios.json` | Steps to run: set controls, apply an instrument profile and its calibration, misalignment levels, advance time, sample the specimen |
| `instruments.json` | The Titan (3217) and Talos F200X profiles and calibration patches, as the twin server sends them to the page |
| `make_golden.js` | Runs the page in headless Chromium through the scenarios and writes what its physics returns to `golden.json` |
| `golden.json` | The page's results (the reference) |
| `golden_check.py` | Runs the same steps on the Python engine and compares every value |
| `make_waves.py`, `waves.json` | Small synthetic abTEM-format exit waves (a tilt list and a tilt grid), a multiscale specimen map and a computed image, fed to the page and to the engine |
| `link_check.py` | The engine behind the server's interfaces: link methods, state pushes to subscribers, exit waves from the library, a multiscale example specimen |
| `inventory.py`, `INVENTORY.md` | Every page function: ported and checked, not ported yet, or display code |
| `autoscript_session.py` | One AutoScript client session, to compare a page-backed server with an engine-backed one |
| `view_check.js` | Two twin pages as views of one engine: TWIN_UI changes, engine-side changes, frames, holder, FEG registers, Column stability |
| `freelens_check.js` | Free lens control (`column_mode.py`) on the pages of every UI layout: banner, lock, hidden column images in the live view, nothing hidden sent, back to normal after stop |
| `live_view_check.py` | Multiscale live view: a newer request cancels the image being computed, drift and small moves cut the view out of a larger computed image (no new computation), frames never wait for a map |
| `live_view_check.js` | The same in a twin page with drift on: share of frames showing the computed image, round trip of magnification changes while images are computed |
| `stem_layout_check.js` | STEM on the vendor-like layouts (JEOL, Hitachi, Zeiss, Thermo, Random; docked and floating): every STEM control on each, STEM on from the Mode panel, STEM controls reach the engine, Ronchigram copy, EDS spectrum |

Run the check (Python with numpy and pytest):

```sh
cd vendor/talos-twin
python -m pytest engine_check/golden_check.py engine_check/link_check.py -q
```

After a change to the page's physics, or to the scenarios, write the reference again (Node with Playwright and
Chromium), then port the change to the engine until the check passes:

```sh
node engine_check/make_golden.js
```

### Screen resolution

The live frame is 256 x 256 px by default; the user can choose 512 or 1024 (Imaging tab, Screen resolution; the
engine's `screen` command, `tem_twin3.engine.core.set_screen`). The field stays the same, only the sampling changes.
The golden reference is written at 256 px. To compare the page and the engine at another size, load the page with
`?px=512` (or 1024) in `make_golden.js` and call `core.set_screen(512)` before each scenario in `golden_check.py`; on
2026-12-11 all 21 scenarios agreed at 1024 px and 20 at 512 px (one beam ellipticity of 1.5e-7 differs by 1 %).

## What is ported

`INVENTORY.md` lists every function of the page in one of these groups: ported (and whether it ran inside a golden
scenario that agrees with the page), STEM display and the page's own STEM procedures, the page's own auto-alignment
routines, and display code.
Write it again after a change to the page or the engine; it fails when a page function is in no group:

```sh
python engine_check/inventory.py
```

The frames are compared on every 4th pixel and by their mean; states to a relative 1e-9.

## The twin server on the engine

`python -m tem_twin3 --engine python` (or `server: engine: python` in `twin_settings.yaml`) starts the AutoScript
server, MCP and the Workbench on the Python engine: no twin page is opened and every client shares the one microscope.
TEM imaging and diffraction, STEM (probe, scanning detectors, segments, Ronchigram) and EDS (spectra, spectrum images)
are all computed by the engine. STEM and EDS are offered only when the instrument profile lists `stem` / `eds` in
`operation_modes`; the hackathon app's Titan and Talos profiles list both (2026-12-06); a profile without them refuses a
STEM call.

Twin pages are views of the engine: the server opens the page link port (`tem_twin3/engine/views.py`), each page that
connects switches to view mode and computes no physics. It draws the engine's frames (about 8 per second) with its own
display code, sends every control change as a diff of its state `S`, and sends the actions that change the column's
hidden state (holder, normalize, misalignment, specimen, drift, STEM on/off) and its physics requests (camera detail,
truth map, STEM and EDS acquisitions) as engine commands. `window.TWIN_UI` (nudge, sync, S, apertures), which the
vendor-like layouts use, works unchanged. Any number of pages, AutoScript, MCP and the Workbench share one microscope.

```sh
python -m tem_twin3 --engine python --no-browser --port 7544 --link-port 8790 --workbench-port 8791
node engine_check/view_check.js "http://127.0.0.1:8791/twin?link=8790"
```

On 2026-12-06 all checks passed with the standard page and with the TFS, JEOL, Zeiss, Hitachi and random layouts, and
an AutoScript session gave the same results with a view page open as without one.

`freelens_check.js` opens one page per UI layout (twin, JEOL, Hitachi, Zeiss, TFS, random; docked and floating),
switches free lens control on through AutoScript and checks the banner, the lock (page and AutoScript), the image in
every live view and that no hidden parameter reaches a page, then switches it off. Its third argument is a Python with
the AutoScript client; screenshots go to `engine_check/freelens-shots/`.

```sh
node engine_check/freelens_check.js "http://127.0.0.1:8791/twin?link=8790" 7544 python
```

`stem_layout_check.js` needs a server whose instrument offers STEM and EDS (the app's Titan and Talos profiles do):

```sh
python -m tem_twin3 --engine python --no-browser --port 7544 --link-port 8790 --workbench-port 8791 --instrument titan_3217
node engine_check/stem_layout_check.js "http://127.0.0.1:8791/twin?link=8790" [screenshot folder]
```

`autoscript_session.py` runs one AutoScript client session (valves, beam, magnification, defocus, stage, BM-Ceta and
Flucam images, screen current, diffraction) and prints what the client saw. Run it against a server with the page and
against one with the engine, then compare:

```sh
python engine_check/autoscript_session.py 7524 > page.json
python engine_check/autoscript_session.py 7534 > python.json
python engine_check/autoscript_session.py --compare page.json python.json
```

`autoscript_stem_session.py` does the same for STEM and EDS (optical mode, field of view, magnification and camera
length tables, detectors and segments, STEM images, STEM autofocus, parked beam, EDS spectrum and spectrum image). Start
both servers with a profile that offers `stem` and `eds` and with `insert_holder`, `open_column_valves` and `beam_on`
in the settings file. On 2026-12-06 it gave no errors on either server for Titan 300 and Talos F200X, and the two
summaries agreed except for the counting noise of the spectrum (two values within 3 %).
