// One shared ANTHROPIC_API_KEY serves every Claude model. In the cloud it stays
// in the gateway; locally it is the user's own saved credential. All models use
// pi-ai's installed `anthropic` catalog route, which owns their thinking and
// sampling rules.
const claude = (model, displayName) => ({
  id: model, displayName, model, api: 'anthropic-messages', route: 'anthropic',
  baseURL: 'https://api.anthropic.com', apiKeyEnv: 'ANTHROPIC_API_KEY',
  contextWindow: 1000000, concurrency: 2, required: false,
})
export const modelProviders = [
  claude('claude-opus-5-5', 'Claude Opus 5.5'),
  claude('claude-sonnet-5-5', 'Claude Sonnet 5.5'),
  claude('claude-haiku-5-5', 'Claude Haiku 5.5'),
  claude('claude-fable-5-1', 'Claude Fable 5.1'),
]
