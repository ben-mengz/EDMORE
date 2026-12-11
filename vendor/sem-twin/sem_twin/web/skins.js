/* UI layouts of the SEM twin page (spec for uikit.js): the same microscope and the same controls, in different looks
   and places. Layouts: twin (the page's own), zeiss (Zeiss-like, after SmartSEM: menu bar, toolbar, the SEM Control
   panel's tabs, data zone), tescan (Tescan-like, after Essence: dark window, panel stack with expandable headers,
   vertical image toolbar), tfs (Thermo-like, after the xT microscope control: pages Beam Control / Navigation /
   Alignments / Detectors over modules, toolbar, data bar) jeol (JEOL-like, after SEM Center: operation windows, few menus), hitachi (Hitachi-like, after PC-SEM:
   operation window, Alignment window, data display) and random (their panels mixed). ?float=1 adds floating
   panels (level 2). See uikit.js.

   Every microscope control of the page is on a panel of every look (the control table of cookbook 10 lists them);
   Tools holds only what the twin has and a microscope does not. */
(function () {
  const $ = id => document.getElementById(id);
  const press = id => { const e = $(id); if (e && !e.disabled) e.click(); };
  const pressQ = sel => { const e = document.querySelector(sel); if (e && !e.disabled) e.click(); };
  const fire = (e, ev) => e.dispatchEvent(new Event(ev, {bubbles: true}));
  const text = id => { const e = $(id); if (!e) return ""; return e.tagName === "SELECT" ? (e.options[e.selectedIndex] || {}).text || "" : (e.textContent || "").trim(); };
  const pressed = id => { const e = $(id); return !!e && e.getAttribute("aria-pressed") === "true"; };
  const stepSelect = (id, d) => {
    const s = $(id); if (!s) return;
    const i = Math.max(0, Math.min(s.options.length - 1, s.selectedIndex + d));
    if (i !== s.selectedIndex) { s.selectedIndex = i; fire(s, "change"); }
  };
  const st = () => (typeof S !== "undefined" && S) ? S : null;     // the page's state (classic scripts share names)
  const kk = () => (typeof k === "function" ? k() : 1);           // the page's Fine / Coarse factor (1 or 5)
  const num = (panel, key) => { const e = panel && panel.querySelector(`[data-in="${key}"]`); return e && e.value !== "" ? parseFloat(e.value) : NaN; };
  const pageSet = (name, v) => { if (typeof set === "function") set(name, v); };
  const mag = f => { const s = st(); if (s && typeof setMag === "function") setMag(s.mag * f); };
  const wd = n => { const s = st(); if (s && typeof stepWd === "function" && typeof focusStep === "function") stepWd(n * focusStep() * kk()); };
  const pair = (name, key, i, d) => { const s = st(); if (s && typeof stepPair === "function") stepPair(name, s[key], i, d * kk()); };
  // X / Y controls: the same steps as the page's own pads
  const XYF = {
    ap: (dx, dy) => { if (dx) pair("AP_APERTURE_ALIGN_", "ap_align", 0, 0.3 * dx); if (dy) pair("AP_APERTURE_ALIGN_", "ap_align", 1, 0.3 * dy); },
    stal: (dx, dy) => { if (dx) pair("AP_STIG_ALIGN_", "stig_align", 0, 0.5 * dx); if (dy) pair("AP_STIG_ALIGN_", "stig_align", 1, 0.5 * dy); },
    stig: (dx, dy) => { if (dx) pair("AP_STIG_", "stig", 0, 0.2 * dx); if (dy) pair("AP_STIG_", "stig", 1, 0.2 * dy); },
    bs: (dx, dy) => { if (dx) pair("AP_BEAMSHIFT_", "beamshift", 0, 0.5 * dx); if (dy) pair("AP_BEAMSHIFT_", "beamshift", 1, 0.5 * dy); },
    st: (dx, dy) => { const s = st(); if (!s || typeof moveStage !== "function") return;
      const f = s.field_um * 1e-3 * (kk() > 1 ? 1 : 0.25), p = s.stage; p.x_mm += dx * f; p.y_mm += dy * f; moveStage(p.x_mm, p.y_mm, p.z_mm, p.t, p.r); },
  };
  const KV_STEPS = [0.5, 1, 2, 3, 5, 10, 15, 20, 30];
  const kvStep = d => {                                    // to the next preset below / above the target
    const s = st(); if (!s) return;
    const t = s.kv_target || s.kv, n = d > 0 ? KV_STEPS.find(v => v > t + 1e-6) : KV_STEPS.slice().reverse().find(v => v < t - 1e-6);
    if (n && $("kv")) { $("kv").value = n; press("kvSet"); }
  };
  const ipStep = f => { const s = st(); if (s) pageSet("AP_IPROBE", Math.max(1, s.iprobe_pA * f) * 1e-12); };
  const rangeStep = (id, d) => { const r = $(id); if (!r) return; r.value = String(Math.max(+r.min, Math.min(+r.max, +r.value + d * kk()))); fire(r, "input"); fire(r, "change"); };
  const srotStep = d => { const s = st(); if (s) pageSet("AP_SCANROTATION", ((s.scanrot[1] + d * kk()) % 360 + 360) % 360); };
  const detSet = name => { const s = $("det"); if (!s) return; const i = [...s.options].findIndex(o => o.text === name); if (i >= 0 && i !== s.selectedIndex) { s.selectedIndex = i; fire(s, "change"); } };
  // number fields of the panels: data-in names the page's own field; "set:<field>" copies it there and presses its Set
  const SET_BTN = {kv: "kvSet", mag: "magSet", ip: "ipSet"};
  const setField = (id, panel) => {
    const v = num(panel, id); if (!isFinite(v)) return;
    if (id === "wd") { const s = st(); if (s && v > 0) { s.wd_mm = v; pageSet("AP_WD", v * 1e-3); } return; }
    const e = $(id); if (!e) return;
    e.value = String(v);
    if (SET_BTN[id]) press(SET_BTN[id]); else { fire(e, "input"); fire(e, "change"); }
  };
  const stageGo = panel => {                               // the panel's X Y Z T R (an empty field keeps the position)
    ["sx", "sy", "sz", "st", "sr"].forEach(id => { const v = num(panel, id); if (isFinite(v) && $(id)) $(id).value = String(v); });
    press("go");
  };
  const fmt = (v, d) => (v >= 0 ? "+" : "") + v.toFixed(d);
  const xy = (a, d, u) => a ? `X ${fmt(a[0], d)}  Y ${fmt(a[1], d)}${u || ""}` : "";
  const len = um => um >= 1000 ? (um / 1000).toFixed(2) + " mm" : um >= 1 ? um.toFixed(2) + " µm" : (um * 1000).toFixed(1) + " nm";
  const pA = v => v >= 1000 ? (v / 1000).toFixed(2) + " nA" : v.toFixed(1) + " pA";

  // ------------------------------------------------------------------ building blocks of the panels
  const B = (act, label, aria) => `<button data-act="${act}" aria-label="${aria || label.replace(/<[^>]+>/g, "")}">${label}</button>`;
  const V = (key, cls) => `<span class="v ${cls || ""}" data-val="${key}"></span>`;
  const IN = (id, ph, aria, w) => `<input type="number" step="any" data-in="${id}" data-enter="set:${id}" placeholder="${ph}" aria-label="${aria || ph}"${w ? ` style="width:${w}px"` : ""}>`;
  const L = "&#9664;", R = "&#9654;", U = "&#9650;", D = "&#9660;";
  // an X / Y control: four arrows and a knob in the middle that is dragged (both with Fine / Coarse)
  const XY = (p, name) => `<div class="pad3 xy"><span></span>${B(p + ":U", U, name + " Y up")}<span></span>${B(p + ":L", L, name + " X left")}<button class="knob" data-knob="${p}" aria-label="${name}: drag to adjust X and Y" title="Drag">&#10021;</button>${B(p + ":R", R, name + " X right")}<span></span>${B(p + ":D", D, name + " Y down")}<span></span></div>`;
  const KV = (n, v) => `<div class="kv"><span>${n}</span>${V(v)}</div>`;
  const PR = (...b) => `<div class="pair">${b.join("")}</div>`;
  const ROW = (lab, ...x) => `<div class="row"><span class="lab">${lab}</span>${x.join("")}</div>`;
  const flap = g => `<button class="flap" data-act="float:${g}" aria-label="Flap-out">&#9658;</button>`;
  const TT = (g, t) => `<div class="ttl"><span>${t}</span>${flap(g)}</div>`;      // Thermo-like module title with its flap-out
  const STAGE_IN = `<div class="row"><span class="lab">X / Y / Z</span>${IN("sx", "X mm", "Stage X in mm", 62)}${IN("sy", "Y mm", "Stage Y in mm", 62)}${IN("sz", "Z mm", "Stage Z in mm", 54)}</div>`;
  const STAGE_TR = (go, stop) => `<div class="row"><span class="lab">T / R (°)</span>${IN("st", "T °", "Stage tilt in degrees", 50)}${IN("sr", "R °", "Stage rotation in degrees", 50)}${B("go", go, "Stage go to")}${B("stop", stop, "Stop the stage")}</div>`;
  const ZB = (fmtz) => PR(...[-1, -0.1, 0.1, 1].map(z => B("z:" + z, fmtz(z), "Stage Z " + (z > 0 ? "+" : "") + z + " mm")));
  const TILTS = (fmtt) => PR(...[0, 30, 45, 52, 70].map(t => B("tilt:" + t, fmtt(t), "Tilt to " + t + "°")));
  const STUBS = (n) => PR(...[1, 2, 3, 4, 5, 6, 7, 8].map(i => B("stub:" + i, n.replace("#", i), "Stage to stub " + i)));
  const JR = (lab, v) => `<div class="row"><span class="lab">${lab}</span>${V(v, "box")}</div>`;                       // JEOL-like
  const JC = (lab, dn, v, up, what) => `<div class="row"><span class="lab">${lab}</span><div class="ctl">${B(dn, L, what + " down")}${V(v, "box")}${B(up, R, what + " up")}</div></div>`;
  const HK = (lab, v) => `<div class="row"><span class="lab">${lab}</span>${V(v, "fld")}</div>`;                         // Hitachi-like
  const HC = (lab, v, up, dn, what) => `<div class="row"><span class="lab">${lab}</span>${V(v, "fld")}${B(up, U, what + " up")}${B(dn, D, what + " down")}</div>`;
  const WOB = (lab, n) => ROW(lab, PR(...["off", "focus", "stig_x", "stig_y"].map((w, i) => B("wob:" + w, n[i], "Wobbler " + w.replace("_", " ")))));

  const PANELS = {
    jeol: {      // SEM Center / InTouchScope: dark operation windows, blue keys, underlined labels, boxed read-outs
      info: () => `<div><div class="ttl">Observation</div>${JR("Acc. Volt.", "kv")}${JR("PC", "ip")}${JR("Mag", "mag")}${JR("WD", "wd")}${JR("Signal", "det")}${JR("Vacuum", "vac")}</div>`,
      vacuum: () => `<div><div class="ttl">Specimen Chamber</div>${JR("Vacuum", "vac")}${ROW("Chamber", PR(B("pump", "EVAC", "Pump"), B("vent", "VENT", "Vent")))}${JR("Mode", "vacmode")}${ROW("Vac Mode", PR(B("hv", "HV", "High vacuum"), B("vp", "LV", "Variable pressure (NanoVP)")))}</div>`,
      gun: () => `<div><div class="ttl">HT / Gun</div>${JR("HT", "eht")}${ROW("HT", PR(B("ehtOn", "HT ON", "EHT On"), B("ehtOff", "HT OFF", "EHT Off")))}${JR("Gun Valve", "gv")}${ROW("Gun Valve", PR(B("gvOpen", "OPEN", "Open gun valve"), B("gvClose", "CLOSE", "Close gun valve")))}${JC("Acc. Volt.", "kvDn", "ktarget", "kvUp", "EHT")}${ROW("Set", IN("kv", "kV", "EHT in kV"), B("set:kv", "SET", "Set EHT"))}</div>`,
      beam: () => `<div><div class="ttl">Probe Current</div>${JC("OL APT", "apDn", "ap", "apUp", "Aperture")}${JC("PC", "ipDn", "ip", "ipUp", "Probe current")}${ROW("Set", IN("ip", "pA", "Probe current in pA"), B("set:ip", "SET", "Set probe current"))}${ROW("Mode", PR(B("hc", "HIGH PC", "High current"), B("blank", "BEAM BLANK", "Beam blanking")))}${JR("Probe Dia.", "probe")}</div>`,
      align: () => `<div><div class="ttl">Alignment</div>${JR("OL APT ALIGN", "apal")}${XY("ap", "Aperture align")}${JR("STIG CENTER", "stal")}${XY("stal", "Stigmator center")}${JR("WOBB", "wobble")}${ROW("Wobbler", PR(B("wobF", "OL WOBB", "Focus wobble"), B("wobFast", "FAST", "Wobble fast")))}${WOB("WOBB", ["OFF", "FOCUS", "STIG X", "STIG Y"])}</div>`,
      focus: () => `<div><div class="ttl">FOCUS / STIG</div>${JR("WD", "wd")}${ROW("FOCUS", PR(B("fDnC", "&lt;&lt;", "Focus coarse down"), B("fDn", L, "Focus down"), B("fUp", R, "Focus up"), B("fUpC", "&gt;&gt;", "Focus coarse up")))}${ROW("WD", IN("wd", "mm", "Working distance in mm"), B("set:wd", "SET", "Set working distance"))}${ROW("Step", PR(B("fine", "FINE", "Fine steps"), B("coarse", "COARSE", "Coarse steps")))}${JR("STIG X/Y", "stig")}${XY("stig", "Stigmator")}</div>`,
      mag: () => `<div><div class="ttl">MAG</div>${JR("Mag", "mag")}${JR("Field", "field")}${ROW("MAG", PR(B("magDn", "&#189;", "Magnification down"), B("magDnF", L, "Magnification down a little"), B("magUpF", R, "Magnification up a little"), B("magUp", "&times;2", "Magnification up")))}${ROW("Set", IN("mag", "Mag", "Magnification"), B("set:mag", "SET", "Set magnification"))}${JR("SCAN ROT", "srot")}${ROW("SCAN ROT", PR(B("srotDn", L, "Scan rotation down"), B("srot", "ON/OFF", "Scan rotation on / off"), B("srotUp", R, "Scan rotation up")))}${ROW("Angle", IN("srot", "°", "Scan rotation angle"), B("set:srot", "SET", "Set scan rotation"))}</div>`,
      scan: () => `<div><div class="ttl">SCAN</div>${JC("Scan Speed", "speedDn", "rate", "speedUp", "Scan speed")}${JC("Pixels", "storeDn", "store", "storeUp", "Store resolution")}${JC("Live", "liveDn", "livePx", "liveUp", "Live view resolution")}${JR("FREEZE", "frozen")}${ROW("Scan", PR(B("freezeEnd", "FREEZE (END)", "Freeze at the end of the frame"), B("freezeNow", "FREEZE", "Freeze now"), B("unfreeze", "SCAN", "Unfreeze")))}${ROW("Photo", B("acq", "PHOTO", "Acquire"))}${JR("IMAGE SHIFT", "bs")}${XY("bs", "Image shift")}</div>`,
      det: () => `<div><div class="ttl">Signal</div>${JR("Detector", "det")}${ROW("Signal", PR(B("det:InLens", "UED", "InLens"), B("det:SE2", "LED", "SE2"), B("det:ESB", "UED-BSE", "ESB")))}${JC("Brightness", "briDn", "bri", "briUp", "Brightness")}${JC("Contrast", "conDn", "con", "conUp", "Contrast")}${ROW("Auto", B("abc", "ACB", "Auto brightness and contrast"))}</div>`,
      stage: () => `<div><div class="ttl">Stage Navigator</div>${JR("X / Y", "stage")}${STAGE_IN}${STAGE_TR("GO", "STOP")}${XY("st", "Stage")}${JR("Z", "z")}${ZB(z => (z > 0 ? "Z+" : "Z&minus;") + Math.abs(z))}${JR("Tilt", "t")}${TILTS(t => "T" + t)}${JR("Holder", "stub")}${STUBS("Holder #")}${JR("Click Move", "clickcal")}${ROW("Limit µm", IN("clickMax", "µm", "Click-to-move limit in µm"), B("set:clickMax", "SET", "Set the click-to-move limit"))}${PR(B("flipX", "FLIP X", "Flip X"), B("flipY", "FLIP Y", "Flip Y"), B("stageCal", "CALIB.", "Calibrate click to move"))}</div>`,
      auto: () => `<div><div class="ttl">Auto</div>${JR("Status", "auto")}${PR(B("auto:focus_only", "AFC", "Auto focus"), B("auto:focus", "AFC + ASC", "Auto focus and stigmation"))}${PR(B("auto:focus_coarse", "AFC (wide)", "Auto focus coarse search"), B("auto:focus_calibrate", "AFC CAL", "Auto focus calibrate"))}${PR(B("auto:aperture", "AUTO OL APT", "Align the aperture"), B("auto:abort", "STOP", "Abort"))}${JR("Result", "autores")}</div>`,
    },
    hitachi: {   // PC-SEM: light-blue operation window, field read-outs with ▲ ▼, grey buttons, green-on-navy data display
      info: () => `<div class="navy"><div class="big">&#9679; ${V("mag", "g")}</div><div class="g">${V("kv")}&nbsp;&nbsp;WD ${V("wd")}</div><div class="g">${V("det")}&nbsp;&nbsp;${V("vac")}</div></div>`,
      vacuum: () => `<div><div class="ttl">Vacuum</div>${HK("Status", "vac")}${PR(B("pump", "Evac", "Pump"), B("vent", "Air", "Vent"))}${HK("Mode", "vacmode")}${PR(B("hv", "High Vac.", "High vacuum"), B("vp", "Low Vac.", "Variable pressure (NanoVP)"))}</div>`,
      gun: () => `<div><div class="ttl">HV / Emission</div>${HK("HV", "eht")}${PR(B("ehtOn", "On", "EHT On"), B("ehtOff", "Off", "EHT Off"))}${HK("Gun valve", "gv")}${PR(B("gvOpen", "Open", "Open gun valve"), B("gvClose", "Close", "Close gun valve"))}${HC("Vacc", "ktarget", "kvUp", "kvDn", "EHT")}${ROW("Vacc (kV)", IN("kv", "kV", "EHT in kV"), B("set:kv", "Set", "Set EHT"))}</div>`,
      beam: () => `<div><div class="ttl">Probe Current / Aperture</div>${HC("Obj. aperture", "ap", "apUp", "apDn", "Aperture")}${HC("Probe current", "ip", "ipUp", "ipDn", "Probe current")}${ROW("Set (pA)", IN("ip", "pA", "Probe current in pA"), B("set:ip", "Set", "Set probe current"))}${PR(B("hc", "High", "High current"), B("blank", "Beam Blank", "Beam blanking"))}${HK("Probe size", "probe")}</div>`,
      align: () => `<div><div class="ttl">Alignment</div>${HK("Aperture Align", "apal")}${XY("ap", "Aperture align")}${HK("Stigma Align X/Y", "stal")}${XY("stal", "Stigma align")}${HK("Wobbler", "wobble")}${PR(B("wobF", "Aperture Align (Wobb)", "Focus wobble"), B("wobFast", "Fast", "Wobble fast"))}${WOB("Wobb", ["Off", "Focus", "Stig X", "Stig Y"])}</div>`,
      focus: () => `<div><div class="ttl">Focus / Stigma</div>${HC("Focus (WD)", "wd", "fUp", "fDn", "Focus")}${PR(B("fDnC", "Coarse &#9660;", "Focus coarse down"), B("fUpC", "Coarse &#9650;", "Focus coarse up"))}${ROW("WD (mm)", IN("wd", "mm", "Working distance in mm"), B("set:wd", "Set", "Set working distance"))}${PR(B("fine", "Fine", "Fine steps"), B("coarse", "Coarse", "Coarse steps"))}${HK("Stigma X/Y", "stig")}${XY("stig", "Stigma")}</div>`,
      mag: () => `<div><div class="ttl">Magnification</div>${HC("Mag", "mag", "magUp", "magDn", "Magnification")}${PR(B("magDnF", "&#9660; fine", "Magnification down a little"), B("magUpF", "&#9650; fine", "Magnification up a little"))}${ROW("Mag", IN("mag", "Mag", "Magnification"), B("set:mag", "Set", "Set magnification"))}${HK("Field", "field")}${HC("Raster Rotation", "srot", "srotUp", "srotDn", "Scan rotation")}${PR(B("srot", "Raster Rotation", "Scan rotation on / off"))}${ROW("Angle (°)", IN("srot", "°", "Scan rotation angle"), B("set:srot", "Set", "Set scan rotation"))}</div>`,
      scan: () => `<div><div class="ttl">Scan</div>${HC("Scan speed", "rate", "speedUp", "speedDn", "Scan speed")}${HC("Capture size", "store", "storeUp", "storeDn", "Store resolution")}${HC("Live view", "livePx", "liveUp", "liveDn", "Live view resolution")}${HK("Scan", "frozen")}${PR(B("freezeEnd", "Freeze (frame end)", "Freeze at the end of the frame"), B("freezeNow", "Freeze", "Freeze now"), B("unfreeze", "Run", "Unfreeze"))}${PR(B("acq", "Capture", "Acquire"))}${HK("Image shift", "bs")}${XY("bs", "Image shift")}</div>`,
      det: () => `<div><div class="ttl">Signal / Brightness</div>${HK("Signal", "det")}${PR(B("det:InLens", "SE(U)", "InLens"), B("det:SE2", "SE(L)", "SE2"), B("det:ESB", "BSE", "ESB"))}${HC("Brightness", "bri", "briUp", "briDn", "Brightness")}${HC("Contrast", "con", "conUp", "conDn", "Contrast")}${PR(B("abc", "ABCC", "Auto brightness and contrast"))}</div>`,
      stage: () => `<div><div class="ttl">Stage</div>${HK("Position", "stage")}${STAGE_IN}${STAGE_TR("Go", "Stop")}${XY("st", "Stage")}${HK("Z", "z")}${ZB(z => (z > 0 ? "&#9650;" : "&#9660;") + Math.abs(z))}${HK("Tilt", "t")}${TILTS(t => t + "°")}${HK("Holder", "stub")}${STUBS("Stub #")}${HK("Click move", "clickcal")}${ROW("Limit µm", IN("clickMax", "µm", "Click-to-move limit in µm"), B("set:clickMax", "Set", "Set the click-to-move limit"))}${PR(B("flipX", "Flip X"), B("flipY", "Flip Y"), B("stageCal", "Calibrate", "Calibrate click to move"))}</div>`,
      auto: () => `<div><div class="ttl">Auto</div>${HK("Status", "auto")}${PR(B("auto:focus_only", "Auto Focus"), B("auto:focus", "Auto Stigma / Focus", "Auto focus and stigmation"))}${PR(B("auto:focus_coarse", "Focus search", "Auto focus coarse search"), B("auto:focus_calibrate", "Calibrate", "Auto focus calibrate"))}${PR(B("auto:aperture", "Auto Aperture Align", "Align the aperture"), B("auto:abort", "Stop", "Abort"))}${HK("Result", "autores")}</div>`,
    },
    zeiss: {     // SmartSEM: the SEM Control panel's tab sheets, labels "Name =" with the value, plain grey buttons
      info: () => `<div><div class="ttl">SEM Status</div>${KV("EHT =", "kv")}${KV("I Probe =", "ip")}${KV("Mag =", "mag")}${KV("WD =", "wd")}${KV("Signal A =", "det")}${KV("Vac Status =", "vac")}</div>`,
      vacuum: () => `<div><div class="ttl">Vacuum</div>${KV("Vac Status =", "vac")}${PR(B("pump", "Pump"), B("vent", "Vent"))}${KV("Vacuum Mode =", "vacmode")}${PR(B("hv", "High Vac", "High vacuum"), B("vp", "VP Mode", "Variable pressure (NanoVP)"))}</div>`,
      gun: () => `<div><div class="ttl">Gun</div>${KV("EHT =", "eht")}${PR(B("ehtOn", "EHT On"), B("ehtOff", "EHT Off"))}${KV("Col. Chamber Valve =", "gv")}${PR(B("gvOpen", "Open", "Open gun valve"), B("gvClose", "Close", "Close gun valve"))}${KV("EHT Target =", "ktarget")}${PR(B("kvDn", "&minus; EHT", "EHT down"), B("kvUp", "+ EHT", "EHT up"))}<div class="row"><span>EHT (kV)</span>${IN("kv", "kV", "EHT in kV")}${B("set:kv", "Set", "Set EHT")}</div></div>`,
      beam: () => `<div><div class="ttl">Beam</div>${KV("Aperture Size =", "ap")}${PR(B("apDn", "&lt; Aperture", "Aperture smaller"), B("apUp", "Aperture &gt;", "Aperture larger"))}${KV("I Probe =", "ip")}${PR(B("ipDn", "&minus; I Probe", "Probe current down"), B("ipUp", "+ I Probe", "Probe current up"), B("hc", "High Current"))}<div class="row"><span>I Probe (pA)</span>${IN("ip", "pA", "Probe current in pA")}${B("set:ip", "Set", "Set probe current")}</div>${KV("Beam Blanking =", "blank")}${PR(B("blank", "Beam Blanking"))}${KV("Probe Size =", "probe")}</div>`,
      align: () => `<div><div class="ttl">Apertures</div>${KV("Aperture Size =", "ap")}${KV("Aperture Align =", "apal")}${XY("ap", "Aperture align")}${KV("Stigm. Align =", "stal")}${XY("stal", "Stigmator align")}${KV("Wobble =", "wobble")}${PR(B("wobF", "Focus Wobble"), B("wobFast", "Fast", "Wobble fast"))}${WOB("Wobble", ["Off", "Focus", "Stig X", "Stig Y"])}</div>`,
      focus: () => `<div><div class="ttl">Focus / Stigmation</div>${KV("WD =", "wd")}${PR(B("fDnC", "&lt;&lt;", "Focus coarse down"), B("fDn", "&lt;", "Focus down"), B("fUp", "&gt;", "Focus up"), B("fUpC", "&gt;&gt;", "Focus coarse up"))}<div class="row"><span>WD (mm)</span>${IN("wd", "WD mm", "Working distance in mm")}${B("set:wd", "Set", "Set working distance")}</div>${PR(B("fine", "Fine", "Fine steps"), B("coarse", "Coarse", "Coarse steps"))}${KV("Stigmation =", "stig")}${XY("stig", "Stigmator")}</div>`,
      mag: () => `<div><div class="ttl">Scanning: Mag</div>${KV("Mag =", "mag")}${KV("Image Width =", "field")}${PR(B("magDn", "Mag /2", "Magnification down"), B("magDnF", "/1.25", "Magnification down a little"), B("magUpF", "x1.25", "Magnification up a little"), B("magUp", "Mag x2", "Magnification up"))}<div class="row"><span>Mag</span>${IN("mag", "Mag", "Magnification")}${B("set:mag", "Set", "Set magnification")}</div>${KV("Scan Rot =", "srot")}${PR(B("srot", "Scan Rot", "Scan rotation on / off"), B("srotDn", "&minus; Rot", "Scan rotation down"), B("srotUp", "+ Rot", "Scan rotation up"))}<div class="row"><span>Angle (°)</span>${IN("srot", "°", "Scan rotation angle")}${B("set:srot", "Set", "Set scan rotation")}</div></div>`,
      scan: () => `<div><div class="ttl">Scanning</div>${KV("Scan Speed =", "rate")}${PR(B("speedDn", "Faster", "Scan faster"), B("speedUp", "Slower", "Scan slower"))}${KV("Store Res. =", "store")}${PR(B("storeDn", "&lt; Store", "Store resolution down"), B("storeUp", "Store &gt;", "Store resolution up"))}${KV("Live View Res. =", "livePx")}${PR(B("liveDn", "&lt; Live", "Live view resolution down"), B("liveUp", "Live &gt;", "Live view resolution up"))}${KV("Freeze =", "frozen")}${PR(B("freezeEnd", "Freeze (End Frame)", "Freeze at the end of the frame"), B("freezeNow", "Freeze", "Freeze now"), B("unfreeze", "Unfreeze"))}${PR(B("acq", "Grab", "Acquire"))}${KV("Beam Shift =", "bs")}${XY("bs", "Beam shift")}</div>`,
      det: () => `<div><div class="ttl">Detectors</div>${KV("Signal A =", "det")}${PR(B("det:InLens", "InLens"), B("det:SE2", "SE2"), B("det:ESB", "ESB"))}${KV("Brightness =", "bri")}${PR(B("briDn", "&minus; Bright.", "Brightness down"), B("briUp", "+ Bright.", "Brightness up"))}${KV("Contrast =", "con")}${PR(B("conDn", "&minus; Contr.", "Contrast down"), B("conUp", "+ Contr.", "Contrast up"))}${PR(B("abc", "ABC", "Auto brightness and contrast"))}</div>`,
      stage: () => `<div><div class="ttl">Stage</div>${KV("Stage at =", "stage")}${STAGE_IN}${STAGE_TR("Go", "Stop")}${XY("st", "Stage")}${KV("Z =", "z")}${ZB(z => (z > 0 ? "+" : "&minus;") + Math.abs(z))}${KV("Tilt =", "t")}${TILTS(t => t + "°")}${KV("Holder =", "stub")}${STUBS("Stub #")}${KV("Centre Point =", "clickcal")}<div class="row"><span>Max (µm)</span>${IN("clickMax", "µm", "Click-to-move limit in µm")}${B("set:clickMax", "Set", "Set the click-to-move limit")}</div>${PR(B("flipX", "Flip X"), B("flipY", "Flip Y"), B("stageCal", "Calibrate", "Calibrate click to move"))}</div>`,
      auto: () => `<div><div class="ttl">Auto Functions</div>${KV("Status =", "auto")}${PR(B("auto:focus", "Auto Focus / Stig", "Auto focus and stigmation"), B("auto:focus_only", "Auto Focus"))}${PR(B("auto:focus_coarse", "Coarse Search", "Auto focus coarse search"), B("auto:focus_calibrate", "Calibrate", "Auto focus calibrate"))}${PR(B("auto:aperture", "Auto Aperture Align", "Align the aperture"), B("auto:abort", "Abort"))}${KV("Result =", "autores")}</div>`,
    },
    tescan: {    // Essence: panels with expandable headers in a dark side bar, "Name  value" read-outs, blue state buttons
      info: () => `<div><div class="ttl">Info Panel</div>${KV("HV", "kv")}${KV("BI / Current", "ip")}${KV("WD", "wd")}${KV("View field", "field")}${KV("Detector", "det")}${KV("Vacuum", "vac")}</div>`,
      vacuum: () => `<div><div class="ttl">Vacuum</div>${KV("Column", "vac")}<div class="bar2"><i data-bar="vac"></i></div>${PR(B("vent", "VENT", "Vent"), B("pump", "PUMP", "Pump"))}${KV("Mode", "vacmode")}${PR(B("hv", "High Vacuum", "High vacuum"), B("vp", "Low Vacuum", "Variable pressure (NanoVP)"))}</div>`,
      gun: () => `<div><div class="ttl">Electron Beam</div>${KV("HV", "eht")}${PR(B("ehtOn", "HV", "EHT On"), B("ehtOff", "HV Off", "EHT Off"))}${KV("Gun valve", "gv")}${PR(B("gvOpen", "Gun Valve Open", "Open gun valve"), B("gvClose", "Close", "Close gun valve"))}${ROW("HV (kV)", V("ktarget"), B("kvDn", "&minus;", "EHT down"), B("kvUp", "+", "EHT up"))}${ROW("Set HV", IN("kv", "kV", "EHT in kV"), B("set:kv", "OK", "Set EHT"))}</div>`,
      beam: () => `<div><div class="ttl">Beam Intensity</div>${ROW("Aperture", V("ap"), B("apDn", "&minus;", "Aperture smaller"), B("apUp", "+", "Aperture larger"))}${ROW("BI (current)", V("ip"), B("ipDn", "&minus;", "Probe current down"), B("ipUp", "+", "Probe current up"))}${ROW("Set current", IN("ip", "pA", "Probe current in pA"), B("set:ip", "OK", "Set probe current"))}${PR(B("hc", "High Current"), B("blank", "Blank", "Beam blanking"))}${KV("Spot size", "probe")}</div>`,
      align: () => `<div><div class="ttl">Alignments</div>${KV("Column Centering", "apal")}${XY("ap", "Column centering")}${KV("Stigmator Centering", "stal")}${XY("stal", "Stigmator centering")}${KV("Wobbler", "wobble")}${PR(B("wobF", "Wobbler", "Focus wobble"), B("wobFast", "Fast", "Wobble fast"))}${WOB("Wobble", ["Off", "WD", "Stig X", "Stig Y"])}</div>`,
      focus: () => `<div><div class="ttl">WD &amp; Focus</div>${KV("WD", "wd")}${PR(B("fDn", "WD &minus;", "Focus down"), B("fUp", "WD +", "Focus up"))}${PR(B("fDnC", "WD &minus;&minus;", "Focus coarse down"), B("fUpC", "WD ++", "Focus coarse up"))}${ROW("WD &amp; Z", IN("wd", "WD mm", "Working distance in mm"), B("set:wd", "OK", "Set working distance"))}${PR(B("fine", "Fine", "Fine steps"), B("coarse", "Coarse", "Coarse steps"))}${KV("Stigmator", "stig")}${XY("stig", "Stigmator")}</div>`,
      mag: () => `<div><div class="ttl">View Field</div>${KV("View field", "field")}${KV("Mag", "mag")}${PR(B("magDn", "&minus;&minus;", "Magnification down"), B("magDnF", "&minus;", "Magnification down a little"), B("magUpF", "+", "Magnification up a little"), B("magUp", "++", "Magnification up"))}${ROW("Set mag", IN("mag", "Mag", "Magnification"), B("set:mag", "OK", "Set magnification"))}${KV("Scan rotation", "srot")}${PR(B("srot", "Rotation", "Scan rotation on / off"), B("srotDn", "&#8634;", "Scan rotation down"), B("srotUp", "&#8635;", "Scan rotation up"))}${ROW("Angle", IN("srot", "°", "Scan rotation angle"), B("set:srot", "OK", "Set scan rotation"))}</div>`,
      scan: () => `<div><div class="ttl">Scanning</div>${ROW("Speed", V("rate"), B("speedDn", "&minus;", "Scan faster"), B("speedUp", "+", "Scan slower"))}${ROW("Image size", V("store"), B("storeDn", "&minus;", "Store resolution down"), B("storeUp", "+", "Store resolution up"))}${ROW("Live view", V("livePx"), B("liveDn", "&minus;", "Live view resolution down"), B("liveUp", "+", "Live view resolution up"))}${KV("Freeze", "frozen")}${PR(B("freezeEnd", "Freeze on end", "Freeze at the end of the frame"), B("freezeNow", "Freeze", "Freeze now"), B("unfreeze", "Live", "Unfreeze"))}${PR(B("acq", "Acquire"))}${KV("Image Shift", "bs")}${XY("bs", "Image shift")}</div>`,
      det: () => `<div><div class="ttl">SEM Detectors &amp; Mixer</div>${KV("Channel A", "det")}${PR(B("det:InLens", "In-Beam SE", "InLens"), B("det:SE2", "SE", "SE2"), B("det:ESB", "In-Beam BSE", "ESB"))}${ROW("Brightness", V("bri"), B("briDn", "&minus;", "Brightness down"), B("briUp", "+", "Brightness up"))}${ROW("Contrast", V("con"), B("conDn", "&minus;", "Contrast down"), B("conUp", "+", "Contrast up"))}${PR(B("abc", "Auto Signal", "Auto brightness and contrast"))}</div>`,
      stage: () => `<div><div class="ttl">Stage Control</div>${KV("Position", "stage")}${STAGE_IN}${STAGE_TR("Move", "Stop")}${XY("st", "Stage")}${KV("Z", "z")}${ZB(z => "Z " + (z > 0 ? "+" : "&minus;") + Math.abs(z))}${KV("Tilt", "t")}${TILTS(t => t + "°")}${KV("Holder", "stub")}${STUBS("Pos. #")}${KV("Click to move", "clickcal")}${ROW("Limit µm", IN("clickMax", "µm", "Click-to-move limit in µm"), B("set:clickMax", "OK", "Set the click-to-move limit"))}${PR(B("flipX", "Flip X"), B("flipY", "Flip Y"), B("stageCal", "Calibrate", "Calibrate click to move"))}</div>`,
      auto: () => `<div><div class="ttl">Auto Functions</div>${KV("State", "auto")}${PR(B("auto:focus_only", "Auto WD", "Auto focus"), B("auto:focus", "Auto Stigmator", "Auto focus and stigmation"))}${PR(B("auto:focus_coarse", "WD Search", "Auto focus coarse search"), B("auto:focus_calibrate", "Calibrate", "Auto focus calibrate"))}${PR(B("auto:aperture", "Auto Centering", "Align the aperture"), B("auto:abort", "Stop", "Abort"))}${KV("Result", "autores")}</div>`,
    },
    tfs: {       // xT microscope control: modules with title bars and flap-outs, "<" value ">" controls, yellow active buttons
      info: () => `<div>${TT("info", "Status")}${KV("HV", "kv")}${KV("Curr", "ip")}${KV("Mag", "mag")}${KV("HFW", "field")}${KV("WD", "wd")}${KV("Det", "det")}${KV("Vacuum", "vac")}</div>`,
      vacuum: () => `<div>${TT("vacuum", "Vacuum")}${KV("Status", "vac")}${PR(B("pump", "Pump"), B("vent", "Vent"))}${KV("Mode", "vacmode")}${PR(B("hv", "High Vacuum", "High vacuum"), B("vp", "Low Vacuum", "Variable pressure (NanoVP)"))}</div>`,
      gun: () => `<div>${TT("gun", "Column")}${KV("Beam", "eht")}${PR(B("ehtOn", "Beam On", "EHT On"), B("ehtOff", "Beam Off", "EHT Off"))}${KV("Column valve", "gv")}${PR(B("gvOpen", "Valve Open", "Open gun valve"), B("gvClose", "Valve Close", "Close gun valve"))}<div class="kv"><span>HV</span></div><div class="ctl">${B("kvDn", "&lt;", "EHT down")}${V("ktarget")}${B("kvUp", "&gt;", "EHT up")}</div>${ROW("HV (kV)", IN("kv", "kV", "EHT in kV"), B("set:kv", "Set", "Set EHT"))}</div>`,
      beam: () => `<div>${TT("beam", "Beam Current")}<div class="kv"><span>Aperture</span></div><div class="ctl">${B("apDn", "&lt;", "Aperture smaller")}${V("ap")}${B("apUp", "&gt;", "Aperture larger")}</div><div class="kv"><span>Beam Current</span></div><div class="ctl">${B("ipDn", "&lt;", "Probe current down")}${V("ip")}${B("ipUp", "&gt;", "Probe current up")}</div>${ROW("Curr (pA)", IN("ip", "pA", "Probe current in pA"), B("set:ip", "Set", "Set probe current"))}${PR(B("hc", "High Current mode", "High current"), B("blank", "Beam Blank", "Beam blanking"))}${KV("Spot size", "probe")}</div>`,
      align: () => `<div>${TT("align", "Lens Alignment")}${KV("Lens Alignment", "apal")}${XY("ap", "Lens alignment")}${KV("Stigmator Alignment", "stal")}${XY("stal", "Stigmator alignment")}${KV("Modulator", "wobble")}${PR(B("wobF", "Modulator", "Focus wobble"), B("wobFast", "Fast", "Wobble fast"))}${WOB("Modulate", ["None", "Focus", "Stig X", "Stig Y"])}</div>`,
      focus: () => `<div>${TT("focus", "Focus / Stigmator")}<div class="kv"><span>WD</span></div><div class="ctl">${B("fDn", "&lt;", "Focus down")}${V("wd")}${B("fUp", "&gt;", "Focus up")}</div>${PR(B("fDnC", "&lt;&lt;", "Focus coarse down"), B("fUpC", "&gt;&gt;", "Focus coarse up"))}${ROW("WD (mm)", IN("wd", "mm", "Working distance in mm"), B("set:wd", "Set", "Set working distance"))}${PR(B("fine", "Fine", "Fine steps"), B("coarse", "Coarse", "Coarse steps"))}${KV("Stigmator", "stig")}${XY("stig", "Stigmator")}</div>`,
      mag: () => `<div>${TT("mag", "Magnification")}<div class="ctl">${B("magDn", "&lt;", "Magnification down")}${V("mag")}${B("magUp", "&gt;", "Magnification up")}</div>${KV("HFW", "field")}${PR(B("magDnF", "&minus;", "Magnification down a little"), B("magUpF", "+", "Magnification up a little"))}${ROW("Mag", IN("mag", "Mag", "Magnification"), B("set:mag", "Set", "Set magnification"))}${KV("Scan Rotation", "srot")}<div class="ctl">${B("srotDn", "&lt;", "Scan rotation down")}${B("srot", "Rotation", "Scan rotation on / off")}${B("srotUp", "&gt;", "Scan rotation up")}</div>${ROW("Angle (°)", IN("srot", "°", "Scan rotation angle"), B("set:srot", "Set", "Set scan rotation"))}</div>`,
      scan: () => `<div>${TT("scan", "Scan")}<div class="kv"><span>Dwell / speed</span></div><div class="ctl">${B("speedDn", "&lt;", "Scan faster")}${V("rate")}${B("speedUp", "&gt;", "Scan slower")}</div><div class="kv"><span>Resolution</span></div><div class="ctl">${B("storeDn", "&lt;", "Store resolution down")}${V("store")}${B("storeUp", "&gt;", "Store resolution up")}</div><div class="kv"><span>Live view</span></div><div class="ctl">${B("liveDn", "&lt;", "Live view resolution down")}${V("livePx")}${B("liveUp", "&gt;", "Live view resolution up")}</div>${KV("Scan", "frozen")}${PR(B("freezeEnd", "Pause End of Frame", "Freeze at the end of the frame"), B("freezeNow", "Pause", "Freeze now"), B("unfreeze", "Resume", "Unfreeze"))}${PR(B("acq", "Photo", "Acquire"))}${KV("Beam Shift", "bs")}${XY("bs", "Beam shift")}</div>`,
      det: () => `<div>${TT("det", "Detectors")}${KV("Detector", "det")}${PR(B("det:InLens", "TLD", "InLens"), B("det:SE2", "ETD", "SE2"), B("det:ESB", "CBS", "ESB"))}<div class="kv"><span>Contrast</span></div><div class="ctl">${B("conDn", "&lt;", "Contrast down")}${V("con")}${B("conUp", "&gt;", "Contrast up")}</div><div class="kv"><span>Brightness</span></div><div class="ctl">${B("briDn", "&lt;", "Brightness down")}${V("bri")}${B("briUp", "&gt;", "Brightness up")}</div>${PR(B("abc", "Auto Contrast Brightness", "Auto brightness and contrast"))}</div>`,
      stage: () => `<div>${TT("stage", "Stage")}${KV("Coordinates", "stage")}${STAGE_IN}${STAGE_TR("Go To", "Stop")}${XY("st", "Stage")}${KV("Z", "z")}${ZB(z => "Z " + (z > 0 ? "+" : "&minus;") + Math.abs(z))}${KV("Tilt", "t")}${TILTS(t => t + "°")}${KV("Holder", "stub")}${STUBS("Stub #")}${KV("Double-click move", "clickcal")}${ROW("Max (µm)", IN("clickMax", "µm", "Click-to-move limit in µm"), B("set:clickMax", "Set", "Set the click-to-move limit"))}${PR(B("flipX", "Flip X"), B("flipY", "Flip Y"), B("stageCal", "Calibrate", "Calibrate click to move"))}</div>`,
      auto: () => `<div>${TT("auto", "Auto Functions")}${KV("Status", "auto")}${PR(B("auto:focus_only", "Auto Focus"), B("auto:focus", "Auto Stigmator", "Auto focus and stigmation"))}${PR(B("auto:focus_coarse", "Coarse Focus", "Auto focus coarse search"), B("auto:focus_calibrate", "Calibrate", "Auto focus calibrate"))}${PR(B("auto:aperture", "Auto Lens Alignment", "Align the aperture"), B("auto:abort", "Stop", "Abort"))}${KV("Result", "autores")}</div>`,
    },
  };
  const LOOK_NAMES = {jeol: "JEOL-like", hitachi: "Hitachi-like", zeiss: "Zeiss-like", tescan: "Tescan-like", tfs: "Thermo-like"};
  const GROUPS = [{id: "info", title: "Status", docked: true}, {id: "vacuum", title: "Vacuum"}, {id: "gun", title: "Gun / EHT"},
                  {id: "beam", title: "Aperture / probe current"}, {id: "align", title: "Aperture and stigmator alignment"},
                  {id: "focus", title: "Focus / stigmator"}, {id: "mag", title: "Magnification / scan rotation"},
                  {id: "scan", title: "Scanning / beam shift"}, {id: "det", title: "Detectors"}, {id: "stage", title: "Stage"},
                  {id: "auto", title: "Auto functions"}];
  const GROUP_IDS = GROUPS.map(g => g.id);
  // each maker's names for the panels (View menu, floating windows)
  const TITLES = {
    jeol: {info: "Observation", vacuum: "Specimen Chamber", gun: "HT / Gun", beam: "Probe Current", align: "Alignment", focus: "FOCUS / STIG",
           mag: "MAG", scan: "SCAN", det: "Signal", stage: "Stage Navigator", auto: "Auto"},
    hitachi: {info: "Data display", vacuum: "Vacuum", gun: "HV / Emission", beam: "Probe Current / Aperture", align: "Alignment", focus: "Focus / Stigma",
              mag: "Magnification", scan: "Scan", det: "Signal / Brightness", stage: "Stage", auto: "Auto"},
    zeiss: {info: "SEM Status", vacuum: "Vacuum", gun: "Gun", beam: "Beam", align: "Apertures", focus: "Focus / Stigmation",
            mag: "Scanning: Mag", scan: "Scanning", det: "Detectors", stage: "Stage", auto: "Auto Functions"},
    tescan: {info: "Info Panel", vacuum: "Vacuum", gun: "Electron Beam", beam: "Beam Intensity", align: "Alignments", focus: "WD & Focus",
             mag: "View Field", scan: "Scanning", det: "SEM Detectors & Mixer", stage: "Stage Control", auto: "Auto Functions"},
    tfs: {info: "Status", vacuum: "Vacuum", gun: "Column", beam: "Beam Current", align: "Lens Alignment", focus: "Focus / Stigmator",
          mag: "Magnification", scan: "Scan", det: "Detectors", stage: "Stage", auto: "Auto Functions"},
  };
  const views = look => GROUP_IDS.map(g => [TITLES[look][g], "open:" + g]);
  // Thermo-like: the xT pages (tabs over the modules; the View menu opens any module)
  const PAGES = {"Beam Control": ["info", "vacuum", "gun", "beam", "mag", "focus", "det", "scan"], Navigation: ["stage", "mag", "info"],
                 Alignments: ["align", "focus", "auto", "scan"], Detectors: ["det", "scan", "info"]};
  const page = w => {
    const col = $("uxCol"); if (!col || !PAGES[w]) return;
    col.querySelectorAll("[data-ws]").forEach(t => t.setAttribute("aria-selected", String(t.dataset.ws === w)));
    col.querySelectorAll(":scope > .ux").forEach(p => { p.hidden = !PAGES[w].includes(p.dataset.group); });
  };
  document.addEventListener("click", e => { const t = e.target.closest && e.target.closest(".ux-worksets [data-ws]"); if (t) page(t.dataset.ws); });
  document.addEventListener("keydown", e => { const t = e.target.closest && e.target.closest(".ux-worksets [data-ws]"); if (t && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); page(t.dataset.ws); } });

  // Each maker's own menus, after its operator software:
  //  Zeiss SmartSEM: pull-down menus File, View, Beam, Detection, Scanning, Image, Stage, Vacuum, Tools (Goto Panel,
  //    the auto functions); the SEM Control panel's tab sheets Gun, Beam, Apertures, Detectors, Scanning, Stage, Vacuum.
  //  Tescan Essence: File, View, SEM (beam, vacuum, detectors, auto functions), Stage, Options; the panels sit in the
  //    side bar (Info Panel, Electron Beam, Vacuum, WD & Focus, Stage Control, SEM Detectors & Mixer, Alignments).
  //  Thermo Fisher xT microscope control: File, Detectors, Scan, Beam, Stage, Tools; the pages Beam Control,
  //    Navigation, Alignments and Detectors; the toolbar (Beam On, Pause, Photo, Auto functions) and the data bar.
  // Every look also has a View menu listing its panels; the twin's Tools, Window and Help follow.
  const OP = (g, a) => "open:" + g + (a ? "+" + a : "");
  const MENUS = {
    // JEOL-like: few menus; the column is worked from the operation windows (the panels here)
    jeol: () => [
      ["File", [["Specimen Exchange…", "dialog:spec"], ["Save Image (PHOTO)", "acq"]]],
      ["View", views("jeol")],
      ["Column", [["HT ON", "ehtOn"], ["HT OFF", "ehtOff"], ["Gun Valve OPEN", "gvOpen"], ["Gun Valve CLOSE", "gvClose"], ["Beam Blank", "blank"], "-", ["EVAC", "pump"], ["VENT", "vent"]]],
      ["Alignment", [["OL APT Align…", OP("align")], ["STIG CENTER…", OP("align")], ["OL WOBB", "wobF"], ["WOBB OFF", "wob:off"], "-", ["FOCUS / STIG…", OP("focus")]]],
      ["Scan", [["Faster", "speedDn"], ["Slower", "speedUp"], ["FREEZE", "freezeNow"], ["SCAN", "unfreeze"], ["PHOTO", "acq"], "-", ["ACB", "abc"], ["AFC", "auto:focus_only"], ["ASC", "auto:focus"]]],
      ["Stage", [["Stage Navigator…", OP("stage")], ["STOP", "stop"], ["Tilt 0", "tilt:0"]]],
    ],
    // Hitachi-like: PC-SEM's menu bar; Alignment opens the alignment window (Beam / Aperture / Stigma Align)
    hitachi: () => [
      ["File", [["Capture", "acq"], ["Specimen…", "dialog:spec"]]],
      ["Operation", [["HV On", "ehtOn"], ["HV Off", "ehtOff"], ["Gun valve Open", "gvOpen"], ["Gun valve Close", "gvClose"], ["Beam Blank", "blank"], "-",
                     ["Fast", "speedDn"], ["Slow", "speedUp"], ["Freeze", "freezeNow"], ["Run", "unfreeze"], "-", ["ABCC", "abc"], ["Auto Focus", "auto:focus_only"], ["Auto Stigma / Focus", "auto:focus"]]],
      ["Alignment", [["Aperture Align…", OP("align")], ["Stigma Align X/Y…", OP("align")], ["Wobbler Off", "wob:off"], "-", ["Auto Aperture Align", "auto:aperture"]]],
      ["Stage", [["Stage…", OP("stage")], ["Stop", "stop"], ["Tilt 0°", "tilt:0"]]],
      ["Vacuum", [["Evac", "pump"], ["Air", "vent"], ["High Vac.", "hv"], ["Low Vac.", "vp"]]],
      ["View", views("hitachi")],
    ],
    zeiss: () => [
      ["File", [["Specimen…", "dialog:spec"], ["Save Image", "acq"]]],
      ["View", views("zeiss")],
      ["Beam", [["EHT On", "ehtOn"], ["EHT Off", "ehtOff"], "-", ["Open Col. Chamber Valve", "gvOpen"], ["Close Col. Chamber Valve", "gvClose"], "-",
                ["Beam Blanking", "blank"], ["High Current", "hc"], "-", ["Focus Wobble", "wobF"], ["Apertures…", OP("align")], ["Focus / Stigmation…", OP("focus")]]],
      ["Detection", [["Signal A = InLens", "det:InLens"], ["Signal A = SE2", "det:SE2"], ["Signal A = ESB", "det:ESB"], "-", ["Auto Brightness / Contrast", "abc"]]],
      ["Scanning", [["Faster", "speedDn"], ["Slower", "speedUp"], "-", ["Freeze (End Frame)", "freezeEnd"], ["Freeze", "freezeNow"], ["Unfreeze", "unfreeze"], "-",
                    ["Mag x2", "magUp"], ["Mag /2", "magDn"], ["Scan Rotation", "srot"]]],
      ["Image", [["ABC", "abc"], ["Grab", "acq"]]],
      ["Stage", [["Stage Navigation…", OP("stage")], ["Stop Stage", "stop"], ["Tilt 0°", "tilt:0"]]],
      ["Vacuum", [["Pump", "pump"], ["Vent", "vent"], "-", ["High Vacuum", "hv"], ["VP Mode", "vp"]]],
      ["Tools", [["Auto Focus", "auto:focus_only"], ["Auto Focus / Stig", "auto:focus"], ["Auto Aperture Align", "auto:aperture"], "-",
                 ...GROUP_IDS.map(g => ["Goto Panel: " + TITLES.zeiss[g], "open:" + g])]],
    ],
    tescan: () => [
      ["File", [["Acquire", "acq"], ["Specimen…", "dialog:spec"]]],
      ["View", views("tescan")],
      ["SEM", [["HV On", "ehtOn"], ["HV Off", "ehtOff"], ["Gun Valve Open", "gvOpen"], ["Gun Valve Close", "gvClose"], ["Blank", "blank"], "-",
               ["Pump", "pump"], ["Vent", "vent"], "-", ["Auto WD", "auto:focus_only"], ["Auto Stigmator", "auto:focus"], ["Auto Signal", "abc"],
               ["Auto Centering", "auto:aperture"], "-", ["Alignments…", OP("align")], ["Detectors & Mixer…", OP("det")]]],
      ["Stage", [["Stage Control…", OP("stage")], ["Stop", "stop"], ["Tilt 0°", "tilt:0"]]],
      ["Options", [["Fine", "fine"], ["Coarse", "coarse"], "-", ["Scanning…", OP("scan")]]],
    ],
    tfs: () => [
      ["File", [["Photo", "acq"], ["Sample…", "dialog:spec"]]],
      ["View", views("tfs")],
      ["Detectors", [["TLD", "det:InLens"], ["ETD", "det:SE2"], ["CBS", "det:ESB"], "-", ["Auto Contrast Brightness", "abc"]]],
      ["Scan", [["Faster", "speedDn"], ["Slower", "speedUp"], "-", ["Pause", "freezeNow"], ["Pause End of Frame", "freezeEnd"], ["Resume", "unfreeze"], ["Photo", "acq"], "-", ["Scan Rotation", "srot"]]],
      ["Beam", [["Beam On", "ehtOn"], ["Beam Off", "ehtOff"], ["Beam Blank", "blank"], "-", ["Lens Alignment…", OP("align")], ["Auto Lens Alignment", "auto:aperture"], ["Auto Focus", "auto:focus_only"], ["Auto Stigmator", "auto:focus"]]],
      ["Stage", [["Stage…", OP("stage")], ["Stop", "stop"], ["Zero Tilt", "tilt:0"]]],
      ["Vacuum", [["Pump", "pump"], ["Vent", "vent"]]],
    ],
  };

  window.UI_SPEC = {
    key: "semTwinLayout", css: "uikit.css", header: ".top",
    layouts: [["twin", "SEM Twin"]].concat(Object.entries(LOOK_NAMES)).concat([["random", "Random"]]),
    looks: Object.keys(LOOK_NAMES),
    groups: GROUPS, panels: PANELS, titles: TITLES,
    // floating panels (?float=1): the ones open at the start (most needed first: as many as fit in one column, placed in the layout's order)
    floatOpen: ["scan", "focus", "mag", "gun", "det"],
    plans: {jeol: {side: "left", order: ["info", "gun", "beam", "mag", "focus", "scan", "det", "align", "stage", "auto", "vacuum"]},
            hitachi: {side: "left", order: ["info", "gun", "beam", "focus", "mag", "scan", "det", "align", "stage", "auto", "vacuum"], bar: true},
            zeiss: {side: "right", order: ["gun", "beam", "align", "focus", "mag", "scan", "det", "stage", "auto", "vacuum", "info"], bar: true},
            tescan: {side: "right", order: ["info", "gun", "beam", "vacuum", "focus", "mag", "scan", "det", "align", "stage", "auto"], bar: true},
            tfs: {side: "right", order: ["info", "vacuum", "gun", "beam", "mag", "focus", "det", "scan", "stage", "align", "auto"], bar: true}},
    colHead: {tfs: () => `<div class="ux-worksets" role="tablist" aria-label="Pages">${Object.keys(PAGES).map((w, i) => `<span role="tab" tabindex="0" data-ws="${w}" aria-selected="${i === 0}">${w}</span>`).join("")}</div>`},
    reveal: g => { const w = Object.keys(PAGES).find(k => PAGES[k].includes(g)); if (w && document.querySelector(".ux-worksets")) page(w); },
    bars: {
      hitachi: () => `<div>${B("speedDn", "Fast", "Scan faster")}${B("speedUp", "Slow", "Scan slower")}${B("freezeNow", "Freeze", "Freeze now")}${B("unfreeze", "Run", "Unfreeze")}${B("abc", "ABCC", "Auto brightness and contrast")}${B("auto:focus_only", "AF", "Auto focus")}${B("acq", "Capture", "Acquire")}</div>`,
      zeiss: () => `<div><span>Mag = ${V("mag")}</span><span>WD = ${V("wd")}</span><span>EHT = ${V("kv")}</span><span>I Probe = ${V("ip")}</span><span>Signal A = ${V("det")}</span><span>Stage = ${V("stage")}</span>${B("ehtOn", "EHT", "EHT On")}${B("gvOpen", "Gun", "Open gun valve")}${B("fDn", "WD&minus;", "Focus down")}${B("fUp", "WD+", "Focus up")}</div>`,
      tescan: () => `<div><span>HV: ${V("kv")}</span>&nbsp;&nbsp;<span>WD: ${V("wd")}</span>&nbsp;&nbsp;<span>View field: ${V("field")}</span>&nbsp;&nbsp;<span>BI: ${V("ip")}</span>&nbsp;&nbsp;<span>Vac: ${V("vac")}</span></div>`,
      tfs: () => `<div><span>HV ${V("kv")}</span><span>curr ${V("ip")}</span><span>mag ${V("mag")}</span><span>HFW ${V("field")}</span><span>WD ${V("wd")}</span><span>det ${V("det")}</span><span>dwell ${V("dwell")}</span></div>`,
    },
    extras: {
      zeiss: () => `<div role="toolbar" aria-label="Toolbar">${B("magDn", "Mag&minus;", "Magnification down")}${B("magUp", "Mag+", "Magnification up")}${B("abc", "ABC", "Auto brightness and contrast")}${B("auto:focus_only", "AF", "Auto focus")}${B("speedDn", "Fast", "Scan faster")}${B("speedUp", "Slow", "Scan slower")}${B("freezeNow", "Frz", "Freeze now")}${B("unfreeze", "Run", "Unfreeze")}${B("acq", "Grab", "Acquire")}</div>`,
      tescan: () => `<div role="toolbar" aria-label="Imaging toolbar">${B("speedDn", "Speed&minus;", "Scan faster")}${B("speedUp", "Speed+", "Scan slower")}${B("abc", "Auto C/B", "Auto brightness and contrast")}${B("auto:focus_only", "Auto WD", "Auto focus")}${B("magUp", "Mag+", "Magnification up")}${B("magDn", "Mag&minus;", "Magnification down")}${B("freezeNow", "Freeze", "Freeze now")}${B("acq", "Acquire")}</div>`,
      tfs: () => `<div role="toolbar" aria-label="Toolbar">${B("ehtOn", "Beam On", "EHT On")}${B("blank", "Blank", "Beam blanking")}${B("speedDn", "Faster", "Scan faster")}${B("speedUp", "Slower", "Scan slower")}${B("freezeNow", "Pause", "Freeze now")}${B("unfreeze", "Resume", "Unfreeze")}${B("acq", "Photo", "Acquire")}${B("abc", "ACB", "Auto brightness and contrast")}${B("auto:focus_only", "AF", "Auto focus")}${B("auto:focus", "AS", "Auto stigmator")}</div>`,
    },
    menus: MENUS,
    // Tools: only what the twin has and a microscope does not (every microscope control is on the panels above)
    dialogsMenu: "Tools",
    dialogs: {
      spec: {title: "Specimen exchange (stubs, specimen variant)", el: "#tab-spec", file: true},
      twin: {title: "Twin settings (misalignment, drift, guide cues, ray view, workbench)", el: ".top > .grp"},
      steps: {title: "Imaging procedure (guided), live ray view, API calls", el: ".app > aside.side"},
      rays: {title: "Ray diagram", el: "#tab-rays"},
      column: {title: "Column data (optics model)", el: "#colTab"},
      truth: {title: "Ground truth", el: "#tab-truth"},
      api: {title: "Scripting", el: "#tab-api"},
    },
    // what each action does, in plain words: the rows of the control table (layout-table.html)
    controlNames: Object.assign({
      pump: "Pump", vent: "Vent", hv: "High vacuum mode", vp: "Variable pressure (NanoVP) mode",
      ehtOn: "EHT on", ehtOff: "EHT off", gvOpen: "Gun valve open", gvClose: "Gun valve close", kvDn: "EHT down (preset)", kvUp: "EHT up (preset)", "set:kv": "EHT set (kV)",
      apDn: "Aperture smaller", apUp: "Aperture larger", ipDn: "Probe current down", ipUp: "Probe current up", "set:ip": "Probe current set (pA)", hc: "High current", blank: "Beam blanking",
      "ap:L": "Aperture align X −", "ap:R": "Aperture align X +", "ap:U": "Aperture align Y +", "ap:D": "Aperture align Y −",
      "stal:L": "Stigmator centring X −", "stal:R": "Stigmator centring X +", "stal:U": "Stigmator centring Y +", "stal:D": "Stigmator centring Y −",
      wobF: "Focus wobble on / off", wobFast: "Wobble fast", "wob:off": "Wobbler off", "wob:focus": "Wobbler: focus", "wob:stig_x": "Wobbler: stigmator X", "wob:stig_y": "Wobbler: stigmator Y",
      fDnC: "Focus (WD) coarse down", fDn: "Focus (WD) down", fUp: "Focus (WD) up", fUpC: "Focus (WD) coarse up", "set:wd": "Working distance set (mm)", fine: "Fine steps", coarse: "Coarse steps",
      "stig:L": "Stigmator X −", "stig:R": "Stigmator X +", "stig:U": "Stigmator Y +", "stig:D": "Stigmator Y −",
      magDn: "Magnification ÷2", magDnF: "Magnification ÷1.25", magUpF: "Magnification ×1.25", magUp: "Magnification ×2", "set:mag": "Magnification set",
      srot: "Scan rotation on / off", srotDn: "Scan rotation −", srotUp: "Scan rotation +", "set:srot": "Scan rotation set (°)",
      speedDn: "Scan faster", speedUp: "Scan slower", storeDn: "Store resolution: previous", storeUp: "Store resolution: next", liveDn: "Live view resolution: lower", liveUp: "Live view resolution: higher",
      freezeEnd: "Freeze at end of frame", freezeNow: "Freeze now", unfreeze: "Unfreeze", acq: "Acquire image",
      "bs:L": "Beam shift X −", "bs:R": "Beam shift X +", "bs:U": "Beam shift Y +", "bs:D": "Beam shift Y −",
      "det:InLens": "Detector InLens", "det:SE2": "Detector SE2", "det:ESB": "Detector ESB", briDn: "Brightness down", briUp: "Brightness up", conDn: "Contrast down", conUp: "Contrast up", abc: "Auto brightness / contrast",
      "st:L": "Stage X −", "st:R": "Stage X +", "st:U": "Stage Y +", "st:D": "Stage Y −", go: "Stage go to X Y Z T R", stop: "Stage stop",
      "z:-1": "Stage Z −1 mm", "z:-0.1": "Stage Z −0.1 mm", "z:0.1": "Stage Z +0.1 mm", "z:1": "Stage Z +1 mm",
      ...Object.fromEntries([1, 2, 3, 4, 5, 6, 7, 8].map(i => ["stub:" + i, "Stage to stub " + i])),
      "set:clickMax": "Click-to-move limit", flipX: "Click to move: flip X", flipY: "Click to move: flip Y", stageCal: "Click to move: calibrate",
      "auto:focus": "Auto focus + stigmation", "auto:focus_only": "Auto focus", "auto:focus_coarse": "Auto focus: coarse search", "auto:focus_calibrate": "Auto focus: calibrate",
      "auto:aperture": "Auto aperture alignment", "auto:abort": "Auto function abort",
      "ws:Beam Control": "Page Beam Control", "ws:Navigation": "Page Navigation", "ws:Alignments": "Page Alignments", "ws:Detectors": "Page Detectors",
    }, Object.fromEntries([0, 30, 45, 52, 70].map(t => ["tilt:" + t, "Stage tilt " + t + "°"]))),
    act: Object.assign({
      pump: () => press("pumpBtn"), vent: () => press("ventBtn"), hv: () => press("hvBtn"), vp: () => press("vpBtn"),
      ehtOn: () => press("ehtOn"), ehtOff: () => press("ehtOff"), gvOpen: () => press("gvOpen"), gvClose: () => press("gvClose"),
      kvDn: () => kvStep(-1), kvUp: () => kvStep(1),
      apDn: () => stepSelect("aperture", -1), apUp: () => stepSelect("aperture", 1),
      ipDn: () => ipStep(1 / 1.5), ipUp: () => ipStep(1.5), hc: () => press("hcBtn"), blank: () => press("blankBtn"),
      wobF: () => press("wobF"), wobFast: () => press("wobFast"),
      fDn: () => wd(-1), fUp: () => wd(1), fDnC: () => wd(-5), fUpC: () => wd(5), fine: () => press("fine"), coarse: () => press("coarse"),
      magDn: () => mag(0.5), magDnF: () => mag(0.8), magUpF: () => mag(1.25), magUp: () => mag(2),
      srot: () => press("srotBtn"), srotDn: () => srotStep(-1), srotUp: () => srotStep(1),
      speedDn: () => stepSelect("rate", -1), speedUp: () => stepSelect("rate", 1), storeDn: () => stepSelect("store", -1), storeUp: () => stepSelect("store", 1),
      liveDn: () => stepSelect("livePx", -1), liveUp: () => stepSelect("livePx", 1),
      freezeEnd: () => press("freezeEnd"), freezeNow: () => press("freezeNow"), unfreeze: () => press("unfreeze"), acq: () => press("acqBtn"),
      briDn: () => rangeStep("bri", -1), briUp: () => rangeStep("bri", 1), conDn: () => rangeStep("con", -1), conUp: () => rangeStep("con", 1), abc: () => press("abcBtn"),
      go: panel => stageGo(panel), stop: () => press("stop"),
      flipX: () => press("clickFlipX"), flipY: () => press("clickFlipY"), stageCal: () => pressQ('[data-auto="stage_calibrate"]'),
      "ws:Beam Control": () => page("Beam Control"), "ws:Navigation": () => page("Navigation"), "ws:Alignments": () => page("Alignments"), "ws:Detectors": () => page("Detectors"),
    },
    Object.fromEntries(["kv", "ip", "wd", "mag", "srot", "clickMax"].map(id => ["set:" + id, panel => setField(id, panel)])),
    Object.fromEntries(["off", "focus", "stig_x", "stig_y"].map(w => ["wob:" + w, () => pressQ(`[data-wob="${w}"]`)])),
    Object.fromEntries(["InLens", "SE2", "ESB"].map(d => ["det:" + d, () => detSet(d)])),
    Object.fromEntries([-1, -0.1, 0.1, 1].map(z => ["z:" + z, () => pressQ(`[data-z="${z}"]`)])),
    Object.fromEntries([0, 30, 45, 52, 70].map(t => ["tilt:" + t, () => pressQ(`[data-t="${t}"]`)])),
    Object.fromEntries([1, 2, 3, 4, 5, 6, 7, 8].map(i => ["stub:" + i, () => pressQ(`[data-i="${i}"]`)])),
    Object.fromEntries(["focus", "focus_only", "focus_coarse", "focus_calibrate", "aperture", "abort"].map(a => ["auto:" + a, () => pressQ(`[data-auto="${a}"]`)])),
    Object.fromEntries(Object.keys(XYF).flatMap(p => [[p + ":L", () => XYF[p](-1, 0)], [p + ":R", () => XYF[p](1, 0)], [p + ":U", () => XYF[p](0, 1)], [p + ":D", () => XYF[p](0, -1)]]))),
    values: () => {
      const s = st(); if (!s) return {};
      const p = s.stage, au = s.auto || {};
      return {mag: Math.round(s.mag).toLocaleString("en-US") + " x", field: len(s.field_um), wd: s.wd_mm.toFixed(4) + " mm",
              kv: s.kv.toFixed(2) + " kV", ktarget: (s.kv_target || s.kv).toFixed(2) + " kV", eht: text("ehtVal"), gv: text("gvVal"),
              vac: s.vacuum, vacmode: text("vacMode"), ip: pA(s.iprobe_pA), probe: s.probe_nm.toFixed(2) + " nm", ap: s.aperture_um + " µm",
              blank: s.blanked ? "On" : "Off", apal: xy(s.ap_align, 2, " %"), stal: xy(s.stig_align, 2, " %"), stig: xy(s.stig, 2, " %"),
              bs: xy(s.beamshift, 1, " %"), wobble: (s.wobbler && s.wobbler.on ? "focus wobble" + (s.wobbler.fast ? ", fast" : "") : s.wobble === "off" ? "Off" : s.wobble.replace("_", " ")),
              srot: s.scanrot[0] ? s.scanrot[1].toFixed(1) + "°" : "Off", det: s.detector, bri: s.brightness.toFixed(1) + " %", con: s.contrast.toFixed(1) + " %",
              rate: String(s.scan_rate), store: s.store, livePx: text("livePx"), dwell: (s.dwell_s * 1e6).toPrecision(3) + " µs", frozen: s.frozen ? "Frozen" : s.freeze_pending ? "at end of frame…" : "Live",
              stage: `${p.x_mm.toFixed(3)}, ${p.y_mm.toFixed(3)} mm`, z: p.z_mm.toFixed(3) + " mm", t: p.t.toFixed(1) + "°", stub: (s.stub || "").replace("_", " "),
              clickcal: text("clickCal"), auto: text("autoBig"), autores: au.error || au.result || ""};
    },
    states: () => {
      const s = st(); if (!s) return {};
      const w = s.wobbler || {};
      return {fine: pressed("fine"), coarse: pressed("coarse"), ehtOn: /beam on/i.test(s.runup || ""), gvOpen: s.gun_valve_open !== false, gvClose: s.gun_valve_open === false,
              blank: !!s.blanked, hc: !!s.high_current, wobF: !!w.on, wobFast: !!w.fast, srot: !!s.scanrot[0], freezeNow: !!s.frozen, unfreeze: !s.frozen,
              flipX: !!($("clickFlipX") || {}).checked, flipY: !!($("clickFlipY") || {}).checked, hv: !/variable/i.test(text("vacMode")), vp: /variable/i.test(text("vacMode")),
              ...Object.fromEntries(["off", "focus", "stig_x", "stig_y"].map(x => ["wob:" + x, s.wobble === x])),
              ...Object.fromEntries(["InLens", "SE2", "ESB"].map(d => ["det:" + d, s.detector === d])),
              ...Object.fromEntries(["calibration_grid", "tin_balls", "gold_on_carbon", "paper", "spheres", "cubes", "fracture", "pollen"].map((n, i) => ["stub:" + (i + 1), s.stub === n]))};
    },
    neutral: () => {                                       // no instrument or product names in the vendor-like layouts
      const t = $("title"); if (t) t.textContent = "SEM twin";
      const s = $("subtitle"); if (s) s.textContent = "Field-emission SEM";
      if (!new URLSearchParams(location.search).get("title")) document.title = "SEM twin";
      // the guided procedure shows in its Tools window even though the layouts hide it in the page
      const css = document.createElement("style");
      css.textContent = `html.ux-on .ux-float.ux-page #stepsPanel:not([hidden]) { display: block !important }
.ux-bar.v-tfs { background: #d4d0c8; color: #000; border-top: 2px outset #f0f0f0; font: 12px Tahoma, Arial, sans-serif; justify-content: space-around }
.ux-bar.v-tfs .v { background: #fff; border: 1px inset #999; padding: 0 4px }
.ux-extra.v-tfs[role=toolbar] { top: 30px; bottom: auto !important; right: auto; left: 190px; flex-wrap: wrap; max-width: 720px }
.ux-menubar.v-tfs { background: #d4d0c8 }`;
      document.head.appendChild(css);
    },
    onRefresh: () => {
      if (!page.done && document.querySelector(".ux-worksets")) { page.done = true; page("Beam Control"); }
      const t = $("title"); if (t && t.textContent !== "SEM twin") t.textContent = "SEM twin";
      const s = $("subtitle"); if (s && s.textContent !== "Field-emission SEM") s.textContent = "Field-emission SEM";
      document.querySelectorAll(".ux-float .ttl .flap").forEach(f => f.hidden = true);
      document.querySelectorAll("[data-bar=vac]").forEach(b => b.style.width = /ok/i.test(text("vacVal")) ? "100%" : "35%");
      document.querySelectorAll('[data-act="det:ESB"]').forEach(b => { const has = !!$("det") && [...$("det").options].some(o => o.text === "ESB"); if (b.hidden === has) b.hidden = !has; });
      if (document.title !== "SEM twin" && !new URLSearchParams(location.search).get("title")) document.title = "SEM twin";
    },
  };
  // the drag knob in the middle of an X / Y control (as the page's own pads)
  let drag = null;
  document.addEventListener("pointerdown", e => {
    const kn = e.target.closest && e.target.closest("[data-knob]");
    if (!kn || !XYF[kn.dataset.knob]) return;
    drag = {f: XYF[kn.dataset.knob], x: e.clientX, y: e.clientY, acc: [0, 0]}; kn.setPointerCapture(e.pointerId); e.preventDefault();
  });
  document.addEventListener("pointermove", e => {
    if (!drag) return;
    drag.acc[0] += (e.clientX - drag.x) / 12; drag.acc[1] -= (e.clientY - drag.y) / 12; drag.x = e.clientX; drag.y = e.clientY;
    if (Math.abs(drag.acc[0]) + Math.abs(drag.acc[1]) >= 0.5) { drag.f(drag.acc[0], drag.acc[1]); drag.acc = [0, 0]; }
  });
  ["pointerup", "pointercancel"].forEach(ev => document.addEventListener(ev, () => { drag = null; }));
})();
