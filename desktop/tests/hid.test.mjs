import { test } from 'node:test'
import assert from 'node:assert/strict'
import { EventEmitter } from 'node:events'
import { enableHid, hidPolicy, isLocalOrigin } from '../hid.mjs'

const left = { deviceId: 'a', vendorId: 0x0f3f, productId: 0x0100 }
const right = { deviceId: 'b', vendorId: 0x0f3f, productId: 0x0101 }
const pad = { deviceId: 'c', vendorId: 0x045e, productId: 0x02ea }

test('only the twin pages on this computer get HID', () => {
  assert.ok(isLocalOrigin('http://127.0.0.1:8766'))
  assert.ok(isLocalOrigin('http://localhost:5173/'))
  assert.ok(!isLocalOrigin('https://example.org'))
  assert.ok(isLocalOrigin('file://'))
  assert.ok(isLocalOrigin('file:///Applications/x/tem-alignment-twin.html'))
  assert.ok(!isLocalOrigin(''))
})

test('Detect picks a controller and grants every offered device', () => {
  const policy = hidPolicy()
  assert.equal(policy.allowDevice('http://127.0.0.1:1', pad), false)
  assert.equal(policy.choose('http://127.0.0.1:1', [pad, right, left]), 'b')
  assert.ok(policy.allowDevice('http://127.0.0.1:1', pad))
  assert.equal(policy.choose('https://example.org', [left]), undefined)
  assert.equal(policy.choose('http://127.0.0.1:1', []), undefined)
})

test('FEI HPC2 panels reconnect without Detect, only for local pages', () => {
  const policy = hidPolicy()
  assert.ok(policy.allowDevice('http://127.0.0.1:1', left) && policy.allowDevice('http://localhost:2', right))
  assert.equal(policy.allowDevice('https://example.org', left), false)
  assert.ok(policy.allowCheck('hid', 'http://127.0.0.1:1'))
  assert.equal(policy.allowCheck('hid', 'https://example.org'), false)
  assert.ok(policy.allowCheck('clipboard-read', 'https://example.org'))
})

test('the session chooser answers instead of cancelling', () => {
  const session = Object.assign(new EventEmitter(), {
    setPermissionCheckHandler(fn) { this.check = fn }, setDevicePermissionHandler(fn) { this.device = fn },
  })
  enableHid(session)
  let prevented = false, chosen = 'unset'
  session.emit('select-hid-device', { preventDefault: () => { prevented = true } },
    { deviceList: [left, right], frame: { origin: 'http://127.0.0.1:8766' } }, id => { chosen = id })
  assert.ok(prevented)
  assert.equal(chosen, 'a')
  assert.ok(session.device({ deviceType: 'hid', origin: 'http://127.0.0.1:8766', device: right }))
  assert.equal(session.device({ deviceType: 'usb', origin: 'http://127.0.0.1:8766', device: right }), false)
  assert.ok(session.check(null, 'hid', 'http://127.0.0.1:8766'))
})
