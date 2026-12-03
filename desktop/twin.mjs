// Owns the TEM Digital Twin (Talos F200X): the Python AutoScript server with its Workbench, one engine window, and the
// twin's own MCP server (twin-mcp.mjs).
// Twin 3 keeps its simulation in the page, and a second page would be a new simulation, so the same window
// lives for the whole run: opening shows it and closing only hides it.
// Ports (ports.mjs): AutoScript `api` (default 7524), Workbench `workbench` (8780) and MCP `mcp` (8000). The link
// port between the server and the page is internal.
import { spawn } from 'node:child_process'
import { EventEmitter } from 'node:events'
import { createServer } from 'node:net'
import { join } from 'node:path'
import { pathToFileURL } from 'node:url'
import { defaultPorts, requireFree } from './ports.mjs'

export function freePort() {
  return new Promise((resolve, reject) => {
    const server = createServer()
    server.once('error', reject)
    server.listen(0, '127.0.0.1', () => {
      const { port } = server.address()
      server.close(() => resolve(port))
    })
  })
}

export function twinPageUrl(root, linkPort) {
  return `${pathToFileURL(join(root, 'tem_twin3', 'web', 'tem-alignment-twin.html')).href}?link=${linkPort}&link-host=127.0.0.1`
}

export function stopProcess(child, ms) {
  return new Promise(resolve => {
    if (!child || child.exitCode !== null || child.signalCode !== null) return resolve()
    const timer = setTimeout(() => { child.kill('SIGKILL'); resolve() }, ms)
    child.once('exit', () => { clearTimeout(timer); resolve() })
    child.kill()
  })
}

// Shared by the TEM and SEM controllers: the MCP server follows the twin, and can be restarted on its own.
export class TwinBase extends EventEmitter {
  constructor(options) {
    super()
    Object.assign(this, options)
    this.state = { phase: 'stopped', error: '', mcpError: '', ports: null }
    // A broken edit in the tool editor stops only the MCP server; the twin keeps running and the panel says so.
    this.mcp?.on('lost', reason => { if (this.state.phase === 'running') this.publish({ mcpError: reason }) })
  }

  publish(patch) {
    this.state = { ...this.state, ...patch }
    this.emit('state', this.state)
  }

  start() {
    if (this.state.phase === 'running') return Promise.resolve()
    this.starting ??= this.launchTwin().finally(() => { this.starting = undefined })
    return this.starting
  }

  async restartMcp() {
    if (this.state.phase !== 'running' || !this.mcp) throw new Error('twinNotRunning')
    this.publish({ mcpError: '' })
    try { await this.mcp.start(this.state.ports.mcp) }
    catch (error) { this.publish({ mcpError: error.message }); throw error }
  }

  async failed(error) {
    await this.stop()
    this.publish({ phase: 'error', error: error.message })
    throw error
  }

  closeWindow() {
    const window = this.window
    this.window = undefined
    if (window && !window.isDestroyed()) window.destroy()
  }

  exited(child, code, log) {
    if (this.child !== child) return
    this.child = undefined
    this.closeWindow()
    if (this.state.phase === 'running') {
      console.error(`${this.label} exited (${code}): ${log}`)
      void this.mcp?.stop()
      this.publish({ phase: 'error', error: `The ${this.label} stopped unexpectedly.`, ports: null })
    }
  }

  async stop() {
    const child = this.child
    this.child = undefined
    this.closeWindow()
    await this.mcp?.stop()
    await stopProcess(child, this.stopMs)
    this.publish({ phase: 'stopped', error: '', mcpError: '', ports: null })
  }
}

export class TwinController extends TwinBase {
  constructor({ python, root, createWindow, mcp, ports = () => defaultPorts.tem, free, launch = spawn, port = freePort, startupMs = 120000, stopMs = 8000, env = process.env }) {
    super({ python, root, createWindow, mcp, ports, free, launch, port, startupMs, stopMs, env, label: 'TEM digital twin' })
  }

  async open() {
    if (this.window?.isDestroyed()) await this.stop()
    await this.start()
    this.window.show()
    this.window.focus()
  }

  async launchTwin() {
    this.publish({ phase: 'starting', error: '', mcpError: '' })
    const ports = { ...this.ports() }
    let child, linkPort
    try {
      await requireFree([ports.api, ports.workbench, ...(this.mcp ? [ports.mcp] : [])], this.free)
      linkPort = await this.port()
      child = this.launch(this.python, ['-m', 'tem_twin3', '--no-browser', '--port', String(ports.api), '--link-port', String(linkPort),
        '--workbench-port', String(ports.workbench), ...(ports.instrument ? ['--instrument', ports.instrument] : [])], {
        cwd: this.root, stdio: ['ignore', 'pipe', 'pipe'], windowsHide: true,
        env: { ...this.env, PYTHONPATH: this.root, PYTHONUNBUFFERED: '1', PYTHONDONTWRITEBYTECODE: '' } })
    } catch (error) { this.publish({ phase: 'error', error: error.message }); throw error }
    this.child = child
    let log = ''
    await new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error('The digital twin took too long to start.')), this.startupMs)
      const finish = action => value => { clearTimeout(timer); action(value) }
      const ready = finish(resolve), failed = finish(reject)
      const read = chunk => {
        log = (log + chunk).slice(-6000)
        // The page may only connect once the link port is open.
        if (!this.window && log.includes('Waiting for the twin page')) {
          try { this.window = this.createWindow(twinPageUrl(this.root, linkPort)) }
          catch (error) { failed(error) }
        }
        if (log.includes('Twin ready')) ready()
      }
      child.stdout?.on('data', read)
      child.stderr?.on('data', read)
      child.once('error', failed)
      child.once('exit', code => {
        failed(new Error(`The digital twin stopped during startup (${code}).`))
        this.exited(child, code, log)
      })
    }).then(() => this.mcp?.start(ports.mcp)).catch(error => this.failed(error))
    this.publish({ phase: 'running', error: '', ports })
  }

  // The simulation lives in the page, so a lost window means a lost simulation and a server with nothing to answer.
  async engineLost(window) {
    if (this.window !== window) return
    await this.stop()
    this.publish({ phase: 'error', error: 'The digital twin window closed unexpectedly. Open it again to start a new simulation.' })
  }
}
