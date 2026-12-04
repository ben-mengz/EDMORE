// The plugin's settings, checked: what index.js runs with and what the settings page saves.
export const modes = ['tool', 'mcp', 'both']

// 10010, not Tango's usual 10000: Baidu Netdisk and other programs often hold 10000 on Windows.
export const defaultTangoPort = 10010

export function devicesFor(port = defaultTangoPort) {
  return { tem: `tango://127.0.0.1:${port}/twin/tem/1#dbase=no`, sem: `tango://127.0.0.1:${port}/twin/sem/1#dbase=no` }
}

// The plugin's settings: the install configuration, then the page's settings.json over it, checked.
export function settingsFrom(config = {}, saved = {}) {
  const value = { ...config, ...saved }
  const port = (number, fallback) => {
    const n = Number(number ?? fallback)
    if (!Number.isInteger(n) || n < 1024 || n > 65535) throw new Error(`Ports are whole numbers from 1024 to 65535, not ${number}`)
    return n
  }
  const tangoPort = port(value.tangoPort, defaultTangoPort), mcpPort = port(value.mcpPort, 8010)
  if (tangoPort === mcpPort) throw new Error('The Tango port and the MCP port must differ')
  const mode = value.mode ?? 'tool'
  if (!modes.includes(mode)) throw new Error(`mode is one of ${modes.join(', ')}`)
  const devices = value.devices && Object.keys(value.devices).length ? value.devices : devicesFor(tangoPort)
  for (const [key, address] of Object.entries(devices)) {
    if (!/^[a-z][a-z0-9_]{0,31}$/.test(key)) throw new Error(`Device names are short lower-case words, not "${key}"`)
    if (typeof address !== 'string' || !address.startsWith('tango://')) throw new Error(`${key}: a Tango address starts with tango://`)
  }
  return { mode, tangoPort, mcpPort, devices, python: value.python || '', imageFolder: value.imageFolder || '' }
}

// The devices with addresses on 127.0.0.1:<from> (or localhost) moved to port <to>; other addresses stay.
export function followPort(devices, from, to) {
  const local = new RegExp(`^tango://(127\\.0\\.0\\.1|localhost):${from}/`)
  return Object.fromEntries(Object.entries(devices).map(([name, address]) =>
    [name, typeof address === 'string' ? address.replace(local, (_, host) => `tango://${host}:${to}/`) : address]))
}
