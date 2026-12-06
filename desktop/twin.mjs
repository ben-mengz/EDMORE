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

// The page's UI layout menu (tem_twin3/web/uikit.js) reloads the page with another ?skin= (also float, seed, minsize).
// That is the only navigation the engine window allows: same page, same link, only those parameters changed. It starts
// a new simulation, as it does in a browser.
const LAYOUT_PARAMS = new Set(['skin', 'float', 'seed', 'minsize'])
export function isLayoutChange(from, to) {
  let a, b
  try { a = new URL(from); b = new URL(to) } catch { return false }
  if (a.protocol !== b.protocol || a.host !== b.host || a.pathname !== b.pathname || a.hash !== b.hash) return false
  const rest = url => [...url.searchParams].filter(([key]) => !LAYOUT_PARAMS.has(key)).map(pair => pair.join('=')).sort().join('&')
  return rest(a) === rest(b)
}

// The twin pages' "Python workbench" link opens a new window on the twin's Workbench server. The engine windows send
// exactly those links to the app's Workbench window; any other new window stays refused.
export function isWorkbenchLink(target, workbenchPort) {
  let url
  try { url = new URL(target) } catch { return false }
  return url.protocol === 'http:' && ['127.0.0.1', 'localhost'].includes(url.hostname) && Number(url.port) === Number(workbenchPort)
}

// The last lines of a twin's console output, for an error message (the panel shows it; the app log keeps it).
export function logTail(log, lines = 20) {
  return String(log || '').trim().split(/\r?\n/).slice(-lines).join('\n')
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
  constructor({ python, root, createWindow, mcp, ports = () => defaultPorts.tem, free, launch = spawn, port = freePort, startupMs = 120000, stopMs = 8000,
    revealMs = 20000, env = process.env }) {
    super({ python, root, createWindow, mcp, ports, free, launch, port, startupMs, stopMs, revealMs, env, label: 'TEM digital twin' })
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
    // Startup failures carry the twin's last console lines, so the panel and the app log say why.
    const withLog = message => {
      const tail = logTail(log)
      console.error(`${this.label}: ${message}${tail ? `\n${tail}` : ''}`)
      return new Error(tail ? `${message}\n\n${tail}` : message)
    }
    await new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(withLog('The digital twin took too long to start.')), this.startupMs)
      // The twin's page does the simulation. A page in a window that was never shown can be held back by the system
      // (macOS stopped it after a microscope change in Twins & ports until the window was opened), so a page that is
      // not ready after revealMs is shown without taking the focus.
      const reveal = setTimeout(() => {
        const window = this.window
        if (window && !window.isDestroyed?.() && !window.isVisible?.()) {
          console.error(`${this.label}: not ready after ${this.revealMs / 1000} s; showing its window`)
          window.showInactive?.()
        }
      }, this.revealMs)
      let settled = false
      const finish = action => value => { settled = true; clearTimeout(timer); clearTimeout(reveal); action(value) }
      const ready = finish(resolve), failed = finish(reject)
      let seen = 0
      const read = chunk => {
        // Output of a twin that is being stopped (its MCP client disconnecting, ...) must not open a window: that
        // window would take the next start's place, whose page then never connects (Stop, Start: "took too long").
        if (this.child !== child) return
        log = (log + chunk).slice(-6000)
        // The page may only connect once the link port is open.
        if (!this.window && log.includes('Waiting for the twin page')) {
          try { this.window = this.createWindow(twinPageUrl(this.root, linkPort)) }
          catch (error) { failed(error) }
        }
        if (log.includes('Twin ready')) ready()
        // The twin says it cannot finish its start: no point waiting for the timeout.
        else if (/Could not prepare the twin|Not started:/.test(log.slice(seen))) failed(withLog('The digital twin could not start.'))
        seen = Math.max(0, log.length - 64)
      }
      child.stdout?.on('data', read)
      child.stderr?.on('data', read)
      child.once('error', failed)
      child.once('exit', code => {
        if (!settled) failed(withLog(`The digital twin stopped during startup (${code}).`))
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
