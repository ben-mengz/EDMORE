// The browser side of the plugin's settings page. Everything goes through the plugin's own small API (routes.js).
const $ = id => document.getElementById(id)
let state

async function api(path, value) {
  const response = await fetch(`api/${path}`, value === undefined ? {}
    : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(value) })
  const answer = await response.json()
  if (!response.ok) throw new Error(answer.error)
  return answer
}

// Runs one button's work, showing "Working…" and then the outcome next to it.
async function working(status, fn, done = 'Done.') {
  status.textContent = 'Working…'
  try { await fn(); status.textContent = done } catch (error) { status.textContent = error.message }
}

function showStatus() {
  const { status, own } = state
  $('phase').textContent = own ? 'You run the devices yourself' : status.phase
  $('phase').dataset.phase = status.phase
  $('error').hidden = !status.error
  $('error').textContent = status.error
  $('output').textContent = status.output || '(nothing yet)'
}

function deviceRow(name = '', address = '') {
  const tr = document.createElement('tr')
  tr.innerHTML = '<td><input class="name" required pattern="[a-z][a-z0-9_]*"></td><td><input class="address" required></td><td><button type="button">Remove</button></td>'
  tr.querySelector('.name').value = name
  tr.querySelector('.address').value = address
  tr.querySelector('button').onclick = () => tr.remove()
  $('devices').append(tr)
}

function showSettings() {
  const { settings } = state, form = $('settings')
  form.elements.mode.value = settings.mode
  form.elements.tangoPort.value = settings.tangoPort
  shownPort = settings.tangoPort
  form.elements.mcpPort.value = settings.mcpPort
  $('mcp-url').textContent = settings.mode === 'tool' ? '' : `The MCP server: http://127.0.0.1:${settings.mcpPort}/mcp (other harnesses can use it too).`
  $('devices').replaceChildren()
  for (const [name, address] of Object.entries(settings.devices)) deviceRow(name, address)
  $('try-device').replaceChildren(...Object.keys(settings.devices).map(name => new Option(name, name)))
}

function showCode() {
  $('code').value = state.code.source
  $('code-path').textContent = `${state.code.edited ? 'Your copy' : 'Original'}: ${state.code.path}`
}

async function load() {
  state = await api('state')
  showStatus(); showSettings(); showCode()
}

$('settings').onsubmit = event => {
  event.preventDefault()
  const form = event.target
  const devices = Object.fromEntries([...$('devices').rows].map(tr => [tr.querySelector('.name').value.trim(), tr.querySelector('.address').value.trim()]))
  const value = { mode: form.elements.mode.value, tangoPort: Number(form.elements.tangoPort.value), mcpPort: Number(form.elements.mcpPort.value), devices }
  void working($('settings-status'), async () => { await api('settings', value); await load() }, 'Saved. The devices restart with it.')
}
// A new Tango port moves the addresses on this computer with it (the server does the same when you save).
let shownPort
$('settings').elements.tangoPort.oninput = event => {
  const from = shownPort ?? state.settings.tangoPort, to = Number(event.target.value)
  if (!Number.isInteger(to) || to < 1024 || to > 65535 || to === from) return
  const local = new RegExp(`^tango://(127\\.0\\.0\\.1|localhost):${from}/`)
  for (const input of $('devices').querySelectorAll('.address')) input.value = input.value.replace(local, (_, host) => `tango://${host}:${to}/`)
  shownPort = to
}
$('add-device').onclick = () => deviceRow('', `tango://127.0.0.1:${$('settings').elements.tangoPort.value}/twin/new/1#dbase=no`)
$('restart').onclick = () => void working($('restart-status'), async () => { await api('restart', {}); await load() }, 'Restarted.')
$('code-save').onclick = () => void working($('code-status'), async () => { await api('code', { source: $('code').value }); await load() }, 'Saved. The devices restarted with your code.')
$('code-reset').onclick = () => {
  if (confirm('Discard your copy and use the plugin’s own twin_devices.py?')) void working($('code-status'), async () => { await api('code/reset', {}); await load() }, 'Back to the original.')
}

// List fills the second menu with the device's commands and attributes (a call without command or attribute).
$('try-list').onclick = () => void working(document.createElement('span'), async () => {
  const { result } = await api('call', { device: $('try-device').value })
  $('try-name').replaceChildren(
    ...Object.entries(result.commands).map(([name, takes]) => Object.assign(new Option(`${name} (command)`, `command:${name}`), { title: takes })),
    ...result.attributes.map(name => new Option(`${name} (attribute)`, `attribute:${name}`)))
})
$('try-run').onclick = () => {
  const out = $('try-result')
  const [kind, name] = $('try-name').value.split(':')
  const text = $('try-value').value.trim()
  const args = { device: $('try-device').value, [kind]: name }
  if (text) args.value = Number.isNaN(Number(text)) ? text : Number(text)
  out.textContent = 'Running…'
  api('call', args).then(({ result }) => {
    out.replaceChildren()
    if (result?.picture) { const img = new Image(); img.src = result.picture; out.append(img); delete result.picture }
    const pre = document.createElement('pre'); pre.textContent = JSON.stringify(result, null, 2); out.append(pre)
  }, error => { out.textContent = error.message })
}

await load()
// The devices start in the background: keep the status fresh.
setInterval(() => void api('state').then(next => { state = { ...state, status: next.status }; showStatus() }).catch(() => {}), 3000)
