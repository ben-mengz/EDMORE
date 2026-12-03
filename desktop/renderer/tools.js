// Tool editor: the twins' MCP server code (mcp_server.py) in a Python editor, saved as the person's copy, and a
// Run panel that calls one tool through the MCP server so the twin really carries it out.
const $ = id => document.getElementById(id)
const node = (tag, text, parent) => { const el = document.createElement(tag); if (text !== undefined) el.textContent = text; parent?.append(el); return el }

export function toolEditor({ call, t, say, onLog }) {
  let twin = 'tem', loaded = {}, tools = [], states = {}, busy = false, opened = false
  const editor = window.CodeMirror($('tool-code'), { mode: 'python', lineNumbers: true, indentUnit: 4, matchBrackets: true,
    extraKeys: { Tab: cm => cm.execCommand(cm.somethingSelected() ? 'indentMore' : 'insertSoftTab'), 'Ctrl-S': () => void save(), 'Cmd-S': () => void save() } })
  const status = text => { $('tool-status').textContent = text }
  const dirty = () => loaded[twin] !== undefined && editor.getValue() !== loaded[twin]
  editor.on('change', () => { if (dirty()) status(t('toolsUnsaved')) })
  const logs = { tem: '', sem: '' }
  const showLog = () => { const pre = $('tool-log'); pre.textContent = logs[twin] || ''; pre.scrollTop = pre.scrollHeight }
  onLog?.(({ twin: key, text }) => { logs[key] = (logs[key] + text).slice(-60000); if (key === twin) showLog() })

  function setBusy(value) {
    busy = value
    for (const id of ['tool-save', 'tool-reset', 'tool-reload', 'tool-run', 'tool-list', 'tool-twin']) $(id).disabled = value
  }

  async function load() {
    const result = await call('read', { twin })
    loaded[twin] = result.source
    editor.setValue(result.source)
    editor.clearHistory()
    $('tool-file').textContent = `${result.edited ? t('toolsEdited') : t('toolsOriginal')}: ${result.path}`
    logs[twin] = result.log || logs[twin]
    showLog()
    status(result.mcpError ? say(result.mcpError) : '')
    await listTools()
  }

  async function listTools() {
    tools = []
    const select = $('tool-name'); select.replaceChildren()
    if (states[twin]?.phase !== 'running') { status(t('toolsNotRunning')); describe(); return }
    const result = await call('list', { twin })
    if (!result.ok) { status(say(result.error)); return }
    tools = result.tools
    for (const tool of tools) node('option', tool.name, select).value = tool.name
    describe()
  }

  // An argument skeleton from the tool's schema: every argument with its default, or an empty value of its type.
  function skeleton(schema = {}) {
    const empty = { string: '', number: 0, integer: 0, boolean: false, array: [], object: {} }
    return Object.fromEntries(Object.entries(schema.properties ?? {}).filter(([name]) => (schema.required ?? []).includes(name) || 'default' in schema.properties[name])
      .map(([name, spec]) => [name, 'default' in spec ? spec.default : empty[spec.type ?? spec.anyOf?.[0]?.type] ?? null]))
  }
  function describe() {
    const tool = tools.find(row => row.name === $('tool-name').value)
    $('tool-description').textContent = tool?.description ?? ''
    $('tool-args').value = JSON.stringify(tool ? skeleton(tool.inputSchema) : {}, null, 2)
  }
  $('tool-name').addEventListener('change', describe)

  async function guarded(fn) {
    if (busy) return
    setBusy(true)
    try { await fn() } catch (error) { status(say(error)) } finally { setBusy(false) }
  }

  async function save() {
    await guarded(async () => {
      status(t('working'))
      const result = await call('save', { twin, source: editor.getValue() })
      if (result.saved) loaded[twin] = editor.getValue()
      status(result.ok === false ? say(result.error) : result.restarted ? t('toolsSaved') : t('toolsSavedStopped'))
      if (result.saved) { const read = await call('read', { twin }); $('tool-file').textContent = `${read.edited ? t('toolsEdited') : t('toolsOriginal')}: ${read.path}` }
      if (result.ok !== false) await listTools()
    })
  }

  $('tool-save').addEventListener('click', () => void save())
  $('tool-reset').addEventListener('click', () => {
    if (!window.confirm(t('toolsResetConfirm'))) return
    void guarded(async () => { const result = await call('reset', { twin }); await load(); status(result.ok === false ? say(result.error) : t('toolsResetDone')) })
  })
  $('tool-reload').addEventListener('click', () => void guarded(load))
  $('tool-list').addEventListener('click', () => void guarded(listTools))
  $('tool-twin').addEventListener('change', event => { twin = event.target.value; void guarded(load) })
  $('tool-run').addEventListener('click', () => void guarded(async () => {
    let args
    try { args = JSON.parse($('tool-args').value || '{}') } catch (error) { status(`${t('toolsArgs')}: ${error.message}`); return }
    const out = $('tool-result'); out.replaceChildren(node('p', t('toolsRunning')))
    const result = await call('call', { twin, tool: $('tool-name').value, args })
    out.replaceChildren()
    const head = node('p', undefined, out); head.className = result.ok ? 'ok' : 'failed'
    head.textContent = result.ok ? `✓ ${$('tool-name').value} · ${result.seconds ?? ''} s` : `✗ ${t('toolsFailed')}`
    for (const item of result.content ?? []) {
      if (item.type === 'image') { const image = node('img', undefined, out); image.src = `data:${item.mimeType};base64,${item.data}`; image.alt = $('tool-name').value }
      else { let text = item.text ?? ''; try { text = JSON.stringify(JSON.parse(text), null, 2) } catch { /* plain text */ } node('pre', text, out) }
    }
    if (!result.content?.length && result.error) node('pre', result.error, out)
    if (result.traceback) node('pre', result.traceback, out).className = 'traceback'
  }))

  return {
    async open() {
      setTimeout(() => editor.refresh(), 0)
      if (!opened || loaded[twin] === undefined) { opened = true; await guarded(load) }
    },
    select(key) { if (key === twin) return; twin = key; $('tool-twin').value = key; loaded[key] = undefined },
    // Re-list the tools when the twin comes up (or its MCP server restarts); the editor's text is left alone.
    state(next) {
      const was = states[twin]?.phase
      states = { tem: next.tem ?? { phase: 'stopped' }, sem: next.sem ?? { phase: 'stopped' } }
      if (opened && !busy && was !== states[twin].phase && states[twin].phase === 'running') void guarded(listTools)
    },
  }
}
