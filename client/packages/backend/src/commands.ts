import type { Context } from '@deepseek-ai/cordis'
import type { Agent } from '@deepseek-ai/dsh-agent'
import { parseCommand } from '@deepseek-ai/dsh-commands'
import type { EdmoreEventHub } from '@deepseek-ai/dsh-edmore-core/events'

export interface CommandOutcome {
  /** False when no plugin registered this command: the text is then an ordinary message for the model. */
  handled: boolean
  kind?: 'success' | 'error'
  text?: string
}

/** The command line as typed with a Chinese input method: its slash key gives "、", "\\" or a full-width slash. */
export const commandLine = (typed: string) => typed.replace(/^[\\、／]/, '/')

/**
 * Runs a slash command that a plugin registered with the Harness (`ctx.commands`), without sending it to the model.
 * The command and its answer go through the event log, so the conversation shows them again after a reload.
 */
export async function runCommand(
  ctx: Pick<Context, 'get'>,
  hub: Pick<EdmoreEventHub, 'append'>,
  conversationAgent: (sessionId: string) => Promise<Agent>,
  sessionId: string,
  typed: string,
  signal: AbortSignal,
): Promise<CommandOutcome> {
  const line = commandLine(typed)
  const commands = ctx.get('commands')
  const parsed = parseCommand(line)
  if (commands === undefined || parsed === undefined) return { handled: false }
  const agent = await conversationAgent(sessionId)
  if (commands.find(agent, parsed.name) === undefined) return { handled: false }
  const record = (type: 'edmore.custom.command.requested' | 'edmore.custom.command.completed', payload: Record<string, unknown>) =>
    hub.append({ type, source: 'edmore-client-api', scope: 'workflow', session_id: sessionId, payload: { line, name: parsed.name, ...payload } })
  await record('edmore.custom.command.requested', {})
  let outcome: { kind: 'success' | 'error', text: string }
  try {
    const execution = await commands.execute(agent, line, [], signal)
    outcome = execution === undefined
      ? { kind: 'error', text: `/${parsed.name} is no longer available.` }
      : { kind: execution.result.kind, text: execution.result.text ?? '' }
  } catch (error) {
    outcome = { kind: 'error', text: error instanceof Error ? error.message : String(error) }
  }
  await record('edmore.custom.command.completed', outcome)
  return { handled: true, ...outcome }
}
