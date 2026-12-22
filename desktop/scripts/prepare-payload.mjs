// Builds desktop/payload for one platform: private code, pinned tools and lock files, never user or deployment data.
//   node scripts/prepare-payload.mjs [--target darwin-arm64]
import { execFileSync } from 'node:child_process'
import { createHash } from 'node:crypto'
import { chmod, cp, mkdir, readFile, readdir, rm, stat, writeFile } from 'node:fs/promises'
import { existsSync } from 'node:fs'
import { basename, dirname, join, relative, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { tarCommand } from '../tar.mjs'

const desktop = resolve(fileURLToPath(new URL('..', import.meta.url)))
const repo = resolve(desktop, '..')
const payload = join(desktop, 'payload')
const cache = join(desktop, '.tool-cache')
const flag = process.argv.indexOf('--target')
const target = flag > 0 ? process.argv[flag + 1] : `${process.platform}-${process.arch}`
const tools = JSON.parse(await readFile(join(desktop, 'runtime/tools.json'), 'utf8'))
// The two twins are carried in git (vendor/talos-twin, vendor/sem-twin; see their PROVENANCE.md), so a build needs no
// submodule. The tem-alignment-twin submodule only adds optional extras. Each twin brings its own MCP server.
const twin = join(repo, 'vendor/talos-twin')
const twinExtras = join(repo, 'vendor/tem-alignment-twin')
// The SEM digital twin (simulated Zeiss GeminiSEM 500); twin only (vendor/sem-twin/PROVENANCE.md).
const semTwin = join(repo, 'vendor/sem-twin')
// autoscript_tem_toolkit pulls in PySide6 and is not used by the twin.
const wheelNames = /^(autoscript_core|autoscript_tem_microscope_client|thermoscientific_logging)-.*\.whl$/
// The twin and its own tools use openscript (vendor/talos-twin/openscript, our own client with the AutoScript TEM API
// names). The vendor's AutoScript wheels only add the AutoScript server on the twin's port, for unchanged AutoScript
// scripts; EDMORE_NO_AUTOSCRIPT=1 builds without them.
const bundleAutoscript = !['1', 'true', 'yes'].includes(String(process.env.EDMORE_NO_AUTOSCRIPT || '').toLowerCase())
const skip = /(^|\/)(__pycache__|\.DS_Store|node_modules|\.pytest_cache)(\/|$)|\.pyc$/
const forbidden = /(^|\/)(\.env|harness\.env|provision\.json|registration\.json|\.credentials\.yaml)$|\.key$/

if (!tools.node.targets[target]) throw new Error(`Unsupported target ${target}`)
for (const path of [join(twin, 'tem_twin3'), join(twin, 'openscript'), join(semTwin, 'sem_twin')])
  if (!existsSync(path)) throw new Error(`Missing ${relative(repo, path)}`)

async function fetchVerified(url, { file, sha256 }) {
  await mkdir(cache, { recursive: true })
  const path = join(cache, file)
  const digest = bytes => createHash('sha256').update(bytes).digest('hex')
  if (existsSync(path) && digest(await readFile(path)) === sha256) return path
  const response = await fetch(url)
  if (!response.ok) throw new Error(`${url}: HTTP ${response.status}`)
  const bytes = Buffer.from(await response.arrayBuffer())
  if (digest(bytes) !== sha256) throw new Error(`${file}: sha256 mismatch`)
  await writeFile(path, bytes)
  return path
}

async function extract(archive, destination, strip) {
  await mkdir(destination, { recursive: true })
  execFileSync(tarCommand(), ['-xf', archive, '-C', destination, ...(strip ? ['--strip-components=1'] : [])], { stdio: 'inherit' })
}

const copy = (from, to) => cp(from, to, { recursive: true, filter: source => !skip.test(relative(repo, source)) })

async function walk(directory, rows = []) {
  for (const entry of (await readdir(directory, { withFileTypes: true })).sort((a, b) => a.name.localeCompare(b.name))) {
    const path = join(directory, entry.name)
    if (entry.isDirectory()) await walk(path, rows)
    else if (entry.isFile()) rows.push(path)
  }
  return rows
}

await rm(payload, { recursive: true, force: true })
await mkdir(payload, { recursive: true })

// Only tracked or unignored files, so local state and private deployment files cannot leak into a build.
const client = join(payload, 'client')
await mkdir(cache, { recursive: true })
const listed = execFileSync('git', ['-C', repo, 'ls-files', '-z', '--cached', '--others', '--exclude-standard', 'client'], { maxBuffer: 64 * 1024 * 1024 })
for (const name of listed.toString('utf8').split('\0').filter(Boolean)) {
  if (!existsSync(join(repo, name))) continue
  await mkdir(dirname(join(payload, name)), { recursive: true })
  await cp(join(repo, name), join(payload, name))
}
for (const name of ['runtime', 'tests', 'docs', 'pnpm-lock.yaml', 'pnpm-workspace.yaml', 'packages/laya'])
  await rm(join(client, name), { recursive: true, force: true })
// The source tree's skills are workflows over tools this app does not have (Tango devices, 4D-STEM, NionSwift).
// The app ships one small example instead (desktop/skills), which uses only the SEM twin's MCP tools.
await rm(join(client, 'skills'), { recursive: true, force: true })
await cp(join(desktop, 'skills'), join(client, 'skills'), { recursive: true })

const twinOut = join(payload, 'twin')
await mkdir(join(twinOut, 'wheels'), { recursive: true })
for (const name of ['tem_twin3', 'openscript', 'instruments', 'nexus', 'scenarios', 'twin_settings.yaml', 'PROVENANCE.md'])
  await copy(join(twin, name), join(twinOut, name))
// Optional extras (segmentation model, workbench plugins, stored exit waves) when the submodule is checked out.
for (const name of ['models', 'plugins', 'exitwaves', 'README.md'])
  if (existsSync(join(twinExtras, name))) await copy(join(twinExtras, name), join(twinOut, name))
for (const name of bundleAutoscript && existsSync(join(twin, 'wheels')) ? (await readdir(join(twin, 'wheels'))).filter(row => wheelNames.test(row)) : [])
  await copy(join(twin, 'wheels', name), join(twinOut, 'wheels', name))

// The launcher of the twins' MCP servers (it can load an edited mcp_server.py) and the tool editor's MCP client.
const mcpOut = join(payload, 'mcp')
await mkdir(mcpOut, { recursive: true })
for (const name of ['twin_mcp.py', 'mcp_call.py', 'edmore_data.py']) await cp(join(desktop, 'runtime', name), join(mcpOut, name))

// emtwin (vendor/emtwin, Apache-2.0): ray tracing for the TEM full simulation, the TEM free lens control and the SEM
// probe. The twins find it next to their own folders (payload/emtwin).
for (const name of ['emtwin', 'edmore_emtwin.py', 'README.md', 'NOTICE']) await copy(join(repo, 'vendor/emtwin', name), join(payload, 'emtwin', name))

const semOut = join(payload, 'sem')
for (const name of ['sem_twin', 'instruments', 'twin_settings.yaml', 'README.md', 'PROVENANCE.md']) await copy(join(semTwin, name), join(semOut, name))

await mkdir(join(payload, 'python'), { recursive: true })
await cp(join(desktop, 'runtime/requirements.lock'), join(payload, 'python/requirements.lock'))
await cp(join(desktop, 'runtime/python-version.txt'), join(payload, 'python/version.txt'))

const files = await walk(payload)
const leaked = files.map(path => relative(payload, path)).filter(path => forbidden.test(path))
if (leaked.length) throw new Error(`Private files in payload: ${leaked.join(', ')}`)

// Identity covers all installed content: a code-only change must replace the runtime too.
const hash = createHash('sha256').update(`${tools.node.version}\n${tools.uv.version}\n${tools.pnpm.version}\n`)
for (const path of files) hash.update(relative(payload, path)).update('\0').update(await readFile(path))
const id = hash.digest('hex').slice(0, 32)

const windows = target.startsWith('win32')
await extract(await fetchVerified(`https://nodejs.org/dist/v${tools.node.version}/${tools.node.targets[target].file}`, tools.node.targets[target]), join(payload, 'tools/node'), true)
await extract(await fetchVerified(`https://github.com/astral-sh/uv/releases/download/${tools.uv.version}/${tools.uv.targets[target].file}`, tools.uv.targets[target]), join(payload, 'tools/uv'), !windows)
if (!windows) await chmod(join(payload, 'tools/uv/uv'), 0o755)
// `dsh plugin` forwards to pnpm; it runs on the bundled Node through small launchers.
await extract(await fetchVerified(`https://registry.npmjs.org/pnpm/-/${tools.pnpm.file}`, tools.pnpm), join(payload, 'tools/pnpm'), true)
await writeFile(join(payload, 'tools/pnpm/bin/pnpm'), '#!/bin/sh\nexec node "$(dirname "$0")/pnpm.cjs" "$@"\n', { mode: 0o755 })
await writeFile(join(payload, 'tools/pnpm/bin/pnpm.cmd'), '@node "%~dp0pnpm.cjs" %*\r\n')
// Headers, docs, corepack and uvx are not needed at runtime.
for (const name of ['node/include', 'node/share', 'node/lib/node_modules/corepack', 'node/node_modules/corepack', 'node/bin/corepack', 'node/corepack', 'node/corepack.cmd', 'uv/uvx', 'uv/uvx.exe'])
  await rm(join(payload, 'tools', name), { recursive: true, force: true })

await writeFile(join(payload, 'manifest.json'), JSON.stringify({ id, target, node: tools.node.version, uv: tools.uv.version }, null, 2) + '\n')
const size = async directory => { let total = 0; for (const path of await walk(directory)) total += (await stat(path)).size; return `${basename(directory)} ${(total / 1048576).toFixed(1)} MB` }
console.log(`payload ${target} ${id}`)
for (const name of ['client', 'twin', 'sem', 'mcp', 'tools']) if (existsSync(join(payload, name))) console.log(' ', await size(join(payload, name)))
