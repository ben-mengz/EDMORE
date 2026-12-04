import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { rm, writeFile, mkdir, readFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import { join } from 'node:path'
import { createServer } from 'node:net'
import { createServer as createHttpServer } from 'node:http'
import { setTimeout as delay } from 'node:timers/promises'
// End to end: a (fake) model runs a skill's Python script with the assistant's shell, bash on macOS/Linux and pwsh on
// Windows, inside the sandbox. The script writes in the workspace (allowed) and outside it (denied).
// node tests/skill-script.mjs   (EDMORE_TEST_HOME: a folder outside the temp folder; default: client/.skill-script-test)
const root = fileURLToPath(new URL('..', import.meta.url))
const windows = process.platform === 'win32'
// A fresh folder inside EDMORE_TEST_HOME, so that folder's own permissions (inherited by the run) are kept.
const home = process.env.EDMORE_TEST_HOME ? join(process.env.EDMORE_TEST_HOME, `run-${Date.now()}`) : join(root, '.skill-script-test')
await rm(home, { recursive: true, force: true }); await mkdir(home, { recursive: true })
const outside = join(home, 'outside.txt')
const workspace = join(home, 'workspace'); await mkdir(workspace)
const skill = join(home, 'edmore', 'skills', 'demo-script')
await mkdir(join(skill, 'scripts'), { recursive: true })
await writeFile(join(skill, 'SKILL.md'), '---\nname: demo-script\ndescription: Demo.\n---\nRun scripts/hello.py\n')
await writeFile(join(skill, 'scripts', 'hello.py'), `import sys, pathlib\npathlib.Path('result.txt').write_text('ran ' + sys.version.split()[0])\nprint('HELLO_FROM_SCRIPT')\ntry:\n    pathlib.Path(${JSON.stringify(outside)}).write_text('x')\n    print('OUTSIDE_WRITE_OK')\nexcept Exception as e:\n    print('OUTSIDE_WRITE_DENIED', type(e).__name__)\n`)
const s = createServer(); await new Promise(r => s.listen(0, '127.0.0.1', r)); const port = s.address().port; await new Promise(r => s.close(r))
const base = `http://127.0.0.1:${port}`
const model = createHttpServer(async (req, res) => {
  let body = ''; for await (const c of req) body += c
  const json = JSON.parse(body)
  if (!globalThis.toolsSeen) { globalThis.toolsSeen = (json.tools || []).map(t => t.function.name) }
  res.writeHead(200, { 'content-type': 'text/event-stream' })
  const chunk = (delta, finish_reason = null) => `data: ${JSON.stringify({ id: 'x', object: 'chat.completion.chunk', created: 1, model: 'm', choices: [{ index: 0, delta, finish_reason }] })}\n\n`
  const last = json.messages.at(-1)
  if (last.role === 'tool') { res.write(chunk({ role: 'assistant', content: 'TOOL_RESULT: ' + JSON.stringify(last.content) })); res.write(chunk({}, 'stop')); res.end('data: [DONE]\n\n'); return }
  res.write(chunk({ role: 'assistant', tool_calls: [{ index: 0, id: 'call_bash_1', type: 'function', function: { name: windows ? 'pwsh' : 'bash', arguments: JSON.stringify({ description: 'Run the demo script', command: windows ? `python "${join(skill, 'scripts', 'hello.py')}"` : `python3 '${join(skill, 'scripts', 'hello.py')}'` }) } }] }))
  res.write(chunk({}, 'tool_calls')); res.end('data: [DONE]\n\n')
})
await new Promise(r => model.listen(0, '127.0.0.1', r))
const patch = join(home, 'p.json')
await writeFile(patch, JSON.stringify(['edmore-jev-decisions', 'edmore-plan-judge', 'edmore-session-state', 'edmore-session-state-api'].map(id => ({ id, disabled: true }))))
let logs = ''
const child = spawn(process.execPath, ['--import', 'tsx/esm', 'start.mjs', '--patch', patch], { cwd: root, env: { ...process.env, DSH_HOME: home, EDMORE_CLIENT_PORT: String(port), EDMORE_NIONSWIFT_BASE_URL: 'http://127.0.0.1:1', EDMORE_WORKSPACE: workspace }, stdio: ['ignore', 'pipe', 'pipe'] })
child.stdout.on('data', d => logs += d); child.stderr.on('data', d => logs += d)
const api = async (path, body) => { const r = await fetch(base + path, body === undefined ? {} : { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body) }); const t = await r.text(); assert.ok(r.ok, path + ' ' + t); return JSON.parse(t) }
try {
  for (let i = 0; ; i++) { try { if ((await fetch(base + '/api/edmore/health')).ok) break } catch {} if (i > 300) throw new Error(logs); await delay(100) }
  await api('/api/edmore/llm/providers', { id: 'openai', model: 'gpt-5-mini', baseURL: `http://127.0.0.1:${model.address().port}/v1`, api: 'openai-completions', apiKey: 'x' })
  await api('/api/edmore/llm/active', { provider: 'openai' })
  await api('/api/edmore/agent-roles', { role: 'orchestrator', provider: 'openai', model: 'gpt-5-mini', timeoutMs: 60000 })
  let answer = ''
  const receipt = await api('/api/edmore/actions/trigger', { prompt: 'run the demo skill', session_id: 'bash-e2e' })
  for (let i = 0; i < 300; i++) {
    const { events } = await api('/api/edmore/events?session_id=bash-e2e&after=0&limit=1000')
    const done = events.find(e => e.correlation_id === receipt.event.event_id && ['edmore.assistant.completed', 'edmore.assistant.failed'].includes(e.type))
    if (done) { answer = done.payload.text; console.log(done.type, answer.slice(0, 800)); break }
    await delay(200)
  }
  console.log('tools seen:', globalThis.toolsSeen?.filter(n => !n.startsWith('mcp__')).join(', '))
  console.log('result.txt:', await readFile(join(workspace, 'result.txt'), 'utf8').catch(e => e.code))
  console.log('outside.txt:', await readFile(outside, 'utf8').catch(e => e.code))
  assert.match(answer, /HELLO_FROM_SCRIPT/)
  assert.match(answer, /OUTSIDE_WRITE_DENIED/)
  assert.match(await readFile(join(workspace, 'result.txt'), 'utf8'), /^ran 3\./)
  console.log('PASS: the skill script ran in the sandboxed shell; it wrote in the workspace and not outside')
} finally { child.kill('SIGTERM'); model.close() }
