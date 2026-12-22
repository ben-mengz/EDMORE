// Updates from the public GitHub releases: check, download, verify, install, restart.
//
// Why not electron-updater: its macOS half (Squirrel.Mac) accepts only apps signed with a paid Apple certificate, which
// this app does not have, and it needs extra .yml files in every release. This module reads the release itself: the
// installer for this computer and the SHA-256 that GitHub publishes for every asset. A file whose size or SHA-256
// differs is never installed. That guards against a broken or swapped download, not against someone who can publish
// releases in the repository.
//
// macOS: the .app in the dmg is copied next to the installed one, and a small script swaps the two after the app quit
// (two renames; the old app comes back if the second one fails). Windows: the NSIS installer runs silently over the
// installed version, in the same folder. User data is in another folder and is not touched by either.
import { EventEmitter } from 'node:events'
import { execFile, spawn } from 'node:child_process'
import { createHash } from 'node:crypto'
import { createReadStream, existsSync } from 'node:fs'
import { access, constants, mkdir, mkdtemp, open, readFile, readdir, rename, rm, stat, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { basename, dirname, join, win32 } from 'node:path'

// Which releases an app follows. The hackathon app stays the hackathon app (Meng, 2026-12-22): later EDMORE releases come
// from the same repository, so GitHub's "Latest" says nothing here. A release counts only if its tag has this form AND
// it carries an installer with this app's name. Another app reuses this module by passing its own channel to Updater.
// Tags: v0.5.0 or v0.5.0-hackathon; both mean version 0.5.0 (the suffix keeps the tag free for EDMORE's own v0.5.0).
export const hackathonChannel = Object.freeze({
  repository: 'ben-mengz/EDMORE',
  tag: /^v(\d+\.\d+\.\d+)(?:-hackathon)?$/,
  product: /^Microscopy[ .-]Hackathon[ .-]3[ .-]/i,
  bundleId: 'org.edmore.microscopy-hackathon-3',
})
export const releasesApi = channel => `https://api.github.com/repos/${channel.repository}/releases?per_page=100`
export const releasesPage = channel => `https://github.com/${channel.repository}/releases`
const versionPattern = /^(\d+)\.(\d+)\.(\d+)$/

// Errors carry a key of locale.mjs, so the panel shows a sentence and the log keeps the detail.
export class UpdateError extends Error {
  constructor(key, detail = '') { super(detail ? `${key}: ${detail}` : key); Object.assign(this, { name: 'UpdateError', key, detail }) }
}

export function isNewer(candidate, installed) {
  const [a, b] = [candidate, installed].map(value => versionPattern.exec(value)?.slice(1).map(Number))
  if (!a || !b) return false
  const i = a.findIndex((part, index) => part !== b[index])
  return i >= 0 && a[i] > b[i]
}

// A test build can be pointed at a release description on this computer, never at another host.
export function testFeed(value) {
  if (!value) return undefined
  const url = new URL(value)
  if (url.protocol !== 'http:' || url.hostname !== '127.0.0.1') throw new Error('EDMORE_UPDATE_FEED must be an http://127.0.0.1 address')
  return url.href
}

// The newest published release of the channel that is newer than the installed version, as { version, release }.
export function newestRelease(releases, installed, channel = hackathonChannel) {
  return (Array.isArray(releases) ? releases : [])
    .filter(row => !row.draft && !row.prerelease && (row.assets ?? []).some(asset => channel.product.test(asset.name)))
    .map(release => ({ version: channel.tag.exec(release.tag_name)?.[1], release }))
    .filter(row => isNewer(row.version, installed))
    .reduce((best, row) => !best || isNewer(row.version, best.version) ? row : best, undefined)
}

// The installer of a release for this computer, or undefined. Names: docs/desktop-app.md#updates.
export function pickAsset(release, platform, arch, channel = hackathonChannel, downloads = `${releasesPage(channel)}/download/`) {
  const wanted = platform === 'darwin' ? new RegExp(`-${arch}\\.dmg$`, 'i') : platform === 'win32' && arch === 'x64' ? /setup.*\.exe$/i : undefined
  const asset = wanted && (release.assets ?? []).find(row => channel.product.test(row.name) && wanted.test(row.name) && row.state !== 'starter')
  if (!asset) return undefined
  const sha256 = /^sha256:([a-f0-9]{64})$/.exec(asset.digest ?? '')?.[1]
  // The name becomes a file name, the address is opened: both only in the shape a release of this repository has.
  if (!sha256 || !(asset.size > 0) || !/^[\w .()-]+$/.test(asset.name)) return undefined
  if (!String(asset.browser_download_url).toLowerCase().startsWith(downloads.toLowerCase())) return undefined
  return { name: asset.name, size: asset.size, sha256, url: asset.browser_download_url }
}

// Can this copy replace itself? Returns { mode } or { reason } (a locale key).
export async function installTarget({ packaged, platform, exe }) {
  if (!packaged) return { reason: platform === 'linux' ? 'updateLinux' : 'updateSource' }
  if (platform === 'win32') {
    // The installer's uninstaller sits beside the app; an unpacked copy has none and would become a second installation.
    const folder = win32.dirname(exe)
    return existsSync(join(folder, `Uninstall ${win32.basename(exe)}`)) ? { mode: 'nsis' } : { reason: 'updateNotInstalled' }
  }
  if (platform !== 'darwin') return { reason: 'updateLinux' }
  const bundle = dirname(dirname(dirname(exe)))
  // Started from the dmg, or from Downloads (macOS then runs a read-only copy of a quarantined app).
  if (!bundle.endsWith('.app') || bundle.startsWith('/Volumes/') || bundle.includes('/AppTranslocation/')) return { reason: 'updateMoveToApplications' }
  try { await access(dirname(bundle), constants.W_OK); await access(bundle, constants.W_OK) }
  catch { return { reason: 'updateNoPermission' } }
  return { mode: 'mac', bundle, staging: join(dirname(bundle), `.${basename(bundle, '.app')}.update`) }
}

const run = (command, args) => new Promise((resolve, reject) => execFile(command, args, { maxBuffer: 8 * 1024 * 1024 },
  (error, stdout, stderr) => error ? reject(new Error(`${basename(command)}: ${(stderr || error.message).trim()}`)) : resolve(stdout)))

async function fileSha256(path) {
  const hash = createHash('sha256')
  for await (const chunk of createReadStream(path)) hash.update(chunk)
  return hash.digest('hex')
}

// Runs after the app: waits for it to end, swaps the two bundles, opens the app again (the old one if the swap failed).
export const macSwapScript = `#!/bin/bash
pid=$1 bundle=$2 staging=$3
for _ in {1..300}; do kill -0 "$pid" 2>/dev/null || break; sleep 0.2; done
if kill -0 "$pid" 2>/dev/null; then echo "The app did not quit; nothing was changed."; exit 1; fi
rm -rf "$staging/old"
if mv "$bundle" "$staging/old"; then
  if mv "$staging/new" "$bundle"; then echo "Replaced $bundle"
  else echo "The new version could not be moved into place; the old one stays."; mv "$staging/old" "$bundle"; fi
else echo "macOS did not allow replacing $bundle"; fi
[ -e "$bundle" ] && rm -rf "$staging"
[ "$EDMORE_UPDATE_NO_OPEN" = 1 ] || open "$bundle"
`

export class Updater extends EventEmitter {
  constructor({ version, packaged, platform = process.platform, arch = process.arch, exe = process.execPath, dataDir, fetch = globalThis.fetch,
    feed, channel = hackathonChannel, exec = run, launch = spawn, pid = process.pid, stallMs = 60000, cleanupMs = 60000 }) {
    super()
    Object.assign(this, { version, packaged, platform, arch, exe, fetch, channel, exec, launch, pid, stallMs, cleanupMs })
    this.source = feed ?? releasesApi(channel)
    this.downloads = feed ? new URL('.', feed).href : undefined
    this.directory = join(dataDir, 'updates')
    this.settingsPath = join(dataDir, 'update.json')
    this.settings = { autoCheck: true }
    this.state = { version, phase: 'idle', supported: false, reason: '', latest: '', notesUrl: '', percent: 0, size: 0, error: '', autoCheck: true, checkedAt: 0 }
  }

  publish(patch) {
    this.state = { ...this.state, ...patch }
    this.emit('state', this.state)
    return this.state
  }

  async saveSettings(patch) {
    this.settings = { ...this.settings, ...patch }
    for (const key of Object.keys(this.settings)) if (this.settings[key] === undefined) delete this.settings[key]
    await writeFile(this.settingsPath, JSON.stringify(this.settings, null, 2) + '\n')
  }

  // Reads the settings, removes what an earlier update left behind, and returns { from, to, ok } once after an update.
  async init() {
    try { this.settings = { autoCheck: true, ...JSON.parse(await readFile(this.settingsPath, 'utf8')) } }
    catch (error) { if (error.code !== 'ENOENT') console.error(`${this.settingsPath}: ${error.message}`) }
    this.target = await installTarget(this)
    this.publish({ supported: Boolean(this.target.mode), reason: this.target.reason ?? '', autoCheck: this.settings.autoCheck !== false })
    const attempted = this.settings.installing
    const finished = attempted && { ...attempted, ok: !isNewer(attempted.to, this.version) }
    if (attempted) await this.saveSettings({ installing: undefined })
    // Until the update is in, its verified download stays, so the next try does not load it again.
    if (finished?.ok) {
      await this.removeDownloads()
      // Windows opens the app before the installer has ended, and a running .exe cannot be deleted: once more later.
      if (existsSync(this.directory)) setTimeout(() => { if (!this.busy && this.state.phase !== 'ready') void this.removeDownloads() }, this.cleanupMs).unref()
    }
    if (this.target.staging && existsSync(this.target.bundle)) await rm(this.target.staging, { recursive: true, force: true }).catch(() => {})
    return finished
  }

  removeDownloads() { return rm(this.directory, { recursive: true, force: true }).catch(() => {}) }

  async setAutoCheck(value) {
    await this.saveSettings({ autoCheck: value === true })
    return this.publish({ autoCheck: value === true })
  }

  // "Later" for one version: it stays visible in the panel, but does not ask again by itself.
  dismiss() { return this.saveSettings({ dismissed: this.state.latest }) }
  get dismissed() { return this.settings.dismissed === this.state.latest }

  get busy() { return ['checking', 'downloading', 'preparing', 'installing'].includes(this.state.phase) }

  // An automatic check that fails says nothing (no network is normal at a microscope); a manual one shows why.
  async check({ manual = false } = {}) {
    if (this.busy || this.state.phase === 'ready' || !this.target?.mode) return this.state
    this.publish({ phase: 'checking', error: '' })
    try {
      const response = await this.fetch(this.source, { headers: { Accept: 'application/vnd.github+json' }, cache: 'no-store', signal: AbortSignal.timeout(20000) })
      if (response.status === 403 || response.status === 429) throw new UpdateError('updateRateLimited', `HTTP ${response.status}`)
      if (!response.ok) throw new UpdateError('updateNoConnection', `HTTP ${response.status}`)
      const found = newestRelease(await response.json(), this.version, this.channel)
      if (!found) { this.asset = undefined; await this.removeDownloads(); return this.publish({ phase: 'current', latest: '', checkedAt: Date.now() }) }
      const { version: latest, release } = found
      this.asset = pickAsset(release, this.platform, this.arch, this.channel, this.downloads)
      return this.publish({ phase: 'available', latest, size: this.asset?.size ?? 0, notesUrl: `${releasesPage(this.channel)}/tag/${release.tag_name}`,
        error: this.asset ? '' : 'updateNoInstaller', checkedAt: Date.now() })
    } catch (error) {
      console.error(`Update check: ${error.message}`)
      const known = this.asset ? 'available' : 'idle'      // a version found earlier stays on offer
      return this.publish({ phase: known, error: manual ? error.key ?? 'updateNoConnection' : '' })
    }
  }

  cancel() { this.abort?.abort(new UpdateError('updateCancelled')) }

  async download() {
    const asset = this.asset
    if (this.busy || !asset) return this.state
    const file = join(this.directory, asset.name), part = `${file}.part`
    const abort = this.abort = new AbortController()
    let stall
    const alive = () => { clearTimeout(stall); stall = setTimeout(() => abort.abort(new UpdateError('updateNoConnection', 'the download stalled')), this.stallMs) }
    this.publish({ phase: 'downloading', percent: 0, error: '' })
    try {
      await mkdir(this.directory, { recursive: true })
      for (const name of await readdir(this.directory)) if (name !== asset.name) await rm(join(this.directory, name), { recursive: true, force: true })
      if (!(existsSync(file) && (await stat(file)).size === asset.size && await fileSha256(file) === asset.sha256)) {
        alive()
        const response = await this.fetch(asset.url, { signal: abort.signal })
        if (!response.ok || !response.body) throw new UpdateError('updateNoConnection', `HTTP ${response.status}`)
        const hash = createHash('sha256'), handle = await open(part, 'w')
        let received = 0
        try {
          for await (const chunk of response.body) {
            abort.signal.throwIfAborted()
            alive()
            received += chunk.length
            if (received > asset.size) throw new UpdateError('updateDamaged', 'larger than the published size')
            hash.update(chunk)
            await handle.write(chunk)
            const percent = Math.floor(received / asset.size * 100)
            if (percent !== this.state.percent) this.publish({ percent })
          }
        } finally { await handle.close() }
        const sha256 = hash.digest('hex')
        if (received !== asset.size || sha256 !== asset.sha256) throw new UpdateError('updateDamaged', `${received} of ${asset.size} bytes, sha256 ${sha256}`)
        await rename(part, file)
      }
      this.file = file
      return this.publish({ phase: 'ready', percent: 100 })
    } catch (error) {
      await rm(part, { force: true }).catch(() => {})
      const cause = abort.signal.aborted && abort.signal.reason instanceof UpdateError ? abort.signal.reason : error
      console.error(`Update download: ${cause.message}`)
      return this.publish({ phase: 'available', error: cause.key === 'updateCancelled' ? '' : cause.key ?? (cause.code === 'ENOSPC' ? 'updateDiskFull' : 'updateNoConnection') })
    } finally { clearTimeout(stall); this.abort = undefined }
  }

  // Everything that can fail while the app still runs. Returns the last step, to be called once the app has stopped its
  // own processes and is about to quit.
  async prepare() {
    if (this.state.phase !== 'ready') throw new UpdateError('updateNotReady')
    this.publish({ phase: 'preparing', error: '' })
    try {
      // The file waited on the disk since its download: check it again.
      if (await fileSha256(this.file) !== this.asset.sha256) { await rm(this.file, { force: true }); throw new UpdateError('updateDamaged') }
      if (this.target.mode === 'mac') await this.stageMac()
    } catch (error) { this.failed(error); throw error }
    return async () => {
      await this.saveSettings({ installing: { from: this.version, to: this.state.latest } })
      this.publish({ phase: 'installing' })
      if (this.target.mode === 'mac') await this.startMac()
      else await this.start(this.file, ['/S', '--updated', '--force-run'], 'ignore')     // silent, then opens the app (electron-builder's NSIS switches)
    }
  }

  async stageMac() {
    const { staging } = this.target, mount = await mkdtemp(join(tmpdir(), 'mh3-update-'))
    await rm(staging, { recursive: true, force: true })
    await this.exec('/usr/bin/hdiutil', ['attach', this.file, '-nobrowse', '-readonly', '-noautoopen', '-mountpoint', mount])
    try {
      const name = (await readdir(mount)).find(entry => entry.endsWith('.app'))
      if (!name) throw new UpdateError('updateDamaged', 'no app in the dmg')
      const source = join(mount, name)
      const read = async key => (await this.exec('/usr/bin/plutil', ['-extract', key, 'raw', join(source, 'Contents', 'Info.plist')])).trim()
      const id = await read('CFBundleIdentifier'), version = await read('CFBundleShortVersionString')
      if (id !== this.channel.bundleId || version !== this.state.latest) throw new UpdateError('updateDamaged', `the dmg holds ${id} ${version}`)
      await mkdir(staging)
      // Not named .app here, so macOS does not register it as a second installed copy.
      await this.exec('/usr/bin/ditto', [source, join(staging, 'new')])
    } catch (error) { await rm(staging, { recursive: true, force: true }); throw error }
    finally {
      await this.exec('/usr/bin/hdiutil', ['detach', mount, '-force']).catch(error => console.error(error.message))
      await rm(mount, { recursive: true, force: true }).catch(() => {})
    }
  }

  async startMac() {
    const script = join(this.directory, 'swap.sh')
    await writeFile(script, macSwapScript, { mode: 0o700 })
    const log = await open(join(dirname(this.directory), 'update.log'), 'w')
    try { await this.start('/bin/bash', [script, String(this.pid), this.target.bundle, this.target.staging], log.fd) }
    finally { await log.close() }
  }

  // Resolves once the process exists; it lives on after this app.
  start(command, args, output) {
    return new Promise((resolve, reject) => {
      const child = this.launch(command, args, { detached: true, stdio: ['ignore', output, output] })
      child.once('error', reject)
      child.once('spawn', () => { child.unref(); resolve() })
    })
  }

  // The app keeps running on the old version; the verified download stays for another try.
  failed(error) {
    console.error(`Update: ${error.message}`)
    void this.saveSettings({ installing: undefined }).catch(() => {})
    const key = error.key ?? (error.code === 'ENOSPC' || /No space left/i.test(error.message) ? 'updateDiskFull' : 'updateInstallFailed')
    return this.publish({ phase: key === 'updateDamaged' ? 'available' : 'ready', error: key })
  }
}
