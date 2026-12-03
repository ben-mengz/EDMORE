import { test } from 'node:test'
import assert from 'node:assert/strict'
import { createServer } from 'node:http'
import { mkdtemp, mkdir, rm, readFile, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { Accounts } from '../src/store.mjs'
import { startAuthGateway, loadShared } from '../src/index.mjs'
import { modelProviders } from '@edmore/plugin-claude'

test('Claude models share one proxied Anthropic route and keep the shared key in the gateway', { timeout: 120_000 }, async () => {
  const home = await mkdtemp(join(tmpdir(), 'edmore-claude-'))
  const upstreamRequests = []
  const upstream = createServer(async (req, res) => {
    let body = ''
    for await (const chunk of req) body += chunk
    upstreamRequests.push({ url: req.url, headers: req.headers, body: JSON.parse(body) })
    res.writeHead(200, { 'content-type': 'application/json' })
    res.end(JSON.stringify({ id: 'msg_test', type: 'message', role: 'assistant', content: [], stop_reason: 'end_turn' }))
  })
  await new Promise(ok => upstream.listen(0, '127.0.0.1', ok))
  const accounts = new Accounts(join(home, 'auth/accounts.json'))
  for (const username of ['admin', 'alice']) await accounts.change(s => s.create(username, 'long-test-password', username === 'admin'))
  const claude = id => ({ ...modelProviders.find(p => p.id === id), baseURL: `http://127.0.0.1:${upstream.address().port}`, key: 'shared-claude-secret' })
  let gateway
  try {
    gateway = await startAuthGateway({ home, workspace: join(home, 'workspaces'), root: resolve('.'), port: 0, host: '127.0.0.1', shared: [
      { id: 'llm3-hu', displayName: 'HU LLM', model: 'llm3', baseURL: 'http://127.0.0.1:1/v1', key: 'shared-hu-secret' },
      claude('claude-sonnet-5-5'), claude('claude-haiku-5-5'),
    ] })
    const worker = await gateway.workers.get('alice')
    const profiles = JSON.parse(await readFile(join(home, 'auth/users/alice/edmore/llm-providers.json'), 'utf8')).profiles
    const sonnet = profiles.find(p => p.id === 'claude-sonnet-5-5')
    assert.deepEqual(sonnet, { id: 'claude-sonnet-5-5', displayName: 'Claude Sonnet 5.5', model: 'claude-sonnet-5-5', contextWindow: 1000000, baseURL: `${gateway.workers.modelUrl}/anthropic`, api: 'anthropic-messages', route: 'anthropic', apiKeyEnv: 'EDMORE_MODEL_PROXY_KEY' })
    assert.equal(profiles.find(p => p.id === 'claude-haiku-5-5').baseURL, sonnet.baseURL)
    const credentials = await readFile(join(home, 'auth/users/alice/edmore/.credentials.yaml'), 'utf8')
    assert.ok(credentials.includes(worker.token))
    assert.ok(!credentials.includes('shared-claude-secret'))

    const messages = (model, headers = { 'x-api-key': worker.token }, path = '/anthropic/v1/messages') => fetch(gateway.workers.modelUrl + path, {
      method: 'POST', headers: { 'content-type': 'application/json', 'anthropic-version': '2023-06-01', ...headers }, body: JSON.stringify({ model, max_tokens: 16, messages: [] }),
    })
    assert.equal((await messages('claude-sonnet-5-5')).status, 200)
    assert.equal(upstreamRequests.length, 1)
    assert.equal(upstreamRequests[0].url, '/v1/messages')
    assert.equal(upstreamRequests[0].headers['x-api-key'], 'shared-claude-secret')
    assert.equal(upstreamRequests[0].headers['anthropic-version'], '2023-06-01')
    assert.equal(upstreamRequests[0].body.model, 'claude-sonnet-5-5')
    // Unconfigured models, other users' tokens and protocol mixups never reach Anthropic.
    assert.equal((await messages('claude-opus-5-5')).status, 400)
    assert.equal((await messages('claude-sonnet-5-5', { 'x-api-key': 'not-a-worker' })).status, 403)
    assert.equal((await messages('llm3', { authorization: `Bearer ${worker.token}` }, '/llm3-hu/v1/messages')).status, 403)
    assert.equal((await messages('claude-sonnet-5-5', { authorization: `Bearer ${worker.token}` }, '/claude-sonnet-5-5/v1/chat/completions')).status, 403)
    assert.equal(upstreamRequests.length, 1)

    await gateway.workers.setPlugin('alice', 'edmore-model-claude-sonnet-5-5', false)
    const restarted = { 'x-api-key': (await gateway.workers.get('alice')).token }
    assert.equal((await messages('claude-sonnet-5-5', restarted)).status, 403)
    assert.equal((await messages('claude-haiku-5-5', restarted)).status, 200)
    assert.equal(upstreamRequests.at(-1).body.model, 'claude-haiku-5-5')
  } finally {
    await gateway?.close()
    await new Promise(ok => upstream.close(ok))
    await rm(home, { recursive: true, force: true })
  }
})

test('an administrator row enables a Claude model on top of the plugin defaults', async () => {
  const home = await mkdtemp(join(tmpdir(), 'edmore-claude-admin-'))
  try {
    await mkdir(join(home, 'edmore'), { recursive: true })
    await writeFile(join(home, 'edmore/llm-providers.json'), JSON.stringify({ profiles: [
      { id: 'bonsai-local', displayName: 'Bonsai', model: 'bonsai', baseURL: 'http://127.0.0.1:1/v1', apiKeyEnv: 'EDMORE_BONSAI_API_KEY' },
      { id: 'claude-sonnet-5-5' },
    ] }))
    await writeFile(join(home, 'edmore/.credentials.yaml'), 'refs:\n  EDMORE_HU_LLM_API_KEY: hu-test\n  EDMORE_BONSAI_API_KEY: bonsai-test\n  ANTHROPIC_API_KEY: claude-test\n')
    const shared = await loadShared(home)
    assert.deepEqual(shared.filter(p => p.id.startsWith('claude-')).map(p => [p.id, p.api, p.route, p.baseURL, p.key]),
      [['claude-sonnet-5-5', 'anthropic-messages', 'anthropic', 'https://api.anthropic.com', 'claude-test']])
  } finally { await rm(home, { recursive: true, force: true }) }
})
