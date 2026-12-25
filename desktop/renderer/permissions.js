/** Settings, Permissions (macOS): the state of each permission, a button to allow it, and the plugins that need it. */
export function permissionsView(target, { call, t, onError }) {
  let state
  const node = (tag, text, parent) => { const el = document.createElement(tag); if (text) el.textContent = text; parent.append(el); return el }
  const button = (text, parent, run) => { const el = node('button', text, parent); el.type = 'button'; el.onclick = () => run().then(show, onError); return el }
  function show(next) {
    if (next) state = next
    target.hidden = !state?.supported
    if (target.hidden) return
    target.replaceChildren()
    node('h1', t('permissions'), target)
    node('p', t('permissionsBody'), target)
    for (const row of state.rows) {
      const line = node('div', '', target); line.className = 'permission'; line.dataset.permission = row.id
      const text = node('p', '', line)
      node('strong', t(`permission_${row.id}`), text)
      node('span', ` ${t(row.granted ? 'permissionOn' : 'permissionOff')}`, text)
      if (row.plugins.length) node('span', ` ${t('permissionPlugins')} ${row.plugins.join(', ')}`, text)
      if (!row.granted) button(t('permissionAllow'), line, () => call('request', row.id))
    }
    if (state.rows.some(row => row.id === 'screen' && !row.granted)) {
      const line = node('div', '', target); line.className = 'permission'
      node('p', t('permissionRestart'), line)
      button(t('permissionRestartNow'), line, () => call('restart'))
    }
  }
  const load = () => call('read').then(show, onError)
  // The user switches a permission on in System Settings and comes back to this window.
  window.addEventListener('focus', load)
  void load()
  return { translate: () => show(), load }
}
