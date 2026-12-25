# 4. Install a plugin

[Cookbook](README.md) · Previous: [3. Import a skill](3-skills.md) · Next: [5. The Python Workbench](5-workbench.md)

A plugin is JavaScript that runs inside the assistant (a Cordis plugin). It can add tools, listen to events, or set
policies. Use one when the tool you need is not a twin function, or should live in the assistant itself. For tools
that drive a twin, changing the MCP code ([recipe 2](2-mcp.md#change-the-tools-the-assistant-gets)) is usually
simpler.

The installed app installs plugins with its own Node and pnpm. You need no Node of your own unless you want to try
the plugin outside the app.

## The example: read SEM parameters

[`docs/plugin-examples/sem-parameters`](../plugin-examples/sem-parameters) adds one tool, `sem_parameters`, that reads
SmartSEM parameters from the SEM twin. It speaks the twin's EM API directly (one JSON object per line over TCP), so it
needs no Python and no MCP server.

**`package.json`**

```json
{
  "name": "hackathon-sem-parameters",
  "version": "0.1.0",
  "type": "module",
  "main": "index.js",
  "exports": { ".": "./index.js" },
  "peerDependencies": { "@deepseek-ai/dsh-tools": "0.3.0-rc.4" }
}
```

**`index.js`** (shortened; the EM API helper `emApi` is in the file):

```js
import { defineTool } from '@deepseek-ai/dsh-tools'

export const name = 'sem-parameters'
export const inject = ['tools']

export async function readParameters(names, config = {}) {
  const results = await emApi([['InitialiseRemoting'], ...names.map(name => ['Get', name, 0])], config)
  return Object.fromEntries(names.map((name, i) => {
    const [code, value] = results[i + 1]
    return [name, code === 0 ? value : { error: code }]
  }))
}

export function apply(ctx, config = {}) {
  ctx.tools.register(defineTool({
    name: 'sem_parameters',
    description: 'Read SmartSEM parameters (for example AP_MAG, AP_WD in m, AP_MANUALKV in V, ...) from the SEM digital twin. Read-only.',
    parameters: { names: { type: 'array', items: { type: 'string' }, description: 'SmartSEM parameter names' } },
    output: { schema: { type: 'json' }, render: (_args, value) => [{ type: 'text', text: JSON.stringify(value, null, 2) }] },
    async execute(args) { return readParameters(args.names?.length ? args.names : defaults, config) },
  }))
}
```

`name`, `inject` and `apply(ctx, config)` are the whole contract. `config` is the JSON you give at install time; this
plugin reads `host` and `port` from it (defaults `127.0.0.1` and `8300`).

## Ask for macOS permissions

A plugin that controls other programs, records the screen or listens needs the user's permission on macOS. Plugins run
inside the app, so the permission belongs to the app. Name what the plugin needs in its `package.json`:

```json
"edmore": { "permissions": ["accessibility", "screen", "microphone"] }
```

The app then reminds the user at start and after the plugin is installed if one of them is missing, and the control
panel's **Settings** tab shows each permission with an **Allow…** button. After a new Screen Recording permission the
app has to be restarted. Other names in the list are ignored, and Windows and Linux do not need this.

## Try it before installing

[`try.mjs`](../plugin-examples/sem-parameters/try.mjs) gives `apply` a small stand-in for `ctx.tools` and runs the tool
once. With Node 22 or newer and the app open:

```sh
cd docs/plugin-examples/sem-parameters
npm install --no-save @deepseek-ai/dsh-tools@0.3.0-rc.4
node try.mjs
```

`npm install` may report vulnerabilities in the package's dependencies. This is a local try-out that nothing else
uses, so you can ignore them.

Output:

```text
tool sem_parameters:
{
  AP_MAG: 20000,
  AP_WD: 0.0054273,
  AP_MANUALKV: 5000,
  AP_IPROBE: 5.060460000000008e-9,
  DP_DETECTOR_TYPE: 'InLens',
  AP_SCANROTATION: 0
}
```

## Install it

1. Control panel → **Plugins** → **Install Plugin**.
2. Enter the plugin folder (or **Choose folder or .tgz**). An npm package name, such as `@scope/plugin@1.0.0`, also
   works and needs internet access.
3. Optional: **Configuration (JSON)**, for example `{"port": 8300}`.
4. **Install Plugin**, then confirm in the dialog. A plugin runs inside the assistant with your rights, so install only
   code you trust.
5. The assistant stops, the plugin installs, and the assistant starts again: *Plugin installed. The assistant
   restarted to load it.* The plugin appears under **Installed** with source **Desktop** and an **On** switch.

   ![Install Plugin: the message after a successful install](images/plugin-installed.png)

Check that the assistant has the tool: the workspace's **Settings → Tools** lists `sem_parameters` (with the app open,
`curl "http://127.0.0.1:7480/api/edmore/harness/tools?include=all"` lists it too). Then ask, for example,
`Use sem_parameters to read the SEM magnification and working distance.`

![The assistant calls sem_parameters and answers 1,137 x and WD 5.407 mm](images/plugin-sem-parameters.png)

The plugin is installed into the app's runtime and reinstalled automatically after an app update. **Remove** takes it
out again.

## Share it

Pack the folder with `npm pack` and send the `.tgz`, or publish it to npm. Others install it the same way.

## More

- [Developing Cordis plugins](../cordis-plugins.md): services a plugin can use, events, policies, tests and security
- [`docs/plugin-examples/hello-tool`](../plugin-examples/hello-tool): the smallest possible tool plugin

## Next

- [5. The Python Workbench](5-workbench.md)
