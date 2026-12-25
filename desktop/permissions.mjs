// macOS lets an app control other programs, record the screen and listen to the microphone only after the user has
// allowed it in System Settings. Plugins run inside this app, so the permission belongs to the app. The control panel
// shows the state (Settings, Permissions) and the app reminds the user when an installed plugin needs a missing one.
const pages = { accessibility: 'Privacy_Accessibility', screen: 'Privacy_ScreenCapture', microphone: 'Privacy_Microphone' }
export const permissionIds = Object.keys(pages)

// A plugin names what it needs in its package.json: "edmore": { "permissions": ["accessibility", "screen", "microphone"] }
export function pluginPermissions(manifest) {
  const asked = manifest?.edmore?.permissions
  return Array.isArray(asked) ? permissionIds.filter(id => asked.includes(id)) : []
}

/** `system` is Electron's systemPreferences; `capture` makes macOS list the app under Screen Recording. */
export class Permissions {
  constructor({ platform = process.platform, system, open, capture }) { Object.assign(this, { supported: platform === 'darwin', system, open, capture }) }

  granted(id) {
    if (!this.supported) return true
    return id === 'accessibility' ? this.system.isTrustedAccessibilityClient(false) : this.system.getMediaAccessStatus(id) === 'granted'
  }

  /** `needed`: what the installed plugins ask for, as [{ name, permissions }]. */
  state(needed = []) {
    return { supported: this.supported, rows: permissionIds.map(id => ({ id, granted: this.granted(id),
      plugins: needed.filter(row => row.permissions.includes(id)).map(row => row.name) })) }
  }

  missing(needed) { return this.state(needed).rows.filter(row => !row.granted && row.plugins.length) }

  /** Lets macOS ask, then opens the page in System Settings where the user switches it on. */
  async request(id) {
    if (!this.supported || !permissionIds.includes(id)) throw new Error('Unknown permission')
    if (id === 'accessibility') this.system.isTrustedAccessibilityClient(true)
    if (id === 'screen') await this.capture().catch(() => {})
    // macOS asks for the microphone once; the answer is all it takes then.
    if (id === 'microphone' && this.system.getMediaAccessStatus(id) === 'not-determined') { await this.system.askForMediaAccess(id); return }
    if (!this.granted(id)) await this.open(`x-apple.systempreferences:com.apple.preference.security?${pages[id]}`)
  }
}
