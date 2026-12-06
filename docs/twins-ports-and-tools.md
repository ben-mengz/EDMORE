# Ports, MCP servers and the MCP tools

[Documentation home](../README.md) · [Getting started](getting-started.md) · [Digital twins](digital-twin.md)

The app runs two digital twins, a TEM and an SEM. Each twin has its own MCP server, built into the app. The assistant
uses both servers, and any other harness on this computer can use them too. Each twin can also be driven directly
through its own API. This page lists every port, shows how to connect other programs, and explains how to edit the MCP tools.

## Ports

All ports listen on `127.0.0.1` only, so only programs on this computer can reach them. Change them in the control
panel under **Twins & ports**. Saving restarts the twins whose ports changed, and the assistant.

| Twin | What | Default | Use it from |
|---|---|---|---|
| TEM (Talos F200X) | Direct API (AutoScript) | `7524` | `TemMicroscopeClient().connect("127.0.0.1", 7524)` |
| TEM | Python Workbench | `8780` | a browser: `http://127.0.0.1:8780/` |
| TEM | MCP server | `8000` | `http://127.0.0.1:8000/mcp` (streamable HTTP) |
| SEM (GeminiSEM 500) | Direct API (SmartSEM EM API) | `8300` | `sem_twin.client.EmApiCtrl("127.0.0.1", 8300)` |
| SEM | Twin page | `8310` | a browser: `http://127.0.0.1:8310/` |
| SEM | Python Workbench | `8320` | a browser: `http://127.0.0.1:8320/` |
| SEM | MCP server | `8001` | `http://127.0.0.1:8001/mcp` (streamable HTTP) |
| | Assistant (workspace) | `7480` | set under **Settings** |

The TEM twin's page is a view of the twin's Python engine: the app window (**Open twin**), and any browser at
`http://127.0.0.1:8770/` (the TEM twin page port) or the Workbench's `/twin`, all show the same microscope.

If a port is already taken by another program, the twin's card on **Overview** says so and names the port. Choose
another one under **Twins & ports**.

## Use the twins from another harness

The MCP servers need no token. **Twins & ports** shows these snippets with the ports you set, each with a **Copy**
button.

Claude Code:

```sh
claude mcp add --transport http tem_twin http://127.0.0.1:8000/mcp
claude mcp add --transport http sem_twin http://127.0.0.1:8001/mcp
```

Cursor and other clients that take an `mcpServers` JSON config (Codex and Claude Desktop have their own ways to add an HTTP MCP server; give them the same two URLs):

```json
{
  "mcpServers": {
    "tem_twin": { "url": "http://127.0.0.1:8000/mcp" },
    "sem_twin": { "url": "http://127.0.0.1:8001/mcp" }
  }
}
```

Python, with [fastmcp](https://gofastmcp.com):

```python
from fastmcp import Client
async with Client("http://127.0.0.1:8000/mcp") as client:
    print(await client.call_tool("microscope_status", {}))
```

The app must be running, with the twin started, for these to answer.

## MCP servers in the assistant

Control panel → **MCP servers** lists every server the assistant uses, each with its own on/off switch:

- `tem_twin` and `sem_twin` are **built in**. They can be switched off, but their address follows the ports above.
- **+ Connect an MCP server** adds your own: an HTTP URL, or a command the app starts (stdio) with its arguments.
  Your servers can be switched off or removed.

Each change restarts the assistant. **Check Connections** shows what the assistant sees and how many tools each server
offers. Tools appear to the model as `mcp__<server>__<tool>`, for example `mcp__tem_twin__acquire_image`.

In the workspace, each conversation has its own **MCP servers** list in the left column, with a check box per server
and its tool count. An unticked server is off for that conversation only: the assistant is told so, and a call to one
of its tools is refused. New conversations start with every server on.

The TEM server also offers asyncroscopy's tool names (`AutoScriptMicroscope_set_fov`, `_acquire_scanned_image`, ...);
see [cookbook recipe 6](cookbook/6-tango.md#the-tem-twins-asyncroscopy-tools).

## Edit the MCP tools

The tools each twin's MCP server gives the assistant (and other harnesses) are edited in that twin's Python Workbench,
in its **MCP tools** tab. **Edit MCP tools** on a twin's card, or **Edit the twins' MCP tools** on Overview, opens it.

**Your Workbench functions as tools.** In the Workbench's **Functions** view, tick **Expose to MCP** on a function.
The MCP server offers it as a tool of its own, `wb_<function id>`, with the function's parameters and description,
without a restart of the MCP server: it reads the Workbench functions again whenever a client lists or calls tools.
The assistant reads a server's tools when it starts, so restart the assistant (control panel, **Restart**) to use a
newly ticked function in chat; the Workbench says so under the tick. The ticks are kept
in `mcp_tools.json` in the twin's functions folder (`workbench/tem`, `workbench/sem`); `@function(..., mcp=True)` in
the code does the same.

**The tool code.** The **MCP tools** tab shows the Python code of the twin's MCP server, the twin's own
`mcp_server.py`. Every function decorated with `@mcp.tool` is one tool, and its docstring is the description the
model reads.

1. Edit the code. `Ctrl+S` (`Cmd+S` on a Mac) or **Save** checks the syntax and saves your copy. The app then restarts
   that twin's MCP server, and the line above the code says whether it started (with the error when it did not). The
   twin and its simulation keep running.
2. On the right, **Tools the assistant gets** lists the server's tools. Under **Try a tool**, pick one; the arguments
   box is filled from the tool's defaults. Change them and select **Run**. The call goes through the MCP server,
   exactly as the assistant would make it, so the twin really carries it out.
3. **MCP server output** shows the server's log, including your `print()` output.

Your copy is saved in the app's data folder as `tools/tem_mcp_server.py` or `tools/sem_mcp_server.py`, and the MCP
server uses it from then on, also after a restart or an app update. **Use the twin's code** deletes your copy.

A new tool appears to the assistant after the restart that saving triggers, and to other harnesses the next time they
list tools.

An example, added above `microscope_status` in the TEM code:

```python
@mcp.tool
def nudge_stage(dx_um: float = 1.0) -> dict:
    """Move the stage in x by dx_um and report where it is."""
    from autoscript_tem_microscope_client.structures import StagePosition
    with _lock, _quiet():
        m = _scope()
        before = m.specimen.stage.position.x
        m.specimen.stage.relative_move(StagePosition(x=dx_um * 1e-6))
        return {"x_um_before": before * 1e6, "x_um_after": m.specimen.stage.position.x * 1e6}
```

## Your own Python scripts

**Twins & ports** also shows **Your own Python scripts**: the full path of the app's Python, with a **Copy** button.
That Python has the AutoScript TEM client, `sem_twin.client`, `fastmcp`, numpy, Pillow and OpenCV, so a script that
drives either twin runs with it directly. On Windows, **Copy** adds
PowerShell's `&` in front of the quoted path, because PowerShell runs a quoted path only after it. See the
[cookbook](cookbook/README.md) for tested examples.

## Python Workbench

Each twin also has a Python Workbench (**Python Workbench** on its card): every twin function as a Python script you
can edit and run in the browser. Its **MCP tools** tab is where the MCP tools are edited (above), and **Expose to MCP**
turns a Workbench function into a tool. The TEM MCP server can also run any Workbench function through its
`list_workbench_functions` and `run_workbench_function` tools.

Functions you make with **New function** are saved in the data folder (`workbench/tem`, `workbench/sem`) and kept
across app updates. See the [Workbench recipe](cookbook/5-workbench.md).

The Workbench runs any Python you give it, without a login, so keep its port on `127.0.0.1`.

## How it is built

| Part | Code |
|---|---|
| Ports, defaults and checks | [`desktop/ports.mjs`](../desktop/ports.mjs) |
| One MCP server process per twin | [`desktop/twin-mcp.mjs`](../desktop/twin-mcp.mjs), launcher [`desktop/runtime/twin_mcp.py`](../desktop/runtime/twin_mcp.py) |
| MCP tools tab and Expose to MCP | `workbench/mcp_tools.py` in [`tem_twin3`](../vendor/talos-twin/tem_twin3/workbench/mcp_tools.py) and [`sem_twin`](../vendor/sem-twin/sem_twin/workbench/mcp_tools.py); the app restarts the MCP server after a save ([`desktop/mcp-tools-watch.mjs`](../desktop/mcp-tools-watch.mjs), [`desktop/tool-editor.mjs`](../desktop/tool-editor.mjs)) |
| Built-in servers in the assistant | `builtinMcpRows` and `pluginPatch` in [`desktop/plugins.mjs`](../desktop/plugins.mjs) |

`twin_mcp.py` loads your edited copy as `<package>.mcp_server`, so its relative imports work as in the original.
