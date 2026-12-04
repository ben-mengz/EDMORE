import { test } from 'node:test'
import assert from 'node:assert/strict'
import { registerDataTools } from '../src/services.ts'

function agent({ images }) {
  const tools = new Map(), saved = []
  const services = {
    attachments: { saveImages: async list => { saved.push(...list); return list.map((_, i) => ({ id: `att-${i}` })) } },
    llm: { resolveModelInfo: async () => ({ inputModalities: images ? ['text', 'image'] : ['text'] }) },
  }
  return { tools, saved, ctx: { tools: { register: tool => tools.set(tool.name, tool) }, get: name => services[name] } }
}

const dataset = {
  list: async () => [{ id: 'import-a-00000000', kind: '4d', shape: [2, 3, 4, 4] }],
  view: async (id, options) => ({ png: Buffer.from('png'), view: { shows: `pattern ${options.scan_y},${options.scan_x}` }, details: { id, kind: '4d' } }),
}
const exec = { agent: { options: { provider: 'p', model: 'm' }, session: { requestHeader: () => undefined } }, signal: new AbortController().signal }

test('no Data panel service, no data tools', () => {
  const a = agent({ images: true })
  registerDataTools(a.ctx, undefined)
  assert.equal(a.tools.size, 0)
})

test('data_list lists the items; data_view attaches the picture for a model that takes images', async () => {
  const a = agent({ images: true })
  registerDataTools(a.ctx, dataset)
  assert.deepEqual([...a.tools.keys()], ['data_list', 'data_view'])
  assert.deepEqual(await a.tools.get('data_list').execute({}, exec), { items: await dataset.list() })
  const value = await a.tools.get('data_view').execute({ id: 'import-a-00000000', scan_y: 1, scan_x: 2 }, exec)
  assert.equal(value.view.shows, 'pattern 1,2')
  assert.deepEqual(value.picture, { id: 'att-0' })
  assert.equal(a.saved[0].mediaType, 'image/png')
  const blocks = a.tools.get('data_view').output.render({}, value)
  assert.deepEqual(blocks[1], { type: 'image', attachment: { id: 'att-0' } })
  assert.doesNotMatch(blocks[0].text, /att-0/)
})

test('a text-only model gets the numbers and a note, not the picture', async () => {
  const a = agent({ images: false })
  registerDataTools(a.ctx, dataset)
  const value = await a.tools.get('data_view').execute({ id: 'import-a-00000000' }, exec)
  assert.equal(value.picture, undefined)
  assert.match(value.picture_note, /does not take images/)
  assert.equal(a.saved.length, 0)
  assert.equal(a.tools.get('data_view').output.render({}, value).length, 1)
})
