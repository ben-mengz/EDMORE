/* UI layouts of the SEM twin page (spec for uikit.js): the same microscope and the same controls, in different looks
   and places. Layouts: twin (the page's own), zeiss (Zeiss-like: menu bar, toolbar, docking panel, status bar with
   the data zone), tescan (Tescan-like: dark window, panel stack with expandable headers, vertical image toolbar,
   info panel) and random (their panels mixed). ?float=1 adds floating panels (level 2). See uikit.js. */
(function () {
  const $ = id => document.getElementById(id);
  const press = id => { const e = $(id); if (e && !e.disabled) e.click(); };
  const text = id => { const e = $(id); if (!e) return ""; return e.tagName === "SELECT" ? (e.options[e.selectedIndex] || {}).text || "" : (e.textContent || "").trim(); };
  const stepSelect = (id, d) => {
    const s = $(id); if (!s) return;
    const i = Math.max(0, Math.min(s.options.length - 1, s.selectedIndex + d));
    if (i !== s.selectedIndex) { s.selectedIndex = i; s.dispatchEvent(new Event("change", {bubbles: true})); }
  };
  const st = () => (typeof S !== "undefined" && S) ? S : null;     // the page's state (classic scripts share names)
  const num = (panel, k) => { const e = panel && panel.querySelector(`[data-in="${k}"]`); return e ? parseFloat(e.value) : NaN; };
  const mag = f => { const s = st(); if (s && typeof setMag === "function") setMag(s.mag * f); };
  const wd = n => { const s = st(); if (s && typeof stepWd === "function" && typeof focusStep === "function") stepWd(n * focusStep()); };
  const stage = (dx, dy) => { const s = st(); if (!s || typeof moveStage !== "function") return;
    const f = s.field_um * 1e-3 * 0.25, p = s.stage; p.x_mm += dx * f; p.y_mm += dy * f; moveStage(p.x_mm, p.y_mm, p.z_mm, p.t, p.r); };
  const stageGo = (x, y) => { const s = st(); if (!s || !isFinite(x) || !isFinite(y) || typeof moveStage !== "function") return;
    const p = s.stage; p.x_mm = x; p.y_mm = y; moveStage(x, y, p.z_mm, p.t, p.r); };

  const B = (act, label, aria) => `<button data-act="${act}" aria-label="${aria || label.replace(/<[^>]+>/g, "")}">${label}</button>`;
  const V = (key, cls) => `<span class="v ${cls || ""}" data-val="${key}"></span>`;
  const IN = (k, act, ph, step) => `<input type="number" step="${step || "any"}" data-in="${k}" data-enter="${act}" placeholder="${ph}" aria-label="${ph}">`;
  const L = "&#9664;", R = "&#9654;", U = "&#9650;", D = "&#9660;";
  const PAD = `<div class="pad3"><span></span>${B("stU", U, "Stage up")}<span></span>${B("stL", L, "Stage left")}<span></span>${B("stR", R, "Stage right")}<span></span>${B("stD", D, "Stage down")}<span></span></div>`;
  const bar = (key) => `<div class="bar2"><i data-bar="${key}"></i></div>`;

  const PANELS = {
    zeiss: {
      info: () => `<div><div class="ttl">SEM Status</div><div class="kv"><span>EHT</span>${V("kv")}</div><div class="kv"><span>Vac Status</span>${V("vac")}</div><div class="kv"><span>Mag</span>${V("mag")}</div><div class="kv"><span>WD</span>${V("wd")}</div></div>`,
      vacuum: () => `<div><div class="ttl">Vacuum</div><div class="kv"><span>Vac Status =</span>${V("vac")}</div><div class="pair">${B("pump", "Pump")}${B("vent", "Vent")}</div></div>`,
      gun: () => `<div><div class="ttl">Gun</div><div class="kv"><span>Gun valve =</span>${V("gv")}</div><div class="pair">${B("gvOpen", "Open Gun Valve", "Open gun valve")}${B("gvClose", "Close", "Close gun valve")}</div><div class="kv"><span>EHT =</span>${V("eht")}</div><div class="pair">${B("ehtOn", "EHT On")}${B("ehtOff", "EHT Off")}</div></div>`,
      mag: () => `<div><div class="ttl">Scanning: Mag</div><div class="kv"><span>Mag =</span>${V("mag")}</div><div class="row"><span>Mag</span>${IN("mag", "magSet", "Mag")}${B("magSet", "Set", "Set magnification")}</div><div class="pair">${B("magDn", "Mag /2", "Magnification down")}${B("magUp", "Mag x2", "Magnification up")}</div></div>`,
      focus: () => `<div><div class="ttl">Column: Focus</div><div class="kv"><span>WD =</span>${V("wd")}</div><div class="pair">${B("fDnC", "&lt;&lt;", "Focus coarse down")}${B("fDn", "&lt;", "Focus down")}${B("fUp", "&gt;", "Focus up")}${B("fUpC", "&gt;&gt;", "Focus coarse up")}</div><div class="row"><span>WD (mm)</span>${IN("wd", "wdSet", "WD mm")}${B("wdSet", "Set", "Set working distance")}</div></div>`,
      beam: () => `<div><div class="ttl">Beam</div><div class="kv"><span>EHT Target =</span>${V("kv")}</div><div class="row"><span>EHT (kV)</span>${IN("kv", "kvSet", "kV")}${B("kvSet", "Set", "Set EHT")}</div></div>`,
      stage: () => `<div><div class="ttl">Stage</div><div class="kv"><span>Stage at =</span>${V("stage")}</div><div class="row"><span>X / Y (mm)</span>${IN("x", "stageGo", "X mm")}${IN("y", "stageGo", "Y mm")}${B("stageGo", "Go", "Stage go to")}</div>${PAD}</div>`,
      scan: () => `<div><div class="ttl">Scanning</div><div class="kv"><span>Scan Speed =</span>${V("rate")}</div><div class="pair">${B("speedDn", "Faster", "Scan faster")}${B("speedUp", "Slower", "Scan slower")}</div><div class="pair">${B("abc", "Auto BC", "Auto brightness and contrast")}${B("acq", "Grab", "Acquire")}</div></div>`,
    },
    tescan: {
      info: () => `<div><div class="ttl">Info Panel</div><div class="kv"><span>HV</span>${V("kv")}</div><div class="kv"><span>WD</span>${V("wd")}</div><div class="kv"><span>View field</span>${V("field")}</div><div class="kv"><span>Mag</span>${V("mag")}</div></div>`,
      vacuum: () => `<div><div class="ttl">Vacuum</div><div class="kv"><span>Column</span>${V("vac")}</div>${bar("vac")}<div class="pair">${B("vent", "VENT", "Vent")}${B("pump", "PUMP", "Pump")}</div></div>`,
      gun: () => `<div><div class="ttl">Electron Beam</div><div class="pair">${B("ehtOn", "HV", "EHT On")}${B("ehtOff", "HV Off", "EHT Off")}</div><div class="kv"><span>Gun valve</span>${V("gv")}</div><div class="pair">${B("gvOpen", "Gun Valve Open", "Open gun valve")}${B("gvClose", "Close", "Close gun valve")}</div></div>`,
      mag: () => `<div><div class="ttl">Magnification</div><div class="kv"><span>Mag</span>${V("mag")}</div><div class="pair">${B("magDn", "&minus;", "Magnification down")}${B("magUp", "+", "Magnification up")}</div><div class="row"><span>Set</span>${IN("mag", "magSet", "Mag")}${B("magSet", "OK", "Set magnification")}</div></div>`,
      focus: () => `<div><div class="ttl">WD &amp; Focus</div><div class="kv"><span>WD</span>${V("wd")}</div><div class="pair">${B("fDn", "WD &minus;", "Focus down")}${B("fUp", "WD +", "Focus up")}</div><div class="pair">${B("fDnC", "WD &minus;&minus;", "Focus coarse down")}${B("fUpC", "WD ++", "Focus coarse up")}</div><div class="row"><span>WD &amp; Z</span>${IN("wd", "wdSet", "WD mm")}${B("wdSet", "OK", "Set working distance")}</div></div>`,
      beam: () => `<div><div class="ttl">HV</div><div class="kv"><span>HV</span>${V("kv")}</div><div class="row"><span>HV (kV)</span>${IN("kv", "kvSet", "kV")}${B("kvSet", "OK", "Set EHT")}</div></div>`,
      stage: () => `<div><div class="ttl">Stage Control</div><div class="kv"><span>Position</span>${V("stage")}</div><div class="row"><span>X / Y</span>${IN("x", "stageGo", "X mm")}${IN("y", "stageGo", "Y mm")}${B("stageGo", "OK", "Stage go to")}</div>${PAD}</div>`,
      scan: () => `<div><div class="ttl">SEM Detectors &amp; Scan</div><div class="kv"><span>Speed</span>${V("rate")}</div><div class="pair">${B("speedDn", "Speed &minus;", "Scan faster")}${B("speedUp", "Speed +", "Scan slower")}</div><div class="pair">${B("abc", "Auto C/B", "Auto brightness and contrast")}${B("acq", "Photo", "Acquire")}</div></div>`,
    },
  };
  const LOOK_NAMES = {zeiss: "Zeiss-like", tescan: "Tescan-like"};
  const GROUPS = [{id: "info", title: "Info", docked: true}, {id: "vacuum", title: "Vacuum"}, {id: "gun", title: "Gun / EHT"},
                  {id: "mag", title: "Magnification"}, {id: "focus", title: "Focus / WD"}, {id: "beam", title: "EHT target"},
                  {id: "stage", title: "Stage"}, {id: "scan", title: "Scanning"}];

  window.UI_SPEC = {
    key: "semTwinLayout", css: "uikit.css", header: ".top",
    layouts: [["twin", "SEM Twin"]].concat(Object.entries(LOOK_NAMES)).concat([["random", "Random"]]),
    looks: Object.keys(LOOK_NAMES),
    groups: GROUPS, panels: PANELS,
    plans: {zeiss: {side: "right", order: ["gun", "beam", "mag", "focus", "scan", "stage", "vacuum", "info"], bar: true},
            tescan: {side: "right", order: ["info", "gun", "vacuum", "scan", "mag", "focus", "beam", "stage"], bar: true}},
    bars: {
      zeiss: () => `<div><span>Ready</span><span>Mag = ${V("mag")}</span><span>WD = ${V("wd")}</span><span>EHT = ${V("kv")}</span><span>Stage = ${V("stage")}</span>${B("vacBtn", "Vac", "Vacuum")}${B("gvOpen", "Gun", "Open gun valve")}${B("ehtOn", "EHT", "EHT On")}</div>`,
      tescan: () => `<div><span>HV: ${V("kv")}</span>&nbsp;&nbsp;<span>WD: ${V("wd")}</span>&nbsp;&nbsp;<span>View field: ${V("field")}</span>&nbsp;&nbsp;<span>Vac: ${V("vac")}</span></div>`,
    },
    extras: {
      zeiss: () => `<div role="toolbar" aria-label="Toolbar">${B("magDn", "Mag&minus;", "Magnification down")}${B("magUp", "Mag+", "Magnification up")}${B("abc", "ABC", "Auto brightness and contrast")}${B("speedDn", "Fast", "Scan faster")}${B("speedUp", "Slow", "Scan slower")}${B("acq", "Grab", "Acquire")}</div>`,
      tescan: () => `<div role="toolbar" aria-label="Imaging toolbar">${B("speedDn", "Speed&minus;", "Scan faster")}${B("speedUp", "Speed+", "Scan slower")}${B("abc", "Auto C/B", "Auto brightness and contrast")}${B("magUp", "Mag+", "Magnification up")}${B("magDn", "Mag&minus;", "Magnification down")}${B("acq", "Photo", "Acquire")}</div>`,
    },
    beamMenu: "Beam",
    beamItems: [["EHT on", "ehtOn"], ["EHT off", "ehtOff"], ["Open gun valve", "gvOpen"], ["Close gun valve", "gvClose"], ["Pump", "pump"], ["Vent", "vent"], ["Grab image", "acq"]],
    act: {
      pump: () => press("pumpBtn"), vent: () => press("ventBtn"), vacBtn: () => press("pumpBtn"),
      ehtOn: () => press("ehtOn"), ehtOff: () => press("ehtOff"), gvOpen: () => press("gvOpen"), gvClose: () => press("gvClose"),
      magUp: () => mag(2), magDn: () => mag(0.5),
      magSet: p => { const v = num(p, "mag"); if (v > 0 && typeof setMag === "function") setMag(v); },
      fDn: () => wd(-1), fUp: () => wd(1), fDnC: () => wd(-5), fUpC: () => wd(5),
      wdSet: p => { const v = num(p, "wd"); const s = st(); if (s && v > 0 && typeof set === "function") { s.wd_mm = v; set("AP_WD", v * 1e-3); } },
      kvSet: p => { const v = num(p, "kv"); if (v > 0 && $("kv")) { $("kv").value = v; press("kvSet"); } },
      stL: () => stage(-1, 0), stR: () => stage(1, 0), stU: () => stage(0, 1), stD: () => stage(0, -1),
      stageGo: p => stageGo(num(p, "x"), num(p, "y")),
      speedDn: () => stepSelect("rate", -1), speedUp: () => stepSelect("rate", 1),
      abc: () => press("abcBtn"), acq: () => press("acqBtn"),
    },
    values: () => {
      const s = st();
      return {mag: (text("magVal").split("·")[0] || "").trim(), wd: text("wdVal"), stage: text("stXY"), vac: text("vacVal"),
              gv: text("gvVal"), eht: text("ehtVal"), kv: text("kvVal") || (s && s.kv ? s.kv + " kV" : ""),
              rate: text("rate"), field: s && s.field_um ? (s.field_um >= 1000 ? (s.field_um / 1000).toFixed(2) + " mm" : s.field_um.toFixed(2) + " µm") : ""};
    },
    states: () => ({gvOpen: /open/i.test(text("gvVal")), ehtOn: /on/i.test(text("ehtVal")) && !/off/i.test(text("ehtVal"))}),
    neutral: () => {                                       // no instrument or product names in the vendor-like layouts
      const t = $("title"); if (t) t.textContent = "SEM twin";
      const s = $("subtitle"); if (s) s.textContent = "Field-emission SEM";
      if (!new URLSearchParams(location.search).get("title")) document.title = "SEM twin";
    },
    onRefresh: () => {
      const t = $("title"); if (t && t.textContent !== "SEM twin") t.textContent = "SEM twin";
      const s = $("subtitle"); if (s && s.textContent !== "Field-emission SEM") s.textContent = "Field-emission SEM";
      document.querySelectorAll("[data-bar=vac]").forEach(b => b.style.width = /ok/i.test(text("vacVal")) ? "100%" : "35%");
      if (document.title !== "SEM twin" && !new URLSearchParams(location.search).get("title")) document.title = "SEM twin";
    },
  };
})();
