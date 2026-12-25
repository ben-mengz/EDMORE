import { messages, explain } from '../locale.mjs'
import { contributorsOf } from '../contributors.mjs'
import { skillsView } from './skills.js'
import { permissionsView } from './permissions.js'
import { mcpEditor } from './mcp.js'
const $ = id => document.getElementById(id)
let busy = false, current, language = 'en', inventory, pluginBusy = false, pluginNotice = '', ports, defaults, python = ''
const t = key => messages(language)[key] ?? key
const say = error => explain(error?.message ?? error, language)
const mcpSettings = mcpEditor($('mcp-settings'), { list: () => window.edmore.mcp('list'), save: value => window.edmore.mcp('save', value), language: () => language })
function showError(error) { $('error').hidden = false; $('error').textContent = say(error) }
const node = (tag, text, parent) => { const el = document.createElement(tag); if (text !== undefined) el.textContent = text; parent?.append(el); return el }

function translate(id) {
  language = id
  document.documentElement.lang = id === 'zh' ? 'zh-CN' : 'en'
  document.querySelectorAll('[data-i18n]').forEach(el => { el.textContent = t(el.dataset.i18n) })
  if (current) render(current)
  renderPlugins()
  renderPorts()
  renderUpdate()
  permissions.translate()
  skillsView.translate(id)
  mcpSettings.translate()
}

// The rows of a twin card: every port with what it is for, and a copy button for its address.
const portRows = key => [
  ['api', t(`portApi_${key}`), port => `127.0.0.1:${port}`, t(`portApiHint_${key}`)],
  ['page', t('portPage'), port => `http://127.0.0.1:${port}/`, t('portPageHint')],
  ['workbench', t('portWorkbench'), port => `http://127.0.0.1:${port}/`, t('portWorkbenchHint')],
  ['mcp', t('portMcp'), port => `http://127.0.0.1:${port}/mcp`, t('portMcpHint')],
]

function copyButton(text) {
  const button = node('button', t('copy')); button.type = 'button'; button.className = 'copy'
  button.onclick = async () => { await window.edmore.copy(text); button.textContent = t('copied'); setTimeout(() => { button.textContent = t('copy') }, 1500) }
  return button
}

function renderTwinCard(key, state = { phase: 'stopped' }, builtin) {
  const card = document.querySelector(`.twin-card[data-twin="${key}"]`)
  const phase = state.phase ?? 'stopped'
  card.querySelector('.twin-dot').dataset.phase = phase
  const mcpOff = builtin && builtin.enabled === false
  card.querySelector('.twin-status').textContent = [t(`twinStatus_${phase}`), state.mcpError ? t('mcpProblem') : ''].filter(Boolean).join(' · ')
  const body = card.querySelector('.endpoints tbody'); body.replaceChildren()
  const values = state.ports ?? ports?.[key] ?? {}
  for (const [field, label, address, hint] of portRows(key)) {
    const tr = node('tr', undefined, body)
    const name = node('td', undefined, tr); node('strong', label, name); node('small', hint, name)
    const value = node('td', undefined, tr); node('code', values[field] ? address(values[field]) : '—', value)
    if (field === 'mcp' && mcpOff) node('small', t('mcpOff'), value)
    const actions = node('td', undefined, tr); if (values[field]) actions.append(copyButton(address(values[field])))
  }
  const instrument = key === 'tem' ? (ports?.tem?.instrument ?? 'titan_3217') : undefined
  const which = instrument ? ` (${t(`instrument_${instrument}`).replace(/\s*[（(].*$/, '')})` : ''
  card.querySelector('.twin-contributors').textContent = `${t('twinContributors')}${which}: ${contributorsOf(key, instrument).join(', ')}`
  renderTwinView(card, key)
  const error = card.querySelector('.twin-error')
  error.hidden = !(state.error || state.mcpError); error.textContent = say(state.error || state.mcpError || '')
  card.querySelector('[data-twin-op=open]').disabled = phase === 'starting'
  card.querySelector('[data-twin-op=workbench]').disabled = phase === 'starting'
  const toggle = card.querySelector('[data-twin-op=toggle]')
  toggle.textContent = t(['running', 'starting'].includes(phase) ? 'stopTwin' : 'startTwin'); toggle.disabled = phase === 'starting'
  toggle.dataset.next = ['running', 'starting'].includes(phase) ? 'stop' : 'start'
}

// The twin window's UI layout and floating panels, chosen on its card before it opens (the window has no layout menu).
// A change is saved at once; an open window loads its page again in it.
const viewStatus = {}   // the last layout change's answer per twin, kept when the card is drawn again
function renderTwinView(card, key) {
  const box = card.querySelector('.twin-view')
  if (!ports?.[key] || box.contains(document.activeElement)) return
  box.replaceChildren()
  // TEM: which microscope, chosen only here (Meng 2026-12-06, not under Twins & ports); a change restarts the TEM twin
  let instrument
  if (key === 'tem') {
    const label = node('label', undefined, box); label.className = 'twin-layout'
    node('span', t('temInstrument'), label)
    instrument = node('select', undefined, label); instrument.name = 'tem-instrument'
    for (const id of temInstruments) { const option = node('option', t(`instrument_${id}`), instrument); option.value = id }
    instrument.value = ports.tem.instrument ?? temInstruments[0]
    // Short names in the select (a long one is cut off on the card); what each one is goes in a note below it.
    const note = node('small', t(`instrumentNote_${instrument.value}`), box); note.className = 'twin-instrument-note'
    instrument.title = `${t(`instrument_${instrument.value}`)}: ${note.textContent}`
    instrument.addEventListener('change', () => { note.textContent = t(`instrumentNote_${instrument.value}`) })
  }
  const layout = node('label', undefined, box); layout.className = 'twin-layout'
  node('span', t('twinLayout'), layout)
  const select = node('select', undefined, layout)
  for (const id of twinLayouts[key]) { const option = node('option', t(`layout_${key}_${id}`), select); option.value = id }
  select.value = ports[key].layout ?? 'twin'
  const float = node('label', undefined, box); float.className = 'check'
  const tick = node('input', undefined, float); tick.type = 'checkbox'; tick.checked = ports[key].float === true
  node('span', t('twinFloatShort'), float)
  node('small', t(`twinLayoutHint_${key}`), box)
  const status = node('small', viewStatus[key] ?? '', box); status.setAttribute('role', 'status')
  const show = text => { viewStatus[key] = text; const now = card.querySelector('.twin-view [role=status]'); if (now) now.textContent = text }
  const controls = [select, tick, instrument].filter(Boolean)
  const save = async () => {
    controls.forEach(c => { c.disabled = true }); show(t('working'))
    try {
      const value = JSON.parse(JSON.stringify(ports)); value[key].layout = select.value; value[key].float = tick.checked
      if (instrument) value.tem.instrument = instrument.value
      const saved = await window.edmore.twins('savePorts', value)
      ports = saved.ports
      show(t(saved.restarted === false ? 'layoutSaved' : 'instrumentSaved'))
    } catch (error) { show(say(error)) }
    finally { controls.forEach(c => { c.disabled = false }) }
  }
  for (const c of controls) c.onchange = save
}

// Updates: the state comes from updater.mjs; the banner shows on every tab while a new version waits.
let update
function renderUpdate(state) {
  if (state) update = state
  if (!update) return
  const fill = key => t(key).replace('{version}', update.latest)
  const text = { idle: update.checkedAt ? '' : t('updateNever'), checking: t('updateChecking'), current: t('updateCurrent'), available: fill('updateAvailable'),
    downloading: `${fill('updateDownloading')} ${update.percent} %`, ready: fill('updateReady'), preparing: fill('updatePreparing'), installing: fill('updateInstalling') }[update.phase]
  $('update-version').textContent = update.version
  $('update-status').textContent = update.supported ? text : t(update.reason)
  $('update-error').hidden = !update.error; $('update-error').textContent = update.error ? t(update.error) : ''
  $('update-progress').hidden = update.phase !== 'downloading'; $('update-progress').value = update.percent
  const show = (id, visible) => { $(id).hidden = !(visible && update.supported) }
  show('update-check', ['idle', 'checking', 'current', 'available'].includes(update.phase)); $('update-check').disabled = update.phase === 'checking'
  show('update-download', update.phase === 'available' && update.size > 0)
  show('update-cancel', update.phase === 'downloading')
  show('update-install', update.phase === 'ready')
  $('update-page').textContent = t(update.latest && update.size > 0 && !update.error ? 'updateNotes' : 'updatePage')
  $('update-auto').checked = update.autoCheck; $('update-auto').closest('label').hidden = !update.supported
  $('update-banner').hidden = !(update.supported && ['available', 'downloading', 'ready', 'preparing', 'installing'].includes(update.phase))
  $('update-banner').firstElementChild.textContent = update.error ? `${text} ${t(update.error)}` : text
}
document.querySelectorAll('[data-update]').forEach(button => button.addEventListener('click', () => window.edmore.update(button.dataset.update).then(renderUpdate, showError)))
const permissions = permissionsView($('permissions'), { call: window.edmore.permissions, t, onError: showError })
$('update-auto').addEventListener('change', event => window.edmore.update('auto', event.target.checked).then(renderUpdate, showError))
window.edmore.onUpdate(renderUpdate)

function render(state) {
  current = state
  if (state.ports) ports = state.ports
  if (state.python) python = state.python
  $('phase').textContent = t(state.phase)
  const online = ['running', 'external'].includes(state.phase)
  $('dot').dataset.online = String(online)
  $('pid').textContent = state.pid ? `PID ${state.pid}` : ''
  $('assistant-url').textContent = $('settings').elements.baseUrl.value || ''
  $('external').hidden = state.phase !== 'external'
  $('error').hidden = !state.error
  $('error').textContent = say(state.errorKey ?? state.error)
  $('logs').textContent = state.logs || t('noLogs')
  const changing = busy || ['starting', 'stopping'].includes(state.phase)
  $('start').disabled = changing || state.owned || online
  $('stop').disabled = changing || !state.owned
  $('restart').disabled = changing || !state.owned
  $('open').disabled = changing || !online
  $('models-open').disabled = changing || !online
  $('probe').disabled = changing || !online
  $('empty').hidden = state.mcp.length > 0
  $('mcp').replaceChildren(...state.mcp.map(row => {
    const tr = node('tr')
    for (const value of [row.name, t(row.status), row.tools ?? '—']) node('td', value, tr)
    tr.children[1].className = row.status
    tr.children[1].title = row.error || ''
    return tr
  }))
  const builtin = Object.fromEntries((state.builtinMcp ?? []).map(row => [row.id, row]))
  renderTwinCard('tem', state.twin, builtin.tem_twin)
  renderTwinCard('sem', state.semTwin, builtin.sem_twin)
  $('updated').textContent = new Date().toLocaleTimeString(language === 'zh' ? 'zh-CN' : 'en-GB')
}

// Twins & ports: one field per port, and how to connect other harnesses.
const portFields = { tem: ['api', 'page', 'workbench', 'mcp'], sem: ['api', 'page', 'workbench', 'mcp'] }
const temInstruments = ['titan_3217', 'talos_f200x']
// The twin pages' UI layouts (ports.mjs twinLayouts): chosen here, the twin windows have no layout menu.
const twinLayouts = { tem: ['twin', 'jeol', 'hitachi', 'zeiss', 'tfs', 'nion', 'random'], sem: ['twin', 'jeol', 'hitachi', 'zeiss', 'tescan', 'tfs', 'random'] }
function renderPorts() {
  if (!ports) return
  const form = $('ports'); form.replaceChildren()
  for (const key of ['tem', 'sem']) {
    const box = node('fieldset', undefined, form); node('legend', t(key === 'tem' ? 'temTwin' : 'semTwin'), box)
    const labels = Object.fromEntries(portRows(key).map(([field, label, , hint]) => [field, [label, hint]]))
    for (const field of portFields[key]) {
      const label = node('label', undefined, box)
      node('span', labels[field][0], label)
      const input = node('input', undefined, label); input.type = 'number'; input.min = 1024; input.max = 65535; input.required = true
      input.name = `${key}.${field}`; input.value = ports[key][field]
      node('small', `${labels[field][1]} · ${t('portsDefaults')}: ${defaults?.[key]?.[field] ?? ''}`, label)
    }
  }
  const actions = node('div', undefined, form); actions.className = 'actions'
  const submit = node('button', t('portsSave'), actions); submit.type = 'submit'; submit.className = 'primary'
  const reset = node('button', t('portsDefaults'), actions); reset.type = 'button'
  reset.onclick = () => {
    for (const key of ['tem', 'sem']) for (const field of portFields[key]) form.elements[`${key}.${field}`].value = defaults[key][field]
  }
  const status = node('span', '', actions); status.id = 'ports-status'; status.setAttribute('role', 'status')
  const tem = `http://127.0.0.1:${ports.tem.mcp}/mcp`, sem = `http://127.0.0.1:${ports.sem.mcp}/mcp`
  const snippets = [
    ['Claude Code', `claude mcp add --transport http tem_twin ${tem}\nclaude mcp add --transport http sem_twin ${sem}`],
    ['Cursor and other clients with an mcpServers JSON config', JSON.stringify({ mcpServers: { tem_twin: { url: tem }, sem_twin: { url: sem } } }, null, 2)],
    ['Python (fastmcp)', `from fastmcp import Client\nasync with Client("${tem}") as client:\n    print(await client.call_tool("microscope_status", {}))`],
    ['Python (OpenScript, TEM direct API)', `from openscript import TemMicroscopeClient\nm = TemMicroscopeClient(); m.connect("127.0.0.1", ${ports.tem.api})`],
    ['Python (SmartSEM EM API, SEM direct API)', `from sem_twin.client import EmApiCtrl\nsem = EmApiCtrl("127.0.0.1", ${ports.sem.api}); sem.InitialiseRemoting()`],
    // PowerShell runs a quoted path only after the call operator &; a Windows path has backslashes.
    ...(python ? [[t('scriptPython'), `${python.includes('\\') ? '& ' : ''}"${python}" my_script.py`]] : []),
  ]
  $('connect-snippets').replaceChildren(...snippets.map(([title, text]) => {
    const box = node('div'); box.className = 'snippet'
    const head = node('div', undefined, box); head.className = 'section-title'; node('strong', title, head); head.append(copyButton(text))
    node('pre', text, box)
    return box
  }))
}
$('ports').addEventListener('submit', async event => {
  event.preventDefault()
  const form = event.target, value = {}
  for (const key of ['tem', 'sem']) { value[key] = {}; for (const field of portFields[key]) value[key][field] = Number(form.elements[`${key}.${field}`].value) }
  value.tem.instrument = ports.tem.instrument      // the microscope, layout and floating panels are chosen on the Overview cards
  for (const key of ['tem', 'sem']) { value[key].layout = ports[key].layout; value[key].float = ports[key].float }
  $('ports-status').textContent = t('working')
  try { const saved = await window.edmore.twins('savePorts', value); ports = saved.ports; renderPorts(); $('ports-status').textContent = t(saved.restarted === false ? 'layoutSaved' : 'portsSaved') }
  catch (error) { $('ports-status').textContent = say(error) }
})

function renderPlugins() {
  $('plugins-message').textContent = pluginNotice ? say(pluginNotice) : ''
  if (!inventory) return
  $('plugin-rows').replaceChildren(...inventory.rows.map(row => {
    const tr = node('tr')
    const local = row.name?.startsWith('file:')
    const name = node('td', row.displayName || (local ? row.id : row.name || row.id), tr); name.title = row.name
    node('small', local ? t('localPlugin') : row.id || '', name)
    const enabled = node('td', undefined, tr)
    const toggle = node('input', undefined, enabled); toggle.type = 'checkbox'; toggle.checked = !row.disabled
    toggle.indeterminate = row.conditional && !row.overridden
    toggle.disabled = pluginBusy || !row.id || Boolean(row.parent) || row.kind === 'package' || row.required === true
    toggle.setAttribute('aria-label', `${t('enabled')}: ${row.displayName || row.name || row.id}`)
    toggle.addEventListener('change', () => pluginAction('toggle', { id: row.id, enabled: toggle.checked }, 'pluginPending'))
    node('td', t(row.source), tr)
    const actions = node('td', undefined, tr)
    if (row.overridden) {
      const reset = node('button', '↶', actions); reset.title = t('reset'); reset.ariaLabel = t('reset'); reset.disabled = pluginBusy
      reset.addEventListener('click', () => pluginAction('toggle', { id: row.id, enabled: null }, 'pluginPending'))
    }
    if (row.page && !row.disabled) {          // the plugin's own page, in a window of its own
      const open = node('button', `${t('openPage')}: ${row.page.title}`, actions); open.disabled = pluginBusy
      open.addEventListener('click', () => window.edmore.plugins('openPage', { id: row.id }).catch(error => { pluginNotice = say(error); renderPlugins() }))
    }
    if (row.removable) {
      const remove = node('button', t('remove'), actions); remove.disabled = pluginBusy
      remove.addEventListener('click', () => pluginAction('remove', { id: row.id }, 'removed'))
    }
    return tr
  }))
}

async function pluginAction(operation, value, notice = '') {
  if (pluginBusy) return
  pluginBusy = true; pluginNotice = 'working'; renderPlugins()
  try {
    if (operation === 'toggle') {
      const preview = await window.edmore.plugins('previewToggle', value)
      if (preview.changes.some(change => change.id !== value.id)) {
        const heading = language === 'zh' ? '以下插件将一起调整，是否继续？' : 'Apply these related plugin changes?'
        const details = preview.changes.map(change => `${change.disabled ? '-' : '+'} ${change.id}`).join('\n')
        if (!window.confirm(`${heading}\n\n${details}`)) return
      }
      value = { ...value, changes: preview.changes }
    }
    inventory = await window.edmore.plugins(operation, value); pluginNotice = inventory.notice || notice || (inventory.rows.length ? '' : 'noPlugins')
  }
  catch (error) { pluginNotice = say(error) }
  finally { pluginBusy = false; renderPlugins() }
}

const tabs = ['overview', 'twins', 'tools', 'mcp', 'plugins', 'skills', 'models', 'settings']
function selectTab(name) {
  if (name === 'twin') name = 'twins'
  if (!tabs.includes(name)) return
  document.querySelectorAll('[data-tab]').forEach(button => { button.setAttribute('aria-selected', String(button.dataset.tab === name)) })
  document.querySelectorAll('main > [role=tabpanel]').forEach(view => { view.hidden = view.id !== `view-${name}` })
  if (name === 'plugins') void pluginAction('list')
  if (name === 'skills') void skillsView.open()
  if (name === 'mcp') void mcpSettings.open()
  if (name === 'twins') renderPorts()
}
document.querySelectorAll('[data-tab]').forEach(button => button.addEventListener('click', () => selectTab(button.dataset.tab)))
document.querySelectorAll('[data-go]').forEach(button => button.addEventListener('click', () => selectTab(button.dataset.go)))
document.querySelectorAll('[data-action]').forEach(button => button.addEventListener('click', async () => {
  busy = true; render(current)
  let failure
  try { const result = await window.edmore.action(button.dataset.action); if (!result.ok) failure = result.error }
  catch (error) { failure = error.message }
  finally { busy = false; render(current); if (failure) showError(failure) }
}))
document.querySelectorAll('.twin-card').forEach(card => card.addEventListener('click', async event => {
  const button = event.target.closest('[data-twin-op]')
  if (!button) return
  const twin = card.dataset.twin
  let operation = button.dataset.twinOp
  const view = operation === 'edit' ? 'mcp' : undefined     // Edit MCP tools: the Workbench's MCP tools tab
  if (operation === 'edit') operation = 'workbench'
  if (operation === 'toggle') operation = button.dataset.next
  button.disabled = true
  try { const result = await window.edmore.twins(operation, { twin, view }); if (result && result.ok === false) showError(result.error) }
  catch (error) { showError(error) }
  finally { button.disabled = false }
}))
document.querySelector('[data-workbench-mcp]')?.addEventListener('click', async event => {
  try { const result = await window.edmore.twins('workbench', { twin: event.currentTarget.dataset.workbenchMcp, view: 'mcp' }); if (result && result.ok === false) showError(result.error) }
  catch (error) { showError(error) }
})
$('plugins-refresh').addEventListener('click', () => pluginAction('list'))
$('plugin-pick').addEventListener('click', async () => {
  const path = await window.edmore.plugins('pick')
  if (path) $('plugin-install').elements.spec.value = path
})
$('plugin-install').addEventListener('submit', event => {
  event.preventDefault()
  try {
    const config = JSON.parse(event.target.elements.config.value)
    if (!config || typeof config !== 'object' || Array.isArray(config)) throw new Error(t('invalidConfig'))
    void pluginAction('install', { spec: event.target.elements.spec.value.trim(), config }, 'installed')
  } catch { pluginNotice = 'invalidConfig'; renderPlugins() }
})
$('settings').addEventListener('submit', async event => {
  event.preventDefault()
  try {
    const config = await window.edmore.configure(Object.fromEntries(new FormData(event.target)))
    $('endpoint').textContent = config.baseUrl; $('saved').textContent = t('saved'); inventory = undefined
  } catch (error) { $('saved').textContent = say(error) }
})
window.edmore.subscribe(render)
window.edmore.onLanguage(translate)
window.edmore.onTab(selectTab)
const initial = await window.edmore.read()
if (initial.bundled) { document.body.classList.add('bundled'); skillsView.skillsOnly() }
for (const [key, value] of Object.entries(initial.config)) if ($('settings').elements[key]) $('settings').elements[key].value = value
$('endpoint').textContent = initial.config.baseUrl
ports = initial.state.ports
python = initial.state.python ?? ''
defaults = initial.defaultPorts
translate('en')
render(initial.state)
renderUpdate(await window.edmore.update('read'))
