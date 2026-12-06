import { test } from 'node:test'
import assert from 'node:assert/strict'
import { mkdtemp, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { listDataItems, listPictures, pictureInfo, readPicture, savePictures, safeCallId, toolPictures } from '../src/tool-pictures.ts'

const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAACAAAAAgCAIAAAD8GO2jAAAAJ0lEQVR42u3NsQkAAAjAsP7/tF7hIASyp6lTCQQCgUAgEAgEgi/BAjLD/C5w/SM9AAAAAElFTkSuQmCC', 'base64')

test('pictures of a tool call are kept in order and read back', async () => {
  const root = await mkdtemp(join(tmpdir(), 'pictures-'))
  try {
    const value = { content: [
      { type: 'text', text: '{"magnification":1000}' },
      { type: 'image', mimeType: 'image/png', data: png.toString('base64') },
      { type: 'image', mimeType: 'image/tiff', data: 'AAAA' },
      { type: 'image', mimeType: 'image/jpeg', data: png.toString('base64') },
    ] }
    const files = await savePictures(root, 'call/../1', value)
    assert.deepEqual(files, ['call____1-0.png', 'call____1-1.jpg'])
    assert.deepEqual(await listPictures(root, 'call/../1'), files)
    assert.deepEqual(await listPictures(root, 'other'), [])
    const picture = await readPicture(root, files[0])
    assert.equal(picture.type, 'image/png')
    assert.deepEqual(picture.body, png)
    assert.equal(await readPicture(root, '../secret-0.png'), undefined)
    assert.equal(await readPicture(root, 'x-0.svg'), undefined)
    assert.equal(await readPicture(root, 'missing-0.png'), undefined)
    assert.deepEqual(await savePictures(root, 'c2', { content: [{ type: 'text', text: 'no pictures' }] }), [])
    assert.equal(safeCallId('a b:c'), 'a_b_c')
  } finally { await rm(root, { recursive: true, force: true }) }
})

test('the Data panel lists kept calls newest first, with their numbers', async () => {
  const root = await mkdtemp(join(tmpdir(), 'pictures-'))
  try {
    const picture = { type: 'image', mimeType: 'image/png', data: png.toString('base64') }
    await savePictures(root, 'old', { content: [picture] }, { tool: 'mcp__sem_twin__acquire_image', arguments: { store: 1 }, at: '2026-12-01T10:00:00.000Z' })
    await savePictures(root, 'new', { content: [{ type: 'text', text: '{"pixel_size_nm":2.5,"magnification":"1000x"}' }, picture, { type: 'text', text: 'done' }] },
      { tool: 'mcp__tem_twin__acquire_image', at: '2026-12-02T10:00:00.000Z' })
    const items = await listDataItems(root)
    assert.deepEqual(items.map(item => item.callId), ['new', 'old'])
    assert.equal(items[0].tool, 'mcp__tem_twin__acquire_image')
    assert.deepEqual(items[0].info, { pixel_size_nm: 2.5, magnification: '1000x' })
    assert.equal(items[0].text, 'done')
    assert.deepEqual(items[0].files, ['new-0.png'])
    assert.deepEqual(items[1].arguments, { store: 1 })
    assert.deepEqual(pictureInfo({ structuredContent: { result: [{ width: 4 }] } }).info, { width: 4 })
  } finally { await rm(root, { recursive: true, force: true }) }
})

test('pictures from any MCP server reach the Data panel, however the server returned them', async () => {
  const root = await mkdtemp(join(tmpdir(), 'pictures-'))
  try {
    const gif = Buffer.from('R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7', 'base64')
    const other = Buffer.concat([png, Buffer.from('x')])
    const onDisk = join(root, 'written by the server.png')
    await writeFile(onDisk, Buffer.concat([png, Buffer.from('disk')]))
    const value = {
      content: [
        { type: 'resource', resource: { uri: 'file:///a.png', mimeType: 'image/png', blob: png.toString('base64') } },
        { type: 'text', text: `data:image/gif;base64,${gif.toString('base64')}` },
        { type: 'text', text: JSON.stringify({ mean: 3, image_b64: other.toString('base64'), saved: onDisk, again: png.toString('base64') }) },
        { type: 'text', text: 'A'.repeat(400) },
        { type: 'text', text: '/no/such/file.png' },
      ],
      structuredContent: { result: { plot: `data:image/png;base64,${png.toString('base64')}` } },
    }
    const pictures = await toolPictures(value)
    assert.deepEqual(pictures.map(picture => picture.ext), ['png', 'gif', 'png', 'png'])
    assert.deepEqual(pictures[2].data, other)
    assert.deepEqual(await savePictures(root, 'any', value, { tool: 'mcp__someone_else__plot' }),
      ['any-0.png', 'any-1.gif', 'any-2.png', 'any-3.png'])
    const [item] = await listDataItems(root)
    assert.equal(item.info.image_b64, '[picture]')
    assert.equal(item.info.mean, 3)
    assert.deepEqual(await toolPictures({ content: [{ type: 'text', text: Buffer.from('not a picture'.repeat(10)).toString('base64') }] }), [])
  } finally { await rm(root, { recursive: true, force: true }) }
})
