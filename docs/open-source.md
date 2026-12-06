# Open-source projects

[Documentation home](../README.md) · [Architecture](architecture.md)

The public projects this app is built on. Exact versions are pinned in
[`client/package-lock.json`](../client/package-lock.json), [`desktop/runtime/tools.json`](../desktop/runtime/tools.json)
and [`desktop/runtime/requirements.lock`](../desktop/runtime/requirements.lock).

## This project

| Project | Role |
|---|---|
| [EDMORE](https://github.com/ben-mengz/EDMORE) | The assistant, desktop app and this documentation |

## Assistant

| Project | Role |
|---|---|
| [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness) | Agent runtime: loop, tools, sessions, web server |
| [Cordis](https://github.com/cordiverse/cordis) | Plugin framework; the Harness ships its own build |
| [Model Context Protocol](https://github.com/modelcontextprotocol/modelcontextprotocol) | How the assistant and other harnesses reach the twins' tools |
| [tsx](https://github.com/privatenumber/tsx) | Runs the TypeScript client |
| [yaml](https://github.com/eemeli/yaml) | Reads profile patches |
| [node-pty](https://github.com/microsoft/node-pty) | Terminal support in the Harness |

## Desktop app

| Project | Role |
|---|---|
| [Electron](https://github.com/electron/electron) | Application shell |
| [electron-builder](https://github.com/electron-userland/electron-builder) | Builds the installer |
| [Node.js](https://github.com/nodejs/node) | Bundled runtime for the assistant |
| [uv](https://github.com/astral-sh/uv) | Installs Python and its packages on first run |
| [pnpm](https://github.com/pnpm/pnpm) | Installs Cordis plugins |

## Twin layer

| Project | Role |
|---|---|
| [FastMCP](https://github.com/PrefectHQ/fastmcp) | The twins' MCP servers and the Workbench's MCP tools tab |
| [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk) | MCP protocol support in Python |
| [websockets](https://github.com/python-websockets/websockets) | Link between Twin 3 and its engine window |
| [asyncroscopy](https://github.com/pycroscopy/asyncroscopy) | The TEM tool interface is adapted from it |

## Python libraries

| Project | Role |
|---|---|
| [NumPy](https://github.com/numpy/numpy), [SciPy](https://github.com/scipy/scipy) | Numerics |
| [Pillow](https://github.com/python-pillow/Pillow), [opencv-python](https://github.com/opencv/opencv-python) | Images |
| [h5py](https://github.com/h5py/h5py) | HDF5 files |
| [lxml](https://github.com/lxml/lxml), [PyYAML](https://github.com/yaml/pyyaml) | XML and YAML files |
| [cryptography](https://github.com/pyca/cryptography) | Cryptography |

## Related projects

These work with EDMORE but are not part of the desktop app.

| Project | Role |
|---|---|
| [Nion Swift](https://github.com/nion-software/nionswift) | Microscopy interface that can start the source client |
| [Cua](https://github.com/trycua/cua) | Computer use driver; turned off in this app |

## Documentation

| Project | Role |
|---|---|
| [Excalidraw](https://github.com/excalidraw/excalidraw) | The diagrams |
| [Marked](https://github.com/markedjs/marked) | Builds this site from Markdown |
