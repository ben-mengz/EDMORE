# Retest screenshots on ffed5fa (2026-12-06)

Taken in the cloud on Linux (Xvfb) from source at microscopy-hackathon-3 ffed5fa: the app (Electron,
`EDMORE_DESKTOP_PAYLOAD_ROOT=desktop`, fresh payload) started both twins itself; the TEM twin runs its Python engine
with the Titan 300 profile. Each window is 1440 × 900. Before the first picture, cookbook recipe 1
(`tem_first_image.py`) put the holder in, opened the valves and switched the beam on.

| File | What it shows |
|---|---|
| `01-feg-control-perfect-align-thermo.png` | Thermo-like layout, Setup workset: FEG Control, FEG Register **Perfect align** after Set |
| `02-feg-control-almost-perfect-thermo.png` | the same after choosing and setting **Almost perfect** |
| `03-column-stability-very-poor.png` | TEM Twin layout: Column stability set to **very poor** |
| `04-column-stability-menu-open.png` | the Column stability menu with its six entries |
| `05-live-fft-mh.png` | Imaging tab, Mh range (1.45 Mx), **Live FFT** on: the FFT inset in the live view |
| `06-acquired-image-mh-viewer.png` | Acquire at 1.45 Mx with the FFT on: the image viewer (Ceta 4096², 1 s) |
| `07-live-view-fft-and-acquired-list.png` | after closing the viewer: live view (FFT on) and the **Acquired images** list side by side |
| `08-stem-haadf-live-fft-on.png` | after the MCP calls `stem_mode`, `stem_detector` (HAADF in) and `acquire_stem`: the live view shows the HAADF scan; the FFT left on from TEM shows a black inset in STEM |
| `09-stem-tab-haadf-eds.png` | STEM tab in STEM mode (HAADF, 200 nm field, 98 mm) |
| `10-stem-tab-eds.png` | STEM tab, Super-X EDS: a 10 s spectrum acquired on the page (C, Au, Cu lines) |
| `11-stem-panels-tfs.png` | Thermo-like, **STEM** workset: Mode, STEM Imaging (scan, frames, dwell) |
| `12-stem-panels-jeol.png` | JEOL-like: STEM SCAN panel in the docked column, STEM menu in the menu bar |
| `13-stem-panels-zeiss.png` | Zeiss-like: STEM panels |
| `14-stem-panels-hitachi.png` | Hitachi-like: STEM scan panel (Fast / Slow / Capture) |
| `15-stem-panels-random.png` | Random: the STEM panels in a drawn look |
| `16-data-panel-free-lens-image.png` | Workspace Data panel: the picture of `free_lens_control` `{"call": "acquire"}` (L1, seed 3) with its Info |
| `17-data-panel-stem-haadf.png` | Data panel: the HAADF picture of `acquire_stem` with its Info (scan, field, camera length, convergence) |

How the Data panel pictures were made: no assistant model is reachable from the cloud (llm3 is on the HU network), so
the MCP tools were called directly on the app's TEM MCP server (http://127.0.0.1:8000/mcp) with fastmcp, and each
result was stored through the assistant's own `savePictures` (client/packages/backend/src/tool-pictures.ts) under the
name the assistant gives MCP tools (`mcp__tem_twin__<tool>`). The Data panel then lists them as it lists the
assistant's tool calls. `eds_spectrum` returns text only, so it has no picture in the Data panel.

Observations (not checked further):
- With the live FFT left on when the column goes to STEM, the FFT inset is black (08).
- The page's Acquired images list holds only what that page acquired: pictures taken through MCP do not appear there,
  and the list is empty again after the layout changes (the window reloads its page), as in 11-15.
