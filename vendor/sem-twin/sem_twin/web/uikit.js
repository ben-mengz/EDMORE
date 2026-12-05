/* uikit.js: vendor-like UI layouts for EDMORE's twin pages (the same file serves the TEM and the SEM twin).

   A page defines window.UI_SPEC (its control groups, the looks of each group, its actions and read-outs) and loads
   this file. The page then offers:

     ?skin=<layout>   twin (the page's own controls) | the vendor-like looks of the page | random
                      (the panels of the vendor-like looks mixed: look per group, order, side, bars; &seed=N)
     ?float=1         level 2: some control groups are not docked but are floating windows; some of these are
                      open at random places, covering other controls, and the others are opened from the menu
                      (View > ...). Floating windows are moved by their title bar and closed with x.
     ?minsize=WxH     the page keeps at least this size, so a smaller window has to be scrolled
     ?title=...       window title

   In the vendor-like layouts the page's own tab controls are hidden (Window > Expert tabs shows them again); the
   panels press the page's own controls, so the API, the twin and the tests see the same microscope. No instrument
   model is named. A pull-down in the page header switches the layout (remembered in this browser). */
(function () {
  const SPEC = window.UI_SPEC;
  if (!SPEC) return;
  const q = new URLSearchParams(location.search + "&" + location.hash.replace(/^#/, ""));
  let stored = null;
  try { stored = localStorage.getItem(SPEC.key); } catch (e) { /* storage unavailable */ }
  const skin = ((q.get("skin") || stored || "twin") + "").toLowerCase();
  const level2 = /^(1|true|yes|2)$/i.test(q.get("float") || "");
  const minsize = q.get("minsize");
  if (minsize) {
    const [w, h] = minsize.toLowerCase().split("x").map(Number);
    const st = document.createElement("style");
    st.textContent = `html,body{min-width:${w || 0}px;min-height:${h || 0}px}body{overflow:auto}`;
    document.head.appendChild(st);
  }
  const css = document.createElement("link");
  css.rel = "stylesheet"; css.href = SPEC.css || "uikit.css";
  document.head.appendChild(css);

  const LOOKS = SPEC.looks;                                     // vendor-like looks of this page
  const GROUPS = SPEC.groups.map(g => g.id);
  const gname = id => (SPEC.groups.find(g => g.id === id) || {}).title || id;
  function rng(seed) {                                          // mulberry32
    let a = seed >>> 0;
    return () => { a |= 0; a = a + 0x6D2B79F5 | 0; let t = Math.imul(a ^ a >>> 15, 1 | a);
      t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t; return ((t ^ t >>> 14) >>> 0) / 4294967296; };
  }
  const seed = Number(q.get("seed") || Math.floor(Math.random() * 1e9));
  const R = rng(seed);
  const pick = a => a[Math.floor(R() * a.length)];
  const shuffle = a => { a = a.slice(); for (let i = a.length - 1; i > 0; i--) { const j = Math.floor(R() * (i + 1)); [a[i], a[j]] = [a[j], a[i]]; } return a; };

  function plan() {
    if (skin === "random") {
      return {look: null, side: R() < 0.5 ? "left" : "right", groups: shuffle(GROUPS).map(g => [pick(LOOKS), g]),
              bar: pick([null].concat(LOOKS.filter(l => SPEC.bars && SPEC.bars[l]))), menu: pick(LOOKS),
              extra: pick(LOOKS.filter(l => SPEC.extras && SPEC.extras[l]).concat([null]))};
    }
    const p = SPEC.plans[skin];
    return {look: skin, side: p.side, groups: (p.order || GROUPS).map(g => [skin, g]), bar: p.bar ? skin : null,
            menu: skin, extra: SPEC.extras && SPEC.extras[skin] ? skin : null};
  }

  // ------------------------------------------------------------------ actions and read-outs
  function act(name, el) {
    const f = SPEC.act[name];
    if (f) f(el ? el.closest(".ux, .ux-float, .ux-bar, .ux-extra") : null, el);
  }
  const html = s => { const d = document.createElement("div"); d.innerHTML = s.trim(); return d.firstElementChild; };
  function panel(look, g) {
    const el = html(SPEC.panels[look][g]());
    el.classList.add("ux", "v-" + look, "g-" + g);
    el.dataset.group = g;
    return el;
  }

  // ------------------------------------------------------------------ floating windows
  let zTop = 60;
  function floating(look, g, x, y) {
    let w = document.querySelector(`.ux-float[data-group="${g}"]`);
    if (w) { w.hidden = false; w.style.zIndex = ++zTop; return w; }
    w = document.createElement("div");
    w.className = "ux-float v-" + look; w.dataset.group = g;
    w.setAttribute("role", "dialog"); w.setAttribute("aria-label", gname(g));
    w.innerHTML = `<div class="ux-ftitle"><span>${gname(g)}</span><button class="ux-fclose" aria-label="Close ${gname(g)}">&#10005;</button></div>`;
    const body = panel(look, g); body.classList.add("ux-fbody");
    w.appendChild(body);
    w.style.left = x + "px"; w.style.top = y + "px"; w.style.zIndex = ++zTop;
    document.body.appendChild(w);
    const t = w.querySelector(".ux-ftitle");
    let d = null;
    t.addEventListener("pointerdown", e => { if (e.target.closest(".ux-fclose")) return;
      d = [e.clientX - w.offsetLeft, e.clientY - w.offsetTop]; t.setPointerCapture(e.pointerId); w.style.zIndex = ++zTop; e.preventDefault(); });
    t.addEventListener("pointermove", e => { if (!d) return;
      w.style.left = Math.max(-w.offsetWidth + 40, Math.min(innerWidth - 40, e.clientX - d[0])) + "px";
      w.style.top = Math.max(0, Math.min(innerHeight - 24, e.clientY - d[1])) + "px"; });
    ["pointerup", "pointercancel"].forEach(ev => t.addEventListener(ev, () => d = null));
    w.addEventListener("pointerdown", () => { w.style.zIndex = ++zTop; });
    w.querySelector(".ux-fclose").onclick = () => { w.hidden = true; };
    refresh();
    return w;
  }

  // ------------------------------------------------------------------ classic menu bar
  function menubar(look, floatLooks) {
    const bar = document.createElement("nav");
    bar.className = "ux-menubar v-" + look; bar.id = "uxMenu"; bar.setAttribute("aria-label", "Menu bar");
    const menus = [["File", [["Save image…", "acq"]]],
                   ["View", SPEC.groups.map(g => [gname(g.id) + " panel", "open:" + g.id])],
                   [SPEC.beamMenu || "Beam", (SPEC.beamItems || [])],
                   ["Window", [["Close floating panels", "closeAll"], ["Arrange floating panels", "cascade"], ["Expert tabs (twin page)", "expert"]]],
                   ["Help", [["About this layout", "about"]]]];
    for (const [name, items] of menus) {
      const m = document.createElement("div"); m.className = "ux-menu";
      m.innerHTML = `<button class="ux-mtop" aria-haspopup="true">${name}</button><div class="ux-mlist" role="menu" hidden>` +
        items.map(([t, a]) => `<button role="menuitem" data-menu="${a}">${t}</button>`).join("") + "</div>";
      bar.appendChild(m);
    }
    bar.addEventListener("click", e => {
      const top = e.target.closest(".ux-mtop");
      const list = top && top.nextElementSibling;
      document.querySelectorAll(".ux-mlist").forEach(l => { if (l !== list) l.hidden = true; });
      if (list) { list.hidden = !list.hidden; return; }
      const it = e.target.closest("[data-menu]");
      if (!it) return;
      it.parentElement.hidden = true;
      const a = it.dataset.menu;
      if (a.startsWith("open:")) { const g = a.slice(5); const r = bar.getBoundingClientRect();
        floating(floatLooks[g] || look, g, 120 + 30 * (zTop % 8), r.bottom + 20 + 24 * (zTop % 8)); }
      else if (a === "closeAll") document.querySelectorAll(".ux-float").forEach(w => w.hidden = true);
      else if (a === "cascade") [...document.querySelectorAll(".ux-float:not([hidden])")].forEach((w, i) => {
        w.style.left = (60 + 34 * i) + "px"; w.style.top = (70 + 34 * i) + "px"; w.style.zIndex = ++zTop; });
      else if (a === "expert") document.documentElement.classList.toggle("ux-expert");
      else if (a === "about") alertBox(`UI layout: ${(SPEC.layouts.find(l => l[0] === skin) || [0, skin])[1]}` + (level2 ? ", floating panels" : ""));
      else act(a, it);
    });
    document.addEventListener("pointerdown", e => { if (!e.target.closest(".ux-menubar")) document.querySelectorAll(".ux-mlist").forEach(l => l.hidden = true); });
    return bar;
  }
  function alertBox(t) {                                         // no browser dialogs (they block automation)
    const b = html(`<div class="ux-float ux-about" role="dialog"><div class="ux-ftitle"><span>About</span><button class="ux-fclose" aria-label="Close">&#10005;</button></div><div class="ux-fbody">${t}</div></div>`);
    b.style.left = "200px"; b.style.top = "120px"; b.style.zIndex = ++zTop;
    b.querySelector(".ux-fclose").onclick = () => b.remove();
    document.body.appendChild(b);
  }

  // ------------------------------------------------------------------ build
  function build() {
    const head = document.querySelector(SPEC.header || ".top");
    const sel = document.createElement("select");
    sel.id = "uiLayout"; sel.setAttribute("aria-label", "UI layout"); sel.title = "UI layout of this page";
    sel.innerHTML = SPEC.layouts.map(([v, n]) => `<option value="${v}"${v === skin ? " selected" : ""}>UI layout: ${n}</option>`).join("");
    sel.onchange = () => { try { localStorage.setItem(SPEC.key, sel.value); } catch (e) { /* ignore */ }
      const u = new URL(location.href); u.searchParams.set("skin", sel.value); location.href = u.toString(); };
    if (head) head.appendChild(sel);
    if (skin === "twin" || !(skin === "random" || SPEC.plans[skin])) return;
    const root = document.documentElement;
    root.classList.add("ux-on", "skin-" + skin, "ux-skin-" + (skin === "random" ? "random" : skin));
    if (SPEC.neutral) SPEC.neutral();
    const p = plan();
    // level 2: some groups float instead of being docked
    let floatGroups = [];
    if (level2) floatGroups = shuffle(SPEC.groups.filter(g => !g.docked).map(g => g.id)).slice(0, SPEC.nFloat || 3);
    const floatLooks = {};
    for (const [l, g] of p.groups) floatLooks[g] = l;
    const col = document.createElement("aside");
    col.id = "uxCol"; col.className = "ux-col ux-" + p.side + (p.look ? " v-" + p.look : " ux-mixed");
    col.setAttribute("aria-label", "Microscope control panel");
    if (SPEC.colHead && SPEC.colHead[p.look]) col.appendChild(html(SPEC.colHead[p.look]()));
    for (const [l, g] of p.groups) if (!floatGroups.includes(g)) col.appendChild(panel(l, g));
    document.body.prepend(col);
    root.classList.add("ux-side-" + p.side);
    const mb = menubar(p.menu, floatLooks);
    document.body.prepend(mb);
    if (p.bar) {
      const bar = html(SPEC.bars[p.bar]());
      bar.id = "uxBar"; bar.classList.add("ux-bar", "v-" + p.bar);
      document.body.appendChild(bar);
      root.classList.add("ux-bar-on");
    }
    if (p.extra) {
      const ex = html(SPEC.extras[p.extra]());
      ex.id = "uxExtra"; ex.classList.add("ux-extra", "v-" + p.extra);
      document.body.appendChild(ex);
    }
    document.addEventListener("click", e => {
      const b = e.target.closest("[data-act]");
      if (b && b.closest(".ux, .ux-float, .ux-bar, .ux-extra")) { e.preventDefault(); act(b.dataset.act, b); }
    });
    document.addEventListener("change", e => {                // pop-up panel selector (a list box that opens a panel)
      const s = e.target.closest && e.target.closest("select[data-popup]");
      if (!s || !s.value) return;
      floating(floatLooks[s.value] || p.extra || p.menu, s.value, innerWidth - 330, Math.max(40, innerHeight - 420));
      s.value = "";
    });
    document.addEventListener("keydown", e => {
      if (e.key === "Enter" && e.target.matches && e.target.matches("[data-enter]")) { e.preventDefault(); act(e.target.dataset.enter, e.target); }
    });
    // floating windows of level 2: about two thirds open at random places that cover other controls
    const W = innerWidth, H = innerHeight;
    floatGroups.forEach((g, i) => {
      if (i === floatGroups.length - 1 && floatGroups.length > 1) return;     // the last one: open it from the menu
      const nearCol = R() < 0.6;
      const x = nearCol ? (p.side === "left" ? 10 + R() * 200 : W - 420 + R() * 200) : 320 + R() * Math.max(50, W - 950);
      floating(floatLooks[g], g, Math.round(x), Math.round(60 + R() * Math.max(50, H * 0.6)));
    });
  }

  function refresh() {
    if (skin === "twin") return;
    const v = SPEC.values();
    document.querySelectorAll(".ux [data-val], .ux-bar [data-val], .ux-extra [data-val], .ux-float [data-val]").forEach(e => {
      const t = v[e.dataset.val] == null ? "" : String(v[e.dataset.val]); if (e.textContent !== t) e.textContent = t; });
    const st = SPEC.states ? SPEC.states() : {};
    for (const [a, on] of Object.entries(st))
      document.querySelectorAll(`[data-act="${a}"]`).forEach(b => b.classList.toggle("on", !!on));
    if (SPEC.onRefresh) SPEC.onRefresh(v);
    if (q.get("title")) document.title = q.get("title");
  }

  const start = () => { build(); refresh(); setInterval(refresh, 300); };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
  window.UIKIT = {skin, level2, seed};
})();
