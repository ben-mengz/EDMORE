# Cookbook

[Documentation home](../../README.md) · [Getting started](../getting-started.md) · [Ports, MCP servers and the tool editor](../twins-ports-and-tools.md)

Six recipes, one for each way to use the app. Each has a complete example that was run against the twins, with the
output it printed. Start the app first: every recipe needs it open, with both twins running (green on **Overview**).

| I want to | Recipe | You write |
|---|---|---|
| Script the TEM or SEM twin myself, without the assistant | [1. Drive the digital twins from Python](1-digital-twins.md) | Python |
| Use the twins from Claude Code, Codex or my own agent, or change the tools the assistant gets | [2. Use the MCP servers](2-mcp.md) | nothing, or Python |
| Teach the assistant a procedure | [3. Import a skill](3-skills.md) | Markdown |
| Give the assistant a new tool written in JavaScript | [4. Install a plugin](4-plugins.md) | JavaScript |
| Click through every twin function, and write my own | [5. The Python Workbench](5-workbench.md) | Python |
| Reach the twins from Tango, and give the assistant Tango devices | [6. Control the twins through Tango](6-tango.md) | Python, and JavaScript for a plugin |

**Reference:** [every MCP tool of both twins](reference/mcp-tools.md), [the TEM twin's AutoScript API](reference/tem-api.md)
and [the SEM twin's EM API, with every parameter and command](reference/sem-api.md). They are generated from the code
([how](reference/README.md)).

All example files are in [`examples/`](examples), [`../plugin-examples/sem-parameters`](../plugin-examples/sem-parameters) and [`../plugin-examples/tango-twins`](../plugin-examples/tango-twins).

## Two things every recipe uses

**The app's Python.** The app brings its own Python with everything the twins need: the AutoScript TEM client,
`sem_twin.client`, `fastmcp`, numpy, Pillow and OpenCV. Control panel → **Twins & ports** → **Your own Python
scripts** shows the command with its full path and a **Copy** button, for example:

```sh
"/Users/you/Library/Application Support/Microscopy Hackathon 3/runtime/<id>/venv/bin/python" my_script.py
```

On Windows the path ends in `venv\Scripts\python.exe` and **Copy** puts PowerShell's `&` in front of it:

```powershell
& "C:\Users\you\AppData\Roaming\Microscopy Hackathon 3\runtime\<id>\venv\Scripts\python.exe" my_script.py
```

In PowerShell, a quoted path runs only with `&` in front of it. The path
changes with each app version, so copy it again after an update. You can use your own Python instead: the SEM client is
one file with no dependencies (`sem_twin/client.py`), `fastmcp` is on PyPI, and the AutoScript wheels are in the app's
`runtime/<id>/twin/wheels` folder (Thermo Fisher licence: keep them in your group).

**The ports.** The defaults are below. If you changed one under **Twins & ports**, change it in the examples too.

| | Direct API | MCP server | Python Workbench | Page |
|---|---|---|---|---|
| TEM (Titan 300 / Talos F200X) | AutoScript `7524` | `http://127.0.0.1:8000/mcp` | `http://127.0.0.1:8780/` | in the app |
| SEM (GeminiSEM 500) | SmartSEM EM API `8300` | `http://127.0.0.1:8001/mcp` | `http://127.0.0.1:8320/` | `http://127.0.0.1:8310/` |

## The data folder

Your own things live in the app's data folder and are kept when you install a new version:
`~/Library/Application Support/Microscopy Hackathon 3` on a Mac, `%APPDATA%\Microscopy Hackathon 3` on Windows.

| Folder | What |
|---|---|
| `workbench/tem`, `workbench/sem` | Your Workbench functions ([recipe 5](5-workbench.md)) |
| `tools/` | Your edited MCP tool code ([recipe 2](2-mcp.md#change-the-tools-the-assistant-gets)) |
| `dsh/edmore/skills/` | Your skills ([recipe 3](3-skills.md)) |
| `plugins/` | Your plugin list and MCP servers ([recipe 4](4-plugins.md)) |
| `ports.json` | Your ports |
