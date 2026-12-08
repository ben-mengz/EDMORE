// The ports of the two twins. Every one is on 127.0.0.1 and can be changed in the panel (Twins > Ports).
//   tem.api       AutoScript server of the TEM twin: TemMicroscopeClient().connect('localhost', 7524)
//   tem.page      Twin page of the TEM twin: http://127.0.0.1:8770/ (the Workbench also serves it at /twin)
//   tem.workbench Python Workbench of the TEM twin: http://127.0.0.1:8780/
//   tem.mcp       MCP server of the TEM twin: http://127.0.0.1:8000/mcp
//   sem.api       EM API of the SEM twin (SmartSEM Remote API protocol): sem_twin.client.EmApiCtrl('127.0.0.1', 8300)
//   sem.page      Twin page of the SEM twin: http://127.0.0.1:8310/
//   sem.workbench Python Workbench of the SEM twin: http://127.0.0.1:8320/
//   sem.mcp       MCP server of the SEM twin: http://127.0.0.1:8001/mcp
//   tem.instrument which microscope the TEM twin stands for: an instrument profile in vendor/talos-twin/instruments
//   <twin>.layout  the UI layout of the twin's window (uikit.js ?skin=), and <twin>.float its floating panels (&float=1).
//                  Chosen here, before the window opens: the window itself has no layout menu.
// The defaults are the twins' own (vendor/talos-twin and vendor/sem-twin twin_settings.yaml).
import { readFile, writeFile } from 'node:fs/promises'
import { createServer } from 'node:net'
import { join } from 'node:path'

export const defaultPorts = Object.freeze({
  tem: { api: 7524, page: 8770, workbench: 8780, mcp: 8000, instrument: 'titan_3217', layout: 'twin', float: false },
  sem: { api: 8300, page: 8310, workbench: 8320, mcp: 8001, layout: 'twin', float: false } })
// The microscopes the TEM twin can stand for (Titan: the Talos calibration, AutoScript behaviour, STEM and EDS).
// STEM and EDS are offered on both and are not calibrated (2026-12-06, Meng).
export const temInstruments = ['titan_3217', 'talos_f200x']
// The layouts of the twin pages (vendor/*/web/uikit.js SKINS).
export const twinLayouts = { tem: ['twin', 'jeol', 'hitachi', 'zeiss', 'tfs', 'nion', 'random'], sem: ['twin', 'jeol', 'hitachi', 'zeiss', 'tescan', 'tfs', 'random'] }
export const viewFields = ['layout', 'float']
export const portFields = { tem: ['api', 'page', 'workbench', 'mcp'], sem: ['api', 'page', 'workbench', 'mcp'] }

// The query of a twin page in the app's window: its layout, and no layout menu (the layout is chosen in Twins & ports).
export const viewQuery = ({ layout = 'twin', float = false } = {}) => `skin=${encodeURIComponent(layout)}${float ? '&float=1' : ''}&layoutmenu=0`
// True when two port settings of a twin differ only in layout and floating panels.
export const onlyViewChanged = (a, b) => {
  const strip = value => JSON.stringify(Object.fromEntries(Object.entries(value ?? {}).filter(([key]) => !viewFields.includes(key))))
  return strip(a) === strip(b)
}

export const mcpUrl = port => `http://127.0.0.1:${port}/mcp`

export function validatePorts(input) {
  const value = {}, seen = new Map()
  for (const [twin, fields] of Object.entries(portFields)) {
    value[twin] = {}
    for (const field of fields) {
      const port = Number(input?.[twin]?.[field] ?? defaultPorts[twin][field])
      if (!Number.isInteger(port) || port < 1024 || port > 65535) throw new Error(`portInvalid:${twin}.${field}`)
      if (seen.has(port)) throw new Error(`portDuplicate:${port}`)
      seen.set(port, `${twin}.${field}`)
      value[twin][field] = port
    }
  }
  const instrument = input?.tem?.instrument ?? defaultPorts.tem.instrument
  if (!temInstruments.includes(instrument)) throw new Error(`instrumentInvalid:${instrument}`)
  value.tem.instrument = instrument
  for (const twin of Object.keys(twinLayouts)) {
    const layout = input?.[twin]?.layout ?? defaultPorts[twin].layout
    if (!twinLayouts[twin].includes(layout)) throw new Error(`layoutInvalid:${twin}.${layout}`)
    value[twin].layout = layout
    value[twin].float = input?.[twin]?.float === true
  }
  return value
}

export async function readPorts(dataDir) {
  try { return validatePorts(JSON.parse(await readFile(join(dataDir, 'ports.json'), 'utf8'))) }
  catch (error) { if (error.code === 'ENOENT' || error instanceof SyntaxError) return validatePorts({}); throw error }
}

export async function savePorts(dataDir, input) {
  const value = validatePorts(input)
  await writeFile(join(dataDir, 'ports.json'), JSON.stringify(value, null, 2))
  return value
}

// Resolves true when nothing listens on the port on 127.0.0.1.
export function portFree(port) {
  return new Promise(resolve => {
    const server = createServer()
    server.once('error', () => resolve(false))
    server.listen(port, '127.0.0.1', () => server.close(() => resolve(true)))
  })
}

export async function requireFree(ports, free = portFree) {
  for (const port of ports) if (!await free(port)) throw new Error(`portBusy:${port}`)
}
