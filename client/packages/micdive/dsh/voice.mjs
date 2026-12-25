/** `/talk`: voice control. The agent listens and acts while the user is still speaking; `/talk` again ends it. */
import { spawn } from 'node:child_process'
import { createInterface } from 'node:readline'
import { startModelBridge } from './model-bridge.mjs'

const FIRST_ANSWER_MS = 20000
const QUIT_MS = 4000
const KEPT_LINES = 40

// Esc is watched on macOS and Windows only.
const HELP = process.platform === 'linux'
  ? 'Speak normally; the agent acts while you talk. Say "stop" to interrupt. Type /talk again to end.'
  : 'Speak normally; the agent acts while you talk. Say "stop" or press Esc to interrupt. Type /talk again or press Esc twice to end.'

/** One line for the user about an event of the voice process, or nothing. */
export function describe(event) {
  switch (event.type) {
    case 'heard': return event.final ? `You: ${event.text}` : undefined
    case 'say': return `Agent: ${event.text}`
    // superseded: the task goes on together with what was said next
    case 'task': return ['completed', 'superseded'].includes(event.outcome) ? undefined : `(${event.outcome}) ${event.text}`
    case 'error': return `Error: ${event.text}`
    default: return undefined
  }
}

export class VoiceControl {
  #run

  /**
   * @param ctx plugin context with `llm` and `attachments`
   * @param command `{ command, args, env }` that starts the voice process
   */
  constructor(ctx, command, { start = spawn, bridge = startModelBridge } = {}) {
    this.ctx = ctx
    this.command = command
    this.start = start
    this.bridge = bridge
  }

  get running() {
    return this.#run !== undefined
  }

  async toggle(route) {
    return this.#run ? this.#stop() : this.#begin(route)
  }

  async dispose() {
    if (this.#run) await this.#stop()
  }

  async #begin(route) {
    const run = { lines: [], state: 'Starting', stderr: '' }
    this.#run = run
    try {
      run.bridge = await this.bridge(this.ctx, route)
    } catch (error) {
      this.#run = undefined
      throw error
    }
    const { command, args, env } = this.command
    run.child = this.start(command, args, {
      env: { ...process.env, ...env, SKYDIVE_API_BASE_URL: run.bridge.url, SKYDIVE_API_TOKEN: run.bridge.token, SKYDIVE_MODEL: route.model,
        ...(route.coordSpace && { SKYDIVE_MCP_COORD_SPACE: route.coordSpace }) },
      stdio: ['pipe', 'pipe', 'pipe'],
      windowsHide: true,
    })
    run.child.stdin.on('error', () => {}) // it has already ended
    run.child.stderr.on('data', (data) => { run.stderr = (run.stderr + data).slice(-4000) })
    run.ended = new Promise((resolve) => {
      run.child.once('error', (error) => { run.stderr += error.message; resolve() })
      run.child.once('close', resolve)
    }).then(() => {
      run.bridge.close()
      if (this.#run === run) this.#run = undefined
    })
    const ready = new Promise((resolve) => {
      createInterface({ input: run.child.stdout }).on('line', (line) => {
        const event = JSON.parse(line)
        if (event.type === 'state') run.state = event.text
        const text = describe(event)
        if (text && text !== run.lines.at(-1)) run.lines = [...run.lines, text].slice(-KEPT_LINES)
        if (event.type === 'ready') resolve('ready')
        if (event.type === 'needs') resolve(event)
      })
    })
    let timer
    const first = await Promise.race([
      ready,
      run.ended.then(() => 'ended'),
      new Promise((resolve) => { timer = setTimeout(resolve, FIRST_ANSWER_MS, 'waiting') }),
    ])
    clearTimeout(timer)
    if (first === 'ended') {
      const reason = run.lines.at(-1) ?? run.stderr.trim().split('\n').at(-1) ?? 'unknown reason'
      return { kind: 'error', text: `Voice control did not start. ${reason}` }
    }
    if (first.type === 'needs') return { kind: 'success', text: first.text }
    if (first === 'waiting') {
      return { kind: 'success', text: `Still preparing: the first start downloads the speech recognition (about 230 MB). The bar at the bottom of the screen says when it listens. ${HELP}` }
    }
    return { kind: 'success', text: `Listening. ${HELP}` }
  }

  async #stop() {
    const run = this.#run
    run.child.stdin.end('quit\n')
    const timer = setTimeout(() => run.child.kill(), QUIT_MS)
    await run.ended
    clearTimeout(timer)
    return { kind: 'success', text: ['Voice control ended.', ...run.lines].join('\n') }
  }
}
