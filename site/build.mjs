// Builds the documentation site into site/dist from docs/*.md and site/index.html.
import { cp, mkdir, readFile, rm, writeFile } from 'node:fs/promises'
import { dirname, join, normalize, relative } from 'node:path'
import { fileURLToPath } from 'node:url'
import { marked } from 'marked'

const site = dirname(fileURLToPath(import.meta.url))
const root = join(site, '..')
const docs = join(root, 'docs')
const dist = join(site, 'dist')
const repo = `https://github.com/ben-mengz/EDMORE/blob/${process.env.GITHUB_REF_NAME || 'main'}`

export const sections = [
  ['Use the app', [['getting-started', 'Getting started'], ['digital-twin', 'Digital twins'], ['twins-ports-and-tools', 'Ports, MCP and tool editor']]],
  ['Cookbook', [['cookbook/README', 'Overview'], ['cookbook/1-digital-twins', '1. Drive the twins from Python'], ['cookbook/2-mcp', '2. Use the MCP servers'],
    ['cookbook/3-skills', '3. Import a skill'], ['cookbook/4-plugins', '4. Install a plugin'], ['cookbook/5-workbench', '5. The Python Workbench'],
    ['cookbook/6-tango', '6. Control the twins through Tango'], ['cookbook/7-plugin-page', '7. Give a plugin its own page'],
    ['cookbook/8-build-a-plugin', '8. Build your own plugin'], ['cookbook/9-free-lens-control', '9. Free lens control of the TEM'],
    ['cookbook/10-ui-layouts', '10. Vendor-like UI layouts'], ['cookbook/10-ui-layouts-controls', '10a. Every control per layout'],
    ['cookbook/11-twin-manual', '11. User manual of the twins'], ['cookbook/12-voice-control', '12. Operate the twins by voice']]],
  ['Reference', [['cookbook/reference/mcp-tools', 'MCP tools of both twins'], ['cookbook/reference/tem-api', 'TEM twin: OpenScript API'],
    ['cookbook/reference/sem-api', 'SEM twin: SmartSEM EM API'], ['cookbook/reference/README', 'How the reference is made']]],
  ['How it works', [['architecture', 'Architecture'], ['harness-design', 'Harness design'], ['desktop-app', 'Desktop app']]],
  ['Build on it', [['cordis-plugins', 'Developing Cordis plugins'], ['development', 'Development'], ['open-source', 'Open-source projects']]],
  ['Get involved', [['problems-to-solve', 'Problems to be solved']]],
]
const pages = sections.flatMap(([, items]) => items)
// docs/cookbook/2-mcp.md is published as cookbook-2-mcp.html: every page sits next to style.css.
export const file = id => `${id.replace(/\//g, '-')}.html`

// A link to a published page stays on the site; anything else in the repository goes to GitHub.
export function rewriteLink(href, from = 'docs') {
  if (/^(https?:|mailto:|#)/.test(href)) return href
  const [path, anchor] = href.split('#')
  const target = normalize(join(from, path))
  const hash = anchor ? `#${anchor}` : ''
  if (target === 'README.md') return `hackathon.html${hash}`
  const page = /^docs\/(.+)\.md$/.exec(target)?.[1]
  if (page && pages.some(([id]) => id === page)) return `${file(page)}${hash}`
  if (target.startsWith('docs/diagrams/') || target.startsWith('docs/cookbook/images/')) return target.slice('docs/'.length)
  return `${repo}/${target}${hash}`
}

// Matches GitHub's heading anchors, so links work the same on the site and in the repository.
const slug = text => text.replace(/[`*]/g, '').trim().toLowerCase().replace(/[^\w\- ]/g, '').replace(/ /g, '-')

function renderPage(id, title, markdown) {
  // The first lines of each document are its title and a navigation row; the site has its own.
  const body = markdown.replace(/^(<!--.*-->\n+)?# .*\n+(<!--.*-->\n+)?(\[(Documentation home|Cookbook)\].*\n+)?/, '')
  const from = dirname(join('docs', id))
  const renderer = new marked.Renderer()
  const link = renderer.link.bind(renderer)
  const image = renderer.image.bind(renderer)
  renderer.link = token => link({ ...token, href: rewriteLink(token.href, from) })
  renderer.image = token => image({ ...token, href: rewriteLink(token.href, from) })
  renderer.heading = ({ tokens, depth, text }) =>
    `<h${depth} id="${slug(text)}">${renderer.parser.parseInline(tokens)}</h${depth}>\n`
  // Raw HTML in the Markdown (pictures in tables) gets the same link rewriting.
  const html = marked.parse(body, { renderer, gfm: true }).replace(/(<img[^>]* src=")([^"]+)"/g, (_, tag, src) => `${tag}${rewriteLink(src, from)}"`)
  const nav = sections.map(([name, items]) => `<h2>${name}</h2><ul>${items.map(([page, label]) =>
    `<li><a href="${file(page)}"${page === id ? ' aria-current="page"' : ''}>${label}</a></li>`).join('')}</ul>`).join('')
  const at = pages.findIndex(([page]) => page === id)
  const next = pages[at + 1]
  return `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>${title} · Microscopy Hackathon 3</title>
<link rel="stylesheet" href="style.css">
</head>
<body class="doc">
<header class="bar"><nav><a class="brand" href="hackathon.html">Microscopy Hackathon 3</a><a href="getting-started.html">Get started</a><a href="cookbook.html">Cookbook</a><a href="architecture.html">Architecture</a><a href="cordis-plugins.html">Plugins</a><a href="problems-to-solve.html">Problems to be solved</a></nav></header>
<div class="layout">
<details class="side" open><summary>Documentation</summary>${nav}</details>
<main><h1>${title}</h1>${html}${next ? `<a class="next" href="${file(next[0])}"><span>Next</span>${next[1]}</a>` : ''}</main>
</div>
<script>if (matchMedia('(max-width: 760px)').matches) document.querySelector('.side').open = false</script>
</body>
</html>
`
}

export async function build() {
  await rm(dist, { recursive: true, force: true })
  await mkdir(join(dist, 'diagrams'), { recursive: true })
  await cp(join(site, 'index.html'), join(dist, 'index.html'))
  for (const page of ['style.css', 'show.css', 'cookbook.html', 'hackathon.html', 'edmore.css', 'schedule.html', 'showcase.js']) await cp(join(site, page), join(dist, page))
  await cp(join(site, 'media'), join(dist, 'media'), { recursive: true })
  await cp(join(docs, 'cookbook', 'images'), join(dist, 'cookbook', 'images'), { recursive: true })
  await cp(join(docs, 'diagrams'), join(dist, 'diagrams'), { recursive: true, filter: file => !file.endsWith('.excalidraw') })
  await writeFile(join(dist, '.nojekyll'), '')
  for (const [id, title] of pages) {
    const markdown = await readFile(join(docs, `${id}.md`), 'utf8')
    await writeFile(join(dist, file(id)), renderPage(id, title, markdown))
  }
  return relative(root, dist)
}

if (process.argv[1] === fileURLToPath(import.meta.url)) console.log(`Built ${await build()}`)
