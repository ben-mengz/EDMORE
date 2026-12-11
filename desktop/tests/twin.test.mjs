import test from 'node:test'
import assert from 'node:assert/strict'
import { EventEmitter } from 'node:events'
import { isLayoutChange, isWorkbenchLink, TwinController, twinPageUrl } from '../twin.mjs'

function fakeProcess() {
  const child = new EventEmitter()
  Object.assign(child, { stdout: new EventEmitter(), stderr: new EventEmitter(), exitCode: null, signalCode: null, signals: [] })
  child.kill = signal => { child.signals.push(signal ?? 'SIGTERM'); child.exitCode = 0; setImmediate(() => child.emit('exit', 0)) }
  return child
}

function fixture(options = {}) {
  const view = { layout: 'twin', float: false }
  const launches = [], windows = []
  const controller = new TwinController({ python: '/venv/python', root: '/runtime/twin', port: async () => 5001,
    createWindow: url => {
      const window = { url, shown: 0, focused: 0, destroyed: false, show() { this.shown++ }, focus() { this.focused++ }, loadURL(next) { this.url = next },
        isDestroyed() { return this.destroyed }, destroy() { this.destroyed = true } }
      windows.push(window)
      return window
    },
    launch: (command, args, spawnOptions) => { const child = fakeProcess(); launches.push({ command, args, options: spawnOptions, child }); return child },
    ports: () => ({ api: 5000, page: 5004, workbench: 5002, mcp: 5003, ...view }), free: async () => true,
    env: { HOME: '/home/a' }, ...options })
  return { controller, launches, windows, view }
}

const tick = async () => { for (let i = 0; i < 5; i++) await new Promise(resolve => setImmediate(resolve)) }
async function boot({ controller, launches }, action = 'start') {
  const pending = controller[action]()
  await tick()
  const { child } = launches.at(-1)
  child.stderr.emit('data', 'tem_twin.link: Waiting for the twin page on ws://127.0.0.1:5001\n')
  child.stderr.emit('data', 'tem_twin: Twin ready at 200 kV\n')
  await pending
  return child
}

test('starts the server on free ports and creates the engine window only once the link port is open', async () => {
  const context = fixture()
  const { controller, launches, windows } = context
  const pending = controller.start()
  await tick()
  assert.equal(controller.state.phase, 'starting')
  assert.equal(windows.length, 0)
  const { command, args, options, child } = launches[0]
  assert.equal(command, '/venv/python')
  assert.deepEqual(args, ['-m', 'tem_twin3', '--engine', 'python', '--no-browser', '--port', '5000', '--link-port', '5001', '--workbench-port', '5002', '--page-port', '5004'])
  assert.equal(options.cwd, '/runtime/twin')
  assert.equal(options.env.PYTHONPATH, '/runtime/twin')
  child.stderr.emit('data', 'Waiting for the twin page\n')
  assert.equal(windows[0].url, twinPageUrl('/runtime/twin', 5001, { layout: 'twin', workbench: 5002 }))
  assert.match(windows[0].url, /tem-alignment-twin\.html\?link=5001&link-host=127\.0\.0\.1&wb=5002&skin=twin&layoutmenu=0$/)
  child.stderr.emit('data', 'Twin ready\n')
  await pending
  assert.equal(controller.state.phase, 'running')
  assert.equal(controller.state.ports?.api, 5000)
})

test('the same simulation is kept: opening twice shows one window and starts one server', async () => {
  const context = fixture()
  await boot(context, 'open')
  await context.controller.open()
  assert.equal(context.launches.length, 1)
  assert.equal(context.windows.length, 1)
  assert.equal(context.windows[0].shown, 2)
})

test('clicks during startup share one launch', async () => {
  const context = fixture()
  const first = context.controller.start(), second = context.controller.start()
  await tick()
  const { child } = context.launches[0]
  child.stderr.emit('data', 'Waiting for the twin page\nTwin ready\n')
  await Promise.all([first, second])
  assert.equal(context.launches.length, 1)
})

test('stop ends the server and destroys the window', async () => {
  const context = fixture()
  const child = await boot(context)
  await context.controller.stop()
  assert.deepEqual(child.signals, ['SIGTERM'])
  assert.equal(context.windows[0].destroyed, true)
  assert.equal(context.controller.state.phase, 'stopped')
})

test('a server that dies during startup reports an error and can be started again', async () => {
  const context = fixture()
  const pending = context.controller.start()
  await tick()
  const { child } = context.launches[0]
  child.exitCode = 1
  child.emit('exit', 1)
  await assert.rejects(pending, /stopped during startup/)
  assert.equal(context.controller.state.phase, 'error')
  await boot(context)
  assert.equal(context.controller.state.phase, 'running')
  assert.equal(context.launches.length, 2)
})

test('a server that dies later closes the engine window and reports an error', async () => {
  const context = fixture()
  const child = await boot(context)
  child.exitCode = 1
  child.emit('exit', 1)
  assert.equal(context.controller.state.phase, 'error')
  assert.equal(context.windows[0].destroyed, true)
})

test('a slow start times out and cleans up', async () => {
  const context = fixture({ startupMs: 5 })
  const pending = context.controller.start()
  await assert.rejects(pending, /too long/)
  assert.deepEqual(context.launches[0].child.signals, ['SIGTERM'])
  assert.equal(context.controller.state.phase, 'error')
})

test('losing the twin window keeps the engine running, and the next open shows a new view', async () => {
  const context = fixture()
  const child = await boot(context)
  context.windows[0].destroyed = true
  context.controller.windowLost(context.windows[0])
  assert.deepEqual(child.signals, [])
  assert.equal(context.controller.state.phase, 'running')
  await context.controller.open()
  assert.equal(context.launches.length, 1)
  assert.equal(context.windows.length, 2)
  assert.equal(context.windows[1].shown, 1)
})

test('a lost window after a stop changes nothing', async () => {
  const context = fixture()
  await boot(context)
  const window = context.windows[0]
  await context.controller.stop()
  context.controller.windowLost(window)
  assert.equal(context.controller.state.phase, 'stopped')
})

test('open recovers when the window was destroyed without notice', async () => {
  const context = fixture()
  await boot(context)
  context.windows[0].destroyed = true
  await context.controller.open()
  assert.equal(context.launches.length, 1)
  assert.equal(context.windows.length, 2)
})

test('a crashed twin window is destroyed, not left hidden', async () => {
  const context = fixture()
  await boot(context)
  context.controller.windowLost(context.windows[0])
  assert.equal(context.windows[0].destroyed, true)
})

test('the window opens once the engine serves its views', async () => {
  const context = fixture()
  const pending = context.controller.start()
  await tick()
  const { child } = context.launches[0]
  child.stderr.emit('data', 'tem_twin.views: Twin pages can view the engine on ws://127.0.0.1:5001\n')
  assert.equal(context.windows.length, 1)
  child.stderr.emit('data', 'Twin ready\n')
  await pending
})

test('a twin that cannot prepare fails at once, with its last console lines', async () => {
  const context = fixture()
  const pending = context.controller.start().catch(error => error)
  await tick()
  const { child } = context.launches[0]
  child.stderr.emit('data', 'Waiting for the twin page\n')
  child.stderr.emit('data', 'tem_twin: Could not prepare the twin: Twin: timeout in feg\n')
  const error = await pending
  assert.match(error.message, /could not start/)
  assert.match(error.message, /Could not prepare the twin: Twin: timeout in feg/)
  assert.equal(context.controller.state.phase, 'error')
})

test('a page that is not ready in time gets its window shown, without focus', async () => {
  const context = fixture({ revealMs: 10 })
  const pending = context.controller.start()
  await tick()
  const { child } = context.launches[0]
  child.stderr.emit('data', 'Waiting for the twin page\n')
  const window = context.windows[0]
  Object.assign(window, { inactive: 0, isVisible() { return this.inactive > 0 }, showInactive() { this.inactive++ } })
  await new Promise(resolve => setTimeout(resolve, 30))
  assert.equal(window.inactive, 1)
  assert.equal(window.focused, 0)
  child.stderr.emit('data', 'Twin ready\n')
  await pending
  assert.equal(context.controller.state.phase, 'running')
})

test('output of a twin being stopped opens no window, so the next start gets its own page', async () => {
  const context = fixture()
  const first = await boot(context)
  const stopping = context.controller.stop()
  // the stopped twin still logs (its MCP client disconnecting) after its window is closed
  first.stderr.emit('data', 'tem_twin.orc: Client disconnected\n')
  await stopping
  assert.equal(context.windows.length, 1)
  assert.equal(context.controller.window, undefined)
  const pending = context.controller.start()
  await tick()
  const { child } = context.launches.at(-1)
  child.stderr.emit('data', 'Waiting for the twin page\n')
  assert.equal(context.windows.length, 2)
  child.stderr.emit('data', 'Twin ready\n')
  await pending
  assert.equal(context.controller.state.phase, 'running')
})

test('the engine window follows the page\'s UI layout menu and nothing else', () => {
  const page = 'file:///runtime/twin/tem_twin3/web/tem-alignment-twin.html?link=5001&link-host=127.0.0.1'
  assert.equal(isLayoutChange(page, `${page}&skin=zeiss`), true, 'a new skin')
  assert.equal(isLayoutChange(`${page}&skin=zeiss`, `${page}&skin=jeol&float=1&seed=3`), true, 'another skin, floating, fixed seed')
  assert.equal(isLayoutChange(page, `${page}&px=1024`), true, 'another screen resolution')
  assert.equal(isLayoutChange(page, page.replace('link=5001', 'link=5002')), false, 'another link port')
  assert.equal(isLayoutChange(page, page.replace('tem-alignment-twin.html', 'other.html')), false, 'another page')
  assert.equal(isLayoutChange(page, 'https://example.com/?skin=zeiss'), false, 'another site')
  assert.equal(isLayoutChange(page, `${page}&skin=zeiss#x`), false, 'another hash')
  assert.equal(isLayoutChange(page, 'not a url'), false)
})

test('the twin pages\' Python workbench link goes to the app\'s Workbench window, other new windows do not', () => {
  assert.equal(isWorkbenchLink('http://127.0.0.1:8780/', 8780), true)
  assert.equal(isWorkbenchLink('http://127.0.0.1:8780/#al', 8780), true, 'the alignment section of the Workbench')
  assert.equal(isWorkbenchLink('http://localhost:8320/', 8320), true)
  assert.equal(isWorkbenchLink('http://127.0.0.1:8781/', 8780), false, 'another port')
  assert.equal(isWorkbenchLink('https://nomad-lab.eu/gui', 8780), false, 'another site')
  assert.equal(isWorkbenchLink('file:///etc/passwd', 8780), false)
  assert.equal(isWorkbenchLink('#', 8780), false)
})

test('the engine window opens in the layout from Twins & ports, without the layout menu; a new one reloads it', async () => {
  const context = fixture()
  context.view.layout = 'jeol'
  await boot(context, 'open')
  assert.match(context.windows[0].url, /\?link=5001&link-host=127\.0\.0\.1&wb=5002&skin=jeol&layoutmenu=0$/)
  Object.assign(context.view, { layout: 'tfs', float: true })
  context.controller.setView()
  assert.equal(context.windows.length, 1)
  assert.match(context.windows[0].url, /&skin=tfs&float=1&layoutmenu=0$/)
  assert.equal(context.launches.length, 1, 'the server keeps running')
})
