const { contextBridge, ipcRenderer } = require('electron')
contextBridge.exposeInMainWorld('setup', {
  onState: listener => ipcRenderer.on('setup:state', (_event, view) => listener(view)),
  retry: () => ipcRenderer.send('setup:retry'),
  quit: () => ipcRenderer.send('setup:quit'),
})
