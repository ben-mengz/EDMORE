import { test } from 'node:test'
import assert from 'node:assert/strict'
import { mkdtemp, readFile, rm, writeFile } from 'node:fs/promises'
import { existsSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { statusPath, watchEditedTools } from '../mcp-tools-watch.mjs'

async function setup(restart) {
  const directory = await mkdtemp(join(tmpdir(), 'mcp-watch-'))
  const path = key => join(directory, `${key}_mcp_server.py`)
  let listener
  const watcher = await watchEditedTools({ directory, keys: ['tem', 'sem'], path, restart, delayMs: 1, now: () => 42,
    watchDir: (dir, fn) => { listener = fn; return { close() {} } } })
  return { directory, path, watcher, fire: name => listener('change', name) }
}

test('a saved copy restarts that twin\'s MCP server once and records the result for the Workbench', async () => {
  const calls = []
  const { directory, path, watcher, fire } = await setup(async key => { calls.push(key); return { ok: true, restarted: true } })
  await writeFile(path('tem'), 'print(1)\n')
  fire('tem_mcp_server.py'); fire('tem_mcp_server.py')
  await new Promise(resolve => setTimeout(resolve, 20)); await watcher.settled('tem')
  assert.deepEqual(calls, ['tem'])
  assert.deepEqual(JSON.parse(await readFile(statusPath(path('tem')), 'utf8')), { ok: true, restarted: true, error: '', log: '', time: 42 })
  fire('tem_mcp_server.py.status.json')                 // its own status file changes nothing
  fire('tem_mcp_server.py')                             // nor does an event without a change to the code
  await new Promise(resolve => setTimeout(resolve, 20)); await watcher.settled('tem')
  assert.deepEqual(calls, ['tem'])
  await rm(directory, { recursive: true })
})

test('deleting the copy (back to the twin\'s code) restarts too, and a failed start is reported with its log', async () => {
  const calls = []
  const { directory, path, watcher, fire } = await setup(async key => { calls.push(key); return calls.length === 1 ? { ok: true, restarted: true } : { ok: false, error: 'stopped', log: 'Traceback …' } })
  await writeFile(path('sem'), 'x = 1\n')
  fire('sem_mcp_server.py'); await new Promise(resolve => setTimeout(resolve, 20)); await watcher.settled('sem')
  await rm(path('sem'))
  fire('sem_mcp_server.py'); await new Promise(resolve => setTimeout(resolve, 20)); await watcher.settled('sem')
  assert.deepEqual(calls, ['sem', 'sem'])
  const status = JSON.parse(await readFile(statusPath(path('sem')), 'utf8'))
  assert.equal(status.ok, false); assert.equal(status.error, 'stopped'); assert.match(status.log, /Traceback/)
  assert.equal(existsSync(statusPath(path('tem'))), false)
  await rm(directory, { recursive: true })
})

test('a copy that was already there when the app started causes no restart', async () => {
  const directory = await mkdtemp(join(tmpdir(), 'mcp-watch-'))
  const path = key => join(directory, `${key}_mcp_server.py`)
  await writeFile(path('tem'), 'y = 2\n')
  const calls = []
  let listener
  const watcher = await watchEditedTools({ directory, keys: ['tem'], path, restart: async key => { calls.push(key); return { ok: true } }, delayMs: 1,
    watchDir: (dir, fn) => { listener = fn; return { close() {} } } })
  listener('rename', null)
  await new Promise(resolve => setTimeout(resolve, 20)); await watcher.settled('tem')
  assert.deepEqual(calls, [])
  await rm(directory, { recursive: true })
})
