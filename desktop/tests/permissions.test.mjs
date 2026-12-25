import { test } from 'node:test'
import assert from 'node:assert/strict'
import { Permissions, pluginPermissions } from '../permissions.mjs'

function mac(status = {}) {
  const calls = [], states = { accessibility: false, screen: 'denied', microphone: 'not-determined', ...status }
  const system = {
    isTrustedAccessibilityClient: ask => { if (ask) calls.push('ask accessibility'); return states.accessibility },
    getMediaAccessStatus: id => states[id],
    askForMediaAccess: async id => { calls.push(`ask ${id}`); states[id] = 'granted'; return true },
  }
  return { calls, permissions: new Permissions({ platform: 'darwin', system, open: async url => { calls.push(url) }, capture: async () => { calls.push('capture') } }) }
}

test('a plugin names the permissions it needs; anything else in the list is ignored', () => {
  assert.deepEqual(pluginPermissions({ edmore: { permissions: ['microphone', 'accessibility', 'camera'] } }), ['accessibility', 'microphone'])
  assert.deepEqual(pluginPermissions({ edmore: { permissions: 'screen' } }), [])
  assert.deepEqual(pluginPermissions(undefined), [])
})

test('only a missing permission that an installed plugin needs is worth a reminder', () => {
  const { permissions } = mac({ accessibility: true })
  const voice = { name: 'voice', permissions: ['accessibility', 'microphone'] }
  assert.deepEqual(permissions.missing([voice]), [{ id: 'microphone', granted: false, plugins: ['voice'] }])
  assert.deepEqual(permissions.missing([]), [])
  assert.deepEqual(permissions.state([voice]).rows.map(row => [row.id, row.granted]), [['accessibility', true], ['screen', false], ['microphone', false]])
})

test('a request lets macOS ask and opens the matching page; the microphone question needs no page', async () => {
  const { calls, permissions } = mac()
  await permissions.request('microphone')
  assert.deepEqual(calls.splice(0), ['ask microphone'])
  await permissions.request('accessibility')
  assert.deepEqual(calls.splice(0), ['ask accessibility', 'x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility'])
  await permissions.request('screen')
  assert.deepEqual(calls.splice(0), ['capture', 'x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture'])
  await assert.rejects(permissions.request('camera'), /Unknown/)
  const denied = mac({ microphone: 'denied' })
  await denied.permissions.request('microphone')
  assert.match(denied.calls[0], /Privacy_Microphone$/)
})

test('Windows and Linux have no such permissions', () => {
  const permissions = new Permissions({ platform: 'win32' })
  assert.equal(permissions.state([]).supported, false)
  assert.deepEqual(permissions.missing([{ name: 'voice', permissions: ['microphone'] }]), [])
})
