import { test } from 'node:test'
import assert from 'node:assert/strict'
import http from 'node:http'
import { listModels, probeModel, parseProbe } from '../src/model-probe.ts'

// A server that thinks only through chat_template_kwargs, reads images and calls tools.
function server(handler) {
  return new Promise(resolve => {
    const s = http.createServer((req, res) => {
      let body = ''
      req.on('data', c => body += c)
      req.on('end', () => {
        const reply = handler(JSON.parse(body), req)
        res.writeHead(reply.status ?? 200, { 'content-type': 'application/json' })
        res.end(JSON.stringify(reply.body))
      })
    }).listen(0, '127.0.0.1', () => resolve(s))
  })
}

test('a probe reports what the endpoint supports', async () => {
  let auth
  const s = await server((b, req) => {
    auth = req.headers.authorization
    if (b.reasoning_effort) return { status: 400, body: { error: { message: 'unknown field' } } }
    const message = { role: 'assistant', content: Array.isArray(b.messages[0].content) ? 'Red.' : '85' }
    if (b.tools) Object.assign(message, { content: null, tool_calls: [{ id: '1', type: 'function', function: { name: 'get_temperature', arguments: '{"city":"Berlin"}' } }] })
    if (b.chat_template_kwargs?.enable_thinking) message.reasoning_content = 'eighty-five'
    return { body: { choices: [{ message }] } }
  })
  try {
    const probe = await probeModel({ baseURL: `http://127.0.0.1:${s.address().port}/v1/`, model: 'm', apiKey: 'k' })
    assert.equal(auth, 'Bearer k')
    assert.equal(probe.text.ok, true)
    assert.equal(probe.tools.ok, true)
    assert.equal(probe.image.ok, true)
    assert.equal(probe.alwaysThinks, false)
    assert.deepEqual(probe.thinking.filter(row => row.ok).map(row => row.format), ['qwen-chat-template'])
    assert.match(probe.thinking.find(row => row.format === 'openai').detail, /HTTP 400: unknown field/)
    assert.deepEqual(parseProbe(JSON.parse(JSON.stringify(probe))), probe)
  } finally { s.close() }
})

test('a model that always thinks needs a switch that turns it off', async () => {
  const s = await server(b => ({ body: { choices: [{ message: { role: 'assistant', content: '<think>hmm</think>85', ...b.tools ? {} : {} } }] } }))
  try {
    const probe = await probeModel({ baseURL: `http://127.0.0.1:${s.address().port}/v1`, model: 'm' })
    assert.equal(probe.alwaysThinks, true)
    assert.equal(probe.tools.ok, false)
    assert.equal(probe.image.ok, false)
    assert.ok(probe.thinking.every(row => !row.ok))
  } finally { s.close() }
})

test('an endpoint that does not answer stops the probe', async () => {
  const s = await server(() => ({ status: 401, body: { error: { message: 'bad key' } } }))
  try {
    const probe = await probeModel({ baseURL: `http://127.0.0.1:${s.address().port}/v1`, model: 'm' })
    assert.equal(probe.text.ok, false)
    assert.match(probe.text.detail, /HTTP 401: bad key/)
    assert.deepEqual(probe.thinking, [])
  } finally { s.close() }
})

test('the endpoint lists its models for the user to pick', async () => {
  let seen
  const s = await new Promise(resolve => {
    const srv = http.createServer((req, res) => {
      seen = { url: req.url, auth: req.headers.authorization }
      res.writeHead(200, { 'content-type': 'application/json' })
      res.end(JSON.stringify({ object: 'list', data: [{ id: 'qwen35' }, { id: 'llm3' }, { id: 'qwen35' }] }))
    }).listen(0, '127.0.0.1', () => resolve(srv))
  })
  try {
    const models = await listModels({ baseURL: `http://127.0.0.1:${s.address().port}/v1/`, apiKey: 'k' })
    assert.deepEqual(models, ['llm3', 'qwen35'])
    assert.deepEqual(seen, { url: '/v1/models', auth: 'Bearer k' })
  } finally { s.close() }
})

test('an endpoint without a model list says why', async () => {
  const s = await new Promise(resolve => {
    const srv = http.createServer((_req, res) => { res.writeHead(404); res.end('not found') }).listen(0, '127.0.0.1', () => resolve(srv))
  })
  try {
    await assert.rejects(listModels({ baseURL: `http://127.0.0.1:${s.address().port}/v1` }), /HTTP 404/)
  } finally { s.close() }
})

test('a sandbox permission failure on Windows says what to do', async () => {
  const { explainToolError } = await import('../src/services.ts')
  const text = explainToolError('Error: SetNamedSecurityInfoW failed (Win32 5): grantWrite(F:\\data\\workspace)')
  assert.match(text, /cannot set permissions on F:\\data\\workspace: give your user full control of that folder/)
  assert.equal(explainToolError('ok'), 'ok')
  assert.match(explainToolError('Error: [object Object]'), /stopped before the tool answered/)
})
