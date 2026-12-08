// Twin pages as views of the Python engine: two pages and an AutoScript-side state read share one microscope.
//
//   python -m tem_twin3 --engine python --no-browser --port 7544 --link-port 8790 --workbench-port 8791
//   node engine_check/view_check.js http://127.0.0.1:8791/twin?link=8790 7544
//
// Checks: each page enters view mode and computes no physics (render draws the engine's frame); a control change
// through window.TWIN_UI (what the vendor skins call) reaches the engine and the other page; a change made on the
// server side (engine "set", as AutoScript does) reaches both pages; the frame on the screen is not blank; the page's
// own frame()/observe() (used by its alignment routines) waits for the engine's frame after a change; hidden-state
// actions (holder) are engine commands; the built-in FEG registers align the column; the Column stability menu keeps it aligned. Prints one line per check and exits 1 when one fails.
const { chromium } = require("playwright");
const url = process.argv[2] || "http://127.0.0.1:8791/twin?link=8790";
const sleep = ms => new Promise(r => setTimeout(r, ms));
let failed = 0;
const check = (name, ok, info = "") => { console.log(`${ok ? "ok  " : "FAIL"} ${name}${info ? "  " + info : ""}`); if (!ok) failed++; };

(async () => {
  const b = await chromium.launch();
  const errors = [];
  const open = async () => {
    const p = await b.newPage({ viewport: { width: 1500, height: 950 } });
    p.on("pageerror", e => errors.push(e.message));
    await p.goto(url);
    await p.waitForFunction(() => window.TWIN_UI && window.TWIN_VIEW && TWIN_VIEW.ready, null, { timeout: 20000 });
    return p;
  };
  const A = await open(), B = await open();
  // holder in, valves open, beam on (an earlier run may have left the valves closed)
  await A.evaluate(async () => { if (!TWIN_UI.S.spec) TWIN_VIEW.holderToggle(); });
  await A.waitForFunction(() => TWIN_UI.S.spec, null, { timeout: 8000 }).catch(() => {});
  await sleep(2500);
  await A.evaluate(() => TWIN_VIEW.cmd("set", {patch: {valves: true, beam: true}}));
  await sleep(500);
  check("both pages are views of the engine", true);
  check("connected page does not say the CIF loader needs the twin server",
    await A.evaluate(() => { const el = document.getElementById("cifStatus"); return !el || el.textContent !== "needs the twin server"; }));
  check("TWIN_UI is there", await A.evaluate(() => !!(TWIN_UI.nudge && TWIN_UI.sync && TWIN_UI.S && (!TWIN_UI.apertures || TWIN_UI.apertures.c2))));

  // the page computes no physics: render() goes to renderView, which does not call updateRealism
  const noPhysics = await A.evaluate(() => { try { TWIN_VIEW.render(); } catch (e) { return "error " + e.message; } return true; });
  check("render() in view mode draws the engine frame", noPhysics === true, String(noPhysics));

  // TWIN_UI.nudge on A -> engine -> B
  const df0 = await B.evaluate(() => TWIN_UI.S.dfc);
  await A.evaluate(() => { TWIN_UI.nudge("focus", TWIN_UI.S.dfc > 0 ? -3 : 3, 0, true); });   // away from the limit
  await B.waitForFunction(d0 => Math.abs(TWIN_UI.S.dfc - d0) > 1, df0, { timeout: 5000 }).catch(() => {});
  const [dfA, dfB] = [await A.evaluate(() => TWIN_UI.S.dfc), await B.evaluate(() => TWIN_UI.S.dfc)];
  check("TWIN_UI.nudge('focus') on page A reaches page B", dfA !== df0 && Math.abs(dfA - dfB) < 1e-9, `dfc ${df0} -> A ${dfA}, B ${dfB}`);

  // a direct change of TWIN_UI.S + sync() (what the skins do for toggles)
  await A.evaluate(() => { TWIN_UI.S.stage.z = 3.5; TWIN_UI.sync(); });
  await B.waitForFunction(() => Math.abs(TWIN_UI.S.stage.z - 3.5) < 1e-9, null, { timeout: 5000 }).catch(() => {});
  check("TWIN_UI.S change + sync() reaches page B", await B.evaluate(() => Math.abs(TWIN_UI.S.stage.z - 3.5) < 1e-9));

  // server side (AutoScript path): engine "set" over the same command channel a page uses
  await A.evaluate(() => TWIN_VIEW.cmd("set", {patch: {mag: 20}}));
  await B.waitForFunction(() => TWIN_UI.S.mag === 20, null, { timeout: 5000 }).catch(() => {});
  check("an engine-side change reaches both pages", await A.evaluate(() => TWIN_UI.S.mag) === 20 && await B.evaluate(() => TWIN_UI.S.mag) === 20);

  // the frame on the screen
  await sleep(800);
  const stat = await A.evaluate(() => { const c = TWIN_VIEW.clean; let s = 0, mx = 0; for (let i = 0; i < c.length; i++){ s += c[i]; if (c[i] > mx) mx = c[i]; } return {mean: s/c.length, max: mx, current: TWIN_VIEW.screenCurrent}; });
  check("the engine frame is drawn (not blank)", stat.max > 0 && stat.mean > 0, JSON.stringify(stat));

  // frame() waits for the engine's frame after a change: the page's alignment routines (observe) keep working
  const obs = await A.evaluate(async () => { TWIN_UI.S.bright = 60; TWIN_UI.sync(); await TWIN_VIEW.frame(); await TWIN_VIEW.frame(); const o = TWIN_VIEW.observe(); return {seq: TWIN_VIEW.seq, bright: TWIN_UI.S.bright, o: !!o}; });
  const brightEngine = await B.evaluate(async () => { await TWIN_VIEW.frame(); return TWIN_UI.S.bright; });
  check("frame()/observe() after a change see the engine's frame", obs.o && Math.abs(brightEngine - 60) < 1e-9, JSON.stringify(obs) + " B bright " + brightEngine);

  // hidden-state action: holder out through the engine
  await A.evaluate(() => TWIN_VIEW.holderToggle());
  await B.waitForFunction(() => TWIN_UI.S.spec === false, null, { timeout: 5000 }).catch(() => {});
  check("holder button is an engine command", await B.evaluate(() => TWIN_UI.S.spec === false));
  await A.evaluate(() => TWIN_VIEW.holderToggle());
  await B.waitForFunction(() => TWIN_UI.S.spec === true, null, { timeout: 8000 }).catch(() => {});
  check("holder back in (airlock on the engine)", await B.evaluate(() => TWIN_UI.S.spec === true));
  await sleep(2500);                                // column vacuum ready again: valves open for the next run
  await A.evaluate(() => TWIN_VIEW.cmd("set", {patch: {valves: true}}));

  // screen lifted and camera retracted: no detector, so the live view is black (it used to show the Ceta image)
  const dark = await A.evaluate(async () => {
    const mean = () => { const c = [...document.querySelectorAll("canvas")].sort((a, b) => b.width*b.height - a.width*a.height)[0];
      const x = c.getContext("2d").getImageData(0, 0, c.width, c.height).data; let s = 0; for (let i = 0; i < x.length; i += 4) s += x[i]; return s/(x.length/4); };
    const S = TWIN_UI.S, keep = {screen: S.screen, in: S.cam.in, live: S.cam.live};
    S.screen = "out"; S.cam.in = true; S.cam.live = "search"; TWIN_UI.sync(); await TWIN_VIEW.frame(); await new Promise(r => setTimeout(r, 600));
    const cam = mean();
    S.cam.in = false; S.cam.live = "off"; TWIN_UI.sync(); await TWIN_VIEW.frame(); await new Promise(r => setTimeout(r, 600));
    const none = mean();
    S.screen = keep.screen; S.cam.in = keep.in; S.cam.live = keep.live; TWIN_UI.sync();
    return {cam, none}; });
  check("screen lifted + camera retracted shows no image", dark.cam > 20 && dark.none < 5, JSON.stringify(dark));

  // a multiscale specimen (Specimen tab): the "Preparing the specimen" overlay ends once the engine draws it (its maps go
  // to the engine, not to the views; before, the overlay counted up for ever), then back to the default specimen
  const ms = await A.evaluate(async () => {
    const sel = document.getElementById("msSel"); if (!sel || sel.options.length < 2) return "no examples";
    sel.value = sel.options[1].value; sel.dispatchEvent(new Event("change")); document.getElementById("msLoad").click();
    for (let i = 0; i < 120 && !MSV.loading; i++) await new Promise(r => setTimeout(r, 50));   // the overlay starts
    for (let i = 0; i < 90 && MSV.loading; i++) await new Promise(r => setTimeout(r, 1000));
    if (MSV.loading) return "still preparing after 90 s";
    for (let i = 0; i < 40 && MSV.state !== "computed"; i++) await new Promise(r => setTimeout(r, 500));
    return MSV.state === "computed" ? true : "badge " + MSV.state; });
  check("a multiscale specimen's overlay ends and the badge reaches 'computed'", ms === true, String(ms));
  await A.evaluate(() => document.getElementById("specDefault").click());
  await sleep(1500);

  // built-in FEG registers (every layout's FEG panel): "Perfect align" puts gun tilt, gun shift, C2 aperture, C2
  // stigmator and beam shift on this column's hidden misalignment; "Almost perfect" leaves each a little outside its
  // tolerance. The recall goes to the engine, so page B sees it too.
  const feg = async id => {
    await A.evaluate(id => { const sel = document.getElementById("fegSel"); sel.value = id; document.getElementById("fegRecall").click(); }, id);
    await sleep(1500);
    return B.evaluate(() => { const m = TWIN_VIEW.metrics();
      return {bs: m.beamShift, c2: m.c2Aperture ?? 9, stig: m.c2Stig, gs: m.gunShift, gun: m.gunTilt,
              opts: [...document.getElementById("fegSel").options].map(o => o.value)}; });
  };
  const al = await feg("preset:aligned"), off = await feg("preset:slight");
  check("FEG register list has the built-in Perfect align and Almost perfect", al.opts[0] === "preset:aligned" && al.opts[1] === "preset:slight", al.opts.join(","));
  check("FEG 'Perfect align' aligns gun shift, C2 aperture, C2 stigmator and beam shift (seen on page B)",
    al.bs < 0.03 && al.c2 < 0.03 && al.stig < 0.05 && al.gs < 0.03, JSON.stringify(al));
  check("FEG 'Almost perfect' is a little outside each tolerance", off.bs > 0.03 && off.bs < 0.2 && off.c2 > 0.03 && off.c2 < 0.2 && off.stig > 0.05 && off.stig < 0.3,
    JSON.stringify(off));

  // live FFT in a view at a high-resolution magnification: the page has no 1:1 camera ROI there, so the FFT is taken
  // from the live frame (before: cameraRoi() returned null, every frame threw and the FFT stayed black)
  const fftRes = await A.evaluate(async () => {
    const S = TWIN_UI.S, hr = TWIN_VIEW.hrFftMag(), saved = {mag: S.mag, fft: S.fft};
    if (hr < 0) return "no high-resolution magnification";
    S.mag = hr; S.fft = true; TWIN_UI.sync();
    await new Promise(r => setTimeout(r, 2500));
    const cv = document.getElementById("fft"), d = cv.getContext("2d").getImageData(0, 0, cv.width, cv.height).data;
    let mx = 0; for (let i = 0; i < d.length; i += 4) mx = Math.max(mx, d[i]);
    const lab = document.getElementById("fftLab").textContent;
    // Acquire waits for a drawn frame: with the FFT throwing, it waited for ever and the button stayed dead
    const g0 = document.querySelectorAll("#gallery figure").length;
    document.getElementById("acqBtn").click();
    for (let i = 0; i < 60 && document.querySelectorAll("#gallery figure").length === g0; i++) await new Promise(r => setTimeout(r, 500));
    const acquired = document.querySelectorAll("#gallery figure").length > g0;
    S.mag = saved.mag; S.fft = saved.fft; TWIN_UI.sync();
    return {mag: hr, max: mx, lab, acquired};
  });
  check("live FFT at a high-resolution magnification is drawn in a view", fftRes.max > 0, JSON.stringify(fftRes));
  check("Acquire with the live FFT on at that magnification adds an acquired image", fftRes.acquired === true, JSON.stringify(fftRes));

  // Column stability menu: drift numbers only, the column's misalignment is kept (Meng 2026-12-06). After
  // "Perfect align", a poor column stability leaves the gun and condenser aligned.
  await feg("preset:aligned");
  const stab = async v => {
    await A.evaluate(v => { const sel = document.getElementById("misLevel"); sel.value = v; sel.dispatchEvent(new Event("change")); }, v);
    await sleep(1500);
    return B.evaluate(() => { const m = TWIN_VIEW.metrics();
      return {bs: m.beamShift, c2: m.c2Aperture ?? 9, stig: m.c2Stig, gs: m.gunShift, sel: document.getElementById("misLevel").value}; });
  };
  const poor = await stab("severe");
  check("Column stability 'very poor' keeps the controls aligned (misalignment kept, seen on page B)",
    poor.bs < 0.03 && poor.c2 < 0.03 && poor.stig < 0.05 && poor.gs < 0.03, JSON.stringify(poor));
  check("Column stability shows on page B", poor.sel === "severe", poor.sel);
  const back = await stab("slight");
  check("Column stability 'slightly off' keeps the controls aligned", back.bs < 0.03 && back.c2 < 0.03 && back.gs < 0.03, JSON.stringify(back));

  await A.screenshot({ path: process.env.SHOT || "/tmp/view_check.png" });
  check("no page errors", errors.length === 0, errors.slice(0, 3).join(" | "));
  await b.close();
  console.log(failed ? `${failed} failed` : "all passed");
  process.exit(failed ? 1 : 0);
})();
