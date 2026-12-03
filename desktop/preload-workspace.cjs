const { contextBridge, ipcRenderer } = require('electron')
contextBridge.exposeInMainWorld('edmoreDesktop', { openTwin: () => ipcRenderer.invoke('edmore:twin-open') })
