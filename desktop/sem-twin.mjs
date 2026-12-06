// Owns the SEM Digital Twin (a simulated Zeiss GeminiSEM 500): one Python process holding the simulation, its EM API
// port, the twin page and the Workbench it serves, and the twin's own MCP server (twin-mcp.mjs). The simulation lives
// in that process, so the page is only a view: its window can be closed and opened again without losing the state.
// The app carries the twin only (vendor/sem-twin/PROVENANCE.md): nothing here reaches a real microscope.
// Ports (ports.mjs): EM API `api` (default 8300), twin page `page` (8310), Workbench `workbench` (8320), MCP `mcp` (8001).
import { spawn } from 'node:child_process'
import { defaultPorts, requireFree, viewQuery } from './ports.mjs'
import { TwinBase } from './twin.mjs'

export const semTwinPageUrl = (pagePort, view) => `http://127.0.0.1:${pagePort}/?${viewQuery(view)}`

export class SemTwinController extends TwinBase {
  constructor({ python, root, createWindow, mcp, ports = () => defaultPorts.sem, free, launch = spawn, startupMs = 120000, stopMs = 8000, env = process.env }) {
    super({ python, root, createWindow, mcp, ports, free, launch, startupMs, stopMs, env, label: 'SEM digital twin' })
  }

  pageUrl() { return semTwinPageUrl(this.state.ports.page, this.ports()) }

  async open() {
    await this.start()
    if (!this.window || this.window.isDestroyed()) this.window = this.createWindow(this.pageUrl())
    this.window.show()
    this.window.focus()
  }

  async launchTwin() {
    this.publish({ phase: 'starting', error: '', mcpError: '' })
    const ports = { ...this.ports() }
    let child
    try {
      await requireFree([ports.api, ports.page, ports.workbench, ...(this.mcp ? [ports.mcp] : [])], this.free)
      child = this.launch(this.python, ['-m', 'sem_twin', '--no-browser', '--api-port', String(ports.api), '--page-port', String(ports.page),
        '--workbench-port', String(ports.workbench)], {
        cwd: this.root, stdio: ['ignore', 'pipe', 'pipe'], windowsHide: true,
        env: { ...this.env, PYTHONPATH: this.root, PYTHONUNBUFFERED: '1', PYTHONDONTWRITEBYTECODE: '' } })
    } catch (error) { this.publish({ phase: 'error', error: error.message }); throw error }
    this.child = child
    let log = ''
    await new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error('The SEM digital twin took too long to start.')), this.startupMs)
      const finish = action => value => { clearTimeout(timer); action(value) }
      const ready = finish(resolve), failed = finish(reject)
      const read = chunk => {
        log = (log + chunk).slice(-6000)
        // Printed after the EM API port, the page and the Workbench are listening.
        if (log.includes('twin ready')) ready()
      }
      child.stdout?.on('data', read)
      child.stderr?.on('data', read)
      child.once('error', failed)
      child.once('exit', code => {
        failed(new Error(`The SEM digital twin stopped during startup (${code}).`))
        this.exited(child, code, log)
      })
    }).then(() => this.mcp?.start(ports.mcp)).catch(error => this.failed(error))
    this.publish({ phase: 'running', error: '', ports })
  }

  // The page is a view of the running twin: losing it (closed or crashed) loses nothing, and the next open makes a new one.
  windowLost(window) {
    if (this.window !== window) return
    this.closeWindow()
  }
}
