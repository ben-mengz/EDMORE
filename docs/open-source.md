# Open-source projects

[Documentation home](../README.md) · [Architecture](architecture.md)

The public projects this app is built on. Exact versions are pinned in
[`client/package-lock.json`](../client/package-lock.json), [`desktop/runtime/tools.json`](../desktop/runtime/tools.json)
and [`desktop/runtime/requirements.lock`](../desktop/runtime/requirements.lock).

## This project

| Project | Role |
|---|---|
| [EDMORE](https://github.com/ben-mengz/EDMORE) | The assistant, desktop app and this documentation |
| [TEM Alignment Twin](https://github.com/ManishKumarDhillon/tem-alignment-twin) | The TEM twin (`tem_twin3`), by Manish Kumar and Meng Zhao |

## Assistant

| Project | Role |
|---|---|
| [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness) | Agent runtime: loop, tools, sessions, web server |
| [Cordis](https://github.com/cordiverse/cordis) | Plugin framework; the Harness ships its own build |
| [Model Context Protocol](https://github.com/modelcontextprotocol/modelcontextprotocol) | How the assistant and other harnesses reach the twins' tools |
| [tsx](https://github.com/privatenumber/tsx) | Runs the TypeScript client |
| [yaml](https://github.com/eemeli/yaml) | Reads profile patches |
| [Schemastery](https://github.com/shigma/schemastery) | Configuration schemas of plugins |
| [Vitest](https://github.com/vitest-dev/vitest) | Tests of the client |
| [node-pty](https://github.com/microsoft/node-pty) | Terminal support in the Harness |

## Desktop app

| Project | Role |
|---|---|
| [Electron](https://github.com/electron/electron) | Application shell |
| [electron-builder](https://github.com/electron-userland/electron-builder) | Builds the installer |
| [Node.js](https://github.com/nodejs/node) | Bundled runtime for the assistant |
| [uv](https://github.com/astral-sh/uv) | Installs Python and its packages on first run |
| [pnpm](https://github.com/pnpm/pnpm) | Installs Cordis plugins |
| [bubblewrap](https://github.com/containers/bubblewrap) | Sandbox for skill scripts on Linux |

## MicDive (voice control)

| Project | Role |
|---|---|
| [MiniSkydive](https://github.com/MiG-NJU/MiniSkydive) | `/talk` is built on it: mouse, keyboard, screenshots, voice session |
| [MacOS-MCP](https://github.com/CursorTouch/MacOS-MCP), [Windows-MCP](https://github.com/CursorTouch/Windows-MCP) | Read the buttons and fields of the window in front |
| [SenseVoice](https://github.com/FunAudioLLM/SenseVoice), [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) | Speech recognition on the computer |
| [Silero VAD](https://github.com/snakers4/silero-vad) | Tells speech from silence |

## Twin layer

| Project | Role |
|---|---|
| [FastMCP](https://github.com/PrefectHQ/fastmcp) | The twins' MCP servers and the Workbench's MCP tools tab |
| [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk) | MCP protocol support in Python |
| [websockets](https://github.com/python-websockets/websockets) | Link between Twin 3 and its engine window |
| [asyncroscopy](https://github.com/pycroscopy/asyncroscopy) | The TEM tool interface is adapted from it |
| [SBEMimage](https://github.com/SBEMimage/SBEMimage) | Source of the verified SmartSEM Remote API calls the SEM twin answers |
| [Tango Controls](https://www.tango-controls.org/), [PyTango](https://gitlab.com/tango-controls/pytango) | The twins as Tango devices (cookbook 6; the plugin installs PyTango) |

## Python libraries

| Project | Role |
|---|---|
| [NumPy](https://github.com/numpy/numpy), [SciPy](https://github.com/scipy/scipy) | Numerics |
| [Pillow](https://github.com/python-pillow/Pillow), [opencv-python](https://github.com/opencv/opencv-python) | Images |
| [h5py](https://github.com/h5py/h5py) | HDF5 files |
| [lxml](https://github.com/lxml/lxml), [PyYAML](https://github.com/yaml/pyyaml) | XML and YAML files |
| [cryptography](https://github.com/pyca/cryptography) | Cryptography |
| [Numba](https://github.com/numba/numba) | Ray tracing in emtwin, the column model of both twins and of challenge 2.4 |
| [Matplotlib](https://github.com/matplotlib/matplotlib) | Column diagrams and plots |
| [abTEM](https://github.com/abTEM/abTEM), [ASE](https://gitlab.com/ase/ase) | Full simulation: exit waves and atomistic specimens from CIF files |
| [pyFFTW](https://github.com/pyFFTW/pyFFTW), [Dask](https://github.com/dask/dask), [Zarr](https://github.com/zarr-developers/zarr-python) | Used by abTEM |
| [JupyterLab](https://github.com/jupyterlab/jupyterlab) | Runs the challenges' starter notebooks on the app's Python |
| [pytest](https://github.com/pytest-dev/pytest) | Runs the challenges' tests on the app's Python |

## Related projects

These work with EDMORE but are not part of the desktop app.

| Project | Role |
|---|---|
| [Nion Swift](https://github.com/nion-software/nionswift) | Microscopy interface that can start the source client |
| [Cua](https://github.com/trycua/cua) | Computer use driver; turned off in this app |
| [paper-deep-reader](https://github.com/Linwei-Chen/paper-deep-reader-skill) | Skill used as the worked example in cookbook 3 |

## Documentation

| Project | Role |
|---|---|
| [Excalidraw](https://github.com/excalidraw/excalidraw) | The diagrams |
| [Marked](https://github.com/markedjs/marked) | Builds this site from Markdown |
| [Playwright](https://github.com/microsoft/playwright), [FFmpeg](https://ffmpeg.org/) | Screenshots and recordings of the twins on this site |
