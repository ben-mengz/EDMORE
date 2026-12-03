// The workspace's MCP server list for one conversation: switch a server off and the assistant stops using its tools here.
export function mount(root, { api, currentSession }) {
  const css = document.createElement('link')
  css.rel = 'stylesheet'; css.href = '/api/edmore/extensions/mcp/panel.css'
  root.id = 'conversationMcp'
  root.setAttribute('aria-label', 'MCP servers for this conversation')
  root.innerHTML = '<div class="panel-header"><h2>MCP servers</h2><button type="button" title="Refresh" aria-label="Refresh MCP servers">&#8635;</button></div><div data-servers class="mcp-options"></div><p data-status role="status"></p>'
  root.prepend(css)
  const list = root.querySelector('[data-servers]')
  const status = root.querySelector('[data-status]')
  let generation = 0, retry
  // The twins' MCP servers can finish starting after the page has loaded; look again until they appear.
  const later = version => { clearTimeout(retry); retry = setTimeout(() => { if (version === generation) refresh() }, 3000) }
  async function refresh() {
    const version = ++generation, session = currentSession()
    if (!session) { root.hidden = true; later(version); return }
    try {
      const data = await api(`/api/edmore/extensions/mcp/state?session_id=${encodeURIComponent(session)}`)
      if (version !== generation || session !== currentSession()) return
      root.hidden = !data.enabled
      if (!data.enabled) later(version)
      list.replaceChildren()
      status.textContent = ''
      for (const item of data.servers) {
        const label = document.createElement('label')
        const input = document.createElement('input')
        input.type = 'checkbox'; input.value = item.server; input.checked = item.on
        const name = document.createElement('span'); name.textContent = item.label
        const count = document.createElement('span'); count.className = 'mcp-count'; count.textContent = `${item.tools} tools`
        label.title = item.server
        label.append(input, name, count)
        list.append(label)
        input.onchange = async () => {
          const on = [...list.querySelectorAll('input:checked')].map(box => box.value)
          for (const box of list.querySelectorAll('input')) box.disabled = true
          status.textContent = 'Saving...'
          try { await api('/api/edmore/extensions/mcp/state', { method: 'POST', body: JSON.stringify({ session_id: session, on }) }); await refresh() }
          catch (error) { status.textContent = error.message; for (const box of list.querySelectorAll('input')) box.disabled = false }
        }
      }
    } catch {
      if (version === generation) { status.textContent = 'Cannot load MCP servers. Retrying…'; later(version) }
    }
  }
  root.querySelector('button').onclick = () => refresh()
  const onFocus = () => refresh()
  window.addEventListener('focus', onFocus)
  return { refresh, dispose() { clearTimeout(retry); window.removeEventListener('focus', onFocus) } }
}
