// EDMORE: the assistant and two digital twins (TEM and SEM), on one computer, for one person.
// Each twin has its own MCP server and its own direct API, on ports the person chooses (ports.mjs, Twins tab).
// There is no login, no cloud mode, no Wiki and no Tango.
import { app, BrowserWindow, Menu, net, Tray, nativeImage, ipcMain, dialog, shell, clipboard, powerSaveBlocker, session, desktopCapturer, systemPreferences } from 'electron'
import { readFile, writeFile, mkdir } from 'node:fs/promises'
import { existsSync } from 'node:fs'
import { delimiter, dirname, join, resolve } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { Supervisor } from './supervisor.mjs'
import { PluginManager, resolvePluginSpec } from './plugins.mjs'
import { Permissions, permissionIds } from './permissions.mjs'
import { SkillManager } from './skills.mjs'
import { explain, messages } from './locale.mjs'
import { trayTemplate } from './menus.mjs'
import { aboutDetail } from './contributors.mjs'
import { loadDesktopConfig, isClientRoot } from './config.mjs'
import { releaseStaleProfileLink, runtimeLayout, toolEnv, isolatePython } from './runtime-install.mjs'
import { ensureRuntime } from './setup.mjs'
import { isLayoutChange, isWorkbenchLink, TwinController } from './twin.mjs'
import { SEM_SPLIT, useSplitLayout } from './split-layout.mjs'
import { enableHid } from './hid.mjs'
import { grantWorkspaceToUser } from './workspace-acl.mjs'
import { SemTwinController } from './sem-twin.mjs'
import { TwinMcp } from './twin-mcp.mjs'
import { ToolEditor, editedPath } from './tool-editor.mjs'
import { watchEditedTools } from './mcp-tools-watch.mjs'
import { releasesPage, testFeed, Updater } from './updater.mjs'
import { updateChannel } from './update-channel.mjs'
import { dataFolder, productName } from './product.mjs'
import { defaultPorts, mcpUrl, onlyViewChanged, readPorts, savePorts } from './ports.mjs'

const here = dirname(fileURLToPath(import.meta.url))
const appName = productName
app.setName(appName)
// The former name's folder, if there is one. A folder given as --user-data-dir wins.
if (!app.commandLine.hasSwitch('user-data-dir')) app.setPath('userData', dataFolder(app.getPath('appData')))
if (!app.isPackaged && process.env.EDMORE_DESKTOP_TEST_DATA_DIR) app.setPath('userData', process.env.EDMORE_DESKTOP_TEST_DATA_DIR)
let panel, workspace, tray, supervisor, plugins, quitting = false, timer, quittingTask, workspaceLoadFailed = false
let language = 'en', scriptPython = '', preferencesPath, mutationBusy = false, twin, semTwin, ports, dataDir, bundled = false, toolEditor, updater, launchUpdate
const editedTools = key => editedPath(join(dataDir, 'tools'), key)
const panelUrl = pathToFileURL(join(here, 'renderer/index.html')).href
const t = key => messages(language)[key] ?? key
// Features of the full EDMORE client this app leaves out. Models stay: HU, Bonsai, Strata, Claude.
const featurePackages = ['hu', 'bonsai', 'strata', 'claude'].map(id => `@edmore/plugin-${id}`)
const forcedOff = ['edmore-plan-judge', 'edmore-jev-decisions', 'computer-use', 'computer-use-cua-driver-mcp']

// The twins' MCP servers, as the assistant and the MCP list see them.
const builtinMcp = () => [
  ...(twin ? [{ id: 'tem_twin', title: t('temTwin'), url: mcpUrl(ports.tem.mcp) }] : []),
  ...(semTwin ? [{ id: 'sem_twin', title: t('semTwin'), url: mcpUrl(ports.sem.mcp) }] : []),
]

function showPanel(tab = 'overview') {
  if (process.platform === 'darwin') void app.dock.show()
  if (panel && !panel.isDestroyed()) { panel.show(); panel.focus(); panel.webContents.send('edmore:tab', tab); return }
  panel = new BrowserWindow({ width: 1040, height: 780, minWidth: 760, minHeight: 560, title: appName,
    webPreferences: { preload: join(here, 'preload.cjs'), contextIsolation: true, nodeIntegration: false, sandbox: true } })
  panel.webContents.setWindowOpenHandler(() => ({ action: 'deny' }))
  panel.webContents.on('will-navigate', event => event.preventDefault())
  // The red close button only hides the panel, like every other window; the Dock icon stays so a click on it brings
  // back the window used last. 'Close Interface (Keep Menu Bar)' is the one that hides everything and the Dock icon.
  panel.on('close', event => { if (!quitting) { event.preventDefault(); panel.hide() } })
  panel.webContents.once('did-finish-load', () => panel.webContents.send('edmore:tab', tab))
  void panel.loadURL(panelUrl)
}

let lastWindow
app.on('browser-window-focus', (_event, window) => { lastWindow = window })

function showLastWindow() {
  // the window focused last, if it still exists (closing a window often only hides it)
  const window = lastWindow && !lastWindow.isDestroyed() ? lastWindow : undefined
  if (!window) return false
  if (process.platform === 'darwin') void app.dock.show()
  if (window.isMinimized()) window.restore()
  window.show(); window.focus()
  return true
}

function background() {
  for (const window of BrowserWindow.getAllWindows()) window.hide()
  if (process.platform === 'darwin') app.dock.hide()
}

// One time per installation; a model the user picks afterwards stays.
async function applyModelDefault(dshHome) {
  const marker = join(dataDir, 'model-default-applied')
  if (existsSync(marker)) return
  const path = join(dshHome, 'edmore', 'llm-providers.json')
  const store = await readFile(path, 'utf8').then(JSON.parse).catch(error => { if (error.code === 'ENOENT') return {}; throw error })
  await mkdir(dirname(path), { recursive: true })
  await writeFile(path, JSON.stringify({ ...store, activeProvider: 'llm3-hu' }, null, 2), { mode: 0o600 })
  await writeFile(marker, 'llm3-hu\n')
}

function twinWindow(url) {
  const window = new BrowserWindow({ width: 1440, height: 1000, show: false, title: t('temTwin'),
    webPreferences: { backgroundThrottling: false, contextIsolation: true, nodeIntegration: false, sandbox: true } })
  window.webContents.setWindowOpenHandler(({ url: target }) => {
    if (isWorkbenchLink(target, ports.tem.workbench)) workbenchWindow('tem', target)
    return { action: 'deny' }
  })
  // Only the page's own UI layout menu may reload it (a new skin); nothing else leaves the twin page.
  window.webContents.on('will-navigate', (event, target) => { if (!isLayoutChange(window.webContents.getURL(), target)) event.preventDefault() })
  window.on('page-title-updated', event => event.preventDefault())
  // The page is a view of the Python engine: closing hides it (opening again is instant); a crashed page is replaced.
  window.on('close', event => { if (quitting) return; event.preventDefault(); window.hide() })
  window.once('closed', () => twin.windowLost(window))
  window.webContents.once('render-process-gone', () => twin.windowLost(window))
  // Controls on the left, the screen on the right, as on main-dev (plugin-talos/desktop/split-layout.mjs).
  useSplitLayout(window)
  void window.loadURL(url)
  return window
}

// The SEM twin's page is a view of the simulation in its Python process, so closing the window loses nothing.
function semTwinWindow(url) {
  const window = new BrowserWindow({ width: 1440, height: 1000, show: false, title: t('semTwin'),
    webPreferences: { contextIsolation: true, nodeIntegration: false, sandbox: true } })
  window.webContents.setWindowOpenHandler(({ url: target }) => {
    if (isWorkbenchLink(target, ports.sem.workbench)) workbenchWindow('sem', target)
    return { action: 'deny' }
  })
  window.webContents.on('will-navigate', (event, target) => { if (new URL(target).origin !== new URL(url).origin) event.preventDefault() })
  window.on('page-title-updated', event => event.preventDefault())
  window.once('closed', () => semTwin.windowLost(window))
  window.webContents.once('render-process-gone', () => semTwin.windowLost(window))
  // The same draggable split as the TEM twin (Meng 2026-12-04: the SEM columns could not be resized).
  useSplitLayout(window, SEM_SPLIT)
  void window.loadURL(url)
  return window
}

// The twins' Python Workbench: every function is a script that can be read, edited and run against the twin.
const workbenches = {}
function workbenchWindow(key, url) { pageWindow(`workbench-${key}`, `${t(key === 'tem' ? 'temTwin' : 'semTwin')} · Workbench`, url) }

// A web page in a window of its own (a twin's Workbench, a plugin's page), kept on that page's own address.
function pageWindow(key, title, url) {
  let window = workbenches[key]
  const page = url.split('#')[0]
  if (window && !window.isDestroyed() && window.webContents.getURL().startsWith(page) && url !== page && window.webContents.getURL() !== url)
    void window.webContents.loadURL(url)                // same page, another tab (#mcp): no reload, the page follows the hash
  if (!window || window.isDestroyed() || !window.webContents.getURL().startsWith(page)) {
    if (window && !window.isDestroyed()) window.destroy()
    window = workbenches[key] = new BrowserWindow({ width: 1400, height: 950, title,
      webPreferences: { contextIsolation: true, nodeIntegration: false, sandbox: true } })
    window.webContents.setWindowOpenHandler(() => ({ action: 'deny' }))
    window.webContents.on('will-navigate', (event, target) => { if (new URL(target).origin !== new URL(page).origin) event.preventDefault() })
    window.on('page-title-updated', event => event.preventDefault())
    void window.loadURL(url)
  }
  window.show(); window.focus()
}

async function openTwin(controller = twin) {
  try { await controller.open(); return { ok: true } }
  catch (error) { showPanel('twins'); return { ok: false, error: error.message } }
}

// `settings` opens the workspace's own settings at that section (Models, MCP, ...).
const workspaceUrl = (endpoint, settings) => `${endpoint}/edmore?lang=${language}${settings ? `&settings=${encodeURIComponent(settings)}` : ''}`

async function openWorkspace(settings = '') {
  if (!['running', 'external'].includes(supervisor.state.phase)) throw new Error(t('notReady'))
  if (process.platform === 'darwin') void app.dock.show()
  const endpoint = supervisor.endpoint
  if (workspace && !workspace.isDestroyed()) {
    workspace.show(); workspace.focus()
    if (settings || workspaceLoadFailed) {
      try { await workspace.loadURL(workspaceUrl(endpoint, settings)); workspaceLoadFailed = false }
      catch (error) { workspaceLoadFailed = true; throw error }
    }
    return
  }
  workspace = new BrowserWindow({ width: 1400, height: 920, title: `${appName} Workspace`,
    webPreferences: { contextIsolation: true, nodeIntegration: false, sandbox: true, ...(twin ? { preload: join(here, 'preload-workspace.cjs') } : {}) } })
  workspace.webContents.setWindowOpenHandler(() => ({ action: 'deny' }))
  workspace.webContents.on('will-navigate', (event, url) => { if (new URL(url).origin !== new URL(endpoint).origin) event.preventDefault() })
  try { await workspace.loadURL(workspaceUrl(endpoint, settings)); workspaceLoadFailed = false }
  catch (error) { workspaceLoadFailed = true; throw error }
}

const fullState = () => ({ ...supervisor.state, twin: twin?.state, semTwin: semTwin?.state, ports, python: scriptPython, builtinMcp: builtinMcp() })

function publish() {
  if (panel && !panel.isDestroyed()) panel.webContents.send('edmore:state', fullState())
  if (!tray) return
  const state = supervisor.state
  tray.setToolTip(`${appName} · ${t(state.phase)}`)
  if (process.platform === 'darwin') tray.setTitle(`${appName} · ${t(state.phase)}`)
  tray.setContextMenu(Menu.buildFromTemplate(trayTemplate(state, language, {
    action: name => void action(name), panel: () => showPanel(), tab: id => showPanel(id),
    language: id => void changeLanguage(id), background, quit: () => app.quit(), about: showAbout, updates: () => void showUpdates(),
    ...(twin ? { twin: () => void openTwin(twin) } : {}),
    ...(semTwin ? { semTwin: () => void openTwin(semTwin) } : {}),
  })))
}

function showAbout() {
  const parent = BrowserWindow.getFocusedWindow()
  const options = { type: 'info', title: t('about'), message: `${appName} ${app.getVersion()}`, detail: aboutDetail(), buttons: ['OK'] }
  void (parent ? dialog.showMessageBox(parent, options) : dialog.showMessageBox(options))
}

// Updates (updater.mjs): the app looks for a new release at start and every 6 hours, asks before it downloads, and asks
// again before it restarts, so neither a long acquisition nor a conversation is cut off without a click.
const updateText = (key, values = {}) => t(key).replace(/\{(\w+)\}/g, (_match, name) => values[name] ?? '')
const updateValues = () => ({ version: updater.state.latest, installed: updater.state.version, size: Math.round(updater.state.size / 1e6) })
const openReleasePage = () => shell.openExternal(updater?.state.notesUrl || releasesPage(updateChannel ?? { repository: 'ben-mengz/EDMORE' }))

const permissions = new Permissions({ system: systemPreferences, open: url => shell.openExternal(url),
  capture: () => desktopCapturer.getSources({ types: ['screen'], thumbnailSize: { width: 1, height: 1 } }) })

// Asks at start and after a plugin was installed, when a plugin needs a macOS permission that the app does not have (an
// update can take a permission away as well: the app has no paid Apple signature).
async function remindPermissions() {
  if (!permissions.supported) return
  const missing = permissions.missing(await plugins.permissions())
  if (!missing.length) return
  const names = missing.map(row => t(`permission_${row.id}`)).join(', ')
  const { response } = await dialog.showMessageBox({ type: 'info', message: t('permissionsMissing'), buttons: [t('permissionsShow'), t('updateLater')], defaultId: 0, cancelId: 1,
    detail: `${[...new Set(missing.flatMap(row => row.plugins))].join(', ')}: ${names}\n\n${t('permissionsMissingBody')}` })
  if (response === 0) showPanel('settings')
}

async function showUpdates() {
  showPanel('settings')
  await updater?.check({ manual: true })
}

async function offerUpdate() {
  await updater.check()
  const { phase, supported } = updater.state
  if (!supported || phase !== 'available' || !updater.asset || updater.dismissed) return
  const { response } = await dialog.showMessageBox({ type: 'info', message: updateText('updateAvailable', updateValues()), detail: updateText('updateAskDownload', updateValues()),
    buttons: [t('updateDownload'), t('updateLater'), t('updateNotes')], defaultId: 0, cancelId: 1 })
  if (response === 0) return downloadUpdate()
  await updater.dismiss()
  if (response === 2) await openReleasePage()
}

async function downloadUpdate() {
  const { phase, error } = await updater.download()
  if (phase === 'ready') return askInstallUpdate()
  // The download runs in the background, so a failure must not show only on the Settings tab (Mac test 2026-12-22).
  if (error) await dialog.showMessageBox({ type: 'warning', message: updateText('updateNotDownloaded', updateValues()), detail: t(error), buttons: ['OK'] })
}

async function askInstallUpdate() {
  const { response } = await dialog.showMessageBox({ type: 'question', message: updateText('updateReady', updateValues()), detail: t('updateAskRestart'),
    buttons: [t('updateRestart'), t('updateLater')], defaultId: 0, cancelId: 1 })
  if (response === 0) await installUpdate()
}

async function installUpdate() {
  if (launchUpdate || updater.busy) return
  if (supervisor.busy || plugins.busy || mutationBusy) { showPanel(); supervisor.publish({ error: t('waitQuit') }); return }
  mutationBusy = true
  try { launchUpdate = await updater.prepare() }
  catch { showPanel('settings'); return }       // the panel shows the reason (updater.state.error)
  finally { mutationBusy = false }
  app.quit()                                    // before-quit stops the twins and the assistant, then calls launchUpdate
}

function applicationMenu() {
  Menu.setApplicationMenu(Menu.buildFromTemplate([{ label: appName, submenu: [
    { id: 'about', label: t('about'), click: showAbout },
    { id: 'updates', label: t('updateMenu'), click: () => void showUpdates() },
    { type: 'separator' },
    { label: t('panel'), accelerator: 'CmdOrCtrl+,', click: () => showPanel() },
    { label: t('twins'), click: () => showPanel('twins') },
    { label: t('mcp'), click: () => showPanel('mcp') },
    { label: t('plugins'), click: () => showPanel('plugins') },
    { label: t('skills'), click: () => showPanel('skills') },
    { label: t('models'), click: () => showPanel('models') },
    ...(twin ? [{ label: t('temTwin'), accelerator: 'CmdOrCtrl+Shift+T', click: () => void openTwin(twin) }] : []),
    ...(semTwin ? [{ label: t('semTwin'), accelerator: 'CmdOrCtrl+Shift+S', click: () => void openTwin(semTwin) }] : []),
    { type: 'separator' },
    // Cmd+Q quits everything, as people expect on a Mac; closing the windows keeps the twins running in the background.
    { id: 'background', label: t('background'), click: background },
    { id: 'quit-completely', label: t('fullQuit'), accelerator: 'CmdOrCtrl+Q', click: () => app.quit() },
  ] }, { role: 'editMenu' }, { role: 'viewMenu' }]))
}

async function changeLanguage(id) {
  if (id !== 'en') throw new Error('Invalid language')
  await writeFile(preferencesPath, JSON.stringify({ language: id }))
  language = id
  applicationMenu()
  if (panel && !panel.isDestroyed()) panel.webContents.send('edmore:language', language)
  publish()
  return language
}

// Runs fn with the assistant stopped and starts it again afterwards when it was running (plugin installs need that).
async function withAssistantStopped(fn) {
  const wasOwned = Boolean(supervisor.child)
  if (wasOwned) {
    if (workspace && !workspace.isDestroyed()) workspace.close()
    await supervisor.stop()
  }
  try { return await fn() }
  finally {
    // Started here, not through action('start'): the caller holds mutationBusy, which action() would refuse.
    if (wasOwned) {
      try {
        supervisor.config.pluginPatch = await plugins.writePatch()
        await supervisor.start()
        await supervisor.refresh()
        if (supervisor.state.phase === 'running') await supervisor.probeMcp()
      } catch (error) { supervisor.publish({ error: error.message }) }
    }
  }
}

// The assistant connects to the twins' MCP servers when it starts. A twin started later (after a failed start, or
// switched on again) is reached by restarting the assistant, if its tools did not appear on their own.
async function connectTwinTools(key) {
  const server = { tem: 'tem_twin', sem: 'sem_twin' }[key]
  if (!server || !supervisor.child || supervisor.state.phase !== 'running') return
  const listed = async () => {
    try {
      const response = await fetch(`${supervisor.config.baseUrl}/api/edmore/harness/tools?include=all`, { signal: AbortSignal.timeout(5000) })
      const { tools = [] } = await response.json()
      return tools.some(tool => tool.name?.startsWith(`mcp__${server}__`))
    } catch { return true }
  }
  for (let i = 0; i < 4; i++) {
    if (await listed()) return
    await new Promise(done => setTimeout(done, 2000))
  }
  await restartAssistant()
}

async function restartAssistant() {
  if (!supervisor.child) return
  supervisor.config.pluginPatch = await plugins.writePatch()
  if (workspace && !workspace.isDestroyed()) workspace.close()
  await supervisor.restart()
  await supervisor.refresh()
}

async function action(name) {
  let acquired = false
  try {
    if (['start', 'stop', 'restart'].includes(name)) {
      if (mutationBusy) throw new Error(t('pluginBusy'))
      mutationBusy = true; acquired = true
      if (plugins.busy) throw new Error(t('pluginBusy'))
    }
    if (name === 'background') background()
    else if (name === 'open') await openWorkspace()
    else if (name === 'models') await openWorkspace('models')
    else {
      if (name === 'start' || name === 'restart') supervisor.config.pluginPatch = await plugins.writePatch()
      if ((name === 'stop' || name === 'restart') && workspace && !workspace.isDestroyed()) workspace.close()
      await supervisor[name]()
      await supervisor.refresh()
      if (['running', 'external'].includes(supervisor.state.phase)) await supervisor.probeMcp()
    }
    return { ok: true }
  } catch (error) {
    supervisor.publish({ error: error.message })
    return { ok: false, error: error.message }
  } finally { if (acquired) mutationBusy = false }
}

// Earlier versions kept the default project in the installed runtime, which an update replaces; a project whose
// folder is gone stops every conversation in it. Such projects move to the assistant's working folder.
async function moveProjectsOutOfRuntime(path, runtimeRoot, workspace) {
  let store
  try { store = JSON.parse(await readFile(path, 'utf8')) }
  catch (error) { if (error.code !== 'ENOENT') console.error(`Projects not checked: ${path}: ${error.message}`); return }
  let changed = false
  for (const project of store.projects ?? []) {
    if (typeof project.cwd === 'string' && (project.cwd.startsWith(runtimeRoot) || !existsSync(project.cwd))) {
      project.cwd = workspace
      if (project.id === 'project-default' && project.name === 'SEM') project.name = 'Digital twins'
      changed = true
    }
  }
  if (changed) await writeFile(path, JSON.stringify(store, null, 2) + '\n')
}

async function main() {
  // Physical controllers (FEI HPC2 hand panels) on the twin pages: Electron has no WebHID chooser of its own.
  enableHid(session.defaultSession)
  dataDir = app.getPath('userData')
  await mkdir(dataDir, { recursive: true })
  preferencesPath = join(dataDir, 'preferences.json')
  ports = await readPorts(dataDir)
  // Plugins keep their own files under the data folder and read the twins' ports from ports.json.
  process.env.EDMORE_DATA_DIR = dataDir
  // Packaged builds keep their own data: ~/.dsh belongs to any source EDMORE client on this machine.
  const resources = app.isPackaged ? process.resourcesPath : process.env.EDMORE_DESKTOP_PAYLOAD_ROOT
  if (resources) {
    process.env.DSH_HOME ||= join(dataDir, 'dsh')
    process.env.EDMORE_DEFAULT_PROVIDER = 'llm3-hu'
    process.env.EDMORE_HIDDEN_PROVIDERS = 'openai'
    process.env.EDMORE_FEATURE_PACKAGES = JSON.stringify(featurePackages)
    // The assistant's working folder (files it reads and writes, shell commands): kept with the user's data.
    process.env.EDMORE_WORKSPACE ||= join(dataDir, 'workspace')
    // The assistant has a shell (bash on macOS, PowerShell on Windows) and write/edit, confined by the sandbox to this
    // workspace, so it can run a skill's scripts (Meng, 2026-12-04). EDMORE_NO_SHELL_TOOLS=1 turns them off again.
    await mkdir(process.env.EDMORE_WORKSPACE, { recursive: true })
    // Windows: the shell's sandbox labels the workspace before each command, which needs full control of it
    // (a data folder on another drive, e.g. F:\, often inherits only Modify). Only this folder is changed.
    await grantWorkspaceToUser(process.env.EDMORE_WORKSPACE)
    process.env.EDMORE_DEFAULT_PROJECT ||= 'Digital twins'
    await moveProjectsOutOfRuntime(join(process.env.DSH_HOME, 'edmore', 'workspace.json'), join(dataDir, 'runtime'), process.env.EDMORE_WORKSPACE)
    await applyModelDefault(process.env.DSH_HOME)
  }
  // The app is English only; an older install's language preference is ignored.
  const { path: configPath, config } = await loadDesktopConfig(dataDir, app.isPackaged ? '' : resolve(here, '../client'))
  config.mode = 'local'
  // Packaged builds run the installed runtime; EDMORE_DESKTOP_PAYLOAD_ROOT exercises the same path from source.
  let runtimeChanged = false, runtime
  bundled = Boolean(resources) && !process.env.EDMORE_CLIENT_DIR
  if (bundled) {
    const layout = runtimeLayout({ resources, dataDir })
    runtime = await ensureRuntime({ layout, t, title: appName, preload: join(here, 'preload-setup.cjs'),
      page: pathToFileURL(join(here, 'renderer/setup.html')).href, onCancel: () => { quitting = true; app.quit() } })
    runtimeChanged = await releaseStaleProfileLink(process.env.DSH_HOME, runtime.paths.client)
    Object.assign(config, { root: runtime.paths.client, node: layout.nodeBin })
    // Plugins that need Python packages of their own install them with the app's uv (docs/plugin-examples/tango-twins).
    process.env.EDMORE_UV = layout.uv
    // Installing a plugin runs the bundled pnpm; a fresh computer has no pnpm (or Node) of its own.
    process.env.EDMORE_PNPM_BIN = layout.pnpmBin
    // Windows spells the variable Path; toolEnv keeps whichever spelling the environment uses.
    // Every Python the app starts (twins, MCP servers, Jupyter, the assistant's shell) inherits this environment.
    isolatePython(process.env)
    const env = toolEnv(layout), key = Object.keys(env).find(name => name.toLowerCase() === 'path') ?? 'PATH'
    process.env[key] = env[key]
  }
  supervisor = new Supervisor(config)
  supervisor.on('state', publish)
  const pluginManager = value => {
    const manager = new PluginManager(value, dataDir, undefined, bundled ? 'bundled-runtime' : undefined)
    if (bundled) manager.forcedOff = forcedOff
    manager.builtinMcp = builtinMcp
    return manager
  }
  plugins = pluginManager(config)
  if (bundled) {
    const python = runtime.paths.python, launcher = join(runtime.paths.mcp, 'twin_mcp.py')
    scriptPython = python
    // The Data panel's Import reads files with the app's Python (runtime/edmore_data.py, backend data-import.ts).
    process.env.EDMORE_PYTHON = python
    // `python` in the assistant's shell is the app's Python (twins' packages, numpy, Pillow …): skills' scripts run with it.
    const pathKey = Object.keys(process.env).find(name => name.toLowerCase() === 'path') ?? 'PATH'
    process.env[pathKey] = [dirname(python), process.env[pathKey]].filter(Boolean).join(delimiter)
    // Voice control (/talk) runs on it as well; on Linux only the system's Python can read other programs' controls.
    if (process.platform !== 'linux') process.env.EDMORE_MICDIVE_PYTHON = python
    process.env.EDMORE_DATA_SCRIPT = join(runtime.paths.mcp, 'edmore_data.py')
    // New Workbench functions are saved in the data folder, so they survive an app update (the runtime is replaced).
    const workbenchEnv = { ...process.env, TEM_TWIN_PLUGINS: join(dataDir, 'workbench', 'tem'), SEM_TWIN_PLUGINS: join(dataDir, 'workbench', 'sem'),
      // The Workbench's MCP tools tab: the copy of the MCP tool code it edits, and the MCP server it lists and tries
      TEM_TWIN_MCP_EDIT: editedTools('tem'), SEM_TWIN_MCP_EDIT: editedTools('sem') }
    for (const key of ['tem', 'sem'])         // read when a twin starts, so a changed MCP port is used
      Object.defineProperty(workbenchEnv, `${key.toUpperCase()}_TWIN_MCP_URL`, { enumerable: true, get: () => mcpUrl(ports[key].mcp) })
    // Each twin's own MCP server, on its MCP port, reaching the twin through its direct API port.
    const temMcp = new TwinMcp({ python, root: runtime.paths.twin, package: 'tem_twin3', launcher, edited: () => editedTools('tem'), env: workbenchEnv,
      args: port => ['--transport', 'http', '--http-host', '127.0.0.1', '--http-port', String(port), '--openscript-host', '127.0.0.1',
        '--openscript-port', String(ports.tem.api), '--start-twin', 'no'] })
    const semMcp = new TwinMcp({ python, root: runtime.paths.sem, package: 'sem_twin', launcher, edited: () => editedTools('sem'), env: workbenchEnv,
      args: port => ['--transport', 'http', '--http-host', '127.0.0.1', '--http-port', String(port), '--host', '127.0.0.1',
        '--port', String(ports.sem.api), '--start-twin', 'no'] })
    const logTimers = {}
    for (const [key, server] of [['tem', temMcp], ['sem', semMcp]]) server.on('log', text => {
      if (panel && !panel.isDestroyed()) panel.webContents.send('edmore:tool-log', { twin: key, text })
      // the Workbench's MCP tools tab shows this output (print(), errors): <copy>.log, at most every half second
      clearTimeout(logTimers[key])
      logTimers[key] = setTimeout(() => void mkdir(join(dataDir, 'tools'), { recursive: true })
        .then(() => writeFile(`${editedTools(key)}.log`, server.log)).catch(() => {}), 500)
    })
    twin = new TwinController({ python, root: runtime.paths.twin, createWindow: twinWindow, mcp: temMcp, ports: () => ports.tem, env: workbenchEnv })
    twin.on('state', publish)
    // macOS App Nap slows a hidden window's page (a view of the TEM twin's engine): keep the app awake while the TEM
    // twin starts or runs, so its window stays live.
    let napBlock = null
    twin.on('state', state => {
      const on = ['starting', 'running'].includes(state.phase)
      if (on && napBlock === null) napBlock = powerSaveBlocker.start('prevent-app-suspension')
      else if (!on && napBlock !== null) { powerSaveBlocker.stop(napBlock); napBlock = null }
    })
    semTwin = new SemTwinController({ python, root: runtime.paths.sem, createWindow: semTwinWindow, mcp: semMcp, ports: () => ports.sem, env: workbenchEnv })
    toolEditor = new ToolEditor({ python, caller: join(runtime.paths.mcp, 'mcp_call.py'), directory: join(dataDir, 'tools'),
      twins: { tem: { controller: twin, server: temMcp, original: join(runtime.paths.twin, 'tem_twin3', 'mcp_server.py'), url: () => mcpUrl(ports.tem.mcp) },
        sem: { controller: semTwin, server: semMcp, original: join(runtime.paths.sem, 'sem_twin', 'mcp_server.py'), url: () => mcpUrl(ports.sem.mcp) } } })
    semTwin.on('state', publish)
    // A save in a Workbench's MCP tools tab writes tools/<twin>_mcp_server.py: restart that MCP server
    void watchEditedTools({ directory: join(dataDir, 'tools'), keys: ['tem', 'sem'], path: editedTools,
      restart: key => toolEditor.restart(key) }).catch(error => console.error('MCP tool code watcher:', error.message))
    ipcMain.handle('edmore:twin-open', event => {
      if (event.sender !== workspace?.webContents || !event.senderFrame.url.startsWith(`${supervisor.endpoint}/edmore`)) throw new Error('Untrusted twin request')
      // The workspace's Digital twin button asks which twin to open.
      return new Promise(done => {
        let chosen = false
        const choose = controller => () => { chosen = true; done(openTwin(controller)) }
        Menu.buildFromTemplate([
          { label: t('temTwin'), click: choose(twin) },
          { label: t('semTwin'), click: choose(semTwin) },
        ]).popup({ window: workspace, callback: () => setTimeout(() => { if (!chosen) done({ ok: true }) }, 300) })
      })
    })
  }
  // MicDive comes with the app. Installed as a plugin as well (dsh-click-by-number is its former name), /talk would be
  // registered twice.
  if (bundled) for (const [name, row] of [['micdive', 'micdive'], ['dsh-click-by-number', 'click-by-number']]) await plugins.retire(name, row)
  const lostPlugins = runtimeChanged ? await plugins.restorePackages(join(process.env.DSH_HOME, 'profiles', 'edmore-client')) : []
  const assertSender = event => {
    if (event.senderFrame !== panel?.webContents.mainFrame || event.senderFrame.url !== panelUrl) throw new Error('Untrusted desktop IPC sender')
  }
  const controllers = { tem: () => twin, sem: () => semTwin }
  ipcMain.handle('edmore:twins', async (event, operation, value) => {
    assertSender(event)
    if (operation === 'read') return { ports, python: scriptPython, state: { tem: twin?.state, sem: semTwin?.state } }
    if (operation === 'savePorts') {
      if (mutationBusy) throw new Error(t('lifecycleBusy'))
      mutationBusy = true
      try {
        const next = await savePorts(dataDir, value)
        const differs = key => JSON.stringify(next[key]) !== JSON.stringify(ports[key])
        // Only the layout changed: the twin keeps running and its open window loads the page in the new layout.
        const viewOnly = Object.keys(controllers).filter(key => differs(key) && onlyViewChanged(next[key], ports[key]))
        const changed = Object.keys(controllers).filter(key => differs(key) && !viewOnly.includes(key))
        const running = changed.filter(key => ['running', 'starting'].includes(controllers[key]()?.state.phase))
        for (const key of running) await controllers[key]().stop()
        ports = next
        publish()
        for (const key of viewOnly) controllers[key]()?.setView()
        // Let the old twin's window and its OpenScript clients go before the new one starts (a restart right after the
        // stop left the TEM twin "Starting…" after a microscope change).
        if (running.length) await new Promise(resolve => setTimeout(resolve, 1500))
        for (const key of running) await controllers[key]().start().catch(error => console.error(`${key} twin restart: ${error.message}`))
        // The assistant reads the MCP addresses when it starts.
        if (changed.length) await restartAssistant().catch(error => supervisor.publish({ error: error.message }))
        return { ports, restarted: changed.length > 0 }
      } catch (error) { throw new Error(explain(error.message, language)) }
      finally { mutationBusy = false }
    }
    const controller = controllers[value?.twin]?.()
    if (!controller) throw new Error('This twin is not available')
    if (operation === 'open') return openTwin(controller)
    if (operation === 'start') {
      try { await controller.start() } catch (error) { return { ok: false, error: error.message } }
      await connectTwinTools(value.twin).catch(error => supervisor.publish({ error: error.message }))
      return { ok: true }
    }
    if (operation === 'stop') { await controller.stop(); return { ok: true } }
    if (operation === 'workbench') {
      await controller.start()
      void connectTwinTools(value.twin).catch(error => supervisor.publish({ error: error.message }))
      workbenchWindow(value.twin, `http://127.0.0.1:${controller.state.ports.workbench}/${value.view === 'mcp' ? '#mcp' : ''}`)
      return { ok: true }
    }
    throw new Error('Unknown twin operation')
  })
  ipcMain.handle('edmore:tools', async (event, operation, value) => {
    assertSender(event)
    if (!toolEditor) throw new Error('The tool editor needs the installed app.')
    try {
      if (operation === 'read') return await toolEditor.read(value?.twin)
      if (operation === 'list') return await toolEditor.list(value?.twin)
      if (operation === 'call') return await toolEditor.invoke(value?.twin, value?.tool, value?.args)
      if (!['save', 'reset'].includes(operation)) throw new Error('Unknown tool editor operation')
      if (mutationBusy) throw new Error(t('lifecycleBusy'))
      mutationBusy = true
      try {
        const result = operation === 'save' ? await toolEditor.save(value?.twin, value?.source) : await toolEditor.reset(value?.twin)
        // The assistant's connection to a restarted server and its tool list are renewed with the assistant.
        if (result.restarted) await restartAssistant().catch(error => supervisor.publish({ error: error.message }))
        return result
      } finally { mutationBusy = false }
    } catch (error) { throw new Error(t(error.message)) }
  })
  ipcMain.handle('edmore:read', event => { assertSender(event); return { config: supervisor.config, state: fullState(), bundled, language, defaultPorts } })
  ipcMain.handle('edmore:language', (event, id) => { assertSender(event); return changeLanguage(id) })
  ipcMain.handle('edmore:permissions', async (event, operation, id) => {
    assertSender(event)
    if (operation === 'request') await permissions.request(id)
    else if (operation === 'restart') { app.relaunch(); app.quit() }
    else if (operation !== 'read') throw new Error('Unknown permission operation')
    // Voice control asks by itself when it is first used, so it is shown here but not in remindPermissions.
    return permissions.state(permissions.supported ? [{ name: t('voiceControl'), permissions: permissionIds }, ...await plugins.permissions()] : [])
  })
  ipcMain.handle('edmore:update', async (event, operation, value) => {
    assertSender(event)
    if (operation === 'read') return updater.state
    if (operation === 'check') return updater.check({ manual: true })
    if (operation === 'auto') return updater.setAutoCheck(value)
    if (operation === 'download') { void downloadUpdate().catch(error => console.error(`Update: ${error.message}`)); return updater.state }
    if (operation === 'cancel') { updater.cancel(); return updater.state }
    if (operation === 'install') { await askInstallUpdate(); return updater.state }
    if (operation === 'page') { await openReleasePage(); return updater.state }
    throw new Error('Unknown update operation')
  })
  ipcMain.handle('edmore:copy', (event, text) => { assertSender(event); if (typeof text === 'string' && text.length < 4096) clipboard.writeText(text); return true })
  ipcMain.handle('edmore:action', (event, name) => {
    assertSender(event)
    if (!['start', 'stop', 'restart', 'refresh', 'probeMcp', 'open', 'models', 'background'].includes(name)) throw new Error('Unknown action')
    return action(name)
  })
  ipcMain.handle('edmore:plugins', async (event, operation, value) => {
    assertSender(event)
    if (operation === 'list') return plugins.list()
    // A plugin's own page (package.json "edmore": { "page": ... }), served by the assistant (docs/cookbook/7-plugin-page.md).
    if (operation === 'openPage') {
      const page = (await plugins.list()).rows.find(row => row.id === value?.id)?.page
      if (!page) throw new Error('This plugin has no page')
      if (!['running', 'external'].includes(supervisor.state.phase)) throw new Error(t('notReady'))
      pageWindow(`plugin-${value.id}`, page.title, `${supervisor.endpoint}${page.path}`)
      return { ok: true }
    }
    if (operation === 'previewToggle') return plugins.previewToggle(value?.id, value?.enabled)
    if (operation === 'pick') {
      const picked = await dialog.showOpenDialog(panel, { title: t('pluginChoose'),
        properties: process.platform === 'darwin' ? ['openFile', 'openDirectory'] : ['openDirectory'],
        filters: [{ name: 'Plugin', extensions: ['tgz'] }] })
      return picked.canceled ? '' : picked.filePaths[0]
    }
    if (mutationBusy) throw new Error(t('pluginBusy'))
    mutationBusy = true
    try {
      if (supervisor.busy) throw new Error(t('lifecycleBusy'))
      if (operation === 'toggle') {
        const result = await plugins.toggle(value?.id, value?.enabled, value?.changes)
        await restartAssistant()
        return result
      }
      if (!['install', 'remove'].includes(operation)) throw new Error('Unknown plugin operation')
      if (operation === 'remove') return await withAssistantStopped(() => plugins.remove(value?.id))
      const { name } = await resolvePluginSpec(value?.spec)
      const answer = await dialog.showMessageBox(panel, { type: 'warning', message: t('pluginTrustTitle'), detail: `${name}\n\n${t('pluginTrustBody')}`,
        buttons: [t('install'), t('cancel')], defaultId: 1, cancelId: 1 })
      if (answer.response !== 0) throw new Error('pluginCancelled')
      const installed = await withAssistantStopped(() => plugins.install(value?.spec, value?.config))
      void remindPermissions().catch(error => console.error(`Permissions: ${error.message}`))
      return installed
    } catch (error) { throw new Error(t(error.message)) }
    finally { mutationBusy = false }
  })
  ipcMain.handle('edmore:mcp', async (event, operation, value) => {
    assertSender(event)
    if (operation === 'list') return plugins.mcpList()
    if (operation !== 'save') throw new Error('Unknown MCP operation')
    if (mutationBusy || supervisor.busy) throw new Error(t('lifecycleBusy'))
    mutationBusy = true
    try {
      const result = await plugins.saveMcp(value)
      await restartAssistant()
      return result
    } catch (error) { throw new Error(t(error.message)) }
    finally { mutationBusy = false }
  })
  ipcMain.handle('edmore:skills', async (event, operation, value) => {
    assertSender(event)
    const skills = new SkillManager(supervisor.config)
    if (operation === 'list') return skills.list()
    if (operation === 'tools') return skills.tools()
    if (operation === 'parse-support') return skills.parseSupport(value)
    if (operation === 'import-folder') {
      // A skill folder or a .zip of one, with its scripts and templates (skill-install.mjs).
      const picked = await dialog.showOpenDialog(panel, { title: 'Import a skill folder or .zip',
        properties: process.platform === 'darwin' ? ['openFile', 'openDirectory'] : value === 'zip' ? ['openFile'] : ['openDirectory'],
        filters: [{ name: 'Skill (.zip)', extensions: ['zip'] }] })
      if (picked.canceled || !picked.filePaths[0]) return null
      if (mutationBusy) throw new Error(t('pluginBusy'))
      mutationBusy = true
      try {
        return await skills.importFolder(picked.filePaths[0], async info => {
          const scripts = info.scripts.length ? `\n\nScripts included (the assistant may run them in its sandbox, which can write only in the workspace folder): ${info.scripts.join(', ')}` : ''
          const answer = await dialog.showMessageBox(panel, { type: 'question', message: info.exists ? `Replace the installed skill "${info.name}"?` : `Install the skill "${info.name}"?`,
            detail: `${info.description}\n\n${info.files.length} files, ${Math.ceil(info.bytes / 1024)} KB:\n${info.files.slice(0, 25).map(file => file.path).join('\n')}${info.files.length > 25 ? '\n…' : ''}${scripts}`,
            buttons: [info.exists ? 'Replace' : 'Install', t('cancel')], defaultId: 0, cancelId: 1 })
          return answer.response === 0
        })
      } finally { mutationBusy = false }
    }
    if (operation !== 'save') throw new Error('Unknown skill operation')
    if (mutationBusy) throw new Error(t('pluginBusy'))
    mutationBusy = true
    try { return await skills.save(value) } finally { mutationBusy = false }
  })
  ipcMain.handle('edmore:configure', async (event, value) => {
    assertSender(event)
    if (supervisor.child || supervisor.busy || plugins.busy || mutationBusy) throw new Error(t('stopFirst'))
    mutationBusy = true
    try {
      if (!value || !['root', 'node', 'profile', 'baseUrl'].every(key => typeof value[key] === 'string')) throw new Error(t('required'))
      const url = new URL(value.baseUrl)
      if (url.protocol !== 'http:' || !['127.0.0.1', 'localhost', '[::1]'].includes(url.hostname) || url.username || url.password || url.search || url.hash || url.pathname !== '/') throw new Error(t('loopbackOnly'))
      if (!isClientRoot(value.root)) throw new Error(t('missingRoot'))
      if (value.profile !== 'edmore-client') throw new Error('Only the edmore-client profile is supported')
      const next = Object.fromEntries(['root', 'node', 'profile', 'baseUrl'].map(key => [key, value[key].trim()]))
      next.baseUrl = url.origin
      next.mode = 'local'
      await writeFile(configPath, JSON.stringify(next, null, 2))
      if (workspace && !workspace.isDestroyed()) workspace.close()
      supervisor.removeAllListeners()
      supervisor = new Supervisor(next)
      supervisor.on('state', publish)
      plugins = pluginManager(next)
      await supervisor.refresh()
      publish()
      return next
    } finally { mutationBusy = false }
  })
  // net.fetch uses the computer's proxy settings, unlike Node's own fetch.
  updater = new Updater({ version: app.getVersion(), packaged: app.isPackaged, channel: updateChannel, exe: app.getPath('exe'), dataDir,
    fetch: (url, options) => net.fetch(url, options), feed: testFeed(process.env.EDMORE_UPDATE_FEED) })
  updater.on('state', state => { if (panel && !panel.isDestroyed()) panel.webContents.send('edmore:update-state', state) })
  const lastUpdate = await updater.init()
  // A small raster template icon works in both native tray implementations.
  const pixels = Buffer.alloc(16 * 16 * 4)
  for (let y = 3; y < 13; y++) for (let x = 3; x < 13; x++) {
    if (x < 5 || y < 5 || y > 10 || (y >= 7 && y <= 8 && x < 11)) {
      const offset = (y * 16 + x) * 4
      pixels[offset + 3] = 255
      if (process.platform !== 'darwin') { pixels[offset] = 120; pixels[offset + 1] = 180; pixels[offset + 2] = 40 }
    }
  }
  const icon = nativeImage.createFromBitmap(pixels, { width: 16, height: 16, scaleFactor: 1 })
  icon.setTemplateImage(process.platform === 'darwin')
  tray = new Tray(icon)
  tray.on('double-click', () => showPanel())
  applicationMenu()
  // The panel is the app's home (twins, ports, tool editor, entries); the workspace opens beside it.
  showPanel()
  await action('refresh')
  if (bundled) {
    // Both twins and their MCP servers come up first, so the assistant finds both servers when it starts.
    await Promise.all([twin, semTwin].map(controller => controller.start().catch(error => console.error(`Twin did not start: ${error.message}`))))
    await action('start')
    try { await openWorkspace() }
    catch (error) { showPanel(); supervisor.publish({ error: error.message }) }
    if (twin.state.phase === 'error' || semTwin.state.phase === 'error') showPanel('overview')
    if (lostPlugins.length) { showPanel('plugins'); supervisor.publish({ error: `${t('pluginRestoreFailed')} ${lostPlugins.join(', ')}` }) }
  }
  if (lastUpdate) void dialog.showMessageBox({ type: lastUpdate.ok ? 'info' : 'warning', message: updateText(lastUpdate.ok ? 'updateDone' : 'updateNotDone', { version: lastUpdate.to }), buttons: ['OK'] })
  const autoCheck = () => { if (updater.state.autoCheck) void offerUpdate().catch(error => console.error(`Update: ${error.message}`)) }
  if (!lastUpdate) autoCheck()
  setInterval(autoCheck, 6 * 3600 * 1000).unref()
  void remindPermissions().catch(error => console.error(`Permissions: ${error.message}`))
  let ticks = 0
  timer = setInterval(() => {
    void (async () => {
      await supervisor.refresh()
      if (++ticks % 6 === 0 && ['running', 'external'].includes(supervisor.state.phase)) await supervisor.probeMcp()
    })()
  }, 5000)
  // The Dock icon brings back the window used last (twin, workspace or panel; Meng 2026-12-08); the workspace
  // opens only when no window of the app is left.
  app.on('activate', () => { if (!showLastWindow()) { if (bundled) void openWorkspace().catch(() => showPanel()); else showPanel() } })
}

app.on('window-all-closed', () => { /* The tray owns the desktop lifetime. */ })
app.on('before-quit', event => {
  if (quitting) return
  event.preventDefault()
  if (quittingTask) return
  if (supervisor?.busy || plugins?.busy || mutationBusy) {
    if (launchUpdate) { launchUpdate = undefined; updater.failed(new Error('the app was busy')) }
    showPanel(); supervisor?.publish({ error: t('waitQuit') }); return
  }
  quittingTask = (async () => {
    try {
      await twin?.stop()
      await semTwin?.stop()
      await supervisor?.stop()
      if (launchUpdate) await launchUpdate()
      clearInterval(timer)
      quitting = true
      app.quit()
    } catch (error) {
      if (launchUpdate) updater.failed(error)
      showPanel(); dialog.showErrorBox(t('notStopped'), error.message)
    } finally { quittingTask = undefined; launchUpdate = undefined }
  })()
})
if (!app.requestSingleInstanceLock()) { quitting = true; app.quit() }
else {
  app.on('second-instance', () => { if (!showLastWindow()) showPanel() })
  void app.whenReady().then(main).catch(error => { dialog.showErrorBox(appName, error.message); quitting = true; app.quit() })
}
