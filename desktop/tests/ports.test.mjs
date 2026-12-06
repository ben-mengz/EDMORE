import test from 'node:test'
import assert from 'node:assert/strict'
import { mkdtemp, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { createServer } from 'node:net'
import { defaultPorts, onlyViewChanged, portFree, readPorts, requireFree, savePorts, validatePorts, viewQuery } from '../ports.mjs'
import { builtinMcpRows, pluginPatch } from '../plugins.mjs'

test('the defaults are the twins\' own ports', () => {
  assert.deepEqual(validatePorts({}), { tem: { api: 7524, page: 8770, workbench: 8780, mcp: 8000, instrument: 'titan_3217', layout: 'twin', float: false }, sem: { api: 8300, page: 8310, workbench: 8320, mcp: 8001, layout: 'twin', float: false } })
  assert.deepEqual(validatePorts({}), JSON.parse(JSON.stringify(defaultPorts)))
})

test('ports are checked: a number from 1024 to 65535, every one different', () => {
  assert.throws(() => validatePorts({ tem: { mcp: 80 } }), /portInvalid:tem.mcp/)
  assert.throws(() => validatePorts({ tem: { mcp: 'x' } }), /portInvalid:tem.mcp/)
  assert.throws(() => validatePorts({ sem: { mcp: 8000 } }), /portDuplicate:8000/)
  assert.equal(validatePorts({ tem: { mcp: '9000' } }).tem.mcp, 9000)
})

test('the TEM twin stands for the Titan by default; the Talos can be chosen, nothing else', () => {
  assert.equal(validatePorts({ tem: { instrument: 'talos_f200x' } }).tem.instrument, 'talos_f200x')
  assert.throws(() => validatePorts({ tem: { instrument: '../x' } }), /instrumentInvalid/)
})

test('each twin window has a UI layout chosen before it opens, from that twin\'s own layouts', () => {
  const value = validatePorts({ tem: { layout: 'jeol', float: true }, sem: { layout: 'tescan' } })
  assert.deepEqual([value.tem.layout, value.tem.float, value.sem.layout, value.sem.float], ['jeol', true, 'tescan', false])
  assert.throws(() => validatePorts({ tem: { layout: 'tescan' } }), /layoutInvalid:tem.tescan/)
  assert.throws(() => validatePorts({ tem: { layout: '"><x' } }), /layoutInvalid/)
  assert.equal(validatePorts({ tem: { float: 'yes' } }).tem.float, false)
  assert.equal(viewQuery({ layout: 'zeiss', float: true }), 'skin=zeiss&float=1&layoutmenu=0')
  assert.equal(viewQuery(), 'skin=twin&layoutmenu=0')
  assert.equal(onlyViewChanged({ api: 1, layout: 'twin' }, { api: 1, layout: 'zeiss', float: true }), true)
  assert.equal(onlyViewChanged({ api: 1, layout: 'twin' }, { api: 2, layout: 'zeiss' }), false)
})

test('ports are saved in the data folder and read back; a missing or broken file gives the defaults', async () => {
  const folder = await mkdtemp(join(tmpdir(), 'ports-'))
  assert.equal((await readPorts(folder)).sem.mcp, 8001)
  await savePorts(folder, { sem: { mcp: 9101 } })
  assert.equal((await readPorts(folder)).sem.mcp, 9101)
  await writeFile(join(folder, 'ports.json'), '{')
  assert.equal((await readPorts(folder)).sem.mcp, 8001)
})

test('a port another program listens on is reported by number', async () => {
  const server = createServer()
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
  const { port } = server.address()
  assert.equal(await portFree(port), false)
  await assert.rejects(requireFree([port]), new RegExp(`portBusy:${port}`))
  await new Promise(resolve => server.close(resolve))
  assert.equal(await portFree(port), true)
})

test('the twins\' MCP servers reach the assistant unless switched off', () => {
  const builtins = [{ id: 'tem_twin', title: 'TEM', url: 'http://127.0.0.1:8000/mcp' }, { id: 'sem_twin', title: 'SEM', url: 'http://127.0.0.1:8001/mcp' }]
  const state = { added: [], disabled: {}, builtinOff: { sem_twin: true } }
  assert.deepEqual(builtinMcpRows(builtins, state).map(row => [row.id, row.enabled, row.source]), [['tem_twin', true, 'builtin'], ['sem_twin', false, 'builtin']])
  const [insert] = pluginPatch(state, builtins)
  assert.deepEqual(insert.insert.map(row => [row.id, row.name, row.config.serverName, row.config.url]),
    [['builtin-mcp-tem_twin', '@deepseek-ai/dsh-mcp-client', 'tem_twin', 'http://127.0.0.1:8000/mcp']])
})
