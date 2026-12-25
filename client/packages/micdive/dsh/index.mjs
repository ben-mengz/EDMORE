/**
 * DeepSeek Harness plugin: starts the MCP server of this package and asks the user before the
 * agent first looks at or operates the desktop in a session. `/talk` starts voice control.
 */
import { existsSync } from 'node:fs'
import { homedir } from 'node:os'
import { delimiter, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import * as McpClient from '@deepseek-ai/dsh-mcp-client'
import z from '@deepseek-ai/schemastery'
import { VoiceControl } from './voice.mjs'

export const name = 'micdive'
export const inject = ['tools']

const SERVER = 'desktop'
const TOOL_PREFIX = `mcp__${SERVER}__`
const STARTUP_LIMIT_MS = 90000
const ROOT = fileURLToPath(new URL('..', import.meta.url))

export const Config = z.object({
  approval: z.union(['session', 'never']).default('session')
    .description('session: ask once per session before the desktop is read or operated. never: do not ask.'),
  tools: z.boolean().default(true).description('Give the agent of the chat the desktop tools. Without them only /talk is there.'),
  coordSpace: z.union(['auto', 'pixel', 'normalized']).default('auto')
    .description('How the model gives positions: pixels of the screenshot, or 0 to 1000. auto: /talk goes by the name of the model, the tools use pixels.'),
  controlTable: z.boolean().default(true).description('List the controls of the window in front.'),
  python: z.string().description('Python (3.11 or later) that uv uses: a version or a path. Default: 3.12, on Linux the system\'s python3.'),
  uv: z.string().description('Path of uv, if it is not found by itself.'),
  toolCallTimeoutMs: z.number().min(1000).default(120000).description('Time limit of one tool call in milliseconds.'),
})

/** Apps started from the Dock or the Start menu do not see the PATH of the shell, so look where uv installs itself. */
export function findUv(env = process.env, platform = process.platform, exists = existsSync) {
  const exe = platform === 'win32' ? 'uv.exe' : 'uv'
  const home = homedir()
  const dirs = [
    ...(env.PATH ?? env.Path ?? '').split(delimiter),
    join(home, '.local', 'bin'),
    join(home, '.cargo', 'bin'),
    ...(platform === 'win32'
      ? [join(env.LOCALAPPDATA ?? join(home, 'AppData', 'Local'), 'Microsoft', 'WinGet', 'Links')]
      : ['/opt/homebrew/bin', '/usr/local/bin']),
  ]
  return dirs.filter(Boolean).map((dir) => join(dir, exe)).find((file) => exists(file))
}

export function serverCommand(config, platform = process.platform, module = 'skydive_agent.mcp_server', requirements = 'requirements.txt') {
  const uv = config.uv || findUv()
  if (!uv) {
    throw new Error('MicDive needs uv to prepare its Python. Install it from https://docs.astral.sh/uv/ and restart dsh.')
  }
  // On Linux the control list needs the system's python3-gi, which only the system's Python can load.
  const python = config.python || (platform === 'linux' && existsSync('/usr/bin/python3') ? '/usr/bin/python3' : '3.12')
  return {
    command: uv,
    args: ['run', '--no-project', '--python', python, '--with-requirements', join(ROOT, 'dsh', requirements),
      'python', '-m', module],
  }
}

/** Qwen3-VL, Gemini and GLM give positions from 0 to 1000; llm3 is such a model under the name its server gives it. */
export function coordSpaceOf(setting, model) {
  if (setting !== 'auto') return setting
  return /qwen-?3|qwen.*vl-?max|gemini|glm|llm3/i.test(model) ? 'normalized' : 'pixel'
}

/** Full access already means "do not ask" for every other tool of dsh. */
function hasFullAccess(ctx, session) {
  return ctx.get('sandboxPolicy')?.resolve({ session }).mode === 'danger-full-access'
}

/**
 * `/talk`, in dsh's own interfaces. Typing it is the user's consent, so nothing else is asked, but the agent of the
 * session keeps its hands off the desktop until the user ends it.
 */
function addVoice(ctx, config, env) {
  ctx.inject(['commands', 'llm', 'attachments'], (inner) => {
    const voice = new VoiceControl(inner, {
      ...serverCommand(config, process.platform, 'skydive_agent.voice', 'requirements-voice.txt'),
      env,
    })
    inner.effect(() => () => voice.dispose())
    inner.commands.register({
      name: 'talk',
      description: 'Voice control: talk, and the agent operates your desktop while you speak. Again to end.',
      async handler({ agent }) {
        const model = agent.model.current()
        if (!voice.running) {
          if (!model) return { kind: 'error', text: 'Choose a model for this session first.' }
          const { inputModalities } = await inner.llm.resolveModelInfo(model.provider, model.model)
          if (!inputModalities?.includes('image')) {
            return { kind: 'error', text: `The model ${model.model} is set up without image input, so it would not see the screen. `
              + 'Switch image input on in the settings of this model, or choose another model.' }
          }
        }
        return voice.toggle(model && {
          provider: model.provider, model: model.model, coordSpace: coordSpaceOf(config.coordSpace, model.model),
        })
      },
    })
    inner.on('tools/pre-execute', async (exec, next) => {
      if (!exec.name.startsWith(TOOL_PREFIX) || !voice.running) return next()
      return { kind: 'deny', reason: 'The user is controlling the desktop by voice right now. Wait until they end it with /talk.' }
    })
  })
}

export async function apply(ctx, config) {
  const env = {
    PYTHONPATH: join(ROOT, 'src'),
    PYTHONDONTWRITEBYTECODE: '1',
    SKYDIVE_MCP_COORD_SPACE: config.coordSpace === 'normalized' ? 'normalized' : 'pixel',
    SKYDIVE_CONTROL_TABLE: config.controlTable ? '1' : '0',
  }
  addVoice(ctx, config, env)
  if (!config.tools) return
  const { command, args } = serverCommand(config)

  if (config.approval === 'session') {
    const allowed = new WeakSet()
    ctx.on('tools/pre-execute', async (exec, next) => {
      const session = exec.agent?.session
      if (!exec.name.startsWith(TOOL_PREFIX) || (session && allowed.has(session))) return next()
      if (session && hasFullAccess(ctx, session)) return next()
      const approval = ctx.get('approval')
      const outcome = session && approval
        ? await approval.request({
          agent: exec.agent,
          toolName: exec.name,
          callId: exec.callId,
          signal: exec.signal,
          reason: 'See the screen and use the mouse and keyboard, for the rest of this session',
          displayReason: {
            en: 'See the screen and use the mouse and keyboard, for the rest of this session',
            zh: '查看屏幕并使用鼠标和键盘，本次会话内有效',
          },
        })
        : 'unavailable'
      if (outcome === 'allowed-once') {
        allowed.add(session)
        return next()
      }
      if (outcome === 'cancelled') return { kind: 'cancel' }
      return {
        kind: 'deny',
        reason: outcome === 'rejected'
          ? 'The user did not allow computer use in this session. Do not try again unless the user asks for it.'
          : 'Nobody can approve computer use here. The user can set `approval: never` for this plugin or give the session full access.',
      }
    })
  }

  // Awaited, so that the tools exist before the first turn. The very first start also downloads the Python packages;
  // past the limit dsh starts without the tools and the MCP client keeps trying.
  const server = ctx.plugin(McpClient, McpClient.Config({
    transport: 'stdio',
    serverName: SERVER,
    command,
    args,
    env: { ...env, SKYDIVE_MCP_DESKTOP_ONLY: '1' },
    toolCallTimeoutMs: config.toolCallTimeoutMs,
    startupTimeoutMs: STARTUP_LIMIT_MS,
  }))
  await server.await()
}
