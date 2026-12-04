// Cookbook 6: a Cordis plugin that gives the assistant the twins' Tango devices (docs/cookbook/examples/tango).
// One tool, tango_twin: list a device's commands and attributes, run a command, or read and write an attribute.
// Node has no Tango client, so each call runs tango_call.py with a Python that has PyTango.
//
// Installed in the app (control panel -> Plugins -> Install Plugin) it needs no configuration. On its first use it
//   1. installs PyTango next to the app's Python, with the app's own uv, into <data folder>/plugins/tango-twins
//      (the app's Python already has numpy, Pillow, the AutoScript client and sem_twin);
//   2. starts tango_server.py (twin_devices.py: the twins as Tango devices on 127.0.0.1:10000) in the background;
// and it stops that server when the plugin is uninstalled or the assistant restarts.
//
// Optional configuration (JSON at install time):
//   { "python": "/path/to/python-with-pytango",   // your own Python; then you run twin_devices.py yourself
//     "tangoPort": 10000,                          // port of the Tango device server it starts
//     "devices": { "tem": "tango://...", "sem": "tango://..." },
//     "imageFolder": "/where/pictures/go" }
import { spawn } from 'node:child_process'
import { existsSync } from 'node:fs'
import { mkdir, readFile, writeFile, rm } from 'node:fs/promises'
import { homedir, tmpdir } from 'node:os'
import { delimiter, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { defineTool } from '@deepseek-ai/dsh-tools'

export const name = 'tango-twins'
export const inject = ['tools']

const here = fileURLToPath(new URL('.', import.meta.url))
const script = join(here, 'tango_call.py')
const serverScript = join(here, 'tango_server.py')
// The PyTango release the cookbook was tested with. Its other needs (numpy, packaging, typing-extensions,
// docstring-parser) are in the app's Python already; psutil is not.
export const packages = ['pytango==10.1.2', 'psutil==7.2.2']

export function devicesFor(port = 10000) {
  return { tem: `tango://127.0.0.1:${port}/twin/tem/1#dbase=no`, sem: `tango://127.0.0.1:${port}/twin/sem/1#dbase=no` }
}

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
  return {
    python,
    uv: source.EDMORE_UV || 'uv',
    folder: join(dataDir, 'plugins', 'tango-twins'),
    portsFile: join(dataDir, 'ports.json'),
  }
}

async function twinPorts(portsFile) {
  try {
    const ports = JSON.parse(await readFile(portsFile, 'utf8'))
    return { tem: ports?.tem?.api ?? 7524, sem: ports?.sem?.api ?? 8300 }
  } catch { return { tem: 7524, sem: 8300 } }
}

// A Tango device server in the background, with PyTango installed on first use.
export class TangoServer {
  constructor({ python, uv, folder, portsFile, tangoPort = 10000, log = () => {} }) {
    Object.assign(this, { python, uv, folder, portsFile, tangoPort, log })
    this.site = join(folder, 'site-packages')
    this.child = null
    this.ready = null
    this.installing = null
  }

  env(extra = {}) {
    const env = { ...process.env, ...extra }
    const key = Object.keys(env).find(name => name.toUpperCase() === 'PYTHONPATH') ?? 'PYTHONPATH'
    env[key] = [this.site, env[key]].filter(Boolean).join(delimiter)
    return env
  }

  // PyTango in its own folder, marked with the Python it was installed for (an app update brings a new Python).
  install() {
    this.installing ??= (async () => {
      const marker = join(this.folder, 'installed.json'), want = JSON.stringify({ python: this.python, packages })
      if (existsSync(marker) && await readFile(marker, 'utf8') === want) return
      if (!this.python) throw new Error('The app did not give its Python (EDMORE_PYTHON). Install the plugin in the desktop app, or set "python" in its configuration.')
      this.log('installing PyTango')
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

  start() {
    this.ready ??= (async () => {
      await this.install()
      const ports = await twinPorts(this.portsFile)
      const child = spawn(this.python, ['-u', serverScript], {
        env: this.env({ TANGO_PORT: String(this.tangoPort), TEM_PORT: String(ports.tem), SEM_PORT: String(ports.sem) }),
        stdio: ['pipe', 'pipe', 'pipe'], windowsHide: true })
      this.child = child
      let output = ''
      await new Promise((resolve, reject) => {
        const timer = setTimeout(() => { child.kill(); reject(new Error('The Tango devices did not start within 60 s')) }, 60000)
        const read = chunk => {
          output = (output + chunk).slice(-4000)
          if (output.includes('Tango devices ready')) { clearTimeout(timer); resolve() }
        }
        child.stdout.on('data', read)
        child.stderr.on('data', read)
        child.on('error', error => { clearTimeout(timer); reject(error) })
        child.on('exit', code => {
          clearTimeout(timer)
          if (this.child === child) { this.child = null; this.ready = null }
          reject(new Error(`The Tango device server stopped (exit ${code}). Are both twins running?\n`
            + output.trim().split('\n').slice(-5).join('\n')))
        })
      })
      this.log(`Tango devices ready on port ${this.tangoPort}`)
    })()
    this.ready.catch(() => { this.ready = null })
    return this.ready
  }

  stop() {
    const child = this.child
    this.child = null
    this.ready = null
    // tango_server.py also leaves when its stdin closes, which covers a crash of the assistant.
    if (child) { child.stdin.end(); child.kill() }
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

export function apply(ctx, config = {}) {
  const tangoPort = Number(config.tangoPort ?? 10000)
  const devices = { ...devicesFor(tangoPort), ...config.devices }
  const own = Boolean(config.python)
  const setup = appSetup()
  const server = own ? null : new TangoServer({ ...setup, tangoPort, log: message => ctx.logger?.info?.(message) })
  if (server) {
    ctx.effect?.(() => () => server.stop(), 'tango-twins.server')
    // Install in the background, so the first call only has to start the devices.
    server.install().catch(error => ctx.logger?.warn?.(`tango-twins: ${error.message}`))
  }
  ctx.tools.register(defineTool({
    name: 'tango_twin',
    description: 'Drive the digital twins through their Tango devices (tem: TEM twin, sem: SEM twin). Without command '
      + 'or attribute: list what the device offers. With command: run it (value is its argument). With attribute: read '
      + 'it, or write value to it. Units are SI (m, s). Pictures: sem grab with value 512 (frame width), tem '
      + 'acquire_image with value 512; the picture is saved to a file and its path returned.',
    parameters: {
      device: { type: 'string', enum: Object.keys(devices), description: 'which twin' },
      command: { type: 'string', description: 'Tango command. sem: get_status, grab. tem: get_status, prepare_column, set_magnification, acquire_image' },
      attribute: { type: 'string', description: 'Tango attribute, for example defocus, working_distance, magnification' },
      value: { type: 'json', description: 'argument of the command, or the value to write' },
    },
    // The picture rides along as an MCP-style image block, so the app shows it on the tool's card and keeps it in
    // the Data panel; the model gets the text only (it can open the file with read_image).
    output: { schema: { type: 'json' }, render: (_args, value) => [{ type: 'text', text: JSON.stringify(withoutPicture(value), null, 2) }] },
    async execute(args) {
      const address = devices[args.device]
      if (!address) throw new Error(`Unknown device ${args.device}; use one of ${Object.keys(devices).join(', ')}`)
      if (server) await server.start()
      const request = { device: address, command: args.command, attribute: args.attribute, value: args.value,
        imageFolder: config.imageFolder || tmpdir() }
      const result = own ? tangoCall(request, config) : tangoCall(request, { python: server.python, env: server.env() })
      return withPicture(await result, args)
    },
  }))
}
