// Physical twin controllers (WebHID) inside the app's windows.
// Chrome shows its own chooser for navigator.hid.requestDevice; Electron shows none and, unless the app handles
// 'select-hid-device', cancels the request, so "Detect controllers" always ended with "No controller selected" and
// getDevices() stayed empty. The twin pages filter by device themselves (controllers/manifest.js), so the app picks
// a device from the already filtered list and grants every device that list offered: a FEI HPC2 is two HID devices
// (left and right panel), and the page opens both once getDevices() returns them.

// FEI HPC2 hand panels (controllers/manifest.js); granted without a Detect click so they reconnect on every start.
export const KNOWN_CONTROLLERS = [{ vendorId: 0x0f3f, productIds: [0x0100, 0x0101] }]

// Only the twin pages on this computer get HID access: the TEM page is a file:// page, the SEM page is served on 127.0.0.1.
export function isLocalOrigin(origin) {
  try {
    const { protocol, hostname } = new URL(origin)
    if (protocol === 'file:') return true
    return (protocol === 'http:' || protocol === 'https:') && ['127.0.0.1', 'localhost', '[::1]'].includes(hostname)
  } catch { return false }
}

const deviceKey = device => `${Number(device?.vendorId)}:${Number(device?.productId)}`
const isKnown = device => KNOWN_CONTROLLERS.some(entry =>
  entry.vendorId === Number(device?.vendorId) && entry.productIds.includes(Number(device?.productId)))

export function hidPolicy() {
  const offered = new Set()
  return {
    // Electron passes the devices matching the page's requestDevice filters.
    choose(origin, deviceList = []) {
      if (!isLocalOrigin(origin) || !deviceList.length) return undefined
      for (const device of deviceList) offered.add(deviceKey(device))
      return (deviceList.find(isKnown) || deviceList[0]).deviceId
    },
    allowDevice(origin, device) { return isLocalOrigin(origin) && (isKnown(device) || offered.has(deviceKey(device))) },
    allowCheck(permission, origin) { return permission !== 'hid' || isLocalOrigin(origin) },
  }
}

// Installs the handlers on a session (session.defaultSession for all app windows).
export function enableHid(session, policy = hidPolicy()) {
  session.on('select-hid-device', (event, details, callback) => {
    event.preventDefault()
    const origin = details.frame?.origin || details.frame?.url || ''
    callback(policy.choose(origin, details.deviceList))
  })
  // Keeps every other permission at Electron's default (granted), as before this handler existed.
  session.setPermissionCheckHandler((webContents, permission, requestingOrigin) => policy.allowCheck(permission, requestingOrigin))
  session.setDevicePermissionHandler(details => details.deviceType === 'hid' && policy.allowDevice(details.origin, details.device))
  return policy
}
