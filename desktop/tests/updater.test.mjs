import test from 'node:test'
import assert from 'node:assert/strict'
import { createServer } from 'node:http'
import { createHash } from 'node:crypto'
import { spawn, spawnSync } from 'node:child_process'
import { EventEmitter, once } from 'node:events'
import { existsSync } from 'node:fs'
import { mkdir, mkdtemp, readFile, readdir, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { updateChannel } from '../update-channel.mjs'
import { installTarget, isNewer, macSwapScript, newestRelease, pickAsset, testFeed, Updater } from '../updater.mjs'
import { en, zh } from '../locale.mjs'

// The mechanics are tested with a channel of the tests' own; update-channel.mjs is this branch's.
const channel = { repository: 'ben-mengz/EDMORE', tag: /^v(\d+\.\d+\.\d+)(?:-hackathon)?$/, product: /^Microscopy[ .-]Hackathon[ .-]3[ .-]/i, bundleId: 'org.edmore.test' }
const sha256 = bytes => createHash('sha256').update(bytes).digest('hex')
const installer = Buffer.alloc(300000, 'new version ')

// A release server and an installed Windows copy (an app with its uninstaller beside it).
async function setup(t, { release = {}, asset = {}, body = installer, status = 200, ...options } = {}) {
  const root = await mkdtemp(join(tmpdir(), 'edmore-update-'))
  const app = join(root, 'app'), dataDir = join(root, 'data'), requests = []
  await mkdir(app); await mkdir(dataDir)
  await writeFile(join(app, 'App.exe'), ''); await writeFile(join(app, 'Uninstall App.exe'), '')
  const server = createServer((request, response) => {
    requests.push(request.url)
    if (request.url === '/latest.json') {
      response.writeHead(status)
      return response.end(JSON.stringify([{ tag_name: 'v0.5.0', draft: false, prerelease: false, ...release,
        assets: [{ name: 'Microscopy-Hackathon-3-Setup-0.5.0.exe', size: installer.length, digest: `sha256:${sha256(installer)}`, browser_download_url: `${base}Setup.exe`, ...asset }] }]))
    }
    if (body === 'hang') { response.writeHead(200); return response.write('x') }
    response.end(body)
  })
  server.listen(0, '127.0.0.1'); await once(server, 'listening')
  const base = `http://127.0.0.1:${server.address().port}/`
  t.after(async () => { server.closeAllConnections(); server.close(); await rm(root, { recursive: true, force: true }) })
  t.mock.method(console, 'error', () => {})
  const make = (more = {}) => new Updater({ version: '0.4.2', packaged: true, platform: 'win32', arch: 'x64', exe: `${app}/App.exe`, dataDir, feed: `${base}latest.json`, channel, ...options, ...more })
  const updater = make()
  await updater.init()
  return { root, dataDir, updater, make, requests }
}

test('versions are compared as numbers; other tags never count as newer', () => {
  assert.equal(isNewer('0.4.10', '0.4.9'), true)
  assert.equal(isNewer('1.0.0', '0.9.9'), true)
  for (const tag of ['0.4.2', '0.4.1', '0.3.9', 'beta1.0.0', '0.5.0-rc.1', '', undefined]) assert.equal(isNewer(tag, '0.4.2'), false, String(tag))
})

test('picks the installer of this computer from the real v0.4.2 names, only with a published checksum and address', () => {
  const page = 'https://github.com/ben-mengz/EDMORE/releases/download/v0.4.2/'
  const row = name => ({ name, size: 10, digest: `sha256:${'a'.repeat(64)}`, browser_download_url: page + name })
  const release = { assets: ['mac-test-report-v0.4.2.md', 'Microscopy-Hackathon-3-Setup-0.4.2.exe', 'Microscopy.Hackathon.3-0.4.2-arm64.dmg'].map(row) }
  assert.equal(pickAsset(release, 'darwin', 'arm64', channel).name, 'Microscopy.Hackathon.3-0.4.2-arm64.dmg')
  assert.equal(pickAsset(release, 'win32', 'x64', channel).name, 'Microscopy-Hackathon-3-Setup-0.4.2.exe')
  assert.equal(pickAsset(release, 'darwin', 'x64', channel), undefined)
  assert.equal(pickAsset(release, 'linux', 'x64', channel), undefined)
  for (const bad of [{ digest: null }, { digest: 'md5:1' }, { size: 0 }, { browser_download_url: 'https://github.com/other/EDMORE/releases/download/x.exe' }, { name: 'Microscopy-Hackathon-3-/../Setup.exe' }, { name: 'EDMORE-Setup-1.0.0.exe' }])
    assert.equal(pickAsset({ assets: [{ ...row('Microscopy-Hackathon-3-Setup-0.5.0.exe'), ...bad }] }, 'win32', 'x64', channel), undefined, JSON.stringify(bad))
})

test('follows this app only: the newest version wins, whatever the order and whatever else is released', () => {
  const release = (tag_name, name = 'Microscopy-Hackathon-3-Setup.exe', more = {}) => ({ tag_name, assets: [{ name }], ...more })
  const pick = rows => newestRelease(rows, '0.4.2', channel)?.release.tag_name
  assert.equal(pick([release('v1.0.0', 'EDMORE-Setup-1.0.0.exe'), release('v0.4.3'), release('v0.4.10'), release('v0.4.2'), release('v0.6.0', undefined, { draft: true })]), 'v0.4.10')
  assert.equal(pick([release('v1.0.0', 'EDMORE-Setup-1.0.0.exe')]), undefined)
  assert.equal(pick([release('v0.4.9'), release('v0.5.0-hackathon'), release('edmore-v2.0.0'), release('v0.6.0-rc.1')]), 'v0.5.0-hackathon')
  assert.equal(newestRelease([release('v0.5.0-hackathon')], '0.4.2', channel).version, '0.5.0')
  assert.equal(newestRelease([release('v0.5.0-hackathon')], '0.5.0', channel), undefined)
  assert.equal(pick([]), undefined); assert.equal(pick({ message: 'x' }), undefined)
})

test('this branch never takes a hackathon release', () => {
  const hackathon = { tag_name: 'v9.0.0', assets: [{ name: 'Microscopy.Hackathon.3-9.0.0-arm64.dmg' }, { name: 'Microscopy-Hackathon-3-Setup-9.0.0.exe' }] }
  const edmore = { tag_name: 'v0.6.0', assets: [{ name: 'EDMORE-0.6.0-arm64.dmg' }] }
  if (updateChannel) assert.equal(newestRelease([hackathon, { ...hackathon, tag_name: 'v9.0.0-hackathon' }, edmore], '0.4.2', updateChannel).version, '0.6.0')
})

test('without a channel nothing is checked', async t => {
  const { updater, requests } = await setup(t, { channel: null })
  assert.deepEqual([updater.state.supported, updater.state.reason], [false, 'updateOff'])
  await updater.check({ manual: true })
  assert.deepEqual(requests, [])
})

test('a test feed can only be on this computer', () => {
  assert.equal(testFeed(undefined), undefined)
  assert.equal(testFeed('http://127.0.0.1:9/latest.json'), 'http://127.0.0.1:9/latest.json')
  for (const url of ['https://example.org/latest.json', 'http://127.0.0.1.example.org/', 'file:///tmp/x']) assert.throws(() => testFeed(url))
})

test('only an installed copy that can be replaced updates itself', async t => {
  const root = await mkdtemp(join(tmpdir(), 'edmore-target-'))
  t.after(() => rm(root, { recursive: true, force: true }))
  const mac = exe => installTarget({ packaged: true, platform: 'darwin', exe, channel })
  await mkdir(join(root, 'My App.app/Contents/MacOS'), { recursive: true })
  assert.deepEqual(await mac(join(root, 'My App.app/Contents/MacOS/App')), { mode: 'mac', bundle: join(root, 'My App.app'), staging: join(root, '.My App.update') })
  assert.equal((await mac('/Volumes/App/App.app/Contents/MacOS/App')).reason, 'updateMoveToApplications')
  assert.equal((await mac('/private/var/folders/x/AppTranslocation/1/d/App.app/Contents/MacOS/App')).reason, 'updateMoveToApplications')
  assert.equal((await mac('/no/such/App.app/Contents/MacOS/App')).reason, 'updateNoPermission')
  assert.equal((await installTarget({ packaged: true, platform: 'win32', exe: `${root}/App.exe`, channel })).reason, 'updateNotInstalled')
  assert.equal((await installTarget({ packaged: false, platform: 'linux', exe: '', channel })).reason, 'updateLinux')
})

test('checks, downloads, verifies and runs the installer silently; the next start reports the result and cleans up', async t => {
  const started = []
  const launch = (command, args, options) => { started.push({ command, args, options }); const child = new EventEmitter(); child.unref = () => {}; setImmediate(() => child.emit('spawn')); return child }
  const { updater, make, dataDir, requests } = await setup(t, { launch })
  assert.equal((await updater.check()).phase, 'available')
  assert.equal(updater.state.latest, '0.5.0')
  assert.equal((await updater.download()).phase, 'ready')
  assert.deepEqual(await readdir(join(dataDir, 'updates')), ['Microscopy-Hackathon-3-Setup-0.5.0.exe'])
  const last = await updater.prepare()
  assert.equal(started.length, 0, 'nothing runs before the app has stopped its processes')
  await last()
  assert.equal(started[0].command, updater.file)
  assert.deepEqual(started[0].args, ['/S', '--updated', '--force-run'])
  assert.equal(started[0].options.detached, true)

  const failed = make()                                             // still the old version: the installer did not finish
  assert.deepEqual(await failed.init(), { from: '0.4.2', to: '0.5.0', ok: false })
  await failed.check(); await failed.download()
  assert.equal(requests.filter(url => url === '/Setup.exe').length, 1, 'the verified download is used again')
  await (await failed.prepare())()

  const updated = make({ version: '0.5.0' })
  assert.deepEqual(await updated.init(), { from: '0.4.2', to: '0.5.0', ok: true })
  assert.equal(existsSync(join(dataDir, 'updates')), false)
  assert.equal(await make({ version: '0.5.0' }).init(), undefined, 'reported once')
  assert.equal((await updated.check()).phase, 'current')
})

test('a download still in use at the first start is removed a little later', async t => {
  const { make, dataDir } = await setup(t)
  await mkdir(join(dataDir, 'updates')); await writeFile(join(dataDir, 'updates/setup.exe'), 'x')
  await writeFile(join(dataDir, 'update.json'), JSON.stringify({ installing: { from: '0.4.2', to: '0.5.0' } }))
  const updated = make({ version: '0.5.0', cleanupMs: 50 }), remove = updated.removeDownloads.bind(updated)
  let calls = 0
  updated.removeDownloads = async () => { if (++calls > 1) await remove() }      // the first try fails, as on Windows
  assert.equal((await updated.init()).ok, true)
  assert.equal(existsSync(join(dataDir, 'updates')), true)
  await new Promise(done => setTimeout(done, 300))
  assert.equal(existsSync(join(dataDir, 'updates')), false)
})

test('a download that differs from the published size or checksum is not kept', async t => {
  for (const body of [Buffer.alloc(installer.length, 'x'), installer.subarray(0, 1000), Buffer.concat([installer, installer])]) {
    const { updater, dataDir } = await setup(t, { body })
    await updater.check()
    const state = await updater.download()
    assert.equal(state.phase, 'available'); assert.equal(state.error, 'updateDamaged')
    assert.deepEqual(await readdir(join(dataDir, 'updates')), [])
    await assert.rejects(updater.prepare(), { key: 'updateNotReady' })
    t.mock.restoreAll()
  }
})

test('a file changed after its download is not installed', async t => {
  const { updater } = await setup(t)
  await updater.check(); await updater.download()
  await writeFile(updater.file, 'something else')
  await assert.rejects(updater.prepare(), { key: 'updateDamaged' })
  assert.equal(updater.state.phase, 'available')
})

test('cancel and a stalled connection both end the download', async t => {
  const cancelled = (await setup(t, { body: 'hang' })).updater
  await cancelled.check()
  const running = cancelled.download()
  setTimeout(() => cancelled.cancel(), 100)
  assert.deepEqual([(await running).phase, cancelled.state.error], ['available', ''])
  t.mock.restoreAll()
  const stalled = (await setup(t, { body: 'hang', stallMs: 150 })).updater
  await stalled.check()
  assert.equal((await stalled.download()).error, 'updateNoConnection')
})

test('no release, an older one, a draft or a beta offers nothing; a failed automatic check stays silent', async t => {
  for (const options of [{ release: { tag_name: 'v0.4.1' } }, { asset: { name: 'EDMORE-Setup-0.5.0.exe' } }, { release: { draft: true } }, { release: { prerelease: true } }]) {
    const { updater } = await setup(t, options)
    assert.equal((await updater.check()).phase, 'current')
    t.mock.restoreAll()
  }
  const { updater } = await setup(t, { status: 403 })
  assert.deepEqual([(await updater.check()).phase, updater.state.error], ['idle', ''])
  assert.equal((await updater.check({ manual: true })).error, 'updateRateLimited')
})

test('a release without a usable installer is shown, not offered for download', async t => {
  const { updater } = await setup(t, { asset: { digest: null } })
  const state = await updater.check()
  assert.deepEqual([state.phase, state.error, state.size], ['available', 'updateNoInstaller', 0])
  assert.equal((await updater.download()).phase, 'available')
})

test('"Later" and the automatic check are remembered', async t => {
  const { updater, make } = await setup(t)
  await updater.check(); await updater.dismiss(); await updater.setAutoCheck(false)
  const next = make(); await next.init()
  assert.equal(next.state.autoCheck, false)
  await next.check()
  assert.equal(next.dismissed, true)
})

test('macOS: the app of the dmg is checked, copied beside the installed one and the dmg is detached', async t => {
  const calls = []
  let found = '0.5.0'
  const exec = async (command, args) => {
    calls.push(command.split('/').pop() + ' ' + args[0])
    if (args[0] === 'attach') await mkdir(join(args.at(-1), 'My App.app/Contents'), { recursive: true })
    if (args[0] === 'detach') await rm(join(args[1], 'My App.app'), { recursive: true })
    if (command.endsWith('ditto')) await mkdir(args[1], { recursive: true })
    return args[1] === 'CFBundleIdentifier' ? `${channel.bundleId}\n` : `${found}\n`
  }
  const root = await mkdtemp(join(tmpdir(), 'edmore-mac-'))
  t.after(() => rm(root, { recursive: true, force: true }))
  await mkdir(join(root, 'My App.app/Contents/MacOS'), { recursive: true })
  const { updater } = await setup(t, { platform: 'darwin', arch: 'arm64', exe: join(root, 'My App.app/Contents/MacOS/App'), exec, asset: { name: 'Microscopy.Hackathon.3-0.5.0-arm64.dmg' } })
  await updater.check(); await updater.download()
  found = '0.4.9'
  await assert.rejects(updater.prepare(), { key: 'updateDamaged' })
  assert.deepEqual(await readdir(root), ['My App.app'])
  found = '0.5.0'
  await updater.download(); await updater.prepare()
  assert.deepEqual((await readdir(root)).sort(), ['.My App.update', 'My App.app'])
  assert.equal(calls.filter(call => call === 'hdiutil attach').length, calls.filter(call => call === 'hdiutil detach').length)
})

test('macOS: the swap waits for the app, replaces it, and puts the old one back when the new one is missing', { skip: process.platform === 'win32' }, async t => {
  const root = await mkdtemp(join(tmpdir(), 'edmore-swap-'))
  t.after(() => rm(root, { recursive: true, force: true }))
  const bundle = join(root, 'My App.app'), staging = join(root, '.My App.update'), script = join(root, 'swap.sh')
  await writeFile(script, macSwapScript)
  await mkdir(bundle); await writeFile(join(bundle, 'version'), 'old'); await writeFile(join(bundle, 'only-in-old'), '')
  await mkdir(join(staging, 'new'), { recursive: true }); await writeFile(join(staging, 'new/version'), 'new')
  const app = spawn('sleep', ['30'])
  t.after(() => app.kill())
  const env = { ...process.env, EDMORE_UPDATE_NO_OPEN: '1' }
  const swap = spawn('/bin/bash', [script, String(app.pid), bundle, staging], { env, stdio: 'ignore' })
  await new Promise(done => setTimeout(done, 600))
  assert.equal(await readFile(join(bundle, 'version'), 'utf8'), 'old')
  app.kill()
  assert.equal((await once(swap, 'exit'))[0], 0)
  assert.deepEqual(await readdir(bundle), ['version'])
  assert.equal(await readFile(join(bundle, 'version'), 'utf8'), 'new')
  assert.equal(existsSync(staging), false)

  await mkdir(staging)                                               // nothing to move into place
  spawnSync('/bin/bash', [script, String(app.pid), bundle, staging], { env })
  assert.equal(await readFile(join(bundle, 'version'), 'utf8'), 'new')
  assert.equal(existsSync(staging), false)
})

test('every update message exists in both languages', async () => {
  const used = new Set((await readFile(new URL('../updater.mjs', import.meta.url), 'utf8')).match(/'update[A-Z]\w+'/g).map(key => key.slice(1, -1)))
  for (const key of used) { assert.ok(en[key], key); assert.ok(zh[key], key) }
})
