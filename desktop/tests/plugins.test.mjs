import { test } from 'node:test'
import assert from 'node:assert/strict'
import { mkdir, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { delimiter, join } from 'node:path'
import { PluginManager, packageName, resolvePluginSpec, validatePluginDependencies, planPluginToggle } from '../plugins.mjs'
import { en, zh } from '../locale.mjs'
import { trayTemplate } from '../menus.mjs'

async function fixture(t, command) {
  const directory = await mkdtemp(join(tmpdir(), 'edmore-plugin-test-'))
  t.after(() => rm(directory, { recursive: true, force: true }))
  const operations = []
  const manager = new PluginManager({ root: '/fixture', node: process.execPath, profile: 'test' }, directory, async (_file, args) => {
    operations.push(args.slice(5))
    if (command) return command(args[5], args[6])
    return { stdout: JSON.stringify({ rows: [{ id: 'example', name: 'example-plugin', disabled: false }], bundles: [] }) }
  })
  return { manager, operations }
}

test('plans dependency closures and refuses to disable a mandatory Core dependency', () => {
  const rows = [{ id: 'native', disabled: false }, { id: 'core', required: true, requires: ['native'], disabled: false },
    { id: 'state', requires: ['core'], disabled: false }, { id: 'workflow', requires: ['state'], disabled: false },
    { id: 'view', requires: ['state'], disabled: false }]
  assert.deepEqual(planPluginToggle(rows, 'state', false).map(row => row.id), ['state', 'workflow', 'view'])
  assert.throws(() => planPluginToggle(rows, 'native', false), /required Core/)
  const disabled = rows.map(row => ['state', 'workflow', 'view'].includes(row.id) ? { ...row, disabled: true } : row)
  assert.deepEqual(planPluginToggle(disabled, 'workflow', true).map(row => row.id), ['state', 'workflow'])
})

test('saves enable overrides in its own patch and restores the original setting', async t => {
  const { manager } = await fixture(t)
  let result = await manager.toggle('example', false)
  assert.equal(result.rows[0].disabled, true)
  assert.deepEqual(JSON.parse(await readFile(manager.path, 'utf8')), [{ id: 'example', disabled: true }])
  result = await manager.toggle('example', null)
  assert.equal(result.rows[0].disabled, false)
  assert.deepEqual(JSON.parse(await readFile(manager.path, 'utf8')), [])
  await assert.rejects(manager.toggle('unknown', true), /Unknown plugin/)
})

test('registers and removes a desktop-installed plain plugin through the profile CLI', async t => {
  const { manager, operations } = await fixture(t)
  let result = await manager.install('@test/plugin@1.2.3', { mode: 'test' })
  const plugin = result.rows.find(row => row.source === 'desktop')
  assert.equal(plugin.name, '@test/plugin')
  assert.ok(operations.some(([op, spec]) => op === 'add' && spec === '@test/plugin@1.2.3'))
  const patch = JSON.parse(await readFile(manager.path, 'utf8'))
  assert.deepEqual(patch[0].insert[0].config, { mode: 'test' })
  result = await manager.remove(plugin.id)
  assert.equal(result.rows.some(row => row.source === 'desktop'), false)
  assert.ok(operations.some(([op, spec]) => op === 'remove' && spec === '@test/plugin'))
})

test('does not double-register a bundle and permits removing the installed bundle', async t => {
  let installed = false
  const { manager } = await fixture(t, async operation => {
    if (operation === 'add') installed = true
    if (operation === 'remove') installed = false
    return { stdout: JSON.stringify({ rows: [], bundles: installed ? ['example-bundle'] : [] }) }
  })
  const result = await manager.install('example-bundle', {})
  assert.deepEqual(JSON.parse(await readFile(manager.path, 'utf8')), [])
  assert.equal(result.rows[0].kind, 'package')
  await manager.remove(result.rows[0].id)
  assert.equal(installed, false)
})

test('rejects shell flags and metacharacters in package specs', () => {
  for (const value of ['--global', 'x;touch /tmp/x', 'x$(echo y)', 'x&calc', 'x|y', '../x', 'x@1 2']) assert.throws(() => packageName(value))
  assert.equal(packageName('@scope/plugin@next'), '@scope/plugin')
})

test('preflights dependencies and protects Core without blocking independent viewers', () => {
  const rows = [
    { id: 'core', required: true, disabled: false },
    { id: 'state', requires: ['core'], disabled: false },
    { id: 'workflow', requires: ['state'], disabled: false },
    { id: 'view', requires: ['state'], disabled: false },
  ]
  assert.doesNotThrow(() => validatePluginDependencies(rows.map(row => row.id === 'view' ? { ...row, disabled: true } : row)))
  assert.throws(() => validatePluginDependencies(rows.map(row => row.id === 'state' ? { ...row, disabled: true } : row)), /workflow requires state/)
  assert.throws(() => validatePluginDependencies(rows.map(row => row.id === 'core' ? { ...row, disabled: true } : row)), /required Core/)
})

test('English and Chinese cover the same controls and tray exit keeps background distinct', () => {
  assert.deepEqual(Object.keys(en).sort(), Object.keys(zh).sort())
  const actions = []
  const commands = { action: name => actions.push(name), panel() {}, plugins() {}, language() {}, background() {}, quit() {} }
  const stopped = trayTemplate({ phase: 'stopped', owned: false, mcp: [] }, 'en', commands)
  stopped.find(row => row.id === 'harness-toggle').click()
  const running = trayTemplate({ phase: 'running', owned: true, mcp: [] }, 'zh', commands)
  running.find(row => row.id === 'harness-toggle').click()
  assert.deepEqual(actions, ['start', 'stop'])
  assert.notEqual(stopped.find(row => row.id === 'background').click, stopped.find(row => row.id === 'quit-completely').click)
  assert.equal(trayTemplate({ phase: 'external', owned: false, mcp: [] }, 'en', commands).find(row => row.id === 'harness-toggle').enabled, false)
})

test('resolves npm specs, plugin folders and packed archives, and refuses anything else', async t => {
  const directory = await mkdtemp(join(tmpdir(), 'edmore plugin spec-'))
  t.after(() => rm(directory, { recursive: true, force: true }))
  assert.deepEqual(await resolvePluginSpec('@test/plugin@1.2.3'), { name: '@test/plugin', target: '@test/plugin@1.2.3' })
  await writeFile(join(directory, 'package.json'), JSON.stringify({ name: 'my-plugin' }))
  assert.deepEqual(await resolvePluginSpec(directory), { name: 'my-plugin', target: `file:${directory}` })
  assert.deepEqual(await resolvePluginSpec(`file:${directory}`), { name: 'my-plugin', target: `file:${directory}` })
  const archive = await resolvePluginSpec('/tmp/my-plugin-1.0.0.tgz', async () => ({ stdout: '{"name":"@me/packed"}' }))
  assert.deepEqual(archive, { name: '@me/packed', target: 'file:/tmp/my-plugin-1.0.0.tgz' })
  await assert.rejects(resolvePluginSpec(join(directory, 'missing')), /invalidLocalPlugin/)
  await writeFile(join(directory, 'package.json'), JSON.stringify({ name: '../escape' }))
  await assert.rejects(resolvePluginSpec(directory), /invalidPackage/)
  await assert.rejects(resolvePluginSpec('./relative/path'), /invalidPackage/)
})

test('a build can force features off regardless of saved user settings', async t => {
  const { manager } = await fixture(t, async () => ({ stdout: JSON.stringify({ rows: [{ id: 'edmore-plan-judge', name: 'judge', disabled: false }], bundles: [] }) }))
  manager.forcedOff = ['edmore-plan-judge']
  await manager.save({ added: [], packages: [], disabled: { 'edmore-plan-judge': false } })
  const patch = JSON.parse(await readFile(await manager.writePatch(), 'utf8'))
  assert.ok(patch.some(row => row.id === 'edmore-plan-judge' && row.disabled === true))
})

test('restores desktop-installed packages after a runtime change and reports the ones that fail', async t => {
  const added = []
  const { manager } = await fixture(t, async (operation, spec) => {
    if (operation === 'add') { added.push(spec); if (spec.includes('gone')) throw new Error('missing') }
    return { stdout: JSON.stringify({ rows: [], bundles: [] }) }
  })
  await manager.save({ added: [], packages: ['local-plugin', 'npm-plugin', 'gone-plugin'], disabled: {} })
  const profile = await mkdtemp(join(tmpdir(), 'edmore-profile-'))
  t.after(() => rm(profile, { recursive: true, force: true }))
  await writeFile(join(profile, 'package.json'), JSON.stringify({ dependencies: { 'local-plugin': 'file:/tmp/a b', 'npm-plugin': '1.2.3', 'gone-plugin': 'file:/tmp/gone' } }))
  assert.deepEqual(await manager.restorePackages(profile), ['gone-plugin'])
  assert.deepEqual(added, ['file:/tmp/a b', 'npm-plugin@1.2.3', 'file:/tmp/gone'])
})

test('plugin state survives a runtime path change when a stable key is used', async t => {
  const directory = await mkdtemp(join(tmpdir(), 'edmore-plugin-key-'))
  t.after(() => rm(directory, { recursive: true, force: true }))
  const manager = root => new PluginManager({ root, node: process.execPath, profile: 'test' }, directory, async () => ({ stdout: '{"rows":[],"bundles":[]}' }), 'bundled-runtime')
  await manager('/runtime/old/client').save({ added: [], packages: ['my-plugin'], disabled: {} })
  assert.deepEqual((await manager('/runtime/new/client').read()).packages, ['my-plugin'])
})

test('plugin commands find the bundled pnpm, with one path key', async () => {
  const { commandEnv } = await import('../plugins.mjs')
  const env = commandEnv({ node: '/app/tools/node/bin/node', root: '/rt/client' },
    { Path: '/usr/bin', PATH: '/other', EDMORE_PNPM_BIN: '/app/tools/pnpm/bin', NODE_OPTIONS: '--x' })
  const keys = Object.keys(env).filter(name => name.toLowerCase() === 'path')
  assert.deepEqual(keys, ['Path'])
  assert.ok(env.Path.startsWith(['/app/tools/node/bin', '/app/tools/pnpm/bin'].join(delimiter)))
  assert.ok(env.Path.includes('/usr/bin') && env.Path.includes('/other'))
  assert.equal(env.NODE_OPTIONS, undefined)
})

test('a plugin page needs a title and a path under /plugins/', async () => {
  const { pluginPage } = await import('../plugins.mjs')
  assert.deepEqual(pluginPage({ edmore: { page: { title: ' Tango ', path: '/plugins/tango-twins/' } } }), { title: 'Tango', path: '/plugins/tango-twins/' })
  assert.equal(pluginPage({ edmore: { page: { title: 'Bad', path: '/api/edmore/settings' } } }), undefined)
  assert.equal(pluginPage({ edmore: { page: { title: 'Bad', path: '/plugins/../api' } } }), undefined)
  assert.equal(pluginPage({ edmore: { page: { title: 'Bad', path: 'https://example.com/plugins/x' } } }), undefined)
  assert.equal(pluginPage({ name: 'no-page' }), undefined)
})

test('lists the page of a desktop-installed plugin from its package.json', async t => {
  const home = await mkdtemp(join(tmpdir(), 'edmore-dsh-home-'))
  const before = process.env.DSH_HOME
  process.env.DSH_HOME = home
  t.after(async () => { if (before === undefined) delete process.env.DSH_HOME; else process.env.DSH_HOME = before; await rm(home, { recursive: true, force: true }) })
  const { mkdir } = await import('node:fs/promises')
  await mkdir(join(home, 'profiles', 'test', 'node_modules', 'paged-plugin'), { recursive: true })
  await writeFile(join(home, 'profiles', 'test', 'node_modules', 'paged-plugin', 'package.json'),
    JSON.stringify({ name: 'paged-plugin', edmore: { page: { title: 'Paged', path: '/plugins/paged/' } } }))
  const { manager } = await fixture(t)
  await mkdir(manager.directory, { recursive: true })
  await writeFile(manager.statePath, JSON.stringify({ added: [{ id: 'desktop-1', name: 'paged-plugin', config: {} }], disabled: {}, packages: ['paged-plugin'] }))
  const row = (await manager.list()).rows.find(item => item.id === 'desktop-1')
  assert.deepEqual(row.page, { title: 'Paged', path: '/plugins/paged/' })
})

test('a local plugin on another Windows drive is copied to the data drive before pnpm add', async () => {
  const { crossDrive, stageLocalPlugin } = await import('../plugins.mjs')
  assert.equal(crossDrive('G:\\repo\\plugin', 'C:\\Users\\me\\AppData', 'win32'), true)
  assert.equal(crossDrive('c:\\repo\\plugin', 'C:\\Users\\me\\AppData', 'win32'), false)
  assert.equal(crossDrive('/Volumes/x/plugin', '/Users/me', 'darwin'), false)
  assert.equal(await stageLocalPlugin('file:/Volumes/x/plugin', 'p', '/tmp/none', '/Users/me', 'darwin'), 'file:/Volumes/x/plugin')
  assert.equal(await stageLocalPlugin('my-plugin@1.0.0', 'my-plugin', '/tmp/none', '/Users/me', 'win32'), 'my-plugin@1.0.0')
  const source = await mkdtemp(join(tmpdir(), 'plugin-src-')), data = await mkdtemp(join(tmpdir(), 'plugin-data-'))
  try {
    await writeFile(join(source, 'package.json'), '{"name":"p"}')
    // Force the copy path on any OS: pretend the data folder is on another drive.
    const staged = await stageLocalPlugin(`file:${source}`, '@scope/p', data, 'Z:\\data', 'win32')
    assert.equal(staged, `file:${join(data, 'sources', '_scope_p')}`)
    assert.equal(await readFile(join(data, 'sources', '_scope_p', 'package.json'), 'utf8'), '{"name":"p"}')
  } finally { await rm(source, { recursive: true, force: true }); await rm(data, { recursive: true, force: true }) }
})

test('a plugin that now comes with the app is forgotten; the others stay', async t => {
  const { manager, operations } = await fixture(t)
  const home = process.env.DSH_HOME
  process.env.DSH_HOME = join(manager.directory, 'dsh')
  t.after(() => { if (home === undefined) delete process.env.DSH_HOME; else process.env.DSH_HOME = home })
  await manager.retire('old-voice', 'voice')                      // a new installation has neither file
  const profile = join(process.env.DSH_HOME, 'profiles', 'test')
  await mkdir(profile, { recursive: true })
  await writeFile(manager.statePath, JSON.stringify({ added: [{ id: 'desktop-1', name: 'mine', config: {} }], disabled: { voice: true, other: true }, packages: ['old-voice', 'mine'], mcp: [{ id: 'm' }] }))
  await writeFile(join(profile, 'package.json'), JSON.stringify({ name: 'edmore-client-profile', dependencies: { 'old-voice': 'file:/x.tgz', mine: '1.0.0' }, dsh: { profile: { bundles: ['base', 'old-voice'] } } }))
  await manager.retire('old-voice', 'voice')
  assert.deepEqual(await manager.read(), { added: [{ id: 'desktop-1', name: 'mine', config: {} }], disabled: { other: true }, packages: ['mine'], mcp: [{ id: 'm' }] })
  assert.deepEqual(JSON.parse(await readFile(join(profile, 'package.json'), 'utf8')), { name: 'edmore-client-profile', dependencies: { mine: '1.0.0' }, dsh: { profile: { bundles: ['base'] } } })
  assert.deepEqual(operations, [])
})
