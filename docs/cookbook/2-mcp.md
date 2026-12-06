# 2. Use the MCP servers

[Cookbook](README.md) · Previous: [1. Drive the digital twins from Python](1-digital-twins.md) · Next: [3. Import a skill](3-skills.md)

Each twin has its own MCP server, started with the twin. The assistant in the app uses both, and any other MCP client
on this computer can use them too: Claude Code, Cursor, Codex, your own agent, or a Python script. The servers need no
token and listen on `127.0.0.1` only.

| Server | URL | Tools |
|---|---|---|
| `tem_twin` | `http://127.0.0.1:8000/mcp` | 22: `microscope_status`, `acquire_image`, `stem_mode`, `acquire_stem`, `eds_spectrum`, `set_optics`, `move_stage`, `beam_control`, `specimen_holder`, `run_auto_function` (autofocus only; no auto alignment), `run_workbench_function`, ... (asyncroscopy's 19 `AutoScriptMicroscope_*` tools are off; [recipe 6](6-tango.md#the-tem-twins-asyncroscopy-tools)) |
| `sem_twin` | `http://127.0.0.1:8001/mcp` | 15: `microscope_status`, `acquire_image`, `set_imaging`, `set_beam`, `move_stage`, `auto_function`, `align`, `list_parameters`, ... |

Both use streamable HTTP. Tools return JSON text, and pictures as PNG images. Every tool of both servers, with all
its arguments, is in [the MCP tool reference](reference/mcp-tools.md).

## In the app's assistant

Nothing to set up. Control panel → **MCP servers** lists `tem_twin` and `sem_twin` as **Built in**, each with an on/off
switch. **Check Connections** shows how many tools the assistant sees from each. To the model the tools are named
`mcp__tem_twin__acquire_image`, `mcp__sem_twin__auto_function`, and so on; the workspace lists them under
**Settings → Tools**.

**+ Connect an MCP server** on the same page adds any other server (an HTTP URL, or a command the app starts), with its
own switch.

**Per conversation:** in the workspace, the left column's **MCP servers** list has a check box for each server. Untick
one and the assistant stops using its tools in this conversation only; other conversations keep all servers. The
switch in the control panel turns a server off everywhere.

## In Claude Code

```sh
claude mcp add --transport http tem_twin http://127.0.0.1:8000/mcp
claude mcp add --transport http sem_twin http://127.0.0.1:8001/mcp
claude mcp list
```

Tested output of `claude mcp list` with the app open:

```text
tem_twin: http://127.0.0.1:8000/mcp (HTTP) - √ Connected
sem_twin: http://127.0.0.1:8001/mcp (HTTP) - √ Connected
```

Then ask Claude Code, for example, *"Use sem_twin to take an SEM image and tell me the magnification and working
distance."* Control panel → **Twins & ports** shows these commands with your ports, with a **Copy** button.

## In Cursor and other clients

Clients that take an `mcpServers` JSON config:

```json
{
  "mcpServers": {
    "tem_twin": { "url": "http://127.0.0.1:8000/mcp" },
    "sem_twin": { "url": "http://127.0.0.1:8001/mcp" }
  }
}
```

Codex, Claude Desktop and others have their own way to add an HTTP MCP server; give them the same two URLs.

## From Python: an autofocus through MCP

[`examples/mcp_tour.py`](examples/mcp_tour.py) does what an agent would: it lists both servers' tools, reads the TEM,
then defocuses the SEM on purpose, takes a picture, runs the SEM autofocus and takes another picture. It needs
`fastmcp`, which [the app's Python](README.md#two-things-every-recipe-uses) has.

```python
from fastmcp import Client

async with Client("http://127.0.0.1:8001/mcp") as sem:
    await sem.call_tool("set_imaging", {"magnification": 100000})
    await sem.call_tool("set_imaging", {"focus_change_um": 40})
    picture = await sem.call_tool("acquire_image", {"store": 1})        # JSON text + PNG image
    result = await sem.call_tool("auto_function", {"kind": "focus"})
    print(result.structured_content)                                    # WD before and after
```

Output:

```text
TEM MCP server: 22 tools: microscope_status, list_magnifications, acquire_image, stem_mode, ...
SEM MCP server: 15 tools: microscope_status, smartsem_get, list_parameters, acquire_image, ...

TEM: SA 58000 x | beam blanked: False | column valves: Opened

SEM: defocus by 40 um at 100 kx, then autofocus
  before: WD 5.4473 mm
  saved sem_before_autofocus.png
  autofocus moved WD from 5.4473 to 5.4085 mm
  after:  WD 5.4085 mm
  saved sem_after_autofocus.png
  magnification restored to 20000 x
```

![Before and after the SEM autofocus, called through MCP](images/sem-autofocus-before-after.png)

## Run your own Workbench function through MCP

The TEM server's `run_workbench_function` runs any TEM Workbench function, including the ones you write in
[recipe 5](5-workbench.md). So a function you write there is also something the assistant can call. Tested with the
cookbook's defocus-contrast function:

```python
await tem.call_tool("run_workbench_function",
                    {"id": "tem_defocus_contrast.defocus_contrast", "params": {"span_nm": 2000, "steps": 5}})
```

```text
{"function": "Defocus contrast curve (cookbook)",
 "tables": [{"title": "result", "rows": [{"name": "most_contrast_at_nm", "value": 1000.0}, ...]}],
 "plots": [{"title": "Contrast against defocus", "x": [-1000.0, -500.0, 0.0, 500.0, 1000.0], ...}], ...}
```

`list_workbench_functions` gives the ids.

## Change the tools the assistant gets

There are two ways, both in the twin's [Python Workbench](5-workbench.md):

- **A Workbench function as a tool, without touching the MCP code:** tick **Expose to MCP** on the function. See
  [recipe 5](5-workbench.md#let-the-assistant-run-your-function).
- **Change the MCP tool code itself.** The tools are plain Python in each twin's `mcp_server.py`. **Edit MCP tools** on
  the twin's card opens the Workbench's **MCP tools** tab with that code:

1. Add or change a function decorated with `@mcp.tool`. Its docstring is what the model reads.
2. **Save** (`Ctrl+S`, on macOS `Cmd+S`). The syntax is checked first; then the app restarts that twin's MCP server
   and the message above the code says whether it started. The twin keeps running.
3. On the right, under **Try a tool**, pick the tool, edit the arguments, and **Run**. The call goes through the MCP
   server, so the twin really does it. `print()` output appears under **MCP server output**.

A tested example, a new TEM tool that moves the stage:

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

Running it with `{"dx_um": 2.5}` returned `{"x_um_before": 0.346, "x_um_after": 2.846}`.

Your copy is saved in the data folder (`tools/tem_mcp_server.py`); **Use the twin's code** removes it. See
[Edit the MCP tools](../twins-ports-and-tools.md#edit-the-mcp-tools) for details.

## Next

- [3. Import a skill](3-skills.md): tell the assistant how to combine these tools
