// The MCP server of one twin: the twin's own mcp_server.py (tem_twin3 or sem_twin), started through
// runtime/twin_mcp.py on http://127.0.0.1:<mcp port>/mcp, or the person's edited copy of that file (tool editor).
// It listens on this computer only and asks for no token: it drives a simulation, never a microscope.
import { spawn } from 'node:child_process'
import { EventEmitter } from 'node:events'
import { existsSync } from 'node:fs'
import { connect } from 'node:net'

export function endChild(child, ms = 8000) {
  return new Promise(resolve => {
    if (!child || child.exitCode !== null || child.signalCode !== null) return resolve()
    const timer = setTimeout(() => { child.kill('SIGKILL'); resolve() }, ms)
    child.once('exit', () => { clearTimeout(timer); resolve() })
    child.kill()
  })
}

export const listening = port => new Promise(resolve => {
  const socket = connect({ host: '127.0.0.1', port })
  const finish = value => { socket.destroy(); resolve(value) }
  socket.setTimeout(1000, () => finish(false))
  socket.once('connect', () => finish(true))
  socket.once('error', () => finish(false))
})

export class TwinMcp extends EventEmitter {
  // args(port) returns the server's own arguments (after --); edited() returns the edited copy's path, if any.
  constructor({ python, root, package: pkg, launcher, args, edited = () => '', launch = spawn, probe = listening, env = process.env, startupMs = 60000 }) {
    super()
    Object.assign(this, { python, root, pkg, launcher, args, edited, launch, probe, env, startupMs })
    this.log = ''
  }

  append(text) {
    this.log = (this.log + text).slice(-60000)
    this.emit('log', text)
  }

  async start(port) {
    await this.stop()
    const edited = this.edited()
    const source = edited && existsSync(edited) ? [edited] : []
    this.append(`\n--- ${new Date().toLocaleTimeString()} starting ${this.pkg} MCP on port ${port}${source.length ? ` from ${edited}` : ''} ---\n`)
    const child = this.launch(this.python, [this.launcher, this.pkg, ...source, '--', ...this.args(port)], {
      cwd: this.root, stdio: ['ignore', 'pipe', 'pipe'], windowsHide: true,
      env: { ...this.env, PYTHONPATH: this.root, PYTHONUNBUFFERED: '1', PYTHONIOENCODING: 'utf-8', NO_COLOR: '1', FASTMCP_LOG_LEVEL: 'INFO' } })
    this.child = child
    child.stdout?.on('data', chunk => this.append(chunk.toString()))
    child.stderr?.on('data', chunk => this.append(chunk.toString()))
    child.once('exit', code => {
      this.append(`--- MCP server exited (${code}) ---\n`)
      if (this.child !== child) return
      this.child = undefined
      this.emit('lost', `MCP server stopped (${code})`)
    })
    const deadline = Date.now() + this.startupMs
    for (;;) {
      if (this.child !== child) throw new Error(`The ${this.pkg} MCP server stopped during startup. ${this.log.slice(-600)}`)
      if (await this.probe(port)) return
      if (Date.now() > deadline) throw new Error(`The ${this.pkg} MCP server took too long to start.`)
      await new Promise(resolve => setTimeout(resolve, 300))
    }
  }

  async stop() {
    const child = this.child
    this.child = undefined
    await endChild(child)
  }
}
