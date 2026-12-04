/* Page options read from the address (query or hash), for every skin:

     ?skin=f200          TEM Center-like look: dark window, TEM STATUS column, blue arrow buttons (skin-f200.css)
     ?minsize=2400x1500  the page keeps at least this size (px), so that a smaller window has to be scrolled
     ?title=...          window title

   The skin only adds a status column whose buttons press the twin's own controls; nothing else changes. */
(function () {
  const q = new URLSearchParams(location.search + "&" + location.hash.replace(/^#/, ""));
  const skin = (q.get("skin") || "").toLowerCase();
  const minsize = q.get("minsize");
  if (minsize) {
    const [w, h] = minsize.toLowerCase().split("x").map(Number);
    const st = document.createElement("style");
    st.textContent = `html,body{min-width:${w || 0}px;min-height:${h || 0}px}body{overflow:auto}`;
    document.head.appendChild(st);
  }
  if (q.get("title")) document.title = q.get("title");
  if (skin !== "f200") return;

  document.documentElement.classList.add("skin-f200");
  const css = document.createElement("link");
  css.rel = "stylesheet"; css.href = "skin-f200.css";
  document.head.appendChild(css);
  if (!q.get("title")) document.title = "TEM Center - JEM-F200 (digital twin)";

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

  function build() {
    const h1 = document.querySelector(".top h1"); if (h1) h1.textContent = "TEM Center";
    const sub = document.querySelector(".top .sub"); if (sub) sub.textContent = "JEM-F200 · digital twin · TEM STATUS on the left";
    const p = document.createElement("aside");
    p.id = "f2Status"; p.setAttribute("aria-label", "TEM STATUS");
    p.innerHTML = `
      <div class="f2title"><span>Detector/Aperture</span><span>TEM STATUS</span></div>
      <div class="f2row"><span class="f2lab">Operation</span><div class="f2pair"><button id="f2OpTem">TEM</button><button id="f2OpScan">Scanning</button></div></div>
      <div class="f2row"><span class="f2lab">Spot</span><div class="f2ctl"><button id="f2SpotDn" aria-label="Spot size down">&#9664;</button><div class="f2val" id="f2Spot"></div><button id="f2SpotUp" aria-label="Spot size up">&#9654;</button></div></div>
      <div class="f2row"><span class="f2lab">Brightness</span><div class="f2ctl"><button id="f2BrDn" aria-label="Brightness: smaller beam">&#9664;</button><div class="f2val" id="f2Br"></div><button id="f2BrUp" aria-label="Brightness: larger beam">&#9654;</button></div></div>
      <div class="f2row"><span class="f2lab">Image Forming</span><div class="f2pair"><button id="f2Mag">MAG</button><button id="f2Diff">DIFF</button></div></div>
      <div class="f2col" aria-hidden="true"></div>
      <div class="f2row"><span class="f2lab">Defocus</span><div class="f2ctl"><button id="f2FDn" aria-label="Defocus down">&#9664;</button><div class="f2val" id="f2Focus"></div><button id="f2FUp" aria-label="Defocus up">&#9654;</button></div></div>
      <div class="f2row"><span></span><button id="f2Std">STD Focus</button></div>
      <div class="f2row"><span class="f2lab">Magnification</span><div class="f2ctl"><button id="f2MagDn" aria-label="Magnification down">&#9664;</button><div class="f2val f2big" id="f2MagVal"></div><button id="f2MagUp" aria-label="Magnification up">&#9654;</button></div></div>
      <div class="f2row"><span class="f2lab">HT</span><div class="f2val" id="f2Ht"></div></div>
      <div class="f2row"><span class="f2lab">Beam</span><div class="f2pair"><button id="f2BeamOn">ON</button><button id="f2Valve">Beam Valve</button></div></div>
      <div class="f2row"><span class="f2lab">Vacuum</span><div class="f2vac" id="f2Vac"></div></div>
      <div class="f2sec"><div class="f2h">Stage Control</div><div class="f2val" id="f2Stage"></div></div>
      <div class="f2sec"><div class="f2h">Camera Control</div><div class="f2pair"><button id="f2Acq">&#9654; Acquire</button><button id="f2Live">Live</button></div></div>
      <div class="f2brand">JEM-F200</div>`;
    document.body.prepend(p);
    const on = (id, f) => $(id).addEventListener("click", f);
    on("f2OpTem", () => press("stemOff")); on("f2OpScan", () => press("stemOn"));
    on("f2SpotDn", () => stepSelect("spot", -1)); on("f2SpotUp", () => stepSelect("spot", +1));
    on("f2BrDn", () => stepRange("bright", -25)); on("f2BrUp", () => stepRange("bright", +25));
    on("f2Mag", () => press("modeImg")); on("f2Diff", () => press("modeDiff"));
    on("f2FDn", () => press("fDown")); on("f2FUp", () => press("fUp")); on("f2Std", () => press("stdFocus"));
    on("f2MagDn", () => press("magDown")); on("f2MagUp", () => press("magUp"));
    on("f2BeamOn", () => press("beamBtn")); on("f2Valve", () => press("valveBtn"));
    on("f2Acq", () => press($("camAcq") ? "camAcq" : "acqBtn")); on("f2Live", () => press("camSearch"));
  }

  function refresh() {
    const set = (id, v) => { const e = $(id); if (e && e.textContent !== v) e.textContent = v; };
    set("f2Spot", text("spot")); set("f2Br", text("brightVal")); set("f2Focus", text("focusVal"));
    const mv = text("mag"); set("f2MagVal", mv ? (mv.split(/[·(]/)[0].trim()) : text("magInfo")); set("f2Ht", text("ht"));
    const h1 = document.querySelector(".top h1"); if (h1 && h1.textContent !== "TEM Center") h1.textContent = "TEM Center";
    set("f2Vac", text("vacState")); set("f2Stage", text("stageVal"));
    const vs = text("valveState") || text("valveBtn");
    set("f2Valve", "Beam Valve: " + (/open/i.test(vs) ? "OPEN" : "CLOSED"));
    $("f2Valve").classList.toggle("on", /open/i.test(vs));
    const beam = $("beamBtn"); $("f2BeamOn").classList.toggle("on", beam && beam.getAttribute("aria-pressed") === "true");
    const img = $("modeImg"); const diff = $("modeDiff");
    $("f2Mag").classList.toggle("on", img && img.getAttribute("aria-pressed") === "true");
    $("f2Diff").classList.toggle("on", diff && diff.getAttribute("aria-pressed") === "true");
  }

  const start = () => { build(); refresh(); setInterval(refresh, 300); };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
})();
