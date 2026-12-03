// The tool editor (panel: Tool editor): the Python code each twin's MCP server exposes to the assistant and to other
// MCP clients. The code is the twin's own mcp_server.py; an edit is saved as a copy in the app's data folder
// (tools/<twin>_mcp_server.py), which the MCP server runs from then on (runtime/twin_mcp.py). Saving restarts that
// MCP server; the twin and its simulation keep running. Run calls one tool through the MCP server, exactly as the
// assistant would, so the twin really carries it out.
import { execFile } from 'node:child_process'
import { existsSync } from 'node:fs'
import { mkdir, readFile, rm, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import { promisify } from 'node:util'

const run = promisify(execFile)
export const editedPath = (directory, key) => join(directory, `${key}_mcp_server.py`)
const checkSyntax = 'import ast,sys\nsource=sys.stdin.read()\ntry:\n    ast.parse(source)\nexcept SyntaxError as e:\n    print(f"Line {e.lineno}: {e.msg}\\n{(e.text or \'\').rstrip()}")\n    sys.exit(1)\n'

export class ToolEditor {
  constructor({ python, caller, directory, twins, exec = run }) {
    Object.assign(this, { python, caller, directory, twins, exec })
  }

  twin(key) {
    const twin = this.twins[key]
    if (!twin) throw new Error('Unknown twin')
    return twin
  }

  async read(key) {
    const twin = this.twin(key), path = editedPath(this.directory, key)
    const edited = existsSync(path)
    return { twin: key, edited, path: edited ? path : twin.original, source: await readFile(edited ? path : twin.original, 'utf8'),
      url: twin.url(), phase: twin.controller.state.phase, mcpError: twin.controller.state.mcpError, log: twin.server.log }
  }

  async syntax(source) {
    try { await this.python_(['-c', checkSyntax], source); return '' }
    catch (error) { return (error.stdout || error.message).trim() }
  }

  python_(args, input) {
    return new Promise((resolve, reject) => {
      const child = execFile(this.python, args, { windowsHide: true, timeout: 20000, maxBuffer: 1024 * 1024 }, (error, stdout, stderr) => {
        if (error) reject(Object.assign(error, { stdout, stderr })); else resolve({ stdout, stderr })
      })
      child.stdin.end(input)
    })
  }

  async restart(key) {
    const twin = this.twin(key)
    if (twin.controller.state.phase !== 'running') return { ok: true, restarted: false }
    try { await twin.controller.restartMcp(); return { ok: true, restarted: true } }
    catch (error) { return { ok: false, restarted: false, error: error.message, log: twin.server.log.slice(-6000) } }
  }

  async save(key, source) {
    this.twin(key)
    if (typeof source !== 'string' || !source.trim() || source.length > 2_000_000) throw new Error('The code is empty or too large.')
    const problem = await this.syntax(source)
    if (problem) return { ok: false, saved: false, error: `Syntax error, not saved. ${problem}` }
    await mkdir(this.directory, { recursive: true })
    await writeFile(editedPath(this.directory, key), source)
    return { saved: true, ...await this.restart(key) }
  }

  async reset(key) {
    this.twin(key)
    await rm(editedPath(this.directory, key), { force: true })
    return { saved: true, ...await this.restart(key) }
  }

  async call(key, operation, tool, args) {
    const twin = this.twin(key)
    if (twin.controller.state.phase !== 'running') throw new Error('twinNotRunning')
    const argv = [this.caller, twin.url(), operation, ...(operation === 'call' ? [tool, JSON.stringify(args ?? {})] : [])]
    try {
      const { stdout } = await this.exec(this.python, argv, { windowsHide: true, timeout: 15 * 60 * 1000, maxBuffer: 64 * 1024 * 1024 })
      return JSON.parse(stdout)
    } catch (error) {
      return { ok: false, error: error.stdout ? String(error.stdout).slice(-4000) : error.message, traceback: String(error.stderr || '').slice(-6000) }
    }
  }

  list(key) { return this.call(key, 'list') }
  invoke(key, tool, args) {
    if (typeof tool !== 'string' || !/^[A-Za-z0-9_.-]{1,80}$/.test(tool)) throw new Error('Choose a tool')
    if (!args || typeof args !== 'object' || Array.isArray(args)) throw new Error('Arguments must be a JSON object')
    return this.call(key, 'call', tool, args)
  }
}
