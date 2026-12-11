// STEM on the vendor-like layouts of the TEM twin page, against the Python engine (an instrument with STEM and EDS).
//
//   python -m tem_twin3 --engine python --no-browser --port 7544 --link-port 8790 --workbench-port 8791 --instrument titan_3217
//   node engine_check/stem_layout_check.js "http://127.0.0.1:8791/twin?link=8790" [shots folder]
//
// For each layout (JEOL, Hitachi, Zeiss, Thermo, Random with several seeds; docked and floating) it checks that the
// STEM scan, STEM detector and EDS panels have every STEM control (the union of the vendor looks), switches to STEM
// from the layout's own Mode panel, and presses a set of STEM controls on the panels: each must reach the engine's
// state (S.stem), the Ronchigram copy on the detector panel must not be blank, an EDS spectrum must come back. Back
// to TEM at the end. Prints one line per check and exits 1 when one fails.
const { chromium } = require("playwright");
const base = process.argv[2] || "http://127.0.0.1:8791/twin?link=8790";
const shots = process.argv[3] || "";
const sleep = ms => new Promise(r => setTimeout(r, ms));
let failed = 0;
const check = (name, ok, info = "") => { console.log(`${ok ? "ok  " : "FAIL"} ${name}${info ? "  " + info : ""}`); if (!ok) failed++; };
const STEM_KEY = k => /^(stemMag|stemCl|stemRot|scan:|stemAcq|view:|stemBlank|stemI|stemAlign|gain|off(Dn|Up)|stemAutoC|dpc|det:|eds)/.test(k);

(async () => {
  const b = await chromium.launch();
  const layouts = [["jeol", 0, 0], ["hitachi", 0, 0], ["zeiss", 0, 0], ["tfs", 0, 0], ["nion", 0, 0], ["jeol", 0, 1], ["tfs", 0, 1]];
  for (let s = 1; s <= 8; s++) layouts.push(["random", s, s % 2]);
  let all = null;
  for (const [skin, seed, float] of layouts) {
    const name = `${skin}${seed ? " seed " + seed : ""}${float ? " floating" : ""}`;
    const p = await b.newPage({ viewport: { width: 1600, height: 1000 } });
    const errors = []; p.on("pageerror", e => errors.push(e.message));
    await p.goto(`${base}&skin=${skin}&layoutmenu=0${seed ? "&seed=" + seed : ""}${float ? "&float=1" : ""}`);
    await p.waitForFunction(() => window.TWIN_UI && window.TWIN_VIEW && TWIN_VIEW.ready && window.UIKIT, null, { timeout: 30000 });
    await sleep(1500);
    const keys = await p.evaluate(() => [...new Set(UIKIT.inventory().map(e => e.act.split("+").pop()))]);
    const stemKeys = keys.filter(STEM_KEY);
    if (!all) all = new Set();
    stemKeys.forEach(k => all.add(k));
    check(`${name}: STEM panels there`, await p.evaluate(() => ["scan", "det", "eds"].every(g => document.querySelector(`.ux[data-group="${g}"]`))));
    check(`${name}: STEM key on the Mode panel`, keys.includes("stem") && keys.includes("tem"));
    // switch to STEM with the layout's own key
    const act = async a => p.evaluate(a => { const el = document.querySelector(`.ux [data-act="${a}"], .ux-float [data-act="${a}"]`); if (!el) return false; el.click(); return true; }, a);
    await act("stem"); await p.waitForFunction(() => TWIN_UI.S.stem.on, null, { timeout: 10000 }).catch(() => {});
    check(`${name}: STEM on from the Mode panel`, await p.evaluate(() => TWIN_UI.S.stem.on));
    // floating: only a few panels start open; open the STEM panels as the operator would (View menu)
    if (float) await p.evaluate(() => ["scan", "det", "eds"].forEach(g => UIKIT.open(g)));
    // start from middle values, so that every step below can move (an earlier run may have left a limit)
    await p.evaluate(() => { const s = TWIN_UI.S.stem; s.mag = 12; s.cl = 8; s.presets.search.dwell = 4e-6; s.eds.live = 10; TWIN_UI.sync(); });
    await sleep(600);
    const st0 = await p.evaluate(() => JSON.parse(JSON.stringify(TWIN_UI.S.stem)));
    const steps = [["stemMagUp", s => s.mag !== st0.mag], ["stemClDn", s => s.cl !== st0.cl], ["stemRotUp", s => s.rot !== st0.rot],
                   ["det:in:BF", s => s.det.BF.in !== st0.det.BF.in], ["det:show:BF", s => s.live === "BF"], ["gainUp", s => s.det.BF.gain !== st0.det.BF.gain],
                   ["spDwUp:search", s => s.presets.search.dwell !== st0.presets.search.dwell], ["scan:off", s => s.scan === "off"],
                   ["scan:search", s => s.scan === "search"], ["dpcSrc:DF-S", s => s.dpc.src === "DF-S"], ["edsLiveUp", s => s.eds.live !== st0.eds.live],
                   ["det:show:HAADF", s => s.live === "HAADF"]];
    for (const [a, ok] of steps) {
      const there = await act(a); await sleep(500);
      const st = await p.evaluate(() => JSON.parse(JSON.stringify(TWIN_UI.S.stem)));
      check(`${name}: ${a}`, there && ok(st), there ? "" : "no such control");
    }
    if (!seed || seed === 1) {
      await p.evaluate(() => { const w = document.querySelector('.ux-worksets [data-ws="STEM"]'); if (w) w.click(); });   // Thermo-like: the STEM workset
      await sleep(2500);
      check(`${name}: Ronchigram copy on the detector panel`, await p.evaluate(() => {
        const c = document.querySelector('canvas[data-mirror="stemScr"]'); if (!c) return false;
        const d = c.getContext("2d").getImageData(0, 0, c.width, c.height).data; let mx = 0; for (let i = 0; i < d.length; i += 4) mx = Math.max(mx, d[i] + d[i + 1] + d[i + 2]);
        return mx > 100; }));
      await act("edsAcq");
      await p.waitForFunction(() => /live/.test(document.getElementById("edsInfo").textContent), null, { timeout: 30000 }).catch(() => {});
      check(`${name}: EDS spectrum from the EDS panel`, await p.evaluate(() => /live/.test(document.getElementById("edsInfo").textContent)));
      if (shots) { await sleep(800); await p.screenshot({ path: `${shots}/stem-${skin}${float ? "-float" : ""}.png` }); }
    }
    // back to the state it had: TEM, the detector and DPC choices as before
    await p.evaluate(st0 => { const s = TWIN_UI.S.stem; for (const k of ["mag", "cl", "rot", "live", "presets", "dpc", "det", "eds", "scan"]) s[k] = st0[k]; TWIN_UI.sync(); }, st0);
    await sleep(500);
    await act("tem"); await p.waitForFunction(() => !TWIN_UI.S.stem.on, null, { timeout: 10000 }).catch(() => {});
    check(`${name}: back to TEM`, await p.evaluate(() => !TWIN_UI.S.stem.on));
    check(`${name}: no page errors`, !errors.length, errors.slice(0, 2).join(" | "));
    p.__keys = stemKeys; layouts.find(l => l[0] === skin && l[1] === seed && l[2] === float).keys = stemKeys;
    await p.close();
  }
  for (const l of layouts) {
    const miss = [...all].filter(k => !l.keys.includes(k));
    check(`${l[0]}${l[1] ? " seed " + l[1] : ""}${l[2] ? " floating" : ""}: every STEM control (${all.size})`, !miss.length, miss.join(", "));
  }
  await b.close();
  console.log(failed ? `${failed} checks failed` : "all checks passed");
  process.exit(failed ? 1 : 0);
})();
