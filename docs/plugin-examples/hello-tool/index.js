import { defineTool } from '@deepseek-ai/dsh-tools'

export const name = 'hello-tool'
export const inject = ['tools']

export function apply(ctx, config = {}) {
  ctx.tools.register(defineTool({
    name: 'hello_microscope',
    description: 'Say hello from a user-written Cordis plugin.',
    parameters: { who: { type: 'string', description: 'Who to greet.' } },
    output: {
      schema: { type: 'json' },
      render: (_args, value) => [{ type: 'text', text: JSON.stringify(value) }],
    },
    async execute(args) {
      return { greeting: `${config.greeting ?? 'Hello'}, ${args.who ?? 'microscopist'}` }
    },
  }))
}
