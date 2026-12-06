// Split layout for the Talos twin page, as on the SEM twin page: controls on the left, the viewing screen on the
// right and always in view. A handle between the two columns drags the split; the page remembers it (double-click
// goes back to the default). The app adds this style to the twin's window (instrument.mjs), so the vendored page
// (twin/tem_twin3/web/tem-alignment-twin.html) stays a plain copy of tem-alignment-twin. It relies on the page's
// class names (.app, .tabbar, .tabarea, .side, .screen-col, .screen-frame, .screen-box): CHECK when the twin is updated.
// Electron puts insertCSS styles before the page's own stylesheet, so a rule with the same selector as the page's
// (.app, .top, .tabbar, .screen-box) loses to it. Every rule here starts with "html" so it always wins; without that
// the handle moved but the columns kept the page's own layout.
export const SPLIT_LAYOUT_CSS = `
html .top{max-width:1900px}
html .app{max-width:1900px;position:relative;grid-template-columns:var(--split-left,42%) minmax(0,1fr)}

/* The drag handle sits in the gap between the columns (the page's gap is 12px). */
html .split-handle{position:absolute;top:0;bottom:0;left:calc(var(--split-left,42%) + 1px);width:10px;z-index:5;
  cursor:col-resize;touch-action:none;display:flex;justify-content:center}
html .split-handle::before{content:"";width:2px;height:100%;border-radius:1px;background:transparent;transition:background .12s}
html .split-handle:hover::before,html .split-handle.dragging::before{background:var(--accent)}
html .split-handle::after{content:"";position:fixed;top:50vh;width:4px;height:36px;margin-top:-18px;border-radius:2px;
  background:var(--line-2);pointer-events:none}
html .split-handle:hover::after,html .split-handle.dragging::after{background:var(--accent)}
html body.split-dragging{cursor:col-resize;user-select:none}
html body.split-dragging iframe,html body.split-dragging canvas{pointer-events:none}
html .app > .tabbar,html .app > .tabarea,html .app > .side{grid-column:1}
html .tabbar{flex-wrap:wrap;overflow:visible}
/* A narrow controls column (dragged small) drops to one column of controls instead of overflowing. */
html .tabarea{container-type:inline-size}
@container (max-width:600px){html .tabarea .ctl .grid2{grid-column:auto}}

/* The right column stays put while the controls scroll. Below the screen (status, NOMAD upload) scrolls inside the
   column. The page itself (uikit.js) puts the screen and the acquired images side by side in a row (.lv-row) and sizes
   the screen with its own grip, so the screen-frame rule below no longer matches there. */
html .app > .screen-col{grid-column:2;grid-row:1 / span 3;position:sticky;top:8px;align-self:start;
  max-height:calc(100vh - 16px);overflow-y:auto;overscroll-behavior:contain;scrollbar-width:thin}
html .screen-col > .screen-frame{position:sticky;top:0;z-index:2;flex:none}
html .screen-col > .statusbar{flex:none}
/* The square screen fits the window height, leaving room for the status line. */
html .screen-box{max-width:calc(100vh - 110px)}

/* Narrow windows: one column, the screen first. */
@media (max-width:900px){
  html .app{grid-template-columns:minmax(0,1fr)}
  html .app > .tabbar,html .app > .tabarea,html .app > .side{grid-column:1}
  html .app > .screen-col{grid-column:1;grid-row:1;position:static;max-height:none;overflow:visible}
  html .screen-col > .screen-frame{position:relative}
  html .screen-box{max-width:640px}
  html .split-handle{display:none}
}
`

export const SPLIT_KEY = 'edmore.talos.twin.split'
export const SPLIT_DEFAULT = 42
export const SPLIT_MIN = 25, SPLIT_MAX = 75

// Runs in the twin page (serialized, so it may use only its arguments): puts the drag handle into the page's .app
// grid. The split is a percentage of .app's width, so it keeps its proportion when the window is resized.
export function installSplitHandle(document, storage, { key, fallback, min, max }) {
  const app = document.querySelector('.app')
  if (!app || app.querySelector(':scope > .split-handle')) return false
  const clamp = value => Math.min(max, Math.max(min, value))
  const apply = value => app.style.setProperty('--split-left', `${value}%`)
  let saved = NaN
  try { saved = parseFloat(storage?.getItem(key)) } catch {}
  let split = Number.isFinite(saved) ? clamp(saved) : fallback
  apply(split)
  const handle = document.createElement('div')
  handle.className = 'split-handle'
  handle.setAttribute('role', 'separator')
  handle.setAttribute('aria-orientation', 'vertical')
  handle.setAttribute('aria-label', 'Resize controls and screen')
  handle.title = 'Drag to resize the controls and the screen; double-click for the default'
  handle.tabIndex = 0
  const save = () => { try { storage?.setItem(key, String(Math.round(split * 10) / 10)) } catch {} }
  const set = value => { split = clamp(value); apply(split); handle.setAttribute('aria-valuenow', String(Math.round(split))) }
  set(split)
  handle.addEventListener('pointerdown', event => {
    event.preventDefault()
    handle.setPointerCapture?.(event.pointerId)
    handle.classList.add('dragging')
    document.body.classList.add('split-dragging')
    const box = app.getBoundingClientRect()
    const move = e => set((e.clientX - box.left - 6) / box.width * 100)
    const end = () => {
      handle.removeEventListener('pointermove', move)
      handle.classList.remove('dragging')
      document.body.classList.remove('split-dragging')
      save()
    }
    handle.addEventListener('pointermove', move)
    handle.addEventListener('pointerup', end, { once: true })
    handle.addEventListener('pointercancel', end, { once: true })
  })
  handle.addEventListener('dblclick', () => { set(fallback); save() })
  handle.addEventListener('keydown', event => {
    const step = event.shiftKey ? 5 : 1
    if (event.key === 'ArrowLeft') set(split - step)
    else if (event.key === 'ArrowRight') set(split + step)
    else return
    event.preventDefault()
    save()
  })
  app.appendChild(handle)
  return true
}

const handleScript = key => `(${installSplitHandle})(document, (() => { try { return window.localStorage } catch { return null } })(), ${JSON.stringify({ key, fallback: SPLIT_DEFAULT, min: SPLIT_MIN, max: SPLIT_MAX })})`
export const SPLIT_HANDLE_SCRIPT = handleScript(SPLIT_KEY)

// The SEM twin page (vendor/sem-twin/sem_twin/web/sem-twin.html) uses the same class names, but its screen is 4:3
// (the page caps it at 900 px, so a wider right column left it the same size) and its split is remembered apart.
export const SEM_SPLIT_KEY = 'edmore.sem.twin.split'
export const SEM_SPLIT_LAYOUT_CSS = SPLIT_LAYOUT_CSS.replace('html .screen-box{max-width:calc(100vh - 110px)}',
  'html .screen-box{max-width:calc((100vh - 120px) * 4 / 3)}')
export const SEM_SPLIT_HANDLE_SCRIPT = handleScript(SEM_SPLIT_KEY)
export const SEM_SPLIT = { css: SEM_SPLIT_LAYOUT_CSS, script: SEM_SPLIT_HANDLE_SCRIPT }

// Adds the layout and the handle to a twin window each time its page loads (a reload drops inserted styles).
export function useSplitLayout(window, { css = SPLIT_LAYOUT_CSS, script = SPLIT_HANDLE_SCRIPT } = {}) {
  const contents = window?.webContents
  if (!contents?.on) return window
  contents.on('dom-ready', () => {
    contents.insertCSS(css).catch(() => {})
    contents.executeJavaScript?.(script).catch(() => {})
  })
  return window
}
