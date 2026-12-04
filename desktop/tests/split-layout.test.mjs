import { test } from 'node:test'
import assert from 'node:assert/strict'
import { EventEmitter } from 'node:events'
import { SPLIT_LAYOUT_CSS, SPLIT_HANDLE_SCRIPT, SPLIT_KEY, installSplitHandle, useSplitLayout } from '../split-layout.mjs'

test('the twin window gets the split layout and its drag handle on every page load', async () => {
  const inserted = [], scripts = []
  const webContents = Object.assign(new EventEmitter(), {
    insertCSS: async css => { inserted.push(css) }, executeJavaScript: async js => { scripts.push(js) } })
  const window = { webContents }
  assert.equal(useSplitLayout(window), window)
  webContents.emit('dom-ready')
  webContents.emit('dom-ready')
  assert.deepEqual(inserted, [SPLIT_LAYOUT_CSS, SPLIT_LAYOUT_CSS])
  assert.deepEqual(scripts, [SPLIT_HANDLE_SCRIPT, SPLIT_HANDLE_SCRIPT])
  assert.match(SPLIT_LAYOUT_CSS, /\.app > \.screen-col\{grid-column:2/)
  assert.match(SPLIT_LAYOUT_CSS, /var\(--split-left,42%\)/)
})

test('every layout rule outranks the twin page\'s own rules of the same name', () => {
  // Electron inserts this CSS before the page's stylesheet: a plain ".app" rule would lose to the page's ".app".
  const selectors = SPLIT_LAYOUT_CSS.replace(/\/\*[\s\S]*?\*\//g, '').replace(/@(media|container)[^{]*\{/g, '')
    .match(/[^{}]+(?=\{)/g).flatMap(group => group.split(',')).map(s => s.trim()).filter(Boolean)
  assert.ok(selectors.length > 10)
  for (const selector of selectors) assert.match(selector, /^html /, `"${selector}" must start with "html "`)
})

test('a window without web contents (tests, other hosts) is left alone', () => {
  assert.equal(useSplitLayout(undefined), undefined)
  const plain = {}
  assert.equal(useSplitLayout(plain), plain)
})

// A minimal page: just what installSplitHandle touches.
function page() {
  const element = () => Object.assign(new EventEmitter(), {
    style: { props: {}, setProperty(k, v) { this.props[k] = v } }, attrs: {}, classList: { add() {}, remove() {} },
    setAttribute(k, v) { this.attrs[k] = v }, addEventListener(type, fn) { this.on(type, fn) }, removeEventListener(type, fn) { this.off(type, fn) } })
  const app = Object.assign(element(), { children: [], querySelector: () => null, appendChild(child) { this.children.push(child) },
    getBoundingClientRect: () => ({ left: 0, width: 1000 }) })
  const document = { querySelector: s => s === '.app' ? app : null, createElement: () => element(), body: element() }
  return { app, document }
}

test('the saved split comes back, clamped, and arrow keys move and save it', () => {
  const { app, document } = page()
  const store = new Map([[SPLIT_KEY, '90']])
  const storage = { getItem: k => store.get(k) ?? null, setItem: (k, v) => store.set(k, v) }
  assert.equal(installSplitHandle(document, storage, { key: SPLIT_KEY, fallback: 42, min: 25, max: 75 }), true)
  assert.equal(app.style.props['--split-left'], '75%')
  const handle = app.children[0]
  handle.emit('keydown', { key: 'ArrowLeft', shiftKey: true, preventDefault() {} })
  assert.equal(app.style.props['--split-left'], '70%')
  assert.equal(store.get(SPLIT_KEY), '70')
  handle.emit('dblclick')
  assert.equal(store.get(SPLIT_KEY), '42')
})

test('without storage the default split is used', () => {
  const { app, document } = page()
  const broken = { getItem() { throw new Error('blocked') }, setItem() { throw new Error('blocked') } }
  installSplitHandle(document, broken, { key: SPLIT_KEY, fallback: 42, min: 25, max: 75 })
  assert.equal(app.style.props['--split-left'], '42%')
})

test('the SEM twin window gets its own split: 4:3 screen and a separate saved width', async () => {
  const { SEM_SPLIT, SEM_SPLIT_KEY, SEM_SPLIT_LAYOUT_CSS } = await import('../split-layout.mjs')
  const inserted = [], scripts = []
  const webContents = Object.assign(new EventEmitter(), {
    insertCSS: async css => { inserted.push(css) }, executeJavaScript: async js => { scripts.push(js) } })
  useSplitLayout({ webContents }, SEM_SPLIT)
  webContents.emit('dom-ready')
  assert.deepEqual(inserted, [SEM_SPLIT_LAYOUT_CSS])
  assert.match(SEM_SPLIT_LAYOUT_CSS, /\* 4 \/ 3\)/)
  assert.ok(scripts[0].includes(JSON.stringify(SEM_SPLIT_KEY)) && SEM_SPLIT_KEY !== SPLIT_KEY)
})
