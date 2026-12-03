// The Data panel: every picture the tools returned, laid out like a microscopy data browser. One display with zoom,
// pan, contrast and a scale bar; a histogram to set the contrast; an Info inspector with the numbers the tool sent
// (magnification, pixel size, ...); and the list of data items, newest first. Written for this app (no code from
// other programs). The pictures and their records come from /api/edmore/data-items (backend/src/tool-pictures.ts).

const el = (tag, className, text) => {
  const node = document.createElement(tag)
  if (className) node.className = className
  if (text !== undefined) node.textContent = text
  return node
}

const storage = {
  get(key, fallback) { try { return localStorage.getItem(key) ?? fallback } catch { return fallback } },
  set(key, value) { try { localStorage.setItem(key, value) } catch {} },
}

export function toolName(name) {
  const match = /^mcp__(.+?)__(.+)$/.exec(name || '')
  return match ? { server: match[1].replace(/_/g, ' '), tool: match[2] } : { server: '', tool: name || 'picture' }
}

const pictureUrl = file => `/api/edmore/tool-pictures/${encodeURIComponent(file)}`

/** The entries of the list: one per picture, newest call first, a call's pictures in order. */
export function dataEntries(items) {
  return items.flatMap(item => item.files.map((file, index) => {
    const spectrum = item.arguments?.fft === true && item.files.length > 1 && index === item.files.length - 1
    const name = toolName(item.tool).tool
    return {
      key: `${item.callId}/${index}`, item, file, index, spectrum,
      title: spectrum ? `${name} · power spectrum` : item.files.length > 1 ? `${name} · ${index + 1}` : name,
    }
  }))
}

/** A scale bar of a round length (1, 2 or 5 × 10^n nm) about a fifth of the visible width. */
export function scaleBar(pixelSizeNm, screenPixelsPerImagePixel, visibleWidth) {
  if (!(pixelSizeNm > 0) || !(screenPixelsPerImagePixel > 0)) return undefined
  const target = (visibleWidth / 5) / screenPixelsPerImagePixel * pixelSizeNm
  const power = 10 ** Math.floor(Math.log10(target))
  const nm = [5, 2, 1].map(step => step * power).find(value => value <= target) ?? power
  const label = nm >= 1e6 ? `${+(nm / 1e6).toPrecision(3)} mm` : nm >= 1000 ? `${+(nm / 1000).toPrecision(3)} µm` : nm >= 1 ? `${+nm.toPrecision(3)} nm` : `${+(nm * 10).toPrecision(3)} Å`
  return { nm, label, pixels: nm / pixelSizeNm * screenPixelsPerImagePixel }
}

/** Grey levels (0-255) of an image and their histogram. */
function greyLevels(image) {
  const canvas = document.createElement('canvas')
  canvas.width = image.naturalWidth; canvas.height = image.naturalHeight
  const context = canvas.getContext('2d', { willReadFrequently: true })
  context.drawImage(image, 0, 0)
  const { data } = context.getImageData(0, 0, canvas.width, canvas.height)
  const grey = new Uint8Array(canvas.width * canvas.height)
  const histogram = new Uint32Array(256)
  let colour = false
  for (let i = 0, j = 0; j < grey.length; i += 4, j++) {
    const r = data[i], g = data[i + 1], b = data[i + 2]
    if (!colour && (r !== g || g !== b)) colour = true
    const value = Math.round(0.299 * r + 0.587 * g + 0.114 * b)
    grey[j] = value; histogram[value]++
  }
  return { grey, histogram, colour, rgba: data, width: canvas.width, height: canvas.height }
}

function percentile(histogram, total, fraction) {
  let sum = 0
  for (let level = 0; level < 256; level++) { sum += histogram[level]; if (sum >= total * fraction) return level }
  return 255
}

export function createDataPanel({ workspace, conversationCallIds = () => [] }) {
  const panel = el('aside', 'data-panel')
  panel.id = 'dataPanel'
  panel.hidden = true
  panel.setAttribute('aria-label', 'Data')

  const resize = el('div', 'data-resize'); resize.title = 'Drag to resize'
  const head = el('div', 'data-head')
  const heading = el('strong', '', 'Data')
  const count = el('span', 'data-count')
  const scope = el('select', 'data-scope'); scope.setAttribute('aria-label', 'Show')
  scope.append(new Option('All pictures', 'all'), new Option('This conversation', 'conversation'))
  scope.value = storage.get('edmore-data-scope', 'all')
  const close = el('button', 'data-close', '×'); close.type = 'button'; close.title = 'Close the Data panel'; close.setAttribute('aria-label', 'Close the Data panel')
  head.append(heading, count, scope, close)

  const display = el('div', 'data-display')
  const canvas = el('canvas'); canvas.setAttribute('aria-label', 'Selected picture')
  const empty = el('p', 'data-empty', 'Pictures that tools return appear here. Ask the assistant to take an image.')
  const readout = el('div', 'data-readout')
  const tools = el('div', 'data-tools')
  const fit = el('button', '', 'Fit'); fit.type = 'button'; fit.title = 'Fit the picture to the display (double-click)'
  const actual = el('button', '', '1:1'); actual.type = 'button'; actual.title = 'One picture pixel per screen pixel'
  const save = el('a', 'data-save', 'Save'); save.title = 'Save the picture as it came from the tool'
  tools.append(fit, actual, save)
  display.append(canvas, empty, readout, tools)

  const contrast = el('div', 'data-contrast')
  const histogramCanvas = el('canvas'); histogramCanvas.height = 44; histogramCanvas.setAttribute('aria-label', 'Histogram: drag the lines to set the contrast')
  const contrastRow = el('div', 'data-contrast-row')
  const levels = el('span', 'data-levels')
  const auto = el('button', '', 'Auto'); auto.type = 'button'; auto.title = 'Stretch the contrast to 0.5–99.5 % of the pixels'
  const full = el('button', '', 'Full'); full.type = 'button'; full.title = 'The full range, 0–255'
  contrastRow.append(levels, auto, full)
  contrast.append(histogramCanvas, contrastRow)

  const info = el('details', 'data-info'); info.open = storage.get('edmore-data-info', 'open') === 'open'
  const infoSummary = el('summary', '', 'Info')
  const infoBody = el('dl')
  info.append(infoSummary, infoBody)

  const list = el('div', 'data-list'); list.setAttribute('role', 'listbox'); list.setAttribute('aria-label', 'Data items')

  panel.append(resize, head, display, contrast, info, list)
  workspace.append(panel)

  let entries = [], selected, picture, view = { scale: 1, x: 0, y: 0 }, lo = 0, hi = 255, adjusted, loadToken = 0
  const width = Number(storage.get('edmore-data-width', '460'))
  workspace.style.setProperty('--data-width', `${Math.min(Math.max(width || 460, 320), 1200)}px`)

  // ---- display
  function sizeCanvas(target, box) {
    const ratio = window.devicePixelRatio || 1
    const w = Math.max(1, Math.round(box.clientWidth * ratio)), h = Math.max(1, Math.round((box === display ? box.clientHeight : target.height / ratio || 44) * ratio))
    if (target.width !== w) target.width = w
    if (box === display && target.height !== h) target.height = h
    return ratio
  }

  function fitView() {
    if (!picture) return
    const ratio = sizeCanvas(canvas, display)
    const scale = Math.min(canvas.width / picture.width, canvas.height / picture.height) / ratio
    view = { scale, x: (canvas.width / ratio - picture.width * scale) / 2, y: (canvas.height / ratio - picture.height * scale) / 2 }
    draw()
  }

  function applyContrast() {
    if (!picture) return
    const lut = new Uint8ClampedArray(256)
    const span = Math.max(1, hi - lo)
    for (let level = 0; level < 256; level++) lut[level] = (level - lo) / span * 255
    const image = new ImageData(picture.width, picture.height)
    const out = image.data, source = picture.rgba
    for (let i = 0; i < out.length; i += 4) {
      if (picture.colour) { out[i] = lut[source[i]]; out[i + 1] = lut[source[i + 1]]; out[i + 2] = lut[source[i + 2]] }
      else { const v = lut[source[i]]; out[i] = v; out[i + 1] = v; out[i + 2] = v }
      out[i + 3] = 255
    }
    adjusted ??= document.createElement('canvas')
    adjusted.width = picture.width; adjusted.height = picture.height
    adjusted.getContext('2d').putImageData(image, 0, 0)
    levels.textContent = `${lo} – ${hi}`
    drawHistogram()
    draw()
  }

  function draw() {
    const ratio = sizeCanvas(canvas, display)
    const context = canvas.getContext('2d')
    context.setTransform(1, 0, 0, 1, 0, 0)
    context.clearRect(0, 0, canvas.width, canvas.height)
    if (!picture || !adjusted) return
    context.setTransform(ratio, 0, 0, ratio, 0, 0)
    context.imageSmoothingEnabled = view.scale < 2
    context.drawImage(adjusted, view.x, view.y, picture.width * view.scale, picture.height * view.scale)
    const pixel = Number(selected?.item.info?.pixel_size_nm)
    const bar = selected?.spectrum ? undefined : scaleBar(pixel, view.scale, canvas.width / ratio)
    if (bar) {
      const w = canvas.width / ratio, h = canvas.height / ratio
      const x = w - 16 - bar.pixels, y = h - 18
      context.fillStyle = 'rgba(0,0,0,.55)'
      context.fillRect(x - 8, y - 20, bar.pixels + 16, 30)
      context.fillStyle = '#fff'
      context.fillRect(x, y, bar.pixels, 4)
      context.font = '12px system-ui, sans-serif'; context.textAlign = 'center'; context.textBaseline = 'bottom'
      context.fillText(bar.label, x + bar.pixels / 2, y - 3)
    }
  }

  function drawHistogram() {
    const ratio = window.devicePixelRatio || 1
    histogramCanvas.width = Math.max(1, Math.round(contrast.clientWidth * ratio))
    histogramCanvas.height = Math.round(44 * ratio)
    const context = histogramCanvas.getContext('2d')
    const w = histogramCanvas.width, h = histogramCanvas.height
    context.clearRect(0, 0, w, h)
    if (!picture) return
    const style = getComputedStyle(panel)
    const counts = Array.from(picture.histogram, value => Math.log1p(value))
    const top = Math.max(...counts) || 1
    context.fillStyle = style.getPropertyValue('--data-hist').trim() || '#8a8a8a'
    for (let level = 0; level < 256; level++) {
      const barHeight = counts[level] / top * (h - 2)
      context.fillRect(level / 256 * w, h - barHeight, Math.max(1, w / 256), barHeight)
    }
    context.fillStyle = style.getPropertyValue('--data-mark').trim() || '#c96442'
    for (const level of [lo, hi]) context.fillRect(level / 255 * (w - 2 * ratio), 0, 2 * ratio, h)
  }

  // ---- interaction on the picture
  let drag
  canvas.addEventListener('pointerdown', event => {
    if (!picture) return
    drag = { x: event.clientX, y: event.clientY, view: { ...view } }
    canvas.setPointerCapture(event.pointerId)
    canvas.classList.add('dragging')
  })
  canvas.addEventListener('pointermove', event => {
    if (drag) {
      view = { ...drag.view, x: drag.view.x + event.clientX - drag.x, y: drag.view.y + event.clientY - drag.y }
      draw()
    }
    if (!picture) return
    const box = canvas.getBoundingClientRect()
    const x = Math.floor((event.clientX - box.left - view.x) / view.scale), y = Math.floor((event.clientY - box.top - view.y) / view.scale)
    if (x < 0 || y < 0 || x >= picture.width || y >= picture.height) { readout.textContent = ''; return }
    const pixel = Number(selected?.item.info?.pixel_size_nm)
    const where = pixel > 0 && !selected.spectrum ? ` · ${(x * pixel).toFixed(1)}, ${(y * pixel).toFixed(1)} nm` : ''
    readout.textContent = `x ${x}, y ${y}${where} · ${picture.grey[y * picture.width + x]}`
  })
  const endDrag = () => { drag = undefined; canvas.classList.remove('dragging') }
  canvas.addEventListener('pointerup', endDrag)
  canvas.addEventListener('pointercancel', endDrag)
  canvas.addEventListener('pointerleave', () => { readout.textContent = '' })
  canvas.addEventListener('wheel', event => {
    if (!picture) return
    event.preventDefault()
    const box = canvas.getBoundingClientRect()
    const cx = event.clientX - box.left, cy = event.clientY - box.top
    const factor = Math.exp(-event.deltaY * (event.deltaMode === 1 ? 0.05 : 0.0015))
    const scale = Math.min(Math.max(view.scale * factor, 0.02), 64)
    view = { scale, x: cx - (cx - view.x) * scale / view.scale, y: cy - (cy - view.y) * scale / view.scale }
    draw()
  }, { passive: false })
  canvas.addEventListener('dblclick', fitView)
  fit.addEventListener('click', fitView)
  actual.addEventListener('click', () => {
    if (!picture) return
    const ratio = window.devicePixelRatio || 1
    const scale = 1 / ratio
    view = { scale, x: (canvas.width / ratio - picture.width * scale) / 2, y: (canvas.height / ratio - picture.height * scale) / 2 }
    draw()
  })

  // ---- contrast
  let contrastDrag
  const histogramLevel = event => {
    const box = histogramCanvas.getBoundingClientRect()
    return Math.round(Math.min(Math.max((event.clientX - box.left) / box.width, 0), 1) * 255)
  }
  histogramCanvas.addEventListener('pointerdown', event => {
    if (!picture) return
    const level = histogramLevel(event)
    contrastDrag = Math.abs(level - lo) <= Math.abs(level - hi) ? 'lo' : 'hi'
    histogramCanvas.setPointerCapture(event.pointerId)
    histogramCanvas.dispatchEvent(new PointerEvent('pointermove', event))
  })
  histogramCanvas.addEventListener('pointermove', event => {
    if (!contrastDrag) return
    const level = histogramLevel(event)
    if (contrastDrag === 'lo') lo = Math.min(level, hi - 1); else hi = Math.max(level, lo + 1)
    applyContrast()
  })
  histogramCanvas.addEventListener('pointerup', () => { contrastDrag = undefined })
  histogramCanvas.addEventListener('dblclick', () => { lo = 0; hi = 255; applyContrast() })
  auto.addEventListener('click', () => {
    if (!picture) return
    const total = picture.width * picture.height
    lo = percentile(picture.histogram, total, 0.005); hi = Math.max(lo + 1, percentile(picture.histogram, total, 0.995))
    applyContrast()
  })
  full.addEventListener('click', () => { lo = 0; hi = 255; applyContrast() })

  // ---- info
  function renderInfo(entry) {
    infoBody.replaceChildren()
    if (!entry) return
    const row = (name, value) => {
      if (value === undefined || value === null || value === '') return
      const shown = typeof value === 'number' && !Number.isInteger(value) ? String(+value.toPrecision(5))
        : typeof value === 'object' ? JSON.stringify(value) : String(value)
      infoBody.append(el('dt', '', name), el('dd', '', shown))
    }
    const label = toolName(entry.item.tool)
    row('Tool', label.tool)
    row('From', label.server)
    row('Time', entry.item.at ? new Date(entry.item.at).toLocaleString() : '')
    if (picture) row('Size', `${picture.width} × ${picture.height} px`)
    if (entry.spectrum) row('Shows', 'power spectrum (log) of the picture before it')
    for (const [name, value] of Object.entries(entry.item.info || {})) row(name.replace(/_/g, ' '), value)
    if (entry.item.arguments && Object.keys(entry.item.arguments).length) row('Arguments', entry.item.arguments)
    row('Text', entry.item.text)
  }
  info.addEventListener('toggle', () => storage.set('edmore-data-info', info.open ? 'open' : 'closed'))

  // ---- list
  function visibleEntries() {
    if (scope.value !== 'conversation') return entries
    const calls = new Set(conversationCallIds())
    return entries.filter(entry => calls.has(entry.item.callId))
  }

  function renderList() {
    const shown = visibleEntries()
    count.textContent = shown.length ? String(shown.length) : ''
    list.replaceChildren(...shown.map(entry => {
      const row = el('button', 'data-item'); row.type = 'button'; row.dataset.key = entry.key
      row.setAttribute('role', 'option'); row.setAttribute('aria-selected', String(entry.key === selected?.key))
      const thumb = el('img'); thumb.src = pictureUrl(entry.file); thumb.alt = ''; thumb.loading = 'lazy'
      const text = el('span', 'data-item-text')
      text.append(el('span', 'data-item-title', entry.title),
        el('span', 'data-item-meta', [toolName(entry.item.tool).server, entry.item.at ? new Date(entry.item.at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) : '', entry.item.info?.magnification].filter(Boolean).join(' · ')))
      row.append(thumb, text)
      row.addEventListener('click', () => select(entry.key))
      return row
    }))
    if (!shown.length) list.append(el('p', 'data-empty-list', scope.value === 'conversation' ? 'No pictures in this conversation yet.' : 'No pictures yet.'))
    empty.hidden = Boolean(selected)
  }

  async function select(key) {
    const entry = entries.find(row => row.key === key)
    if (!entry) return
    selected = entry
    for (const row of list.querySelectorAll('.data-item')) row.setAttribute('aria-selected', String(row.dataset.key === key))
    list.querySelector(`[data-key="${CSS.escape(key)}"]`)?.scrollIntoView({ block: 'nearest' })
    empty.hidden = true
    save.href = pictureUrl(entry.file); save.download = entry.file
    const token = ++loadToken
    const image = new Image()
    image.src = pictureUrl(entry.file)
    try { await image.decode() } catch { if (token === loadToken) { picture = undefined; draw(); renderInfo(entry) } return }
    if (token !== loadToken) return
    picture = greyLevels(image)
    const total = picture.width * picture.height
    // Pictures open with their contrast stretched, as a camera view does.
    lo = percentile(picture.histogram, total, 0.005); hi = Math.max(lo + 1, percentile(picture.histogram, total, 0.995))
    renderInfo(entry)
    fitView()
    applyContrast()
  }

  async function refresh() {
    try {
      const response = await fetch('/api/edmore/data-items')
      if (!response.ok) return
      const { items = [] } = await response.json()
      entries = dataEntries(items)
      if (selected) selected = entries.find(entry => entry.key === selected.key)
      renderList()
    } catch {}
  }

  scope.addEventListener('change', () => { storage.set('edmore-data-scope', scope.value); renderList() })

  // ---- open, close, resize
  const listeners = new Set()
  function setOpen(open) {
    panel.hidden = !open
    document.body.classList.toggle('data-open', open)
    storage.set('edmore-data-open', open ? '1' : '0')
    listeners.forEach(listener => listener(open))
    if (open) requestAnimationFrame(() => { fitView(); drawHistogram() })
  }
  close.addEventListener('click', () => setOpen(false))
  new ResizeObserver(() => { if (!panel.hidden) { draw(); drawHistogram() } }).observe(display)

  resize.addEventListener('pointerdown', event => {
    resize.setPointerCapture(event.pointerId)
    const start = event.clientX, startWidth = panel.getBoundingClientRect().width
    const move = moveEvent => {
      const next = Math.min(Math.max(startWidth + start - moveEvent.clientX, 320), Math.max(320, window.innerWidth - 480))
      workspace.style.setProperty('--data-width', `${Math.round(next)}px`)
    }
    const up = () => {
      resize.removeEventListener('pointermove', move); resize.removeEventListener('pointerup', up)
      storage.set('edmore-data-width', String(Math.round(panel.getBoundingClientRect().width)))
    }
    resize.addEventListener('pointermove', move); resize.addEventListener('pointerup', up)
  })

  if (storage.get('edmore-data-open', '0') === '1') setOpen(true)
  void refresh()

  return {
    element: panel,
    isOpen: () => !panel.hidden,
    onToggle: listener => listeners.add(listener),
    toggle: () => setOpen(panel.hidden),
    open: () => setOpen(true),
    refresh: renderList,
    /** Show one picture of a call, opening the panel. */
    async show(callId, index = 0) {
      setOpen(true)
      if (!entries.some(entry => entry.key === `${callId}/${index}`)) await refresh()
      await select(`${callId}/${index}`)
    },
    /** A tool returned pictures: list them and show the first. */
    async added(callId) {
      await refresh()
      setOpen(true)
      await select(`${callId}/0`)
    },
  }
}
