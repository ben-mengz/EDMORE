import { projectToolSchema } from '@deepseek-ai/dsh-tools'
import type { ToolsService } from '@deepseek-ai/dsh-tools'

/** Name, description and parameters of every tool registered for all agents. Empty until the tool registry has loaded. */
export function toolSchemas(tools: Pick<ToolsService, 'getAll'>) {
  try {
    return tools.getAll().map(tool => projectToolSchema(tool, true))
  } catch (error) {
    if ((error as { code?: string }).code === 'TOOL_REGISTRY_UNAVAILABLE') return []
    throw error
  }
}
