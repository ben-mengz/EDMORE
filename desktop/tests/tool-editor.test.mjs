import test from 'node:test'
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { existsSync } from 'node:fs'
import { mkdtemp, readFile, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { ToolEditor, editedPath } from '../tool-editor.mjs'

const python = ['python3', 'python'].find(name => { try { execFileSync(name, ['--version']); return true } catch { return false } })

async function fixture(phase = 'running') {
  const folder = await mkdtemp(join(tmpdir(), 'tools-'))
  const original = join(folder, 'mcp_server.py')
  await writeFile(original, 'def status():\n    return 1\n')
  const restarts = []
  const controller = { state: { phase, mcpError: '' }, async restartMcp() { restarts.push('restart') } }
  const editor = new ToolEditor({ python, caller: '/mcp_call.py', directory: join(folder, 'tools'),
    twins: { tem: { controller, server: { log: 'log' }, original, url: () => 'http://127.0.0.1:8000/mcp' } } })
  return { editor, folder, original, restarts }
}

test('reads the twin\'s own code until there is an edited copy', { skip: !python }, async () => {
  const { editor, original } = await fixture()
  const read = await editor.read('tem')
  assert.equal(read.edited, false)
  assert.equal(read.path, original)
  assert.match(read.source, /def status/)
})

test('saving writes the copy and restarts the MCP server; the original is not touched', { skip: !python }, async () => {
  const { editor, folder, original, restarts } = await fixture()
  const result = await editor.save('tem', 'def status():\n    return 2\n')
  assert.equal(result.saved, true); assert.equal(result.restarted, true)
  assert.deepEqual(restarts, ['restart'])
  assert.match(await readFile(editedPath(join(folder, 'tools'), 'tem'), 'utf8'), /return 2/)
  assert.match(await readFile(original, 'utf8'), /return 1/)
  assert.equal((await editor.read('tem')).edited, true)
  await editor.reset('tem')
  assert.equal(existsSync(editedPath(join(folder, 'tools'), 'tem')), false)
})

test('code with a syntax error is not saved, and the error names the line', { skip: !python }, async () => {
  const { editor, folder, restarts } = await fixture()
  const result = await editor.save('tem', 'def status(:\n    return 2\n')
  assert.equal(result.saved, false)
  assert.match(result.error, /Line 1/)
  assert.deepEqual(restarts, [])
  assert.equal(existsSync(editedPath(join(folder, 'tools'), 'tem')), false)
})

test('a stopped twin keeps the saved copy for its next start, and Run asks for the twin first', { skip: !python }, async () => {
  const { editor } = await fixture('stopped')
  const result = await editor.save('tem', 'x = 1\n')
  assert.equal(result.restarted, false)
  await assert.rejects(editor.invoke('tem', 'status', {}), /twinNotRunning/)
  await assert.rejects(async () => editor.invoke('tem', 'bad name!', {}), /Choose a tool/)
})
