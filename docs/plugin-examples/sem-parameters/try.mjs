// Try the plugin without the assistant: node try.mjs (needs the app open, or the SEM twin on port 8300).
// It hands apply() a small stand-in for ctx.tools, then runs the registered tool once.
const registered = []
const ctx = { tools: { register(tool) { registered.push(tool); return () => {} } } }
const plugin = await import('./index.js')
plugin.apply(ctx, { port: Number(process.env.SEM_PORT ?? 8300) })
for (const tool of registered) {
  console.log(`tool ${tool.name}:`)
  console.log(await tool.execute({}))
}
