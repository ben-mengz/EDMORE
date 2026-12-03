// Cookbook 6: a Cordis plugin that gives the assistant the twins' Tango devices (docs/cookbook/examples/tango).
// One tool, tango_twin: list a device's commands and attributes, run a command, or read and write an attribute.
// Node has no Tango client, so each call runs tango_call.py with a Python that has PyTango.
// Configuration (JSON at install time):
//   { "python": "/path/to/python-with-pytango",
//     "devices": { "tem": "tango://127.0.0.1:10000/twin/tem/1#dbase=no", "sem": "tango://127.0.0.1:10000/twin/sem/1#dbase=no" },
//     "imageFolder": "/where/pictures/go" }
import { spawn } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import { defineTool } from '@deepseek-ai/dsh-tools'

export const name = 'tango-twins'
export const inject = ['tools']

const script = fileURLToPath(new URL('./tango_call.py', import.meta.url))
const defaultDevices = {
  tem: 'tango://127.0.0.1:10000/twin/tem/1#dbase=no',
  sem: 'tango://127.0.0.1:10000/twin/sem/1#dbase=no',
}

export function tangoCall(request, { python = process.platform === 'win32' ? 'python' : 'python3', timeoutMs = 120000 } = {}) {
  return new Promise((resolve, reject) => {
    const child = spawn(python, [script], { stdio: ['pipe', 'pipe', 'pipe'], windowsHide: true })
    let out = '', err = ''
    const timer = setTimeout(() => { child.kill(); reject(new Error('Tango call timed out')) }, timeoutMs)
    child.stdout.on('data', chunk => { out += chunk })
    child.stderr.on('data', chunk => { err += chunk })
    child.on('error', error => { clearTimeout(timer); reject(new Error(`Cannot start ${python}: ${error.message}`)) })
    child.on('close', code => {
      clearTimeout(timer)
      if (code !== 0) { reject(new Error(err.trim().split('\n').slice(-3).join('\n') || `exit ${code}`)); return }
      resolve(JSON.parse(out).result)
    })
    child.stdin.end(JSON.stringify(request))
  })
}

export function apply(ctx, config = {}) {
  const devices = { ...defaultDevices, ...config.devices }
  ctx.tools.register(defineTool({
    name: 'tango_twin',
    description: 'Drive the digital twins through their Tango devices (tem: TEM twin, sem: SEM twin). Without command '
      + 'or attribute: list what the device offers. With command: run it (value is its argument). With attribute: read '
      + 'it, or write value to it. Units are SI (m, s). A picture is saved to a file and its path returned.',
    parameters: {
      device: { type: 'string', enum: Object.keys(devices), description: 'which twin' },
      command: { type: 'string', description: 'Tango command, for example get_status, prepare_column, acquire_image, grab' },
      attribute: { type: 'string', description: 'Tango attribute, for example defocus, working_distance, magnification' },
      value: { type: 'json', description: 'argument of the command, or the value to write' },
    },
    output: { schema: { type: 'json' }, render: (_args, value) => [{ type: 'text', text: JSON.stringify(value, null, 2) }] },
    async execute(args) {
      const address = devices[args.device]
      if (!address) throw new Error(`Unknown device ${args.device}; use one of ${Object.keys(devices).join(', ')}`)
      return tangoCall({ device: address, command: args.command, attribute: args.attribute, value: args.value,
        imageFolder: config.imageFolder }, config)
    },
  }))
}
