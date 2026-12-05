/* UI layouts of the TEM twin page (spec for uikit.js): the same microscope and the same controls, in different looks
   and places. Layouts: twin (the page's own), jeol (JEOL-like), hitachi (Hitachi-like), zeiss (Zeiss-like),
   tfs (Thermo-like) and random (their panels mixed). ?float=1 adds floating panels (level 2). See uikit.js. */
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

  const B = (act, label, aria) => `<button data-act="${act}" aria-label="${aria || label.replace(/<[^>]+>/g, "")}">${label}</button>`;
  const V = (key, cls) => `<span class="v ${cls || ""}" data-val="${key}"></span>`;
  const IN = (k, ph) => `<input type="number" step="0.01" data-in="${k}" data-enter="stageGo" placeholder="${ph}" aria-label="Stage ${k} in µm">`;
  const L = "&#9664;", R = "&#9654;", U = "&#9650;", D = "&#9660;";
  const PAD = `<div class="pad3"><span></span>${B("stU", U, "Stage up")}<span></span>${B("stL", L, "Stage left")}${B("stHome", "&#8962;", "Stage to centre")}${B("stR", R, "Stage right")}<span></span>${B("stD", D, "Stage down")}<span></span></div>`;
  const GO = `<div class="row"><span>X / Y (µm)</span>${IN("x", "X")}${IN("y", "Y")}${B("stageGo", "Go", "Stage go to")}</div>`;
  const flap = g => `<button class="flap" data-act="flap:${g}" aria-label="Flap-out">&#9658;</button>`;
  const T = (g, t) => `<div class="ttl"><span>${t}</span>${flap(g)}</div>`;

  const PANELS = {
    jeol: {
      info: () => `<div><div class="ttl">Status</div><div class="row"><span class="lab">HT</span>${V("ht", "box")}</div><div class="row"><span class="lab">Vacuum</span>${V("vac", "ok")}</div></div>`,
      beam: () => `<div><div class="ttl">Beam</div><div class="row"><span class="lab">Beam</span><div class="pair">${B("beam", "ON", "Beam on")}${B("valve", "Beam Valve", "Beam valve")}</div></div></div>`,
      mode: () => `<div><div class="row"><span class="lab">Operation</span><div class="pair">${B("tem", "TEM")}${B("stem", "Scanning")}</div></div><div class="row"><span class="lab">Image Forming</span><div class="pair">${B("img", "MAG")}${B("diff", "DIFF")}</div></div></div>`,
      mag: () => `<div><div class="row"><span class="lab">Magnification</span><div class="ctl">${B("magDn", L, "Magnification down")}${V("mag", "box big")}${B("magUp", R, "Magnification up")}</div></div></div>`,
      focus: () => `<div><div class="row"><span class="lab">Defocus</span><div class="ctl">${B("fDn", L, "Defocus down")}${V("focus", "box")}${B("fUp", R, "Defocus up")}</div></div><div class="row"><span></span>${B("fStd", "STD Focus", "Standard focus")}</div></div>`,
      illum: () => `<div><div class="row"><span class="lab">Spot</span><div class="ctl">${B("spotDn", L, "Spot size down")}${V("spot", "box")}${B("spotUp", R, "Spot size up")}</div></div><div class="row"><span class="lab">Brightness</span><div class="ctl">${B("brDn", L, "Smaller beam")}${V("bright", "box")}${B("brUp", R, "Larger beam")}</div></div></div>`,
      stage: () => `<div><div class="ttl">Stage Control</div>${V("stage", "box")}${PAD}</div>`,
      camera: () => `<div><div class="ttl">Camera Control</div><div class="pair">${B("acq", R + " Acquire", "Acquire")}${B("live", "Live")}</div></div>`,
    },
    hitachi: {
      info: () => `<div class="navy"><div class="big">&#9679; ${V("mag", "g")}</div><div class="g">${V("mode")}&nbsp;&nbsp;${V("spotS")}</div><div class="g">${V("ht")}&nbsp;&nbsp;${V("vac")}</div></div>`,
      beam: () => `<div><div class="ttl">HV/Beam operation</div><div class="row"><span class="lab">HV</span>${V("ht", "fld")}</div><div class="row"><span class="lab">Beam</span>${B("beam", "On", "Beam on")}</div><div class="row"><span class="lab">Column valve</span>${B("valve", "Open/Close", "Column valve")}</div></div>`,
      mode: () => `<div><div class="ttl">Column mode operation</div><div class="pair">${B("img", "Zoom")}${B("diff", "Diff")}${B("stem", "Scan")}</div></div>`,
      mag: () => `<div><div class="ttl">Magnification</div><div class="row">${V("mag", "fld")}${B("magUp", U, "Magnification up")}${B("magDn", D, "Magnification down")}</div></div>`,
      focus: () => `<div><div class="ttl">Focus</div><div class="row">${V("focus", "fld")}${B("fUp", U, "Focus up")}${B("fDn", D, "Focus down")}${B("fStd", "Std", "Standard focus")}</div></div>`,
      illum: () => `<div><div class="ttl">Brightness / Spot</div><div class="row"><span class="lab">Brightness</span>${V("bright", "fld")}${B("brUp", U, "Larger beam")}${B("brDn", D, "Smaller beam")}</div><div class="row"><span class="lab">Spot</span>${V("spot", "fld")}${B("spotUp", U, "Spot size up")}${B("spotDn", D, "Spot size down")}</div></div>`,
      stage: () => `<div><div class="ttl">Stage operation</div><div class="map" data-map="1" title="Click to move the stage there (±20 µm)"><i data-dot></i></div>${V("stage", "fld")}<div class="row"><span class="lab">x / y µm</span>${IN("x", "X")}${IN("y", "Y")}</div><div class="pair">${B("stageGo", "Start", "Stage go to")}${B("stHome", "Reset", "Stage to centre")}</div></div>`,
      camera: () => `<div><div class="ttl">Main camera</div><div class="pair">${B("live", "Run", "Live")}${B("acq", "Cap.", "Acquire")}${B("screen", "Screen", "Screen")}</div></div>`,
    },
    zeiss: {
      info: () => `<div><div class="ttl">Status</div><div class="kv"><span>EHT</span>${V("ht")}</div><div class="kv"><span>Vac Status</span>${V("vac")}</div></div>`,
      beam: () => `<div><div class="ttl">Gun / Beam</div><div class="pair">${B("beam", "Beam On", "Beam on")}${B("valve", "Column Valves", "Column valve")}</div></div>`,
      mode: () => `<div><div class="ttl">Mode</div><div class="pair">${B("img", "Image")}${B("diff", "Diffraction")}${B("tem", "TEM")}${B("stem", "STEM")}</div></div>`,
      mag: () => `<div><div class="ttl">Magnification</div><div class="kv"><span>Mag =</span>${V("mag")}</div><div class="pair">${B("magDn", "&minus; Mag", "Magnification down")}${B("magUp", "+ Mag", "Magnification up")}</div></div>`,
      focus: () => `<div><div class="ttl">Focus</div><div class="kv"><span>Defocus =</span>${V("focus")}</div><div class="pair">${B("fDn", "&minus; Focus", "Focus down")}${B("fUp", "+ Focus", "Focus up")}${B("fStd", "Reset", "Standard focus")}</div></div>`,
      illum: () => `<div><div class="ttl">Illumination</div><div class="kv"><span>Spot =</span>${V("spot")}</div><div class="pair">${B("spotDn", "&minus; Spot", "Spot size down")}${B("spotUp", "+ Spot", "Spot size up")}</div><div class="kv"><span>Illumination =</span>${V("bright")}</div><div class="pair">${B("brDn", "&minus; Illum.", "Smaller beam")}${B("brUp", "+ Illum.", "Larger beam")}</div></div>`,
      stage: () => `<div><div class="ttl">Stage</div><div class="kv"><span>Stage at</span>${V("stage")}</div>${GO}</div>`,
      camera: () => `<div><div class="ttl">Acquisition</div><div class="pair">${B("live", "Live")}${B("acq", "Acquire")}</div></div>`,
    },
    tfs: {
      info: () => `<div>${T("info", "Vacuum / HT")}<div class="kv"><span>High tension</span>${V("ht")}</div><div class="kv"><span>Vacuum</span>${V("vac")}</div></div>`,
      beam: () => `<div>${T("beam", "Beam Settings")}<div class="pair">${B("beam", "Beam", "Beam on")}${B("valve", "Col. Valves Closed", "Column valves")}</div></div>`,
      mode: () => `<div>${T("mode", "Mode")}<div class="pair">${B("img", "Imaging")}${B("diff", "Diffraction")}${B("tem", "TEM")}${B("stem", "STEM")}</div></div>`,
      mag: () => `<div>${T("mag", "Magnification")}<div class="ctl">${B("magDn", "&lt;", "Magnification down")}${V("mag")}${B("magUp", "&gt;", "Magnification up")}</div></div>`,
      focus: () => `<div>${T("focus", "Focus")}<div class="ctl">${B("fDn", "&lt;", "Focus down")}${V("focus")}${B("fUp", "&gt;", "Focus up")}</div><div class="pair">${B("fStd", "Eucentric Focus", "Standard focus")}</div></div>`,
      illum: () => `<div>${T("illum", "Intensity / Spot size")}<div class="kv"><span>Spot size</span>${V("spot")}</div><div class="pair">${B("spotDn", "Spot &lt;", "Spot size down")}${B("spotUp", "Spot &gt;", "Spot size up")}</div><div class="kv"><span>Intensity</span>${V("bright")}</div><div class="pair">${B("brDn", "Int. &lt;", "Smaller beam")}${B("brUp", "Int. &gt;", "Larger beam")}</div></div>`,
      stage: () => `<div>${T("stage", "Stage")}<div class="kv"><span>Position</span>${V("stage")}</div>${GO}${PAD}</div>`,
      camera: () => `<div>${T("camera", "Camera")}<div class="pair">${B("live", "Search")}${B("acq", "Acquire")}</div></div>`,
    },
  };
  const LOOK_NAMES = {jeol: "JEOL-like", hitachi: "Hitachi-like", zeiss: "Zeiss-like", tfs: "Thermo-like"};
  const GROUP_IDS = ["info", "beam", "mode", "mag", "focus", "illum", "stage", "camera"];

  window.UI_SPEC = {
    key: "temTwinLayout", css: "uikit.css",
    layouts: [["twin", "TEM Twin"]].concat(Object.entries(LOOK_NAMES)).concat([["random", "Random"]]),
    looks: Object.keys(LOOK_NAMES),
    groups: [{id: "info", title: "Status", docked: true}, {id: "beam", title: "Beam"}, {id: "mode", title: "Mode"},
             {id: "mag", title: "Magnification"}, {id: "focus", title: "Focus"}, {id: "illum", title: "Illumination"},
             {id: "stage", title: "Stage"}, {id: "camera", title: "Camera"}],
    panels: PANELS,
    plans: {jeol: {side: "left"}, hitachi: {side: "left", bar: true},
            zeiss: {side: "right", order: ["mag", "focus", "illum", "mode", "beam", "camera", "stage", "info"], bar: true},
            tfs: {side: "left", order: ["info", "beam", "illum", "mag", "focus", "stage", "mode", "camera"]}},
    colHead: {tfs: () => `<div class="ux-worksets" aria-label="Worksets"><span>Setup</span><span>Search</span><span>Imaging</span></div>`},
    bars: {
      hitachi: () => `<div>${B("screen", "SCRN", "Screen")}${B("img", "ZM1", "Zoom")}${B("magDn", "LMag", "Magnification down")}${B("live", "RUN", "Live")}${B("fStd", "AF", "Standard focus")}${B("acq", "SAVE", "Acquire")}</div>`,
      zeiss: () => `<div><span>Mag = ${V("mag")}</span><span>EHT = ${V("ht")}</span><span>Stage = ${V("stage")}</span><span>Vac = ${V("vac")}</span>${B("beam", "Beam", "Beam on")}${B("valve", "Valves", "Column valve")}</div>`,
    },
    extras: {
      zeiss: () => `<div role="toolbar" aria-label="Toolbar">${B("magDn", "Mag&minus;", "Magnification down")}${B("magUp", "Mag+", "Magnification up")}${B("fStd", "Foc", "Standard focus")}${B("live", "Live")}${B("acq", "Grab", "Acquire")}</div>`,
      tfs: () => `<div><span>Pop-up panel</span><select data-popup aria-label="Pop-up panel"><option value="">- None -</option>${["beam", "mag", "focus", "illum", "stage", "camera"].map(g => `<option value="${g}">${{beam: "Beam Settings", mag: "Magnification", focus: "Focus", illum: "Intensity", stage: "Stage", camera: "Camera"}[g]}</option>`).join("")}</select></div>`,
    },
    beamMenu: "Beam",
    beamItems: [["Beam on / off", "beam"], ["Column valves open / close", "valve"], ["Standard focus", "fStd"], ["Acquire image", "acq"]],
    act: Object.assign({
      magDn: () => press("magDown"), magUp: () => press("magUp"),
      fDn: () => focusStep(-1), fUp: () => focusStep(1), fStd: () => press("stdFocus"),
      spotDn: () => stepSelect("spot", -1), spotUp: () => stepSelect("spot", +1),
      brDn: () => beamSize(-1), brUp: () => beamSize(+1),
      img: () => press("modeImg"), diff: () => press("modeDiff"), tem: () => press("stemOff"), stem: () => press("stemOn"),
      beam: () => press("beamBtn"), valve: () => press("valveBtn"),
      acq: () => press($("camAcq") ? "camAcq" : "acqBtn"), live: () => press("camSearch"), screen: () => press("scrIn"),
      stL: () => stageNudge(-1, 0), stR: () => stageNudge(1, 0), stU: () => stageNudge(0, 1), stD: () => stageNudge(0, -1),
      stHome: () => stageGoto(0, 0),
      stageGo: panel => stageGoto(num(panel, "x"), num(panel, "y")),
    }, Object.fromEntries(GROUP_IDS.map(g => ["flap:" + g, () => {     // flap-out: the group as a floating panel
      const w = document.querySelector(`.ux-float[data-group="${g}"]`);
      if (w && !w.hidden) { w.hidden = true; return; }
      const m = document.querySelector(`#uxMenu [data-menu="open:${g}"]`); if (m) m.click(); }]))),
    values: () => ({ht: text("ht"), vac: text("vacState"), mag: magText(), focus: text("focusVal"), spot: text("spot"),
                     spotS: "Spot " + text("spot"), bright: text("brightVal"), stage: text("stageVal"),
                     mode: pressed("modeDiff") ? "DIFF" : "MAG"}),
    states: () => ({beam: pressed("beamBtn"), valve: valveOpen(), img: pressed("modeImg"), diff: pressed("modeDiff")}),
    neutral: () => {                                       // no instrument or product names in the vendor-like layouts
      const h1 = document.querySelector(".top h1"); if (h1) h1.textContent = "TEM twin";
      if (!new URLSearchParams(location.search).get("title")) document.title = "TEM twin";
    },
    onRefresh: v => {
      const h1 = document.querySelector(".top h1"); if (h1 && h1.textContent !== "TEM twin") h1.textContent = "TEM twin";
      const sub = document.querySelector(".top .sub"), st = (v.ht ? v.ht + " TEM" : "TEM");
      if (sub && sub.textContent !== st) sub.textContent = st;
      document.querySelectorAll(".ux-float .ttl .flap").forEach(f => f.hidden = true);
      document.querySelectorAll('.v-tfs [data-act="valve"]').forEach(b => { const t = valveOpen() ? "Col. Valves Open" : "Col. Valves Closed"; if (b.textContent !== t) b.textContent = t; });
      const m = /x\s*(-?[\d.]+)\s*(nm|µm|um)\s*y\s*(-?[\d.]+)\s*(nm|µm|um)/i.exec(v.stage || "");
      if (m) document.querySelectorAll("[data-dot]").forEach(d => {
        const xs = +m[1] * (/nm/.test(m[2]) ? 1e-3 : 1), ys = +m[3] * (/nm/.test(m[4]) ? 1e-3 : 1);
        d.style.left = (50 + Math.max(-48, Math.min(48, xs * 2.5))) + "%"; d.style.top = (50 - Math.max(-48, Math.min(48, ys * 2.5))) + "%";
      });
      if (document.title !== "TEM twin" && !new URLSearchParams(location.search).get("title")) document.title = "TEM twin";
    },
  };
  // the stage map: a click moves the stage there (the map spans ±20 µm)
  document.addEventListener("click", e => {
    const mp = e.target.closest && e.target.closest("[data-map]");
    if (!mp) return;
    const r = mp.getBoundingClientRect();
    stageGoto(((e.clientX - r.left) / r.width - 0.5) * 40, -((e.clientY - r.top) / r.height - 0.5) * 40);
  });
})();
