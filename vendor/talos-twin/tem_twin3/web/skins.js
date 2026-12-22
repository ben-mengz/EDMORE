/* UI layouts of the TEM twin page (spec for uikit.js): the same microscope and the same controls, in different looks
   and places. Layouts: twin (the page's own), jeol (JEOL-like), hitachi (Hitachi-like), zeiss (Zeiss-like),
   tfs (Thermo-like), nion (Nion Swift-like) and random (their panels mixed). ?float=1 adds floating panels (level 2). See uikit.js. */
(function () {
  const $ = id => document.getElementById(id);
  const press = id => { const e = $(id); if (e && !e.disabled) e.click(); };
  const stepSelect = (id, d) => {
    const s = $(id); if (!s) return;
    const i = Math.max(0, Math.min(s.options.length - 1, s.selectedIndex + d));
    if (i !== s.selectedIndex) { s.selectedIndex = i; s.dispatchEvent(new Event("input", {bubbles: true})); s.dispatchEvent(new Event("change", {bubbles: true})); }
  };
  const stepRange = (id, d) => {
    const r = $(id); if (!r) return;
    r.value = String(Math.max(+r.min, Math.min(+r.max, +r.value + d)));
    r.dispatchEvent(new Event("input", {bubbles: true})); r.dispatchEvent(new Event("change", {bubbles: true}));
  };
  const text = id => { const e = $(id); if (!e) return ""; return e.tagName === "SELECT" ? (e.options[e.selectedIndex] || {}).text || "" : (e.textContent || "").trim(); };
  const pressed = id => { const e = $(id); return !!e && e.getAttribute("aria-pressed") === "true"; };
  const magText = () => { const v = text("mag"); return v ? v.split(/[·(]/)[0].trim() : text("magInfo"); };
  const valveOpen = () => /open/i.test(text("valveState") || text("valveBtn"));
  const T_ = () => window.TWIN_UI || null;                  // the page's own functions (exported by the page)
  const stageNudge = (dx, dy) => { const t = T_(); if (t) t.nudge("stage", dx, dy, false); };
  const stageGoto = (xum, yum) => {
    const t = T_(); if (!t || !isFinite(xum) || !isFinite(yum)) return;
    t.S.stage.x = xum * 1000; t.S.stage.y = yum * 1000; t.sync();
  };
  // beam size: away from the condenser crossover = larger beam, towards it = smaller (about 25 % per press)
  const beamSize = d => {
    const t = T_();
    if (t) { const side = Math.sign(t.brightToKnob(t.S.bright)) || 1; t.stepIntensity(side * d * 3, true); }
    else stepRange("bright", 25 * d);
  };
  const focusStep = d => { const t = T_(); if (t) t.nudge("focus", d, 0); };   // the page's focus buttons repeat while held
  const num = (panel, k) => { const e = panel && panel.querySelector(`[data-in="${k}"]`); return e ? parseFloat(e.value) : NaN; };
  const S_ = () => { const t = T_(); return t ? t.S : null; };
  const fire = (e, ev) => e.dispatchEvent(new Event(ev, {bubbles: true}));
  const setSel = (id, v) => { const s = $(id); if (!s || s.value === v) return; s.value = v; fire(s, "change"); };
  const cycle = id => { const s = $(id); if (!s || !s.options.length) return; s.selectedIndex = (s.selectedIndex + 1) % s.options.length; fire(s, "change"); };
  const coarse = () => pressed("coarseBtn");
  const sgn = (v, d) => (v >= 0 ? "+" : "") + v.toFixed(d);
  const xy = (o, d) => o ? `x ${sgn(o.x, d)}  y ${sgn(o.y, d)}` : "";

  // Alignment: a selector picks what the X / Y knobs (arrows or the drag knob) act on, as the multifunction knobs
  // of a real column. The selection is pressed into the page's own controls (stigmator lens, direct alignment), so
  // the page shows the same thing (for example the beam tilt wobble of the pivot point alignment).
  const AL_NAME = {bs: "Beam shift", c2stig: "Condenser stigmator", objstig: "Objective stigmator", dstig: "Diffraction stigmator",
                   gun: "Gun tilt", gshift: "Gun shift", calign: "Condenser lens centre (C2)", ppx: "Beam tilt pivot point X",
                   ppy: "Beam tilt pivot point Y", btilt: "Rotation centre (beam tilt)", cfx: "Coma-free alignment X",
                   cfy: "Coma-free alignment Y", proj: "Diffraction alignment (projector)"};
  const DIRECT = ["gun", "gshift", "calign", "ppx", "ppy", "btilt", "cfx", "cfy", "proj"];
  const STIG = {c2stig: "stigC2", objstig: "stigObj", dstig: "stigDif"};
  const WOBBLING = ["ppx", "ppy", "cfx", "cfy"];
  let AL = "bs";
  const alignSelect = k => {
    AL = k;
    if (STIG[k]) press(STIG[k]);
    if (DIRECT.includes(k)) setSel("dirSel", k);
    else if (WOBBLING.includes(($("dirSel") || {}).value)) setSel("dirSel", "off");   // leaving the direct alignments ends them (Off: no wobble)
  };
  const alignNudge = (dx, dy) => {
    const t = T_(); if (!t) return;
    if (DIRECT.includes(AL)) setSel("dirSel", AL);
    if (STIG[AL] && !pressed(STIG[AL])) press(STIG[AL]);
    if (AL === "cfx" || AL === "cfy") t.nudge("btilt", dx * 0.2, dy * 0.2); else t.nudge(AL, dx, dy);   // as the page's own pad
  };
  const alignVal = () => {
    const s = S_(); if (!s) return "";
    const k = AL === "cfx" || AL === "cfy" ? "btilt" : AL;
    return xy(s[k], k === "bs" || k === "c2stig" ? 3 : k === "btilt" || k === "objstig" ? 1 : 2) + (k === "btilt" ? " mrad" : "") +
           (WOBBLING.includes(AL) ? " · wobbling" : "");
  };
  // Apertures: C2, objective, selected area: size, in / out, centring with the X / Y knobs
  const AP_LISTS = () => (T_() && T_().apertures) || {c2: [], obj: [], sa: []};
  const apCur = () => ($("apSel") || {}).value || "c2";
  const apSel = k => setSel("apSel", k);
  const apSize = k => { const s = S_(); return s && s[k] ? ((AP_LISTS()[k][s[k].size] || {}).n || "").replace(/^.*· /, "") : ""; };
  const apIn = k => { const s = S_(); return !!(s && s[k] && s[k].in); };
  const apText = k => `${apSize(k)} ${apIn(k) ? "IN" : "OUT"}`;
  const apNudge = (dx, dy) => { const t = T_(); if (t) t.nudge(apCur(), dx, dy); };
  // Camera (the acquisition settings of the page's Camera tab)
  const expStep = f => {
    const e = $("cm_acquire_exp"); if (!e) return;
    e.value = String(+Math.max(+e.min || 0.001, Math.min(+e.max || 10, (+e.value || 0.1) * f)).toPrecision(2)); fire(e, "change");
  };
  const tilt = (id, d) => stepRange(id, d * (coarse() ? 1 : 0.1));
  const zStep = d => { const t = T_(); if (t) t.nudge("z", d, 0); };
  const XYF = {al: alignNudge, ap: apNudge};

  const B = (act, label, aria) => `<button data-act="${act}" aria-label="${aria || label.replace(/<[^>]+>/g, "")}">${label}</button>`;
  const V = (key, cls) => `<span class="v ${cls || ""}" data-val="${key}"></span>`;
  const IN = (k, ph) => `<input type="number" step="0.01" data-in="${k}" data-enter="stageGo" placeholder="${ph}" aria-label="Stage ${k} in µm">`;
  const L = "&#9664;", R = "&#9654;", U = "&#9650;", D = "&#9660;";
  const PAD = `<div class="pad3"><span></span>${B("stU", U, "Stage up")}<span></span>${B("stL", L, "Stage left")}${B("stHome", "&#8962;", "Stage to centre")}${B("stR", R, "Stage right")}<span></span>${B("stD", D, "Stage down")}<span></span></div>`;
  const GO = `<div class="row"><span>X / Y (µm)</span>${IN("x", "X")}${IN("y", "Y")}${B("stageGo", "Go", "Stage go to")}</div>`;
  const flap = g => `<button class="flap" data-act="float:${g}" aria-label="Flap-out">&#9658;</button>`;
  const T = (g, t) => `<div class="ttl"><span>${t}</span>${flap(g)}</div>`;
  // an X / Y control: four arrows and a knob in the middle that is dragged (both repeat with Fine / Coarse)
  const XY = (p, name) => `<div class="pad3 xy"><span></span>${B(p + ":U", U, name + " Y up")}<span></span>${B(p + ":L", L, name + " X left")}<button class="knob" data-knob="${p}" aria-label="${name}: drag to adjust X and Y" title="Drag">&#10021;</button>${B(p + ":R", R, name + " X right")}<span></span>${B(p + ":D", D, name + " Y down")}<span></span></div>`;
  const SEL = (items, cls) => `<div class="sel ${cls || ""}">${items.map(([k, l]) => B("al:" + k, l, AL_NAME[k])).join("")}</div>`;
  const WOB = (lab, n) => `<div class="row"><span class="lab">${lab}</span><div class="pair">${["off", "image", "focus", "ht"].map((w, i) => B("wob:" + w, n[i], "Wobbler " + w)).join("")}</div></div>`;
  const CTL = (lab, dn, v, up, what, cls) => `<div class="row"><span class="lab">${lab}</span><div class="ctl">${B(dn, L, what + " down")}${V(v, cls || "box")}${B(up, R, what + " up")}</div></div>`;
  // Nion Swift-like property row: label, field, − and + (as an inspector row)
  const NR = (lab, dn, v, up, what) => `<div class="row"><span class="lab">${lab}</span>${V(v, "fld")}${B(dn, "&minus;", what + " down")}${B(up, "+", what + " up")}</div>`;

  // STEM (the page's STEM tab): scan, scanning detectors and EDS, on three more panels in every look. They press the
  // page's own STEM controls. Shown only when the instrument offers STEM (and EDS), as the page's STEM tab.
  const stemOk = () => { const t = $("tb-stem"); return !t || !t.hidden; };
  const edsOk = () => { const c = $("edsIn") && $("edsIn").closest(".cell"); return stemOk() && !(c && c.hidden); };
  const scaleNum = (id, f, lo, hi) => {
    const e = $(id); if (!e) return;
    e.value = String(+Math.max(lo, Math.min(hi, (+e.value || lo) * f)).toPrecision(3)); fire(e, "change");
  };
  const DETS = ["HAADF", "BF", "DF2", "DF4", "BF-S", "DF-S"], SHOWS = DETS.concat(["DPC", "iDPC", "dDPC"]);
  const SCANS = ["search", "preview", "acquire"], DPCS = ["DF4", "DF-S", "BF-S"];
  const detRow = d => { const t = $("stemDets"); return t ? t.querySelector(`tr[data-det="${d}"]`) : null; };
  const detBtn = d => { const r = detRow(d); return r ? r.querySelector('[data-act="in"]') : null; };
  const detFitted = d => {
    if (DETS.includes(d)) { const r = detRow(d); return !!r && !r.hidden; }
    const o = [...(($("stemLiveSel") || {}).options || [])].find(x => x.value === d); return !!o && !o.hidden;
  };
  const preset = k => { const z = $(`sp_${k}_size`), w = $(`sp_${k}_dwell`); return z && w ? `${z.value} px · ${w.value} µs` : ""; };
  const stemVals = () => ({stemMag: text("stemMag"), stemFov: text("stemMagVal"), stemCl: text("stemCl"), stemRot: text("stemRotVal"),
    stemScan: pressed("stem_search") ? "Search" : pressed("stem_preview") ? "Preview" : "Stopped (beam parked)", stemPos: text("stemPos"),
    stemProbe: text("stemProbe"), ...Object.fromEntries(SCANS.map(k => ["sp_" + k, preset(k)])),
    stemLive: text("stemLiveSel"), detGain: text("detGainVal"), detOff: text("detOffVal"), dpcRot: text("dpcRotVal"), dpcSrc: text("dpcSrc"),
    edsLive: ($("edsLive") || {}).value ? $("edsLive").value + " s" : "", edsDisp: text("edsDisp"), edsInfo: text("edsInfo")});
  const stemStates = () => ({tem: !pressed("stemOn"), stem: pressed("stemOn"), "scan:search": pressed("stem_search"), "scan:preview": pressed("stem_preview"),
    "scan:off": pressed("stem_off"), "view:scan": pressed("stemViewScan"), "view:scr": pressed("stemViewScr"), stemBlank: pressed("stemBlank"),
    edsIn: pressed("edsIn"), edsLog: !!($("edsLog") || {}).checked, stemAutoC: !!($("stemAutoC") || {}).checked,
    ...Object.fromEntries(DETS.map(d => ["det:in:" + d, !!detBtn(d) && detBtn(d).getAttribute("aria-pressed") === "true"])),
    ...Object.fromEntries(SHOWS.map(d => ["det:show:" + d, ($("stemLiveSel") || {}).value === d])),
    ...Object.fromEntries(DPCS.map(d => ["dpcSrc:" + d, ($("dpcSrc") || {}).value === d]))});
  // each look's way of drawing a value with down / up, a row of buttons, a title (as its other panels)
  const LOOKROW = {
    jeol: (lab, dn, v, up, what) => CTL(lab, dn, v, up, what),
    hitachi: (lab, dn, v, up, what) => `<div class="row"><span class="lab">${lab}</span>${V(v, "fld")}${B(up, U, what + " up")}${B(dn, D, what + " down")}</div>`,
    zeiss: (lab, dn, v, up, what) => `<div class="kv"><span>${lab} =</span>${V(v)}</div><div class="pair">${B(dn, "&minus; " + lab, what + " down")}${B(up, "+ " + lab, what + " up")}</div>`,
    tfs: (lab, dn, v, up, what) => `<div class="kv"><span>${lab}</span>${V(v)}</div><div class="pair">${B(dn, lab + " &lt;", what + " down")}${B(up, lab + " &gt;", what + " up")}</div>`,
    nion: (lab, dn, v, up, what) => NR(lab, dn, v, up, what),
  };
  const LOOKBTNS = (look, lab, btns) => look === "jeol" || look === "hitachi" || look === "nion"
    ? `<div class="row"><span class="lab">${lab}</span><div class="pair">${btns}</div></div>`
    : `${lab ? `<div class="kv"><span>${lab}</span></div>` : ""}<div class="pair">${btns}</div>`;
  const LOOKTTL = (look, g, t) => look === "tfs" ? T(g, t) : `<div class="ttl">${t}</div>`;
  // the makers' words for the STEM controls (guessed where no manual was at hand, see cookbook 10)
  const STEM_WORDS = {
    jeol: {scan: "STEM SCAN", det: "DETECTOR", eds: "EDS", mag: "MAG", cl: "CAM L", rot: "SCAN ROT", search: "SEARCH", preview: "PREVIEW",
           off: "SPOT (park)", acq: "PHOTO", view: ["STEM IMAGE", "SCREEN"], blank: "BLANK", probe: "COND (probe focus)", align: "AUTO ALIGN", stop: "STOP",
           size: "Size", dwell: "Dwell", inout: "IN / OUT", show: "VIEW", gain: "CONTRAST", off2: "BRIGHTNESS", acb: "ACB", autoc: "AUTO DISP",
           dpc: "DPC SEG", dpcRot: "DPC ROT", edsIn: "IN / OUT", live: "LIVE T", disp: "eV/ch", edsAcq: "START", save: "SAVE (.msa)", log: "LOG"},
    hitachi: {scan: "STEM scan", det: "Signal", eds: "EDX", mag: "Mag", cl: "Cam. length", rot: "Raster rot.", search: "Fast", preview: "Slow",
              off: "Spot (park)", acq: "Capture", view: ["Scan image", "Screen"], blank: "Blank", probe: "Cond. (probe focus)", align: "Auto align", stop: "Stop",
              size: "Pixels", dwell: "Dwell", inout: "Insert/Retract", show: "Display", gain: "Contrast", off2: "Brightness", acb: "ABCC", autoc: "Auto display",
              dpc: "DPC segments", dpcRot: "DPC rot.", edsIn: "Insert/Retract", live: "Live time", disp: "eV/ch", edsAcq: "Start", save: "Save .msa", log: "Log"},
    zeiss: {scan: "STEM", det: "STEM Detectors", eds: "EDX", mag: "STEM Mag", cl: "CL", rot: "Scan Rot", search: "Search", preview: "Preview",
            off: "Spot Mode", acq: "Grab", view: ["STEM Image", "Screen"], blank: "Blank", probe: "Probe Focus", align: "Auto Align", stop: "Stop",
            size: "Store", dwell: "Dwell", inout: "In / Out", show: "Show", gain: "Contrast", off2: "Brightness", acb: "ABC", autoc: "Auto Display",
            dpc: "DPC Segments", dpcRot: "DPC Rot", edsIn: "In / Out", live: "Live Time", disp: "eV/ch", edsAcq: "Acquire", save: "Save .msa", log: "Log"},
    tfs: {scan: "STEM Imaging", det: "STEM Detector", eds: "EDS", mag: "Mag", cl: "CL", rot: "Rotation", search: "Search", preview: "Preview",
          off: "Stop (park beam)", acq: "Acquire", view: ["Scan", "Flu screen"], blank: "Blank", probe: "Intensity (probe focus)", align: "STEM auto align", stop: "Stop",
          size: "Frame", dwell: "Dwell", inout: "Insert", show: "Show", gain: "Contrast", off2: "Brightness", acb: "Auto C/B", autoc: "Display auto contrast",
          dpc: "DPC segments", dpcRot: "DPC rotation", edsIn: "Insert", live: "Live time", disp: "Dispersion", edsAcq: "Acquire", save: "Save .msa", log: "Log scale"},
  };
  // Nion Swift-like: Swift's Scan Control panel (profiles Focus / Fast, Record, Stop) and its scan channels
  STEM_WORDS.nion = {scan: "Scan Control", det: "Scan Channels", eds: "EDS", mag: "Mag", cl: "Camera length", rot: "Rotation (deg)", search: "Focus", preview: "Fast",
    off: "Stop (park probe)", acq: "Record", view: ["Scan", "Ronchigram"], blank: "Blank", probe: "C2 (probe focus)", align: "Auto align", stop: "Stop",
    size: "Size", dwell: "Time (µs)", inout: "Insert", show: "Show", gain: "Gain", off2: "Offset", acb: "Auto C/B", autoc: "Auto display",
    dpc: "DPC segments", dpcRot: "DPC rotation", edsIn: "Insert", live: "Live time", disp: "eV/ch", edsAcq: "Acquire", save: "Save .msa", log: "Log"};
  const stemPanels = look => {
    const w = STEM_WORDS[look], row = LOOKROW[look], btns = (lab, b) => LOOKBTNS(look, lab, b), K = {search: w.search, preview: w.preview, acquire: w.acq};
    return {
      scan: () => `<div>${LOOKTTL(look, "scan", w.scan)}${row(w.mag, "stemMagDn", "stemMag", "stemMagUp", "STEM magnification")}${V("stemFov", "w")}` +
        `${row(w.cl, "stemClDn", "stemCl", "stemClUp", "STEM camera length")}${row(w.rot, "stemRotDn", "stemRot", "stemRotUp", "Scan rotation")}` +
        btns("Scan", `${B("scan:search", w.search, "Scan: search")}${B("scan:preview", w.preview, "Scan: preview")}${B("scan:off", w.off, "Stop the scan and park the beam")}`) +
        btns("", `${B("stemAcq", w.acq, "Acquire all shown detectors")}`) + `${V("stemScan", "w")}` +
        SCANS.map(k => row(K[k] + " " + w.size, "spSzDn:" + k, "sp_" + k, "spSzUp:" + k, K[k] + " scan size") +
                       btns(K[k] + " " + w.dwell, `${B("spDwDn:" + k, "÷2", K[k] + " dwell time down")}${B("spDwUp:" + k, "×2", K[k] + " dwell time up")}`)).join("") +
        btns("View", `${B("view:scan", w.view[0], "Main view: scan image")}${B("view:scr", w.view[1], "Main view: screen / camera")}${B("stemBlank", w.blank, "Blank the beam")}`) +
        btns(w.probe, `${B("stemIDn", "&minus;", "C2 probe focus down")}${B("stemIUp", "+", "C2 probe focus up")}`) +
        btns("", `${B("stemAlign", w.align, "STEM auto align")}${B("stemAlignStop", w.stop, "Stop the STEM auto align")}`) + `<div class="w">${V("stemProbe", "w")}</div></div>`,
      det: () => `<div>${LOOKTTL(look, "det", w.det)}` +
        DETS.map(d => `<div data-detrow="${d}">${btns(d, `${B("det:in:" + d, w.inout, d + " in or out")}${B("det:show:" + d, w.show, "Show " + d)}`)}</div>`).join("") +
        `<div data-detrow="DPC">${btns("DPC", ["DPC", "iDPC", "dDPC"].map(d => B("det:show:" + d, d, "Show " + d)).join(""))}</div>` +
        `<div class="kv"><span>Main image</span>${V("stemLive")}</div>` +
        row(w.gain, "gainDn", "detGain", "gainUp", "Detector gain") + row(w.off2, "offDn", "detOff", "offUp", "Detector offset") +
        btns("", `${B("stemAutoCB", w.acb, "Auto contrast / brightness of the shown detector")}${B("stemAutoC", w.autoc, "Display auto contrast")}`) +
        btns(w.dpc, DPCS.map(d => B("dpcSrc:" + d, d, "DPC segments " + d)).join("")) + row(w.dpcRot, "dpcRotDn", "dpcRot", "dpcRotUp", "DPC rotation") +
        `<canvas data-mirror="stemScr" width="200" height="200" style="width:200px;height:200px;display:block;margin:4px auto" aria-label="Screen / Ronchigram and detector layout"></canvas></div>`,
      eds: () => `<div>${LOOKTTL(look, "eds", w.eds)}${btns("", `${B("edsIn", w.edsIn, "EDS detector in or out")}${B("edsAcq", w.edsAcq, "Acquire an EDS spectrum")}${B("edsSave", w.save, "Save the spectrum (.msa)")}${B("edsLog", w.log, "Log scale")}`)}` +
        row(w.live, "edsLiveDn", "edsLive", "edsLiveUp", "EDS live time") + row(w.disp, "edsDispDn", "edsDisp", "edsDispUp", "EDS dispersion") +
        `<canvas data-mirror="edsPlot" width="260" height="90" style="width:100%;height:90px;display:block;margin-top:4px" aria-label="EDS spectrum"></canvas><div class="w">${V("edsInfo", "w")}</div></div>`,
    };
  };

  const PANELS = {
    jeol: {
      info: () => `<div><div class="ttl">Status</div><div class="row"><span class="lab">HT</span>${V("ht", "box")}</div><div class="row"><span class="lab">Vacuum</span>${V("vac", "ok")}</div></div>`,
      gun: () => `<div><div class="ttl">High Voltage Control</div>${CTL("HT", "htDn", "ht", "htUp", "High tension")}${CTL("Align File", "fegDn", "feg", "fegUp", "Alignment file")}<div class="row"><span></span>${B("fegRecall", "Load", "Load the alignment file (FEG register)")}</div></div>`,
      beam: () => `<div><div class="ttl">Specimen / Beam</div><div class="row"><span class="lab">Specimen</span>${B("holder", "Holder IN", "Insert or remove the specimen holder")}${B("dialog:spec", "Exchange…", "Specimen exchange")}</div><div class="row"><span class="lab">Beam</span><div class="pair">${B("beam", "Filament ON", "Beam on")}${B("valve", "Beam Valve", "Beam valve")}</div></div></div>`,
      mode: () => `<div><div class="row"><span class="lab">Operation</span><div class="pair">${B("tem", "TEM")}${B("stem", "Scanning")}</div></div><div class="row"><span class="lab">Image Forming</span><div class="pair">${B("img", "MAG")}${B("diff", "DIFF")}</div></div><div class="row"><span class="lab">Lens</span><div class="pair">${B("norm", "NTRL", "Normalize the lenses")}${B("bstop", "Beam Stopper", "Beam stop")}</div></div></div>`,
      mag: () => `<div><div class="row"><span class="lab">Magnification</span><div class="ctl">${B("magDn", L, "Magnification down")}${V("mag", "box big")}${B("magUp", R, "Magnification up")}</div></div><div class="row"><span class="lab">Mode</span><div class="pair">${B("rng:LM", "LOW MAG", "Magnification range LM")}${B("rng:Mi", "Mi", "Magnification range Mi")}${B("rng:SA", "SA", "Magnification range SA")}${B("rng:Mh", "Mh", "Magnification range Mh")}</div></div><div data-diff>${CTL("Camera Length", "clDn", "cl", "clUp", "Camera length")}</div></div>`,
      focus: () => `<div><div class="row"><span class="lab">Defocus</span><div class="ctl">${B("fDn", L, "Defocus down")}${V("focus", "box")}${B("fUp", R, "Defocus up")}</div></div><div class="row"><span></span>${B("fStd", "STD Focus", "Standard focus")}</div><div class="row"><span class="lab">Step</span><div class="pair">${B("fine", "FINE", "Fine steps")}${B("coarse", "COARSE", "Coarse steps")}</div></div></div>`,
      illum: () => `<div><div class="row"><span class="lab">Spot</span><div class="ctl">${B("spotDn", L, "Spot size down")}${V("spot", "box")}${B("spotUp", R, "Spot size up")}</div></div><div class="row"><span class="lab">Brightness</span><div class="ctl">${B("brDn", L, "Smaller beam")}${V("bright", "box")}${B("brUp", R, "Larger beam")}</div></div></div>`,
      align: () => `<div><div class="ttl">Alignment Panel for Maintenance</div><div class="row"><span class="lab">DEF Select</span></div>${SEL([["gun", "GUN"], ["gshift", "GUN SHIFT"], ["bs", "BRIGHT SHIFT"], ["calign", "CLA"], ["ppx", "Compensator Tilt X"], ["ppy", "Compensator Tilt Y"], ["btilt", "BRIGHT TILT (HT center)"], ["cfx", "COMA X"], ["cfy", "COMA Y"], ["proj", "PLA"]])}<div class="row"><span class="lab">STIG</span><div class="pair">${B("al:c2stig", "COND STIG", "Condenser stigmator")}${B("al:objstig", "OL STIG", "Objective stigmator")}${B("al:dstig", "IL STIG", "Diffraction stigmator")}</div></div>${V("alName", "box")}${V("al", "box")}${XY("al", "DEF/STIG")}${WOB("Wobbler", ["OFF", "IMAGE WOBB", "FOCUS", "HT WOBB"])}</div>`,
      ap: () => `<div><div class="ttl">Aperture</div><div class="row"><span class="lab">Select</span><div class="pair">${B("apSel:c2", "CLA", "Condenser aperture")}${B("apSel:obj", "OLA", "Objective aperture")}${B("apSel:sa", "SAA", "Selected area aperture")}</div></div>${CTL("Size", "apSzDn", "apSize", "apSzUp", "Aperture size")}<div class="row"><span class="lab">Position</span>${B("apIn", "IN / OUT", "Insert or retract the aperture")}</div>${V("apv", "box")}${XY("ap", "Aperture")}</div>`,
      stage: () => `<div><div class="ttl">Stage</div>${V("stage", "box")}${PAD}${CTL("Z", "zDn", "z", "zUp", "Stage Z")}${CTL("Tilt X", "taDn", "ta", "taUp", "Tilt alpha")}${CTL("Tilt Y", "tbDn", "tb", "tbUp", "Tilt beta")}<div class="row"><span></span>${B("tilt0", "Stage Neutral (tilt)", "Tilt alpha and beta to zero")}</div></div>`,
      camera: () => `<div><div class="ttl">Camera View</div><div class="pair">${B("live", "Start View")}${B("acq", "Acquire")}${B("fft", "LiveFFT", "Live FFT")}</div>${CTL("Exposure", "expDn", "exp", "expUp", "Exposure time")}${CTL("Binning", "binDn", "bin", "binUp", "Binning")}<div class="row"><span class="lab">Process</span>${B("corr", "Gain / Raw", "Image correction")}${V("corr")}</div><div class="row"><span class="lab">Screen</span><div class="pair">${B("scrIn", "DOWN", "Screen down")}${B("scrOut", "UP", "Screen up")}</div></div></div>`,
    },
    hitachi: {
      info: () => `<div class="navy"><div class="big">&#9679; ${V("mag", "g")}</div><div class="g">${V("mode")}&nbsp;&nbsp;${V("spotS")}</div><div class="g">${V("ht")}&nbsp;&nbsp;${V("vac")}</div></div>`,
      gun: () => `<div><div class="ttl">HV/Filament operation</div><div class="row"><span class="lab">Acc. voltage</span>${V("ht", "fld")}${B("htUp", U, "High tension up")}${B("htDn", D, "High tension down")}</div><div class="row"><span class="lab">Cond. memory</span>${V("feg", "fld")}${B("fegUp", U, "Next condition")}${B("fegDn", D, "Previous condition")}</div><div class="pair">${B("fegRecall", "Recall", "Recall the condition memory (FEG register)")}</div></div>`,
      beam: () => `<div><div class="ttl">Beam / Column valve</div><div class="row"><span class="lab">HV</span>${V("ht", "fld")}</div><div class="row"><span class="lab">Specimen</span>${B("holder", "Insert/Retract", "Insert or remove the specimen holder")}${B("dialog:spec", "Specimen…", "Specimen exchange")}</div><div class="row"><span class="lab">Beam</span>${B("beam", "On", "Beam on")}</div><div class="row"><span class="lab">Column valve</span>${B("valve", "Open/Close", "Column valve")}</div></div>`,
      mode: () => `<div><div class="ttl">Column mode control</div><div class="pair">${B("img", "Zoom-1")}${B("diff", "Diff")}${B("tem", "TEM")}${B("stem", "Scan")}</div><div class="pair">${B("norm", "Lens reset", "Normalize the lenses")}${B("bstop", "Beam stopper", "Beam stop")}</div></div>`,
      mag: () => `<div><div class="ttl">Magnification</div><div class="row">${V("mag", "fld")}${B("magUp", U, "Magnification up")}${B("magDn", D, "Magnification down")}</div><div class="pair">${B("rng:LM", "Low Mag", "Magnification range LM")}${B("rng:Mi", "Mi", "Magnification range Mi")}${B("rng:SA", "SA", "Magnification range SA")}${B("rng:Mh", "High Mag", "Magnification range Mh")}</div><div class="row" data-diff><span class="lab">Camera length</span>${V("cl", "fld")}${B("clUp", U, "Camera length up")}${B("clDn", D, "Camera length down")}</div></div>`,
      focus: () => `<div><div class="ttl">Focus</div><div class="row">${V("focus", "fld")}${B("fUp", U, "Focus up")}${B("fDn", D, "Focus down")}${B("fStd", "Std", "Standard focus")}</div><div class="row"><span class="lab">Step</span>${B("fine", "Fine", "Fine steps")}${B("coarse", "Coarse", "Coarse steps")}</div></div>`,
      illum: () => `<div><div class="ttl">Brightness / Spot</div><div class="row"><span class="lab">Brightness</span>${V("bright", "fld")}${B("brUp", U, "Larger beam")}${B("brDn", D, "Smaller beam")}</div><div class="row"><span class="lab">Spot</span>${V("spot", "fld")}${B("spotUp", U, "Spot size up")}${B("spotDn", D, "Spot size down")}</div></div>`,
      align: () => `<div><div class="ttl">Alignment</div>${SEL([["bs", "BH (Beam horizontal)"], ["gun", "GT (Gun tilt)"], ["gshift", "GS (Gun shift)"], ["calign", "Cond. align"], ["ppx", "Tilt pivot X"], ["ppy", "Tilt pivot Y"], ["btilt", "MDL (Rot. center)"], ["cfx", "Coma free X"], ["cfy", "Coma free Y"], ["proj", "Proj. align"]])}<div class="row"><span class="lab">Stigma</span><div class="pair">${B("al:c2stig", "Cond.", "Condenser stigmator")}${B("al:objstig", "Obj.", "Objective stigmator")}${B("al:dstig", "IL", "Diffraction stigmator")}</div></div><div class="row"><span class="lab">${V("alName")}</span>${V("al", "fld")}</div>${XY("al", "X / Y knobs")}${WOB("Align Wobb", ["Off", "Image", "Focus", "HV"])}</div>`,
      ap: () => `<div><div class="ttl">Movable aperture</div><div class="pair">${B("apSel:c2", "Cond.", "Condenser aperture")}${B("apSel:obj", "Obj.", "Objective aperture")}${B("apSel:sa", "SA", "Selected area aperture")}</div><div class="row"><span class="lab">Hole</span>${V("apSize", "fld")}${B("apSzUp", U, "Aperture size up")}${B("apSzDn", D, "Aperture size down")}</div><div class="row"><span class="lab">Position</span>${V("apv", "fld")}${B("apIn", "In/Out", "Insert or retract the aperture")}</div>${XY("ap", "Aperture")}</div>`,
      stage: () => `<div><div class="ttl">Stage operation</div><div class="map" data-map="1" title="Click to move the stage there (±20 µm)"><i data-dot></i></div>${V("stage", "fld")}<div class="row"><span class="lab">x / y µm</span>${IN("x", "X")}${IN("y", "Y")}</div><div class="pair">${B("stageGo", "Start", "Stage go to")}${B("stHome", "Reset", "Stage to centre")}</div><div class="row"><span class="lab">Z</span>${V("z", "fld")}${B("zUp", U, "Stage Z up")}${B("zDn", D, "Stage Z down")}</div><div class="row"><span class="lab">Tilt X</span>${V("ta", "fld")}${B("taUp", U, "Tilt alpha up")}${B("taDn", D, "Tilt alpha down")}</div><div class="row"><span class="lab">Tilt Y</span>${V("tb", "fld")}${B("tbUp", U, "Tilt beta up")}${B("tbDn", D, "Tilt beta down")}</div><div class="pair">${B("tilt0", "Tilt reset", "Tilt alpha and beta to zero")}</div></div>`,
      camera: () => `<div><div class="ttl">Camera</div><div class="pair">${B("live", "Run", "Live")}${B("acq", "Save", "Acquire")}${B("screen", "Screen / Main", "Screen")}${B("fft", "FFT", "Live FFT")}</div><div class="row"><span class="lab">Exposure</span>${V("exp", "fld")}${B("expUp", U, "Exposure time up")}${B("expDn", D, "Exposure time down")}</div><div class="row"><span class="lab">Binning</span>${V("bin", "fld")}${B("binUp", U, "Binning up")}${B("binDn", D, "Binning down")}</div><div class="row"><span class="lab">Correction</span>${V("corr", "fld")}${B("corr", "Change", "Image correction")}</div></div>`,
    },
    zeiss: {
      info: () => `<div><div class="ttl">Vac</div><div class="kv"><span>EHT</span>${V("ht")}</div><div class="kv"><span>Vac Status</span>${V("vac")}</div></div>`,
      gun: () => `<div><div class="ttl">Gun</div><div class="kv"><span>High Voltage =</span>${V("ht")}</div><div class="pair">${B("htDn", "&minus; HT", "High tension down")}${B("htUp", "+ HT", "High tension up")}</div><div class="kv"><span>Gun Settings =</span>${V("feg")}</div><div class="pair">${B("fegDn", "&lt;", "Previous gun settings")}${B("fegUp", "&gt;", "Next gun settings")}${B("fegRecall", "Restore", "Restore the gun settings (FEG register)")}</div></div>`,
      beam: () => `<div><div class="ttl">Gun / Beam</div><div class="pair">${B("holder", "Holder", "Insert or remove the specimen holder")}${B("dialog:spec", "Specimen…", "Specimen exchange")}</div><div class="pair">${B("beam", "Filament On", "Beam on")}${B("valve", "Column Valves", "Column valve")}</div></div>`,
      mode: () => `<div><div class="ttl">EM Mode</div><div class="pair">${B("img", "Image")}${B("diff", "Diffraction")}${B("tem", "TEM")}${B("stem", "STEM")}</div><div class="pair">${B("norm", "Lens Normalise", "Normalize the lenses")}${B("bstop", "Beam Stop", "Beam stop")}</div></div>`,
      mag: () => `<div><div class="ttl">Magnification</div><div class="kv"><span>Mag =</span>${V("mag")}</div><div class="pair">${B("magDn", "&minus; Mag", "Magnification down")}${B("magUp", "+ Mag", "Magnification up")}</div><div class="pair">${B("rng:LM", "LM", "Magnification range LM")}${B("rng:Mi", "Mi", "Magnification range Mi")}${B("rng:SA", "SA", "Magnification range SA")}${B("rng:Mh", "Mh", "Magnification range Mh")}</div><div data-diff><div class="kv"><span>Camera Length =</span>${V("cl")}</div><div class="pair">${B("clDn", "&minus; CL", "Camera length down")}${B("clUp", "+ CL", "Camera length up")}</div></div></div>`,
      focus: () => `<div><div class="ttl">Focus</div><div class="kv"><span>Defocus =</span>${V("focus")}</div><div class="pair">${B("fDn", "&minus; Focus", "Focus down")}${B("fUp", "+ Focus", "Focus up")}${B("fStd", "Reset", "Standard focus")}</div><div class="pair">${B("fine", "Fine", "Fine steps")}${B("coarse", "Coarse", "Coarse steps")}</div></div>`,
      illum: () => `<div><div class="ttl">Illumination</div><div class="kv"><span>Spot =</span>${V("spot")}</div><div class="pair">${B("spotDn", "&minus; Spot", "Spot size down")}${B("spotUp", "+ Spot", "Spot size up")}</div><div class="kv"><span>Illumination =</span>${V("bright")}</div><div class="pair">${B("brDn", "&minus; Illum.", "Smaller beam")}${B("brUp", "+ Illum.", "Larger beam")}</div></div>`,
      align: () => `<div><div class="ttl">Adjust</div>${SEL([["bs", "Illumination Shift"], ["gshift", "Gun Shift"], ["gun", "Gun Tilt"], ["calign", "Condenser Centring"], ["ppx", "Pivot Point X"], ["ppy", "Pivot Point Y"], ["btilt", "Rotation Centre"], ["cfx", "Coma-free X"], ["cfy", "Coma-free Y"], ["proj", "Diffraction Shift"], ["c2stig", "Condenser Stigmator"], ["objstig", "Objective Stigmator"], ["dstig", "Diffraction Stigmator"]], "list")}<div class="kv"><span>${V("alName")} =</span>${V("al")}</div><div class="kv"><span>Set to panel X Y knobs</span></div>${XY("al", "Panel X Y knobs")}${WOB("Wobble", ["Off", "Image", "Focus", "HT"])}</div>`,
      ap: () => `<div><div class="ttl">Apertures</div><div class="pair">${B("apSel:c2", "C2", "Condenser aperture")}${B("apSel:obj", "Objective", "Objective aperture")}${B("apSel:sa", "SA", "Selected area aperture")}</div><div class="kv"><span>Size =</span>${V("apSize")}</div><div class="pair">${B("apSzDn", "&minus; Size", "Aperture size down")}${B("apSzUp", "+ Size", "Aperture size up")}${B("apIn", "In / Out", "Insert or retract the aperture")}</div><div class="kv"><span>Position =</span>${V("apv")}</div>${XY("ap", "Aperture")}</div>`,
      stage: () => `<div><div class="ttl">Goniometer</div><div class="kv"><span>Stage at</span>${V("stage")}</div>${GO}<div class="kv"><span>Z =</span>${V("z")}</div><div class="pair">${B("zDn", "&minus; Z", "Stage Z down")}${B("zUp", "+ Z", "Stage Z up")}</div><div class="kv"><span>Tilt &alpha; =</span>${V("ta")}</div><div class="pair">${B("taDn", "&minus; &alpha;", "Tilt alpha down")}${B("taUp", "+ &alpha;", "Tilt alpha up")}</div><div class="kv"><span>Tilt &beta; =</span>${V("tb")}</div><div class="pair">${B("tbDn", "&minus; &beta;", "Tilt beta down")}${B("tbUp", "+ &beta;", "Tilt beta up")}${B("tilt0", "Zero Tilt", "Tilt alpha and beta to zero")}</div></div>`,
      camera: () => `<div><div class="ttl">Camera</div><div class="pair">${B("live", "Live")}${B("acq", "Acquire")}${B("fft", "FFT", "Live FFT")}</div><div class="kv"><span>Exposure =</span>${V("exp")}</div><div class="pair">${B("expDn", "&minus; Exp.", "Exposure time down")}${B("expUp", "+ Exp.", "Exposure time up")}</div><div class="kv"><span>Binning =</span>${V("bin")}</div><div class="pair">${B("binDn", "&minus; Bin", "Binning down")}${B("binUp", "+ Bin", "Binning up")}${B("corr", "Correction", "Image correction")}</div><div class="kv"><span>Correction =</span>${V("corr")}</div><div class="pair">${B("scrIn", "Screen Down", "Screen down")}${B("scrOut", "Screen Up", "Screen up")}</div></div>`,
    },
    tfs: {
      info: () => `<div>${T("info", "Vacuum")}<div class="kv"><span>High tension</span>${V("ht")}</div><div class="kv"><span>Vacuum</span>${V("vac")}</div></div>`,
      gun: () => `<div>${T("gun", "FEG Control")}<div class="kv"><span>High Tension</span>${V("ht")}</div><div class="pair">${B("htDn", "HT &lt;", "High tension down")}${B("htUp", "HT &gt;", "High tension up")}</div><div class="kv"><span>FEG Register</span>${V("feg")}</div><div class="pair">${B("fegDn", "&lt;", "Previous FEG register")}${B("fegUp", "&gt;", "Next FEG register")}${B("fegRecall", "Set", "Set the FEG register")}</div></div>`,
      beam: () => `<div>${T("beam", "Beam Settings")}<div class="pair">${B("holder", "Holder", "Insert or remove the specimen holder")}${B("dialog:spec", "Sample Exchange…", "Specimen exchange")}</div><div class="pair">${B("beam", "Beam", "Beam on")}${B("valve", "Col. Valves Closed", "Column valves")}</div></div>`,
      mode: () => `<div>${T("mode", "Mode")}<div class="pair">${B("img", "Imaging")}${B("diff", "Diffraction")}${B("tem", "TEM")}${B("stem", "STEM")}</div><div class="pair">${B("norm", "Normalize All", "Normalize the lenses")}${B("bstop", "Beam Stop", "Beam stop")}</div></div>`,
      mag: () => `<div>${T("mag", "Magnification")}<div class="ctl">${B("magDn", "&lt;", "Magnification down")}${V("mag")}${B("magUp", "&gt;", "Magnification up")}</div><div class="pair">${B("rng:LM", "LM", "Magnification range LM")}${B("rng:Mi", "Mi", "Magnification range Mi")}${B("rng:SA", "SA", "Magnification range SA")}${B("rng:Mh", "Mh", "Magnification range Mh")}</div><div data-diff><div class="kv"><span>Camera length</span>${V("cl")}</div><div class="pair">${B("clDn", "CL &lt;", "Camera length down")}${B("clUp", "CL &gt;", "Camera length up")}</div></div></div>`,
      focus: () => `<div>${T("focus", "Focus")}<div class="ctl">${B("fDn", "&lt;", "Focus down")}${V("focus")}${B("fUp", "&gt;", "Focus up")}</div><div class="pair">${B("fStd", "Eucentric Focus", "Standard focus")}</div><div class="pair">${B("fine", "Fine", "Fine steps")}${B("coarse", "Coarse", "Coarse steps")}</div></div>`,
      illum: () => `<div>${T("illum", "Intensity / Spot size")}<div class="kv"><span>Spot size</span>${V("spot")}</div><div class="pair">${B("spotDn", "Spot &lt;", "Spot size down")}${B("spotUp", "Spot &gt;", "Spot size up")}</div><div class="kv"><span>Intensity</span>${V("bright")}</div><div class="pair">${B("brDn", "Int. &lt;", "Smaller beam")}${B("brUp", "Int. &gt;", "Larger beam")}</div></div>`,
      align: () => `<div>${T("align", "Direct Alignments")}${SEL([["gun", "Gun tilt"], ["gshift", "Gun shift"], ["calign", "Condenser lens centering"], ["ppx", "Beam tilt pp X"], ["ppy", "Beam tilt pp Y"], ["btilt", "Rotation center"], ["cfx", "Coma-free alignment X"], ["cfy", "Coma-free alignment Y"], ["proj", "Diffraction alignment"]], "list")}<div class="pair">${B("al:bs", "Done", "Done: the multifunction knobs move the beam shift")}</div><div class="kv"><span>Stigmator</span></div><div class="pair">${B("al:bs", "None", "No stigmator: beam shift")}${B("al:c2stig", "Condenser")}${B("al:objstig", "Objective")}${B("al:dstig", "Diffraction")}</div><div class="kv"><span>${V("alName")}</span>${V("al")}</div>${XY("al", "Multifunction")}${WOB("Wobbler", ["Off", "Image", "Focus", "HT"])}</div>`,
      ap: () => `<div>${T("ap", "Apertures")}${[["c2", "C2"], ["obj", "Objective"], ["sa", "SA"]].map(([k, n]) => `<div class="row"><span class="lab">${n}</span>${V("ap_" + k)}${B("apSzDn:" + k, "&lt;", n + " aperture size down")}${B("apSzUp:" + k, "&gt;", n + " aperture size up")}${B("apIn:" + k, "In", n + " aperture in or out")}</div>`).join("")}<div class="pair">${B("apSel:c2", "Adjust C2", "Centre the C2 aperture with the multifunction knobs")}${B("apSel:obj", "Adjust Obj.", "Centre the objective aperture")}${B("apSel:sa", "Adjust SA", "Centre the SA aperture")}</div><div class="kv"><span>Position</span>${V("apv")}</div>${XY("ap", "Multifunction")}</div>`,
      stage: () => `<div>${T("stage", "Stage2")}<div class="kv"><span>Position</span>${V("stage")}</div>${GO}${PAD}<div class="kv"><span>Z</span>${V("z")}</div><div class="pair">${B("zDn", "Z &lt;", "Stage Z down")}${B("zUp", "Z &gt;", "Stage Z up")}</div><div class="kv"><span>&alpha; tilt</span>${V("ta")}</div><div class="pair">${B("taDn", "&alpha; &lt;", "Tilt alpha down")}${B("taUp", "&alpha; &gt;", "Tilt alpha up")}</div><div class="kv"><span>&beta; tilt</span>${V("tb")}</div><div class="pair">${B("tbDn", "&beta; &lt;", "Tilt beta down")}${B("tbUp", "&beta; &gt;", "Tilt beta up")}${B("tilt0", "Reset Tilt", "Tilt alpha and beta to zero")}</div>${WOB("Wobbler", ["Off", "Image", "Focus", "HT"])}</div>`,
      camera: () => `<div>${T("camera", "Camera")}<div class="pair">${B("live", "Search")}${B("acq", "Acquire")}${B("fft", "Live FFT", "Live FFT")}</div><div class="kv"><span>Exposure time</span>${V("exp")}</div><div class="pair">${B("expDn", "Exp. &lt;", "Exposure time down")}${B("expUp", "Exp. &gt;", "Exposure time up")}</div><div class="kv"><span>Binning</span>${V("bin")}</div><div class="pair">${B("binDn", "Bin &lt;", "Binning down")}${B("binUp", "Bin &gt;", "Binning up")}</div><div class="kv"><span>Processing</span>${V("corr")}</div><div class="pair">${B("corr", "Processing", "Image correction")}${B("scrOut", "Screen Lift", "Screen up")}${B("scrIn", "Screen Down", "Screen down")}</div></div>`,
    },
    // Nion Swift-like: Swift's inspector sections (a disclosure title, label | field | − +), camera / scan control
    // panels as Swift's instrumentation; lens names after Nion's aberration notation (C10 defocus, C12 stigmator, C21 coma)
    nion: {
      info: () => `<div><div class="ttl">Info</div><div class="kv"><span>High tension</span>${V("ht")}</div><div class="kv"><span>Vacuum</span>${V("vac")}</div><div class="kv"><span>Mode</span>${V("mode")}</div></div>`,
      gun: () => `<div><div class="ttl">Gun</div>${NR("HT", "htDn", "ht", "htUp", "High tension")}${NR("Gun setting", "fegDn", "feg", "fegUp", "Gun setting (FEG register)")}<div class="pair">${B("fegRecall", "Apply setting", "Apply the gun setting (FEG register)")}</div></div>`,
      beam: () => `<div><div class="ttl">Column</div><div class="pair">${B("holder", "Sample in", "Insert or remove the specimen holder")}${B("dialog:spec", "Sample…", "Specimen exchange")}</div><div class="pair">${B("beam", "Beam on", "Beam on")}${B("valve", "Column valve", "Column valve")}</div></div>`,
      mode: () => `<div><div class="ttl">Optics Mode</div><div class="pair">${B("img", "Image")}${B("diff", "Diffraction")}</div><div class="pair">${B("tem", "TEM")}${B("stem", "STEM")}</div><div class="pair">${B("norm", "Degauss lenses", "Normalize the lenses")}${B("bstop", "Beam stop", "Beam stop")}</div></div>`,
      mag: () => `<div><div class="ttl">Magnification</div>${NR("Mag", "magDn", "mag", "magUp", "Magnification")}<div class="pair">${B("rng:LM", "LM", "Magnification range LM")}${B("rng:Mi", "Mi", "Magnification range Mi")}${B("rng:SA", "SA", "Magnification range SA")}${B("rng:Mh", "Mh", "Magnification range Mh")}</div><div data-diff>${NR("Camera length", "clDn", "cl", "clUp", "Camera length")}</div></div>`,
      focus: () => `<div><div class="ttl">Focus</div>${NR("C10 (defocus)", "fDn", "focus", "fUp", "Defocus")}<div class="pair">${B("fStd", "Eucentric", "Standard focus")}${B("fine", "Fine", "Fine steps")}${B("coarse", "Coarse", "Coarse steps")}</div></div>`,
      illum: () => `<div><div class="ttl">Probe</div>${NR("Spot", "spotDn", "spot", "spotUp", "Spot size")}${NR("C2 (beam size)", "brDn", "bright", "brUp", "Beam size")}</div>`,
      align: () => `<div><div class="ttl">Alignment</div>${SEL([["bs", "Beam shift"], ["gun", "Gun tilt"], ["gshift", "Gun shift"], ["calign", "C2 centring"], ["ppx", "Pivot point X"], ["ppy", "Pivot point Y"], ["btilt", "Rotation centre"], ["cfx", "C21 (coma) X"], ["cfy", "C21 (coma) Y"], ["proj", "Projector shift"], ["c2stig", "C2 stigmator"], ["objstig", "C12 (obj. stig)"], ["dstig", "Diff. stigmator"]], "list")}<div class="kv"><span>${V("alName")}</span>${V("al", "fld")}</div>${XY("al", "Alignment")}${WOB("Wobbler", ["Off", "Image", "Focus", "HT"])}</div>`,
      ap: () => `<div><div class="ttl">Apertures</div><div class="pair">${B("apSel:c2", "C2", "Condenser aperture")}${B("apSel:obj", "Objective", "Objective aperture")}${B("apSel:sa", "SA", "Selected area aperture")}</div>${NR("Size", "apSzDn", "apSize", "apSzUp", "Aperture size")}<div class="kv"><span>Position</span>${V("apv", "fld")}</div><div class="pair">${B("apIn", "Insert / retract", "Insert or retract the aperture")}</div>${XY("ap", "Aperture")}</div>`,
      stage: () => `<div><div class="ttl">Stage</div><div class="kv"><span>Position</span>${V("stage", "fld")}</div>${GO}${PAD}${NR("Z", "zDn", "z", "zUp", "Stage Z")}${NR("α tilt", "taDn", "ta", "taUp", "Tilt alpha")}${NR("β tilt", "tbDn", "tb", "tbUp", "Tilt beta")}<div class="pair">${B("tilt0", "Zero tilt", "Tilt alpha and beta to zero")}</div></div>`,
      camera: () => `<div><div class="ttl">Camera Control</div><div class="pair">${B("live", "View", "Live")}${B("acq", "Acquire")}${B("fft", "Live FFT", "Live FFT")}</div>${NR("Exposure", "expDn", "exp", "expUp", "Exposure time")}${NR("Binning", "binDn", "bin", "binUp", "Binning")}<div class="kv"><span>Processing</span>${V("corr", "fld")}</div><div class="pair">${B("corr", "Gain / dark ⇄ raw", "Image correction")}</div><div class="pair">${B("scrIn", "Screen in", "Screen down")}${B("scrOut", "Screen out", "Screen up")}</div></div>`,
    },
  };
  for (const look of Object.keys(PANELS)) Object.assign(PANELS[look], stemPanels(look));
  // Thermo-like: the TEM UI's worksets (tabs over the control panels; the pop-up panel opens any other one)
  const WORKSETS = {Setup: ["info", "gun", "beam", "ap"], Search: ["beam", "mag", "illum", "focus", "stage", "mode"],
                    Tune: ["gun", "illum", "ap", "focus", "mode"], Alignment: ["align", "illum", "mag"], Camera: ["camera", "mag", "focus", "mode"],
                    STEM: ["mode", "scan", "det", "eds", "focus", "illum"]};
  const workset = w => {
    const col = document.getElementById("uxCol"); if (!col || !WORKSETS[w]) return;
    col.querySelectorAll("[data-ws]").forEach(t => t.setAttribute("aria-selected", String(t.dataset.ws === w)));
    col.querySelectorAll(":scope > .ux").forEach(p => { p.hidden = !WORKSETS[w].includes(p.dataset.group); });
  };
  document.addEventListener("click", e => { const t = e.target.closest && e.target.closest(".ux-worksets [data-ws]"); if (t) workset(t.dataset.ws); });
  document.addEventListener("keydown", e => { const t = e.target.closest && e.target.closest(".ux-worksets [data-ws]"); if (t && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); workset(t.dataset.ws); } });
  // Each maker's panel names and menus, after its operator software and operating manuals:
  //  JEOL TEM Controller (TEMCON): main window, High Voltage Control window, menu Maintenance > Alignment opens the
  //    "Alignment Panel for Maintenance" (DEF Select, Compensator, Wobbler); MAG1 / SA DIFF / STD FOCUS / HT WOBB /
  //    BRIGHT TILT / COND STIG / OL STIG are keys of the operation panels; the camera runs in its own program.
  //  Hitachi TEM system control window: sections HV/Filament operation, Column mode control, Camera, Stage operation;
  //    the alignments are under the Maintenance pull-down; the camera window has File and Function menus.
  //  Zeiss WinTEM: pull-down menus File, View, Control, Alignment (Gun Alignment, Illumination, AIS), Settings, Tools;
  //    tab sheets Gun, TEM, Adjust, Vac; NavBoxes are "set to panel X Y knobs".
  //  Thermo Fisher TEM UI: no classic menu bar; worksets (tabs) over control panels, a pop-up panel for any other
  //    control panel, flap-outs (Stage2: Reset Holder, Wobbler), Direct Alignments, FEG Registers.
  //  Nion Swift (open source, GPL-3.0; only its look is followed here, no code or assets): Data Panel at the left,
  //    display panels in the middle, utility panels docked at the right and listed in the Window menu; inspector-like
  //    sections (disclosure title, label | field rows); Camera Control and Scan Control panels of its instrumentation
  //    (View / Acquire, scan profiles, Record); the lenses in Nion's aberration notation (C10, C12, C21).
  // Every look keeps one common entry, a View menu listing its panels by the maker's names, so that an agent always
  // finds the panels (floating ones too); the maker's own menus come beside it.
  const TITLES = {
    jeol: {info: "Main", gun: "High Voltage Control", beam: "Specimen / Beam", mode: "Lens Mode", mag: "MAG / CAM L", focus: "OBJ FOCUS",
           illum: "BRIGHTNESS / SPOT SIZE", align: "Alignment Panel for Maintenance", ap: "Aperture", stage: "Stage", camera: "Camera View",
           scan: "STEM SCAN", det: "DETECTOR", eds: "EDS"},
    hitachi: {info: "Information", gun: "HV/Filament operation", beam: "Beam / Column valve", mode: "Column mode control", mag: "Magnification",
              focus: "Focus", illum: "Brightness / Spot", align: "Alignment", ap: "Movable aperture", stage: "Stage operation", camera: "Camera",
              scan: "STEM scan", det: "Signal", eds: "EDX"},
    zeiss: {info: "Vac", gun: "Gun", beam: "Gun / Beam", mode: "EM Mode", mag: "Magnification", focus: "Focus", illum: "Illumination",
            align: "Adjust", ap: "Apertures", stage: "Goniometer", camera: "Camera", scan: "STEM", det: "STEM Detectors", eds: "EDX"},
    tfs: {info: "Vacuum", gun: "FEG Control", beam: "Beam Settings", mode: "Mode", mag: "Magnification", focus: "Focus",
          illum: "Intensity / Spot size", align: "Direct Alignments", ap: "Apertures", stage: "Stage2", camera: "Camera",
          scan: "STEM Imaging", det: "STEM Detector", eds: "EDS"},
    nion: {info: "Info", gun: "Gun", beam: "Column", mode: "Optics Mode", mag: "Magnification", focus: "Focus", illum: "Probe",
           align: "Alignment", ap: "Apertures", stage: "Stage", camera: "Camera Control", scan: "Scan Control", det: "Scan Channels", eds: "EDS"},
  };
  const OA = k => "open:align+al:" + k, OW = w => "open:align+wob:" + w;
  const views = (look, fmt) => ["info", "gun", "beam", "mode", "mag", "focus", "illum", "align", "ap", "stage", "camera", "scan", "det", "eds"].map(g => [fmt(TITLES[look][g]), "open:" + g]);
  const MENUS = {
    // JEOL-like: few menus; the column is worked from the operation panels (the panels here)
    jeol: () => [
      ["File", [["Specimen Exchange…", "dialog:spec"], ["Save Image…", "acq"]]],
      ["View", views("jeol", t => t)],
      ["Maintenance", [["Alignment…", "open:align"], "-",
                       ["DEF Select: GUN", OA("gun")], ["DEF Select: GUN SHIFT", OA("gshift")], ["DEF Select: CLA", OA("calign")], ["DEF Select: BRIGHT SHIFT", OA("bs")],
                       ["DEF Select: PLA", OA("proj")], ["Compensator Tilt X", OA("ppx")], ["Compensator Tilt Y", OA("ppy")],
                       ["BRIGHT TILT (HT center)", OA("btilt")], ["COMA X", OA("cfx")], ["COMA Y", OA("cfy")], "-",
                       ["COND STIG", OA("c2stig")], ["OL STIG", OA("objstig")], ["IL STIG", OA("dstig")], "-",
                       ["IMAGE WOBB", OW("image")], ["HT WOBB", OW("ht")], ["Wobbler OFF", OW("off")], "-",
                       ["Aperture…", "open:ap"], ["Lens NTRL", "norm"]]],
      ["STEM", [["TEM", "tem"], ["STEM", "stem"], "-", ["STEM SCAN…", "open:scan"], ["DETECTOR…", "open:det"], ["EDS…", "open:eds"], "-",
                ["SEARCH", "scan:search"], ["PREVIEW", "scan:preview"], ["SPOT (park)", "scan:off"], ["PHOTO", "stemAcq"]]],
    ],
    // Hitachi-like: the system control window's Maintenance pull-down, and the camera window's File / Function
    hitachi: () => [
      ["File", [["Specimen…", "dialog:spec"], ["Save file setting… / Save", "acq"]]],
      ["Maintenance", [["BH (Beam horizontal)", OA("bs")], ["GT (Gun tilt)", OA("gun")], ["GS (Gun shift)", OA("gshift")], ["CA (Cond. align)", OA("calign")], "-",
                       ["MDL (Rot. center)", OA("btilt")], ["Tilt pivot X", OA("ppx")], ["Tilt pivot Y", OA("ppy")],
                       ["Coma free X", OA("cfx")], ["Coma free Y", OA("cfy")], ["Proj. align", OA("proj")], "-",
                       ["CS (Cond. stigma)", OA("c2stig")], ["OS (Obj. stigma)", OA("objstig")], ["IS (IL stigma)", OA("dstig")], "-",
                       ["Align Wobb: Image", OW("image")], ["Align Wobb: Focus", OW("focus")], ["Align Wobb: HV", OW("ht")], ["Align Wobb: Off", OW("off")], "-",
                       ["Movable aperture…", "open:ap"], ["Lens reset", "norm"]]],
      ["Function", [["Run", "live"], ["Save", "acq"], ["Screen / Main camera", "screen"], ["FFT", "fft"], "-",
                    ["STEM scan…", "open:scan"], ["Signal…", "open:det"], ["EDX…", "open:eds"], ["Capture (STEM)", "stemAcq"]]],
      ["View", views("hitachi", t => t)],
    ],
    // Zeiss-like: WinTEM's pull-down menus; panels are its tab sheets
    zeiss: () => [
      ["File", [["Specimen…", "dialog:spec"], ["Save Image", "acq"]]],
      ["View", views("zeiss", t => t)],
      ["Control", [["Holder", "holder"], ["Filament On", "beam"], ["Column Valves", "valve"], "-", ["Image", "img"], ["Diffraction", "diff"],
                   ["Lens Normalise", "norm"], ["Beam Stop", "bstop"], "-", ["TEM", "tem"], ["STEM", "stem"], "-", ["Goniometer…", "open:stage"]]],
      ["Alignment", [["Gun Alignment: Gun Shift", OA("gshift")], ["Gun Alignment: Gun Tilt", OA("gun")], "-",
                     ["Illumination: Shift", OA("bs")], ["Illumination: Condenser Centring", OA("calign")],
                     ["Illumination: Pivot Point X", OA("ppx")], ["Illumination: Pivot Point Y", OA("ppy")],
                     ["Rotation Centre", OA("btilt")], ["Coma-free X", OA("cfx")], ["Coma-free Y", OA("cfy")], ["Diffraction Shift", OA("proj")], "-",
                     ["AIS: Condenser Stigmator", OA("c2stig")], ["AIS: Objective Stigmator", OA("objstig")], ["AIS: Diffraction Stigmator", OA("dstig")], "-",
                     ["Wobble: Image", OW("image")], ["Wobble: Focus", OW("focus")], ["Wobble: HT", OW("ht")], ["Wobble: Off", OW("off")]]],
      ["Settings", [["Camera…", "open:camera"], ["Apertures…", "open:ap"], ["STEM…", "open:scan"], ["STEM Detectors…", "open:det"], ["EDX…", "open:eds"]]],
    ],
    // Thermo-like: no maker menus (worksets, the pop-up panel and flap-outs); only the common View menu
    tfs: () => [["View", views("tfs", t => t)]],
    // Nion Swift-like: File, Processing, View, an instrument menu, and Window listing the panels (Swift lists its panels there)
    nion: () => [
      ["File", [["Specimen Exchange…", "dialog:spec"], ["Acquire (snap to the Data Panel)", "acq"]]],
      ["Processing", [["Live FFT", "fft"]]],
      ["View", views("nion", t => t)],
      ["Instrument", [["Alignment…", "open:align"], "-", ["Beam shift", OA("bs")], ["Gun tilt", OA("gun")], ["Gun shift", OA("gshift")], ["C2 centring", OA("calign")],
                      ["Pivot point X", OA("ppx")], ["Pivot point Y", OA("ppy")], ["Rotation centre", OA("btilt")], ["C21 (coma) X", OA("cfx")], ["C21 (coma) Y", OA("cfy")],
                      ["Projector shift", OA("proj")], "-", ["C2 stigmator", OA("c2stig")], ["C12 (objective stigmator)", OA("objstig")], ["Diffraction stigmator", OA("dstig")], "-",
                      ["Wobbler: Image", OW("image")], ["Wobbler: Focus", OW("focus")], ["Wobbler: HT", OW("ht")], ["Wobbler: Off", OW("off")], "-",
                      ["Degauss lenses", "norm"], ["TEM", "tem"], ["STEM", "stem"]]],
      ["Window", ["align", "ap", "camera", "beam", "eds", "focus", "gun", "info", "mag", "mode", "illum", "det", "scan", "stage"].map(g => [TITLES.nion[g], "open:" + g]).sort((a, b) => a[0].localeCompare(b[0]))],
    ],
  };
  const LOOK_NAMES = {jeol: "JEOL-like", hitachi: "Hitachi-like", zeiss: "Zeiss-like", tfs: "Thermo-like", nion: "Nion Swift-like"};
  const GROUP_IDS = ["info", "gun", "beam", "mode", "mag", "focus", "illum", "align", "ap", "stage", "camera", "scan", "det", "eds"];

  { const st = document.createElement("style");
    const g = ["scan", "det", "eds"], sel = (cls, gs) => gs.flatMap(x => [`html.${cls} .ux[data-group="${x}"]`, `html.${cls} .ux-float[data-group="${x}"]`,
      `html.${cls} [data-menu^="open:${x}"]`, `html.${cls} select[data-popup] option[value="${x}"]`]);
    st.textContent = [...sel("tem-nostem", g), `html.tem-nostem [data-act="stem"]`, `html.tem-nostem [data-act="tem"]`, `html.tem-nostem [data-menu="stem"]`,
      `html.tem-nostem [data-menu="tem"]`, `html.tem-nostem [data-menu^="scan:"]`, `html.tem-nostem [data-menu="stemAcq"]`, `html.tem-nostem [data-ws="STEM"]`,
      ...sel("tem-noeds", ["eds"])].join(",\n") + " { display: none !important }";
    document.head.appendChild(st); }
  window.UI_SPEC = {
    key: "temTwinLayout", css: "uikit.css",
    layouts: [["twin", "TEM Twin"]].concat(Object.entries(LOOK_NAMES)).concat([["random", "Random"]]),
    looks: Object.keys(LOOK_NAMES),
    groups: [{id: "info", title: "Status", docked: true}, {id: "gun", title: "High tension / Gun"}, {id: "beam", title: "Beam"},
             {id: "mode", title: "Mode"}, {id: "mag", title: "Magnification"}, {id: "focus", title: "Focus"},
             {id: "illum", title: "Illumination"}, {id: "align", title: "Alignment"}, {id: "ap", title: "Apertures"},
             {id: "stage", title: "Stage"}, {id: "camera", title: "Camera"},
             {id: "scan", title: "STEM scan"}, {id: "det", title: "STEM detectors"}, {id: "eds", title: "EDS"}],
    panels: PANELS,
    // floating panels (?float=1): the ones open at the start (most needed first: as many as fit in one column, placed in the layout's order)
    floatOpen: ["camera", "mag", "focus", "mode", "beam"],
    plans: {jeol: {side: "left"}, hitachi: {side: "left", bar: true},
            zeiss: {side: "right", order: ["mag", "focus", "illum", "align", "ap", "mode", "beam", "gun", "camera", "stage", "scan", "det", "eds", "info"], bar: true},
            tfs: {side: "left", order: ["info", "gun", "beam", "illum", "mag", "focus", "align", "ap", "stage", "mode", "camera", "scan", "det", "eds"]},
            // Swift's workspace: Data Panel at the left, display panels in the middle, the control panels at the right
            nion: {side: "right", order: ["camera", "scan", "det", "eds", "info", "mode", "mag", "focus", "illum", "align", "stage", "ap", "gun", "beam"]}},
    // Thermo-like: the workset tabs choose which panels the column shows (as the worksets of the operator software)
    colHead: {tfs: () => `<div class="ux-worksets" role="tablist" aria-label="Worksets">${Object.keys(WORKSETS).map((w, i) => `<span role="tab" tabindex="0" data-ws="${w}" aria-selected="${i === 0}">${w}</span>`).join("")}</div>`},
    bars: {
      hitachi: () => `<div>${B("screen", "SCRN", "Screen")}${B("img", "ZM1", "Zoom")}${B("magDn", "LMag", "Magnification down")}${B("live", "RUN", "Live")}${B("fStd", "STD", "Standard focus")}${B("acq", "SAVE", "Acquire")}</div>`,
      zeiss: () => `<div><span>Mag = ${V("mag")}</span><span>HT = ${V("ht")}</span><span>Stage = ${V("stage")}</span><span>Vac = ${V("vac")}</span>${B("holder", "Holder", "Insert or remove the specimen holder")}${B("beam", "Beam", "Beam on")}${B("valve", "Valves", "Column valve")}</div>`,
    },
    extras: {
      zeiss: () => `<div role="toolbar" aria-label="Toolbar">${B("magDn", "Mag&minus;", "Magnification down")}${B("magUp", "Mag+", "Magnification up")}${B("fStd", "Foc", "Standard focus")}${B("live", "Live")}${B("acq", "Grab", "Acquire")}</div>`,
      tfs: () => `<div><span>Pop-up panel</span><select data-popup aria-label="Pop-up panel"><option value="">- None -</option>${["gun", "beam", "mag", "focus", "illum", "align", "ap", "stage", "camera", "scan", "det", "eds"].map(g => `<option value="${g}">${{gun: "FEG Control", beam: "Beam Settings", mag: "Magnification", focus: "Focus", illum: "Intensity", align: "Direct Alignments", ap: "Apertures", stage: "Stage", camera: "Camera", scan: "STEM Imaging", det: "STEM Detector", eds: "EDS"}[g]}</option>`).join("")}</select></div>`,
    },
    // Tools: only what the twin has and a microscope does not (every microscope control is on the panels above):
    // the specimen exchange (choose and build the specimen), the twin's settings (misalignment and the alignment
    // level, drift, guide cues, ray view, segmentation, Python workbench), the guided alignment procedure, the ray
    // diagram, the ground truth and the scripting reference.
    dialogsMenu: "Tools",
    dialogs: {
      spec: {title: "Specimen exchange", el: "#tab-spec", file: true},
      twin: {title: "Twin settings (misalignment, drift, guide cues)", el: ".top > .grp"},
      steps: {title: "Alignment procedure (guided)", el: ".app > aside.side"},
      rays: {title: "Ray diagram", el: "#tab-rays"},
      truth: {title: "Ground truth", el: "#tab-truth"},
      api: {title: "Scripting", el: "#tab-api"},
    },
    // Each maker's names for the panels (View menu, floating windows) and its own menus: where a control is
    // reached from and what it is called there. "open:<group>+<action>" opens the panel and selects in it.
    titles: TITLES,
    // what each action does, in plain words: the rows of the comparison table (layout-table.html)
    controlNames: Object.assign({
      ht: "High tension", htDn: "High tension down", htUp: "High tension up", fegDn: "FEG register: previous", fegUp: "FEG register: next", fegRecall: "FEG register: recall",
      holder: "Specimen holder in / out", "dialog:spec": "Specimen exchange", beam: "Beam on / off", valve: "Column valves",
      img: "Imaging mode", diff: "Diffraction mode", tem: "TEM", stem: "STEM", norm: "Normalize lenses", bstop: "Beam stop",
      magDn: "Magnification down", magUp: "Magnification up", clDn: "Camera length down", clUp: "Camera length up",
      fDn: "Focus down", fUp: "Focus up", fStd: "Standard (eucentric) focus", fine: "Fine steps", coarse: "Coarse steps",
      spotDn: "Spot size down", spotUp: "Spot size up", brDn: "Intensity: smaller beam", brUp: "Intensity: larger beam",
      "al:L": "Alignment knob X −", "al:R": "Alignment knob X +", "al:U": "Alignment knob Y +", "al:D": "Alignment knob Y −",
      "ap:L": "Aperture X −", "ap:R": "Aperture X +", "ap:U": "Aperture Y +", "ap:D": "Aperture Y −",
      apIn: "Aperture in / out (selected)", "apSzDn": "Aperture size down (selected)", "apSzUp": "Aperture size up (selected)",
      stL: "Stage X −", stR: "Stage X +", stU: "Stage Y +", stD: "Stage Y −", stHome: "Stage to centre", stageGo: "Stage go to X / Y",
      zDn: "Stage Z down", zUp: "Stage Z up", taDn: "Tilt α down", taUp: "Tilt α up", tbDn: "Tilt β down", tbUp: "Tilt β up", tilt0: "Tilt α = β = 0",
      live: "Camera live", acq: "Acquire image", fft: "Live FFT", screen: "Screen up / down", scrIn: "Screen down", scrOut: "Screen up",
      expDn: "Exposure time down", expUp: "Exposure time up", binDn: "Binning down", binUp: "Binning up", corr: "Image correction",
      "ws:Setup": "Workset Setup", "ws:Search": "Workset Search", "ws:Tune": "Workset Tune", "ws:Alignment": "Workset Alignment", "ws:Camera": "Workset Camera",
      "ws:STEM": "Workset STEM",
      stemMagDn: "STEM magnification down", stemMagUp: "STEM magnification up", stemClDn: "STEM camera length down", stemClUp: "STEM camera length up",
      stemRotDn: "Scan rotation −", stemRotUp: "Scan rotation +", "scan:search": "Scan: search", "scan:preview": "Scan: preview",
      "scan:off": "Scan stop (park the beam)", stemAcq: "STEM acquire (all shown detectors)", "view:scan": "Main view: scan image", "view:scr": "Main view: screen / camera",
      stemBlank: "STEM beam blank", stemIDn: "C2 probe focus down", stemIUp: "C2 probe focus up", stemAlign: "STEM auto align", stemAlignStop: "STEM auto align stop",
      gainDn: "Detector gain down", gainUp: "Detector gain up", offDn: "Detector offset down", offUp: "Detector offset up",
      stemAutoCB: "Detector auto contrast / brightness", stemAutoC: "Display auto contrast", dpcRotDn: "DPC rotation −", dpcRotUp: "DPC rotation +",
      edsIn: "EDS detector in / out", edsLiveDn: "EDS live time down", edsLiveUp: "EDS live time up", edsDispDn: "EDS dispersion down", edsDispUp: "EDS dispersion up",
      edsAcq: "EDS acquire spectrum", edsSave: "EDS save spectrum (.msa)", edsLog: "EDS log scale",
    }, Object.fromEntries(Object.entries(AL_NAME).map(([k, n]) => ["al:" + k, "Select for the X / Y knobs: " + n])),
       Object.fromEntries(["off", "image", "focus", "ht"].map(w => ["wob:" + w, "Wobbler " + w])),
       Object.fromEntries(["LM", "Mi", "SA", "Mh"].map(r => ["rng:" + r, "Magnification range " + r])),
       Object.fromEntries(SCANS.flatMap(k => [["spSzDn:" + k, `Scan ${k}: size down`], ["spSzUp:" + k, `Scan ${k}: size up`],
         ["spDwDn:" + k, `Scan ${k}: dwell ÷2`], ["spDwUp:" + k, `Scan ${k}: dwell ×2`]])),
       Object.fromEntries(DETS.map(d => ["det:in:" + d, `Detector ${d} in / out`])),
       Object.fromEntries(SHOWS.map(d => ["det:show:" + d, `Main image: ${d}`])),
       Object.fromEntries(DPCS.map(d => ["dpcSrc:" + d, `DPC segments: ${d}`])),
       Object.fromEntries(Object.entries({c2: "C2", obj: "Objective", sa: "SA"}).flatMap(([k, n]) => [["apSel:" + k, "Aperture select " + n],
         ["apIn:" + k, n + " aperture in / out"], ["apSzDn:" + k, n + " aperture size down"], ["apSzUp:" + k, n + " aperture size up"]]))),
    menus: MENUS,
    reveal: g => { const w = Object.keys(WORKSETS).find(k => WORKSETS[k].includes(g)); if (w && document.querySelector(".ux-worksets")) workset(w); },
    act: Object.assign({
      magDn: () => press("magDown"), magUp: () => press("magUp"),
      fDn: () => focusStep(-1), fUp: () => focusStep(1), fStd: () => press("stdFocus"),
      spotDn: () => stepSelect("spot", -1), spotUp: () => stepSelect("spot", +1),
      brDn: () => beamSize(-1), brUp: () => beamSize(+1),
      img: () => press("modeImg"), diff: () => press("modeDiff"), tem: () => press("stemOff"), stem: () => press("stemOn"),
      fine: () => press("fineBtn"), coarse: () => press("coarseBtn"), holder: () => press("specBtn"), beam: () => press("beamBtn"), valve: () => press("valveBtn"),
      acq: () => press($("camAcq") ? "camAcq" : "acqBtn"), live: () => press("camSearch"), screen: () => press(pressed("scrIn") ? "scrOut" : "scrIn"),   // the screen key: lift or lower
      stL: () => stageNudge(-1, 0), stR: () => stageNudge(1, 0), stU: () => stageNudge(0, 1), stD: () => stageNudge(0, -1),
      stHome: () => stageGoto(0, 0),
      stageGo: panel => stageGoto(num(panel, "x"), num(panel, "y")),
      zDn: () => zStep(-1), zUp: () => zStep(1), taDn: () => tilt("tiltA", -1), taUp: () => tilt("tiltA", 1),
      tbDn: () => tilt("tiltB", -1), tbUp: () => tilt("tiltB", 1), tilt0: () => press("tiltZero"),
      htDn: () => stepSelect("ht", -1), htUp: () => stepSelect("ht", 1),
      fegDn: () => stepSelect("fegSel", -1), fegUp: () => stepSelect("fegSel", 1), fegRecall: () => press("fegRecall"),
      norm: () => press("normBtn"), bstop: () => press("stopBtn"), fft: () => press("fftBtn"), scrIn: () => press("scrIn"), scrOut: () => press("scrOut"),
      clDn: () => stepSelect("temCl", -1), clUp: () => stepSelect("temCl", 1),
      expDn: () => expStep(0.5), expUp: () => expStep(2), binDn: () => stepSelect("cm_acquire_bin", -1), binUp: () => stepSelect("cm_acquire_bin", 1),
      corr: () => cycle("camCorr"),
      "ws:Setup": () => workset("Setup"), "ws:Search": () => workset("Search"), "ws:Tune": () => workset("Tune"), "ws:Alignment": () => workset("Alignment"), "ws:Camera": () => workset("Camera"),
      apIn: () => press("apInBtn"), "apSzDn": () => stepSelect("apSize", -1), "apSzUp": () => stepSelect("apSize", 1),
      "ws:STEM": () => workset("STEM"),
      stemMagDn: () => press("stemMagDown"), stemMagUp: () => press("stemMagUp"), stemClDn: () => press("stemClDown"), stemClUp: () => press("stemClUp"),
      stemRotDn: () => stepRange("stemRot", coarse() ? -10 : -1), stemRotUp: () => stepRange("stemRot", coarse() ? 10 : 1),
      "scan:search": () => press("stem_search"), "scan:preview": () => press("stem_preview"), "scan:off": () => press("stem_off"),
      stemAcq: () => press("stemAcq"), "view:scan": () => press("stemViewScan"), "view:scr": () => press("stemViewScr"), stemBlank: () => press("stemBlank"),
      stemIDn: () => { const t = T_(); if (t) t.nudge("stemI", -1, 0); }, stemIUp: () => { const t = T_(); if (t) t.nudge("stemI", 1, 0); },
      stemAlign: () => press("stemAlignBtn"), stemAlignStop: () => press("stemAlignStop"),
      gainDn: () => stepRange("detGain", coarse() ? -5 : -0.5), gainUp: () => stepRange("detGain", coarse() ? 5 : 0.5),
      offDn: () => stepRange("detOffset", coarse() ? -5 : -0.5), offUp: () => stepRange("detOffset", coarse() ? 5 : 0.5),
      stemAutoCB: () => press("stemAutoCB"), stemAutoC: () => press("stemAutoC"),
      dpcRotDn: () => stepRange("dpcRot", coarse() ? -10 : -1), dpcRotUp: () => stepRange("dpcRot", coarse() ? 10 : 1),
      edsIn: () => press("edsIn"), edsLiveDn: () => scaleNum("edsLive", 0.5, 0.1, 600), edsLiveUp: () => scaleNum("edsLive", 2, 0.1, 600),
      edsDispDn: () => stepSelect("edsDisp", -1), edsDispUp: () => stepSelect("edsDisp", 1),
      edsAcq: () => press("edsAcq"), edsSave: () => press("edsSave"), edsLog: () => press("edsLog"),
    },
    Object.fromEntries(SCANS.flatMap(k => [["spSzDn:" + k, () => stepSelect(`sp_${k}_size`, -1)], ["spSzUp:" + k, () => stepSelect(`sp_${k}_size`, 1)],
      ["spDwDn:" + k, () => scaleNum(`sp_${k}_dwell`, 0.5, 0.05, 1000)], ["spDwUp:" + k, () => scaleNum(`sp_${k}_dwell`, 2, 0.05, 1000)]])),
    Object.fromEntries(DETS.map(d => ["det:in:" + d, () => { const b = detBtn(d); if (b) b.click(); }])),
    Object.fromEntries(SHOWS.map(d => ["det:show:" + d, () => setSel("stemLiveSel", d)])),
    Object.fromEntries(DPCS.map(d => ["dpcSrc:" + d, () => setSel("dpcSrc", d)])),
    Object.fromEntries(["LM", "Mi", "SA", "Mh"].map(r => ["rng:" + r, () => press("rng" + r)])),
    Object.fromEntries(Object.keys(AL_NAME).map(k => ["al:" + k, () => alignSelect(k)])),
    Object.fromEntries(["off", "image", "focus", "ht"].map(w => ["wob:" + w, () => setSel("wob", w)])),
    Object.fromEntries(["c2", "obj", "sa"].flatMap(k => [["apSel:" + k, () => apSel(k)], ["apIn:" + k, () => { apSel(k); press("apInBtn"); }],
      ["apSzDn:" + k, () => { apSel(k); stepSelect("apSize", -1); }], ["apSzUp:" + k, () => { apSel(k); stepSelect("apSize", 1); }]])),
    Object.fromEntries(["al", "ap"].flatMap(p => [[p + ":L", () => XYF[p](-1, 0)], [p + ":R", () => XYF[p](1, 0)], [p + ":U", () => XYF[p](0, 1)], [p + ":D", () => XYF[p](0, -1)]]))),
    values: () => ({ht: text("ht"), vac: text("vacState"), mag: magText(), focus: text("focusVal"), spot: text("spot"),
                     spotS: "Spot " + text("spot"), bright: text("brightVal"), stage: text("stageVal"),
                     mode: pressed("modeDiff") ? "DIFF" : "MAG", feg: text("fegSel") || "—",
                     al: alignVal(), alName: AL_NAME[AL], apSize: apSize(apCur()), apv: text("apVal"),
                     ap_c2: apText("c2"), ap_obj: apText("obj"), ap_sa: apText("sa"),
                     z: text("zVal"), ta: text("tiltAVal"), tb: text("tiltBVal"), cl: text("temCl"),
                     exp: ($("cm_acquire_exp") || {}).value ? $("cm_acquire_exp").value + " s" : "", bin: text("cm_acquire_bin"),
                     corr: ($("camCorr") || {}).value === "unprocessed" ? "Unprocessed" : "Gain / dark", ...stemVals()}),
    states: () => ({fine: pressed("fineBtn"), coarse: pressed("coarseBtn"), holder: pressed("specBtn"), beam: pressed("beamBtn"), valve: valveOpen(), img: pressed("modeImg"), diff: pressed("modeDiff"),
                     norm: false, bstop: pressed("stopBtn"), fft: pressed("fftBtn"), screen: pressed("scrIn"), scrIn: pressed("scrIn"), scrOut: pressed("scrOut"),
                     apIn: apIn(apCur()), ...Object.fromEntries(Object.keys(AL_NAME).map(k => ["al:" + k, AL === k])),
                     ...Object.fromEntries(["off", "image", "focus", "ht"].map(w => ["wob:" + w, ($("wob") || {}).value === w])),
                     ...Object.fromEntries(["c2", "obj", "sa"].flatMap(k => [["apSel:" + k, apCur() === k], ["apIn:" + k, apIn(k)]])),
                     ...Object.fromEntries(["LM", "Mi", "SA", "Mh"].map(r => ["rng:" + r, pressed("rng" + r)])), ...stemStates()}),
    neutral: () => {                                       // no instrument or product names in the vendor-like layouts
      const h1 = document.querySelector(".top h1"); if (h1) h1.textContent = "TEM twin";
      if (!new URLSearchParams(location.search).get("title")) document.title = "TEM twin";
    },
    onRefresh: v => {
      if (!workset.done && document.querySelector(".ux-worksets")) { workset.done = true; workset("Setup"); }
      const h1 = document.querySelector(".top h1"); if (h1 && h1.textContent !== "TEM twin") h1.textContent = "TEM twin";
      const sub = document.querySelector(".top .sub"), st = (v.ht ? v.ht + " TEM" : "TEM");
      if (sub && sub.textContent !== st) sub.textContent = st;
      document.querySelectorAll(".ux-float .ttl .flap").forEach(f => f.hidden = true);
      document.querySelectorAll('.v-tfs [data-act="holder"]').forEach(b => { const t = pressed("specBtn") ? "Holder In" : "Holder Out"; if (b.textContent !== t) b.textContent = t; });
      document.querySelectorAll('.v-tfs [data-act="valve"]').forEach(b => { const t = valveOpen() ? "Col. Valves Open" : "Col. Valves Closed"; if (b.textContent !== t) b.textContent = t; });
      const m = /x\s*(-?[\d.]+)\s*(nm|µm|um)\s*y\s*(-?[\d.]+)\s*(nm|µm|um)/i.exec(v.stage || "");
      if (m) document.querySelectorAll("[data-dot]").forEach(d => {
        const xs = +m[1] * (/nm/.test(m[2]) ? 1e-3 : 1), ys = +m[3] * (/nm/.test(m[4]) ? 1e-3 : 1);
        d.style.left = (50 + Math.max(-48, Math.min(48, xs * 2.5))) + "%"; d.style.top = (50 - Math.max(-48, Math.min(48, ys * 2.5))) + "%";
      });
      // STEM: the panels (and the TEM / STEM keys) only when the instrument offers STEM, EDS only with EDS; detectors that
      // are not fitted are left out; the Ronchigram and the spectrum are copies of the page's own (its STEM tab is hidden)
      const root = document.documentElement;
      root.classList.toggle("tem-nostem", !stemOk()); root.classList.toggle("tem-noeds", !edsOk());
      document.querySelectorAll("[data-detrow]").forEach(e => { const h = !detFitted(e.dataset.detrow); if (e.hidden !== h) e.hidden = h; });
      document.querySelectorAll("canvas[data-mirror]").forEach(c => {
        const src = $(c.dataset.mirror); if (!src || !src.width || !c.offsetParent) return;
        c.getContext("2d").drawImage(src, 0, 0, c.width, c.height);
      });
      const diff = pressed("modeDiff") && (($("temCl") || {}).options || []).length > 1;   // as the page: only with camera lengths to choose
      document.querySelectorAll("[data-diff]").forEach(e => { if (e.hidden === diff) e.hidden = !diff; });
      document.querySelectorAll('.v-tfs [data-act^="apIn:"]').forEach(b => { const t = b.classList.contains("on") ? "In" : "Out"; if (b.textContent !== t) b.textContent = t; });
      if (document.title !== "TEM twin" && !new URLSearchParams(location.search).get("title")) document.title = "TEM twin";
    },
  };
  // the drag knob in the middle of an X / Y control (as the page's own pads)
  let drag = null;
  document.addEventListener("pointerdown", e => {
    const k = e.target.closest && e.target.closest("[data-knob]");
    if (!k || !XYF[k.dataset.knob]) return;
    drag = {f: XYF[k.dataset.knob], x: e.clientX, y: e.clientY}; k.setPointerCapture(e.pointerId); e.preventDefault();
  });
  document.addEventListener("pointermove", e => {
    if (!drag) return;
    const dx = e.clientX - drag.x, dy = e.clientY - drag.y; drag.x = e.clientX; drag.y = e.clientY;
    if (dx || dy) drag.f(dx * 0.35, -dy * 0.35);
  });
  ["pointerup", "pointercancel"].forEach(ev => document.addEventListener(ev, () => { drag = null; }));
  // Nion Swift-like: a click on a section title folds the section (as the inspector's disclosure triangles)
  document.addEventListener("click", e => {
    const t = e.target.closest && e.target.closest(".v-nion.ux > .ttl, .ux-float .v-nion.ux > .ttl");
    if (t && !e.target.closest("button")) t.parentElement.classList.toggle("ux-fold");
  });
  // the stage map: a click moves the stage there (the map spans ±20 µm)
  document.addEventListener("click", e => {
    const mp = e.target.closest && e.target.closest("[data-map]");
    if (!mp) return;
    const r = mp.getBoundingClientRect();
    stageGoto(((e.clientX - r.left) / r.width - 0.5) * 40, -((e.clientY - r.top) / r.height - 0.5) * 40);
  });
})();
