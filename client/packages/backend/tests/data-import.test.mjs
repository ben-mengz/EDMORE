import { test } from 'node:test'
import assert from 'node:assert/strict'
import { mkdtemp, mkdir, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { isImportId, parseNpyHeader, readPlane, importId } from '../src/data-import.ts'

/** A .npy file (format 1.0) of little-endian values. */
function npy(dtype, shape, values) {
  const header = `{'descr': '${dtype}', 'fortran_order': False, 'shape': (${shape.join(', ')}${shape.length === 1 ? ',' : ''}), }`
  const total = Math.ceil((10 + header.length + 1) / 64) * 64
  const text = header.padEnd(total - 10 - 1, ' ') + '\n'
  const head = Buffer.alloc(10)
  Buffer.from('\x93NUMPY', 'latin1').copy(head); head[6] = 1; head[7] = 0; head.writeUInt16LE(text.length, 8)
  const Kind = { '<u2': Uint16Array, '<f4': Float32Array, '<i2': Int16Array }[dtype]
  return Buffer.concat([head, Buffer.from(text, 'latin1'), Buffer.from(new Kind(values).buffer)])
}

test('import ids are safe file names and nothing else passes', () => {
  const id = importId()
  assert.ok(isImportId(id))
  for (const bad of ['import-../x', 'call_123', 'import-ab-123', '']) assert.equal(isImportId(bad), false)
})

test('reads the header of a .npy file', () => {
  const header = parseNpyHeader(npy('<u2', [2, 3], [1, 2, 3, 4, 5, 6]))
  assert.deepEqual(header.shape, [2, 3]); assert.equal(header.dtype, '<u2'); assert.equal(header.offset % 16, 0)
  assert.throws(() => parseNpyHeader(Buffer.from('not numpy')))
})

test('planes: an image, a stack frame, a 4D pattern and its summed image, as float32', async () => {
  const root = await mkdtemp(join(tmpdir(), 'data-import-'))
  await mkdir(join(root, 'imports'))
  const image = importId(), stack = importId(), four = importId()
  await writeFile(join(root, 'imports', `${image}.npy`), npy('<u2', [2, 3], [0, 1, 2, 3, 4, 65535]))
  await writeFile(join(root, 'imports', `${stack}.npy`), npy('<f4', [3, 2, 2], [...Array(12).keys()]))
  const values = new Array(2 * 3 * 2 * 2).fill(0); values[((1 * 3 + 2) * 4) + 3] = 7
  await writeFile(join(root, 'imports', `${four}.npy`), npy('<i2', [2, 3, 2, 2], values))
  await writeFile(join(root, 'imports', `${four}-nav.npy`), npy('<f4', [2, 3], [0, 0, 0, 0, 0, 7]))
  const a = await readPlane(root, image, {})
  assert.deepEqual([a.width, a.height, ...a.values], [3, 2, 0, 1, 2, 3, 4, 65535])
  const b = await readPlane(root, stack, { frame: 2 })
  assert.deepEqual([...b.values], [8, 9, 10, 11])
  const c = await readPlane(root, stack, { frame: 99 })
  assert.deepEqual([...c.values], [8, 9, 10, 11], 'a frame past the end is the last frame')
  const d = await readPlane(root, four, { y: 1, x: 2 })
  assert.deepEqual([d.width, d.height, ...d.values], [2, 2, 0, 0, 0, 7])
  const e = await readPlane(root, four, { nav: true })
  assert.deepEqual([e.width, e.height, e.values[5]], [3, 2, 7])
  await assert.rejects(readPlane(root, 'import-zz-00000000', {}), /Unknown data item/)
  await assert.rejects(readPlane(root, '../secret', {}), /Unknown data item/)
})

test('delete removes only the item\'s own files', async () => {
  const { deleteItem } = await import('../src/data-import.ts')
  const { readdir } = await import('node:fs/promises')
  const root = await mkdtemp(join(tmpdir(), 'data-delete-'))
  await mkdir(join(root, 'imports'))
  const id = importId(), other = importId()
  for (const name of [`${id}-0.png`, `${id}.json`, `${other}-0.png`, `${other}.json`, 'call_a-0.png', 'call_a-1.png', 'call_a.json', 'call_ab-0.png']) await writeFile(join(root, name), 'x')
  for (const name of [`${id}.npy`, `${id}-nav.npy`, `${id}.orig.dm4`, `${other}.npy`]) await writeFile(join(root, 'imports', name), 'x')
  const removed = await deleteItem(root, id)
  assert.deepEqual(removed.sort(), [`${id}-0.png`, `${id}.json`, `imports/${id}-nav.npy`, `imports/${id}.npy`, `imports/${id}.orig.dm4`].sort())
  assert.deepEqual((await deleteItem(root, 'call_a')).sort(), ['call_a-0.png', 'call_a-1.png', 'call_a.json'])
  assert.deepEqual((await readdir(root)).sort(), [`${other}-0.png`, `${other}.json`, 'call_ab-0.png', 'imports'].sort())
  assert.deepEqual(await readdir(join(root, 'imports')), [`${other}.npy`])
  await assert.rejects(deleteItem(root, '../x'), /Unknown data item/)
  await assert.rejects(deleteItem(root, 'call_zz'), /Unknown data item/)
})
