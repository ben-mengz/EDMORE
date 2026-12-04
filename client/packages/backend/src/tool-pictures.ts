// Keeps the pictures that tools return, so the workspace can show them on the tool's card in the conversation.
// They are kept whether or not the model reads images: a text-only model gets a placeholder, the user still sees
// the picture. Files live under DSH_HOME/edmore/tool-pictures, named by the tool call's id.
import type { Context } from '@deepseek-ai/cordis'
import { mkdir, readdir, readFile, stat, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import { homedir } from 'node:os'
import { datasetList, datasetView } from './data-import.ts'

export const name = 'edmore-tool-pictures'

const types: Record<string, string> = { 'image/png': 'png', 'image/jpeg': 'jpg', 'image/webp': 'webp', 'image/gif': 'gif' }
const contentTypes: Record<string, string> = { png: 'image/png', jpg: 'image/jpeg', webp: 'image/webp', gif: 'image/gif' }
const MAX_PICTURES = 8
const MAX_BYTES = 20 * 1024 * 1024

export const picturesRoot = () => join(process.env.DSH_HOME || join(homedir(), '.dsh'), 'edmore', 'tool-pictures')

/** A call id as a file name: anything outside [A-Za-z0-9_-] is replaced, so it cannot leave the folder. */
export const safeCallId = (callId: string) => callId.replace(/[^A-Za-z0-9_-]/g, '_').slice(0, 120)

/** The image blocks of a tool's raw MCP result. */
export function pictureBlocks(value: unknown): Array<{ data: Buffer, ext: string }> {
  const content = (value as { content?: unknown } | undefined)?.content
  if (!Array.isArray(content)) return []
  const pictures: Array<{ data: Buffer, ext: string }> = []
  for (const block of content) {
    if (pictures.length >= MAX_PICTURES) break
    if (block?.type !== 'image' || typeof block.data !== 'string') continue
    const ext = types[String(block.mimeType)]
    if (!ext) continue
    const data = Buffer.from(block.data, 'base64')
    if (data.length > 0 && data.length <= MAX_BYTES) pictures.push({ data, ext })
  }
  return pictures
}

/** What a call's text blocks say about its pictures: the JSON objects merged (magnification, pixel size, ...), and
 * the plain text, for the Data panel's Info. */
export function pictureInfo(value: unknown): { info: Record<string, unknown>, text: string } {
  const result = value as { content?: unknown, structuredContent?: unknown } | undefined
  const info: Record<string, unknown> = {}
  const texts: string[] = []
  const merge = (candidate: unknown) => {
    if (candidate && typeof candidate === 'object' && !Array.isArray(candidate)) Object.assign(info, candidate)
  }
  for (const block of Array.isArray(result?.content) ? result!.content as any[] : []) {
    if (block?.type !== 'text' || typeof block.text !== 'string') continue
    try { merge(JSON.parse(block.text)) } catch { texts.push(block.text) }
  }
  const structured = result?.structuredContent as { result?: unknown } | undefined
  if (structured && typeof structured === 'object') {
    if (Array.isArray(structured.result)) structured.result.forEach(merge)
    else merge(structured.result ?? structured)
  }
  return { info, text: texts.join('\n').slice(0, 4000) }
}

export interface PictureMeta { tool?: string, arguments?: unknown, at?: string }

export async function savePictures(root: string, callId: string, value: unknown, meta: PictureMeta = {}): Promise<string[]> {
  const pictures = pictureBlocks(value)
  if (!pictures.length) return []
  await mkdir(root, { recursive: true })
  const id = safeCallId(callId)
  const files = pictures.map((picture, index) => `${id}-${index}.${picture.ext}`)
  await Promise.all(pictures.map((picture, index) => writeFile(join(root, files[index]!), picture.data)))
  const record = { callId, tool: meta.tool ?? '', arguments: meta.arguments ?? null, at: meta.at ?? new Date().toISOString(), files, ...pictureInfo(value) }
  await writeFile(join(root, `${id}.json`), JSON.stringify(record))
  return files
}

export interface DataItem { callId: string, tool: string, arguments: unknown, at: string, files: string[], info: Record<string, unknown>, text: string, data?: Record<string, unknown> }

/** Every kept tool call with pictures, newest first: the Data panel's list. Pictures kept before their calls had a
 * record are listed with the file's time and no Info. */
export async function listDataItems(root: string, limit = 300): Promise<DataItem[]> {
  let names: string[]
  try { names = await readdir(root) } catch (error: any) { if (error.code === 'ENOENT') return []; throw error }
  const groups = new Map<string, string[]>()
  for (const file of names) {
    const match = /^([A-Za-z0-9_-]+)-(\d+)\.(png|jpg|webp|gif)$/.exec(file)
    if (match) groups.set(match[1]!, [...groups.get(match[1]!) ?? [], file])
  }
  const items = await Promise.all([...groups].map(async ([id, files]): Promise<DataItem> => {
    files.sort((a, b) => Number(/-(\d+)\./.exec(a)![1]) - Number(/-(\d+)\./.exec(b)![1]))
    try {
      const record = JSON.parse(await readFile(join(root, `${id}.json`), 'utf8'))
      return { callId: String(record.callId ?? id), tool: String(record.tool ?? ''), arguments: record.arguments ?? null,
        at: String(record.at ?? ''), files, info: record.info ?? {}, text: String(record.text ?? ''),
        ...record.data && typeof record.data === 'object' ? { data: record.data } : {} }
    } catch {
      const at = (await stat(join(root, files[0]!)).catch(() => undefined))?.mtime.toISOString() ?? ''
      return { callId: id, tool: '', arguments: null, at, files, info: {}, text: '' }
    }
  }))
  return items.sort((a, b) => b.at.localeCompare(a.at)).slice(0, limit)
}

/** The saved pictures of one tool call, in order. */
export async function listPictures(root: string, callId: string): Promise<string[]> {
  const id = safeCallId(callId)
  let names: string[]
  try { names = await readdir(root) } catch (error: any) { if (error.code === 'ENOENT') return []; throw error }
  const pattern = new RegExp(`^${id}-(\\d+)\\.(png|jpg|webp|gif)$`)
  return names.flatMap(file => { const match = pattern.exec(file); return match ? [{ file, index: Number(match[1]) }] : [] })
    .sort((a, b) => a.index - b.index).map(row => row.file)
}

/** One saved picture's bytes and type, or undefined for a name that is not a saved picture. */
export async function readPicture(root: string, file: string): Promise<{ body: Buffer, type: string } | undefined> {
  const match = /^[A-Za-z0-9_-]+-\d+\.(png|jpg|webp|gif)$/.exec(file)
  if (!match) return undefined
  try { return { body: await readFile(join(root, file)), type: contentTypes[match[1]!]! } }
  catch (error: any) { if (error.code === 'ENOENT') return undefined; throw error }
}

export function apply(ctx: Context) {
  const root = picturesRoot()
  // The assistant's data_list and data_view (runtime services.ts) read the same items as the Data panel.
  ctx.provide('edmoreDataset' as any, {
    list: () => datasetList(root, listDataItems as any),
    view: (id: string, options: Record<string, unknown>) => datasetView(root, id, options as any),
  } as any)
  ctx.on('tools/result' as any, (exec: { callId?: string, rootCallId?: string, name?: string, arguments?: unknown }, result: { isError?: boolean, value?: unknown }) => {
    if (result?.isError || typeof exec?.callId !== 'string') return
    savePictures(root, exec.callId, result.value, { tool: exec.name, arguments: exec.arguments }).catch(error => ctx.logger?.warn?.(`tool pictures of ${exec.name}: ${error.message}`))
  })
}
