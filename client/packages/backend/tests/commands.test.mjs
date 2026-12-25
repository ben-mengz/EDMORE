import { test } from 'node:test'
import assert from 'node:assert/strict'
import { runCommand } from '../src/commands.ts'
import { projectUiEvents } from '../src/views.ts'

function fixture(execute) {
  const events = [], agent = { id: 'agent' }
  const commands = { find: (_agent, name) => name === 'talk' ? { name } : undefined, execute }
  const hub = { append: async event => { events.push({ ...event, event_id: String(events.length), cursor: events.length }) } }
  const run = line => runCommand({ get: name => name === 'commands' ? commands : undefined }, hub, async () => agent, 's1', line, new AbortController().signal)
  return { events, run, agent }
}

test('a registered command runs and shows its answer in the conversation', async () => {
  const calls = []
  const f = fixture(async (agent, line) => { calls.push([agent.id, line]); return { commandId: '1', result: { kind: 'success', text: 'Listening' } } })
  assert.deepEqual(await f.run('/talk now'), { handled: true, kind: 'success', text: 'Listening' })
  assert.deepEqual(calls, [['agent', '/talk now']])
  const shown = f.events.flatMap(projectUiEvents)
  assert.deepEqual(shown.filter(event => event.type.startsWith('edmore.ui.conversation')).map(event => event.payload.text), ['/talk now', 'Listening'])
  assert.ok(f.events.every(event => event.session_id === 's1'))
})

test('the slash key of a Chinese input method starts a command as well', async () => {
  const calls = []
  const f = fixture(async (_agent, line) => { calls.push(line); return { commandId: '1', result: { kind: 'success' } } })
  for (const typed of ['\\talk', '、talk', '／talk on']) assert.equal((await f.run(typed)).handled, true)
  assert.deepEqual(calls, ['/talk', '/talk', '/talk on'])
  assert.deepEqual(await f.run('\\alpha is an angle'), { handled: false })
})

test('an unknown command and ordinary text are left to the model', async () => {
  const f = fixture(async () => { throw new Error('must not run') })
  assert.deepEqual(await f.run('/unknown thing'), { handled: false })
  assert.deepEqual(await f.run('/Users/me/data is my folder'), { handled: false })
  assert.equal(f.events.length, 0)
})

test('a failing command reports its error in the conversation', async () => {
  const f = fixture(async () => { throw new Error('No microphone') })
  assert.deepEqual(await f.run('/talk'), { handled: true, kind: 'error', text: 'No microphone' })
  assert.equal(f.events.flatMap(projectUiEvents).at(-1).payload.status, 'failed')
})
