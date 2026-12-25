const { contextBridge, ipcRenderer } = require('electron')
const listen = channel => listener => {
  const handler = (_event, value) => listener(value)
  ipcRenderer.on(channel, handler)
  return () => ipcRenderer.removeListener(channel, handler)
}
contextBridge.exposeInMainWorld('edmore', {
  read: () => ipcRenderer.invoke('edmore:read'),
  action: name => ipcRenderer.invoke('edmore:action', name),
  configure: value => ipcRenderer.invoke('edmore:configure', value),
  language: value => ipcRenderer.invoke('edmore:language', value),
  copy: text => ipcRenderer.invoke('edmore:copy', text),
  plugins: (operation, value) => ipcRenderer.invoke('edmore:plugins', operation, value),
  mcp: (operation, value) => ipcRenderer.invoke('edmore:mcp', operation, value),
  skills: (operation, value) => ipcRenderer.invoke('edmore:skills', operation, value),
  twins: (operation, value) => ipcRenderer.invoke('edmore:twins', operation, value),
  tools: (operation, value) => ipcRenderer.invoke('edmore:tools', operation, value),
  update: (operation, value) => ipcRenderer.invoke('edmore:update', operation, value),
  permissions: (operation, id) => ipcRenderer.invoke('edmore:permissions', operation, id),
  onUpdate: listen('edmore:update-state'),
  onLanguage: listen('edmore:language'),
  onTab: listen('edmore:tab'),
  onToolLog: listen('edmore:tool-log'),
  subscribe: listen('edmore:state'),
})
