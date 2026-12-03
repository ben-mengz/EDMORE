// First-run window: shows runtime installation progress and offers a retry after a failure.
import { BrowserWindow, ipcMain } from 'electron'
import { installRuntime, readRuntimeState } from './runtime-install.mjs'

export function setupView(t, { step, percent, error }) {
  if (error) return { title: t('setupFailedTitle'), body: t(error.code === 'network' ? 'setupNetworkError' : 'setupGenericError'),
    detail: error.detail ?? '', percent: 0, failed: true, retry: t('setupRetry'), quit: t('setupQuit'), details: t('setupDetails') }
  return { title: t('setupTitle'), body: t('setupBody'), status: t(`setupStep_${step}`), percent, failed: false }
}

export async function ensureRuntime({ layout, t, title, preload, page, onCancel }) {
  const current = await readRuntimeState(layout)
  if (current.ready) return current
  const window = new BrowserWindow({ width: 560, height: 420, resizable: false, fullscreenable: false, title, show: false,
    webPreferences: { preload, contextIsolation: true, nodeIntegration: false, sandbox: true } })
  window.webContents.setWindowOpenHandler(() => ({ action: 'deny' }))
  window.webContents.on('will-navigate', event => event.preventDefault())
  const send = view => { if (!window.isDestroyed()) window.webContents.send('setup:state', view) }
  let abort, finished = false, retry = () => {}
  const fromWindow = event => event.sender === window.webContents
  const onRetry = event => { if (fromWindow(event)) retry() }
  const onQuit = event => { if (fromWindow(event)) window.close() }
  ipcMain.on('setup:retry', onRetry)
  ipcMain.on('setup:quit', onQuit)
  window.on('closed', () => { if (!finished) { abort?.abort(); onCancel() } })
  await window.loadURL(page)
  window.show()
  try {
    while (true) {
      abort = new AbortController()
      try {
        const state = await installRuntime(layout, { signal: abort.signal, onProgress: row => send(setupView(t, row)) })
        finished = true
        return state
      } catch (error) {
        if (window.isDestroyed() || error.code === 'cancelled') throw error
        console.error(`Runtime install failed at ${error.step}: ${error.detail ?? error.message}`)
        send(setupView(t, { error }))
        await new Promise(resolve => { retry = resolve })
      }
    }
  } finally {
    ipcMain.off('setup:retry', onRetry)
    ipcMain.off('setup:quit', onQuit)
    if (finished && !window.isDestroyed()) window.close()
  }
}
