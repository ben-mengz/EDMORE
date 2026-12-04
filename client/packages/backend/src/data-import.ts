// Files the person imports into the Data panel (PNG, JPEG, TIFF incl. 16-bit, .npy, .dm3, .dm4, .emd). The app's own
// Python reads them (desktop/runtime/edmore_data.py, given by EDMORE_PYTHON and EDMORE_DATA_SCRIPT) and leaves, next
// to the tools' pictures, a display PNG, a record for the list, and the data as a C-ordered .npy under imports/.
// Frames, 4D-STEM diffraction patterns and the summed image are read from that .npy here, so moving the pick over a
// 4D data set does not start Python each time; a virtual detector image does run Python (numpy) once per detector.
import { execFile } from 'node:child_process'
import { createWriteStream } from 'node:fs'
import { mkdir, open, readFile, rename, rm, stat } from 'node:fs/promises'
import { extname, join } from 'node:path'
import { pipeline } from 'node:stream/promises'
import { randomBytes } from 'node:crypto'
import type { IncomingMessage } from 'node:http'

export const IMPORT_EXTENSIONS = ['.png', '.jpg', '.jpeg', '.tif', '.tiff', '.npy', '.dm3', '.dm4', '.emd']
export const MAX_IMPORT_BYTES = 8 * 1024 ** 3

/** An item id for an import: safe as a file name and matching the pictures' naming. */
export const importId = () => `import-${Date.now().toString(36)}-${randomBytes(4).toString('hex')}`
export const isImportId = (id: string) => /^import-[a-z0-9]+-[0-9a-f]{8}$/.test(id)

export function importsDir(root: string) { return join(root, 'imports') }

function reader() {
  const python = process.env.EDMORE_PYTHON, script = process.env.EDMORE_DATA_SCRIPT
  if (!python || !script) throw Object.assign(new Error('Importing data needs the app\'s Python runtime (desktop app).'), { status: 503 })
  return { python, script }
}

function runPython(args: string[], timeout = 15 * 60_000): Promise<string> {
  const { python, script } = reader()
  return new Promise((resolve, reject) => {
    execFile(python, [script, ...args], { timeout, maxBuffer: 64 * 1024 * 1024, windowsHide: true, env: { ...process.env, PYTHONIOENCODING: 'utf-8', PYTHONUTF8: '1' } }, (error, stdout, stderr) => {
      if (error) {
        const last = String(stderr || '').trim().split(/\r?\n/).pop() || error.message
        reject(Object.assign(new Error(last), { status: 422 }))
      } else resolve(String(stdout))
    })
  })
}

/** Saves an uploaded file and has Python read it. Returns the record the Data panel lists. */
export async function importUpload(root: string, req: IncomingMessage, name: string): Promise<Record<string, unknown>> {
  const extension = extname(name).toLowerCase()
  if (!IMPORT_EXTENSIONS.includes(extension)) {
    throw Object.assign(new Error(`${extension || 'This file'} is not a format the Data panel reads (PNG, JPEG, TIFF, .npy, .dm3, .dm4, .emd).`), { status: 415 })
  }
  const length = Number(req.headers['content-length'] ?? 0)
  if (length > MAX_IMPORT_BYTES) throw Object.assign(new Error('The file is larger than 8 GB.'), { status: 413 })
  reader()
  const id = importId()
  await mkdir(importsDir(root), { recursive: true })
  const original = join(importsDir(root), `${id}.orig${extension}`)
  const partial = `${original}.part`
  try {
    await pipeline(req, createWriteStream(partial))
    await rename(partial, original)
    return JSON.parse(await runPython(['import', original, root, id, name.slice(0, 200)])) as Record<string, unknown>
  } catch (error) {
    await rm(partial, { force: true })
    throw error
  }
}

// ---- .npy reading (the cache is always C-ordered little-endian u1/i1/u2/i2/u4/i4/f4/f8)
const DTYPES: Record<string, { size: number, read: (view: DataView, offset: number) => number }> = {
  '|u1': { size: 1, read: (v, o) => v.getUint8(o) }, '|i1': { size: 1, read: (v, o) => v.getInt8(o) },
  '<u2': { size: 2, read: (v, o) => v.getUint16(o, true) }, '<i2': { size: 2, read: (v, o) => v.getInt16(o, true) },
  '<u4': { size: 4, read: (v, o) => v.getUint32(o, true) }, '<i4': { size: 4, read: (v, o) => v.getInt32(o, true) },
  '<f4': { size: 4, read: (v, o) => v.getFloat32(o, true) }, '<f8': { size: 8, read: (v, o) => v.getFloat64(o, true) },
}

export interface NpyHeader { dtype: string, shape: number[], offset: number }

export function parseNpyHeader(head: Buffer): NpyHeader {
  if (head.subarray(0, 6).toString('latin1') !== '\x93NUMPY') throw new Error('not a .npy file')
  const major = head[6]!
  const length = major === 1 ? head.readUInt16LE(8) : head.readUInt32LE(8)
  const start = major === 1 ? 10 : 12
  const text = head.subarray(start, start + length).toString('latin1')
  const dtype = /'descr':\s*'([^']+)'/.exec(text)?.[1] ?? ''
  const fortran = /'fortran_order':\s*True/.test(text)
  const shape = (/'shape':\s*\(([^)]*)\)/.exec(text)?.[1] ?? '').split(',').map(s => s.trim()).filter(Boolean).map(Number)
  if (fortran) throw new Error('the data cache must be C-ordered')
  const normal = dtype === '<u1' ? '|u1' : dtype === '<i1' ? '|i1' : dtype
  if (!DTYPES[normal]) throw new Error(`unsupported dtype ${dtype}`)
  return { dtype: normal, shape, offset: start + length }
}

export async function npyHeader(path: string): Promise<NpyHeader> {
  const file = await open(path, 'r')
  try {
    const head = Buffer.alloc(4096)
    const { bytesRead } = await file.read(head, 0, head.length, 0)
    return parseNpyHeader(head.subarray(0, bytesRead))
  } finally { await file.close() }
}

/** `count` values starting at element `start`, as float32. */
export async function readNpyValues(path: string, header: NpyHeader, start: number, count: number): Promise<Float32Array> {
  const { size, read } = DTYPES[header.dtype]!
  const file = await open(path, 'r')
  try {
    const bytes = Buffer.alloc(count * size)
    await file.read(bytes, 0, bytes.length, header.offset + start * size)
    const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength)
    const out = new Float32Array(count)
    for (let i = 0; i < count; i++) out[i] = read(view, i * size)
    return out
  } finally { await file.close() }
}

export interface Plane { width: number, height: number, values: Float32Array }

const product = (values: number[]) => values.reduce((a, b) => a * b, 1)

/** One 2D plane of an imported item: the image, a frame of a stack, the summed image or mean pattern of 4D data,
 * or the diffraction pattern at one scan position. */
export async function readPlane(root: string, id: string, query: { frame?: number, nav?: boolean, mean?: boolean, y?: number, x?: number }): Promise<Plane> {
  if (!isImportId(id)) throw Object.assign(new Error('Unknown data item'), { status: 404 })
  const dir = importsDir(root)
  const path = join(dir, query.nav ? `${id}-nav.npy` : query.mean ? `${id}-mean.npy` : `${id}.npy`)
  const header = await npyHeader(path).catch(() => { throw Object.assign(new Error('Unknown data item'), { status: 404 }) })
  const shape = header.shape
  if (query.nav || query.mean || shape.length === 2) {
    return { height: shape[0]!, width: shape[1]!, values: await readNpyValues(path, header, 0, shape[0]! * shape[1]!) }
  }
  if (shape.length === 3) {
    const frame = Math.min(Math.max(Math.trunc(query.frame ?? 0), 0), shape[0]! - 1)
    const plane = shape[1]! * shape[2]!
    return { height: shape[1]!, width: shape[2]!, values: await readNpyValues(path, header, frame * plane, plane) }
  }
  if (shape.length === 4) {
    const y = Math.min(Math.max(Math.trunc(query.y ?? 0), 0), shape[0]! - 1), x = Math.min(Math.max(Math.trunc(query.x ?? 0), 0), shape[1]! - 1)
    const plane = shape[2]! * shape[3]!
    return { height: shape[2]!, width: shape[3]!, values: await readNpyValues(path, header, (y * shape[1]! + x) * plane, plane) }
  }
  throw Object.assign(new Error(`cannot show data of shape ${shape.join('×')}`), { status: 422 })
}

/** The virtual image of an annular detector (inner 0: a disc) over 4D-STEM data. */
export async function virtualImage(root: string, id: string, detector: { cx: number, cy: number, inner: number, outer: number }): Promise<Plane> {
  if (!isImportId(id)) throw Object.assign(new Error('Unknown data item'), { status: 404 })
  const numbers = [detector.cx, detector.cy, detector.inner, detector.outer]
  if (!numbers.every(Number.isFinite) || detector.outer <= 0 || detector.inner < 0) throw Object.assign(new Error('Invalid detector'), { status: 400 })
  const dir = importsDir(root)
  const out = join(dir, `${id}-virtual-${randomBytes(4).toString('hex')}.npy`)
  try {
    await runPython(['virtual', join(dir, `${id}.npy`), ...numbers.map(String), out], 10 * 60_000)
    const header = await npyHeader(out)
    return { height: header.shape[0]!, width: header.shape[1]!, values: await readNpyValues(out, header, 0, product(header.shape)) }
  } finally { await rm(out, { force: true }) }
}

/** The original file of an import, for Save. */
export async function originalFile(root: string, id: string, extension: string): Promise<{ path: string, size: number } | undefined> {
  if (!isImportId(id) || !IMPORT_EXTENSIONS.includes(extension)) return undefined
  const path = join(importsDir(root), `${id}.orig${extension}`)
  const info = await stat(path).catch(() => undefined)
  return info ? { path, size: info.size } : undefined
}

/** A plane as the binary the Data panel reads: float32 little-endian values, size in the headers. */
export function planeBody(plane: Plane): Buffer {
  return Buffer.from(plane.values.buffer, plane.values.byteOffset, plane.values.byteLength)
}

export async function readRecord(root: string, id: string): Promise<Record<string, unknown> | undefined> {
  if (!isImportId(id)) return undefined
  try { return JSON.parse(await readFile(join(root, `${id}.json`), 'utf8')) } catch { return undefined }
}

// ---- export and delete
export const EXPORT_FORMATS = ['tif', 'npy', 'dm3', 'dm4', 'emd']

/** Any item id the Data panel lists: a tool call's (safe file name) or an import's. */
export const isItemId = (id: string) => /^[A-Za-z0-9_-]{1,120}$/.test(id)

/** Writes an item in a file format with the app's Python; the caller streams it and removes it. */
export async function exportItem(root: string, id: string, format: string, index = 0): Promise<{ path: string, filename: string }> {
  if (!isItemId(id)) throw Object.assign(new Error('Unknown data item'), { status: 404 })
  if (!EXPORT_FORMATS.includes(format)) throw Object.assign(new Error(`Export as ${format} is not offered`), { status: 400 })
  await stat(join(root, `${id}.json`)).catch(() => { throw Object.assign(new Error('Unknown data item'), { status: 404 }) })
  const dir = join(root, 'exports')
  await mkdir(dir, { recursive: true })
  const path = join(dir, `${id}-${randomBytes(4).toString('hex')}.${format}`)
  const { name } = JSON.parse(await runPython(['export', root, id, format, path, String(Math.max(0, Math.trunc(index) || 0))], 15 * 60_000)) as { name: string }
  const safe = String(name || id).replace(/[^\w.\- ()À-￿]/g, '_').slice(0, 120) || id
  return { path, filename: `${safe}.${format}` }
}

/** Removes an item from the Data panel: the app's own files only (pictures, record, kept copy, caches). A file the
 * person imported was copied in, so their own file is never touched. Returns the names removed. */
export async function deleteItem(root: string, id: string): Promise<string[]> {
  if (!isItemId(id)) throw Object.assign(new Error('Unknown data item'), { status: 404 })
  const { readdir } = await import('node:fs/promises')
  const removed: string[] = []
  const own = (name: string) => name === `${id}.json` || (name.startsWith(`${id}-`) && /^\d+\.(png|jpg|webp|gif)$/.test(name.slice(id.length + 1)))
  for (const name of await readdir(root).catch(() => [] as string[])) {
    if (own(name)) { await rm(join(root, name), { force: true }); removed.push(name) }
  }
  if (isImportId(id)) {
    const cached = (name: string) => name.startsWith(`${id}.`) || name.startsWith(`${id}-`)
    for (const name of await readdir(importsDir(root)).catch(() => [] as string[])) {
      if (cached(name)) { await rm(join(importsDir(root), name), { force: true }); removed.push(`imports/${name}`) }
    }
  }
  if (!removed.length) throw Object.assign(new Error('Unknown data item'), { status: 404 })
  return removed
}

// ---- the assistant's view of the data (data_list, data_view in the runtime)
const KEY_INFO = ['magnification', 'pixel_size_nm', 'field_width_um', 'wd_mm', 'eht_kv', 'detector', 'pattern_pixel', 'pixel_size']

/** Every item, newest first, as the assistant sees it: id, what it is, shape, calibration, key numbers, and the
 * path of the file (the kept original of an import, or the picture). */
export async function datasetList(root: string, list: (root: string) => Promise<Array<Record<string, any>>>, limit = 60) {
  const items = await list(root)
  return items.slice(0, limit).map(item => {
    const data = item.data as Record<string, any> | undefined
    const info = Object.fromEntries(KEY_INFO.filter(key => item.info?.[key] !== undefined).map(key => [key, item.info[key]]))
    const extension = data?.name ? extname(String(data.name)).toLowerCase() : ''
    return {
      id: item.callId,
      source: item.tool === 'import' ? 'imported file' : String(item.tool || 'tool').replace(/^mcp__/, '').replace(/__/g, ' '),
      ...data ? { name: data.name, format: data.format, kind: data.kind, shape: data.shape, dtype: data.dtype } : { pictures: item.files.length },
      at: item.at,
      ...info,
      file: data ? join(importsDir(root), `${item.callId}.orig${extension}`) : join(root, item.files[0]),
    }
  })
}

/** One view of an item as a PNG for the assistant, with what it shows and the item's record. */
export async function datasetView(root: string, id: string, options: { index?: number, frame?: number, scan_y?: number, scan_x?: number, log?: boolean } = {}) {
  if (!isItemId(id)) throw new Error(`no data item ${id}; call data_list for the ids`)
  const record = JSON.parse(await readFile(join(root, `${id}.json`), 'utf8').catch(() => { throw new Error(`no data item ${id}; call data_list for the ids`) })) as Record<string, any>
  const data = record.data as Record<string, any> | undefined
  const details = { id, source: record.tool, at: record.at, info: record.info ?? {}, ...data ? { name: data.name, format: data.format, kind: data.kind, shape: data.shape, dtype: data.dtype, axes: data.axes } : {} }
  if (record.tool !== 'import' || !data) {
    const files = record.files as string[]
    const index = Math.min(Math.max(Math.trunc(options.index ?? 0), 0), files.length - 1)
    return { png: await readFile(join(root, files[index]!)), view: { shows: `picture ${index + 1} of ${files.length}` }, details: { ...details, text: record.text } }
  }
  const out = join(importsDir(root), `${id}-view-${randomBytes(4).toString('hex')}.png`)
  try {
    const args = ['render', root, id, out]
    if (options.frame !== undefined) args.push(`frame=${Math.trunc(options.frame)}`)
    if (options.scan_y !== undefined && options.scan_x !== undefined) args.push(`y=${Math.trunc(options.scan_y)}`, `x=${Math.trunc(options.scan_x)}`, `log=${options.log === false ? 0 : 1}`)
    const view = JSON.parse(await runPython(args, 5 * 60_000)) as Record<string, unknown>
    const metadata = Object.entries(data.metadata ?? {}).slice(0, 80)
    return { png: await readFile(out), view, details: { ...details, metadata: Object.fromEntries(metadata) } }
  } finally { await rm(out, { force: true }) }
}
