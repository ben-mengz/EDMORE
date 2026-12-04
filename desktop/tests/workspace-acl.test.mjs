import { test } from 'node:test'
import assert from 'node:assert/strict'
import { grantWorkspaceToUser, icaclsGrantArgs, parseUserSid } from '../workspace-acl.mjs'

const SID = 'S-1-5-21-1111111111-2222222222-3333333333-1001'

test('reads the SID from whoami /user /fo csv /nh', () => {
  assert.equal(parseUserSid(`"meng-working\\mengzhao","${SID}"\r\n`), SID)
  assert.equal(parseUserSid('nothing here'), undefined)
})

test('icacls grants full control to the SID, inherited by files and folders, and nothing else', () => {
  assert.deepEqual(icaclsGrantArgs('F:\\data\\workspace', SID), ['F:\\data\\workspace', '/grant', `*${SID}:(OI)(CI)F`])
  assert.throws(() => icaclsGrantArgs('F:\\data\\workspace', 'Everyone'))
  assert.throws(() => icaclsGrantArgs('', SID))
})

test('runs whoami then icacls without a shell, only on Windows, and logs a failure instead of throwing', async () => {
  const calls = []
  const exec = async (file, args, options) => {
    calls.push([file, args, options.shell])
    return { stdout: file === 'whoami' ? `"pc\\user","${SID}"` : 'processed 1 file' }
  }
  assert.equal(await grantWorkspaceToUser('F:\\w', { platform: 'win32', exec }), true)
  assert.deepEqual(calls, [['whoami', ['/user', '/fo', 'csv', '/nh'], undefined], ['icacls', ['F:\\w', '/grant', `*${SID}:(OI)(CI)F`], undefined]])
  assert.equal(await grantWorkspaceToUser('/w', { platform: 'linux', exec: () => { throw new Error('not called') } }), false)
  const logged = []
  assert.equal(await grantWorkspaceToUser('F:\\w', { platform: 'win32', exec: async () => { throw new Error('denied') }, log: m => logged.push(m) }), false)
  assert.match(logged[0], /F:\\w: denied/)
})
