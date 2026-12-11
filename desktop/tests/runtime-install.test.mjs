import test from 'node:test'
import assert from 'node:assert/strict'
import { lstat, mkdtemp, mkdir, readFile, rm, symlink, writeFile } from 'node:fs/promises'
import { existsSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { dirname, join } from 'node:path'
import { installRuntime, readRuntimeState, releaseStaleProfileLink, RuntimeInstallError, runtimeLayout, runtimePaths, toolEnv, isolatePython } from '../runtime-install.mjs'

const id = 'a'.repeat(16)

async function fixture(t) {
  const base = await mkdtemp(join(tmpdir(), 'edmore-runtime-'))
  t.after(() => rm(base, { recursive: true, force: true }))
  const layout = runtimeLayout({ resources: join(base, 'resources'), dataDir: join(base, 'data'), platform: 'darwin' })
  for (const part of ['client', 'twin/wheels', 'sem', 'mcp', 'python', 'emtwin']) await mkdir(join(layout.payload, part), { recursive: true })
  await writeFile(join(layout.payload, 'client', 'package.json'), '{}')
  await writeFile(join(layout.payload, 'emtwin', 'edmore_emtwin.py'), '')
  await writeFile(join(layout.wheels, 'autoscript_core-1.3.0-py3-none-any.whl'), '')
  await writeFile(join(layout.wheels, 'README.txt'), '')
  await writeFile(layout.requirements, '')
  await writeFile(layout.pythonVersion, '3.12\n')
  await writeFile(layout.manifest, JSON.stringify({ id }))
  return { layout, paths: runtimePaths(layout, id, 'darwin') }
}

function recorder(paths, failOn) {
  const calls = []
  const run = async (command, args, options) => {
    calls.push({ command, args, options })
    if (failOn?.(command, args)) throw Object.assign(new Error('exit 1'), { output: failOn(command, args) })
    if (args[0] === 'venv') { await mkdir(join(paths.venv, 'bin'), { recursive: true }); await writeFile(paths.python, '') }
    return ''
  }
  return { calls, run }
}

test('a fresh install runs npm, then uv, and only then marks the runtime ready', async t => {
  const { layout, paths } = await fixture(t)
  const { calls, run } = recorder(paths)
  const steps = []
  const state = await installRuntime(layout, { run, platform: 'darwin', env: { PATH: '/usr/bin' }, onProgress: row => steps.push(row.step) })
  assert.equal(state.ready, true)
  assert.deepEqual(steps, ['prepare', 'harness', 'python', 'packages', 'finish', 'done'])
  assert.equal(calls[0].command, layout.nodeBin)
  assert.ok(calls[0].args.includes('--ignore-scripts') && calls[0].args.includes('--omit=dev'))
  assert.equal(calls[0].options.cwd, paths.client)
  assert.deepEqual(calls[1].args.slice(0, 3), ['venv', '--python', '3.12'])
  assert.ok(calls[2].args.includes('--require-hashes'))
  assert.ok(calls[3].args.includes('--no-index'))
  assert.ok(calls[3].args.some(arg => arg.endsWith('autoscript_core-1.3.0-py3-none-any.whl')))
  assert.ok(!calls[3].args.some(arg => arg.endsWith('README.txt')))
  assert.equal(JSON.parse(await readFile(paths.ready, 'utf8')).id, id)
  assert.ok(existsSync(paths.sem), 'the SEM twin is installed')
  assert.ok(existsSync(join(paths.root, 'emtwin', 'edmore_emtwin.py')), 'emtwin sits next to both twins, where they load it')
  assert.deepEqual((await readFile(join(paths.venv, 'lib', 'python3.12', 'site-packages', 'edmore-twins.pth'), 'utf8')).trim().split('\n'),
    [join(paths.root, 'twin'), join(paths.root, 'sem'), join(paths.root, 'emtwin')], 'scripts on the runtime Python can import both twins and emtwin')
})

test('a ready runtime is not installed again', async t => {
  const { layout, paths } = await fixture(t)
  await installRuntime(layout, { run: recorder(paths).run, platform: 'darwin', env: {} })
  const second = recorder(paths)
  const state = await installRuntime(layout, { run: second.run, platform: 'darwin', env: {} })
  assert.equal(state.ready, true)
  assert.equal(second.calls.length, 0)
})

test('a failed install is not ready and the retry starts from a clean directory', async t => {
  const { layout, paths } = await fixture(t)
  const failing = recorder(paths, (_command, args) => args.includes('--require-hashes') ? 'hash mismatch' : '')
  await assert.rejects(installRuntime(layout, { run: failing.run, platform: 'darwin', env: {} }),
    error => error instanceof RuntimeInstallError && error.step === 'packages' && error.code === 'failed' && error.detail.includes('hash mismatch'))
  assert.equal((await readRuntimeState(layout, 'darwin')).ready, false)
  await writeFile(join(paths.root, 'leftover'), '')
  assert.equal((await installRuntime(layout, { run: recorder(paths).run, platform: 'darwin', env: {} })).ready, true)
  assert.equal(existsSync(join(paths.root, 'leftover')), false)
})

test('network failures are reported separately so the UI can suggest checking the connection', async t => {
  const { layout, paths } = await fixture(t)
  const failing = recorder(paths, command => command === layout.nodeBin ? 'npm error code ENOTFOUND' : '')
  await assert.rejects(installRuntime(layout, { run: failing.run, platform: 'darwin', env: {} }),
    error => error.code === 'network' && error.step === 'harness')
})

test('a corrupt ready marker counts as not installed', async t => {
  const { layout, paths } = await fixture(t)
  await mkdir(paths.root, { recursive: true })
  await writeFile(paths.ready, '{')
  assert.equal((await readRuntimeState(layout, 'darwin')).ready, false)
})

test('older runtimes are removed after success, and only then', async t => {
  const { layout, paths } = await fixture(t)
  const old = join(layout.runtimeRoot, 'b'.repeat(16))
  await mkdir(old, { recursive: true })
  const failing = recorder(paths, command => command === layout.nodeBin ? 'boom' : '')
  await assert.rejects(installRuntime(layout, { run: failing.run, platform: 'darwin', env: {} }))
  assert.equal(existsSync(old), true)
  await installRuntime(layout, { run: recorder(paths).run, platform: 'darwin', env: {} })
  assert.equal(existsSync(old), false)
})

test('tools get the bundled Node first on PATH and no Electron or Node overrides', () => {
  const layout = runtimeLayout({ resources: '/app', dataDir: '/data', platform: 'darwin' })
  const env = toolEnv(layout, { PATH: '/usr/bin', ELECTRON_RUN_AS_NODE: '1', NODE_OPTIONS: '--inspect', HOME: '/home/a' })
  assert.ok(env.PATH.startsWith(dirname(layout.nodeBin)))
  assert.equal(env.ELECTRON_RUN_AS_NODE, undefined)
  assert.equal(env.NODE_OPTIONS, undefined)
  assert.equal(env.HOME, '/home/a')
})

test('a Python installed on the computer cannot redirect the app\'s Python', () => {
  const env = isolatePython({ PythonHome: 'C:\\Anaconda3', PYTHONPATH: 'C:\\Anaconda3\\Lib', PYTHONSTARTUP: 'x.py', PYTHONUTF8: '1', HOME: '/h' })
  assert.deepEqual(env, { PYTHONUTF8: '1', HOME: '/h', PYTHONNOUSERSITE: '1' })
  const layout = runtimeLayout({ resources: '/app', dataDir: '/data', platform: 'darwin' })
  assert.equal(toolEnv(layout, { PATH: '/usr/bin', PYTHONHOME: '/opt/conda' }).PYTHONHOME, undefined)
})

test('an invalid manifest id is refused before anything is deleted', async t => {
  const { layout } = await fixture(t)
  await writeFile(layout.manifest, JSON.stringify({ id: '../..' }))
  await assert.rejects(installRuntime(layout, { run: async () => '', platform: 'darwin', env: {} }), /Invalid runtime manifest/)
})

test('a profile link from an older runtime is released, but the current link and real folders are kept', async t => {
  const base = await mkdtemp(join(tmpdir(), 'edmore-profile-'))
  t.after(() => rm(base, { recursive: true, force: true }))
  const profile = join(base, 'profiles', 'edmore-client')
  const link = join(profile, 'node_modules')
  await mkdir(profile, { recursive: true })
  await releaseStaleProfileLink(base, join(base, 'current'))
  await symlink(join(base, 'old', 'node_modules'), link, 'junction')
  await releaseStaleProfileLink(base, join(base, 'current'))
  await assert.rejects(lstat(link), { code: 'ENOENT' })
  await symlink(join(base, 'current', 'node_modules'), link, 'junction')
  await releaseStaleProfileLink(base, join(base, 'current'))
  assert.ok((await lstat(link)).isSymbolicLink())
  await rm(link)
  await mkdir(link)
  await releaseStaleProfileLink(base, join(base, 'current'))
  assert.ok((await lstat(link)).isDirectory())
})
