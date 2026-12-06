# 8. Build your own plugin, step by step

[Cookbook](README.md) · Previous: [7. Give a plugin its own page](7-plugin-page.md) · Next: [9. Free lens control of the TEM twin](9-free-lens-control.md)

This recipe takes apart the Tango plugin of [recipe 6](6-tango.md),
[`docs/plugin-examples/tango-twins`](../plugin-examples/tango-twins), file by file, so you can build a plugin like
it for your own instrument or code. By the end your plugin will:

- give the assistant a tool written in JavaScript that calls your Python code,
- install the Python packages it needs and run your Python in the background,
- optionally offer the same code as an MCP server,
- read its settings from the install configuration and from its own settings page.

[Recipe 4](4-plugins.md) is the smallest plugin (one tool, no Python). Start there if you have never installed one.
Here you build up to the full Tango plugin one step at a time.

## The files

| File | Language | What it does |
|---|---|---|
| [`package.json`](../plugin-examples/tango-twins/package.json) | JSON | Names the plugin, its main module, the files to install and its page |
| [`index.js`](../plugin-examples/tango-twins/index.js) | JavaScript | The plugin: registers the tool, starts and stops the Python processes, serves the page |
| [`settings.js`](../plugin-examples/tango-twins/settings.js) | JavaScript | Reads and checks the settings |
| [`twin_devices.py`](../plugin-examples/tango-twins/twin_devices.py) | Python | Your code: the twins as Tango devices |
| [`tango_server.py`](../plugin-examples/tango-twins/tango_server.py) | Python | Runs `twin_devices.py` as a background server |
| [`tango_call.py`](../plugin-examples/tango-twins/tango_call.py) | Python | Makes one call for the tool: JSON in, JSON out |
| [`tango_mcp.py`](../plugin-examples/tango-twins/tango_mcp.py) | Python | The same devices as an MCP server, one tool per command |
| [`page/`](../plugin-examples/tango-twins/page) | HTML, JavaScript | The settings page ([recipe 7](7-plugin-page.md)) |
| [`try.mjs`](../plugin-examples/tango-twins/try.mjs) | JavaScript | Tries the tool without the app |

```mermaid
flowchart LR
  model[Assistant] -- tango_twin --> index[index.js]
  index -- "JSON on stdin" --> call[tango_call.py]
  call --> server[tango_server.py<br/>runs twin_devices.py]
  index -- starts, stops --> server
  index -- "starts (MCP way)" --> mcp[tango_mcp.py]
  model -- "mcp__tango__…" --> mcp --> server
  server --> twins[TEM and SEM twins]
```

## Step 1. Write the Python code you want to call

Start with the code that does the work, and make it run on its own before any plugin exists. In the Tango plugin
that is [`twin_devices.py`](../plugin-examples/tango-twins/twin_devices.py): two Tango devices, each a thin wrapper
over a twin's own API. Every microscope action is one method:

```python
class SemTwin(Device):
    @command(dtype_in=int, doc_in="frame width in pixels (height is 3/4 of it)", dtype_out=DevEncoded, doc_out="('png', image)")
    def grab(self, width):
        ...

DEVICES = [("twin/tem/1", TemTwin), ("twin/sem/1", SemTwin)]
```

Rules that make the next steps easy:

- One method per action, with SI units and a short `doc_in` that says what the argument is. The plugin shows these
  texts to the model.
- Return text (JSON) or a picture as `('png', bytes)`. The plugin turns a picture into a file and an image block.
- Read hosts and ports from environment variables (`TEM_PORT`, `SEM_PORT`), so the plugin can point it at the
  ports set under **Twins & ports**.

Check it by hand as in [recipe 6, step 1](6-tango.md#step-1-the-twins-as-tango-devices).

## Step 2. A small Python script for one call

Node cannot call PyTango, so the plugin runs [`tango_call.py`](../plugin-examples/tango-twins/tango_call.py) once per
tool call. It reads one JSON request on stdin and prints one JSON answer:

```text
stdin:  {"device": "tango://127.0.0.1:10010/twin/sem/1#dbase=no", "command": "grab", "value": 512}
stdout: {"result": {"image": "/tmp/tango-grab-1796293665616.png", "bytes": 160452}}
   or:  {"error": "grab needs a value: frame width in pixels (height is 3/4 of it)"}
```

Make every failure an `{"error": …}` line the model can act on. Models often call a command that does not exist,
leave out a value or send `"512"` for `512`. So `tango_call.py` checks the call first: it lists the device's
commands for an unknown one, says what value is missing, turns number strings into numbers, and returns the device's
own error text instead of PyTango's long dump. Use the same pattern for any Python a plugin calls.

## Step 3. package.json

```json
{
  "name": "hackathon-tango-twins",
  "version": "0.3.0",
  "type": "module",
  "main": "index.js",
  "exports": { ".": "./index.js" },
  "files": ["index.js", "page", "settings.js", "tango_call.py", "tango_mcp.py", "tango_server.py", "twin_devices.py"],
  "edmore": { "page": { "title": "Tango", "path": "/plugins/tango-twins/" } },
  "peerDependencies": {
    "@deepseek-ai/dsh-tools": "0.2.1-rc.5",
    "@deepseek-ai/dsh-mcp-client": "0.2.1-rc.5"
  }
}
```

| Field | Why |
|---|---|
| `type`, `main`, `exports` | The plugin is an ES module; the app imports `index.js` |
| `files` | Only these are installed. **List your Python files and the `page` folder here**, or the installed plugin will not have them |
| `edmore.page` | Optional: the control panel shows **Open page: Tango** ([recipe 7](7-plugin-page.md)) |
| `peerDependencies` | The assistant provides `dsh-tools` (for `defineTool`) and `dsh-mcp-client` (only needed for the MCP way). Do not bundle them |

## Step 4. index.js: the tool

The main module exports `name`, `inject` and `apply`:

```js
import { defineTool } from '@deepseek-ai/dsh-tools'

export const name = 'tango-twins'
export const inject = ['tools', 'webServer']     // webServer only for the page

export function apply(ctx, config = {}) {
  // called when the assistant starts; config is the JSON given at install
  ctx.tools.register(tangoTool(settings.devices, call))
}
```

The tool itself ([`index.js`](../plugin-examples/tango-twins/index.js), `tangoTool`):

```js
defineTool({
  name: 'tango_twin',
  description: 'Drive the digital twins through their Tango devices (tem: TEM twin, sem: SEM twin). Without command '
    + 'or attribute: list what the device offers. With command: run it (value is its argument). ... Pictures: sem grab '
    + 'with value 512 (frame width), tem acquire_image with value 512 ...',
  parameters: {
    device: { type: 'string', enum: Object.keys(devices), description: 'which device' },
    command: { type: 'string', description: 'Tango command. sem: get_status, grab. tem: get_status, prepare_column, ...' },
    attribute: { type: 'string', description: 'Tango attribute, for example defocus, working_distance, magnification' },
    value: { type: 'json', description: 'argument of the command, or the value to write' },
  },
  output: { schema: { type: 'json' }, render: (_args, value) => [{ type: 'text', text: JSON.stringify(withoutPicture(value), null, 2) }] },
  async execute(args) { return withPicture(await call(args), args) },
})
```

- **The description is all the model reads** to decide when and how to call the tool. Name the devices, the
  commands and the values that work (`grab` with `512`). A short list of examples helps small models most.
- **One tool with a `device` and a `command`** keeps the tool list short. Long tool lists make some models (HU llm3)
  stop calling tools at all; one flexible tool avoids that.
- **`execute` runs the Python**: `call(args)` turns the device name into its Tango address and runs `tango_call.py`
  with the request on stdin (`tangoCall` in `index.js`). If the answer has an `error`, it throws, and the error text
  goes to the model.
- **Pictures**: `withPicture` reads the PNG the Python saved and adds it to the result as an MCP-style image block,
  `{ type: 'image', data: <base64>, mimeType: 'image/png' }`, plus a text block with the call. The app then shows
  the picture on the tool's card and keeps it in the Data panel. `render` (with `withoutPicture`) gives the model the
  text only, so the picture does not fill its context; it can open the file with `read_image` if it needs to look.

  Any tool's pictures reach the Data panel, from a plugin or from any MCP server, without the tool doing anything
  special. The assistant keeps image blocks, embedded image resources, `data:image/...;base64,` strings and bare
  base64 PNG, JPEG, WebP or GIF anywhere in the text or JSON, and absolute paths of picture files the tool wrote
  (`client/packages/backend/src/tool-pictures.ts`, at most 8 pictures of 20 MB per call). They also show on the tool's card.
  An image block is still the best form: a model that reads images then sees the picture too.

## Step 5. Settings: install configuration and your own checks

`apply` gets `config`, the JSON the user typed under **Configuration (JSON)** at install. The Tango plugin also reads
a `settings.json` that its page saves. [`settings.js`](../plugin-examples/tango-twins/settings.js) merges the two and
checks every value, with a message a user can fix:

```js
export function settingsFrom(config = {}, saved = {}) {
  const value = { ...config, ...saved }
  // ports are whole numbers from 1024 to 65535, the two ports differ, mode is tool, mcp or both,
  // device names are short lower-case words, addresses start with tango:// ...
  return { mode, tangoPort, mcpPort, devices, python: value.python || '', imageFolder: value.imageFolder || '' }
}
```

Keep this in its own file without imports from the app, so the page's code and your tests can use it too. Give
every setting a default, so the plugin works with an empty configuration (`{}`).

## Step 6. Python packages and background processes

The app tells every plugin where things are through environment variables:

| Variable | What |
|---|---|
| `EDMORE_PYTHON` | The app's Python (numpy, Pillow, fastmcp, the AutoScript client, `sem_twin`) |
| `EDMORE_UV` | The app's [uv](https://docs.astral.sh/uv/), to install packages |
| `EDMORE_DATA_DIR` | The data folder; keep your plugin's files in `plugins/<your plugin>/` there |

`appSetup()` in `index.js` reads them. `TangoServer` then does what most plugins with Python need:

1. **Install packages once**, into the plugin's own folder, not into the app's Python:

   ```js
   await run(uv, ['pip', 'install', '--python', python, '--target', site, '--no-deps', 'pytango==10.1.2', 'psutil==7.2.2'])
   ```

   and put that folder on `PYTHONPATH` for every Python it starts. A marker file (`installed.json`) records the
   Python it was installed for, so an app update (a new Python) installs again. Pin exact versions.
2. **Start the background process** with `spawn(python, ['-u', 'tango_server.py'])`, passing ports as environment
   variables, and wait until its output says it is ready (`Tango devices ready`), with a timeout.
3. **Stop it when the plugin goes.** Register the stop with `ctx.effect`, which runs it when the plugin is switched
   off, uninstalled or the assistant restarts:

   ```js
   ctx.effect?.(() => () => { unregisterTool?.(); mcpClient?.dispose?.(); void server?.stop() }, 'tango-twins.server')
   ```

   Also make the Python leave when its stdin closes ([`tango_server.py`](../plugin-examples/tango-twins/tango_server.py)
   reads stdin in a thread and exits at the end), so it never outlives the assistant, even after a crash.
4. **Keep the output.** The server's last lines go to `plugins/tango-twins/server.log` and to the page, so a user can
   see why it did not start.

Start the server in the background when the plugin loads, so the first tool call does not wait for it.

## Step 7. Offer the same code as an MCP server (optional)

[`tango_mcp.py`](../plugin-examples/tango-twins/tango_mcp.py) turns every command and attribute of a Tango device
into one MCP tool (`twin_sem_1_grab`, …) with [FastMCP](https://gofastmcp.com/). Other harnesses (Claude Code,
Cursor) can use it directly ([recipe 6, A](6-tango.md#a-through-an-mcp-server)). The plugin can also connect the
assistant to it, by loading the app's own MCP client as a child plugin:

```js
const client = await import('@deepseek-ai/dsh-mcp-client')
mcpClient = ctx.plugin(client, { serverName: 'tango', transport: 'streamable-http', url: `http://127.0.0.1:${settings.mcpPort}/mcp` })
// mcpClient.dispose() disconnects it and removes its tools
```

Its tools appear as `mcp__tango__twin_sem_1_grab` and so on. The `mode` setting chooses the tool, the MCP server or
both; `use()` in `index.js` switches between them without restarting the assistant.

## Step 8. A settings page (optional)

Add `'webServer'` to `inject`, register a route under `/plugins/<your plugin>`, serve an HTML page and a small JSON
API from it, and name the page in `package.json`. [Recipe 7](7-plugin-page.md) explains each piece and how to keep
the page safe from other web sites.

## Step 9. Try it, install it, change it

1. **Without the app's assistant**: [`try.mjs`](../plugin-examples/tango-twins/try.mjs) gives `apply` a fake `ctx`
   that collects the registered tool, then calls `tool.execute` with a list of arguments:

   ```sh
   cd docs/plugin-examples/tango-twins
   npm install --no-save @deepseek-ai/dsh-tools@0.2.1-rc.5
   PYTHON=~/tango-env/bin/python node try.mjs
   ```

   Write one for your plugin: it finds most mistakes in seconds.
2. **Install**: control panel → **Plugins** → **Install Plugin**, choose your folder, give the configuration JSON
   (or `{}`), **Install Plugin**. The assistant restarts. Workspace **Settings → Tools** lists your tool.
3. **Ask** the assistant to use it, naming the tool the first time:
   `Use tango_twin to grab a 512 pixel frame from the SEM.`
4. **Change it**: the app copies the folder at install, so after editing, install it again from the same folder.

## Make it your own

To wrap your own instrument or code, copy `docs/plugin-examples/tango-twins` and change, in this order:

1. `twin_devices.py`: your devices (or replace it and `tango_server.py` with any Python server of yours).
2. `tango_call.py`: how one call reaches your code; keep the JSON in, JSON out and the readable errors.
3. `index.js`: `name`, the tool's `name`, `description` and `parameters`, and the `packages` list.
4. `settings.js`: your settings and their checks.
5. `package.json`: `name`, `files`, and `edmore.page` (or remove it, and `'webServer'` from `inject`).

## Tips

- The tool does not appear: the plugin is switched off in **Installed**, or `apply` threw. Open **Process Logs** in the
  control panel to see the error, and run `try.mjs`.
- A Python file is missing after install: add it to `"files"` in `package.json`.
- The model calls the tool with wrong arguments: make the description say exactly which commands and values work,
  and make the errors list the right ones. Both are what the model reads.
- The model stops calling tools: too many tools are on. Turn off MCP servers you do not need in the workspace, or
  offer one tool with a `command` parameter as here.
- See also: [Developing Cordis plugins](../cordis-plugins.md) for events (`tools/pre-execute`, `tools/result`) and
  policies, and the smallest plugin, [`hello-tool`](../plugin-examples/hello-tool).
