# Cookbook

[Documentation home](../../README.md) · [Getting started](../getting-started.md) · [Ports, MCP servers and the MCP tools](../twins-ports-and-tools.md)

Authors: Meng Zhao, Manish Kumar, Tolga Wagner, Hüseyin Çelik and Christoph T. Koch (Humboldt-Universität zu Berlin). The TEM twin is the
[TEM Alignment Twin](https://github.com/ManishKumarDhillon/tem-alignment-twin) (`tem_twin3`) by Manish Kumar and Meng Zhao.

Eleven recipes, one for each way to use the app, and a user manual of the twins. All but the voice recipe have a complete example that was run against the twins, with the
output it printed. Start the app first: every recipe needs it open, with both twins running (green on **Overview**).

> **Which model?** The default model, **HU LLM (llm3)**, is for the Berlin local site only: it answers only inside the
> Humboldt-Universität campus network. At any other site, or off campus, set up
> [your own OpenAI-compatible model](../getting-started.md#use-your-own-model) before the recipes that use the
> assistant. Recipes 1 and 5 need no model.

| I want to | Recipe | You write |
|---|---|---|
| Script the TEM or SEM twin myself, without the assistant | [1. Drive the digital twins from Python](1-digital-twins.md) | Python |
| Use the twins from Claude Code, Codex or my own agent, or change the tools the assistant gets | [2. Use the MCP servers](2-mcp.md) | nothing, or Python |
| Teach the assistant a procedure, or install a skill from GitHub that runs its own scripts | [3. Import a skill](3-skills.md) | Markdown |
| Give the assistant a new tool written in JavaScript | [4. Install a plugin](4-plugins.md) | JavaScript |
| Click through every twin function, and write my own | [5. The Python Workbench](5-workbench.md) | Python |
| Reach the twins from Tango, and give the assistant Tango devices | [6. Control the twins through Tango](6-tango.md) | Python, and JavaScript for a plugin |
| Give my plugin a settings page in the app | [7. Give a plugin its own page](7-plugin-page.md) | JavaScript and HTML |
| Build a plugin for my own instrument or code, with Python behind it | [8. Build your own plugin, step by step](8-build-a-plugin.md) | JavaScript and Python |
| Set single TEM lenses and deflectors myself (challenge 2.4: column reverse engineering) | [9. Free lens control of the TEM twin](9-free-lens-control.md) | Python |
| Make the twin pages look like a JEOL, Hitachi, Zeiss, Thermo Fisher or Tescan GUI | [10. Vendor-like UI layouts of the twins](10-ui-layouts.md) | nothing |
| Learn every panel and setting of the twins: first image, column stability, FEG registers, drift, Workbench, MCP | [11. User manual of the digital twins](11-twin-manual.md) | nothing |
| Work the twins by speaking, while the assistant moves the mouse | [12. Operate the twins by voice](12-voice-control.md) | nothing |

**Reference:** [every MCP tool of both twins](reference/mcp-tools.md), [the TEM twin's OpenScript API](reference/tem-api.md)
and [the SEM twin's EM API, with every parameter and command](reference/sem-api.md). They are generated from the code
([how](reference/README.md)).

All example files are in [`examples/`](examples), [`../plugin-examples/sem-parameters`](../plugin-examples/sem-parameters) and [`../plugin-examples/tango-twins`](../plugin-examples/tango-twins).

## Install the app

Install it as in [Getting started](../getting-started.md#install). The installers are not signed, so the first start
needs one extra step.

**Windows.** Running `EDMORE Setup <version>.exe` shows a blue **Windows protected your PC** window with
only **Don't run**. Select **More info**:

![SmartScreen at first: only Don't run, and the More info link](images/windows-smartscreen-1.png)

The window now names the app and *Unknown publisher*. Select **Run anyway**, then follow the installer:

![SmartScreen after More info: Run anyway appears](images/windows-smartscreen-2.png)

Tested on Windows (the pictures are the English wording of the window; on a Chinese Windows the buttons read 更多信息,
仍要运行 and 不运行).

**macOS.** macOS shows a similar warning (it cannot verify the app). The steps in
[Getting started](../getting-started.md#macos-apple-silicon) are what Apple documents for unsigned apps; they are **not
tested yet**: an installer built on the developers' own Mac carries no download flag, so macOS did not block it.

## Two things every recipe uses

**The app's Python.** The app brings its own Python with everything the twins need: the OpenScript TEM client,
`sem_twin.client`, `fastmcp`, numpy, Pillow, OpenCV, websockets, JupyterLab, pytest, Playwright and pip.
Control panel → **Twins & ports** → **Your own Python scripts** shows the command with its full path and a **Copy** button, for example:

```sh
"/Users/you/Library/Application Support/EDMORE Desktop/runtime/<id>/venv/bin/python" my_script.py
```

On Windows the path ends in `venv\Scripts\python.exe` and **Copy** puts PowerShell's `&` in front of it:

```powershell
& "C:\Users\you\AppData\Roaming\EDMORE Desktop\runtime\<id>\venv\Scripts\python.exe" my_script.py
```

In PowerShell, a quoted path runs only with `&` in front of it. The path
changes with each app version, so copy it again after an update. You can use your own Python instead: the SEM client is
one file with no dependencies (`sem_twin/client.py`), the TEM client is the folder `openscript` (numpy only; in the app's
`runtime/<id>/twin` folder), and `fastmcp` is on PyPI.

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

## The data folder

Your own things live in the app's data folder and are kept when you install a new version:
`~/Library/Application Support/EDMORE Desktop` on a Mac, `%APPDATA%\EDMORE Desktop` on Windows.

| Folder | What |
|---|---|
| `workbench/tem`, `workbench/sem` | Your Workbench functions ([recipe 5](5-workbench.md)) |
| `tools/` | Your edited MCP tool code ([recipe 2](2-mcp.md#change-the-tools-the-assistant-gets)) |
| `dsh/edmore/skills/` | Your skills ([recipe 3](3-skills.md)) |
| `plugins/` | Your plugin list and MCP servers ([recipe 4](4-plugins.md)); `plugins/tango-twins` the Tango plugin's settings, device code and PyTango ([recipe 7](7-plugin-page.md)) |
| `ports.json` | Your ports |
