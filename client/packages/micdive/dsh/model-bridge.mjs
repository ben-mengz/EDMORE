/**
 * Lets the voice process use the model chosen in dsh: a small OpenAI-compatible endpoint on 127.0.0.1 with a random
 * token. Keys and accounts stay in dsh.
 */
import { createHash, randomBytes, randomUUID, timingSafeEqual } from 'node:crypto'
import { createServer } from 'node:http'

const BODY_LIMIT = 64 * 1024 * 1024
const REMEMBERED_IMAGES = 400

/** `data:image/jpeg;base64,...` as bytes. */
export function decodeImage(url) {
  const match = /^data:(image\/[a-z]+);base64,(.*)$/s.exec(url)
  if (!match) throw new Error('images must be data URLs')
  return { mediaType: match[1], data: Buffer.from(match[2], 'base64') }
}

/** OpenAI messages in the vocabulary of dsh. `saveImage` stores a screenshot and returns its reference. */
export async function toRequest(messages, { provider, model }, saveImage) {
  const system = []
  const result = []
  for (const { role, content } of messages) {
    const parts = typeof content === 'string' ? [{ type: 'text', text: content }] : content ?? []
    if (role === 'system') {
      system.push(...parts.map((part) => part.text))
      continue
    }
    const blocks = await Promise.all(parts.map(async (part) => part.type === 'image_url'
      ? { type: 'image', attachment: await saveImage(part.image_url.url) }
      : { type: 'text', text: part.text }))
    result.push(role === 'assistant'
      ? { id: randomUUID(), role, content: blocks, source: { kind: 'model', provider, model } }
      : { role: 'user', content: blocks })
  }
  return { system: system.join('\n\n'), messages: result }
}

async function readJson(request) {
  const chunks = []
  let size = 0
  for await (const chunk of request) {
    size += chunk.length
    if (size > BODY_LIMIT) throw new Error('request too large')
    chunks.push(chunk)
  }
  return JSON.parse(Buffer.concat(chunks).toString('utf8'))
}

/**
 * @param ctx plugin context with `llm` and `attachments`
 * @param route provider and model of the session that started voice control
 */
export async function startModelBridge(ctx, route) {
  const token = randomBytes(24).toString('base64url')
  const expected = Buffer.from(`Bearer ${token}`)
  const saved = new Map()

  function saveImage(url) {
    const key = createHash('sha256').update(url).digest('base64')
    if (!saved.has(key)) {
      const pending = Promise.resolve(ctx.attachments.saveImage(decodeImage(url)))
      pending.catch(() => saved.delete(key))
      saved.set(key, pending)
      if (saved.size > REMEMBERED_IMAGES) saved.delete(saved.keys().next().value)
    }
    return saved.get(key)
  }

  async function* complete(body, signal) {
    const { system, messages } = await toRequest(body.messages, route, saveImage)
    // The least thinking the model offers: a click must not wait for it.
    const call = await ctx.llm.prepareCall({ ...route, maxTokens: body.max_tokens }, signal, (config, info) => {
      const least = info?.reasoning?.efforts?.[0]?.id
      return least === undefined ? config : { ...config, reasoningEffort: least }
    })
    for await (const chunk of call.stream({ ...call.config, system, messages, signal })) {
      if (chunk.type === 'text-delta') yield chunk.text
      else if (chunk.type === 'finish' && chunk.reason.failure) throw new Error(chunk.reason.failure.message)
    }
  }

  const server = createServer(async (request, response) => {
    const given = Buffer.from(request.headers.authorization ?? '')
    if (given.length !== expected.length || !timingSafeEqual(given, expected)) return response.writeHead(401).end()
    if (request.method !== 'POST' || request.url !== '/v1/chat/completions') return response.writeHead(404).end()
    const abort = new AbortController()
    response.on('close', () => abort.abort())
    try {
      const body = await readJson(request)
      if (body.stream) {
        for await (const content of complete(body, abort.signal)) {
          if (!response.headersSent) response.writeHead(200, { 'content-type': 'text/event-stream' })
          response.write(`data: ${JSON.stringify({ choices: [{ index: 0, delta: { content } }] })}\n\n`)
        }
        if (!response.headersSent) response.writeHead(200, { 'content-type': 'text/event-stream' })
        response.end('data: [DONE]\n\n')
      } else {
        let content = ''
        for await (const text of complete(body, abort.signal)) content += text
        response.writeHead(200, { 'content-type': 'application/json' })
        response.end(JSON.stringify({ choices: [{ index: 0, message: { role: 'assistant', content } }] }))
      }
    } catch (error) {
      if (response.destroyed) return
      const message = error instanceof Error ? error.message : String(error)
      if (response.headersSent) return response.end(`data: ${JSON.stringify({ error: { message } })}\n\n`)
      response.writeHead(500, { 'content-type': 'application/json' })
      response.end(JSON.stringify({ error: { message } }))
    }
  })
  await new Promise((resolve, reject) => {
    server.once('error', reject)
    server.listen(0, '127.0.0.1', resolve)
  })
  return {
    url: `http://127.0.0.1:${server.address().port}/v1`,
    token,
    close() {
      server.close()
      server.closeAllConnections()
    },
  }
}
