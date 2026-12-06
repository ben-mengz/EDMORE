# 6. Control the twins through Tango

[Cookbook](README.md) · Previous: [5. The Python Workbench](5-workbench.md) · Next: [7. Give a plugin its own page](7-plugin-page.md)

[Tango Controls](https://www.tango-controls.org/) is the device layer many facilities use for their instruments. The
app has no Tango built in, but the twins speak the microscopes' own APIs (AutoScript for the TEM, the SmartSEM Remote
API for the SEM), so a Tango device written for the real instrument works on a twin by pointing it at `127.0.0.1`.
This recipe is a template you can copy: the twins as Tango devices, then two ways to give the assistant those
devices.

## Quick start: the one-click plugin

To just try it, install the ready-made plugin. It sets everything up by itself:

1. Control panel → **Plugins** → **Install Plugin**, choose the folder `docs/plugin-examples/tango-twins` of your
   copy of this repository, leave **Configuration (JSON)** empty (`{}`) and install. The assistant restarts.
2. Start both twins (**Twins & ports**, or the workspace's **Digital twin** button).
3. Ask the assistant, for example `Use tango_twin to grab a 512 pixel frame from the SEM.`

When the assistant starts, the plugin installs PyTango (from PyPI, so it needs the internet once; up to a minute) with
the app's own Python and uv into `<data folder>/plugins/tango-twins`, then starts the device server of
[step 1](#step-1-the-twins-as-tango-devices) in the background on `127.0.0.1:10010`. Calls take under a second.
It reads the twins' ports from **Twins & ports**. Uninstalling the plugin (or quitting the app) stops the server.

If a call says the device server stopped, start both twins and ask again. To remove PyTango as well, delete the
`plugins/tango-twins` folder in the data folder (macOS `~/Library/Application Support/Microscopy Hackathon 3`,
Windows `%APPDATA%\Microscopy Hackathon 3`).

The plugin has its own settings page: **Plugins** → **Installed** → **Open page: Tango**. There you choose how the
assistant reaches the devices (the `tango_twin` tool, the Tango MCP server of [A](#a-through-an-mcp-server), or both),
change the ports and device addresses, edit the device code and try a command. [Recipe 7](7-plugin-page.md) shows how
the page is built, so you can give your own plugin one.

The rest of this recipe builds the same thing by hand, so you can write devices and plugins of your own.

```mermaid
flowchart LR
  subgraph app[The app]
    assistant[Assistant]
    tem[TEM twin<br/>AutoScript :7524]
    sem[SEM twin<br/>EM API :8300]
  end
  devices[twin_devices.py<br/>Tango devices :10010]
  bridge[tango_mcp.py<br/>MCP :8010]
  plugin[tango-twins plugin]
  devices --> tem
  devices --> sem
  bridge --> devices
  assistant -- "A: MCP" --> bridge
  assistant -- "B: Cordis plugin" --> plugin --> devices
```

| | A. MCP server | B. Cordis plugin |
|---|---|---|
| You write | Python (a small MCP server) | JavaScript (a plugin) plus one Python helper |
| Added in the app | **MCP servers** → **+ Connect an MCP server** | **Plugins** → **Install Plugin** |
| Other harnesses can use it | Yes (Claude Code, Cursor, ...) | No, only this assistant |
| Tools the model sees | One per command and attribute (`mcp__tango__twin_sem_1_grab`, ...) | One tool, `tango_twin`, with a `device` and a `command` |
| Pictures | Shown in the conversation and in the Data panel | Shown on the tool's card and in the Data panel; also saved to a file whose path the model gets |

Use A unless the tool has to live inside the assistant (for example to check something before every call).

Everything below was run against the twins with the app open.

## What you need

Tango clients and servers need [PyTango](https://pytango.readthedocs.io/), which the app's Python does not have. Make
a Python environment of your own (Python 3.10 or newer). macOS and Linux (on macOS the command is usually `python3`):

```sh
python3 -m venv tango-env
tango-env/bin/pip install pytango==10.1.2 fastmcp pillow numpy
tango-env/bin/pip install "<data folder>/runtime/<id>/twin/wheels/"*.whl     # the AutoScript client, from the app
```

Windows PowerShell (`py` is the Python launcher; `python` works too if it is on your PATH):

```powershell
py -m venv tango-env
tango-env\Scripts\pip install pytango==10.1.2 fastmcp pillow numpy
tango-env\Scripts\pip install (Get-ChildItem "$env:APPDATA\Microscopy Hackathon 3\runtime\<id>\twin\wheels\*.whl").FullName
```

`<data folder>` is `~/Library/Application Support/Microscopy Hackathon 3` on macOS and
`%APPDATA%\Microscopy Hackathon 3` on Windows; `<id>` is the one folder under its `runtime`. **Twins & ports** shows
the app's Python, whose path contains both. The AutoScript wheels carry a Thermo Fisher licence: keep them in your group.
The SEM client is one file with no dependencies; point `PYTHONPATH` at the app's `runtime/<id>/sem` folder, or copy
`sem_twin/client.py` next to your script.

No Tango database is needed for this recipe: the device server below runs stand-alone and clients address it as
`tango://127.0.0.1:10010/twin/tem/1#dbase=no`. At a facility you register the same classes in your Tango database.

## Step 1: the twins as Tango devices

[`examples/tango/twin_devices.py`](examples/tango/twin_devices.py) has two PyTango device classes, each a thin wrapper
over the twin's API:

| Device | Class | Commands | Attributes |
|---|---|---|---|
| `twin/tem/1` | `TemTwin` (AutoScript) | `get_status`, `prepare_column`, `set_magnification`, `acquire_image` | `defocus` (m, read/write) |
| `twin/sem/1` | `SemTwin` (EM API) | `get_status`, `grab` | `working_distance` (m), `magnification` (both read/write) |

A command looks like this:

```python
class SemTwin(Device):
    def init_device(self):
        super().init_device()
        from sem_twin.client import EmApiCtrl
        self.lock = threading.Lock()
        self.sem = EmApiCtrl(SEM_HOST, SEM_PORT)          # 127.0.0.1:8300, the twin
        self.sem.InitialiseRemoting()
        self.set_state(DevState.ON)

    @attribute(dtype=float, unit="m", doc="working distance (focus)")
    def working_distance(self):
        with self.lock:
            return float(self.get("AP_WD"))

    @command(dtype_in=int, dtype_out=DevEncoded, doc_out="('png', image)")
    def grab(self, width):
        ...                                                  # Grab to a TIFF, return it as ('png', bytes)
```

Start it with the app open:

```sh
PYTHONPATH="<data folder>/runtime/<id>/sem" tango-env/bin/python twin_devices.py
```

```powershell
$env:PYTHONPATH = "$env:APPDATA\Microscopy Hackathon 3\runtime\<id>\sem"
tango-env\Scripts\python twin_devices.py
```

```text
Tango devices ready: tango://127.0.0.1:10010/twin/tem/1#dbase=no, tango://127.0.0.1:10010/twin/sem/1#dbase=no
```

Any Tango client can now drive the twins, for example:

```python
import tango
tem = tango.DeviceProxy("tango://127.0.0.1:10010/twin/tem/1#dbase=no")
sem = tango.DeviceProxy("tango://127.0.0.1:10010/twin/sem/1#dbase=no")
print(tem.prepare_column())          # valves Opened, beam blanked False
tem.defocus = -5e-8
print(tem.set_magnification(74000))  # SA 74000 x
fmt, data = tem.acquire_image(512)   # ('png', 120 kB), BM-Ceta camera
print(sem.get_status())              # {"AP_MAG": 1137.0, "AP_WD": 0.0054073, "AP_MANUALKV": 5000.0, "DP_DETECTOR_TYPE": "InLens"}
```

![TEM image from the TEM twin's BM-Ceta camera, through its Tango device](images/tango-tem-image.png)

## A. Through an MCP server

[`examples/tango/tango_mcp.py`](examples/tango/tango_mcp.py) turns every command of each device into an MCP tool, and
every attribute into a read tool (and a write tool when writable). A command that returns `('png', bytes)` comes back
as a picture. It is the idea of asyncroscopy's `run_mcp.py`, cut down to one file.

```sh
tango-env/bin/python tango_mcp.py --port 8010 \
  "tango://127.0.0.1:10010/twin/tem/1#dbase=no" "tango://127.0.0.1:10010/twin/sem/1#dbase=no"
```

```powershell
tango-env\Scripts\python tango_mcp.py --port 8010 `
  "tango://127.0.0.1:10010/twin/tem/1#dbase=no" "tango://127.0.0.1:10010/twin/sem/1#dbase=no"
```

Then in the app: control panel → **MCP servers** → **+ Connect an MCP server**, name `tango`, transport HTTP, URL
`http://127.0.0.1:8010/mcp`, **Save**. The assistant restarts and **Check Connections** shows 12 tools:

![The tango MCP server next to the two built-in ones](images/tango-mcp-servers.png)

```text
twin_tem_1_acquire_image          {"value": integer}   twin_sem_1_get_status
twin_tem_1_get_status                                  twin_sem_1_grab              {"value": integer}
twin_tem_1_prepare_column                              twin_sem_1_read_working_distance
twin_tem_1_set_magnification      {"value": number}    twin_sem_1_write_working_distance {"value": number}
twin_tem_1_read_defocus                            twin_sem_1_read_magnification
twin_tem_1_write_defocus   {"value": number}       twin_sem_1_write_magnification    {"value": number}
```

Tested calls through MCP:

```text
twin_tem_1_prepare_column {}                -> valves Opened, beam blanked False
twin_tem_1_write_defocus {"value": -6e-08}  -> -6e-8
twin_tem_1_set_magnification {"value": 74000} -> SA 74000 x
twin_tem_1_acquire_image {"value": 512}     -> <image image/png>
twin_sem_1_write_magnification {"value": 20000} -> 20000.0
twin_sem_1_grab {"value": 512}              -> <image image/png>
```

In the workspace the server appears in the conversation's **MCP servers** list, with its own check box. Ask for
example `Use the tango tools to set the SEM to 20 kx and grab a frame.` A tool from this server shows `tango` on its
card:

![The assistant reads the SEM magnification with the tango MCP tool twin_sem_1_read_magnification](images/tango-mcp-tool-card.png)

The same server works in Claude Code: `claude mcp add --transport http tango http://127.0.0.1:8010/mcp`.

## B. Through a Cordis plugin

[`docs/plugin-examples/tango-twins`](../plugin-examples/tango-twins) adds one tool, `tango_twin`, to the assistant.
It is the plugin of the [quick start](#quick-start-the-one-click-plugin). Node has no Tango client, so each call runs
[`tango_call.py`](../plugin-examples/tango-twins/tango_call.py) with a Python that has PyTango. With an empty
configuration it uses the app's Python and starts its own device server; with `"python"` set it uses your Python and
your running `twin_devices.py`, as below.

**`index.js`** (shortened):

```js
import { spawn } from 'node:child_process'
import { defineTool } from '@deepseek-ai/dsh-tools'

export const name = 'tango-twins'          // the plugin's name
export const inject = ['tools']            // the services it needs

export function apply(ctx, config = {}) {  // called once when the assistant starts; config is the install JSON
  const devices = { tem: 'tango://127.0.0.1:10010/twin/tem/1#dbase=no', sem: 'tango://127.0.0.1:10010/twin/sem/1#dbase=no', ...config.devices }
  ctx.tools.register(defineTool({
    name: 'tango_twin',
    description: 'Drive the digital twins through their Tango devices (tem, sem). ...',
    parameters: {
      device: { type: 'string', enum: Object.keys(devices) },
      command: { type: 'string', description: 'Tango command, for example get_status, prepare_column, acquire_image, grab' },
      attribute: { type: 'string', description: 'Tango attribute, for example defocus, working_distance' },
      value: { type: 'json', description: 'argument of the command, or the value to write' },
    },
    output: { schema: { type: 'json' }, render: (_args, value) => [{ type: 'text', text: JSON.stringify(value, null, 2) }] },
    async execute(args) {
      return tangoCall({ device: devices[args.device], command: args.command, attribute: args.attribute, value: args.value }, config)
    },
  }))
}
```

Try it before installing (needs `twin_devices.py` running):

```sh
cd docs/plugin-examples/tango-twins
npm install --no-save @deepseek-ai/dsh-tools@0.2.1-rc.5
PYTHON=~/tango-env/bin/python node try.mjs
```

```powershell
cd docs\plugin-examples\tango-twins
npm install --no-save @deepseek-ai/dsh-tools@0.2.1-rc.5
$env:PYTHON = "$HOME\tango-env\Scripts\python.exe"; node try.mjs
```

`npm install` may report vulnerabilities in the package's dependencies; for this local try-out you can ignore them.

```text
{"device":"tem"} -> {"commands":["acquire_image","get_status","prepare_column","set_magnification"],"attributes":["defocus"]}
{"device":"tem","command":"prepare_column"} -> "valves Opened, beam blanked False"
{"device":"tem","attribute":"defocus","value":-5e-8} -> -5e-8
{"device":"tem","command":"set_magnification","value":74000} -> "SA 74000 x"
{"device":"tem","command":"acquire_image","value":512} -> {"image":"/tmp/tango-acquire_image-1796293664590.png","bytes":120334}
{"device":"sem","command":"get_status"} -> {"AP_MAG":1137,"AP_WD":0.0054073,"AP_MANUALKV":5000,"DP_DETECTOR_TYPE":"InLens"}
{"device":"sem","attribute":"working_distance"} -> 0.0054073
{"device":"sem","command":"grab","value":512} -> {"image":"/tmp/tango-grab-1796293665616.png","bytes":160452}
```

Install it with your own Python: control panel → **Plugins** → **Install Plugin**, the folder
`docs/plugin-examples/tango-twins`, and under **Configuration (JSON)** (on Windows for example
`"C:\\Users\\you\\tango-env\\Scripts\\python.exe"`; JSON needs double backslashes):

```json
{ "python": "/Users/you/tango-env/bin/python", "imageFolder": "/Users/you/Pictures/twins" }
```

Without `"python"` it is the one-click plugin. Other keys: `"mode"` (`"tool"`, `"mcp"` or `"both"`, default `"tool"`),
`"tangoPort"` (default 10010), `"mcpPort"` (default 8010) and `"devices"` (Tango addresses by name, default `tem` and
`sem`). The settings page saves its own settings over these.

The Tango port is 10010, not Tango's usual 10000, because other programs often hold 10000 (on Windows, Baidu
Netdisk does). If the port is taken anyway, the device server says `Port ... is already in use by another program`:
choose another Tango port on the plugin's page. Addresses on `127.0.0.1` follow the new port.

After the assistant restarts, workspace **Settings → Tools** lists `tango_twin`. Asked
`Use tango_twin to get the status of the tem device.`, the assistant makes one `tango_twin` call:

![The assistant reads the TEM status through the tango_twin plugin tool](images/tango-tool-card.png)

Tested from the installed copy:
`{"device": "sem", "command": "grab", "value": 512}` returned `{"image": ".../tango-grab-1796219427564.png", "bytes": 161154}`.
In the app the picture also shows on the tool's card and in the Data panel: `index.js` adds the PNG to the result as
an image block (`withPicture`), and the model still gets only the text.

Errors come back as one readable line the model can act on. `tango_call.py` checks the call before sending it: an
unknown command lists the device's commands, a missing value says what the command needs, and a number sent as text
(`"512"`) is turned into a number. For example:

```text
{"device":"sem","command":"acquire_image","value":512} -> twin/sem/1 has no command acquire_image. Its commands: get_status, grab
{"device":"sem","command":"grab"}                       -> grab needs a value: frame width in pixels (height is 3/4 of it)
```

Errors from the device itself come back as the device's own message, not PyTango's long error dump.

## Writing a Cordis plugin

A plugin is an npm package (a folder with `package.json` is enough) whose main module exports three things:

| Export | What |
|---|---|
| `name` | The plugin's name |
| `inject` | The services it uses, for example `['tools']` |
| `apply(ctx, config)` | Called when the assistant starts. `config` is the JSON given at install. Register tools with `ctx.tools.register(defineTool({...}))` |

A tool has a `name`, a `description` (the model reads only this to decide when to call it), `parameters` (types
`string`, `number`, `integer`, `boolean`, `array`, `object` or `json`), an `output` and an `async execute(args)` that
returns the result. Throwing an error reports it to the model. Declare `@deepseek-ai/dsh-tools` as a peer dependency;
the assistant provides it.

Besides tools, a plugin can listen to events (`tools/pre-execute` to refuse a call, `tools/result` to log every
result) and set policies. See [Developing Cordis plugins](../cordis-plugins.md), the smallest example
[`hello-tool`](../plugin-examples/hello-tool), and [recipe 4](4-plugins.md) for a plugin that needs no Python.

## The TEM twin's asyncroscopy tools

You do not need Tango to use [asyncroscopy](https://github.com/pycroscopy/asyncroscopy)'s tool vocabulary: the
TEM MCP server can offer the commands of asyncroscopy's AutoScript microscope device under the same names,
`AutoScriptMicroscope_get_parameters`, `_acquire_camera_image`, `_set_defocus`, `_auto_focus`, `_get_stage`,
`_move_stage` and the rest, with the same SI units, and its STEM commands `_set_scan_settings`, `_set_fov`, `_get_fov`,
`_acquire_scanned_image` and `_place_beam` (19 tools). A prompt or skill written for asyncroscopy's TEM commands works
with the server name changed. Tested on the twin:

They are **off in the app's built-in server**: with them and the SEM twin's tools (about 55 in all), the default
model (HU llm3) wrote broken tool calls and answered without using any tool. Turn them on in either way:

- **Edit MCP tools** on the TEM card (the Workbench's MCP tools tab): in your copy of `mcp_server.py`, set `"asyncroscopy": True` in `CONFIG` (near the top) and
  save. The assistant then sees them too, so prefer this with a model that handles many tools.
- Your own server, for another client: `"<the app's python>" -m tem_twin3.mcp_server --asyncroscopy --transport http
  --http-port 8010 --start-twin no` (run it in the twin's folder, see **Twins & ports**), and connect
  `http://127.0.0.1:8010/mcp`.

```text
AutoScriptMicroscope_set_defocus {"defocus": -5e-08}   -> {"defocus": -5e-8}
AutoScriptMicroscope_auto_focus {}                      -> {"defocus_before": -5e-8, "defocus_after": 1.8e-6}
AutoScriptMicroscope_acquire_camera_image {"imsize": 1024, "exposure_time": 0.2} -> metadata + 1 picture
AutoScriptMicroscope_set_fov {"fov": 2e-07}             -> {"fov": 2e-7}            (in STEM, after stem_mode)
AutoScriptMicroscope_acquire_scanned_image {}           -> {"detectors": ["HAADF"], "imsize": 512, ...} + 1 picture
```

## Tips

- The twins' ports listen on `127.0.0.1` only, so run the Tango device server on the same computer as the app.
- Keep the device server thin: one Tango command per microscope action, SI units, a lock around the API client. On a
  Talos PC, `TemTwin` runs unchanged with `TEM_HOST`/`TEM_PORT` pointing at the AutoScript server. On a GeminiSEM PC,
  replace `EmApiCtrl(...)` with `win32com.client.Dispatch("CZ.EMApiCtrl.1")`; the Get, Set and Grab calls are the same.
- To use asyncroscopy itself, start its stack from its `configs/Spectra300.yaml` with `hardware_host: 127.0.0.1` and
  `hardware_port: 7524`, so its AutoScript device drives the TEM twin, and connect its `run_mcp.py` server as in A.
  This needs asyncroscopy's own setup (Tango database, Tiled); it was not run for this recipe.
