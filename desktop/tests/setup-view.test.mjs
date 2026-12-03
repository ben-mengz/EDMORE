import test from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { en, zh } from '../locale.mjs'

const keys = ['setupTitle', 'setupBody', 'setupStep_prepare', 'setupStep_harness', 'setupStep_python', 'setupStep_packages', 'setupStep_finish', 'setupStep_done',
  'setupFailedTitle', 'setupNetworkError', 'setupGenericError', 'setupRetry', 'setupQuit', 'setupDetails']

test('every setup string exists in English and Chinese', () => {
  for (const key of keys) { assert.ok(en[key], key); assert.ok(zh[key], key) }
})

test('the setup page loads only local scripts and styles', async () => {
  const html = await readFile(new URL('../renderer/setup.html', import.meta.url), 'utf8')
  assert.match(html, /default-src 'self'/)
  assert.doesNotMatch(html, /https?:\/\//)
})

test('the desktop app and the workspace share one set of design tokens', async () => {
  const [desktop, workspace] = await Promise.all(['../renderer/tokens.css', '../../client/packages/webui/static/tokens.css']
    .map(path => readFile(new URL(path, import.meta.url), 'utf8')))
  assert.equal(desktop, workspace)
})
