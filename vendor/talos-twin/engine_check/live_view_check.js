// Live view of a multiscale specimen in a twin page (a view of the Python engine), with drift on: how often the view
// shows the computed image, and how long a control change takes to reach the engine while images are computed
// (Christoph Koch, 2026-12-07: "once a simulation is started it will not allow things to change anymore").
//
//   python -m tem_twin3 --engine python --no-browser --port 7544 --link-port 8790 --workbench-port 8791
//   node engine_check/live_view_check.js http://127.0.0.1:8791/twin?link=8790 [example] [stability]
const { chromium } = require("playwright");
const url = process.argv[2] || "http://127.0.0.1:8791/twin?link=8790";
const example = process.argv[3] || "MgO_cubes_on_lacey";
const stability = process.argv[4] || "realistic";
const sleep = ms => new Promise(r => setTimeout(r, ms));

(async () => {
  const b = await chromium.launch();
  const p = await b.newPage({ viewport: { width: 1500, height: 950 } });
  const errors = [];
  p.on("pageerror", e => errors.push(e.message));
  await p.goto(url);
  await p.waitForFunction(() => window.TWIN_UI && window.TWIN_VIEW && TWIN_VIEW.ready, null, { timeout: 20000 });
  await p.evaluate(async () => { if (!TWIN_UI.S.spec) TWIN_VIEW.holderToggle(); });
  await p.waitForFunction(() => TWIN_UI.S.spec, null, { timeout: 8000 }).catch(() => {});
  await sleep(2500);                                                      // the column pumps down after the holder
  await p.evaluate(() => TWIN_VIEW.cmd("set", {patch: {valves: true, beam: true, screen: "out"}}));
  const loaded = await p.evaluate(async ex => {
    const sel = document.getElementById("msSel");
    for (let i = 0; i < 100 && sel.options.length < 2; i++) await new Promise(r => setTimeout(r, 100));
    sel.value = ex; sel.dispatchEvent(new Event("change")); document.getElementById("msLoad").click();
    for (let i = 0; i < 120 && !MSV.loading; i++) await new Promise(r => setTimeout(r, 50));
    const t0 = Date.now();
    for (let i = 0; i < 240 && MSV.loading; i++) await new Promise(r => setTimeout(r, 1000));
    return MSV.loading ? "still preparing" : (Date.now() - t0) + " ms"; }, example);
  console.log("specimen loaded", example, loaded);
  const mags = await p.evaluate(() => TWIN_VIEW.cmd("mags"));
  const nm = (mags && mags.length) || 40;
  await p.evaluate(m => TWIN_VIEW.cmd("set", {patch: {mag: m}}), nm - 4);
  if (stability) await p.evaluate(lv => TWIN_VIEW.cmd("misalign", {level: lv, keep: true}), stability).catch(() => {});
  const sample = async secs => {
    const seen = {};
    for (let i = 0; i < secs * 4; i++){ const s = await p.evaluate(() => MSV.state); seen[s] = (seen[s] || 0) + 1; await sleep(250); }
    return seen; };
  console.log("view states over 20 s with drift", JSON.stringify(await sample(20)));
  // magnification steps while images are computed: the time until the engine has each one
  const lat = [];
  for (const d of [1, 1, -1, 1, -1, -1, 1]){
    const want = await p.evaluate(dd => TWIN_UI.S.mag + dd, d);
    const t0 = Date.now();
    await p.evaluate(m => TWIN_VIEW.cmd("set", {patch: {mag: m}}), want);
    lat.push(Date.now() - t0);
    await sleep(400);
  }
  console.log("mag change round trips (ms)", JSON.stringify(lat));
  const t0 = Date.now();
  await p.waitForFunction(() => MSV.state === "computed", null, { timeout: 120000 }).catch(() => {});
  console.log("computed image after the last change in", Date.now() - t0, "ms");
  console.log("page errors", errors.length ? errors : "none");
  await b.close();
})();
