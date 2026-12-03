import { test } from 'node:test'
import assert from 'node:assert/strict'
import { mkdtemp, readFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { McpSelection } from '../src/mcp-selection.ts'

const servers = () => [{ server: 'tem_twin', tools: 41 }, { server: 'sem_twin', tools: 15 }, { server: 'tango', tools: 12 }]

test('every server is on in a new conversation', async () => {
  const selection = new McpSelection(join(await mkdtemp(join(tmpdir(), 'mcp-')), 'selection.json'), servers)
  assert.deepEqual(selection.state('s1').servers.map(item => item.on), [true, true, true])
  assert.equal(selection.denial('s1', 'mcp__tango__twin_sem_1_grab'), undefined)
  assert.equal(selection.prompt('s1'), '')
})

test('a server switched off is refused and named only in that conversation, and the choice is kept', async () => {
  const path = join(await mkdtemp(join(tmpdir(), 'mcp-')), 'selection.json')
  const selection = new McpSelection(path, servers)
  const state = await selection.update('s1', { on: ['tem_twin', 'sem_twin'] })
  assert.deepEqual(state.servers.map(item => [item.server, item.on]), [['tem_twin', true], ['sem_twin', true], ['tango', false]])
  assert.match(selection.denial('s1', 'mcp__tango__twin_sem_1_grab'), /switched off/)
  assert.equal(selection.denial('s1', 'mcp__sem_twin__acquire_image'), undefined)
  assert.equal(selection.denial('s2', 'mcp__tango__twin_sem_1_grab'), undefined)
  assert.equal(selection.denial('s1', 'tango_twin'), undefined)
  assert.match(selection.prompt('s1'), /tango/)
  const reloaded = new McpSelection(path, servers)
  await reloaded.load()
  assert.equal(reloaded.state('s1').servers[2].on, false)
  assert.deepEqual(JSON.parse(await readFile(path, 'utf8')).off, { s1: ['tango'] })
  await reloaded.update('s1', { on: ['tem_twin', 'sem_twin', 'tango'] })
  assert.deepEqual(JSON.parse(await readFile(path, 'utf8')).off, {})
})

test('rejects a malformed selection', async () => {
  const selection = new McpSelection(join(await mkdtemp(join(tmpdir(), 'mcp-')), 'selection.json'), servers)
  await assert.rejects(selection.update('s1', { on: 'tango' }), /Invalid/)
})
