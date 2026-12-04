// The server side of the plugin's settings page. index.js registers this handler on the assistant's web server
// under /plugins/tango-twins, so the page is http://127.0.0.1:<assistant port>/plugins/tango-twins/.
//
//   GET  /                  index.html, page.js, page.css (the page itself, from this folder)
//   GET  /api/state         settings, server status and output, the device code
//   POST /api/settings      save settings (mode, ports, devices); they apply at once
//   POST /api/code          save an edited twin_devices.py and restart the devices
//   POST /api/code/reset    back to the plugin's own twin_devices.py
//   POST /api/restart       restart the devices (and the MCP server)
//   POST /api/call          one Tango call, as the tango_twin tool makes it
import { spawn } from 'node:child_process'
import { existsSync } from 'node:fs'
import { mkdir, readFile, rm, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'

const base = '/plugins/tango-twins'
const folder = fileURLToPath(new URL('.', import.meta.url))
const files = { '/': ['index.html', 'text/html'], '/page.js': ['page.js', 'text/javascript'], '/page.css': ['page.css', 'text/css'] }

function send(res, status, body, type = 'application/json') {
  res.writeHead(status, { 'Content-Type': `${type}; charset=utf-8`, 'Cache-Control': 'no-store' })
  res.end(type === 'application/json' ? JSON.stringify(body) : body)
}

async function body(req) {
  let text = ''
  for await (const chunk of req) { text += chunk; if (text.length > 2_000_000) throw new Error('Request too large') }
  return JSON.parse(text || '{}')
}

// Only the page itself may change settings or run code: a web site open in a browser could otherwise send a request
// to this local address. A JSON content type cannot be sent cross-site without the browser asking first (CORS), and
// the Origin and Host headers name this server.
function trusted(req) {
  const host = req.headers.host ?? ''
  if (!/^(127\.0\.0\.1|localhost|\[::1\])(:\d+)?$/.test(host)) return false
  if (req.headers.origin && req.headers.origin !== `http://${host}`) return false
  return (req.headers['content-type'] ?? '').startsWith('application/json')
}

// Python's own parser, so a typo is caught before the devices restart with it.
function syntaxError(python, source) {
  if (!python) return Promise.resolve('')
  const check = 'import ast,sys\ntry:\n    ast.parse(sys.stdin.read())\nexcept SyntaxError as e:\n    print("Line %s: %s" % (e.lineno, e.msg))\n'
  return new Promise(resolve => {
    const child = spawn(python, ['-c', check], { windowsHide: true })
    let out = ''
    child.stdout.on('data', chunk => { out += chunk })
    child.on('error', () => resolve(''))
    child.on('close', () => resolve(out.trim()))
    child.stdin.end(source)
  })
}

export function settingsPage({ setup, original, read, save, restart, call, python }) {
  const edited = join(setup.devicesFolder, 'twin_devices.py')
  const code = async () => {
    const own = existsSync(edited)
    return { edited: own, path: own ? edited : original, source: await readFile(own ? edited : original, 'utf8') }
  }
  const routes = {
    'GET /api/state': async () => ({ ...read(), code: await code() }),
    'POST /api/settings': async value => ({ settings: await save(value) }),
    'POST /api/code': async ({ source }) => {
      if (typeof source !== 'string' || !source.trim()) throw new Error('The code is empty')
      const problem = await syntaxError(python(), source)
      if (problem) throw new Error(`Syntax error, not saved. ${problem}`)
      await mkdir(setup.devicesFolder, { recursive: true })
      await writeFile(edited, source)
      await restart()
      return { code: await code() }
    },
    'POST /api/code/reset': async () => { await rm(edited, { force: true }); await restart(); return { code: await code() } },
    'POST /api/restart': async () => { await restart(); return {} },
    'POST /api/call': async args => {
      const result = await call(args)
      // A picture comes back as a file path; the page shows it from a data URL.
      if (typeof result?.image === 'string') result.picture = `data:image/png;base64,${(await readFile(result.image)).toString('base64')}`
      return { result }
    },
  }

  return async (req, res) => {
    const pathname = new URL(req.url ?? '/', 'http://x').pathname
    // The page's own files are named relative to it, so its address ends with a slash.
    if (pathname === base) { res.writeHead(302, { Location: `${base}/` }); res.end(); return }
    const path = pathname.slice(base.length)
    try {
      if (req.method === 'GET' && files[path]) {
        const [name, type] = files[path]
        send(res, 200, await readFile(join(folder, name), 'utf8'), type)
        return
      }
      const route = routes[`${req.method} ${path}`]
      if (!route) { send(res, 404, { error: 'Not found' }); return }
      if (req.method !== 'GET' && !trusted(req)) { send(res, 403, { error: 'Only the settings page may do this' }); return }
      send(res, 200, await route(req.method === 'GET' ? {} : await body(req)))
    } catch (error) {
      send(res, 400, { error: error.message })
    }
  }
}
