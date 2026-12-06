// Runs the twin page (web/tem-alignment-twin.html) in headless Chromium through the scenarios and writes what its
// physics returns after every step: the reference the Python engine is compared with (engine_check/golden_check.py).
//   node engine_check/make_golden.js        (needs playwright with Chromium)
const fs = require('fs'), path = require('path'), { pathToFileURL } = require('url')
const { chromium } = require('playwright')
const here = __dirname, web = path.join(here, '..', 'tem_twin3', 'web')
const HOOK = `
window.__T = {beamFrac, beamNm, setExitWave, ewStoreTilt, msEvent, msOptKey, msImageKey, tiltDeg: () => [S.stage.a || 0, S.stage.b || 0], model, viewOrigin, projParams, misState, applyLevel, applyCalibration, applyInstrument, updateRealism, resetHyst,
  setSample, vacuum, intensityWalk, apCentre, sync, getH: () => H, getSeed: () => seed, DRIFT, HYST, THERM, MAGS, MI, CAL, LENS,
  geometry, filmThickness, findSite, bfTable, crystalDiffraction, crystalTilt, multislice, boxBlur,
  world: (x, y, px) => { world(x, y, px); return {t: _t, ph: _ph, cls: _cls, pid: _pid, tkF: _tkF, tkP: _tkP, lat: _lat, phn: _phn, inCrys: _inCrys, opq: _opq}; },
  bridgeCommand, render, raw, clean, getCur: () => screenCurrent, setDir: d => { UI.dir = d },
  setDW: v => { DW = v }, getXO: () => XO, getSample: () => SAMPLE, rings: () => [D_AU, I_AU], consts: () => ({CS, C5, GUN, STAGE_LIM, C2S, OBJS, SAS, TEM_CLS})};
`
const MARK = 'requestAnimationFrame(loop);\n// for the UI layouts'
;(async () => {
  const html = fs.readFileSync(path.join(web, 'tem-alignment-twin.html'), 'utf8')
  if (!html.includes(MARK)) throw new Error('the page changed: hook position not found')
  // The page's own frame loop is not started: the scenarios advance time themselves (op "realism").
  const FRAME = 'if (document.hidden){ render(performance.now()); dirty = false; r(); return; }'
  if (!html.includes(FRAME)) throw new Error('the page changed: frame() not found')
  // A step with "clock" runs the page's frames on a stepping clock (16 ms per frame) instead of the browser's time.
  const patched = html.replace(MARK, HOOK + '// for the UI layouts')
    .replace(FRAME, 'if (window.__clock !== undefined){ window.__clock += 16; render(window.__clock); dirty = false; r(); return; }\n  ' + FRAME)
  const browser = await chromium.launch(), page = await browser.newPage()
  const url = pathToFileURL(path.join(web, 'tem-alignment-twin.html')).href
  await page.route(url, route => route.fulfill({ contentType: 'text/html; charset=utf-8', body: patched }))
  page.on('pageerror', e => console.error('page error:', e.message))
  const instruments = JSON.parse(fs.readFileSync(path.join(here, 'instruments.json'), 'utf8'))
  const waves = JSON.parse(fs.readFileSync(path.join(here, 'waves.json'), 'utf8'))
  const scenarios = JSON.parse(fs.readFileSync(path.join(here, 'scenarios.json'), 'utf8'))
  const out = []
  for (const sc of scenarios) {
    await page.goto(url)                       // a fresh page per scenario
    await page.waitForFunction(() => window.__T && window.TEM)
    const steps = []
    for (const step of sc.steps) {
      const arg = { step, inst: step.name ? instruments[step.name] : null, wave: step.op === 'exitwave' && step.wave ? waves[step.wave] : step.op === 'msmap' ? waves.msmap : step.op === 'msimg' ? waves.msimg : null }
      steps.push(await page.evaluate(async ({ step, inst, wave }) => {
        const T = window.__T, num = v => JSON.parse(JSON.stringify(v, (k, x) => typeof x === 'number' && !isFinite(x) ? String(x) : x))
        let result = null, extra = null
        const b64 = a => { const u = new Uint8Array(a.buffer, a.byteOffset, a.byteLength); let t = ''; for (let i = 0; i < u.length; i += 8192) t += String.fromCharCode.apply(null, u.subarray(i, i + 8192)); return btoa(t) }
        if (step.op === 'randomize') result = TEM.randomize(step.seed)
        else if (step.op === 'set') TEM.set(step.patch)
        else if (step.op === 'dw') T.setDW({ x: step.x, y: step.y })
        else if (step.op === 'misalign') result = T.applyLevel(step.level, step.params || {})
        else if (step.op === 'realism') T.updateRealism(step.t)
        else if (step.op === 'normalize') { T.resetHyst(); T.sync() }
        else if (step.op === 'instrument') T.applyInstrument(step.modes || step.column ? { ...inst.profile, operation_modes: step.modes || inst.profile.operation_modes, column: { ...inst.profile.column, ...(step.column || {}) } } : inst.profile)
        else if (step.op === 'calibrate') result = T.applyCalibration(inst.calibration)
        else if (step.op === 'sample') { T.setSample(step.spec === 'default' ? null : step.spec); T.sync() }
        else if (step.op === 'world') { const o = step.rel ? T.viewOrigin() : { x: 0, y: 0 }; extra = step.points.map(p => T.world(o.x + p[0], o.y + p[1], step.px)) }
        else if (step.op === 'geom') { const o = T.viewOrigin(), g = T.geometry(o.x, o.y, T.MAGS[TEM.get().mag].R)
          const bl = T.boxBlur(g.T, step.rx || 3, step.ry || 5)
          // every 4th pixel of the 320 x 320 grids, and their means (the whole arrays would make the file too large)
          const thin = a => { const o = new Float32Array(80*80); for (let j = 0; j < 80; j++) for (let i = 0; i < 80; i++) o[j*80 + i] = a[(j*4 + 1)*320 + i*4 + 2]; return b64(o) }
          const mean = a => a.reduce((x, y) => x + y, 0)/a.length
          extra = { px: g.px, T: thin(g.T), Tmean: mean(g.T), blur: thin(bl), blurMean: mean(bl) } }
        else if (step.op === 'ms') { const m = T.multislice(step.n, step.px, step.thick, step.opts || {})
          extra = { N: m.N, dz: m.dz, frac: m.frac, rec: m.rec, re: b64(Float32Array.from(m.re)), im: b64(Float32Array.from(m.im)) } }
        else if (step.op === 'spots') extra = { spots: T.crystalDiffraction(step.thick), tilt: T.crystalTilt(), site: T.findSite(), film: T.filmThickness(step.x || 0, step.y || 0) }
        else if (step.op === 'cmd') { if (step.clock !== undefined) window.__clock = step.clock
          result = await T.bridgeCommand(step.cmd, step.args || {}); window.__clock = undefined
          // long arrays: every 5th value (the whole arrays would make the file too large)
          const types = { data: step.cmd === 'classmap' ? Uint8Array : Float32Array, cls: Uint8Array, inst: Int32Array }
          for (const [k, Type] of Object.entries(types)) if (result && typeof result[k] === 'string' && result[k].length > 40000) {
            const bin = atob(result[k]), u = new Uint8Array(bin.length); for (let i = 0; i < bin.length; i++) u[i] = bin.charCodeAt(i)
            const a = new Type(u.buffer), o = new Type(Math.ceil(a.length/5)); for (let i = 0; i < o.length; i++) o[i] = a[i*5]
            result = { ...result, [k]: { every: 5, count: a.length, values: b64(o) } } }
          // STEM: one float32 array per channel / element; long ones keep every 7th value
          for (const k of ['E', 'maps', 'profiles', 'images']) if (result && result[k] && typeof result[k] === 'object') {
            const thinned = {}
            for (const [name, v] of Object.entries(result[k])) {
              if (typeof v !== 'string' || v.length <= 40000) { thinned[name] = v; continue }
              const bin = atob(v), u = new Uint8Array(bin.length); for (let i = 0; i < bin.length; i++) u[i] = bin.charCodeAt(i)
              const a = new Float32Array(u.buffer), o = new Float32Array(Math.ceil(a.length/7)); for (let i = 0; i < o.length; i++) o[i] = a[i*7]
              thinned[name] = { every: 7, count: a.length, values: b64(o) } }
            result = { ...result, [k]: thinned } } }
        else if (step.op === 'wait') await new Promise(r => setTimeout(r, step.ms))
        else if (step.op === 'dir') T.setDir(step.dir)
        else if (step.op === 'exitwave') { if (wave) { T.setExitWave(wave.select); wave.tilts.forEach(m => T.ewStoreTilt(m)) } else T.setExitWave({ active: null }) }
        else if (step.op === 'msmap') { const m = T.model(), o = T.viewOrigin(), R = T.MAGS[TEM.get().mag].R      // a map around the view
          T.msEvent({ ...wave, k: step.k || T.msOptKey(m), cx: o.x + (step.dx || 0), cy: o.y + (step.dy || 0), px: step.field*2*R/wave.n }) }
        else if (step.op === 'msimg') { const m = T.model(), k = T.msImageKey(m, m.dfEff, false), s = T.tiltDeg()   // the computed image of this view
          T.msEvent({ ...wave, key: k.key, tkey: k.tkey, a: s[0], b: s[1] }) }
        else if (step.op === 'mskeys') { const m = T.model(), k = T.msImageKey(m, m.dfEff, false); extra = { opt: T.msOptKey(m), key: k.key, tkey: k.tkey } }
        else if (step.op === 'beam') { if (step.frac) T.beamFrac(step.frac); else T.beamNm(step.nm); T.sync() }
        else if (step.op === 'render') { T.render(step.t)
          // every 4th pixel of the 256 x 256 frames, and their means
          const thin = a => { const o = new Float32Array(64*64); for (let j = 0; j < 64; j++) for (let i = 0; i < 64; i++) o[j*64 + i] = a[(j*4 + 1)*256 + i*4 + 2]; return b64(o) }
          const mean = a => a.reduce((x, y) => x + y, 0)/a.length
          extra = { clean: thin(T.clean), cleanMean: mean(T.clean), raw: thin(T.raw), rawMean: mean(T.raw), current: T.getCur(), observe: TEM.observe(), metrics: TEM.metrics() } }
        else throw new Error('unknown op ' + step.op)
        const m = T.model(), D = T.DRIFT
        // tables that only change with the instrument, the calibration or the sample: written on those steps only
        const tables = ['randomize', 'instrument', 'calibrate', 'sample'].includes(step.op)
          ? { mags: T.MAGS, MI: T.MI, lens: T.LENS, sample: T.getSample(), rings: T.rings(), consts: T.consts() } : {}
        return num({ ...tables, result, extra, S: TEM.get(), model: m, viewOrigin: T.viewOrigin(), proj: T.projParams(), mis: T.misState(), H: T.getH(),
          seed: T.getSeed(), drift: { x: D.x, y: D.y, vx: D.vx, vy: D.vy, settle: D.settle, ht: D.ht, gun: D.gun }, hyst: T.HYST,
          therm: T.THERM, xo: T.getXO(), walk: T.intensityWalk(m),
          apc: { c2: T.apCentre('c2'), obj: T.apCentre('obj'), sa: T.apCentre('sa') } })
      }, arg))
    }
    out.push({ name: sc.name, steps })
  }
  await browser.close()
  fs.writeFileSync(path.join(here, 'golden.json'), JSON.stringify(out))
  console.log(`golden.json: ${out.length} scenarios, ${out.reduce((n, s) => n + s.steps.length, 0)} steps`)
})().catch(e => { console.error(e); process.exit(1) })
