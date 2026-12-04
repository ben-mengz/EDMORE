// The one-click Tango plugin (docs/plugin-examples/tango-twins) ships its own copy of the cookbook's device server.
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { test } from 'node:test'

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
