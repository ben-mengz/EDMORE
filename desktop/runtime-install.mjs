// First-run installer for the self-contained desktop app.
// The app carries private code and tools; public dependencies come from npm and PyPI, pinned by lock files.
// Everything is installed into its final directory because Python virtual environments are not relocatable,
// so `ready.json` is written last and a directory without it is wiped on the next attempt.
import { spawn } from 'node:child_process'
import { chmod, cp, lstat, mkdir, readFile, readdir, readlink, rm, unlink, writeFile } from 'node:fs/promises'
import { existsSync } from 'node:fs'
import { delimiter, dirname, join } from 'node:path'

// emtwin sits next to twin/ and sem/: both twins load it from <runtime>/emtwin (parents[2] of their package).
const payloadParts = ['client', 'twin', 'sem', 'mcp', 'emtwin']
const networkFailure = /ENOTFOUND|ECONNRESET|ECONNREFUSED|ETIMEDOUT|EAI_AGAIN|network|timed? ?out|tls|certificate|failed to fetch|failed to download/i

export class RuntimeInstallError extends Error {
  constructor(code, step, detail) {
    super(`${step}: ${code}`)
    Object.assign(this, { name: 'RuntimeInstallError', code, step, detail })
  }
}

export function runtimeLayout({ resources, dataDir, platform = process.platform }) {
  const payload = join(resources, 'payload')
  const tools = join(payload, 'tools')
  const windows = platform === 'win32'
  return {
    payload, manifest: join(payload, 'manifest.json'),
    nodeBin: windows ? join(tools, 'node', 'node.exe') : join(tools, 'node', 'bin', 'node'),
    npmCli: windows ? join(tools, 'node', 'node_modules', 'npm', 'bin', 'npm-cli.js')
      : join(tools, 'node', 'lib', 'node_modules', 'npm', 'bin', 'npm-cli.js'),
    uv: join(tools, 'uv', windows ? 'uv.exe' : 'uv'),
    pnpmBin: join(tools, 'pnpm', 'bin'),
    wheels: join(payload, 'twin', 'wheels'),
    requirements: join(payload, 'python', 'requirements.lock'),
    pythonVersion: join(payload, 'python', 'version.txt'),
    runtimeRoot: join(dataDir, 'runtime'),
  }
}

export function runtimePaths(layout, id, platform = process.platform) {
  const root = join(layout.runtimeRoot, id)
  return { root, client: join(root, 'client'), twin: join(root, 'twin'), sem: join(root, 'sem'), mcp: join(root, 'mcp'),
    ready: join(root, 'ready.json'), venv: join(root, 'venv'),
    python: platform === 'win32' ? join(root, 'venv', 'Scripts', 'python.exe') : join(root, 'venv', 'bin', 'python') }
}

export async function readRuntimeState(layout, platform = process.platform) {
  const { id } = JSON.parse(await readFile(layout.manifest, 'utf8'))
  if (!/^[a-f0-9]{16,64}$/.test(id)) throw new Error('Invalid runtime manifest')
  const paths = runtimePaths(layout, id, platform)
  try {
    const ready = JSON.parse(await readFile(paths.ready, 'utf8'))
    return { id, paths, ready: ready.id === id && existsSync(paths.client) && existsSync(paths.python) }
  } catch (error) {
    if (error.code === 'ENOENT' || error instanceof SyntaxError) return { id, paths, ready: false }
    throw error
  }
}

// The client profile links node_modules to one installation and refuses any other, and each runtime has a new path.
// Only a stale link is removed; profile.mjs recreates it on the next start.
export async function releaseStaleProfileLink(dshHome, client) {
  const link = join(dshHome, 'profiles', 'edmore-client', 'node_modules')
  try {
    if ((await lstat(link)).isSymbolicLink() && await readlink(link) !== join(client, 'node_modules')) { await unlink(link); return true }
  } catch (error) { if (error.code !== 'ENOENT') throw error }
  return false
}

// A Python installed on the computer (Anaconda, python.org) can leave these set system-wide. PYTHONHOME makes the
// app's venv load another Python's standard library (Christoph, Windows 10 + Anaconda: `import ctypes` came from
// Anaconda3\Lib and its _ctypes DLL failed, fastmcp then reported "server support is not installed"), PYTHONPATH and
// the user site folder put foreign packages ahead of the locked ones. The app's Python ignores all of them.
export const foreignPythonVariables = ['PYTHONHOME', 'PYTHONPATH', 'PYTHONSTARTUP', 'PYTHONUSERBASE', 'PYTHONEXECUTABLE', 'PYTHONPLATLIBDIR', 'PYTHONSAFEPATH']

export function isolatePython(env) {
  for (const key of Object.keys(env)) if (foreignPythonVariables.includes(key.toUpperCase())) delete env[key]
  env.PYTHONNOUSERSITE = '1'
  return env
}

export function toolEnv(layout, base = process.env) {
  const env = isolatePython(Object.fromEntries(Object.entries(base).filter(([key]) => !['NODE_OPTIONS', 'ELECTRON_RUN_AS_NODE'].includes(key))))
  const key = Object.keys(env).find(name => name.toLowerCase() === 'path') ?? 'PATH'
  env[key] = [dirname(layout.nodeBin), layout.pnpmBin, env[key]].filter(Boolean).join(delimiter)
  return env
}

export function runTool(command, args, { cwd, env, signal } = {}) {
  return new Promise((resolve, reject) => {
    let tail = ''
    const child = spawn(command, args, { cwd, env, signal, stdio: ['ignore', 'pipe', 'pipe'], windowsHide: true })
    const collect = chunk => { tail = (tail + chunk).slice(-8000) }
    child.stdout.on('data', collect)
    child.stderr.on('data', collect)
    child.once('error', reject)
    child.once('close', code => code === 0 ? resolve(tail) : reject(Object.assign(new Error(`exit ${code}`), { output: tail })))
  })
}

async function restoreSpawnHelper(client) {
  const root = join(client, 'node_modules', 'node-pty')
  const prebuilds = join(root, 'prebuilds')
  const directories = existsSync(prebuilds) ? await readdir(prebuilds) : []
  const helpers = [...directories.map(name => join(prebuilds, name, 'spawn-helper')), join(root, 'build', 'Release', 'spawn-helper')]
  for (const helper of helpers) if (existsSync(helper)) await chmod(helper, 0o755)
}

async function pruneOtherRuntimes(layout, id) {
  for (const name of await readdir(layout.runtimeRoot)) if (name !== id) await rm(join(layout.runtimeRoot, name), { recursive: true, force: true })
}

export async function installRuntime(layout, { run = runTool, onProgress = () => {}, env = process.env, signal, platform = process.platform } = {}) {
  const state = await readRuntimeState(layout, platform)
  if (state.ready) return state
  const { id, paths } = state
  const cache = join(layout.runtimeRoot, '.cache')
  const tools = toolEnv(layout, env)
  const step = async (name, percent, action) => {
    onProgress({ step: name, percent })
    try { return await action() }
    catch (error) {
      if (error.name === 'AbortError') throw new RuntimeInstallError('cancelled', name, '')
      const detail = [error.message, error.output].filter(Boolean).join('\n')
      throw new RuntimeInstallError(networkFailure.test(detail) ? 'network' : 'failed', name, detail.slice(-4000))
    }
  }
  await step('prepare', 2, async () => {
    await rm(paths.root, { recursive: true, force: true })
    await mkdir(paths.root, { recursive: true })
    for (const part of payloadParts) await cp(join(layout.payload, part), join(paths.root, part), { recursive: true })
  })
  await step('harness', 10, async () => {
    await run(layout.nodeBin, [layout.npmCli, 'ci', '--omit=dev', '--ignore-scripts', '--no-audit', '--no-fund', '--no-update-notifier'], {
      cwd: paths.client, signal, env: { ...tools, npm_config_cache: join(cache, 'npm') } })
    if (platform !== 'win32') await restoreSpawnHelper(paths.client)
  })
  const pythonEnv = { ...tools, UV_CACHE_DIR: join(cache, 'uv'), UV_PYTHON_INSTALL_DIR: join(paths.root, 'python'), UV_PYTHON_PREFERENCE: 'only-managed' }
  await step('python', 60, async () => {
    const version = (await readFile(layout.pythonVersion, 'utf8')).trim()
    await run(layout.uv, ['venv', '--python', version, paths.venv], { cwd: paths.root, env: pythonEnv, signal })
  })
  await step('packages', 70, async () => {
    await run(layout.uv, ['pip', 'install', '--python', paths.python, '--require-hashes', '-r', layout.requirements], { cwd: paths.root, env: pythonEnv, signal })
    // The AutoScript wheels are optional (a build without them serves openscript clients only).
    const wheels = existsSync(layout.wheels) ? (await readdir(layout.wheels)).filter(name => name.endsWith('.whl')).map(name => join(layout.wheels, name)) : []
    if (wheels.length) await run(layout.uv, ['pip', 'install', '--python', paths.python, '--no-index', '--no-deps', ...wheels], { cwd: paths.root, env: pythonEnv, signal })
    // Your own scripts run on this Python with both twins' clients importable (tem_twin3, openscript, sem_twin.client;
    // the AutoScript client too when its wheels are installed above) and emtwin, the column physics behind column_physics. The panel shows its path under Twins & ports.
    const version = (await readFile(layout.pythonVersion, 'utf8')).trim().split('.').slice(0, 2).join('.')
    const sitePackages = platform === 'win32' ? join(paths.venv, 'Lib', 'site-packages') : join(paths.venv, 'lib', `python${version}`, 'site-packages')
    await mkdir(sitePackages, { recursive: true })
    await writeFile(join(sitePackages, 'edmore-twins.pth'), `${join(paths.root, 'twin')}\n${join(paths.root, 'sem')}\n${join(paths.root, 'emtwin')}\n`)
  })
  await step('finish', 96, async () => {
    await rm(cache, { recursive: true, force: true })
    await writeFile(paths.ready, JSON.stringify({ id, installedAt: new Date().toISOString() }) + '\n')
    await pruneOtherRuntimes(layout, id)
  })
  onProgress({ step: 'done', percent: 100 })
  return { id, paths, ready: true }
}
