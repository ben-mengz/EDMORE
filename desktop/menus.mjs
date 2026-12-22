import { messages } from './locale.mjs'

export function trayTemplate(state, language, commands) {
  const t = messages(language)
  const online = ['running', 'external'].includes(state.phase)
  const changing = ['starting', 'stopping'].includes(state.phase)
  return [
    { label: `${t.assistant} · ${t[state.phase]}`, enabled: false },
    { id: 'harness-toggle', label: t.harnessSwitch, type: 'checkbox', checked: online || state.owned,
      enabled: !changing && state.phase !== 'external', click: () => commands.action(state.owned ? 'stop' : 'start') },
    { label: t.restart, enabled: state.owned && !changing, click: () => commands.action('restart') },
    { type: 'separator' },
    { id: 'panel', label: t.panel, click: commands.panel },
    { label: t.open, enabled: online, click: () => commands.action('open') },
    ...(commands.twin ? [{ label: t.temTwin, click: commands.twin }] : []),
    ...(commands.semTwin ? [{ label: t.semTwin, click: commands.semTwin }] : []),
    { label: t.tools, click: () => commands.tab('tools') },
    { type: 'separator' },
    ...(commands.updates ? [{ id: 'updates', label: t.updateMenu, click: commands.updates }] : []),
    ...(commands.about ? [{ id: 'about', label: t.about, click: commands.about }] : []),
    { id: 'background', label: t.background, click: commands.background },
    { id: 'quit-completely', label: t.fullQuit, click: commands.quit },
  ]
}
