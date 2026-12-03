// MCP servers the assistant uses: the two twins' own servers (built in) and any server the person adds.
// Each row has its own on/off switch; a change restarts the assistant so it applies at once.
export function mcpEditor(target, { list, save, language = () => 'en' }) {
  target.classList.add('mcp-editor')
  let data = { rows: [] }, selected, busy = false
  const t = (en, zh) => language() === 'zh' ? zh : en
  const node = (tag, text, parent = target) => { const el = document.createElement(tag); if (text) el.textContent = text; parent.append(el); return el }
  const heading = node('div'); heading.className = 'section-title'
  const title = node('h2', '', heading)
  const add = node('button', '', heading); add.type = 'button'; add.className = 'primary'
  const intro = node('p'); intro.className = 'hint'
  const status = node('p'); status.setAttribute('role', 'status')
  const table = node('table'); table.className = 'mcp-table'
  const head = node('thead', '', table); const headRow = node('tr', '', head)
  const columns = ['', '', '', ''].map(() => node('th', '', headRow))
  const body = node('tbody', '', table)
  const form = node('form'); form.hidden = true; form.className = 'mcp-form'
  const field = (tag, name, type) => {
    const wrapper = node('label', '', form); const caption = node('span', '', wrapper)
    const el = node(tag, '', wrapper); el.name = name; if (type) el.type = type
    return { el, caption, wrapper }
  }
  const id = field('input', 'id'); id.el.required = true; id.el.pattern = '[A-Za-z0-9_-]{1,32}'; id.el.maxLength = 32; id.el.placeholder = 'my_server'
  const transport = field('select', 'transport')
  for (const value of ['streamable-http', 'stdio']) node('option', '', transport.el).value = value
  const url = field('input', 'url', 'url'); url.el.placeholder = 'http://127.0.0.1:9000/mcp'
  const command = field('input', 'command'); command.el.placeholder = 'uvx'
  const args = field('input', 'args'); args.el.placeholder = '["my-mcp-server"]'
  const secrets = field('textarea', 'secrets'); secrets.el.rows = 2; secrets.el.autocomplete = 'off'; secrets.el.spellcheck = false
  const enabled = field('input', 'enabled', 'checkbox'); enabled.wrapper.className = 'check'
  const actions = node('div', '', form); actions.className = 'actions'
  const submit = node('button', '', actions); submit.type = 'submit'; submit.className = 'primary'
  const remove = node('button', '', actions); remove.type = 'button'
  const cancel = node('button', '', actions); cancel.type = 'button'

  function translate() {
    title.textContent = t('MCP servers', 'MCP 服务器')
    add.textContent = t('+ Connect an MCP server', '+ 接入 MCP 服务器')
    intro.textContent = t('Switch each server on or off for the assistant. The two twin servers are built in; their ports are set under Twins. Changes restart the assistant.',
      '在这里为助手逐个开关 MCP 服务器。两个 twin 的服务器是内置的，端口在“Twins”页设置。修改后助手会自动重启。')
    ;[t('On', '开关'), t('Name', '名称'), t('Type', '类型'), t('Address', '地址')].forEach((label, i) => { columns[i].textContent = label })
    id.caption.textContent = t('Name (tools appear as mcp__<name>__<tool>)', '名称（工具名为 mcp__<名称>__<工具>）')
    transport.caption.textContent = t('Connection', '连接方式')
    transport.el.options[0].textContent = t('HTTP (URL)', 'HTTP（URL）')
    transport.el.options[1].textContent = t('Command on this computer (stdio)', '本机命令（stdio）')
    url.caption.textContent = 'URL'
    command.caption.textContent = t('Command', '命令')
    args.caption.textContent = t('Arguments (JSON array)', '参数（JSON 数组）')
    secrets.caption.textContent = t('Headers or environment (JSON, optional)', '请求头或环境变量（JSON，可选）')
    enabled.caption.textContent = t('On', '启用')
    submit.textContent = t('Save', '保存'); remove.textContent = t('Remove', '删除'); cancel.textContent = t('Cancel', '取消')
    render()
  }

  function render() {
    body.replaceChildren()
    for (const row of data.rows) {
      const tr = node('tr', '', body)
      const toggle = node('input', '', node('td', '', tr)); toggle.type = 'checkbox'; toggle.checked = row.enabled !== false; toggle.disabled = busy
      toggle.setAttribute('aria-label', `${row.id} ${t('on', '开')}`)
      toggle.onchange = () => void run(() => persist(row.source === 'builtin' ? { id: row.id, enabled: toggle.checked } : { ...editable(row), enabled: toggle.checked }))
      const name = node('td', '', tr)
      if (row.source === 'builtin') { node('strong', row.id, name); if (row.title) node('small', ` · ${row.title}`, name) }
      else { const button = node('button', row.id, name); button.type = 'button'; button.className = 'link'; button.disabled = busy; button.onclick = () => edit(row) }
      node('td', row.source === 'builtin' ? t('Built in', '内置') : row.transport === 'stdio' ? t('Command', '命令') : 'HTTP', tr)
      const address = node('td', '', tr)
      node('code', row.transport === 'stdio' ? [row.command, ...(row.args || [])].join(' ') : row.url || '', address)
    }
    if (!body.children.length) node('td', t('No MCP servers', '暂无 MCP 服务器'), node('tr', '', body)).colSpan = 4
  }

  const editable = row => ({ id: row.id, kind: row.kind === 'edmore' ? 'edmore' : 'standard', transport: row.transport || 'streamable-http',
    ...(row.transport === 'stdio' ? { command: row.command, args: row.args || [] } : { url: row.url }) })

  function transportChanged() {
    const stdio = transport.el.value === 'stdio'
    url.wrapper.hidden = stdio; url.el.required = !stdio
    command.wrapper.hidden = !stdio; command.el.required = stdio
    args.wrapper.hidden = !stdio
  }

  function edit(row) {
    selected = row; form.reset(); form.hidden = false
    id.el.value = row.id || ''; id.el.readOnly = Boolean(row.id)
    transport.el.value = row.transport || 'streamable-http'; transport.el.disabled = Boolean(row.id)
    url.el.value = row.url || ''; command.el.value = row.command || ''; args.el.value = JSON.stringify(row.args || [])
    enabled.el.checked = row.enabled ?? true
    secrets.el.placeholder = row.secretConfigured ? t('Saved; leave empty to keep', '已保存；留空则保留') : '{"Authorization": "Bearer ..."}'
    remove.hidden = !row.id || row.source === 'profile'
    transportChanged()
    id.el.focus()
  }

  async function run(action) {
    if (busy) return
    busy = true; add.disabled = true; submit.disabled = true; remove.disabled = true; cancel.disabled = true; status.textContent = ''; render()
    try { await action() } catch (error) { status.textContent = error.message; await list().then(value => { data = value }).catch(() => {}) }
    finally { busy = false; add.disabled = false; submit.disabled = false; remove.disabled = false; cancel.disabled = false; render() }
  }
  async function open() { await run(async () => { data = await list() }) }
  async function persist(value) {
    data = await save(value); form.hidden = true; selected = undefined
    status.textContent = t('Saved. The assistant restarts to apply it.', '已保存，助手正在重启以生效。')
  }
  form.onsubmit = event => { event.preventDefault(); void run(async () => {
    const value = { ...(selected?.id ? editable(selected) : { kind: 'standard' }), id: id.el.value.trim(), transport: transport.el.value, enabled: enabled.el.checked }
    if (value.transport === 'stdio') { value.command = command.el.value; value.args = JSON.parse(args.el.value || '[]'); delete value.url }
    else { value.url = url.el.value; delete value.command; delete value.args }
    if (secrets.el.value.trim()) value.secrets = JSON.parse(secrets.el.value)
    await persist(value)
  }) }
  remove.onclick = () => { if (selected && confirm(t(`Remove ${selected.id}?`, `删除 ${selected.id}？`))) void run(() => persist({ id: selected.id, remove: true })) }
  add.onclick = () => edit({}); cancel.onclick = () => { form.hidden = true }; transport.el.onchange = transportChanged
  translate()
  return { open, translate, add: () => { edit({}); target.scrollIntoView() } }
}
