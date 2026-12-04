// install_skill: the assistant installs a skill from a GitHub link said in the conversation. The whole skill folder
// (SKILL.md, scripts, references, templates) is downloaded into a staging folder, checked, and shown to the person
// in the conversation; it is installed only after they press Install. The runtime registers the model-facing tool
// (services.ts registerSkillInstallTool); the web UI reads and answers the pending request over /api/edmore/skill-installs.
import type { Context } from '@deepseek-ai/cordis'
import { readdir, rm } from 'node:fs/promises'
import { homedir } from 'node:os'
import { join } from 'node:path'
import { randomUUID } from 'node:crypto'
// client/skill-install.mjs is shared with the desktop control panel's Import folder / zip.
import { downloadSkill, inspectSkill, installSkill, resolveGithubSkill } from '../../../skill-install.mjs'

export const name = 'edmore-skill-install'

const dshHome = () => process.env.DSH_HOME || join(homedir(), '.dsh')
export const skillsRoot = () => join(dshHome(), 'edmore', 'skills')
const stagingRoot = () => join(dshHome(), 'edmore', 'skill-staging')
// The app's own skills (client/skills): never replaced by an installed one.
const builtinRoot = () => join(process.env.EDMORE_CLIENT_ROOT || join(import.meta.dirname, '..', '..', '..'), 'skills')
const WAIT_MS = 15 * 60 * 1000

export interface PendingInstall {
  id: string
  callId?: string
  sessionId?: string
  url: string
  source: string
  name: string
  description: string
  files: Array<{ path: string, size: number }>
  scripts: string[]
  bytes: number
  complete: boolean
  exists: boolean
}

type Decision = { approve: boolean }

export class SkillInstaller {
  private pending = new Map<string, { info: PendingInstall, resolve: (decision: Decision) => void }>()
  constructor(private options: { fetch?: typeof fetch, skillsRoot?: string, stagingRoot?: string, builtinRoot?: string, waitMs?: number } = {}) {}

  list(callId?: string): PendingInstall[] {
    return [...this.pending.values()].map(entry => entry.info).filter(info => callId === undefined || info.callId === callId)
  }

  decide(id: string, approve: boolean): boolean {
    const entry = this.pending.get(id)
    if (!entry) return false
    this.pending.delete(id)
    entry.resolve({ approve })
    return true
  }

  /** Download, check, ask the person, install. Resolves with what the model is told. */
  async request(url: string, context: { callId?: string, sessionId?: string, signal?: AbortSignal } = {}): Promise<Record<string, unknown>> {
    const root = this.options.skillsRoot ?? skillsRoot()
    const staging = this.options.stagingRoot ?? stagingRoot()
    const resolved = await resolveGithubSkill(url, { fetch: this.options.fetch, signal: context.signal })
    const staged = await downloadSkill(resolved, staging, { fetch: this.options.fetch, signal: context.signal })
    try {
      const skill = await inspectSkill(staged)
      const reserved = await builtinNames(this.options.builtinRoot ?? builtinRoot())
      if (reserved.includes(skill.name)) throw new Error(`"${skill.name}" is a built-in skill of the app and cannot be replaced.`)
      const exists = (await readdir(root).catch(() => [] as string[])).includes(skill.name)
      const info: PendingInstall = { id: randomUUID(), callId: context.callId, sessionId: context.sessionId, url, source: resolved.source,
        name: skill.name, description: skill.description, files: skill.files, scripts: skill.scripts, bytes: skill.bytes, complete: resolved.complete, exists }
      const decision = await this.wait(info, context.signal)
      if (!decision.approve) return { installed: false, name: skill.name, message: 'The user chose not to install this skill. Do not install it another way.' }
      const directory = await installSkill(staged, root, { name: skill.name, replace: true, reserved })
      return {
        installed: true, name: skill.name, description: skill.description, directory, source: resolved.source,
        files: skill.files.map(file => file.path),
        ...resolved.complete ? {} : { note: 'GitHub\'s file list was unavailable, so only SKILL.md and the files it mentions were downloaded.' },
        message: `Installed. Load it with the skill tool (name "${skill.name}"); read its other files from ${directory} with read, and run its scripts from there with the shell (python is the app's Python), when its instructions need them.`,
      }
    } finally {
      await rm(staged, { recursive: true, force: true }).catch(() => {})
    }
  }

  private wait(info: PendingInstall, signal?: AbortSignal): Promise<Decision> {
    return new Promise((resolve, reject) => {
      const done = (decision?: Decision, error?: Error) => {
        clearTimeout(timer); signal?.removeEventListener('abort', onAbort); this.pending.delete(info.id)
        if (error) reject(error); else resolve(decision!)
      }
      const onAbort = () => done(undefined, new Error('The install was cancelled.'))
      const timer = setTimeout(() => done({ approve: false }), this.options.waitMs ?? WAIT_MS)
      if (signal?.aborted) return onAbort()
      signal?.addEventListener('abort', onAbort, { once: true })
      this.pending.set(info.id, { info, resolve: decision => done(decision) })
    })
  }
}

async function builtinNames(root: string): Promise<string[]> {
  try { return (await readdir(root, { withFileTypes: true })).filter(entry => entry.isDirectory()).map(entry => entry.name) }
  catch { return [] }
}

export function apply(ctx: Context) {
  ctx.provide('edmoreSkillInstaller' as any, new SkillInstaller() as any)
}
