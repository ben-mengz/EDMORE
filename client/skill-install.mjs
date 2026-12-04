// Installing a whole skill folder (SKILL.md plus its scripts, references and templates), the way Claude Code keeps
// skills: the assistant loads SKILL.md with the skill tool and reads the other files on demand with read.
// Used by the backend's install_skill tool (a GitHub link said in the conversation) and by the desktop control
// panel (Import folder / zip). Nothing here runs a skill's scripts; the assistant may, in its sandboxed shell.
import { cp, lstat, mkdir, readdir, readFile, rename, rm, stat, writeFile } from 'node:fs/promises'
import { dirname, join, posix, relative, resolve, sep } from 'node:path'
import { randomUUID } from 'node:crypto'
import { parseSkillMarkdown } from './skill-format.mjs'

export const LIMITS = { files: 300, totalBytes: 25 * 1024 * 1024, fileBytes: 10 * 1024 * 1024 }
const SKIP = new Set(['.git', '.github', '.DS_Store', 'node_modules', '__pycache__', '.venv'])
const SCRIPT = /\.(py|sh|bash|zsh|ps1|bat|cmd|js|mjs|cjs|ts|rb|pl|r|jl|exe)$/i

/**
 * A GitHub link to a skill: github.com/<o>/<r>[/(blob|tree)/<ref...>/<path>] or raw.githubusercontent.com/<o>/<r>/<ref...>/<path>.
 * The ref may contain slashes, so `rest` keeps the segments after blob/tree (ref and path together).
 */
export function parseGithubUrl(text) {
  let url
  try { url = new URL(String(text).trim()) } catch { throw new Error('Give a GitHub link to a skill (github.com/…).') }
  const parts = url.pathname.split('/').filter(Boolean).map(decodeURIComponent)
  if (url.protocol !== 'https:') throw new Error('Only https links are supported.')
  if (url.hostname === 'raw.githubusercontent.com') {
    if (parts.length < 3) throw new Error('This raw link has no branch.')
    return { owner: parts[0], repo: parts[1], kind: 'raw', rest: parts.slice(2) }
  }
  if (url.hostname !== 'github.com' && url.hostname !== 'www.github.com') throw new Error('Only GitHub links are supported (github.com or raw.githubusercontent.com).')
  if (parts.length < 2) throw new Error('This GitHub link names no repository.')
  const [owner, repo] = parts, kind = parts[2]
  const name = repo.replace(/\.git$/, '')
  if (kind === undefined) return { owner, repo: name, kind: 'repo', rest: [] }
  if (kind !== 'blob' && kind !== 'tree') throw new Error('Link to the repository, a folder (…/tree/…) or a SKILL.md file (…/blob/…).')
  if (parts.length < 4) throw new Error('This GitHub link has no branch.')
  return { owner, repo: name, kind, rest: parts.slice(3) }
}

const api = (owner, repo, path) => `https://api.github.com/repos/${encodeURIComponent(owner)}/${encodeURIComponent(repo)}${path}`
const raw = (owner, repo, ref, path) => `https://raw.githubusercontent.com/${encodeURIComponent(owner)}/${encodeURIComponent(repo)}/${ref.split('/').map(encodeURIComponent).join('/')}/${path.split('/').filter(Boolean).map(encodeURIComponent).join('/')}`

async function getJson(fetch, url, signal) {
  const response = await fetch(url, { headers: { accept: 'application/vnd.github+json', 'user-agent': 'edmore-skill-install' }, signal })
  if (!response.ok) { const error = new Error(`GitHub answered ${response.status} for ${url}`); error.status = response.status; throw error }
  return response.json()
}

async function getBytes(fetch, url, signal, max) {
  const response = await fetch(url, { headers: { 'user-agent': 'edmore-skill-install' }, signal })
  if (!response.ok) { const error = new Error(`GitHub answered ${response.status} for ${url}`); error.status = response.status; throw error }
  const length = Number(response.headers?.get?.('content-length') || 0)
  if (length > max) throw new Error(`${url} is larger than ${Math.round(max / 1048576)} MB.`)
  const body = Buffer.from(await response.arrayBuffer())
  if (body.length > max) throw new Error(`${url} is larger than ${Math.round(max / 1048576)} MB.`)
  return body
}

/** The skill folder in the repository's file tree: the folder holding SKILL.md, or the single SKILL.md below `start`. */
export function chooseSkillDir(paths, start) {
  const prefix = start ? `${start}/` : ''
  if (start.endsWith('SKILL.md') && paths.includes(start)) return posix.dirname(start) === '.' ? '' : posix.dirname(start)
  if (paths.includes(`${prefix}SKILL.md`)) return start
  const found = paths.filter(path => path.startsWith(prefix) && path.endsWith('/SKILL.md')).map(path => posix.dirname(path))
  if (found.length === 1) return found[0]
  if (found.length > 1) {
    const list = found.slice(0, 30).map(dir => `- ${dir}`).join('\n')
    throw Object.assign(new Error(`This link holds ${found.length} skills. Say which one to install (link to its folder):\n${list}`), { choices: found })
  }
  throw new Error('No SKILL.md found at this link.')
}

/** Relative file paths a Markdown text mentions (links and `code` spans), for the fallback when GitHub's API is unavailable. */
export function mentionedPaths(markdown) {
  const out = new Set()
  const add = value => {
    let path = value.trim().replace(/^<|>$/g, '').split(/[?#]/)[0].replace(/^\.\//, '').replace(/^\//, '')
    if (!path || /^[a-z]+:/i.test(path) || path.includes('..') || path.endsWith('/') || !/\.[A-Za-z0-9]{1,6}$/.test(path)) return
    if (/[\s*{}$<>|]/.test(path)) return
    out.add(path)
  }
  for (const match of markdown.matchAll(/\]\(([^)\s]+)(?:\s+"[^"]*")?\)/g)) add(match[1])
  for (const match of markdown.matchAll(/`([^`\n]+)`/g)) add(match[1])
  // Paths written against the skill's folder: <skill-dir>/scripts/x.py, {baseDir}/x, $SKILL_DIR/x.
  for (const match of markdown.matchAll(/(?:<skill[-_ ]?dir>|\{(?:baseDir|skill_dir|SKILL_DIR)\}|\$\{?SKILL_DIR\}?)\/([\w./-]+)/gi)) add(match[1])
  for (const match of markdown.matchAll(/(?:^|[\s(])((?:\.\/)?(?:scripts|references|templates|assets|examples|resources|reference|template)\/[\w./-]+)/gm)) add(match[1])
  return [...out]
}

/**
 * Find the skill a GitHub link points to and list its files.
 * Uses GitHub's tree API (one request); when that fails (rate limit, blocked) it falls back to raw files:
 * SKILL.md and the files SKILL.md and its Markdown files mention.
 */
export async function resolveGithubSkill(link, { fetch = globalThis.fetch, signal } = {}) {
  const parsed = parseGithubUrl(link)
  const { owner, repo } = parsed
  const candidates = []
  if (parsed.kind === 'repo') {
    let ref
    try { ref = (await getJson(fetch, api(owner, repo, ''), signal)).default_branch } catch {}
    for (const name of ref ? [ref] : ['main', 'master']) candidates.push({ ref: name, path: '' })
  } else {
    // A ref may contain slashes: try the shortest ref first, as GitHub does.
    for (let i = 1; i <= parsed.rest.length; i++) candidates.push({ ref: parsed.rest.slice(0, i).join('/'), path: parsed.rest.slice(i).join('/') })
  }
  let apiError
  for (const { ref, path } of candidates) {
    let tree
    try { tree = await getJson(fetch, api(owner, repo, `/git/trees/${encodeURIComponent(ref)}?recursive=1`), signal) }
    catch (error) { apiError = error; if (error.status === 404 || error.status === 422) continue; break }
    const blobs = (tree.tree || []).filter(entry => entry.type === 'blob' && entry.mode !== '120000')
    const dir = chooseSkillDir(blobs.map(entry => entry.path), path.replace(/\/+$/, ''))
    const prefix = dir ? `${dir}/` : ''
    const files = blobs.filter(entry => entry.path.startsWith(prefix))
      .map(entry => ({ path: entry.path.slice(prefix.length), size: entry.size ?? 0, url: raw(owner, repo, ref, entry.path) }))
      .filter(file => !file.path.split('/').some(part => SKIP.has(part)))
    return { source: `https://github.com/${owner}/${repo}/tree/${ref}${dir ? `/${dir}` : ''}`, owner, repo, ref, dir, files, complete: !tree.truncated }
  }
  if (apiError && apiError.status !== 404 && apiError.status !== 422) return resolveFromRaw(parsed, candidates, { fetch, signal })
  throw new Error(`Could not find ${owner}/${repo} on GitHub (is it public?).`)
}

async function resolveFromRaw(parsed, candidates, { fetch, signal }) {
  const { owner, repo } = parsed
  for (const { ref, path } of candidates) {
    const dir = path.endsWith('SKILL.md') ? posix.dirname(path).replace(/^\.$/, '') : path.replace(/\/+$/, '')
    const at = file => raw(owner, repo, ref, dir ? `${dir}/${file}` : file)
    let skill
    try { skill = await getBytes(fetch, at('SKILL.md'), signal, LIMITS.fileBytes) } catch (error) { if (error.status === 404) continue; throw error }
    const files = [{ path: 'SKILL.md', size: skill.length, url: at('SKILL.md'), body: skill }]
    const seen = new Set(['SKILL.md'])
    const queue = mentionedPaths(skill.toString('utf8'))
    while (queue.length && files.length < LIMITS.files) {
      const file = queue.shift()
      if (seen.has(file)) continue
      seen.add(file)
      let body
      try { body = await getBytes(fetch, at(file), signal, LIMITS.fileBytes) } catch (error) { if (error.status === 404) continue; throw error }
      files.push({ path: file, size: body.length, url: at(file), body })
      if (/\.md$/i.test(file)) queue.push(...mentionedPaths(body.toString('utf8')).map(next => posix.join(posix.dirname(file), next)).filter(next => !next.startsWith('..')))
    }
    return { source: `https://github.com/${owner}/${repo}/tree/${ref}${dir ? `/${dir}` : ''}`, owner, repo, ref, dir, files, complete: false }
  }
  throw new Error(`No SKILL.md found at this link in ${owner}/${repo}.`)
}

function safeRelative(path) {
  const clean = posix.normalize(path.replaceAll('\\', '/'))
  if (!clean || clean.startsWith('../') || clean === '..' || posix.isAbsolute(clean) || /^[A-Za-z]:/.test(clean) || clean.split('/').some(part => part === '' || part === '.' || part === '..')) throw new Error(`Unsafe file path in the skill: ${path}`)
  return clean
}

/** Download a resolved skill into a new folder below `stagingRoot`. Returns that folder. */
export async function downloadSkill(resolved, stagingRoot, { fetch = globalThis.fetch, signal } = {}) {
  if (resolved.files.length > LIMITS.files) throw new Error(`The skill has ${resolved.files.length} files; at most ${LIMITS.files} are allowed.`)
  const declared = resolved.files.reduce((sum, file) => sum + (file.size || 0), 0)
  if (declared > LIMITS.totalBytes) throw new Error(`The skill is ${Math.round(declared / 1048576)} MB; at most ${LIMITS.totalBytes / 1048576} MB are allowed.`)
  const target = join(stagingRoot, randomUUID())
  await mkdir(target, { recursive: true })
  let total = 0
  try {
    for (const file of resolved.files) {
      const path = safeRelative(file.path)
      const body = file.body ?? await getBytes(fetch, file.url, signal, LIMITS.fileBytes)
      total += body.length
      if (total > LIMITS.totalBytes) throw new Error(`The skill is larger than ${LIMITS.totalBytes / 1048576} MB.`)
      await mkdir(dirname(join(target, path)), { recursive: true })
      await writeFile(join(target, path), body)
    }
  } catch (error) { await rm(target, { recursive: true, force: true }); throw error }
  return target
}

/** Copy a local skill folder into a new folder below `stagingRoot` (no symbolic links, same limits as a download). */
export async function stageLocalFolder(source, stagingRoot) {
  const root = resolve(source)
  if (!(await stat(root)).isDirectory()) throw new Error('Choose a folder that holds SKILL.md.')
  const files = []
  const walk = async dir => {
    for (const entry of await readdir(dir, { withFileTypes: true })) {
      if (SKIP.has(entry.name)) continue
      const path = join(dir, entry.name)
      if (entry.isSymbolicLink()) continue
      if (entry.isDirectory()) await walk(path)
      else if (entry.isFile()) {
        files.push(path)
        if (files.length > LIMITS.files) throw new Error(`The folder has more than ${LIMITS.files} files.`)
      }
    }
  }
  await walk(root)
  const target = join(stagingRoot, randomUUID())
  await mkdir(target, { recursive: true })
  let total = 0
  try {
    for (const path of files) {
      const size = (await lstat(path)).size
      total += size
      if (size > LIMITS.fileBytes || total > LIMITS.totalBytes) throw new Error('The skill folder is too large.')
      const name = relative(root, path).split(sep).join('/')
      await mkdir(dirname(join(target, name)), { recursive: true })
      await cp(path, join(target, name))
    }
  } catch (error) { await rm(target, { recursive: true, force: true }); throw error }
  return target
}

/** The staged folder holding SKILL.md: the folder itself, or its single subfolder that has one (a zip often wraps one). */
export async function findSkillRoot(dir) {
  const has = async path => { try { return (await stat(join(path, 'SKILL.md'))).isFile() } catch { return false } }
  if (await has(dir)) return dir
  const found = []
  const walk = async (path, depth) => {
    if (depth > 3) return
    for (const entry of await readdir(path, { withFileTypes: true })) {
      if (!entry.isDirectory() || SKIP.has(entry.name)) continue
      const child = join(path, entry.name)
      if (await has(child)) found.push(child)
      else await walk(child, depth + 1)
    }
  }
  await walk(dir, 1)
  if (found.length === 1) return found[0]
  if (found.length > 1) throw new Error(`This holds ${found.length} skills (${found.map(path => relative(dir, path)).join(', ')}). Import one folder at a time.`)
  throw new Error('No SKILL.md found.')
}

/** Check a staged skill folder: SKILL.md's name and description, and the files it brings. */
export async function inspectSkill(dir) {
  const markdown = await readFile(join(dir, 'SKILL.md'), 'utf8')
  const { front } = parseSkillMarkdown(markdown)
  const files = []
  const walk = async (path, prefix) => {
    for (const entry of await readdir(path, { withFileTypes: true })) {
      const name = prefix ? `${prefix}/${entry.name}` : entry.name
      if (entry.isDirectory()) await walk(join(path, entry.name), name)
      else files.push({ path: name, size: (await stat(join(path, entry.name))).size })
    }
  }
  await walk(dir, '')
  files.sort((a, b) => Number(b.path === 'SKILL.md') - Number(a.path === 'SKILL.md') || a.path.localeCompare(b.path))
  return {
    name: front.name,
    description: front.description.trim(),
    files,
    scripts: files.filter(file => SCRIPT.test(file.path)).map(file => file.path),
    bytes: files.reduce((sum, file) => sum + file.size, 0),
  }
}

/**
 * Move a staged skill folder into `skillsRoot/<name>`. An existing custom skill of that name is replaced only with
 * `replace`; `reserved` names (the app's built-in skills) are never replaced. Returns the installed folder.
 */
export async function installSkill(stagedDir, skillsRoot, { name, replace = false, reserved = [] }) {
  if (!/^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(name) || name.length > 64) throw new Error(`Invalid skill name "${name}".`)
  if (reserved.includes(name)) throw new Error(`"${name}" is a built-in skill and cannot be replaced.`)
  await mkdir(skillsRoot, { recursive: true })
  if ((await lstat(skillsRoot)).isSymbolicLink()) throw new Error('The skills folder is a symbolic link.')
  const target = join(skillsRoot, name)
  let existing = false
  try { const info = await lstat(target); existing = true; if (info.isSymbolicLink()) throw new Error(`${target} is a symbolic link.`) }
  catch (error) { if (error.code !== 'ENOENT') throw error }
  if (existing && !replace) throw Object.assign(new Error(`A skill named "${name}" is already installed.`), { code: 'EXISTS' })
  const old = join(skillsRoot, `.old-${randomUUID()}`)
  if (existing) await rename(target, old)
  try { await rename(stagedDir, target) }
  catch (error) {
    if (error.code !== 'EXDEV') { if (existing) await rename(old, target); throw error }
    await cp(stagedDir, target, { recursive: true }); await rm(stagedDir, { recursive: true, force: true })
  }
  if (existing) await rm(old, { recursive: true, force: true })
  return target
}
