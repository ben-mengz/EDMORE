// Cookbook 6: a Cordis plugin that gives the assistant the twins' Tango devices (docs/cookbook/examples/tango).
// It gives the assistant the devices in one of two ways, or both:
//   tool  one tool, tango_twin: list a device's commands and attributes, run a command, read or write an attribute;
//   mcp   the cookbook's tango_mcp.py server (one MCP tool per command and attribute), connected for the assistant.
// Node has no Tango client, so each tango_twin call runs tango_call.py with a Python that has PyTango.
//
// It also brings its own settings page (page/), served by the assistant's web server at /plugins/tango-twins/. The
// control panel shows an "Open page" button for it, because package.json names the page under "edmore". On the page
// you choose tool or MCP, set the ports and device addresses, edit the device code (twin_devices.py) and try commands.
//
// Installed in the app (control panel -> Plugins -> Install Plugin) it needs no configuration. When the assistant starts
//   1. it installs PyTango next to the app's Python, with the app's own uv, into <data folder>/plugins/tango-twins
//      (the app's Python already has numpy, Pillow, fastmcp, the AutoScript client and sem_twin);
//   2. it starts tango_server.py (the DEVICES of twin_devices.py on 127.0.0.1:10010) in the background, and
//      tango_mcp.py when the MCP way is chosen;
// and it stops them when the plugin is uninstalled or the assistant restarts.
//
// Optional configuration (JSON at install time; the settings page saves its own settings.json over it):
//   { "mode": "tool" | "mcp" | "both",            // how the assistant reaches the devices (default tool)
//     "python": "/path/to/python-with-pytango",   // your own Python; then you run twin_devices.py yourself
//     "tangoPort": 10010,                          // port of the Tango device server it starts
//     "mcpPort": 8010,                             // port of tango_mcp.py
//     "devices": { "tem": "tango://...", "sem": "tango://..." },
//     "imageFolder": "/where/pictures/go" }
import { spawn } from 'node:child_process'
import { existsSync, createWriteStream, watchFile, unwatchFile } from 'node:fs'
import { mkdir, readFile, writeFile, rm } from 'node:fs/promises'
import { connect } from 'node:net'
import { homedir, tmpdir } from 'node:os'
import { delimiter, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { defineTool } from '@deepseek-ai/dsh-tools'
import { settingsPage } from './page/routes.js'
import { followPort, settingsFrom } from './settings.js'

export { defaultTangoPort, devicesFor, followPort, modes, settingsFrom } from './settings.js'

export const name = 'tango-twins'
// webServer serves the settings page (page/routes.js).
export const inject = ['tools', 'webServer']

const here = fileURLToPath(new URL('.', import.meta.url))
const script = join(here, 'tango_call.py')
const serverScript = join(here, 'tango_server.py')
const mcpScript = join(here, 'tango_mcp.py')
export const originalDevices = join(here, 'twin_devices.py')
// The PyTango release the cookbook was tested with. Its other needs (numpy, packaging, typing-extensions,
// docstring-parser) are in the app's Python already; psutil is not.
export const packages = ['pytango==10.1.2', 'psutil==7.2.2']
function run(command, args, { env, timeoutMs = 600000, input } = {}) {
  return new Promise((resolve, reject) => {
    const child = spawn(command, args, { env, stdio: ['pipe', 'pipe', 'pipe'], windowsHide: true })
    let out = '', err = ''
    const timer = setTimeout(() => { child.kill(); reject(new Error(`${command} timed out`)) }, timeoutMs)
    child.stdout.on('data', chunk => { out += chunk })
    child.stderr.on('data', chunk => { err += chunk })
    child.on('error', error => { clearTimeout(timer); reject(new Error(`Cannot start ${command}: ${error.message}`)) })
    child.on('close', code => {
      clearTimeout(timer)
      if (code !== 0) { reject(new Error(err.trim().split('\n').slice(-3).join('\n') || `exit ${code}`)); return }
      resolve(out)
    })
    child.stdin.end(input ?? '')
  })
}

export async function tangoCall(request, { python = process.platform === 'win32' ? 'python' : 'python3', env, timeoutMs = 120000 } = {}) {
  const answer = JSON.parse(await run(python, [script], { env, timeoutMs, input: JSON.stringify(request) }))
  if (answer.error) throw new Error(answer.error)
  return answer.result
}

// Everything the managed mode needs from the app, from the variables the app gives the assistant.
export function appSetup(source = process.env) {
  const python = source.EDMORE_PYTHON
  const dataDir = source.EDMORE_DATA_DIR || join(homedir(), '.edmore')
  const folder = join(dataDir, 'plugins', 'tango-twins')
  return {
    python,
    uv: source.EDMORE_UV || 'uv',
    folder,
    portsFile: join(dataDir, 'ports.json'),
    settingsFile: join(folder, 'settings.json'),
    // The settings page saves an edited twin_devices.py here; the device server uses it instead of the original.
    devicesFolder: join(folder, 'devices'),
  }
}

async function twinPorts(portsFile) {
  try {
    const ports = JSON.parse(await readFile(portsFile, 'utf8'))
    return { tem: ports?.tem?.api ?? 7524, sem: ports?.sem?.api ?? 8300 }
  } catch { return { tem: 7524, sem: 8300 } }
}

// Resolves when something listens on 127.0.0.1:port, or rejects after timeoutMs.
function waitForPort(port, timeoutMs, gone) {
  const deadline = Date.now() + timeoutMs
  return new Promise((resolve, reject) => {
    const attempt = () => {
      if (gone()) { reject(new Error('The Tango MCP server stopped')); return }
      const socket = connect(port, '127.0.0.1')
      socket.once('connect', () => { socket.destroy(); resolve() })
      socket.once('error', () => {
        socket.destroy()
        if (Date.now() > deadline) reject(new Error(`Nothing answers on port ${port} after ${timeoutMs / 1000} s`))
        else setTimeout(attempt, 500)
      })
    }
    attempt()
  })
}

// The Tango device server (and, for the MCP way, tango_mcp.py) in the background, with PyTango installed on first use.
export class TangoServer {
  constructor({ python, uv, folder, portsFile, devicesFolder, tangoPort = 10010, mcpPort = 8010, devices = {}, mcp = false, log = () => {} }) {
    Object.assign(this, { python, uv, folder, portsFile, devicesFolder, tangoPort, mcpPort, devices, mcp, log })
    this.site = join(folder, 'site-packages')
    this.children = []
    this.ready = null
    this.installing = null
    this.phase = 'stopped'
    this.error = ''
    this.output = ''
  }

  env(extra = {}) {
    const env = { ...process.env, ...extra }
    const key = Object.keys(env).find(name => name.toUpperCase() === 'PYTHONPATH') ?? 'PYTHONPATH'
    env[key] = [this.site, env[key]].filter(Boolean).join(delimiter)
    return env
  }

  // What the settings page shows: phase, error and the servers' output.
  status() {
    return { phase: this.phase, error: this.error, output: this.output.slice(-20000),
      mcpUrl: this.mcp ? `http://127.0.0.1:${this.mcpPort}/mcp` : '' }
  }

  note(text) {
    this.output = (this.output + text).slice(-40000)
    this.logFile?.write(text)
  }

  // PyTango in its own folder, marked with the Python it was installed for (an app update brings a new Python).
  install() {
    this.installing ??= (async () => {
      const marker = join(this.folder, 'installed.json'), want = JSON.stringify({ python: this.python, packages })
      if (existsSync(marker) && await readFile(marker, 'utf8') === want) return
      if (!this.python) throw new Error('The app did not give its Python (EDMORE_PYTHON). Install the plugin in the desktop app, or set "python" in its configuration.')
      this.log('installing PyTango')
      this.phase = 'installing'
      await rm(this.site, { recursive: true, force: true })
      await mkdir(this.folder, { recursive: true })
      await run(this.uv, ['pip', 'install', '--python', this.python, '--target', this.site, '--no-deps', ...packages],
        { env: { ...process.env, UV_CACHE_DIR: join(this.folder, 'uv-cache') } })
      await run(this.python, ['-c', 'import tango'], { env: this.env(), timeoutMs: 60000 })
      await writeFile(marker, want)
    })()
    this.installing.catch(() => { this.installing = null })
    return this.installing
  }

  // One background Python process; resolves when its output contains `readyText` (or, without it, at once).
  spawnPython(args, env, readyText, timeoutMs) {
    const child = spawn(this.python, ['-u', ...args], { env, stdio: ['pipe', 'pipe', 'pipe'], windowsHide: true })
    this.children.push(child)
    let output = ''
    child.exited = new Promise(resolve => child.once('exit', resolve))
    return { child, started: new Promise((resolve, reject) => {
      const timer = setTimeout(() => { child.kill(); reject(new Error(`${args[0]} did not start within ${timeoutMs / 1000} s`)) }, timeoutMs)
      const read = chunk => {
        this.note(String(chunk))
        output = (output + chunk).slice(-4000)
        if (readyText && output.includes(readyText)) { clearTimeout(timer); resolve() }
      }
      child.stdout.on('data', read)
      child.stderr.on('data', read)
      child.on('error', error => { clearTimeout(timer); reject(error) })
      child.on('exit', code => {
        clearTimeout(timer)
        if (this.children.includes(child)) { this.stop(); this.phase = 'error'; this.error = `${args[0]} stopped (exit ${code})` }
        reject(new Error(`${args[0]} stopped (exit ${code}). Are the twins running?\n` + output.trim().split('\n').slice(-5).join('\n')))
      })
      if (!readyText) { clearTimeout(timer); resolve() }
    }) }
  }

  start() {
    this.ready ??= (async () => {
      this.phase = 'starting'; this.error = ''; this.output = ''
      await mkdir(this.folder, { recursive: true })
      this.logFile = createWriteStream(join(this.folder, 'server.log'))
      await this.install()
      this.phase = 'starting'
      const ports = await twinPorts(this.portsFile)
      const devices = this.spawnPython([serverScript], this.env({ TANGO_PORT: String(this.tangoPort), TEM_PORT: String(ports.tem),
        SEM_PORT: String(ports.sem), TANGO_DEVICES_DIR: this.devicesFolder ?? '' }), 'Tango devices ready', 60000)
      await devices.started
      if (this.mcp) {
        const server = this.spawnPython([mcpScript, '--port', String(this.mcpPort), ...Object.values(this.devices)],
          this.env({ TANGO_MCP_LEAVE_WITH_STDIN: '1' }), '', 60000)
        await Promise.race([server.started.then(() => waitForPort(this.mcpPort, 60000, () => !this.children.includes(server.child))),
          server.child.exited.then(() => { throw new Error('The Tango MCP server stopped. Its output is below.') })])
      }
      this.phase = 'ready'
      this.log(`Tango devices ready on port ${this.tangoPort}`)
    })()
    this.ready.catch(error => { this.stop(); this.phase = 'error'; this.error = error.message })
    return this.ready
  }

  // Stops both processes and waits until they are gone, so the next start finds its ports free.
  async stop() {
    const children = this.children
    this.children = []
    this.ready = null
    this.phase = 'stopped'
    // The scripts also leave when their stdin closes, which covers a crash of the assistant.
    for (const child of children) { child.stdin.end(); child.kill() }
    await Promise.all(children.map(child => Promise.race([child.exited, new Promise(resolve => setTimeout(resolve, 5000))])))
    this.logFile?.end()
  }

  async restart() {
    await this.stop()
    return this.start()
  }
}

const mimeTypes = { png: 'image/png', jpeg: 'image/jpeg' }

// A result that names a saved picture, with the picture added as an image block and the call as a text block (the
// Data panel's Info).
export async function withPicture(result, args = {}) {
  const path = result?.image
  const ext = typeof path === 'string' ? path.split('.').pop() : ''
  if (!mimeTypes[ext]) return result
  const data = await readFile(path)
  const info = { device: args.device, command: args.command, value: args.value, file: path }
  return { ...result, content: [{ type: 'image', data: data.toString('base64'), mimeType: mimeTypes[ext] },
    { type: 'text', text: JSON.stringify(info) }] }
}

export function withoutPicture(value) {
  if (!value || typeof value !== 'object' || !('content' in value)) return value
  const { content: _content, ...rest } = value
  return rest
}

function tangoTool(devices, call) {
  return defineTool({
    name: 'tango_twin',
    description: 'Drive the digital twins through their Tango devices (tem: TEM twin, sem: SEM twin). Without command '
      + 'or attribute: list what the device offers. With command: run it (value is its argument). With attribute: read '
      + 'it, or write value to it. Units are SI (m, s). Pictures: sem grab with value 512 (frame width), tem '
      + 'acquire_image with value 512; the picture is saved to a file and its path returned.',
    parameters: {
      device: { type: 'string', enum: Object.keys(devices), description: 'which device' },
      command: { type: 'string', description: 'Tango command. sem: get_status, grab. tem: get_status, prepare_column, set_magnification, acquire_image' },
      attribute: { type: 'string', description: 'Tango attribute, for example defocus, working_distance, magnification' },
      value: { type: 'json', description: 'argument of the command, or the value to write' },
    },
    // The picture rides along as an MCP-style image block, so the app shows it on the tool's card and keeps it in
    // the Data panel; the model gets the text only (it can open the file with read_image).
    output: { schema: { type: 'json' }, render: (_args, value) => [{ type: 'text', text: JSON.stringify(withoutPicture(value), null, 2) }] },
    async execute(args) { return withPicture(await call(args), args) },
  })
}

export function apply(ctx, config = {}) {
  const setup = appSetup()
  const log = message => ctx.logger?.info?.(message)
  let settings = settingsFrom(config)
  let server = null, unregisterTool = null, mcpClient = null

  // One Tango call: the devices are started first, unless you run them yourself ("python" in the configuration).
  async function call(args) {
    const address = settings.devices[args.device]
    if (!address) throw new Error(`Unknown device ${args.device}; use one of ${Object.keys(settings.devices).join(', ')}`)
    if (server) await server.start()
    const request = { device: address, command: args.command, attribute: args.attribute, value: args.value,
      imageFolder: settings.imageFolder || tmpdir() }
    return server ? tangoCall(request, { python: server.python, env: server.env() }) : tangoCall(request, { python: settings.python })
  }

  // Connects the assistant to tango_mcp.py with the app's own MCP client plugin, as a child of this plugin, so it
  // comes and goes with the MCP way. Its tools appear as mcp__tango__<device>_<command>.
  async function connectMcp() {
    const client = await import('@deepseek-ai/dsh-mcp-client')
    mcpClient = ctx.plugin(client, { serverName: 'tango', transport: 'streamable-http', url: `http://127.0.0.1:${settings.mcpPort}/mcp` })
  }

  // Takes new settings into use: the tango_twin tool, the servers and the MCP connection, without an assistant restart.
  async function use(next) {
    unregisterTool?.(); unregisterTool = null
    mcpClient?.dispose?.(); mcpClient = null
    await server?.stop()
    settings = next
    const own = Boolean(settings.python)
    server = own ? null : new TangoServer({ ...setup, tangoPort: settings.tangoPort, mcpPort: settings.mcpPort,
      devices: settings.devices, mcp: settings.mode !== 'tool', log })
    if (settings.mode !== 'mcp') unregisterTool = ctx.tools.register(tangoTool(settings.devices, call))
    if (settings.mode !== 'tool') await connectMcp().catch(error => ctx.logger?.warn?.(`tango-twins: MCP client: ${error.message}`))
    // Start in the background, so the MCP tools appear and the first call does not wait.
    server?.start().catch(error => ctx.logger?.warn?.(`tango-twins: ${error.message}`))
  }

  const ready = (async () => {
    try { settings = settingsFrom(config, JSON.parse(await readFile(setup.settingsFile, 'utf8'))) }
    catch (error) { if (error.code !== 'ENOENT') ctx.logger?.warn?.(`tango-twins: settings.json ignored: ${error.message}`) }
    await use(settings)
  })()
  ctx.effect?.(() => () => { unregisterTool?.(); mcpClient?.dispose?.(); void server?.stop() }, 'tango-twins.server')

  // The settings page: the assistant's web server serves page/ and the small API the page calls.
  if (ctx.webServer) {
    const page = settingsPage({
      setup, original: originalDevices,
      read: () => ({ settings, own: !server, status: server?.status() ?? { phase: 'own', error: '', output: '' } }),
      save: async value => {
        await ready
        // Addresses on this computer follow a new Tango port, so they keep pointing at the plugin's device server.
        if (value.devices && Number(value.tangoPort) !== settings.tangoPort) value = { ...value, devices: followPort(value.devices, settings.tangoPort, Number(value.tangoPort)) }
        const next = settingsFrom(config, value); await mkdir(setup.folder, { recursive: true })
        await writeFile(setup.settingsFile, JSON.stringify(value, null, 2)); await use(next); return next },
      restart: async () => { await ready; await use(settings) },
      call,
      python: () => server?.python || settings.python,
    })
    ctx.effect(() => ctx.webServer.register({ kind: 'prefix', path: '/plugins/tango-twins', handler: page }), 'tango-twins.page')
  }
}
