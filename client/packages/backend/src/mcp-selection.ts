// Per-conversation choice of MCP servers, shown in the workspace's left column like an instrument list.
// Every server is on in a new conversation; the user switches servers off for one conversation. A switched-off
// server's tools are refused for that conversation, and the model is told which servers are off.
import { toolSchemas } from '@deepseek-ai/dsh-edmore-contracts/tools'
import type { Context } from '@deepseek-ai/cordis'
import { mkdir, readFile, rename, writeFile } from 'node:fs/promises'
import { dirname, join } from 'node:path'
import { homedir } from 'node:os'

export const name = 'edmore-mcp-selection'
export const inject = ['tools', 'edmoreConversationExtensions']

const labels: Record<string, string> = { tem_twin: 'TEM digital twin', sem_twin: 'SEM digital twin' }

export class McpSelection {
  off = new Map<string, string[]>()
  constructor(readonly path: string, readonly servers: () => { server: string, tools: number }[]) {}
  async load() {
    try {
      const stored = JSON.parse(await readFile(this.path, 'utf8'))
      if (stored?.version !== 1 || typeof stored.off !== 'object') throw new Error('Invalid MCP selection file')
      for (const [session, names] of Object.entries(stored.off))
        if (Array.isArray(names) && names.every(item => typeof item === 'string')) this.off.set(session, names as string[])
    } catch (error: any) { if (error.code !== 'ENOENT') throw error }
  }
  async save() {
    await mkdir(dirname(this.path), { recursive: true })
    const temporary = this.path + '.tmp'
    await writeFile(temporary, JSON.stringify({ version: 1, off: Object.fromEntries(this.off) }, null, 2))
    await rename(temporary, this.path)
  }
  state(session: string) {
    const off = this.off.get(session) ?? []
    const servers = this.servers()
    return {
      enabled: servers.length > 0,
      servers: servers.map(item => ({ ...item, label: labels[item.server] ?? item.server, on: !off.includes(item.server) })),
    }
  }
  async update(session: string, input: any) {
    const on = input?.on
    if (!Array.isArray(on) || on.length > 256 || on.some((item: unknown) => typeof item !== 'string')) throw new Error('Invalid MCP selection')
    const known = this.servers().map(item => item.server)
    const off = known.filter(server => !on.includes(server))
    if (off.length) this.off.set(session, off); else this.off.delete(session)
    await this.save()
    return this.state(session)
  }
  denial(session: string, tool: string) {
    const match = /^mcp__(.+?)__/.exec(tool)
    if (match && this.off.get(session)?.includes(match[1]!))
      return `The MCP server ${match[1]} is switched off for this conversation. Ask the user to switch it on in the workspace's MCP servers list.`
  }
  prompt(session: string) {
    const off = (this.off.get(session) ?? []).filter(server => this.servers().some(item => item.server === server))
    return off.length ? `MCP servers switched off by the user for this conversation: ${off.join(', ')}. Do not call their tools (mcp__<server>__*).` : ''
  }
}

export async function apply(ctx: Context & { tools: any, edmoreConversationExtensions: any }) {
  const servers = () => {
    const counts = new Map<string, number>()
    for (const tool of toolSchemas(ctx.tools)) {
      const match = /^mcp__(.+?)__/.exec(tool.name)
      if (match) counts.set(match[1]!, (counts.get(match[1]!) ?? 0) + 1)
    }
    const order = (server: string) => server in labels ? Object.keys(labels).indexOf(server) : Object.keys(labels).length
    return [...counts].map(([server, tools]) => ({ server, tools })).sort((a, b) => order(a.server) - order(b.server) || a.server.localeCompare(b.server))
  }
  const service = new McpSelection(join(process.env.DSH_HOME || join(homedir(), '.dsh'), 'edmore/mcp-selection.json'), servers)
  await service.load()
  ctx.effect(() => ctx.edmoreConversationExtensions.register({
    id: 'mcp', title: 'MCP servers',
    state: (session: string) => service.state(session),
    update: (session: string, input: unknown) => service.update(session, input),
    prompt: (session: string) => service.prompt(session),
    denial: (session: string, tool: string) => service.denial(session, tool),
    asset: async (file: string) => ['panel.js', 'panel.css'].includes(file) ? {
      body: await readFile(new URL(`../static/mcp-selection/${file}`, import.meta.url), 'utf8'),
      type: file.endsWith('.js') ? 'text/javascript; charset=utf-8' : 'text/css; charset=utf-8',
    } : undefined,
  }))
}
