# EDMORE

**[EDMORE homepage](https://ben-mengz.github.io/EDMORE/) · [MicDive homepage](https://ben-mengz.github.io/micdive/)**

An assistant for electron microscopy, in one desktop app, with two digital twins to play with: a simulated Thermo
Fisher Titan 300 (TEM, or a Talos F200X) and a simulated ZEISS GeminiSEM 500 (SEM). Ask the assistant to work with them in plain
language, drive them from your own scripts or another harness, edit the tools they expose, and extend the assistant with
your own plugins, skills, MCP servers and models. Or use [MicDive](https://github.com/ben-mengz/micdive) with `/talk` to [operate the twins by voice](docs/cookbook/12-voice-control.md).

EDMORE stands for [Event-Driven Multi-agent Orchestration for Research Microscopy](docs/harness-design.md#edmore-on-the-harness).
This app was called "Microscopy Hackathon 3" up to version 0.5.0. It is built on [DeepSeek Harness](docs/harness-design.md#what-deepseek-harness-is).

EDMORE authors: Meng Zhao, Manish Kumar, Tolga Wagner, Hüseyin Çelik, Anton Gladyshev, Sherjeel Shabih, Christoph T. Koch.

## How it fits together

Each twin has its own built-in MCP server. The assistant uses both, and any other harness can connect to them too. Each
twin can also be driven directly through its own API. Every port is shown in the app and can be changed:

| Twin | Direct API | MCP server | Python Workbench | Page |
|---|---|---|---|---|
| TEM (Titan 300 / Talos F200X) | OpenScript `7524` | `http://127.0.0.1:8000/mcp` | `8780` | in the app |
| SEM (GeminiSEM 500) | SmartSEM EM API `8300` | `http://127.0.0.1:8001/mcp` | `8320` | `8310` |

Read the [architecture](docs/architecture.md) for the full picture.

## Cookbook

Eleven recipes, one for each way to use the app. All but the voice recipe have a complete example that was run against the twins, with the
output it printed. Start the app first: every recipe needs it open, with both twins running (green on **Overview**).

| I want to | Recipe | You write |
|---|---|---|
| Script the TEM or SEM twin myself, without the assistant | [1. Drive the digital twins from Python](docs/cookbook/1-digital-twins.md) | Python |
| Use the twins from Claude Code, Codex or my own agent, or change the tools the assistant gets | [2. Use the MCP servers](docs/cookbook/2-mcp.md) | nothing, or Python |
| Teach the assistant a procedure, or install a skill from GitHub that runs its own scripts | [3. Import a skill](docs/cookbook/3-skills.md) | Markdown |
| Give the assistant a new tool written in JavaScript | [4. Install a plugin](docs/cookbook/4-plugins.md) | JavaScript |
| Click through every twin function, and write my own | [5. The Python Workbench](docs/cookbook/5-workbench.md) | Python |
| Reach the twins from Tango, and give the assistant Tango devices | [6. Control the twins through Tango](docs/cookbook/6-tango.md) | Python, and JavaScript for a plugin |
| Give my plugin a settings page in the app | [7. Give a plugin its own page](docs/cookbook/7-plugin-page.md) | JavaScript and HTML |
| Build a plugin for my own instrument or code, with Python behind it | [8. Build your own plugin, step by step](docs/cookbook/8-build-a-plugin.md) | JavaScript and Python |
| Set single TEM lenses and deflectors myself (challenge 2.4: column reverse engineering) | [9. Free lens control of the TEM twin](docs/cookbook/9-free-lens-control.md) | Python |
| Make the twin pages look like a JEOL, Hitachi, Zeiss, Thermo Fisher or Tescan GUI | [10. Vendor-like UI layouts of the twins](docs/cookbook/10-ui-layouts.md) | nothing |
| Work the twins by speaking, while the assistant moves the mouse | [12. Operate the twins by voice](docs/cookbook/12-voice-control.md) | nothing |

All example files are in [`docs/cookbook/examples/`](docs/cookbook/examples), [`docs/plugin-examples/sem-parameters`](docs/plugin-examples/sem-parameters) and [`docs/plugin-examples/tango-twins`](docs/plugin-examples/tango-twins).

### Two things every recipe uses

**The app's Python.** The app brings its own Python with everything the twins need: openscript (the TEM twin's client),
`sem_twin.client`, `fastmcp`, numpy, Pillow, OpenCV, websockets, JupyterLab, pytest, Playwright and pip.
Control panel → **Twins & ports** → **Your own Python scripts** shows the command with its full path and a **Copy** button, for example:

```sh
"/Users/you/Library/Application Support/EDMORE Desktop/runtime/<id>/venv/bin/python" my_script.py
```

On Windows the path ends in `venv\Scripts\python.exe`. In PowerShell, put `&` in front of the quoted path. The path
changes with each app version, so copy it again after an update. You can use your own Python instead: the SEM client is
one file with no dependencies (`sem_twin/client.py`), the TEM client is the folder `openscript` (numpy only; in the app's
`runtime/<id>/twin` folder) and `fastmcp` is on PyPI.

**Browser from Python (Playwright).** The app's Python has Playwright but no browser of its own. Use the Chrome or
Edge on your computer, and download Playwright's Chromium only if you have neither:

```python
from playwright.sync_api import sync_playwright, Error

def launch_browser(p):
    for channel in ("chrome", "msedge"):          # the browser already on the computer
        try:
            return p.chromium.launch(channel=channel)
        except Error:
            pass
    return p.chromium.launch()                    # needs: "<the app's python>" -m playwright install chromium
```

Other packages: `"<the app's python>" -m pip install <package>`. They stay until the next app update, which
installs a fresh Python.

**The ports.** The defaults are below. If you changed one under **Twins & ports**, change it in the examples too.

| | Direct API | MCP server | Python Workbench | Page |
|---|---|---|---|---|
| TEM (Titan 300 / Talos F200X) | OpenScript `7524` | `http://127.0.0.1:8000/mcp` | `http://127.0.0.1:8780/` | in the app |
| SEM (GeminiSEM 500) | SmartSEM EM API `8300` | `http://127.0.0.1:8001/mcp` | `http://127.0.0.1:8320/` | `http://127.0.0.1:8310/` |

### The data folder

Your own things live in the app's data folder and are kept when you install a new version:
`~/Library/Application Support/EDMORE Desktop` on a Mac, `%APPDATA%\EDMORE Desktop` on Windows.
If you had "Microscopy Hackathon 3" before, EDMORE goes on using that folder, with the former name.

| Folder | What |
|---|---|
| `workbench/tem`, `workbench/sem` | Your Workbench functions ([recipe 5](docs/cookbook/5-workbench.md)) |
| `tools/` | Your edited MCP tool code ([recipe 2](docs/cookbook/2-mcp.md#change-the-tools-the-assistant-gets)) |
| `dsh/edmore/skills/` | Your skills ([recipe 3](docs/cookbook/3-skills.md)) |
| `plugins/` | Your plugin list and MCP servers ([recipe 4](docs/cookbook/4-plugins.md)) |
| `ports.json` | Your ports |

## Start here

**Linux (any distribution):** you do not need an installer. Run one command in a terminal of your desktop session:

```sh
curl -fsSL https://raw.githubusercontent.com/ben-mengz/EDMORE/main/run-linux.sh | bash
```

It downloads the source, Node.js and Electron into `~/.local/share/edmore` and starts the app; run the
same command again to update and start it. Details: [Getting started on Linux](docs/getting-started.md#linux).
See the [Ubuntu test report and screenshots](docs/manual-tests/linux-2026-12-07.md).
macOS and Windows: download the installer from the [latest release](https://github.com/ben-mengz/EDMORE/releases/latest).

| I want to | Read |
|---|---|
| Install the app and try it | [Getting started](docs/getting-started.md) |
| Connect another harness, or edit the twins' tools | [Ports, MCP servers and the MCP tools](docs/twins-ports-and-tools.md) |
| Understand the system | [Architecture](docs/architecture.md) |
| Extend the assistant | [Developing Cordis plugins](docs/cordis-plugins.md) |
| Work on the code | [Development](docs/development.md) |

## Documentation

### Using the app

- [Getting started](docs/getting-started.md): install (including the unsigned-app warnings), the control panel, ask the
  assistant, use your own model, install plugins and skills, get a new version
- [Digital twins](docs/digital-twin.md): the TEM (Titan 300 / Talos F200X) and SEM (GeminiSEM 500) twins, what they simulate and how to open them
- [Cookbook](docs/cookbook/README.md): recipes with tested examples: drive the twins from Python, use the MCP
  servers, import a skill, install a plugin, the Python Workbench, control the twins through Tango, give a plugin its
  own page
- [Ports, MCP servers and the MCP tools](docs/twins-ports-and-tools.md): every port, connecting other harnesses,
  switching MCP servers on and off, editing and running the twins' MCP tools

### How it works

- [Architecture](docs/architecture.md): diagrams, processes, data and trust boundaries
- [Harness design](docs/harness-design.md): DeepSeek Harness, Cordis, profiles, the tool pipeline, and EDMORE on top
- [Desktop app](docs/desktop-app.md): packaging, first run, updates, design system

### Hackathon challenges

- [Column reverse engineering (challenge 2.4)](challenges/column-reverse-engineering/README.md): a hidden as-built
  Titan column, driven lens by lens and deflector by deflector, observed only through camera images; work out where
  the lenses and deflectors are and how strong they are (levels L1-L3, starter notebook, scoring). The hidden column
  is the TEM twin's free lens control (`twin.column` over OpenScript, MCP tool `free_lens_control`).

### Extending and developing

- [Developing Cordis plugins](docs/cordis-plugins.md): write, install and share a plugin
- [Example plugin](docs/plugin-examples/hello-tool): a complete tool in two files
- [Feature packages](client/docs/feature-plugins.md): built-in EDMORE plugins
- [Development](docs/development.md): running from source, configuration, API, tests
- [Open-source projects](docs/open-source.md): the public projects this app is built on
- [Problems to be solved](docs/problems-to-solve.md): open problems where help is welcome

## Status

Built for macOS 14 or later on Apple Silicon and Windows; on Linux the app runs from source with one command (tested on Ubuntu 24.04, x64). The app reaches only the two digital
twins, never a real microscope; only voice control works outside them, with the mouse, in any program on the screen. The installers are unsigned, so macOS and Windows warn on first open:
[Getting started](docs/getting-started.md#install) shows how to open the app anyway. The app [updates itself](docs/getting-started.md#get-a-new-version); "Microscopy Hackathon 3" does not update to EDMORE: install EDMORE once by hand. See [what is not done yet](docs/desktop-app.md#not-yet-done).

**Safety:** the twins' MCP servers and Workbenches listen on this computer only and need no token, and the Workbenches
(with their MCP tools tab) run any Python you give them. `/talk` moves the real mouse in whatever program is in front, so do not use it where software of a real instrument is open. See [trust boundaries](docs/architecture.md#trust-boundaries).

## Licence

See [LICENSE](LICENSE) and [NOTICE](NOTICE). All EDMORE software is under the Apache License 2.0, including emtwin
(`vendor/emtwin`) and the digital twins: the SEM twin (`vendor/sem-twin`) and the TEM twins (`vendor/talos-twin`,
`vendor/tem-alignment-twin`). You may use, modify and redistribute them, publish code that calls them and publish
images made with them. Imported third-party packages keep their own terms. The licence covers our code only, not vendor trademarks or screenshots.
