import { test } from 'node:test'
import assert from 'node:assert/strict'
import { mkdtemp, mkdir, readFile, rm, writeFile, readdir } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { chooseSkillDir, mentionedPaths, parseGithubUrl, resolveGithubSkill, stageLocalFolder, findSkillRoot, inspectSkill, installSkill } from '../../../skill-install.mjs'
import { SkillInstaller } from '../src/skill-install.ts'

const skillMd = '---\nname: paper-deep-reader\ndescription: Explain one paper.\n---\n\n# Paper\n\nRead [the protocol](references/reading-protocol.md) and run `scripts/extract_pdf_assets.py`.\n'
const repoFiles = {
  'README.md': '# repo',
  'SKILL.md': skillMd,
  'references/reading-protocol.md': 'See [template](report-template.md).',
  'references/report-template.md': '# Template',
  'scripts/extract_pdf_assets.py': 'print("hi")\n',
  '.github/workflows/ci.yml': 'x',
}

// A fake GitHub: the tree API and raw files of Linwei-Chen/paper-deep-reader-skill on main.
function fakeGithub({ api = true, files = repoFiles, branch = 'main' } = {}) {
  const calls = []
  const fetch = async url => {
    calls.push(url)
    const reply = (status, body) => ({ ok: status === 200, status, headers: new Map(), json: async () => body, arrayBuffer: async () => Buffer.from(body) })
    if (url.startsWith('https://api.github.com/')) {
      if (!api) return reply(403, { message: 'rate limit' })
      if (url.endsWith('/paper-deep-reader-skill')) return reply(200, { default_branch: branch })
      const match = /\/git\/trees\/([^?]+)\?recursive=1$/.exec(url)
      if (match && decodeURIComponent(match[1]) === branch) return reply(200, { tree: Object.entries(files).map(([path, body]) => ({ path, type: 'blob', mode: '100644', size: body.length })), truncated: false })
      return reply(404, { message: 'Not Found' })
    }
    const prefix = `https://raw.githubusercontent.com/Linwei-Chen/paper-deep-reader-skill/${branch}/`
    if (url.startsWith(prefix)) {
      const path = decodeURIComponent(url.slice(prefix.length))
      return path in files ? reply(200, files[path]) : reply(404, '404')
    }
    return reply(404, '404')
  }
  return { fetch, calls }
}

test('GitHub links are understood', () => {
  assert.deepEqual(parseGithubUrl('https://github.com/Linwei-Chen/paper-deep-reader-skill/blob/main/SKILL.md'), { owner: 'Linwei-Chen', repo: 'paper-deep-reader-skill', kind: 'blob', rest: ['main', 'SKILL.md'] })
  assert.equal(parseGithubUrl('https://github.com/o/r.git').repo, 'r')
  assert.equal(parseGithubUrl('https://raw.githubusercontent.com/o/r/main/x/SKILL.md').kind, 'raw')
  assert.throws(() => parseGithubUrl('https://gitlab.com/o/r'), /Only GitHub/)
  assert.throws(() => parseGithubUrl('http://github.com/o/r'), /https/)
  assert.throws(() => parseGithubUrl('https://github.com/o/r/issues/1'), /folder/)
})

test('the skill folder is the one holding SKILL.md, or the single one below the link', () => {
  assert.equal(chooseSkillDir(['SKILL.md', 'a.md'], ''), '')
  assert.equal(chooseSkillDir(['skills/x/SKILL.md', 'skills/x/s.py'], ''), 'skills/x')
  assert.equal(chooseSkillDir(['skills/x/SKILL.md'], 'skills/x/SKILL.md'), 'skills/x')
  assert.throws(() => chooseSkillDir(['skills/x/SKILL.md', 'skills/y/SKILL.md'], 'skills'), /2 skills[\s\S]*skills\/y/)
  assert.throws(() => chooseSkillDir(['README.md'], ''), /No SKILL.md/)
})

test('paths mentioned in Markdown are found', () => {
  assert.deepEqual(mentionedPaths(skillMd).sort(), ['references/reading-protocol.md', 'scripts/extract_pdf_assets.py'])
  assert.deepEqual(mentionedPaths('python3 <skill-dir>/scripts/validate_report.py OUTPUT/report.md and $SKILL_DIR/a/b.sh'), ['scripts/validate_report.py', 'a/b.sh'])
  assert.deepEqual(mentionedPaths('[x](https://e.com/a.md) [y](../up.md) `rm -rf /`'), [])
})

test('a blob link to SKILL.md brings the whole skill folder', async () => {
  const { fetch } = fakeGithub()
  const skill = await resolveGithubSkill('https://github.com/Linwei-Chen/paper-deep-reader-skill/blob/main/SKILL.md', { fetch })
  assert.equal(skill.ref, 'main'); assert.equal(skill.dir, ''); assert.equal(skill.complete, true)
  assert.deepEqual(skill.files.map(file => file.path).sort(), ['README.md', 'SKILL.md', 'references/reading-protocol.md', 'references/report-template.md', 'scripts/extract_pdf_assets.py'])
})

test('a branch name with a slash and a skill in a subfolder', async () => {
  const files = { 'skills/one/SKILL.md': skillMd, 'skills/one/scripts/a.py': 'x' }
  const { fetch } = fakeGithub({ files, branch: 'feature/x' })
  const skill = await resolveGithubSkill('https://github.com/Linwei-Chen/paper-deep-reader-skill/tree/feature/x/skills', { fetch })
  assert.equal(skill.ref, 'feature/x'); assert.equal(skill.dir, 'skills/one')
  assert.deepEqual(skill.files.map(file => file.path).sort(), ['SKILL.md', 'scripts/a.py'])
})

test('without the GitHub API, SKILL.md and the files it mentions are downloaded', async () => {
  const { fetch } = fakeGithub({ api: false })
  const skill = await resolveGithubSkill('https://github.com/Linwei-Chen/paper-deep-reader-skill/blob/main/SKILL.md', { fetch })
  assert.equal(skill.complete, false)
  assert.deepEqual(skill.files.map(file => file.path).sort(), ['SKILL.md', 'references/reading-protocol.md', 'references/report-template.md', 'scripts/extract_pdf_assets.py'])
})

test('install_skill installs the folder only after the person agrees', async () => {
  const root = await mkdtemp(join(tmpdir(), 'skill-install-'))
  try {
    const { fetch } = fakeGithub()
    const builtin = join(root, 'builtin'); await mkdir(join(builtin, 'sem-picture'), { recursive: true })
    const installer = new SkillInstaller({ fetch, skillsRoot: join(root, 'skills'), stagingRoot: join(root, 'staging'), builtinRoot: builtin })
    const url = 'https://github.com/Linwei-Chen/paper-deep-reader-skill/blob/main/SKILL.md'

    // No: nothing is installed and the staging folder is cleaned.
    let pending = installer.request(url, { callId: 'call-1' })
    while (!installer.list('call-1').length) await new Promise(resolve => setTimeout(resolve, 5))
    const ask = installer.list('call-1')[0]
    assert.equal(ask.name, 'paper-deep-reader'); assert.deepEqual(ask.scripts, ['scripts/extract_pdf_assets.py']); assert.equal(ask.exists, false)
    assert.ok(installer.decide(ask.id, false))
    assert.equal((await pending).installed, false)
    assert.deepEqual(await readdir(join(root, 'staging')), [])
    await assert.rejects(readdir(join(root, 'skills')), /ENOENT/)

    // Yes: the whole folder lands in skills/<name>.
    pending = installer.request(url, { callId: 'call-2' })
    while (!installer.list('call-2').length) await new Promise(resolve => setTimeout(resolve, 5))
    installer.decide(installer.list('call-2')[0].id, true)
    const done = await pending
    assert.equal(done.installed, true)
    assert.equal(done.directory, join(root, 'skills', 'paper-deep-reader'))
    assert.equal(await readFile(join(done.directory, 'scripts', 'extract_pdf_assets.py'), 'utf8'), 'print("hi")\n')
    assert.equal(await readFile(join(done.directory, 'SKILL.md'), 'utf8'), skillMd)
    await assert.rejects(readFile(join(done.directory, '.github', 'workflows', 'ci.yml')), /ENOENT/)

    // Again: the person is told it replaces the installed one.
    pending = installer.request(url, { callId: 'call-3' })
    while (!installer.list('call-3').length) await new Promise(resolve => setTimeout(resolve, 5))
    assert.equal(installer.list('call-3')[0].exists, true)
    installer.decide(installer.list('call-3')[0].id, true)
    assert.equal((await pending).installed, true)
    assert.deepEqual((await readdir(join(root, 'skills'))), ['paper-deep-reader'])

    // Stopping the conversation cancels the wait.
    const controller = new AbortController()
    pending = installer.request(url, { callId: 'call-4', signal: controller.signal })
    while (!installer.list('call-4').length) await new Promise(resolve => setTimeout(resolve, 5))
    controller.abort()
    await assert.rejects(pending, /cancelled/)
    assert.deepEqual(installer.list(), [])
  } finally { await rm(root, { recursive: true, force: true }) }
})

test('a built-in skill name cannot be replaced', async () => {
  const root = await mkdtemp(join(tmpdir(), 'skill-install-'))
  try {
    const files = { 'SKILL.md': '---\nname: sem-picture\ndescription: x\n---\nbody\n' }
    const { fetch } = fakeGithub({ files })
    const builtin = join(root, 'builtin'); await mkdir(join(builtin, 'sem-picture'), { recursive: true })
    const installer = new SkillInstaller({ fetch, skillsRoot: join(root, 'skills'), stagingRoot: join(root, 'staging'), builtinRoot: builtin })
    await assert.rejects(installer.request('https://github.com/Linwei-Chen/paper-deep-reader-skill'), /built-in/)
    assert.deepEqual(await readdir(join(root, 'staging')), [])
  } finally { await rm(root, { recursive: true, force: true }) }
})

test('a local folder or unpacked zip is staged, checked and installed', async () => {
  const root = await mkdtemp(join(tmpdir(), 'skill-local-'))
  try {
    const source = join(root, 'unzipped', 'paper-deep-reader-skill-main')
    for (const [path, body] of Object.entries(repoFiles)) { await mkdir(join(source, path, '..'), { recursive: true }); await writeFile(join(source, path), body) }
    const staged = await stageLocalFolder(join(root, 'unzipped'), join(root, 'staging'))
    const skillRoot = await findSkillRoot(staged)
    const skill = await inspectSkill(skillRoot)
    assert.equal(skill.name, 'paper-deep-reader')
    assert.equal(skill.files[0].path, 'SKILL.md')
    const target = await installSkill(skillRoot, join(root, 'skills'), { name: skill.name })
    assert.equal(await readFile(join(target, 'references', 'report-template.md'), 'utf8'), '# Template')
    await assert.rejects(installSkill(skillRoot, join(root, 'skills'), { name: skill.name }), /already installed/)
    await assert.rejects(installSkill(skillRoot, join(root, 'skills'), { name: 'Bad Name' }), /Invalid skill name/)
  } finally { await rm(root, { recursive: true, force: true }) }
})
