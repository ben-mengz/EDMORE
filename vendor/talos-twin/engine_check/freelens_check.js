// Free lens control (tem_twin3/column_mode.py) on the twin pages of the Python engine, in every UI layout.
//
//   python -m tem_twin3 --engine python --no-browser --port 7544 --link-port 8790 --workbench-port 8791
//   node engine_check/freelens_check.js http://127.0.0.1:8791/twin?link=8790 7544 <python with the AutoScript client>
//
// Opens one page per layout (twin, jeol, hitachi, zeiss, tfs, nion, random; docked and floating), switches free lens control
// on through AutoScript (twin.column) and checks on every page: the banner names level and seed and lists the lens
// excitations the user set; the controls are locked (a TWIN_UI change does not reach the engine, AutoScript setters are
// refused); each BM-Ceta acquisition reaches the live view, cropped to the spot; the page never receives the hidden column's parameters;
// after {"stop": true} the banner and the lock are gone and the live view is the twin's again. Screenshots of every
// layout go to engine_check/freelens-shots/. Prints one line per check and exits 1 when one fails.
const { chromium } = require("playwright");
const { execFileSync } = require("child_process");
const fs = require("fs");
const path = require("path");
const url = process.argv[2] || "http://127.0.0.1:8791/twin?link=8790";
const port = process.argv[3] || "7544";
const py = process.argv[4] || "python";
const sleep = ms => new Promise(r => setTimeout(r, ms));
let failed = 0;
const check = (name, ok, info = "") => { console.log(`${ok ? "ok  " : "FAIL"} ${name}${info ? "  " + info : ""}`); if (!ok) failed++; };
const SHOTS = path.join(__dirname, "freelens-shots");

// one AutoScript session: the configuration call, an acquisition or a setter; prints JSON
const AS = `
import json, sys, warnings
warnings.filterwarnings("ignore")
from autoscript_tem_microscope_client import TemMicroscopeClient
from autoscript_tem_microscope_client.enumerations import CameraType
m = TemMicroscopeClient(); m.connect("127.0.0.1", int(sys.argv[1]))
what, arg = sys.argv[2], sys.argv[3]
if what == "column":
    print(m.service.autoscript.server.configuration.get_value("twin.column" + ("=" + arg if arg else "")))
elif what == "acquire":
    img = m.acquisition.acquire_camera_image(CameraType.BM_CETA, int(arg), 0.01)
    print(json.dumps({"shape": list(img.data.shape), "max": float(img.data.max())}))
elif what == "intensity":
    try:
        m.optics.intensity = float(arg); print(json.dumps({"ok": True}))
    except Exception as ex:
        print(json.dumps({"ok": False, "error": str(ex)}))
`;
const as = (what, arg = "") => JSON.parse(execFileSync(py, ["-c", AS, port, what, arg], { encoding: "utf8" })
  .split("\n").filter(l => l.startsWith("{")).pop());

(async () => {
  fs.mkdirSync(SHOTS, { recursive: true });
  const b = await chromium.launch();
  const errors = [], seen = [];
  const layouts = [];
  for (const skin of ["twin", "jeol", "hitachi", "zeiss", "tfs", "nion", "random"]) for (const float of [0, 1]) layouts.push({ skin, float });
  const pages = [];
  for (const L of layouts) {
    const p = await b.newPage({ viewport: { width: 1440, height: 900 } });
    p.on("pageerror", e => errors.push(`${L.skin}${L.float ? "-float" : ""}: ${e.message}`));
    p.on("websocket", ws => ws.on("framereceived", f => { if (typeof f.payload === "string" && f.payload.includes('"freelens"')) seen.push(f.payload); }));
    await p.goto(`${url}&skin=${L.skin}${L.float ? "&float=1" : ""}&seed=1`);
    await p.waitForFunction(() => window.TWIN_UI && window.TWIN_VIEW && TWIN_VIEW.ready, null, { timeout: 30000 });
    pages.push({ L, p, name: `${L.skin}${L.float ? "-float" : ""}` });
  }
  const A = pages[0].p;
  await A.evaluate(async () => { if (!TWIN_UI.S.spec) TWIN_VIEW.holderToggle(); });
  await A.waitForFunction(() => TWIN_UI.S.spec, null, { timeout: 8000 }).catch(() => {});
  await sleep(2500);
  await A.evaluate(() => TWIN_VIEW.cmd("set", { patch: { valves: true, beam: true } }));
  await sleep(800);
  const mag0 = await A.evaluate(() => TWIN_UI.S.mag);

  // on
  as("column", JSON.stringify({ start: { level: "L1", seed: 3 } }));
  as("column", JSON.stringify({ lens: { c3_lens: 0.5, projector_lens_1: 1.02 }, deflector: { image_deflector_lower: [0.5, 0] } }));
  for (const { p, name } of pages) {
    await p.waitForFunction(() => document.getElementById("flBanner") && /projector_lens_1 1\.020/.test(document.getElementById("flBanner").textContent), null, { timeout: 8000 }).catch(() => {});
    const r = await p.evaluate(() => {
      const b = document.getElementById("flBanner"), sh = document.getElementById("flShield"), r = b && b.getBoundingClientRect();
      const top = r && document.elementFromPoint(r.left + 20, r.top + 6);
      return { text: b ? b.textContent : "", shield: !!sh, locked: document.body.classList.contains("fl-lock"),
               visible: !!r && r.height > 10 && r.top < 80 && !!top && !!top.closest("#flBanner") };
    });
    check(`${name}: banner, values and lock`, /Free lens control on \(L1, seed 3\)/.test(r.text) && /c3_lens 0\.500/.test(r.text)
      && /image_deflector_lower \(0\.50, 0\.00\)/.test(r.text) && r.shield && r.locked && r.visible, r.text.slice(0, 60));
  }

  // locked: a page change does not reach the engine, an AutoScript setter is refused, a click hits the shield
  await A.evaluate(() => { TWIN_UI.S.mag = TWIN_UI.S.mag + 1; TWIN_UI.sync(); });
  await sleep(800);
  check("a page control change does not reach the engine", await pages[1].p.evaluate(() => TWIN_UI.S.mag) === mag0);
  const set = as("intensity", "0.45");
  check("AutoScript setter refused while on", set.ok === false && /Free lens control is on/.test(set.error), (set.error || "").slice(0, 80));
  const hit = await A.evaluate(() => { const e = document.elementFromPoint(window.innerWidth - 50, window.innerHeight / 2); return e && e.id; });
  check("a click on the controls hits the lock", hit === "flShield", String(hit));

  // images: each acquisition reaches every live view
  const t0 = Date.now();
  const img = as("acquire", "2048");
  const dt = Date.now() - t0;
  check("BM-Ceta acquisition of the hidden column", img.shape[0] === 2048 && img.max > 0, `${JSON.stringify(img)} ${dt} ms`);
  for (const { p, name } of pages) {
    await p.waitForFunction(() => TWIN_VIEW.freelens && TWIN_VIEW.freelens.image === 2048, null, { timeout: 8000 }).catch(() => {});
    const r = await p.evaluate(() => {
      const c = document.getElementById("screen"), d = c.getContext("2d").getImageData(0, 0, c.width, c.height).data;
      let s = 0, n = 0, mx = 0; for (let i = 0; i < d.length; i += 4) { s += d[i]; n++; if (d[i] > mx) mx = d[i]; }
      const hud = getComputedStyle(document.getElementById("hud")).visibility;
      const box = c.getBoundingClientRect();
      return { fl: TWIN_VIEW.freelens, mean: +(s / n).toFixed(2), max: mx, hud, shown: box.width > 100 && box.height > 100 };
    });
    check(`${name}: the spot, cropped, is in the live view`, r.fl && r.fl.image === 2048 && r.fl.crop && r.fl.crop.size < 1024 && r.fl.acquisitions === 1 && r.max > 200 && r.hud === "hidden" && r.shown, JSON.stringify(r));
    await p.screenshot({ path: path.join(SHOTS, `freelens-${name}.png`) });
  }
  const leak = seen.filter(m => /half_width|z_mm|gain|rotation_deg|truth|hidden/.test(m));
  check("no hidden column parameter reaches a page", seen.length > 0 && leak.length === 0, `${seen.length} messages, ${leak.length} with hidden names`);

  // off
  as("column", JSON.stringify({ stop: true }));
  for (const { p, name } of pages) {
    await p.waitForFunction(() => !document.getElementById("flBanner"), null, { timeout: 8000 }).catch(() => {});
    const r = await p.evaluate(() => ({ banner: !!document.getElementById("flBanner"), shield: !!document.getElementById("flShield"),
                                        locked: document.body.classList.contains("fl-lock"), fl: TWIN_VIEW.freelens }));
    check(`${name}: back to normal after stop`, !r.banner && !r.shield && !r.locked && r.fl === null);
  }
  const set2 = as("intensity", "0.45");
  check("AutoScript setter works again after stop", set2.ok === true, set2.error || "");
  await A.evaluate(() => { TWIN_UI.nudge("focus", 3, 0, true); });
  const df = await A.evaluate(() => TWIN_UI.S.dfc);
  await pages[1].p.waitForFunction(d => Math.abs(TWIN_UI.S.dfc - d) < 1e-9, df, { timeout: 5000 }).catch(() => {});
  check("page controls reach the engine again", await pages[1].p.evaluate(() => TWIN_UI.S.dfc) === df);

  check("no page errors", errors.length === 0, errors.slice(0, 3).join(" | "));
  await b.close();
  console.log(failed ? `${failed} failed` : "all passed");
  process.exit(failed ? 1 : 0);
})().catch(e => { console.error(e); process.exit(1); });
