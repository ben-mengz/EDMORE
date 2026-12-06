// The twins' MCP tool code is edited in each twin's Workbench (its "MCP tools" tab). The Workbench saves the person's
// copy as tools/<twin>_mcp_server.py in the app's data folder (the twin gets that path as <TWIN>_MCP_EDIT) or deletes
// it to go back to the twin's own code. This watcher sees the change, restarts that twin's MCP server, and writes how
// that went next to the copy (<copy>.status.json), which the Workbench shows.
import { watch } from 'node:fs'
import { mkdir, stat, writeFile } from 'node:fs/promises'
import { join } from 'node:path'

export const statusPath = path => `${path}.status.json`

async function signature(path) {
  try { const s = await stat(path); return `${s.size}:${s.mtimeMs}` } catch { return 'none' }
}

// directory: the tools folder; path(key): that twin's copy; restart(key) -> { ok, restarted, error, log }
export async function watchEditedTools({ directory, keys, path, restart, delayMs = 400, now = () => Date.now() / 1000, watchDir = watch }) {
  await mkdir(directory, { recursive: true })
  const seen = {}, timers = {}, queue = {}
  for (const key of keys) seen[key] = await signature(path(key))

  const check = async key => {
    const current = await signature(path(key))
    if (current === seen[key]) return
    seen[key] = current
    let result
    try { result = await restart(key) } catch (error) { result = { ok: false, restarted: false, error: error.message } }
    await writeFile(statusPath(path(key)), JSON.stringify({ ok: !!result.ok, restarted: !!result.restarted, error: result.error || '',
      log: String(result.log || '').slice(-6000), time: now() }))
  }
  // one restart at a time per twin; a save during a restart is checked again after it
  const schedule = key => {
    clearTimeout(timers[key])
    timers[key] = setTimeout(() => { queue[key] = (queue[key] || Promise.resolve()).then(() => check(key)).catch(() => {}) }, delayMs)
  }
  const names = Object.fromEntries(keys.map(key => [path(key).split(/[\\/]/).pop(), key]))
  const watcher = watchDir(directory, (event, name) => {
    const key = names[String(name || '')]
    if (key) schedule(key)
    else if (!name) keys.forEach(schedule)                 // some platforms do not say which file changed
  })
  return { close: () => { watcher.close(); keys.forEach(key => clearTimeout(timers[key])) }, check, settled: key => queue[key] || Promise.resolve() }
}

export const editedToolsDir = dataDir => join(dataDir, 'tools')
