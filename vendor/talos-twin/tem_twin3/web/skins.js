/* UI layouts of the TEM twin page: the same microscope and the same controls, in different looks and places.

     ?skin=twin      the twin's own page (default)
     ?skin=jeol      JEOL-like: dark window, a status column on the left with blue arrow buttons
     ?skin=hitachi   Hitachi-like: light-blue Windows-style system panel on the left (green-on-navy read-out,
                     HV / column mode / stage / camera groups) and a function-key bar at the bottom
     ?skin=zeiss     Zeiss-like: grey control panel on the right and a data-zone status bar at the bottom
     ?skin=random    the panels of the three looks mixed: each group in a random look, order and side
                     (&seed=N makes it reproducible)
     ?minsize=WxH    the page keeps at least this size, so a smaller window has to be scrolled
     ?title=...      window title

   A pull-down in the page header switches the layout (remembered in this browser). Every button of a layout presses
   the twin's own control, so the API, the twin and the tests see exactly the same microscope. */
(function () {
  const q = new URLSearchParams(location.search + "&" + location.hash.replace(/^#/, ""));
  const LAYOUTS = [["twin", "TEM Twin"], ["jeol", "JEOL-like"], ["hitachi", "Hitachi-like"], ["zeiss", "Zeiss-like"], ["random", "Random"]];
  let stored = null;
  try { stored = localStorage.getItem("temTwinLayout"); } catch (e) { /* storage unavailable */ }
  const skin = ((q.get("skin") || stored || "twin") + "").toLowerCase();
  const minsize = q.get("minsize");
  if (minsize) {
    const [w, h] = minsize.toLowerCase().split("x").map(Number);
    const st = document.createElement("style");
    st.textContent = `html,body{min-width:${w || 0}px;min-height:${h || 0}px}body{overflow:auto}`;
    document.head.appendChild(st);
  }
  const css = document.createElement("link");
  css.rel = "stylesheet"; css.href = "skins.css";
  document.head.appendChild(css);

  // ------------------------------------------------------------------ the twin's own controls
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
  const ACT = {
    magDn: () => press("magDown"), magUp: () => press("magUp"),
    fDn: () => press("fDown"), fUp: () => press("fUp"), fStd: () => press("stdFocus"),
    spotDn: () => stepSelect("spot", -1), spotUp: () => stepSelect("spot", +1),
    brDn: () => stepRange("bright", -25), brUp: () => stepRange("bright", +25),
    img: () => press("modeImg"), diff: () => press("modeDiff"), tem: () => press("stemOff"), stem: () => press("stemOn"),
    beam: () => press("beamBtn"), valve: () => press("valveBtn"),
    acq: () => press($("camAcq") ? "camAcq" : "acqBtn"), live: () => press("camSearch"),
    screen: () => press("scrIn"),
  };

  // ------------------------------------------------------------------ panels: one group of controls, three looks
  const h = (html) => { const d = document.createElement("div"); d.innerHTML = html.trim(); return d.firstChild; };
  const B = (act, label, aria) => `<button data-act="${act}" aria-label="${aria || label.replace(/<[^>]+>/g, "")}">${label}</button>`;
  const V = (key, cls) => `<span class="v ${cls || ""}" data-val="${key}"></span>`;
  const L = "&#9664;", R = "&#9654;", U = "&#9650;", D = "&#9660;";
  const PANELS = {
    jeol: {
      info: () => `<div class="grp"><div class="ttl">Status</div>
        <div class="row"><span class="lab">HT</span>${V("ht", "box")}</div>
        <div class="row"><span class="lab">Vacuum</span>${V("vac", "ok")}</div></div>`,
      beam: () => `<div class="grp"><div class="ttl">Beam</div>
        <div class="row"><span class="lab">Beam</span><div class="pair">${B("beam", "ON", "Beam on")}${B("valve", "Beam Valve", "Beam valve")}</div></div></div>`,
      mode: () => `<div class="grp"><div class="row"><span class="lab">Operation</span><div class="pair">${B("tem", "TEM")}${B("stem", "Scanning")}</div></div>
        <div class="row"><span class="lab">Image Forming</span><div class="pair">${B("img", "MAG")}${B("diff", "DIFF")}</div></div></div>`,
      mag: () => `<div class="grp"><div class="row"><span class="lab">Magnification</span><div class="ctl">${B("magDn", L, "Magnification down")}${V("mag", "box big")}${B("magUp", R, "Magnification up")}</div></div></div>`,
      focus: () => `<div class="grp"><div class="row"><span class="lab">Defocus</span><div class="ctl">${B("fDn", L, "Defocus down")}${V("focus", "box")}${B("fUp", R, "Defocus up")}</div></div>
        <div class="row"><span></span>${B("fStd", "STD Focus", "Standard focus")}</div></div>`,
      illum: () => `<div class="grp"><div class="row"><span class="lab">Spot</span><div class="ctl">${B("spotDn", L, "Spot size down")}${V("spot", "box")}${B("spotUp", R, "Spot size up")}</div></div>
        <div class="row"><span class="lab">Brightness</span><div class="ctl">${B("brDn", L, "Smaller beam")}${V("bright", "box")}${B("brUp", R, "Larger beam")}</div></div></div>`,
      stage: () => `<div class="grp"><div class="ttl">Stage Control</div>${V("stage", "box")}</div>`,
      camera: () => `<div class="grp"><div class="ttl">Camera Control</div><div class="pair">${B("acq", R + " Acquire", "Acquire")}${B("live", "Live")}</div></div>`,
    },
    hitachi: {
      info: () => `<div class="grp navy"><div class="big">&#9679; ${V("mag", "g")}</div>
        <div class="g">${V("mode")}&nbsp;&nbsp;${V("spotS")}</div><div class="g">${V("ht")}&nbsp;&nbsp;${V("vac")}</div></div>`,
      beam: () => `<div class="grp"><div class="ttl">HV/Beam operation</div>
        <div class="row"><span class="lab">HV</span>${V("ht", "fld")}</div>
        <div class="row"><span class="lab">Beam</span>${B("beam", "On", "Beam on")}</div>
        <div class="row"><span class="lab">Column valve</span>${B("valve", "Open/Close", "Column valve")}</div></div>`,
      mode: () => `<div class="grp"><div class="ttl">Column mode operation</div><div class="pair">${B("img", "Zoom")}${B("diff", "Diff")}${B("stem", "Scan")}</div></div>`,
      mag: () => `<div class="grp"><div class="ttl">Magnification</div><div class="row">${V("mag", "fld")}${B("magUp", U, "Magnification up")}${B("magDn", D, "Magnification down")}</div></div>`,
      focus: () => `<div class="grp"><div class="ttl">Focus</div><div class="row">${V("focus", "fld")}${B("fUp", U, "Focus up")}${B("fDn", D, "Focus down")}${B("fStd", "Std", "Standard focus")}</div></div>`,
      illum: () => `<div class="grp"><div class="ttl">Brightness / Spot</div>
        <div class="row"><span class="lab">Brightness</span>${V("bright", "fld")}${B("brUp", U, "Larger beam")}${B("brDn", D, "Smaller beam")}</div>
        <div class="row"><span class="lab">Spot</span>${V("spot", "fld")}${B("spotUp", U, "Spot size up")}${B("spotDn", D, "Spot size down")}</div></div>`,
      stage: () => `<div class="grp"><div class="ttl">Stage operation</div><div class="map"><i data-dot></i></div>${V("stage", "fld")}</div>`,
      camera: () => `<div class="grp"><div class="ttl">Main camera</div><div class="pair">${B("live", "Run", "Live")}${B("acq", "Cap.", "Acquire")}${B("screen", "Screen", "Screen")}</div></div>`,
    },
    zeiss: {
      info: () => `<div class="grp"><div class="ttl">Status</div>
        <div class="kv"><span>EHT</span>${V("ht")}</div><div class="kv"><span>Vac Status</span>${V("vac")}</div></div>`,
      beam: () => `<div class="grp"><div class="ttl">Gun / Beam</div><div class="pair">${B("beam", "Beam On", "Beam on")}${B("valve", "Column Valves", "Column valve")}</div></div>`,
      mode: () => `<div class="grp"><div class="ttl">Mode</div><div class="pair">${B("img", "Image")}${B("diff", "Diffraction")}${B("tem", "TEM")}${B("stem", "STEM")}</div></div>`,
      mag: () => `<div class="grp"><div class="ttl">Magnification</div><div class="kv"><span>Mag =</span>${V("mag")}</div>
        <div class="pair">${B("magDn", "&minus; Mag", "Magnification down")}${B("magUp", "+ Mag", "Magnification up")}</div></div>`,
      focus: () => `<div class="grp"><div class="ttl">Focus</div><div class="kv"><span>Defocus =</span>${V("focus")}</div>
        <div class="pair">${B("fDn", "&minus; Focus", "Focus down")}${B("fUp", "+ Focus", "Focus up")}${B("fStd", "Reset", "Standard focus")}</div></div>`,
      illum: () => `<div class="grp"><div class="ttl">Illumination</div><div class="kv"><span>Spot =</span>${V("spot")}</div>
        <div class="pair">${B("spotDn", "&minus; Spot", "Spot size down")}${B("spotUp", "+ Spot", "Spot size up")}</div>
        <div class="kv"><span>Illumination =</span>${V("bright")}</div>
        <div class="pair">${B("brDn", "&minus; Illum.", "Smaller beam")}${B("brUp", "+ Illum.", "Larger beam")}</div></div>`,
      stage: () => `<div class="grp"><div class="ttl">Stage</div><div class="kv"><span>Stage at</span>${V("stage")}</div></div>`,
      camera: () => `<div class="grp"><div class="ttl">Acquisition</div><div class="pair">${B("live", "Live")}${B("acq", "Acquire")}</div></div>`,
    },
  };
  const GROUPS = ["info", "beam", "mode", "mag", "focus", "illum", "stage", "camera"];
  const VENDORS = ["jeol", "hitachi", "zeiss"];

  function rng(seed) {                                       // mulberry32
    let a = seed >>> 0;
    return () => { a |= 0; a = a + 0x6D2B79F5 | 0; let t = Math.imul(a ^ a >>> 15, 1 | a);
      t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t; return ((t ^ t >>> 14) >>> 0) / 4294967296; };
  }

  function plan() {
    if (skin === "jeol") return {side: "left", groups: GROUPS.map(g => ["jeol", g]), bar: null};
    if (skin === "hitachi") return {side: "left", groups: ["info", "beam", "mode", "mag", "focus", "illum", "stage", "camera"].map(g => ["hitachi", g]), bar: "hitachi"};
    if (skin === "zeiss") return {side: "right", groups: ["mag", "focus", "illum", "mode", "beam", "camera", "stage", "info"].map(g => ["zeiss", g]), bar: "zeiss"};
    const r = rng(Number(q.get("seed") || Math.floor(Math.random() * 1e9)));
    const gs = GROUPS.slice().sort(() => r() - 0.5);
    return {side: r() < 0.5 ? "left" : "right", groups: gs.map(g => [VENDORS[Math.floor(r() * 3)], g]),
            bar: [null, "hitachi", "zeiss"][Math.floor(r() * 3)]};
  }

  function values() {
    return {ht: text("ht"), vac: text("vacState"), mag: magText(), focus: text("focusVal"), spot: text("spot"),
            spotS: "Spot " + text("spot"), bright: text("brightVal"), stage: text("stageVal"),
            mode: pressed("modeDiff") ? "DIFF" : "MAG"};
  }

  function build() {
    const head = document.querySelector(".top");
    const sel = document.createElement("select");
    sel.id = "uiLayout"; sel.setAttribute("aria-label", "UI layout"); sel.title = "UI layout of this page";
    sel.innerHTML = LAYOUTS.map(([v, n]) => `<option value="${v}"${v === skin ? " selected" : ""}>UI layout: ${n}</option>`).join("");
    sel.onchange = () => { try { localStorage.setItem("temTwinLayout", sel.value); } catch (e) { /* ignore */ }
      const u = new URL(location.href); u.searchParams.set("skin", sel.value); location.href = u.toString(); };
    if (head) head.appendChild(sel);
    if (skin === "twin") return;
    document.documentElement.classList.add("skin-" + skin);
    const h1 = document.querySelector(".top h1"); if (h1) h1.textContent = "TEM twin";
    const sub = document.querySelector(".top .sub"); if (sub) sub.textContent = "";
    if (!q.get("title")) document.title = "TEM twin";
    const p = plan();
    const col = document.createElement("aside");
    col.id = "uxCol"; col.className = "ux-col ux-" + p.side; col.setAttribute("aria-label", "Microscope control panel");
    for (const [v, g] of p.groups) {
      const el = h(PANELS[v][g]());
      el.classList.add("ux", "v-" + v, "g-" + g);
      col.appendChild(el);
    }
    document.body.prepend(col);
    document.documentElement.classList.add("ux-side-" + p.side);
    if (p.bar) {
      const bar = document.createElement("div");
      bar.id = "uxBar"; bar.className = "ux-bar v-" + p.bar;
      bar.innerHTML = p.bar === "hitachi"
        ? B("screen", "SCRN", "Screen") + B("img", "ZM1", "Zoom") + B("magDn", "LMag", "Magnification down") + B("live", "RUN", "Live") + B("fStd", "AF", "Standard focus") + B("acq", "SAVE", "Acquire")
        : `<span>Mag = ${V("mag")}</span><span>EHT = ${V("ht")}</span><span>Stage = ${V("stage")}</span><span>Vac = ${V("vac")}</span>`;
      document.body.appendChild(bar);
      document.documentElement.classList.add("ux-bar-on");
    }
    document.addEventListener("click", e => {
      const b = e.target.closest("[data-act]");
      if (b && (b.closest("#uxCol") || b.closest("#uxBar"))) { e.preventDefault(); (ACT[b.dataset.act] || (() => {}))(); }
    });
  }

  function refresh() {
    if (skin === "twin") return;
    const v = values();
    document.querySelectorAll("[data-val]").forEach(e => { const t = v[e.dataset.val] || ""; if (e.textContent !== t) e.textContent = t; });
    const on = (act, state) => document.querySelectorAll(`[data-act="${act}"]`).forEach(b => b.classList.toggle("on", state));
    on("beam", pressed("beamBtn")); on("valve", valveOpen()); on("img", pressed("modeImg")); on("diff", pressed("modeDiff"));
    const h1 = document.querySelector(".top h1"); if (h1 && h1.textContent !== "TEM twin") h1.textContent = "TEM twin";
    const sub = document.querySelector(".top .sub"), st = (v.ht ? v.ht + " TEM" : "TEM");   // no instrument or product names
    if (sub && sub.textContent !== st) sub.textContent = st;
    if (!q.get("title") && document.title !== "TEM twin") document.title = "TEM twin";
    const m = /x\s*(-?[\d.]+)\s*(nm|µm|um).*?y\s*(-?[\d.]+)/i.exec(v.stage || "");
    document.querySelectorAll("[data-dot]").forEach(d => {
      if (!m) return; const s = /nm/.test(m[2]) ? 1e-3 : 1;
      d.style.left = (50 + Math.max(-48, Math.min(48, +m[1] * s / 20))) + "%"; d.style.top = (50 - Math.max(-48, Math.min(48, +m[3] * s / 20))) + "%";
    });
    if (q.get("title")) document.title = q.get("title");
  }

  const start = () => { build(); refresh(); setInterval(refresh, 300); };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
})();
