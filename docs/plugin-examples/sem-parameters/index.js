// Cookbook 4: a Cordis plugin with one tool, sem_parameters, that reads SmartSEM parameters from the SEM digital twin.
// It speaks the twin's EM API directly (one JSON object per line over TCP, the protocol of sem_twin/client.py), so it
// needs no Python and no MCP server. Configuration: { "host": "127.0.0.1", "port": 8300 }.
import { createConnection } from 'node:net'
import { defineTool } from '@deepseek-ai/dsh-tools'

export const name = 'sem-parameters'
export const inject = ['tools']

const defaults = ['AP_MAG', 'AP_WD', 'AP_MANUALKV', 'AP_IPROBE', 'DP_DETECTOR_TYPE', 'AP_SCANROTATION']

// Calls the EM API methods in order on one connection and returns their results.
export function emApi(calls, { host = '127.0.0.1', port = 8300, timeoutMs = 10000 } = {}) {
  return new Promise((resolve, reject) => {
    const socket = createConnection({ host, port })
    const results = []
    let buffer = ''
    const timer = setTimeout(() => { socket.destroy(); reject(new Error(`SEM twin at ${host}:${port} did not answer`)) }, timeoutMs)
    const send = () => socket.write(JSON.stringify({ id: results.length + 1, method: calls[results.length][0], args: calls[results.length].slice(1) }) + '\n')
    socket.on('connect', send)
    socket.on('data', chunk => {
      buffer += chunk
      let newline
      while ((newline = buffer.indexOf('\n')) >= 0) {
        const answer = JSON.parse(buffer.slice(0, newline))
        buffer = buffer.slice(newline + 1)
        if (answer.error) { clearTimeout(timer); socket.destroy(); reject(new Error(answer.error)); return }
        results.push(answer.result)
        if (results.length === calls.length) { clearTimeout(timer); socket.end(); resolve(results) }
        else send()
      }
    })
    socket.on('error', error => { clearTimeout(timer); reject(new Error(`SEM twin not reachable at ${host}:${port}: ${error.message}`)) })
  })
}

export async function readParameters(names = defaults, config = {}) {
  const results = await emApi([['InitialiseRemoting'], ...names.map(name => ['Get', name, 0])], config)
  return Object.fromEntries(names.map((name, index) => {
    const [code, value] = results[index + 1]
    return [name, code === 0 ? value : { error: code }]
  }))
}

export function apply(ctx, config = {}) {
  ctx.tools.register(defineTool({
    name: 'sem_parameters',
    description: 'Read SmartSEM parameters (for example AP_MAG, AP_WD in m, AP_MANUALKV in V, AP_IPROBE in A, ' +
      'DP_DETECTOR_TYPE) from the SEM digital twin. Read-only.',
    parameters: {
      names: { type: 'array', items: { type: 'string' }, description: `SmartSEM parameter names; default ${defaults.join(', ')}` },
    },
    output: {
      schema: { type: 'json' },
      render: (_args, value) => [{ type: 'text', text: JSON.stringify(value, null, 2) }],
    },
    async execute(args) {
      return readParameters(args.names?.length ? args.names : defaults, config)
    },
  }))
}
