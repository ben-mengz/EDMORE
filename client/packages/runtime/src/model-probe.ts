/**
 * Tests an OpenAI-compatible chat completions endpoint before the user turns on
 * options that only some servers support: tool calls, image input, and the
 * different ways servers switch thinking on.
 */

/** The thinking switches the assistant can send, as pi-ai's `thinkingFormat` names them. */
export const THINKING_FORMATS = {
  openai: { label: 'reasoning_effort (OpenAI style)', on: { reasoning_effort: 'medium' }, off: {} },
  qwen: { label: 'enable_thinking (Qwen / DashScope style)', on: { enable_thinking: true }, off: { enable_thinking: false } },
  'qwen-chat-template': {
    label: 'chat_template_kwargs.enable_thinking (vLLM / SGLang)',
    on: { chat_template_kwargs: { enable_thinking: true } },
    off: { chat_template_kwargs: { enable_thinking: false } },
  },
  deepseek: { label: 'thinking.type (DeepSeek style)', on: { thinking: { type: 'enabled' } }, off: { thinking: { type: 'disabled' } } },
} as const

export type ThinkingFormat = keyof typeof THINKING_FORMATS

export function isThinkingFormat(value: unknown): value is ThinkingFormat {
  return typeof value === 'string' && Object.hasOwn(THINKING_FORMATS, value)
}

export interface ProbeCheck { ok: boolean; detail: string }

export interface ModelProbe {
  baseURL: string
  model: string
  at: string
  text: ProbeCheck
  tools: ProbeCheck
  image: ProbeCheck
  /** The model reasons without being asked; no switch is needed to see its thinking. */
  alwaysThinks: boolean
  thinking: Array<{ format: ThinkingFormat; label: string } & ProbeCheck>
}

// A 32x32 red square.
const RED_PNG = 'iVBORw0KGgoAAAANSUhEUgAAACAAAAAgCAIAAAD8GO2jAAAAJ0lEQVR42u3NsQkAAAjAsP7/tF7hIASyp6lTCQQCgUAgEAgEgi/BAjLD/C5w/SM9AAAAAElFTkSuQmCC'
const QUESTION = 'A train leaves at 09:47 and arrives at 11:12. How many minutes is the trip? Answer with the number only.'

interface Reply { status: number; body: Record<string, unknown>; error?: string }

type Post = (body: Record<string, unknown>) => Promise<Reply>

function endpoint(baseURL: string): string {
  return `${baseURL.replace(/\/+$/, '')}/chat/completions`
}

function poster(baseURL: string, apiKey: string | undefined, timeoutMs: number): Post {
  return async (body) => {
    try {
      const response = await fetch(endpoint(baseURL), {
        method: 'POST',
        headers: { 'content-type': 'application/json', ...apiKey ? { authorization: `Bearer ${apiKey}` } : {} },
        body: JSON.stringify(body),
        signal: AbortSignal.timeout(timeoutMs),
      })
      const text = await response.text()
      let parsed: Record<string, unknown> = {}
      try { parsed = JSON.parse(text) as Record<string, unknown> } catch {}
      if (!response.ok) {
        const error = (parsed.error as { message?: string } | undefined)?.message ?? (text.slice(0, 200) || response.statusText)
        return { status: response.status, body: parsed, error: `HTTP ${response.status}: ${error}` }
      }
      return { status: response.status, body: parsed }
    } catch (error) {
      const message = error instanceof Error ? (error.name === 'TimeoutError' ? `no answer within ${timeoutMs / 1000} s` : error.message) : String(error)
      return { status: 0, body: {}, error: message }
    }
  }
}

function message(reply: Reply): Record<string, unknown> {
  const choices = reply.body.choices as Array<{ message?: Record<string, unknown> }> | undefined
  return choices?.[0]?.message ?? {}
}

function content(reply: Reply): string {
  const value = message(reply).content
  return typeof value === 'string' ? value : ''
}

/** Reasoning the reply carries, in any of the fields servers use, or a <think> block. */
export function reasoningOf(reply: Reply): string {
  const m = message(reply)
  for (const field of ['reasoning_content', 'reasoning', 'reasoning_text']) {
    const value = m[field]
    if (typeof value === 'string' && value.trim()) return value
  }
  const think = /<think>([\s\S]*?)(<\/think>|$)/.exec(content(reply))
  if (think?.[1]?.trim()) return think[1]
  const tokens = (reply.body.usage as { completion_tokens_details?: { reasoning_tokens?: number } } | undefined)?.completion_tokens_details?.reasoning_tokens
  return typeof tokens === 'number' && tokens > 0 ? `(${tokens} hidden reasoning tokens)` : ''
}

const short = (text: string) => text.replace(/\s+/g, ' ').trim().slice(0, 80)

/** The model ids an endpoint serves (GET <baseURL>/models), sorted; an error names what went wrong. */
export async function listModels(input: { baseURL: string; apiKey?: string; timeoutMs?: number }): Promise<string[]> {
  const timeoutMs = input.timeoutMs ?? 15000
  let response: Response
  try {
    response = await fetch(`${input.baseURL.replace(/\/+$/, '')}/models`, {
      headers: input.apiKey ? { authorization: `Bearer ${input.apiKey}` } : {},
      signal: AbortSignal.timeout(timeoutMs),
    })
  } catch (error) {
    throw new Error(error instanceof Error && error.name === 'TimeoutError' ? `no answer within ${timeoutMs / 1000} s` : error instanceof Error ? error.message : String(error))
  }
  const text = await response.text()
  let parsed: { data?: unknown; models?: unknown; error?: { message?: string } } = {}
  try { parsed = JSON.parse(text) } catch {}
  if (!response.ok) throw new Error(`HTTP ${response.status}: ${parsed.error?.message ?? (text.slice(0, 200) || response.statusText)}`)
  // OpenAI style { data: [{ id }] }; Ollama's native list is { models: [{ name }] }.
  const rows = Array.isArray(parsed.data) ? parsed.data : Array.isArray(parsed.models) ? parsed.models : []
  const ids = rows.map(row => typeof row === 'string' ? row : (row as { id?: unknown; name?: unknown })?.id ?? (row as { name?: unknown })?.name)
    .filter((id): id is string => typeof id === 'string' && id.length > 0)
  return [...new Set(ids)].sort((a, b) => a.localeCompare(b))
}

export async function probeModel(input: { baseURL: string; model: string; apiKey?: string; timeoutMs?: number }): Promise<ModelProbe> {
  const post = poster(input.baseURL, input.apiKey, input.timeoutMs ?? 90_000)
  const ask = (extra: Record<string, unknown> = {}, messages: unknown[] = [{ role: 'user', content: QUESTION }]) =>
    post({ model: input.model, messages, max_tokens: 2048, ...extra })
  const result: ModelProbe = {
    baseURL: input.baseURL, model: input.model, at: new Date().toISOString(),
    text: { ok: false, detail: '' }, tools: { ok: false, detail: 'not tested' }, image: { ok: false, detail: 'not tested' },
    alwaysThinks: false, thinking: [],
  }

  const plain = await ask()
  if (plain.error) {
    result.text = { ok: false, detail: plain.error }
    return result
  }
  result.text = { ok: true, detail: `answered "${short(content(plain).replace(/<think>[\s\S]*?<\/think>/, ''))}"` }
  result.alwaysThinks = reasoningOf(plain) !== ''

  const [tools, image] = await Promise.all([
    post({
      model: input.model,
      max_tokens: 1024,
      messages: [{ role: 'user', content: 'What is the temperature in Berlin right now? Use the tool.' }],
      tools: [{
        type: 'function',
        function: {
          name: 'get_temperature',
          description: 'Current air temperature in a city, in degrees Celsius.',
          parameters: { type: 'object', properties: { city: { type: 'string' } }, required: ['city'] },
        },
      }],
      tool_choice: 'auto',
    }),
    ask({}, [{
      role: 'user',
      content: [
        { type: 'text', text: 'What colour is this picture? Answer with one word.' },
        { type: 'image_url', image_url: { url: `data:image/png;base64,${RED_PNG}` } },
      ],
    }]),
  ])
  if (tools.error) result.tools = { ok: false, detail: tools.error }
  else {
    const calls = message(tools).tool_calls as Array<{ function?: { name?: string; arguments?: string } }> | undefined
    const call = calls?.[0]?.function
    result.tools = call?.name === 'get_temperature'
      ? { ok: true, detail: `called get_temperature(${call.arguments ?? ''})` }
      : { ok: false, detail: `no tool call; answered "${short(content(tools))}"` }
  }
  if (image.error) result.image = { ok: false, detail: image.error }
  else {
    const answer = content(image).replace(/<think>[\s\S]*?<\/think>/, '')
    result.image = /red|rot|红/i.test(answer)
      ? { ok: true, detail: `saw a red picture ("${short(answer)}")` }
      : { ok: false, detail: `did not see the picture; answered "${short(answer)}"` }
  }

  result.thinking = await Promise.all(Object.entries(THINKING_FORMATS).map(async ([format, spec]) => {
    const label = spec.label
    const on = await ask(spec.on)
    if (on.error) return { format: format as ThinkingFormat, label, ok: false, detail: on.error }
    if (!reasoningOf(on)) return { format: format as ThinkingFormat, label, ok: false, detail: 'accepted, but no thinking came back' }
    if (result.alwaysThinks) {
      const off = await ask(spec.off)
      if (off.error || reasoningOf(off)) return { format: format as ThinkingFormat, label, ok: false, detail: 'cannot switch thinking off this way' }
    }
    return { format: format as ThinkingFormat, label, ok: true, detail: `thinking came back (${reasoningOf(on).length} characters)` }
  }))
  return result
}

/** A probe result read back from a saved profile, or undefined when it is not one. */
export function parseProbe(value: unknown): ModelProbe | undefined {
  if (typeof value !== 'object' || value === null) return undefined
  const probe = value as Partial<ModelProbe>
  if (typeof probe.baseURL !== 'string' || typeof probe.model !== 'string' || typeof probe.at !== 'string') return undefined
  const check = (c: unknown): ProbeCheck => ({ ok: (c as ProbeCheck | undefined)?.ok === true, detail: String((c as ProbeCheck | undefined)?.detail ?? '') })
  return {
    baseURL: probe.baseURL, model: probe.model, at: probe.at,
    text: check(probe.text), tools: check(probe.tools), image: check(probe.image),
    alwaysThinks: probe.alwaysThinks === true,
    thinking: (Array.isArray(probe.thinking) ? probe.thinking : []).flatMap(row => isThinkingFormat(row?.format)
      ? [{ format: row.format, label: THINKING_FORMATS[row.format].label, ...check(row) }]
      : []),
  }
}
