import test from 'node:test'
import assert from 'node:assert/strict'
import { EventEmitter } from 'node:events'
import { SemTwinController as TwinController, semTwinPageUrl as twinPageUrl } from '../sem-twin.mjs'

function fakeProcess() {
  const child = new EventEmitter()
  Object.assign(child, { stdout: new EventEmitter(), stderr: new EventEmitter(), exitCode: null, signalCode: null, signals: [] })
  child.kill = signal => { child.signals.push(signal ?? 'SIGTERM'); child.exitCode = 0; setImmediate(() => child.emit('exit', 0)) }
  return child
}

function fixture(options = {}) {
  const view = { layout: 'twin', float: false }
  const launches = [], windows = []
  const controller = new TwinController({ python: '/venv/python', root: '/runtime/sem', port: (() => { let next = 5000; return async () => next++ })(),
    createWindow: url => {
      const window = { url, shown: 0, focused: 0, destroyed: false, show() { this.shown++ }, focus() { this.focused++ }, loadURL(next) { this.url = next },
        isDestroyed() { return this.destroyed }, destroy() { this.destroyed = true } }
      windows.push(window)
      return window
    },
    launch: (command, args, spawnOptions) => { const child = fakeProcess(); launches.push({ command, args, options: spawnOptions, child }); return child },
    ports: () => ({ api: 5000, page: 5001, workbench: 5002, mcp: 5003, ...view }), free: async () => true,
    env: { HOME: '/home/a' }, ...options })
  return { controller, launches, windows, view }
}

const tick = async () => { for (let i = 0; i < 5; i++) await new Promise(resolve => setImmediate(resolve)) }
// The line the SEM twin logs once its EM API port and page are listening.
const READY = '16:26:59 sem_twin: ZEISS GeminiSEM 500 twin ready: Vac OK, EHT Beam On, seed 20261117\n'
async function boot({ controller, launches }, action = 'start') {
  const pending = controller[action]()
  await tick()
  const { child } = launches.at(-1)
  child.stderr.emit('data', '16:26:59 sem_twin.server: EM API twin server on 127.0.0.1:5000\n')
  child.stderr.emit('data', READY)
  await pending
  return child
}

test('starts the SEM twin on its configured ports and reports the EM API port once it is ready', async () => {
  const context = fixture()
  const { controller, launches, windows } = context
  const pending = controller.start()
  await tick()
  assert.equal(controller.state.phase, 'starting')
  const { command, args, options, child } = launches[0]
  assert.equal(command, '/venv/python')
  assert.deepEqual(args, ['-m', 'sem_twin', '--no-browser', '--api-port', '5000', '--page-port', '5001', '--workbench-port', '5002'])
  assert.equal(options.cwd, '/runtime/sem')
  assert.equal(options.env.PYTHONPATH, '/runtime/sem')
  child.stderr.emit('data', '16:26:59 sem_twin.server: Twin page on http://127.0.0.1:5001\n')
  assert.equal(controller.state.phase, 'starting')
  child.stderr.emit('data', READY)
  await pending
  assert.equal(controller.state.phase, 'running')
  assert.equal(controller.state.ports?.api, 5000)
  assert.equal(windows.length, 0, 'starting alone opens no window')
})

test('open shows the page the twin serves', async () => {
  const context = fixture()
  await boot(context, 'open')
  assert.equal(context.windows.length, 1)
  assert.equal(context.windows[0].url, twinPageUrl(5001))
  assert.equal(context.windows[0].url, 'http://127.0.0.1:5001/?skin=twin&layoutmenu=0')
  assert.equal(context.windows[0].shown, 1)
  assert.equal(context.windows[0].focused, 1)
})

test('opening twice shows one window and starts one twin', async () => {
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
  child.stderr.emit('data', READY)
  await Promise.all([first, second])
  assert.equal(context.launches.length, 1)
})

test('stop ends the twin and destroys the window', async () => {
  const context = fixture()
  const child = await boot(context, 'open')
  await context.controller.stop()
  assert.deepEqual(child.signals, ['SIGTERM'])
  assert.equal(context.windows[0].destroyed, true)
  assert.equal(context.controller.state.phase, 'stopped')
  assert.equal(context.controller.state.ports, null)
})

test('a twin that dies during startup reports an error and can be started again', async () => {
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

test('a twin that dies later closes the window and reports an error', async () => {
  const context = fixture()
  const child = await boot(context, 'open')
  child.exitCode = 1
  child.emit('exit', 1)
  assert.equal(context.controller.state.phase, 'error')
  assert.equal(context.controller.state.ports, null)
  assert.equal(context.windows[0].destroyed, true)
})

test('a slow start times out and cleans up', async () => {
  const context = fixture({ startupMs: 5 })
  const pending = context.controller.start()
  await assert.rejects(pending, /too long/)
  assert.deepEqual(context.launches[0].child.signals, ['SIGTERM'])
  assert.equal(context.controller.state.phase, 'error')
})

test('losing the window keeps the twin running, and the next open shows the same twin in a new window', async () => {
  const context = fixture()
  const child = await boot(context, 'open')
  context.windows[0].destroyed = true
  context.controller.windowLost(context.windows[0])
  assert.deepEqual(child.signals, [], 'the simulation is not stopped')
  assert.equal(context.controller.state.phase, 'running')
  assert.equal(context.controller.state.ports?.api, 5000)
  await context.controller.open()
  assert.equal(context.launches.length, 1)
  assert.equal(context.windows.length, 2)
  assert.equal(context.windows[1].url, twinPageUrl(5001))
  assert.equal(context.windows[1].shown, 1)
})

test('a crashed window is destroyed, not left hidden', async () => {
  const context = fixture()
  await boot(context, 'open')
  context.controller.windowLost(context.windows[0])
  assert.equal(context.windows[0].destroyed, true)
})

test('open recovers when the window was destroyed without notice', async () => {
  const context = fixture()
  await boot(context, 'open')
  context.windows[0].destroyed = true
  await context.controller.open()
  assert.equal(context.launches.length, 1)
  assert.equal(context.windows.length, 2)
})

test('a lost window from an earlier run does not close the current one', async () => {
  const context = fixture()
  await boot(context, 'open')
  const old = context.windows[0]
  await context.controller.stop()
  await boot(context, 'open')
  context.controller.windowLost(old)
  assert.equal(context.windows[1].destroyed, false)
})

test('the twin is started with its Python Workbench and with no link to a real microscope', async () => {
  const context = fixture()
  await boot(context)
  const { args } = context.launches[0]
  assert.ok(!args.includes('--no-workbench'))
  assert.ok(!args.includes('--real-page'))
})

test('a busy port stops the start with a clear error and launches nothing', async () => {
  const context = fixture({ free: async port => port !== 5000 })
  await assert.rejects(context.controller.start(), /portBusy:5000/)
  assert.equal(context.launches.length, 0)
  assert.equal(context.controller.state.phase, 'error')
})

test('the MCP server starts after the twin is ready and stops with it; a lost server leaves the twin running', async () => {
  const { EventEmitter } = await import('node:events')
  const mcp = Object.assign(new EventEmitter(), { calls: [], async start(port) { this.calls.push(['start', port]) }, async stop() { this.calls.push(['stop']) } })
  const context = fixture({ mcp })
  await boot(context)
  assert.deepEqual(mcp.calls, [['start', 5003]])
  mcp.emit('lost', 'MCP server stopped (1)')
  assert.equal(context.controller.state.phase, 'running')
  assert.equal(context.controller.state.mcpError, 'MCP server stopped (1)')
  await context.controller.restartMcp()
  assert.equal(context.controller.state.mcpError, '')
  await context.controller.stop()
  assert.deepEqual(mcp.calls.at(-1), ['stop'])
})

test('a layout chosen in Twins & ports reloads the open window in it; the twin keeps running', async () => {
  const context = fixture()
  await boot(context, 'open')
  Object.assign(context.view, { layout: 'zeiss', float: true })
  context.controller.setView()
  assert.equal(context.windows.length, 1)
  assert.equal(context.windows[0].url, 'http://127.0.0.1:5001/?skin=zeiss&float=1&layoutmenu=0')
  assert.equal(context.launches.length, 1)
  assert.equal(context.controller.state.phase, 'running')
})
