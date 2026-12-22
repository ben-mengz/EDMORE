# Screenshots, 2026-12-06

Taken on Linux (Xvfb) from source at microscopy-hackathon-3 f76420d: the app (Electron, `EDMORE_DESKTOP_PAYLOAD_ROOT`
pointing at `desktop/`) with both twins started by the app, the TEM twin on its Python engine (`--engine python`).
The twin layouts themselves are in [cookbook 10](../../cookbook/10-ui-layouts.md) (`docs/cookbook/images/layout-*.png`).

| File | What it shows |
|---|---|
| `overview.png` | Control panel Overview: assistant running, both twin cards running, TEM ports 7524 / 8770 / 8780 / 8000, SEM 8300 / 8310 / 8320 / 8001 |
| `overview-tem-card.png` | TEM card: Microscope select (Titan 300 / Talos F200X), UI layout, Floating panels |
| `overview-tem-card-zeiss-float.png` | TEM card after choosing Zeiss-like + floating panels ("Saved ...") |
| `overview-sem-card.png` | SEM card: UI layout, Floating panels |
| `twins-and-ports.png` | Twins & ports: TEM Twin page port 8770 next to the TEM API port 7524, Workbench 8780, MCP 8000; no Microscope select |
| `app-tem-window-zeiss-float.png` | The app's TEM window in Zeiss-like with floating panels (fresh twin, column valves closed) |
| `app-sem-window-tescan.png` | The app's SEM window in Tescan-like |
