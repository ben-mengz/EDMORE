import { pluginPermissions } from './permissions.mjs'
import { execFile } from 'node:child_process'
import { promisify } from 'node:util'
import { readFile, writeFile, rename, mkdir, cp, rm } from 'node:fs/promises'
import { createHash, randomUUID } from 'node:crypto'
import { basename, delimiter, isAbsolute, join, dirname, win32 } from 'node:path'
import { homedir } from 'node:os'
import { fileURLToPath } from 'node:url'
import { normalizeMcp, publicMcp, mcpPatch } from './mcp-settings.mjs'
import { tarCommand } from './tar.mjs'

const exec = promisify(execFile)
const packagePattern = /^((?:@[a-z0-9._-]+\/)?[a-z0-9][a-z0-9._-]*)(?:@([a-zA-Z0-9._~^+-]+))?$/
function mcpInventory(inventory, state) {
  return [...inventory.rows, ...state.added.map(row => ({ ...row, mcpConfig: row.config, mcpServerName: row.config?.serverName,
    mcpConnection: row.name === '@deepseek-ai/dsh-mcp-client' && row.config?.transport === 'streamable-http'
      ? { id: row.config.serverName, kind: 'standard', transport: 'streamable-http', url: row.config.url,
        enabled: !(state.disabled[row.id] ?? false), secretConfigured: Boolean(Object.keys(row.config.headers ?? {}).length) } : undefined,
  }))]
}
export function packageName(spec) {
  const match = typeof spec === 'string' && packagePattern.exec(spec)
  if (!match) throw new Error('invalidPackage')
  return match[1]
}
// Accepts an npm spec, or an absolute path (optionally `file:`) to a plugin folder or packed .tgz.
export async function resolvePluginSpec(spec, run = exec) {
  if (typeof spec !== 'string') throw new Error('invalidPackage')
  const value = spec.trim()
  const path = value.startsWith('file:') ? value.slice(5) : value
  if (!isAbsolute(path)) return { name: packageName(value), target: value }
  let name
  try {
    const manifest = /\.(tgz|tar\.gz)$/.test(path)
      ? (await run(tarCommand(), ['-xOf', path, 'package/package.json'], { maxBuffer: 1024 * 1024 })).stdout
      : await readFile(join(path, 'package.json'), 'utf8')
    name = JSON.parse(manifest).name
  } catch { throw new Error('invalidLocalPlugin') }
  return { name: packageName(name), target: `file:${path}` }
}
// The twins' own MCP servers, as rows of the MCP list: { id, title, url }. Each can be switched off (state.builtinOff).
export const builtinMcpRows = (builtins, state) => builtins.map(row => ({ id: row.id, title: row.title, kind: 'builtin',
  transport: 'streamable-http', url: row.url, headers: {}, enabled: !state.builtinOff?.[row.id], source: 'builtin' }))

export function pluginPatch(state, builtins = []) {
  return [
    ...(state.added.length ? [{ insert: state.added.map(row => ({ id: row.id, name: row.name, config: row.config })) }] : []),
    ...Object.entries(state.disabled).map(([id, disabled]) => ({ id, disabled })),
    ...mcpPatch(builtinMcpRows(builtins, state).map(row => ({ ...row, kind: 'standard' })), 'builtin'),
    ...mcpPatch(state.mcp ?? [], 'desktop'),
  ]
}

// A plugin may bring a page of its own, served by the assistant's web server: package.json
//   "edmore": { "page": { "title": "Tango", "path": "/plugins/tango-twins/" } }
// The control panel shows an Open page button for it (docs/cookbook/7-plugin-page.md).
export function pluginPage(manifest) {
  const page = manifest?.edmore?.page
  if (!page || typeof page.title !== 'string' || !page.title.trim() || typeof page.path !== 'string') return undefined
  if (!/^\/plugins\/[A-Za-z0-9._~\/-]*$/.test(page.path) || page.path.includes('..')) return undefined
  return { title: page.title.trim().slice(0, 60), path: page.path }
}

export function validatePluginDependencies(rows) {
  const byId = new Map(rows.map(row => [row.id, row]))
  for (const row of rows) {
    if (row.required && row.disabled) throw new Error(`${row.id}: required Core service cannot be disabled`)
    if (row.disabled) continue
    const missing = (row.requires ?? []).filter(id => !byId.has(id) || byId.get(id).disabled)
    if (missing.length) throw new Error(`${row.id} requires ${missing.join(', ')}. Enable the dependency or disable its dependent features first.`)
  }
}

export function planPluginToggle(rows, id, enabled) {
  const original = new Map(rows.map(row => [row.id, row]))
  const target = original.get(id)
  if (!target || target.parent || target.kind === 'package') throw new Error('Unknown plugin id')
  if (enabled !== null && typeof enabled !== 'boolean') throw new Error('Invalid enabled value')
  const next = new Map(rows.map(row => [row.id, { ...row }]))
  const disabled = enabled === null ? Boolean(target.base_disabled) : !enabled
  next.get(id).disabled = disabled
  if (!disabled) {
    const visited = new Set()
    const enable = key => {
      if (visited.has(key)) return
      visited.add(key)
      const row = next.get(key)
      if (!row) throw new Error(`Missing plugin dependency: ${key}`)
      row.disabled = false
      for (const dependency of row.requires ?? []) enable(dependency)
    }
    enable(id)
  } else {
    let changed = true
    while (changed) {
      changed = false
      for (const row of next.values()) {
        if (!row.disabled && (row.requires ?? []).some(key => next.get(key)?.disabled)) {
          row.disabled = true
          changed = true
        }
      }
    }
  }
  validatePluginDependencies([...next.values()])
  return [...next.values()].filter(row => Boolean(row.disabled) !== Boolean(original.get(row.id).disabled)).map(row => ({ id: row.id, disabled: row.disabled }))
}

// The environment of a plugin command: the app's Node, its pnpm and the client's tools come first on the path. Windows
// spells the variable Path, and a second PATH key next to it leaves which one a child reads to chance, so keep one.
export function commandEnv(config, base = process.env) {
  const env = { ...base }
  delete env.NODE_OPTIONS
  delete env.ELECTRON_RUN_AS_NODE
  const keys = Object.keys(env).filter(name => name.toLowerCase() === 'path')
  const key = keys[0] ?? 'PATH', current = keys.map(name => env[name]).filter(Boolean)
  for (const name of keys) delete env[name]
  env[key] = [dirname(config.node), base.EDMORE_PNPM_BIN, join(config.root, 'node_modules', '.bin'), ...current].filter(Boolean).join(delimiter)
  return env
}

// pnpm on Windows reads a `file:` path on another drive as relative to the project and fails with ENOENT
// (`<profile>\\G:\\...`). A local plugin on another drive is copied next to the app's data first, on the profile's drive.
export function crossDrive(path, base, platform = process.platform) {
  if (platform !== 'win32') return false
  return win32.parse(path).root.toLowerCase() !== win32.parse(base).root.toLowerCase()
}

export async function stageLocalPlugin(target, name, directory, base, platform = process.platform) {
  const path = target.startsWith('file:') ? target.slice(5) : undefined
  if (!path || !isAbsolute(path) || !crossDrive(path, base, platform)) return target
  const copy = join(directory, 'sources', name.replace(/[^A-Za-z0-9._-]+/g, '_'))
  await rm(copy, { recursive: true, force: true })
  await mkdir(copy, { recursive: true })
  if (/\.(tgz|tar\.gz)$/.test(path)) {
    const file = join(copy, basename(path))
    await cp(path, file)
    return `file:${file}`
  }
  await cp(path, copy, { recursive: true, filter: source => !/[\\/](node_modules|\.git)([\\/]|$)/.test(source.slice(path.length)) })
  return `file:${copy}`
}

// A half-written file must never replace a good one. Plugin settings can hold secrets, hence the mode.
async function replaceFile(path, text) {
  const temporary = `${path}.${randomUUID()}.tmp`
  await writeFile(temporary, text, { mode: 0o600 })
  await rename(temporary, path)
}

export class PluginManager {
  // Features a build leaves out; user settings cannot turn them back on.
  forcedOff = []
  // The twins' MCP servers (main.mjs): [{ id: 'tem_twin', title, url }]. Always listed first in the MCP list.
  builtinMcp = () => []

  // stateKey keeps settings across runtime paths; packaged builds change config.root on every update.
  constructor(config, dataDir, run = exec, stateKey = config.root) {
    this.config = config
    this.run = run
    const key = createHash('sha256').update(JSON.stringify([stateKey, config.profile, process.env.DSH_HOME ?? ''])).digest('hex').slice(0, 20)
    this.directory = join(dataDir, 'plugins', key)
    this.path = join(this.directory, 'desktop.patch.yml')
    this.statePath = join(this.directory, 'plugins.json')
  }

  async read() {
    try { return { packages: [], ...JSON.parse(await readFile(this.statePath, 'utf8')) } }
    catch (error) { if (error.code === 'ENOENT') return { added: [], disabled: {}, packages: [] }; throw error }
  }

  async mcpList() {
    const state = await this.read()
    const inventory = JSON.parse(await this.command('list'))
    const overrides = state.mcp ?? []
    const base = mcpInventory(inventory, state).filter(row => row.mcpConnection && !overrides.some(item => item.id === row.mcpConnection.id))
      .map(row => ({ ...row.mcpConnection, source: 'profile', enabled: !(state.disabled[row.id] ?? row.disabled) }))
    return { rows: [...builtinMcpRows(this.builtinMcp(), state).map(publicMcp), ...base, ...overrides.map(row => ({ ...publicMcp(row), source: row.profileId ? 'profile' : 'desktop' }))] }
  }

  async localHttpMcp() {
    const state = await this.read()
    const inventory = JSON.parse(await this.command('mcp'))
    const overrides = state.mcp ?? []
    const base = mcpInventory(inventory, state).filter(row => row.mcpConnection && !overrides.some(item => item.id === row.mcpConnection.id))
      .map(row => ({ ...row.mcpConnection, headers: row.mcpConfig?.headers ?? {}, enabled: !(state.disabled[row.id] ?? row.disabled) }))
    return [...base, ...overrides.map(row => ({ ...row, headers: row.preserveHeaders ? row.profileConfig?.headers ?? {} : row.headers }))].filter(row => row.enabled)
  }

  async saveMcp(input) {
    if (this.busy) throw new Error('pluginBusy')
    this.busy = true
    try {
      const state = await this.read()
      const rows = state.mcp ?? []
      const builtin = this.builtinMcp().find(row => row.id === input?.id)
      if (builtin) {
        // A twin's own server can only be switched on or off here; its port is set under Twins.
        if (input.remove === true || typeof input.enabled !== 'boolean') throw new Error('mcpBuiltinFixed')
        state.builtinOff = { ...state.builtinOff, [builtin.id]: !input.enabled }
      }
      else if (input?.remove === true) state.mcp = rows.filter(row => row.id !== input.id)
      else {
        const old = rows.find(row => row.id === input?.id)
        const row = normalizeMcp(input, old)
        if (!old && rows.length >= 20) throw new Error('Maximum 20 MCP connections')
        const inventory = JSON.parse(await this.command('mcp'))
        const existing = mcpInventory(inventory, state).find(item => item.mcpServerName === row.id)
        if (existing) {
          if (!existing.mcpConnection || existing.parent) throw new Error('This MCP name belongs to a non-editable profile plugin')
          row.profileId = existing.id
          row.profileConfig = existing.mcpConfig
          row.preserveHeaders = input.secrets === undefined && (old?.preserveHeaders ?? !old)
          if (row.preserveHeaders) row.secretConfigured = existing.mcpConnection.secretConfigured
        }
        state.mcp = [...rows.filter(item => item.id !== row.id), row]
      }
      await this.save(state)
      return this.mcpList()
    } finally { this.busy = false }
  }

  async save(state) {
    const inventory = JSON.parse(await this.command('list'))
    validatePluginDependencies(inventory.rows.map(row => ({ ...row, disabled: Object.hasOwn(state.disabled, row.id) ? state.disabled[row.id] : row.disabled })))
    await mkdir(this.directory, { recursive: true })
    // The patch is derived on launch as well, so interrupted metadata writes cannot activate a partial edit.
    await replaceFile(this.statePath, JSON.stringify(state, null, 2))
    await this.writePatch(state)
  }

  async writePatch(state = undefined) {
    state ??= await this.read()
    state = { ...state, disabled: { ...state.disabled, ...Object.fromEntries(this.forcedOff.map(id => [id, true])) } }
    const inventory = JSON.parse(await this.command('list'))
    validatePluginDependencies(inventory.rows.map(row => ({ ...row,
      disabled: Object.hasOwn(state.disabled, row.id) ? state.disabled[row.id] : row.disabled })))
    await mkdir(this.directory, { recursive: true })
    await replaceFile(this.path, JSON.stringify(pluginPatch(state, this.builtinMcp()), null, 2))
    return this.path
  }

  async command(operation, spec = '') {
    const env = commandEnv(this.config)
    const result = await this.run(this.config.node, ['--import', 'tsx/esm',
      fileURLToPath(new URL('./profile-inspector.mjs', import.meta.url)), this.config.root, this.config.profile, operation, spec],
    { cwd: this.config.root, env, windowsHide: true, timeout: operation === 'list' ? 15000 : 120000, maxBuffer: 1024 * 1024 })
    return result.stdout
  }

  // The installed package's manifest, from the profile's node_modules (where `dsh plugin add` puts it).
  async manifest(name) {
    const home = process.env.DSH_HOME || join(homedir(), '.dsh')
    try { return JSON.parse(await readFile(join(home, 'profiles', this.config.profile, 'node_modules', packageName(name), 'package.json'), 'utf8')) }
    catch { return undefined }
  }

  /** The macOS permissions that the installed plugins ask for (permissions.mjs). */
  async permissions() {
    const state = await this.read()
    const rows = await Promise.all(state.added.filter(row => !state.disabled[row.id]).map(async row => ({ name: row.name, permissions: pluginPermissions(await this.manifest(row.name)) })))
    return rows.filter(row => row.permissions.length)
  }
  async list() {
    const state = await this.read()
    const inventory = JSON.parse(await this.command('list'))
    const pages = Object.fromEntries(await Promise.all(state.added.map(async row => [row.id, pluginPage(await this.manifest(row.name))])))
    return { rows: [...inventory.rows.map(row => ({ ...row, source: 'base',
      base_disabled: row.disabled,
      overridden: Object.hasOwn(state.disabled, row.id),
      disabled: Object.hasOwn(state.disabled, row.id) ? state.disabled[row.id] : row.disabled })),
    ...state.added.map(row => ({ id: row.id, name: row.name, source: 'desktop', removable: true,
      disabled: state.disabled[row.id] ?? false, page: pages[row.id] })),
    ...state.packages.filter(name => !state.added.some(row => row.name === name)).map(name => ({
      id: `package:${name}`, name, source: 'desktop', removable: true, kind: 'package', disabled: false,
    }))], bundles: inventory.bundles }
  }

  async previewToggle(id, enabled) {
    return { changes: planPluginToggle((await this.list()).rows, id, enabled) }
  }

  async toggle(id, enabled, expectedChanges) {
    if (this.busy) throw new Error('pluginBusy')
    this.busy = true
    try {
      const inventory = await this.list()
      if (!inventory.rows.some(row => row.id === id && !row.parent && row.kind !== 'package')) throw new Error('Unknown plugin id')
      const state = await this.read()
      const changes = planPluginToggle(inventory.rows, id, enabled)
      if (expectedChanges && JSON.stringify(changes) !== JSON.stringify(expectedChanges)) throw new Error('Plugin dependencies changed; review the changes again')
      for (const change of changes) state.disabled[change.id] = change.disabled
      if (enabled === null) delete state.disabled[id]
      else if (typeof enabled === 'boolean') state.disabled[id] = !enabled
      else throw new Error('Invalid enabled value')
      await this.save(state)
      return await this.list()
    } finally { this.busy = false }
  }

  async install(spec, config) {
    const { name, target } = await resolvePluginSpec(spec)
    if (!config || typeof config !== 'object' || Array.isArray(config)) throw new Error('invalidConfig')
    if (this.busy) throw new Error('pluginBusy')
    this.busy = true
    try {
      const before = JSON.parse(await this.command('list'))
      await this.command('add', await stageLocalPlugin(target, name, this.directory, this.directory))
      const inventory = JSON.parse(await this.command('list'))
      const state = await this.read()
      if (!state.packages.includes(name) && !before.bundles.includes(name) && !before.rows.some(row => row.name === name)) state.packages.push(name)
      if (!inventory.bundles.includes(name) && !inventory.rows.some(row => row.name === name) && !state.added.some(row => row.name === name)) {
        state.added.push({ id: `desktop-${randomUUID()}`, name, config })
      }
      await this.save(state)
      return { ...await this.list(), notice: inventory.bundles.includes(name) && Object.keys(config).length ? 'bundleOwnConfig' : 'installed' }
    } finally { this.busy = false }
  }

  // Plugins live in the runtime's node_modules, so a new runtime needs them installed again.
  async restorePackages(profile) {
    const { packages } = await this.read()
    if (!packages.length) return []
    const dependencies = JSON.parse(await readFile(join(profile, 'package.json'), 'utf8')).dependencies ?? {}
    const failed = []
    for (const name of packages) {
      const spec = dependencies[name]
      try { await this.command('add', spec?.startsWith('file:') ? spec : spec ? `${name}@${spec}` : name) }
      catch { failed.push(name) }
    }
    return failed
  }

  /** Forgets an installed plugin that now comes with the app, without running pnpm: its row, its package and its bundle. */
  async retire(name, rowId) {
    const state = await this.read()
    const ids = [rowId, `package:${name}`, ...state.added.filter(row => row.name === name).map(row => row.id)]
    if (state.packages.includes(name) || state.added.some(row => row.name === name) || ids.some(id => id in state.disabled)) {
      state.added = state.added.filter(row => row.name !== name)
      state.packages = state.packages.filter(item => item !== name)
      for (const id of ids) delete state.disabled[id]
      await replaceFile(this.statePath, JSON.stringify(state, null, 2))
    }
    const path = join(process.env.DSH_HOME || join(homedir(), '.dsh'), 'profiles', this.config.profile, 'package.json')
    let manifest
    try { manifest = JSON.parse(await readFile(path, 'utf8')) }
    catch (error) { if (error.code === 'ENOENT') return; throw error }
    const profile = manifest.dsh?.profile, bundles = profile?.bundles ?? []
    if (!manifest.dependencies?.[name] && !bundles.includes(name)) return
    delete manifest.dependencies?.[name]
    if (profile) profile.bundles = bundles.filter(item => item !== name)
    await replaceFile(path, JSON.stringify(manifest, null, 2) + '\n')
  }

  async remove(id) {
    if (this.busy) throw new Error('pluginBusy')
    this.busy = true
    try {
      const state = await this.read()
      const row = state.added.find(row => row.id === id)
      const name = row?.name ?? (typeof id === 'string' && id.startsWith('package:') ? id.slice(8) : '')
      if (!state.packages.includes(name)) throw new Error('Only desktop-added plugins can be removed here')
      await this.command('remove', packageName(name))
      state.added = state.added.filter(item => item.name !== name)
      state.packages = state.packages.filter(item => item !== name)
      delete state.disabled[id]
      const remaining = JSON.parse(await this.command('list'))
      const ids = new Set([...remaining.rows, ...state.added].map(item => item.id))
      for (const key of Object.keys(state.disabled)) if (!ids.has(key)) delete state.disabled[key]
      await this.save(state)
      return await this.list()
    } finally { this.busy = false }
  }
}
