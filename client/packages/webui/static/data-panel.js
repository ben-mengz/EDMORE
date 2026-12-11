// The Data panel: the pictures the tools returned and the files the person imports, laid out like a microscopy data
// browser. A display with zoom, pan, contrast and a scale bar; a histogram to set the contrast; an Info inspector with
// the numbers the tool sent or the file's own metadata; and the list of data items, newest first.
// Imports (PNG, JPEG, TIFF incl. 16-bit, .npy, .dm3, .dm4, .emd) are read by the app's Python (backend
// data-import.ts, desktop/runtime/edmore_data.py); the panel then works on their real values (float32 planes), so the
// contrast of 16-bit or float data is set on the data, not on an 8-bit copy. A 3D stack gets a frame slider; 4D-STEM
// data (scan y, scan x, ky, kx) shows the summed (or virtual detector) image with a pick, and the diffraction pattern
// at the pick, as in a microscopy data browser. Written for this app (no code from other programs).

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

export const IMPORT_TYPES = ['.png', '.jpg', '.jpeg', '.tif', '.tiff', '.npy', '.dm3', '.dm4', '.emd']

export function toolName(name) {
  const match = /^mcp__(.+?)__(.+)$/.exec(name || '')
  return match ? { server: match[1].replace(/_/g, ' '), tool: match[2] } : { server: '', tool: name || 'picture' }
}

const pictureUrl = file => `/api/edmore/tool-pictures/${encodeURIComponent(file)}`
const isImport = item => item?.tool === 'import' && item?.data && typeof item.data === 'object'

/** The entries of the list: one per picture, newest first, a call's pictures in order. */
export function dataEntries(items) {
  return items.flatMap(item => item.files.map((file, index) => {
    if (isImport(item)) {
      return { key: `${item.callId}/${index}`, item, file, index, spectrum: false, imported: true, title: item.data.name || 'imported data' }
    }
    const spectrum = item.arguments?.fft === true && item.files.length > 1 && index === item.files.length - 1
    const name = toolName(item.tool).tool
    return {
      key: `${item.callId}/${index}`, item, file, index, spectrum, imported: false,
      title: spectrum ? `${name} · power spectrum` : item.files.length > 1 ? `${name} · ${index + 1}` : name,
    }
  }))
}

/** A scale bar of a round length (1, 2 or 5 × 10^n) about a fifth of the visible width. With `units` other than nm
 * (a diffraction pattern in 1/nm, mrad, ...), the bar is in those units. */
export function scaleBar(pixelSize, screenPixelsPerImagePixel, visibleWidth, units = 'nm') {
  if (!(pixelSize > 0) || !(screenPixelsPerImagePixel > 0)) return undefined
  const target = (visibleWidth / 5) / screenPixelsPerImagePixel * pixelSize
  const power = 10 ** Math.floor(Math.log10(target))
  const length = [5, 2, 1].map(step => step * power).find(value => value <= target) ?? power
  let label
  if (units === 'nm') {
    label = length >= 1e6 ? `${+(length / 1e6).toPrecision(3)} mm` : length >= 1000 ? `${+(length / 1000).toPrecision(3)} µm` : length >= 1 ? `${+length.toPrecision(3)} nm` : `${+(length * 10).toPrecision(3)} Å`
  } else label = `${+length.toPrecision(3)} ${units}`
  return { nm: length, length, label, pixels: length / pixelSize * screenPixelsPerImagePixel }
}

/** Minimum, maximum and a 256-bin histogram of finite values. */
export function statistics(values) {
  let min = Infinity, max = -Infinity
  for (let i = 0; i < values.length; i++) { const v = values[i]; if (v < min) min = v; if (v > max) max = v }
  if (!Number.isFinite(min)) { min = 0; max = 1 }
  if (max <= min) max = min + 1
  const histogram = new Uint32Array(256), scale = 255.999 / (max - min)
  for (let i = 0; i < values.length; i++) { const v = values[i]; if (v >= min && v <= max) histogram[Math.floor((v - min) * scale)]++ }
  return { min, max, histogram }
}

/** The values at fractions `low` and `high` of the sorted finite values (from a sample of at most 200 000). */
export function percentiles(values, low = 0.005, high = 0.995) {
  const step = Math.max(1, Math.floor(values.length / 200000))
  const sample = []
  for (let i = 0; i < values.length; i += step) if (Number.isFinite(values[i])) sample.push(values[i])
  if (!sample.length) return [0, 1]
  sample.sort((a, b) => a - b)
  const at = fraction => sample[Math.min(sample.length - 1, Math.max(0, Math.round(fraction * (sample.length - 1))))]
  const lo = at(low), hi = at(high)
  return hi > lo ? [lo, hi] : [sample[0], sample[sample.length - 1] > sample[0] ? sample[sample.length - 1] : sample[0] + 1]
}

/** A picture from float values: grey, with its statistics. `log` shows log(1 + v - min), for diffraction patterns. */
export function planePicture(width, height, raw, log = false) {
  let values = raw
  if (log) {
    let min = Infinity
    for (let i = 0; i < raw.length; i++) if (raw[i] < min) min = raw[i]
    values = new Float32Array(raw.length)
    for (let i = 0; i < raw.length; i++) values[i] = Math.log1p(Math.max(0, raw[i] - min))
  }
  return { width, height, colour: false, raw, values, log, ...statistics(values) }
}

/** A picture from a decoded image: grey levels 0-255, or colour. */
function imagePicture(image) {
  const canvas = document.createElement('canvas')
  canvas.width = image.naturalWidth; canvas.height = image.naturalHeight
  const context = canvas.getContext('2d', { willReadFrequently: true })
  context.drawImage(image, 0, 0)
  const { data } = context.getImageData(0, 0, canvas.width, canvas.height)
  const values = new Float32Array(canvas.width * canvas.height)
  let colour = false
  for (let i = 0, j = 0; j < values.length; i += 4, j++) {
    const r = data[i], g = data[i + 1], b = data[i + 2]
    if (!colour && (r !== g || g !== b)) colour = true
    values[j] = Math.round(0.299 * r + 0.587 * g + 0.114 * b)
  }
  const stats = statistics(values)
  return { width: canvas.width, height: canvas.height, colour, rgba: data, raw: values, values, ...stats, min: 0, max: 255, histogram: rebin(values, 0, 255) }
}

function rebin(values, min, max) {
  const histogram = new Uint32Array(256), scale = 255.999 / (max - min)
  for (let i = 0; i < values.length; i++) { const v = values[i]; if (v >= min && v <= max) histogram[Math.floor((v - min) * scale)]++ }
  return histogram
}

const formatValue = value => {
  if (!Number.isFinite(value)) return String(value)
  const magnitude = Math.abs(value)
  return magnitude !== 0 && (magnitude >= 1e5 || magnitude < 1e-3) ? value.toExponential(3) : String(+value.toPrecision(5))
}

/** The centre of a diffraction pattern: the centroid of the pixels above half the maximum. */
export function patternCentre(width, height, values) {
  let max = -Infinity
  for (let i = 0; i < values.length; i++) if (values[i] > max) max = values[i]
  let sx = 0, sy = 0, sw = 0
  for (let y = 0; y < height; y++) for (let x = 0; x < width; x++) {
    const v = values[y * width + x]
    if (v >= max / 2) { sx += x * v; sy += y * v; sw += v }
  }
  return sw > 0 ? { cx: sx / sw, cy: sy / sw } : { cx: (width - 1) / 2, cy: (height - 1) / 2 }
}

async function fetchPlane(url, options) {
  const response = await fetch(url, options)
  if (!response.ok) {
    let message = response.statusText
    try { message = (await response.json()).error || message } catch {}
    throw new Error(message)
  }
  const width = Number(response.headers.get('x-width')), height = Number(response.headers.get('x-height'))
  return { width, height, values: new Float32Array(await response.arrayBuffer()) }
}

// ---- one display: a canvas with its own picture, view (zoom/pan), contrast and overlay
function makeViewer(box, { readout, overlay, scale, onClick, onDragMarker }) {
  const canvas = el('canvas')
  box.prepend(canvas)
  const viewer = { canvas, picture: undefined, view: { scale: 1, x: 0, y: 0 }, lo: 0, hi: 255, adjusted: undefined }

  function size() {
    const ratio = window.devicePixelRatio || 1
    const w = Math.max(1, Math.round(box.clientWidth * ratio)), h = Math.max(1, Math.round(box.clientHeight * ratio))
    if (canvas.width !== w) canvas.width = w
    if (canvas.height !== h) canvas.height = h
    return ratio
  }
  viewer.fit = () => {
    const picture = viewer.picture
    if (!picture) return viewer.draw()
    const ratio = size()
    const s = Math.min(canvas.width / picture.width, canvas.height / picture.height) / ratio
    viewer.view = { scale: s, x: (canvas.width / ratio - picture.width * s) / 2, y: (canvas.height / ratio - picture.height * s) / 2 }
    viewer.draw()
  }
  viewer.actual = () => {
    const picture = viewer.picture
    if (!picture) return
    const ratio = size(), s = 1 / ratio
    viewer.view = { scale: s, x: (canvas.width / ratio - picture.width * s) / 2, y: (canvas.height / ratio - picture.height * s) / 2 }
    viewer.draw()
  }
  viewer.autoContrast = () => { if (viewer.picture) [viewer.lo, viewer.hi] = percentiles(viewer.picture.values) }
  viewer.render = () => {
    const picture = viewer.picture
    if (!picture) { viewer.adjusted = undefined; return viewer.draw() }
    const image = new ImageData(picture.width, picture.height)
    const out = image.data, span = Math.max(viewer.hi - viewer.lo, 1e-12), lo = viewer.lo
    if (picture.colour) {
      const lut = new Uint8ClampedArray(256)
      for (let level = 0; level < 256; level++) lut[level] = (level - lo) / span * 255
      const source = picture.rgba
      for (let i = 0; i < out.length; i += 4) { out[i] = lut[source[i]]; out[i + 1] = lut[source[i + 1]]; out[i + 2] = lut[source[i + 2]]; out[i + 3] = 255 }
    } else {
      const values = picture.values, k = 255 / span
      for (let i = 0, j = 0; j < values.length; i += 4, j++) {
        const v = (values[j] - lo) * k
        const g = v > 255 ? 255 : v > 0 ? v : 0
        out[i] = g; out[i + 1] = g; out[i + 2] = g; out[i + 3] = 255
      }
    }
    viewer.adjusted ??= document.createElement('canvas')
    viewer.adjusted.width = picture.width; viewer.adjusted.height = picture.height
    viewer.adjusted.getContext('2d').putImageData(image, 0, 0)
    viewer.draw()
  }
  viewer.toScreen = (px, py) => ({ x: viewer.view.x + px * viewer.view.scale, y: viewer.view.y + py * viewer.view.scale })
  viewer.toPicture = event => {
    const rect = canvas.getBoundingClientRect()
    return { x: (event.clientX - rect.left - viewer.view.x) / viewer.view.scale, y: (event.clientY - rect.top - viewer.view.y) / viewer.view.scale }
  }
  viewer.draw = () => {
    const ratio = size()
    const context = canvas.getContext('2d')
    context.setTransform(1, 0, 0, 1, 0, 0)
    context.clearRect(0, 0, canvas.width, canvas.height)
    const picture = viewer.picture
    if (!picture || !viewer.adjusted) return
    context.setTransform(ratio, 0, 0, ratio, 0, 0)
    context.imageSmoothingEnabled = viewer.view.scale < 2
    context.drawImage(viewer.adjusted, viewer.view.x, viewer.view.y, picture.width * viewer.view.scale, picture.height * viewer.view.scale)
    overlay?.(context, viewer)
    const calibration = scale?.()
    const bar = calibration && scaleBar(calibration.size, viewer.view.scale, canvas.width / ratio, calibration.units)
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

  let drag
  canvas.addEventListener('pointerdown', event => {
    if (!viewer.picture) return
    const marker = onDragMarker?.hit(viewer, event)
    drag = { x: event.clientX, y: event.clientY, view: { ...viewer.view }, moved: false, marker }
    canvas.setPointerCapture(event.pointerId)
    canvas.classList.add('dragging')
  })
  canvas.addEventListener('pointermove', event => {
    if (drag) {
      if (Math.abs(event.clientX - drag.x) + Math.abs(event.clientY - drag.y) > 3) drag.moved = true
      if (drag.marker) onDragMarker.move(viewer, event)
      else if (drag.moved) { viewer.view = { ...drag.view, x: drag.view.x + event.clientX - drag.x, y: drag.view.y + event.clientY - drag.y }; viewer.draw() }
    }
    const picture = viewer.picture
    if (!picture || !readout) return
    const p = viewer.toPicture(event), x = Math.floor(p.x), y = Math.floor(p.y)
    if (x < 0 || y < 0 || x >= picture.width || y >= picture.height) { readout.textContent = ''; return }
    const calibration = scale?.()
    const where = calibration?.size > 0 ? ` · ${formatValue(x * calibration.size)}, ${formatValue(y * calibration.size)} ${calibration.units}` : ''
    readout.textContent = `x ${x}, y ${y}${where} · ${formatValue(picture.raw[y * picture.width + x])}`
  })
  const end = event => {
    if (drag && !drag.moved && !drag.marker && onClick && event.type === 'pointerup') onClick(viewer, event)
    if (drag?.marker) onDragMarker.end?.(viewer, event)
    drag = undefined
    canvas.classList.remove('dragging')
  }
  canvas.addEventListener('pointerup', end)
  canvas.addEventListener('pointercancel', end)
  canvas.addEventListener('pointerleave', () => { if (readout) readout.textContent = '' })
  canvas.addEventListener('wheel', event => {
    if (!viewer.picture) return
    event.preventDefault()
    const rect = canvas.getBoundingClientRect()
    const cx = event.clientX - rect.left, cy = event.clientY - rect.top
    const factor = Math.exp(-event.deltaY * (event.deltaMode === 1 ? 0.05 : 0.0015))
    const s = Math.min(Math.max(viewer.view.scale * factor, 0.02), 64)
    viewer.view = { scale: s, x: cx - (cx - viewer.view.x) * s / viewer.view.scale, y: cy - (cy - viewer.view.y) * s / viewer.view.scale }
    viewer.draw()
  }, { passive: false })
  canvas.addEventListener('dblclick', viewer.fit)
  new ResizeObserver(() => viewer.draw()).observe(box)
  return viewer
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
  const importButton = el('button', 'data-import', 'Import'); importButton.type = 'button'
  importButton.title = 'Import PNG, JPEG, TIFF (also 16-bit), .npy, .dm3, .dm4 or .emd files, or drop them on the panel'
  const fileInput = el('input'); fileInput.type = 'file'; fileInput.multiple = true; fileInput.accept = IMPORT_TYPES.join(','); fileInput.hidden = true
  const scope = el('select', 'data-scope'); scope.setAttribute('aria-label', 'Show')
  scope.append(new Option('All data', 'all'), new Option('This conversation', 'conversation'), new Option('Imported', 'imported'))
  scope.value = storage.get('edmore-data-scope', 'all')
  const close = el('button', 'data-close', '×'); close.type = 'button'; close.title = 'Close the Data panel'; close.setAttribute('aria-label', 'Close the Data panel')
  head.append(heading, count, importButton, fileInput, scope, close)
  const status = el('div', 'data-status'); status.hidden = true; status.setAttribute('role', 'status')

  const display = el('div', 'data-display')
  const mainBox = el('div', 'data-view data-view-main')
  const empty = el('p', 'data-empty', 'Pictures that tools return appear here. Ask the assistant to take an image, or import a file (Import, or drop it here).')
  const readout = el('div', 'data-readout')
  const tools = el('div', 'data-tools')
  const fit = el('button', '', 'Fit'); fit.type = 'button'; fit.title = 'Fit the picture to the display (double-click)'
  const actual = el('button', '', '1:1'); actual.type = 'button'; actual.title = 'One picture pixel per screen pixel'
  const save = el('button', 'data-save', 'Export ▾'); save.type = 'button'; save.title = 'Export the picture as shown, or the data in a file format'
  tools.append(fit, actual, save)
  mainBox.append(empty, readout, tools)
  const frameRow = el('div', 'data-frame'); frameRow.hidden = true
  const frameSlider = el('input'); frameSlider.type = 'range'; frameSlider.min = '0'; frameSlider.step = '1'; frameSlider.setAttribute('aria-label', 'Frame')
  const frameLabel = el('span', 'data-frame-label')
  frameRow.append(frameSlider, frameLabel)
  // 4D-STEM: the diffraction pattern at the pick, and the detector that makes the image above
  const patternBox = el('div', 'data-view data-view-pattern'); patternBox.hidden = true
  const patternReadout = el('div', 'data-readout')
  const patternTools = el('div', 'data-tools')
  const patternLog = el('button', '', 'Log'); patternLog.type = 'button'; patternLog.setAttribute('aria-pressed', 'true'); patternLog.title = 'Show the pattern on a log scale'
  const patternFit = el('button', '', 'Fit'); patternFit.type = 'button'
  patternTools.append(patternLog, patternFit)
  const patternTitle = el('div', 'data-pattern-title')
  patternBox.append(patternReadout, patternTools, patternTitle)
  const detector = el('div', 'data-detector'); detector.hidden = true
  const detectorMode = el('select'); detectorMode.setAttribute('aria-label', 'Detector')
  detectorMode.append(new Option('Sum of the pattern', 'sum'), new Option('Bright field (disc)', 'disc'), new Option('Annular (ADF)', 'annulus'))
  const number = (label, title) => { const input = el('input'); input.type = 'number'; input.step = '1'; input.min = '0'; input.title = title; const wrap = el('label', '', label); wrap.append(input); return { input, wrap } }
  const inner = number('inner', 'Inner radius of the annular detector, in pattern pixels')
  const outer = number('outer', 'Outer radius of the detector, in pattern pixels')
  const centre = el('span', 'data-detector-centre')
  const applyDetector = el('button', '', 'Apply'); applyDetector.type = 'button'; applyDetector.title = 'Make the image above with this detector'
  detector.append(detectorMode, inner.wrap, outer.wrap, centre, applyDetector)
  display.append(mainBox, frameRow, patternBox, detector)

  const contrast = el('div', 'data-contrast')
  const histogramCanvas = el('canvas'); histogramCanvas.height = 44; histogramCanvas.setAttribute('aria-label', 'Histogram: drag the lines to set the contrast')
  const contrastRow = el('div', 'data-contrast-row')
  const levels = el('span', 'data-levels')
  const auto = el('button', '', 'Auto'); auto.type = 'button'; auto.title = 'Stretch the contrast to 0.5–99.5 % of the pixels'
  const full = el('button', '', 'Full'); full.type = 'button'; full.title = 'The full range of the data'
  contrastRow.append(levels, auto, full)
  contrast.append(histogramCanvas, contrastRow)

  const info = el('details', 'data-info'); info.open = storage.get('edmore-data-info', 'open') === 'open'
  const infoSummary = el('summary', '', 'Info')
  const infoBody = el('dl')
  const metadata = el('details', 'data-metadata'); metadata.hidden = true
  const metadataSummary = el('summary')
  const metadataFilter = el('input', 'data-metadata-filter'); metadataFilter.type = 'search'; metadataFilter.placeholder = 'Filter metadata'
  const metadataBody = el('dl')
  metadata.append(metadataSummary, metadataFilter, metadataBody)
  info.append(infoSummary, infoBody, metadata)

  const list = el('div', 'data-list'); list.setAttribute('role', 'listbox'); list.setAttribute('aria-label', 'Data items')
  const dropHint = el('div', 'data-drop', 'Drop files to import them'); dropHint.hidden = true

  panel.append(resize, head, status, display, contrast, info, list, dropHint)
  workspace.append(panel)

  let entries = [], selected, loadToken = 0, chosen = new Set(), anchor
  let four // 4D state: { id, shape, pick: {y, x}, detector, patternRaw, calibration }
  const width = Number(storage.get('edmore-data-width', '460'))
  workspace.style.setProperty('--data-width', `${Math.min(Math.max(width || 460, 320), 1400)}px`)

  // ---- calibrations
  function axes() { return selected?.item.data?.axes || [] }
  function mainScale() {
    if (!selected || selected.spectrum) return undefined
    const pixel = Number(selected.item.info?.pixel_size_nm)
    if (pixel > 0) return { size: pixel, units: 'nm' }
    const reciprocal = Number(selected.item.info?.pixel_size_inv_nm) // a diffraction pattern: reciprocal space
    if (reciprocal > 0) return { size: reciprocal, units: '1/nm' }
    if (selected.imported) {
      const kind = selected.item.data.kind, a = axes()
      const axis = kind === '4d' ? a[1] : kind === 'rgb' ? a[a.length - 2] : a[a.length - 1]
      if (axis?.scale > 0 && axis.units && !/^(px|pixels?)$/i.test(axis.units)) return { size: axis.scale, units: axis.units }
    }
    return undefined
  }
  function patternScale() {
    const axis = axes()[3]
    return axis?.scale > 0 && axis.units && !/^(px|pixels?)$/i.test(axis.units) ? { size: axis.scale, units: axis.units } : undefined
  }

  // ---- the main display (and the pick on a 4D summed image)
  const main = makeViewer(mainBox, {
    readout,
    scale: mainScale,
    overlay(context, viewer) {
      if (!four) return
      const s = viewer.view.scale, p = viewer.toScreen(four.pick.x + 0.5, four.pick.y + 0.5)
      const r = Math.max(5, s * 0.6)
      context.strokeStyle = '#ff5a36'; context.lineWidth = 1.5
      context.strokeRect(p.x - r, p.y - r, 2 * r, 2 * r)
      context.beginPath(); context.moveTo(p.x - r - 5, p.y); context.lineTo(p.x - r, p.y); context.moveTo(p.x + r, p.y); context.lineTo(p.x + r + 5, p.y)
      context.moveTo(p.x, p.y - r - 5); context.lineTo(p.x, p.y - r); context.moveTo(p.x, p.y + r); context.lineTo(p.x, p.y + r + 5); context.stroke()
    },
    onClick(viewer, event) { if (four) setPick(viewer.toPicture(event)) },
    onDragMarker: {
      hit(viewer, event) {
        if (!four) return false
        const p = viewer.toPicture(event)
        return Math.abs(p.x - four.pick.x - 0.5) * viewer.view.scale < 10 && Math.abs(p.y - four.pick.y - 0.5) * viewer.view.scale < 10
      },
      move(viewer, event) { setPick(viewer.toPicture(event)) },
    },
  })
  const pattern = makeViewer(patternBox, {
    readout: patternReadout,
    scale: patternScale,
    overlay(context, viewer) {
      if (!four || four.detector.mode === 'sum') return
      const { cx, cy, inner: r1, outer: r2, mode } = four.detector
      const c = viewer.toScreen(cx + 0.5, cy + 0.5), s = viewer.view.scale
      context.strokeStyle = 'rgba(80, 200, 255, .9)'; context.lineWidth = 1.5
      context.beginPath(); context.arc(c.x, c.y, r2 * s, 0, Math.PI * 2); context.stroke()
      if (mode === 'annulus' && r1 > 0) { context.beginPath(); context.arc(c.x, c.y, r1 * s, 0, Math.PI * 2); context.stroke() }
    },
  })

  function showContrast() {
    const picture = main.picture
    levels.textContent = picture ? `${formatValue(main.lo)} – ${formatValue(main.hi)}` : ''
    drawHistogram()
  }
  function applyContrast() { main.render(); showContrast() }

  function drawHistogram() {
    const ratio = window.devicePixelRatio || 1
    histogramCanvas.width = Math.max(1, Math.round(contrast.clientWidth * ratio))
    histogramCanvas.height = Math.round(44 * ratio)
    const context = histogramCanvas.getContext('2d')
    const w = histogramCanvas.width, h = histogramCanvas.height
    context.clearRect(0, 0, w, h)
    const picture = main.picture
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
    const at = value => Math.min(Math.max((value - picture.min) / (picture.max - picture.min), 0), 1) * (w - 2 * ratio)
    for (const value of [main.lo, main.hi]) context.fillRect(at(value), 0, 2 * ratio, h)
  }

  fit.addEventListener('click', () => main.fit())
  actual.addEventListener('click', () => main.actual())

  // ---- contrast
  let contrastDrag
  const histogramValue = event => {
    const box = histogramCanvas.getBoundingClientRect(), picture = main.picture
    return picture.min + Math.min(Math.max((event.clientX - box.left) / box.width, 0), 1) * (picture.max - picture.min)
  }
  histogramCanvas.addEventListener('pointerdown', event => {
    if (!main.picture) return
    const value = histogramValue(event)
    contrastDrag = Math.abs(value - main.lo) <= Math.abs(value - main.hi) ? 'lo' : 'hi'
    histogramCanvas.setPointerCapture(event.pointerId)
    histogramCanvas.dispatchEvent(new PointerEvent('pointermove', event))
  })
  histogramCanvas.addEventListener('pointermove', event => {
    if (!contrastDrag) return
    const value = histogramValue(event), step = (main.picture.max - main.picture.min) / 1000
    if (contrastDrag === 'lo') main.lo = Math.min(value, main.hi - step); else main.hi = Math.max(value, main.lo + step)
    applyContrast()
  })
  histogramCanvas.addEventListener('pointerup', () => { contrastDrag = undefined })
  histogramCanvas.addEventListener('dblclick', () => { if (main.picture) { main.lo = main.picture.min; main.hi = main.picture.max; applyContrast() } })
  auto.addEventListener('click', () => { if (main.picture) { main.autoContrast(); applyContrast() } })
  full.addEventListener('click', () => { if (main.picture) { main.lo = main.picture.min; main.hi = main.picture.max; applyContrast() } })

  // ---- info
  const shown = value => typeof value === 'number' && !Number.isInteger(value) ? formatValue(value)
    : typeof value === 'object' && value !== null ? JSON.stringify(value) : String(value)
  function row(body, name, value) {
    if (value === undefined || value === null || value === '') return
    body.append(el('dt', '', name), el('dd', '', shown(value)))
  }
  function renderMetadata() {
    const entriesShown = Object.entries(selected?.imported ? selected.item.data.metadata || {} : {})
    metadata.hidden = !entriesShown.length
    if (!entriesShown.length) return
    const filter = metadataFilter.value.trim().toLowerCase()
    const matching = filter ? entriesShown.filter(([name, value]) => name.toLowerCase().includes(filter) || String(value).toLowerCase().includes(filter)) : entriesShown
    metadataSummary.textContent = `File metadata (${entriesShown.length})`
    metadataBody.replaceChildren()
    for (const [name, value] of matching.slice(0, 400)) row(metadataBody, name, value)
  }
  metadataFilter.addEventListener('input', renderMetadata)
  function renderInfo(entry) {
    infoBody.replaceChildren()
    if (!entry) { metadata.hidden = true; return }
    if (entry.imported) {
      const data = entry.item.data
      row(infoBody, 'File', data.name)
      row(infoBody, 'Format', data.format)
      row(infoBody, 'Imported', entry.item.at ? new Date(entry.item.at).toLocaleString() : '')
      row(infoBody, 'Shape', (data.shape || []).join(' × '))
      row(infoBody, 'Type', data.dtype)
      for (const axis of data.axes || []) {
        if (axis.scale > 0 && axis.units && !/^(px|pixels?)$/i.test(axis.units)) row(infoBody, `Axis ${axis.name}`, `${axis.size} × ${formatValue(axis.scale)} ${axis.units || ''}`.trim())
      }
      if (entry.item.info?.pixel_size_nm) row(infoBody, 'Pixel size', `${formatValue(entry.item.info.pixel_size_nm)} nm`)
      if (main.picture) row(infoBody, 'Range', `${formatValue(main.picture.raw === main.picture.values ? main.picture.min : Math.min(...sampleRange(main.picture.raw)))} – ${formatValue(main.picture.raw === main.picture.values ? main.picture.max : Math.max(...sampleRange(main.picture.raw)))}`)
      renderMetadata()
      return
    }
    metadata.hidden = true
    const label = toolName(entry.item.tool)
    row(infoBody, 'Tool', label.tool)
    row(infoBody, 'From', label.server)
    row(infoBody, 'Time', entry.item.at ? new Date(entry.item.at).toLocaleString() : '')
    if (main.picture) row(infoBody, 'Size', `${main.picture.width} × ${main.picture.height} px`)
    if (entry.spectrum) row(infoBody, 'Shows', 'power spectrum (log) of the picture before it')
    for (const [name, value] of Object.entries(entry.item.info || {})) row(infoBody, name.replace(/_/g, ' '), value)
    if (entry.item.arguments && Object.keys(entry.item.arguments).length) row(infoBody, 'Arguments', entry.item.arguments)
    row(infoBody, 'Text', entry.item.text)
  }
  const sampleRange = values => { let lo = Infinity, hi = -Infinity; for (let i = 0; i < values.length; i++) { if (values[i] < lo) lo = values[i]; if (values[i] > hi) hi = values[i] } return [lo, hi] }
  info.addEventListener('toggle', () => storage.set('edmore-data-info', info.open ? 'open' : 'closed'))

  // ---- list
  function visibleEntries() {
    if (scope.value === 'imported') return entries.filter(entry => entry.imported)
    if (scope.value !== 'conversation') return entries
    const calls = new Set(conversationCallIds())
    return entries.filter(entry => calls.has(entry.item.callId))
  }

  function renderList() {
    const rows = visibleEntries()
    count.textContent = rows.length ? String(rows.length) : ''
    list.replaceChildren(...rows.map(entry => {
      const item = el('button', 'data-item'); item.type = 'button'; item.dataset.key = entry.key
      item.setAttribute('role', 'option'); item.setAttribute('aria-selected', String(chosen.has(entry.key) || entry.key === selected?.key))
      const thumb = el('img'); thumb.src = pictureUrl(entry.file); thumb.alt = ''; thumb.loading = 'lazy'
      const text = el('span', 'data-item-text')
      const meta = entry.imported
        ? [entry.item.data.format, (entry.item.data.shape || []).join('×')]
        : [toolName(entry.item.tool).server, entry.item.at ? new Date(entry.item.at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) : '', entry.item.info?.magnification]
      text.append(el('span', 'data-item-title', entry.title), el('span', 'data-item-meta', meta.filter(Boolean).join(' · ')))
      if (entry.imported && entry.item.data.kind === '4d') item.append(el('span', 'data-item-badge', '4D'))
      else if (entry.imported && entry.item.data.kind === 'stack') item.append(el('span', 'data-item-badge', `${entry.item.data.shape[0]} frames`))
      item.append(thumb, text)
      item.addEventListener('click', event => choose(entry.key, event))
      item.addEventListener('contextmenu', event => {
        event.preventDefault()
        if (!chosen.has(entry.key)) choose(entry.key, {})
        openMenu(event.clientX, event.clientY, itemMenu())
      })
      return item
    }))
    if (!rows.length) list.append(el('p', 'data-empty-list', scope.value === 'conversation' ? 'No pictures in this conversation yet.' : scope.value === 'imported' ? 'Nothing imported yet: Import, or drop files on the panel.' : 'No pictures yet.'))
    empty.hidden = Boolean(selected)
  }

  function setLayout(kind) {
    const isFour = kind === '4d'
    display.classList.toggle('four', isFour)
    patternBox.hidden = !isFour
    detector.hidden = !isFour
    frameRow.hidden = kind !== 'stack'
  }

  function showMain(picture, keepContrast = false) {
    const first = !main.picture
    main.picture = picture
    if (!keepContrast || first) main.autoContrast()
    if (first || !keepContrast) main.fit()
    applyContrast()
  }

  async function select(key) {
    const entry = entries.find(candidate => candidate.key === key)
    if (!entry) return
    selected = entry
    if (!chosen.has(key)) { chosen = new Set([key]); anchor = key }
    four = undefined
    markChosen()
    list.querySelector(`[data-key="${CSS.escape(key)}"]`)?.scrollIntoView({ block: 'nearest' })
    empty.hidden = true
    const token = ++loadToken
    main.picture = undefined; pattern.picture = undefined
    const kind = entry.imported ? entry.item.data.kind : 'picture'
    setLayout(kind)
    try {
      if (!entry.imported || kind === 'rgb') {
        const image = new Image()
        image.src = pictureUrl(entry.file)
        await image.decode()
        if (token !== loadToken) return
        main.picture = imagePicture(image)
        if (entry.imported) { main.lo = 0; main.hi = 255 } else main.autoContrast()
      } else if (kind === 'image' || kind === 'stack') {
        if (kind === 'stack') {
          frameSlider.max = String(entry.item.data.shape[0] - 1); frameSlider.value = '0'
          frameLabel.textContent = `frame 1 / ${entry.item.data.shape[0]}`
        }
        const plane = await fetchPlane(`/api/edmore/data/${entry.item.callId}/plane?frame=0`)
        if (token !== loadToken) return
        main.picture = planePicture(plane.width, plane.height, plane.values)
        main.autoContrast()
      } else if (kind === '4d') {
        const [ry, rx, ky, kx] = entry.item.data.shape
        const [nav, mean] = await Promise.all([fetchPlane(`/api/edmore/data/${entry.item.callId}/plane?nav=1`), fetchPlane(`/api/edmore/data/${entry.item.callId}/plane?mean=1`)])
        if (token !== loadToken) return
        const { cx, cy } = patternCentre(kx, ky, mean.values)
        const radius = Math.max(2, Math.round(Math.min(kx, ky) / 8))
        four = { id: entry.item.callId, shape: [ry, rx, ky, kx], pick: { y: Math.floor(ry / 2), x: Math.floor(rx / 2) },
          detector: { mode: 'sum', cx, cy, inner: radius * 2, outer: Math.round(Math.min(kx, ky) / 2) }, patternToken: 0 }
        detectorMode.value = 'sum'; inner.input.value = String(four.detector.inner); outer.input.value = String(four.detector.outer)
        centre.textContent = `centre ${formatValue(cx)}, ${formatValue(cy)}`
        updateDetectorInputs()
        main.picture = planePicture(nav.width, nav.height, nav.values)
        main.autoContrast()
        await loadPattern(true)
      }
      if (token !== loadToken) return
      renderInfo(entry)
      main.fit()
      applyContrast()
    } catch (error) {
      if (token !== loadToken) return
      main.picture = undefined; main.draw(); renderInfo(entry)
      setStatus(`Could not show ${entry.title}: ${error.message}`, true)
    }
  }

  // ---- stacks
  let frameTimer
  frameSlider.addEventListener('input', () => {
    if (!selected?.imported) return
    const frame = Number(frameSlider.value), id = selected.item.callId, token = loadToken
    frameLabel.textContent = `frame ${frame + 1} / ${selected.item.data.shape[0]}`
    clearTimeout(frameTimer)
    frameTimer = setTimeout(async () => {
      try {
        const plane = await fetchPlane(`/api/edmore/data/${id}/plane?frame=${frame}`)
        if (token === loadToken) showMain(planePicture(plane.width, plane.height, plane.values), true)
      } catch (error) { setStatus(error.message, true) }
    }, 30)
  })

  // ---- 4D-STEM
  async function loadPattern(fitAfter = false) {
    if (!four) return
    const token = ++four.patternToken, state = four
    const plane = await fetchPlane(`/api/edmore/data/${state.id}/plane?y=${state.pick.y}&x=${state.pick.x}`)
    if (four !== state || token !== state.patternToken) return
    state.patternRaw = plane
    showPattern(fitAfter)
  }
  function showPattern(fitAfter = false) {
    if (!four?.patternRaw) return
    const log = patternLog.getAttribute('aria-pressed') === 'true'
    const keep = pattern.picture && !fitAfter && pattern.picture.log === log
    pattern.picture = planePicture(four.patternRaw.width, four.patternRaw.height, four.patternRaw.values, log)
    if (!keep) pattern.autoContrast()
    if (fitAfter || !keep) pattern.fit()
    pattern.render()
    patternTitle.textContent = `pattern at scan ${four.pick.x}, ${four.pick.y}`
  }
  let pickTimer, pickBusy = false
  function setPick(point) {
    if (!four) return
    const [ry, rx] = four.shape
    const pick = { y: Math.min(Math.max(Math.floor(point.y), 0), ry - 1), x: Math.min(Math.max(Math.floor(point.x), 0), rx - 1) }
    if (pick.x === four.pick.x && pick.y === four.pick.y) return
    four.pick = pick
    main.draw()
    // At most one pattern request at a time; the last pick wins.
    clearTimeout(pickTimer)
    pickTimer = setTimeout(async function run() {
      if (pickBusy) { pickTimer = setTimeout(run, 20); return }
      pickBusy = true
      try { await loadPattern() } catch (error) { setStatus(error.message, true) } finally { pickBusy = false }
    }, 10)
  }
  patternLog.addEventListener('click', () => {
    patternLog.setAttribute('aria-pressed', String(patternLog.getAttribute('aria-pressed') !== 'true'))
    showPattern()
  })
  patternFit.addEventListener('click', () => pattern.fit())
  function updateDetectorInputs() {
    const mode = detectorMode.value
    inner.wrap.hidden = mode !== 'annulus'
    outer.wrap.hidden = mode === 'sum'
    centre.hidden = mode === 'sum'
  }
  const readDetector = () => {
    if (!four) return
    four.detector = { ...four.detector, mode: detectorMode.value, inner: Math.max(0, Number(inner.input.value) || 0), outer: Math.max(1, Number(outer.input.value) || 1) }
    pattern.draw()
  }
  detectorMode.addEventListener('change', () => { updateDetectorInputs(); readDetector() })
  inner.input.addEventListener('input', readDetector)
  outer.input.addEventListener('input', readDetector)
  applyDetector.addEventListener('click', async () => {
    if (!four) return
    readDetector()
    const state = four, { mode, cx, cy, inner: r1, outer: r2 } = state.detector
    applyDetector.disabled = true
    setStatus(mode === 'sum' ? 'Summing the patterns…' : 'Computing the virtual image…')
    try {
      const plane = mode === 'sum'
        ? await fetchPlane(`/api/edmore/data/${state.id}/plane?nav=1`)
        : await fetchPlane(`/api/edmore/data/${state.id}/virtual`, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ cx, cy, inner: mode === 'disc' ? 0 : r1, outer: r2 }) })
      if (four !== state) return
      showMain(planePicture(plane.width, plane.height, plane.values), true)
      main.autoContrast(); applyContrast(); renderInfo(selected)
      setStatus('')
    } catch (error) { setStatus(`Virtual image failed: ${error.message}`, true) }
    finally { applyDetector.disabled = false }
  })

  // ---- selection of several items (Ctrl/Shift-click), export, delete
  function markChosen() {
    for (const item of list.querySelectorAll('.data-item')) item.setAttribute('aria-selected', String(chosen.has(item.dataset.key)))
    count.textContent = chosen.size > 1 ? `${chosen.size} selected` : visibleEntries().length ? String(visibleEntries().length) : ''
  }
  function choose(key, event) {
    const keys = visibleEntries().map(entry => entry.key)
    if (event.shiftKey && anchor && keys.includes(anchor)) {
      const [a, b] = [keys.indexOf(anchor), keys.indexOf(key)].sort((x, y) => x - y)
      chosen = new Set(keys.slice(a, b + 1))
    } else if (event.ctrlKey || event.metaKey) {
      chosen = new Set(chosen)
      if (chosen.has(key) && chosen.size > 1) chosen.delete(key); else chosen.add(key)
      anchor = key
    } else { chosen = new Set([key]); anchor = key }
    markChosen()
    if (chosen.has(key)) void select(key)
  }

  const menu = el('div', 'data-menu'); menu.hidden = true; menu.setAttribute('role', 'menu')
  document.body.append(menu)
  function closeMenu() { menu.hidden = true; menu.replaceChildren() }
  function openMenu(x, y, children) {
    menu.replaceChildren(...children)
    menu.hidden = false
    const box = menu.getBoundingClientRect()
    menu.style.left = `${Math.max(4, Math.min(x, window.innerWidth - box.width - 4))}px`
    menu.style.top = `${Math.max(4, Math.min(y, window.innerHeight - box.height - 4))}px`
    menu.querySelector('button')?.focus()
  }
  document.addEventListener('pointerdown', event => { if (!menu.hidden && !menu.contains(event.target)) closeMenu() })
  document.addEventListener('keydown', event => { if (event.key === 'Escape' && !menu.hidden) closeMenu() })
  const menuButton = (label, action, className = '') => {
    const button = el('button', className, label); button.type = 'button'; button.setAttribute('role', 'menuitem')
    button.addEventListener('click', action)
    return button
  }

  function download(blob, filename) {
    const url = URL.createObjectURL(blob)
    const link = el('a'); link.href = url; link.download = filename
    document.body.append(link); link.click(); link.remove()
    setTimeout(() => URL.revokeObjectURL(url), 60000)
  }
  const baseName = entry => entry.imported ? (entry.item.data.name || entry.item.callId).replace(/\.[^.]+$/, '') : `${toolName(entry.item.tool).tool}-${entry.item.callId.slice(-8)}`

  /** The picture as shown: the current contrast, full resolution, with the scale bar if it is calibrated. */
  function exportShown(type) {
    closeMenu()
    if (!selected || !main.adjusted || !main.picture) return
    const canvas = document.createElement('canvas')
    canvas.width = main.picture.width; canvas.height = main.picture.height
    const context = canvas.getContext('2d')
    context.drawImage(main.adjusted, 0, 0)
    const calibration = mainScale()
    const bar = calibration && scaleBar(calibration.size, 1, canvas.width, calibration.units)
    if (bar && canvas.width >= 128) {
      const k = Math.max(1, canvas.width / 512), x = canvas.width - 16 * k - bar.pixels, y = canvas.height - 18 * k
      context.fillStyle = 'rgba(0,0,0,.55)'; context.fillRect(x - 8 * k, y - 20 * k, bar.pixels + 16 * k, 30 * k)
      context.fillStyle = '#fff'; context.fillRect(x, y, bar.pixels, 4 * k)
      context.font = `${12 * k}px system-ui, sans-serif`; context.textAlign = 'center'; context.textBaseline = 'bottom'
      context.fillText(bar.label, x + bar.pixels / 2, y - 3 * k)
    }
    const entry = selected
    canvas.toBlob(blob => { if (blob) download(blob, `${baseName(entry)}.${type === 'image/png' ? 'png' : 'jpg'}`) }, type, 0.95)
  }

  async function exportData(entry, format) {
    closeMenu()
    setStatus(`Writing ${entry.title} as ${format.toUpperCase()}…`)
    try {
      const response = await fetch(`/api/edmore/data-items/${encodeURIComponent(entry.item.callId)}/export?format=${format}&index=${entry.index}`)
      if (!response.ok) { let message = response.statusText; try { message = (await response.json()).error || message } catch {} throw new Error(message) }
      const disposition = response.headers.get('content-disposition') || ''
      const filename = decodeURIComponent(/filename\*=UTF-8''([^;]+)/.exec(disposition)?.[1] || `${baseName(entry)}.${format}`)
      download(await response.blob(), filename)
      setStatus('')
    } catch (error) { setStatus(`Export failed: ${error.message}`, true) }
  }

  function exportItems(entry) {
    const shown = entry === selected && main.adjusted
    const items = []
    if (shown) items.push(el('div', 'data-menu-heading', 'As shown'), menuButton('PNG', () => exportShown('image/png')), menuButton('JPEG', () => exportShown('image/jpeg')))
    const four = entry.imported && entry.item.data.kind === '4d'
    items.push(el('div', 'data-menu-heading', entry.imported ? 'Data' : 'Data (the picture\'s pixels)'))
    if (!four) items.push(menuButton('TIFF (16/32-bit kept)', () => exportData(entry, 'tif')))
    items.push(menuButton('NumPy .npy', () => exportData(entry, 'npy')), menuButton('DM3', () => exportData(entry, 'dm3')),
      menuButton('DM4', () => exportData(entry, 'dm4')), menuButton('EMD (Berkeley)', () => exportData(entry, 'emd')))
    if (entry.imported) {
      const extension = (/\.[^.]+$/.exec(entry.item.data.name || '')?.[0] || '').toLowerCase()
      items.push(menuButton(`Original file (${extension || 'as imported'})`, async () => {
        closeMenu()
        try {
          const response = await fetch(`/api/edmore/data/${entry.item.callId}/original?ext=${encodeURIComponent(extension)}`)
          if (!response.ok) throw new Error(response.statusText)
          download(await response.blob(), entry.item.data.name || entry.item.callId)
        } catch (error) { setStatus(`Export failed: ${error.message}`, true) }
      }))
    }
    items.push(el('p', 'data-menu-note', 'Velox EMD is read only: EMD export writes the open Berkeley format.'))
    return items
  }

  function deleteItems() {
    const targets = entries.filter(entry => chosen.has(entry.key))
    const ids = [...new Set(targets.map(entry => entry.item.callId))]
    if (!ids.length) return []
    const imported = targets.every(entry => entry.imported), single = ids.length === 1
    const question = single
      ? imported ? `Remove ${targets[0].title} from the Data panel? Your own file is not touched.`
        : targets[0].item.files.length > 1 ? `Delete these ${targets[0].item.files.length} pictures of one tool call? They exist only in the app.` : 'Delete this picture? It exists only in the app.'
      : `Remove ${ids.length} items from the Data panel? Imported files: your own files are not touched. Tool pictures exist only in the app.`
    const yes = menuButton(single && imported ? 'Remove' : 'Delete', async () => {
      closeMenu()
      const keys = visibleEntries().map(entry => entry.key)
      const next = keys.slice(keys.indexOf(targets[targets.length - 1].key) + 1).find(key => !chosen.has(key)) ?? keys.find(key => !chosen.has(key))
      const failed = []
      for (const id of ids) {
        const response = await fetch(`/api/edmore/data-items/${encodeURIComponent(id)}`, { method: 'DELETE' }).catch(() => undefined)
        if (!response?.ok) failed.push(id)
      }
      chosen = new Set()
      if (ids.includes(selected?.item.callId)) { selected = undefined; four = undefined; main.picture = undefined; pattern.picture = undefined; main.render(); setLayout('picture'); renderInfo(undefined); showContrast() }
      await refresh()
      if (failed.length) setStatus(`Could not delete ${failed.length} item(s).`, true)
      const target = next && entries.find(entry => entry.key === next)
      if (target) { chosen = new Set([target.key]); anchor = target.key; await select(target.key) } else { markChosen(); empty.hidden = Boolean(selected) }
    }, 'danger')
    return [el('p', 'data-menu-question', question), yes, menuButton('Cancel', closeMenu)]
  }

  function itemMenu() {
    const targets = entries.filter(entry => chosen.has(entry.key))
    const items = targets.length === 1 ? exportItems(targets[0]) : [el('div', 'data-menu-heading', `${targets.length} selected`)]
    items.push(el('hr'), menuButton(targets.length > 1 ? `Delete ${targets.length} items…` : 'Delete…', () => openMenu(parseFloat(menu.style.left), parseFloat(menu.style.top), deleteItems()), 'danger'))
    return items
  }

  save.addEventListener('click', () => {
    if (!selected) return
    const box = save.getBoundingClientRect()
    openMenu(box.right - 220, box.bottom + 4, exportItems(selected))
  })
  list.addEventListener('keydown', event => {
    if ((event.key === 'Delete' || event.key === 'Backspace') && chosen.size) {
      event.preventDefault()
      const item = list.querySelector('.data-item[aria-selected="true"]')
      const box = (item || list).getBoundingClientRect()
      openMenu(box.left + 8, box.top + 8, deleteItems())
    } else if ((event.key === 'a' || event.key === 'A') && (event.ctrlKey || event.metaKey)) {
      event.preventDefault(); chosen = new Set(visibleEntries().map(entry => entry.key)); markChosen()
    }
  })

  // ---- import
  let statusTimer
  function setStatus(text, error = false) {
    clearTimeout(statusTimer)
    status.hidden = !text
    status.textContent = text
    status.classList.toggle('error', error)
    if (text && error) statusTimer = setTimeout(() => { status.hidden = true }, 12000)
  }
  async function importFiles(files) {
    const accepted = [...files].filter(file => IMPORT_TYPES.includes((/\.[^.]+$/.exec(file.name)?.[0] || '').toLowerCase()))
    const refused = [...files].filter(file => !accepted.includes(file))
    if (!accepted.length) { setStatus(`Not a format the Data panel reads: ${refused.map(file => file.name).join(', ')}. Use PNG, JPEG, TIFF, .npy, .dm3, .dm4 or .emd.`, true); return }
    setOpen(true)
    let last
    for (const [index, file] of accepted.entries()) {
      setStatus(`Importing ${file.name} (${(file.size / 1048576).toFixed(file.size > 1048576 * 10 ? 0 : 1)} MB)${accepted.length > 1 ? `, ${index + 1} of ${accepted.length}` : ''}…`)
      try {
        const response = await fetch(`/api/edmore/data-import?name=${encodeURIComponent(file.name)}`, { method: 'POST', headers: { 'content-type': 'application/octet-stream' }, body: file })
        const body = await response.json().catch(() => ({}))
        if (!response.ok) throw new Error(body.error || response.statusText)
        last = body.item
      } catch (error) {
        setStatus(`${file.name}: ${error.message}`, true)
        await refresh()
        return
      }
    }
    setStatus(refused.length ? `Skipped (not a supported format): ${refused.map(file => file.name).join(', ')}` : '', Boolean(refused.length))
    await refresh()
    if (last) await select(`${last.callId}/0`)
  }
  importButton.addEventListener('click', () => fileInput.click())
  fileInput.addEventListener('change', () => { if (fileInput.files?.length) void importFiles(fileInput.files); fileInput.value = '' })
  const hasFiles = event => [...(event.dataTransfer?.types || [])].includes('Files')
  let dragDepth = 0
  panel.addEventListener('dragenter', event => { if (!hasFiles(event)) return; event.preventDefault(); dragDepth++; dropHint.hidden = false })
  panel.addEventListener('dragover', event => { if (!hasFiles(event)) return; event.preventDefault(); event.dataTransfer.dropEffect = 'copy' })
  panel.addEventListener('dragleave', event => { if (!hasFiles(event)) return; if (--dragDepth <= 0) { dragDepth = 0; dropHint.hidden = true } })
  panel.addEventListener('drop', event => {
    if (!hasFiles(event)) return
    event.preventDefault(); dragDepth = 0; dropHint.hidden = true
    void importFiles(event.dataTransfer.files)
  })
  // Files dropped anywhere else in the workspace open the panel and are imported too (not on the message box).
  workspace.addEventListener('dragover', event => { if (hasFiles(event) && !panel.contains(event.target) && !event.target.closest?.('textarea, input')) { event.preventDefault(); event.dataTransfer.dropEffect = 'copy' } })
  workspace.addEventListener('drop', event => {
    if (!hasFiles(event) || panel.contains(event.target) || event.target.closest?.('textarea, input')) return
    event.preventDefault()
    void importFiles(event.dataTransfer.files)
  })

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
    if (open) requestAnimationFrame(() => { main.fit(); pattern.fit(); drawHistogram() })
  }
  close.addEventListener('click', () => setOpen(false))
  new ResizeObserver(() => { if (!panel.hidden) drawHistogram() }).observe(contrast)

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
    importFiles,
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
