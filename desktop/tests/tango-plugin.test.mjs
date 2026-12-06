// The one-click Tango plugin (docs/plugin-examples/tango-twins) ships its own copy of the cookbook's device server.
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { test } from 'node:test'
import { fileURLToPath } from 'node:url'

const plugin = new URL('../../docs/plugin-examples/tango-twins/', import.meta.url)
const read = path => readFile(new URL(path, plugin), 'utf8')

test('the plugin carries the same twin_devices.py as cookbook 6', async () => {
  assert.equal(await read('twin_devices.py'), await readFile(new URL('../../docs/cookbook/examples/tango/twin_devices.py', import.meta.url), 'utf8'))
})

test('the plugin package lists every file it runs', async () => {
  const files = JSON.parse(await read('package.json')).files
  for (const name of ['index.js', 'tango_call.py', 'tango_server.py', 'twin_devices.py']) assert.ok(files.includes(name), name)
  assert.match(await read('index.js'), /EDMORE_UV/)
})

test('the app tells plugins its uv and data folder', async () => {
  const main = await readFile(new URL('../main.mjs', import.meta.url), 'utf8')
  assert.match(main, /process\.env\.EDMORE_UV = layout\.uv/)
  assert.match(main, /process\.env\.EDMORE_DATA_DIR = dataDir/)
})

test('the plugin carries the same tango_mcp.py as cookbook 6', async () => {
  assert.equal(await read('tango_mcp.py'), await readFile(new URL('../../docs/cookbook/examples/tango/tango_mcp.py', import.meta.url), 'utf8'))
  const files = JSON.parse(await read('package.json')).files
  for (const name of ['page', 'settings.js', 'tango_mcp.py']) assert.ok(files.includes(name), name)
})

test('the plugin names its settings page in package.json', async () => {
  const { pluginPage } = await import('../plugins.mjs')
  assert.deepEqual(pluginPage(JSON.parse(await read('package.json'))), { title: 'Tango', path: '/plugins/tango-twins/' })
})

test('the plugin settings are checked before they are used', async () => {
  const { settingsFrom } = await import(new URL('settings.js', plugin))
  const value = settingsFrom({}, { mode: 'mcp', tangoPort: 10001 })
  assert.equal(value.mode, 'mcp')
  assert.equal(value.devices.tem, 'tango://127.0.0.1:10001/twin/tem/1#dbase=no')
  assert.equal(settingsFrom({ python: '/my/python' }).python, '/my/python')
  assert.throws(() => settingsFrom({}, { mode: 'telnet' }), /mode/)
  assert.throws(() => settingsFrom({}, { tangoPort: 8010 }), /differ/)
  assert.throws(() => settingsFrom({}, { devices: { 'Bad Name': 'tango://x' } }), /lower-case/)
  assert.throws(() => settingsFrom({}, { devices: { stage: 'http://x' } }), /tango:\/\//)
})

test('the Tango port defaults to 10010 and local addresses follow a new port', async () => {
  const { settingsFrom, followPort } = await import(new URL('settings.js', plugin))
  assert.equal(settingsFrom({}).tangoPort, 10010)
  assert.equal(settingsFrom({}).devices.sem, 'tango://127.0.0.1:10010/twin/sem/1#dbase=no')
  const moved = followPort({ tem: 'tango://127.0.0.1:10010/twin/tem/1#dbase=no', lab: 'tango://lab-host:10010/x/y/1', other: 'tango://localhost:10020/a/b/1' }, 10010, 10030)
  assert.deepEqual(moved, { tem: 'tango://127.0.0.1:10030/twin/tem/1#dbase=no', lab: 'tango://lab-host:10010/x/y/1', other: 'tango://localhost:10020/a/b/1' })
})

test('the device server says when its port is taken', async t => {
  const { createServer } = await import('node:net')
  const { spawnSync } = await import('node:child_process')
  // On Windows `python3` is usually the Microsoft Store stub (exit 9009, no output).
  const python = process.env.EDMORE_TEST_PYTHON || (process.platform === 'win32' ? 'python' : 'python3')
  const blocker = createServer().listen(0, '127.0.0.1')
  await new Promise(resolve => blocker.once('listening', resolve))
  t.after(() => blocker.close())
  // Only port_free() of tango_server.py: the rest needs pytango.
  const script = `import ast, sys
tree = ast.parse(open(sys.argv[1]).read())
exec(compile(ast.Module([n for n in tree.body if getattr(n, 'name', '') == 'port_free'], []), 'port_free', 'exec'))
print(port_free(int(sys.argv[2])))`
  const result = spawnSync(python, ['-c', script, fileURLToPath(new URL('tango_server.py', plugin)), String(blocker.address().port)], { encoding: 'utf8' })
  if (result.error || result.status === 9009) { t.skip('no python'); return }
  assert.equal(result.stdout.trim(), 'False', result.stderr)
})

test('the settings page serves its files and refuses requests from other sites', async t => {
  const { createServer } = await import('node:http')
  const { mkdtemp, rm } = await import('node:fs/promises')
  const { tmpdir } = await import('node:os')
  const { join } = await import('node:path')
  const { settingsPage } = await import(new URL('page/routes.js', plugin))
  const folder = await mkdtemp(join(tmpdir(), 'tango-page-'))
  t.after(() => rm(folder, { recursive: true, force: true }))
  const calls = []
  const handler = settingsPage({ setup: { devicesFolder: folder }, original: fileURLToPath(new URL('twin_devices.py', plugin)),
    read: () => ({ settings: { mode: 'tool' }, status: { phase: 'ready' } }), save: async value => value, restart: async () => {},
    call: async args => { calls.push(args); return { commands: {}, attributes: [] } }, python: () => '' })
  const server = createServer((req, res) => { if (req.url.startsWith('/plugins/tango-twins')) void handler(req, res); else res.end() })
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
  t.after(() => server.close())
  const base = `http://127.0.0.1:${server.address().port}/plugins/tango-twins`
  assert.match(await (await fetch(`${base}/`)).text(), /<title>Tango<\/title>/)
  const redirect = await fetch(base, { redirect: 'manual' })
  assert.equal(redirect.headers.get('location'), '/plugins/tango-twins/')
  const state = await (await fetch(`${base}/api/state`)).json()
  assert.equal(state.code.edited, false)
  assert.match(state.code.source, /class TemTwin/)
  const post = (path, body, headers) => fetch(`${base}/api/${path}`, { method: 'POST', body: JSON.stringify(body), headers })
  assert.equal((await post('call', { device: 'tem' }, { 'Content-Type': 'text/plain' })).status, 403)
  assert.equal((await post('call', { device: 'tem' }, { 'Content-Type': 'application/json', Origin: 'http://example.com' })).status, 403)
  assert.equal((await post('call', { device: 'tem' }, { 'Content-Type': 'application/json' })).status, 200)
  assert.deepEqual(calls, [{ device: 'tem' }])
  assert.equal((await post('code', { source: 'X = 1\n' }, { 'Content-Type': 'application/json' })).status, 200)
  assert.equal((await (await fetch(`${base}/api/state`)).json()).code.edited, true)
})
