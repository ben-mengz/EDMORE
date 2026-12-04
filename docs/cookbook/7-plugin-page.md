# 7. Give a plugin its own page

[Cookbook](README.md) · Previous: [6. Control the twins through Tango](6-tango.md) · Next: [8. Build your own plugin, step by step](8-build-a-plugin.md)

A plugin can bring a settings page of its own. The page is a small web page that the plugin serves from the
assistant's web server, and the control panel opens it in a window with an **Open page** button next to the plugin.
The page talks only to its own plugin, so the plugin decides what can be set there.

The worked example is the Tango plugin of [recipe 6](6-tango.md),
[`docs/plugin-examples/tango-twins`](../plugin-examples/tango-twins). Its page sets how the assistant reaches the
Tango devices (the `tango_twin` tool, the Tango MCP server, or both), the ports and device addresses, lets you edit the
device code (`twin_devices.py`), and runs a command to try it.

## Try it

1. Install the plugin: control panel → **Plugins** → **Install Plugin** → **Choose folder or .tgz**, the folder
   `docs/plugin-examples/tango-twins`, **Install Plugin**. The assistant restarts.
2. In the **Installed** list, the plugin's row has **Open page: Tango**. Click it.
3. Under **How the assistant reaches them**, choose **Both** and **Save**. After a few seconds **Devices** shows
   `ready`, and workspace **Settings → Tools** lists `tango_twin` and the MCP tools `mcp__tango__twin_tem_1_…`.

   ![The Tango page on Windows: devices ready on port 10010, and the choice of plugin tool, MCP server or both](images/tango-page.png)

4. Under **Try a command**: **List**, choose `get_status (command)`, **Run**. The TEM twin's status comes back as JSON:

   ![Try a command: get_status on the tem device](images/tango-try-command.png)

5. Under **Device code**, add a command to `TemTwin`, for example

   ```python
       @command(dtype_out=str)
       def hello(self):
           return "hello from the TEM twin"
   ```

   then **Save & restart devices**. **List** now shows `hello`, and the MCP server has a new tool
   `mcp__tango__twin_tem_1_hello`. **Back to the original** throws your copy away.

The page is also at `http://127.0.0.1:7480/plugins/tango-twins/` in any browser on this computer.

## The three pieces

### 1. package.json names the page

```json
"edmore": {
  "page": { "title": "Tango", "path": "/plugins/tango-twins/" }
}
```

The control panel reads this from the installed package and shows **Open page: Tango**. The path must start with
`/plugins/`; it is the address on the assistant's web server (port `7480` by default) where the plugin serves the page.

### 2. The plugin serves the page

A plugin that injects `webServer` can register its own routes on the assistant's web server. The Tango plugin does it
in the last lines of [`index.js`](../plugin-examples/tango-twins/index.js):

```js
export const inject = ['tools', 'webServer']

export function apply(ctx, config) {
  // ... the tool and the device server ...
  const page = settingsPage({ setup, original: originalDevices, read, save, restart, call, python })
  ctx.effect(() => ctx.webServer.register({ kind: 'prefix', path: '/plugins/tango-twins', handler: page }), 'tango-twins.page')
}
```

`register` returns a function that removes the route, so `ctx.effect` removes it again when the plugin is switched
off or uninstalled. `kind: 'prefix'` hands every address under the path to one handler, an ordinary Node
`(req, res)` function. [`page/routes.js`](../plugin-examples/tango-twins/page/routes.js) is that handler. It serves
the page's three files and a small JSON API:

| Request | Does |
|---|---|
| `GET /plugins/tango-twins/` | `page/index.html` (and `page.js`, `page.css` next to it) |
| `GET  …/api/state` | settings, the devices' status and output, the device code |
| `POST …/api/settings` | saves `settings.json` and takes it into use at once |
| `POST …/api/code` | saves your `twin_devices.py` and restarts the devices |
| `POST …/api/code/reset` | back to the plugin's own `twin_devices.py` |
| `POST …/api/restart` | restarts the devices |
| `POST …/api/call` | one Tango call, as the `tango_twin` tool makes it |

Settings the page saves go in the plugin's own folder in the data folder (`plugins/tango-twins/settings.json`), over
the configuration given at install. The plugin applies them without restarting the assistant: it unregisters and
registers its tool again, restarts its Python processes, and for the MCP way loads the app's own MCP client as a child
plugin:

```js
const client = await import('@deepseek-ai/dsh-mcp-client')
mcpClient = ctx.plugin(client, { serverName: 'tango', transport: 'streamable-http', url: 'http://127.0.0.1:8010/mcp' })
// later: mcpClient.dispose() disconnects it and removes its tools
```

### 3. The page is plain HTML and JavaScript

[`page/index.html`](../plugin-examples/tango-twins/page/index.html) and
[`page/page.js`](../plugin-examples/tango-twins/page/page.js) need no framework and no build step. The page calls its
API with relative addresses, so it works on whatever port the assistant uses:

```js
async function api(path, value) {
  const response = await fetch(`api/${path}`, value === undefined ? {}
    : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(value) })
  const answer = await response.json()
  if (!response.ok) throw new Error(answer.error)
  return answer
}
```

List `page` (the folder) under `"files"` in `package.json`, or the installed plugin will not have it.

## Keep it safe

The assistant's web server listens on `127.0.0.1` only, but a web site open in your browser can still send requests
to it. A page that changes settings or runs code must refuse those. `routes.js` accepts a `POST` only when

- the `Host` header is `127.0.0.1`, `localhost` or `[::1]` (this stops DNS rebinding),
- an `Origin` header, if there is one, is the page's own address, and
- the body is sent as `Content-Type: application/json`, which a browser sends to another site only after asking that
  site first (CORS), and this server never says yes.

Copy `trusted()` from `routes.js` into your own plugin.

## Your own page, step by step

1. Copy [`docs/plugin-examples/hello-tool`](../plugin-examples/hello-tool) or the plugin of [recipe 4](4-plugins.md).
2. Add `'webServer'` to `inject`, and register a `prefix` route under `/plugins/<your plugin>` in `apply`.
3. Put `index.html` (and its script and styles) in a folder, serve them from the handler, and add the folder to
   `"files"`.
4. Add `"edmore": { "page": { "title": "…", "path": "/plugins/<your plugin>/" } }` to `package.json`.
5. Install the plugin from its folder. To see a change, install it again (the app copies the folder at install).

## Tips

- No **Open page** button: the plugin is switched off in **Installed**, or its `package.json` has no valid
  `"edmore": { "page": … }` (the path must start with `/plugins/`). If the click says the assistant is not ready,
  start it on **Overview**.
- The page shows `Not found`: the path in `package.json` and the path given to `register` differ.
- The address without the last slash (`/plugins/tango-twins`) redirects to the one with it, so that `page.js` and
  `api/...` resolve under the plugin's path.

## Next

- [8. Build your own plugin, step by step](8-build-a-plugin.md): the whole Tango plugin, file by file
