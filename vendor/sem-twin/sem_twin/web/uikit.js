/* uikit.js: vendor-like UI layouts for EDMORE's twin pages (the same file serves the TEM and the SEM twin).

   A page defines window.UI_SPEC (its control groups, the looks of each group, its actions and read-outs) and loads
   this file. The page then offers:

     ?skin=<layout>   twin (the page's own controls) | the vendor-like looks of the page | random
                      (the panels of the vendor-like looks mixed: look per group, order, side, bars; &seed=N)
     ?float=1         level 2: every control group is a floating window (none docked). Only a few open at the start
                      (SPEC.floatOpen, as many as fit in one column at the layout's side, where the docked column
                      would be), so the live view stays free; the image list opens at the other side. The others
                      open from the menu (View > ...). Floating windows are moved by their title bar, closed with x
                      and put back by Window > Arrange floating panels.
     ?minsize=WxH     the page keeps at least this size, so a smaller window has to be scrolled
     ?title=...       window title
     ?layoutmenu=0    no layout pull-down: the layout is chosen before the page opens (the desktop app does this)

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
  const cssReady = new Promise(r => { css.onload = css.onerror = r; });
  document.head.appendChild(css);

  const LOOKS = SPEC.looks;                                     // vendor-like looks of this page
  const GROUPS = SPEC.groups.map(g => g.id);
  const gname = (id, look) => (look && SPEC.titles && SPEC.titles[look] && SPEC.titles[look][id]) ||
                              (SPEC.groups.find(g => g.id === id) || {}).title || id;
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
    if (name.includes("+")) { name.split("+").forEach(n => act(n, el)); return; }   // several actions, for example open a panel and select in it
    if (name.startsWith("open:")) { openGroup(name.slice(5)); return; }
    if (name.startsWith("float:")) {                         // flap-out: the group as a floating window (again: closes it)
      const g = name.slice(6), w = document.querySelector(`.ux-float[data-group="${g}"]`);
      if (w && !w.hidden) { closeFloat(w); return; }
      const r = el && el.getBoundingClientRect ? el.getBoundingClientRect() : {right: 330, top: 80};
      if (skin === "random") {                               // Random: it floats out to a random place
        const top = ((document.getElementById("uxMenu") || document.body).getBoundingClientRect().bottom || 30) + 4;
        floating(lookOf[g] || menuLook, g, Math.round(R() * Math.max(0, innerWidth - 320)), Math.round(top + R() * Math.max(0, innerHeight - top - 300)));
        return;
      }
      floating(lookOf[g] || menuLook, g, Math.min(innerWidth - 300, r.right + 8), Math.max(30, r.top)); return; }
    if (name.startsWith("dialog:")) { pageDialog(name.slice(7)); return; }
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
  let zTop = 60, moved = false;
  // a group is shown once: while its floating window is open its docked panel is out of the column
  const dockedPanel = g => document.querySelector(`#uxCol > .ux[data-group="${g}"]`);
  // the top edge for floating windows: under the menu bar (a title bar under it could not be dragged)
  const menuBottom = () => { const m = document.getElementById("uxMenu"); return m ? Math.round(m.getBoundingClientRect().bottom) : 0; };
  function place(w, x, y) {
    w.style.left = Math.round(Math.max(0, Math.min(innerWidth - Math.min(w.offsetWidth || 290, innerWidth), x))) + "px";
    w.style.top = Math.round(Math.max(menuBottom() + 4, Math.min(innerHeight - 40, y))) + "px";
  }
  function closeFloat(w) {
    w.hidden = true;
    const d = dockedPanel(w.dataset.group); if (d) d.classList.remove("ux-out");
  }
  function floating(look, g, x, y) {
    let w = document.querySelector(`.ux-float[data-group="${g}"]`);
    const dp = dockedPanel(g); if (dp) dp.classList.add("ux-out");
    if (w) {
      if (w.hidden && x != null) { w.hidden = false; place(w, x, y); }  // reopened: where the caller puts it
      w.hidden = false; w.style.zIndex = ++zTop; return w; }
    w = document.createElement("div");
    w.className = "ux-float v-" + look; w.dataset.group = g;
    w.setAttribute("role", "dialog"); w.setAttribute("aria-label", gname(g, look));
    w.innerHTML = `<div class="ux-ftitle"><span>${gname(g, look)}</span><button class="ux-fclose" aria-label="Close ${gname(g, look)}">&#10005;</button></div>`;
    const body = panel(look, g); body.classList.add("ux-fbody");
    w.appendChild(body);
    w.style.zIndex = ++zTop;
    document.body.appendChild(w);
    place(w, x, y);
    const t = w.querySelector(".ux-ftitle");
    let d = null;
    t.addEventListener("pointerdown", e => { if (e.target.closest(".ux-fclose")) return;
      moved = true; d = [e.clientX - w.offsetLeft, e.clientY - w.offsetTop]; t.setPointerCapture(e.pointerId); w.style.zIndex = ++zTop; e.preventDefault(); });
    t.addEventListener("pointermove", e => { if (!d) return;
      w.style.left = Math.max(-w.offsetWidth + 40, Math.min(innerWidth - 40, e.clientX - d[0])) + "px";
      w.style.top = Math.max(menuBottom(), Math.min(innerHeight - 24, e.clientY - d[1])) + "px"; });
    ["pointerup", "pointercancel"].forEach(ev => t.addEventListener(ev, () => d = null));
    w.addEventListener("pointerdown", () => { w.style.zIndex = ++zTop; });
    w.querySelector(".ux-fclose").onclick = () => closeFloat(w);
    refresh();
    return w;
  }

  // ------------------------------------------------------------------ dialogs that show a part of the page itself
  // SPEC.dialogs: {id: {title, el (a CSS selector), file}}, listed in the menu SPEC.dialogsMenu (file: also under File).
  // The page's own element (for example the TEM twin's Specimen tab) is moved into a
  // floating window while it is open and put back when it is closed, so the layouts reach every control of it.
  function pageDialog(id) {
    const d = (SPEC.dialogs || {})[id];
    let w = document.querySelector(`.ux-float.ux-page[data-dialog="${id}"]`);
    if (w && !w.hidden) { w.style.zIndex = ++zTop; return; }
    const el = d && document.querySelector(d.el);
    if (!el) return;
    if (!w) {
      w = document.createElement("div");
      w.className = "ux-float ux-page"; w.dataset.dialog = id;
      w.setAttribute("role", "dialog"); w.setAttribute("aria-label", d.title);
      w.innerHTML = `<div class="ux-ftitle"><span>${d.title}</span><button class="ux-fclose" aria-label="Close ${d.title}">&#10005;</button></div><div class="ux-fbody"></div>`;
      w.style.left = "120px"; w.style.top = "60px";
      document.body.appendChild(w);
      const t = w.querySelector(".ux-ftitle");
      let g = null;
      t.addEventListener("pointerdown", e => { if (e.target.closest(".ux-fclose")) return;
        g = [e.clientX - w.offsetLeft, e.clientY - w.offsetTop]; t.setPointerCapture(e.pointerId); w.style.zIndex = ++zTop; e.preventDefault(); });
      t.addEventListener("pointermove", e => { if (!g) return;
        w.style.left = Math.max(-w.offsetWidth + 40, Math.min(innerWidth - 40, e.clientX - g[0])) + "px";
        w.style.top = Math.max(0, Math.min(innerHeight - 24, e.clientY - g[1])) + "px"; });
      ["pointerup", "pointercancel"].forEach(ev => t.addEventListener(ev, () => g = null));
      w.addEventListener("pointerdown", () => { w.style.zIndex = ++zTop; });
      w.querySelector(".ux-fclose").onclick = () => {          // back to its place in the page, as the page's tabs left it
        w.hidden = true;
        if (w.placeholder) { w.placeholder.replaceWith(el); w.placeholder = null; el.hidden = w.wasHidden; }
      };
    }
    w.placeholder = document.createComment("ux dialog " + id);
    w.wasHidden = el.hidden;
    el.replaceWith(w.placeholder);
    w.querySelector(".ux-fbody").appendChild(el);
    el.hidden = false;
    w.hidden = false; w.style.zIndex = ++zTop;
  }

  // ------------------------------------------------------------------ open a control group: show its docked panel
  // (SPEC.reveal can switch a workset to it), else open it as a floating window
  let menuLook = null, lookOf = {}, plan0 = null, floatOrder = [], floatOpen0 = [];
  function openGroup(g) {
    const docked = dockedPanel(g);
    if (docked && !docked.classList.contains("ux-out")) {
      if (docked.hidden && SPEC.reveal) SPEC.reveal(g);
      if (!docked.hidden) { docked.scrollIntoView({block: "nearest"}); docked.classList.remove("ux-flash"); void docked.offsetWidth; docked.classList.add("ux-flash"); return; }
    }
    const r = (document.getElementById("uxMenu") || document.body).getBoundingClientRect();
    if (skin === "random") {                               // Random: a floating panel opens at a random place (not on the image list)
      const acq = level2 && document.querySelector(".lv-acqwin:not([hidden])"), ar = acq && acq.getBoundingClientRect();
      const x0 = ar && ar.left < innerWidth / 2 ? ar.right + 4 : 0, x1 = (ar && ar.left >= innerWidth / 2 ? ar.left - 4 : innerWidth) - 294;
      floating(lookOf[g] || menuLook, g, Math.round(x0 + R() * Math.max(0, x1 - x0)), Math.round(r.bottom + R() * Math.max(0, innerHeight - r.bottom - 300)));
      return;
    }
    if (level2) { const [x, y] = freeSpot(g); floating(lookOf[g] || menuLook, g, x, y); return; }
    floating(lookOf[g] || menuLook, g, 120 + 30 * (zTop % 8), r.bottom + 20 + 24 * (zTop % 8));
  }
  // level 2: where a panel opened from the menu goes: in the first column of panels at the layout's side where it fits
  // below the open ones, else the next column inward (cascaded); never over the image list
  let opened = 0;
  function freeSpot(g) {
    const side = (plan0 || {}).side || "left", W = innerWidth, top = menuBottom() + 4;
    const bottom = innerHeight - (document.getElementById("uxBar") ? 44 : 4);
    const w = document.querySelector(`.ux-float[data-group="${g}"]`);
    let h = 300;
    if (w) { const was = w.hidden; w.style.visibility = "hidden"; w.hidden = false; h = w.offsetHeight; w.hidden = was; w.style.visibility = ""; }
    const acq = document.querySelector(".lv-acqwin:not([hidden])"), ar = acq && acq.getBoundingClientRect();
    const open = [...document.querySelectorAll(".ux-float:not([hidden]):not(.lv-acqwin):not(.ux-page):not(.ux-about)")].filter(e => e !== w).map(e => e.getBoundingClientRect());
    for (let c = 0; c < 4; c++) {
      const x = side === "right" ? Math.max(0, W - 294 - 4 - 296 * c) : 4 + 296 * c;
      if (ar && x < ar.right && x + 290 > ar.left) break;     // that column would be on the image list
      const inCol = open.filter(r => Math.abs(r.left - x) < 40);
      const y = inCol.length ? Math.max(...inCol.map(r => r.bottom)) + 4 : top;
      if (y + Math.min(h, bottom - top) <= bottom) return [x, y];
      if (c === 0) continue;
      const k = opened++ % 6; return [side === "right" ? x - 24 * k : x + 24 * k, top + 24 * k];
    }
    const k = opened++ % 6, x = side === "right" ? W - 294 - 300 - 24 * k : 300 + 24 * k;
    return [x, top + 24 * k];
  }

  // ------------------------------------------------------------------ classic menu bar
  // Random: the menus and what they open come from maker 1 (the plan's menu look); each item's name is the name
  // maker 2 gives the same command (drawn per item; maker 1's own name where maker 2 has none); the panel it opens is
  // drawn in the look of maker 3 (per panel, the plan's look for that group), and a floating one opens at a random
  // place. Makers 1, 2 and 3 are drawn independently and may coincide; the seed fixes all of it.
  function randomMenus(look, lookOfGroup) {
    const looks = SPEC.looks.filter(l => SPEC.menus[l]);
    const names = {};
    for (const l of looks) { names[l] = {}; for (const [, items] of SPEC.menus[l]()) for (const it of items) if (it !== "-" && !(it[1] in names[l])) names[l][it[1]] = it[0]; }
    const pick = () => looks[Math.floor(R() * looks.length)];
    const rename = it => { if (it === "-") return it; const b = pick(); return [names[b][it[1]] || it[0], it[1]]; };
    const view = ["View", SPEC.groups.map(g => [gname(g.id, pick()), "open:" + g.id])];
    const own = SPEC.menus[look] ? SPEC.menus[look]().filter(([n]) => n !== "View").map(([n, items]) => [n, items.map(rename)]) : [];
    const file = own.filter(([n]) => n === "File");
    return [...file, view, ...own.filter(([n]) => n !== "File")];
  }

  function menubar(look, floatLooks) {
    const bar = document.createElement("nav");
    bar.className = "ux-menubar v-" + look; bar.id = "uxMenu"; bar.setAttribute("aria-label", "Menu bar");
    const dialogs = Object.entries(SPEC.dialogs || {});
    const tools = dialogs.length ? [[SPEC.dialogsMenu || "Tools", dialogs.map(([id, d]) => [d.title + "…", "dialog:" + id])]] : [];
    const win = ["Window", [["Close floating panels", "closeAll"], ["Arrange floating panels", "cascade"], ["Expert tabs (twin page)", "expert"]]];
    const help = ["Help", [["About this layout", "about"]]];
    // SPEC.menus[look]: the maker's own menus ([name, [[label, action] | "-"]]); the twin's Tools, Window and Help follow
    // a maker menu with the same name as one of the twin's (Tools, Window) takes the twin's items after a separator
    const merge = list => list.reduce((out, [n, items]) => { const m = out.find(o => o[0] === n); if (m) m[1] = [...m[1], "-", ...items]; else out.push([n, [...items]]); return out; }, []);
    const menus = SPEC.menus && skin === "random" ? merge([...randomMenus(look, floatLooks), ...tools, win, help])
      : SPEC.menus && SPEC.menus[look] ? merge([...SPEC.menus[look](), ...tools, win, help])
      : [["File", [...dialogs.filter(([, d]) => d.file).map(([id, d]) => [d.title + "…", "dialog:" + id]), ["Save image…", "acq"]]],
         ["View", SPEC.groups.map(g => [gname(g.id, look) + " panel", "open:" + g.id])],
         [SPEC.beamMenu || "Beam", (SPEC.beamItems || [])], ...tools, win, help];
    // the image list (show / hide) in the menu where the maker has it, else Window
    const acqItem = [acqTitle() + " (show / hide)", "acqPane"];
    const acqMenu = [acqSpec().menu, acqSpec().alt, "Window"].map(m => m && menus.find(([n]) => n === m)).find(Boolean);
    if (acqMenu) acqMenu[1] = acqMenu[1].length ? [acqItem, "-", ...acqMenu[1]] : [acqItem];
    for (const [name, items] of menus) {
      const m = document.createElement("div"); m.className = "ux-menu";
      m.innerHTML = `<button class="ux-mtop" aria-haspopup="true">${name}</button><div class="ux-mlist" role="menu" hidden>` +
        items.map(it => it === "-" ? `<hr>` : `<button role="menuitem" data-menu="${it[1]}">${it[0]}</button>`).join("") + "</div>";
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
      if (a === "closeAll") document.querySelectorAll(".ux-float").forEach(w => { if (w.classList.contains("ux-page") || w.classList.contains("lv-acqwin")) { if (!w.hidden) w.querySelector(".ux-fclose").click(); } else closeFloat(w); });
      else if (a === "cascade" && level2) arrange();
      else if (a === "cascade") [...document.querySelectorAll(".ux-float:not([hidden])")].forEach((w, i) => {
        w.style.left = (60 + 34 * i) + "px"; w.style.top = (70 + 34 * i) + "px"; w.style.zIndex = ++zTop; });
      else if (a === "acqPane") { if (window.UIKIT && window.UIKIT.liveView) window.UIKIT.liveView.toggle(); }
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
    if (head && q.get("layoutmenu") !== "0") head.appendChild(sel);
    if (skin === "twin" || !(skin === "random" || SPEC.plans[skin])) return;
    const root = document.documentElement;
    root.classList.add("ux-on", "skin-" + skin, "ux-skin-" + (skin === "random" ? "random" : skin));
    if (SPEC.neutral) SPEC.neutral();
    const p = plan();
    // level 2 ("Floating panels"): every panel is a floating window and there is no docked column
    const floatGroups = level2 ? p.groups.map(([, g]) => g) : [];
    const floatLooks = {};
    for (const [l, g] of p.groups) floatLooks[g] = l;
    const col = document.createElement("aside");
    if (level2) col.hidden = true;
    col.id = "uxCol"; col.className = "ux-col ux-" + p.side + (p.look ? " v-" + p.look : " ux-mixed");
    col.setAttribute("aria-label", "Microscope control panel");
    if (!level2 && SPEC.colHead && SPEC.colHead[p.look]) col.appendChild(html(SPEC.colHead[p.look]()));
    for (const [l, g] of p.groups) if (!floatGroups.includes(g)) col.appendChild(panel(l, g));
    // Random: every docked panel can float out (a flap-out arrow on each, where its look has none)
    if (skin === "random") col.querySelectorAll(":scope > .ux").forEach(el => {
      if (el.querySelector('[data-act^="float:"]')) return;
      el.classList.add("ux-flappable");
      el.prepend(html(`<button class="flap ux-flap-any" data-act="float:${el.dataset.group}" aria-label="Flap-out" title="Float this panel">&#9658;</button>`));
    });
    document.body.prepend(col);
    root.classList.add("ux-side-" + p.side);                // level 2 too: the first column of floating panels sits where the docked one would
    menuLook = p.menu; lookOf = floatLooks; plan0 = p; floatOrder = floatGroups;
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
    // level 2: every panel opens as a floating window, placed where the layout docks it: stacked from its column's
    // side in the layout's order (a panel that does not fit below the last one starts the next column inward).
    // Each one can be moved by its title bar and closed with x; View (or the maker's menus) opens it again and
    // Window > Arrange floating panels puts them all back in this arrangement.
    // Only the panels of SPEC.floatOpen open at the start (every panel if the page names none), and only as many as fit
    // in that one column: the live view keeps the rest of the window (Meng, 2026-12-11: a dozen panels covered it).
    floatOpen0 = SPEC.floatOpen || floatGroups;
    floatGroups.forEach(g => { const w = floating(floatLooks[g], g, 0, 0); if (!floatOpen0.includes(g)) closeFloat(w); });
    arrange(true);
    // again once the style sheet is in and the read-outs are filled (they change the sizes), unless a panel was moved
    if (level2) cssReady.then(() => [0, 400, 1200].forEach(t => setTimeout(() => { if (!moved) arrange(true); }, t)));
  }

  // the docked arrangement of the floating panels (level 2): a column from the layout's side, then the next one
  // fit (the start): one column only, of the panels of SPEC.floatOpen in its order of priority as many as fit (the rest
  // closed), placed in the layout's order; Window > Arrange: every open panel, in as many columns as needed
  function arrange(fit) {
    const side = (plan0 || {}).side || "left", W = innerWidth;
    const top = ((document.getElementById("uxMenu") || document.body).getBoundingClientRect().bottom || 30) + 4;
    const bottom = innerHeight - (document.getElementById("uxBar") ? 44 : 4);
    if (fit) {
      let room = bottom - top;
      floatOpen0.forEach(g => {
        const w = document.querySelector(`.ux-float[data-group="${g}"]`);
        if (!w) return;
        floating(lookOf[g], g, 0, 0);                         // open, to measure it
        if (w.offsetHeight + 4 <= room) room -= w.offsetHeight + 4; else closeFloat(w);
      });
    }
    // the panels from the layout's side inward, the image list at the other edge (the two sides of the live view):
    // the columns stop before the image list; panels left over are cascaded in the last column
    const lv = window.UIKIT && window.UIKIT.liveView, acqOn = !fit && lv && lv.floatShown;
    const maxC = Math.max(0, Math.floor((W - (acqOn ? 272 : 0) - 4 - 290) / 296));
    let c = 0, y = top, k = 0;
    floatOrder.forEach(g => {
      const w = document.querySelector(`.ux-float[data-group="${g}"]`);
      if (!w || w.hidden) return;
      const h = w.offsetHeight;
      let x;
      if (c < maxC && y > top && y + h > bottom) { c++; y = top; }
      if (c === maxC && y > top && y + h > bottom) { x = 4 + 296 * c + 24 * (++k % 6); w.style.top = (top + 24 * (k % 6)) + "px"; }
      else { x = 4 + 296 * c; w.style.top = y + "px"; y += h + 4; }
      w.style.left = (side === "right" ? Math.max(0, W - 294 - x) : x) + "px";
      w.style.zIndex = ++zTop;
    });
    if (acqOn) lv.placeDefault();                             // the image list back to its place at the other edge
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

  // Every layout (the twin's own one too): the live view and the acquired images side by side. The grip under the live
  // view makes it taller or shorter, the bar between the two sets the width of the image list, the pane's arrows swap
  // their sides (drag; double-click a grip for the default; arrow keys when it has focus). The image list has the
  // maker's name for it; the header button and Window menu show and hide it. With floating panels it is a floating
  // window like the others. Sizes, side and shown/hidden are remembered in this browser, apart for each page.
  // where each maker's software lists the images (user manuals, 2026-12-06): Hitachi PC-SEM "Captured Images" window at
  // the bottom left, newer Hitachi "Image list"; JEOL SEM Center "image gallery" (TEM Center: thumbnail view); Zeiss
  // SmartSEM "Thumbnails" panel in the docking panel next to the controls; Tescan File > "Image Manager" (images in a
  // list at the right); Thermo xT has no list in the main window (File > Open): here "Saved images" beside the pages;
  // Nion Swift: the "Data Panel" (thumbnails of every data item) at the left of the workspace, listed under Window.
  // menu: where the show / hide item goes; "alt": the menu to use when the layout has no such menu (the Thermo-like TEM
  // layout has no File menu, only View), Window when it has neither.
  const ACQ = {twin: {t: "Acquired images", side: "right", menu: "Window"},
    jeol: {t: "Image gallery", side: "right", menu: "Window"},
    hitachi: {t: "Captured images", side: "left", menu: "Window", corner: "bottom-left"},
    zeiss: {t: "Thumbnails", side: "controls", menu: "View"},
    tfs: {t: "Saved images", side: "right", menu: "File", alt: "View"},
    tescan: {t: "Image Manager", side: "right", menu: "File"},
    nion: {t: "Data Panel", side: "left", menu: "Window"}};
  const acqLook = () => skin === "random" ? (ACQ[menuLook] ? menuLook : "twin") : (ACQ[skin] ? skin : "twin");
  const acqSpec = () => ACQ[acqLook()] || ACQ.twin;
  const acqTitle = () => acqSpec().t;
  function liveSizer() {
    const frame = document.querySelector(".screen-col > .screen-frame"), box = frame && frame.querySelector(".screen-box");
    if (!frame || !box || frame.querySelector(".lv-split")) return;
    const K = (SPEC.key || "twin") + ".", MIN = 160;
    const load = (k, d) => { try { const v = localStorage.getItem(K + k); return v == null ? d : v; } catch (e) { return d; } };
    const store = (k, v) => { try { if (v == null) localStorage.removeItem(K + k); else localStorage.setItem(K + k, String(v)); } catch (e) { /* ignore */ } };
    const ar = (() => { const m = String(getComputedStyle(box).aspectRatio || "").match(/([\d.]+)\s*\/\s*([\d.]+)/);
      return m ? +m[1] / +m[2] : (box.offsetWidth / Math.max(1, box.offsetHeight)) || 1; })();
    const num = v => { const n = parseFloat(v); return Number.isFinite(n) ? n : null; };
    let h = num(load("liveHeight", null));                    // height of the live image in px; null: the default
    let acqW = num(load("acqWidth", null)) || 260;
    const ctlSide = (plan0 || {}).side || "left", sp = acqSpec();   // by default the images sit where the maker has them
    let acqSide = load("acqSide", sp.side === "controls" ? ctlSide : sp.side);
    let shown = load("acqShown", "1") !== "0";

    // the row: live view, the bar, the image list (the page's own Acquired images panel, moved into it)
    const col = frame.parentElement, gal = document.getElementById("gallery"), gpanel = gal && gal.closest(".panel");
    const row = document.createElement("div"); row.className = "lv-row";
    col.insertBefore(row, frame); row.appendChild(frame);
    let acq = null, vbar = null, win = null;
    if (gpanel) {
      acq = html(`<section class="lv-acq" aria-label="${acqTitle()}"><div class="lv-acqhead"><span>${acqTitle()}</span>
        <span class="lv-acqbtns"><button class="lv-swap" title="Swap the live view and the images" aria-label="Swap sides">&#8644;</button><button class="lv-close" title="Hide (header button or Window menu shows it again)" aria-label="Hide">&#10005;</button></span></div><div class="lv-acqbody"></div></section>`);
      acq.querySelector(".lv-acqbody").appendChild(gpanel);
      vbar = document.createElement("div"); vbar.className = "lv-vsplit"; vbar.tabIndex = 0;
      vbar.setAttribute("role", "separator"); vbar.setAttribute("aria-orientation", "vertical");
      vbar.setAttribute("aria-label", "Resize the image list"); vbar.title = "Drag to set the width of the image list; double-click for the default";
      if (level2) {                                           // floating panels: the image list is a floating window too
        win = html(`<div class="ux-float lv-acqwin v-${acqLook()}" role="dialog" aria-label="${acqTitle()}"><div class="ux-ftitle"><span>${acqTitle()}</span><button class="ux-fclose" aria-label="Close">&#10005;</button></div></div>`);
        acq.querySelector(".lv-acqhead").hidden = true;
        win.appendChild(acq); document.body.appendChild(win);
        win.querySelector(".ux-fclose").onclick = () => setShown(false);
        const t = win.querySelector(".ux-ftitle");
        t.addEventListener("pointerdown", e => {
          if (e.target.closest("button")) return;
          e.preventDefault(); t.setPointerCapture && t.setPointerCapture(e.pointerId);
          const x0 = e.clientX - win.offsetLeft, y0 = e.clientY - win.offsetTop; win.style.zIndex = ++zTop;
          const mv = ev => { win.style.left = Math.max(0, ev.clientX - x0) + "px"; win.style.top = Math.max(menuBottom(), ev.clientY - y0) + "px"; };
          const up = () => { t.removeEventListener("pointermove", mv); userWin = true; saveWin(); };
          t.addEventListener("pointermove", mv); t.addEventListener("pointerup", up, {once: true});
        });
        win.addEventListener("pointerdown", e => { win.style.zIndex = ++zTop;
          const b = win.getBoundingClientRect(); if (e.clientX > b.right - 18 && e.clientY > b.bottom - 18) userWin = true; });   // the resize corner
        if (window.ResizeObserver) new ResizeObserver(() => { if (userWin) saveWin(); }).observe(win);
      } else {
        row.append(vbar, acq);
      }
    }
    let userWin = false;
    const saveWin = () => { if (win && !win.hidden && win.offsetWidth) store("acqFloatUser", [win.offsetLeft, win.offsetTop, win.offsetWidth, win.offsetHeight].join(",")); };
    const placeWin = () => {
      const r = frame.getBoundingClientRect(), s = (load("acqFloatUser", "") || "").split(",").map(Number);
      if (s.length === 4 && s.every(Number.isFinite) && s[0] < innerWidth - 40 && s[1] < innerHeight - 40) {
        [win.style.left, win.style.top, win.style.width, win.style.height] = s.map(v => v + "px");
      } else {
        // the floating panels stack from the layout's side: the list opens at the other edge of the window, in the room
        // kept free for it (html.lv-acqpad-*), so it covers neither the panels nor the live view
        // (Hitachi: in the lower part, as its Captured Images window)
        const w = 260, sp = acqSpec(), far = ((plan0 || {}).side || "left") === "right" ? "left" : "right";
        const t0 = ((document.getElementById("uxMenu") || document.body).getBoundingClientRect().bottom || 30) + 4;
        const room = Math.max(200, innerHeight - t0 - bottomBar() - 8), ht = sp.corner ? Math.max(200, room * 0.5) : room;
        win.style.left = (far === "left" ? 4 : Math.max(0, innerWidth - w - 4)) + "px";
        win.style.top = Math.round(t0 + room - ht) + "px";
        win.style.width = w + "px"; win.style.height = Math.round(ht) + "px";
      }
      win.style.zIndex = ++zTop;
    };
    const pad = () => { const cs = getComputedStyle(frame); return [parseFloat(cs.paddingLeft) + parseFloat(cs.paddingRight), parseFloat(cs.paddingTop) + parseFloat(cs.paddingBottom)]; };
    const bottomBar = () => { const b = document.getElementById("uxBar"); return b && !b.hidden ? b.offsetHeight : 0; };
    // room in the window under the top of the live view (measured from the top of the page, so it does not depend on
    // the scroll position; a live view further down the page, under the twin's tabs in a narrow window, gets the whole
    // window) less the rows under it: the Acquire row and the status line
    const top = () => row.getBoundingClientRect().top + scrollY;
    const room = () => { const t = top(); return innerHeight - (t > innerHeight / 2 ? 0 : Math.max(0, t)) - bottomBar() - pad()[1] - 8; };
    const below = () => { const st = document.getElementById("status");
      return st && st.offsetParent ? Math.max(0, st.getBoundingClientRect().bottom - row.getBoundingClientRect().bottom) + 12 : 60; };
    const fallback = () => Math.max(MIN, room() - below());
    const maxH = () => Math.max(MIN, room() - 20);
    const clamp = v => Math.round(Math.min(maxH(), Math.max(MIN, v)));
    const clampW = v => Math.round(Math.min(Math.max(160, row.clientWidth * 0.6), Math.max(140, v)));
    const layout = () => {
      if (acq && !win) { acq.style.width = clampW(acqW) + "px"; row.classList.toggle("lv-swapped", acqSide === "left"); }
      const [px] = pad(), wMax = frame.clientWidth - px, want = clamp(h == null ? fallback() : h);
      const w = Math.max(80, Math.min(wMax, want * ar));
      box.style.maxWidth = "none"; box.style.width = Math.round(w) + "px";
      grip.setAttribute("aria-valuenow", String(Math.round(w / ar)));
    };
    function setShown(on) {
      shown = on; store("acqShown", on ? "1" : "0");
      if (win) { win.hidden = !on; if (on) placeWin();
        const far = ((plan0 || {}).side || "left") === "right" ? "left" : "right";
        document.documentElement.classList.toggle("lv-acqpad-" + far, on); }
      else if (acq) { acq.hidden = vbar.hidden = !on; }
      if (toggle) toggle.setAttribute("aria-pressed", String(on));
      layout();
    }
    // the twin's own layout has no menu bar: a button in its header shows and hides the list (the makers' layouts: Window menu)
    const head = document.querySelector(SPEC.header || ".top");
    const toggle = acq && head && !document.getElementById("uxMenu") ? html(`<button class="btn lv-acqtoggle" aria-pressed="${shown}" title="Show or hide the image list">${acqTitle()}</button>`) : null;
    if (toggle) { const sel = document.getElementById("uiLayout"); if (sel && sel.parentElement === head) sel.after(toggle); else head.appendChild(toggle);
      toggle.onclick = () => setShown(!shown); }

    const grip = document.createElement("div");
    grip.className = "lv-split"; grip.tabIndex = 0;
    grip.setAttribute("role", "separator"); grip.setAttribute("aria-orientation", "horizontal");
    grip.setAttribute("aria-label", "Resize the live view");
    grip.title = "Drag to make the live view taller or shorter; double-click for the default";
    frame.appendChild(grip);
    const drag = (el, cursorCls, onMove, onEnd) => el.addEventListener("pointerdown", e => {
      e.preventDefault(); el.setPointerCapture && el.setPointerCapture(e.pointerId);
      const s0 = {x: e.clientX, y: e.clientY};
      el.classList.add("dragging"); document.body.classList.add("lv-dragging", cursorCls);
      const mv = ev => onMove(ev.clientX - s0.x, ev.clientY - s0.y);
      const end = () => { el.removeEventListener("pointermove", mv); el.classList.remove("dragging"); document.body.classList.remove("lv-dragging", cursorCls); onEnd(); };
      onMove.start && onMove.start();
      el.addEventListener("pointermove", mv);
      el.addEventListener("pointerup", end, {once: true}); el.addEventListener("pointercancel", end, {once: true});
    });
    let h0 = 0, w0 = 0;
    const moveH = (dx, dy) => { h = clamp(h0 + dy); layout(); }; moveH.start = () => { h0 = box.offsetHeight; };
    drag(grip, "lv-rows", moveH, () => store("liveHeight", h));
    grip.addEventListener("dblclick", () => { h = null; store("liveHeight", null); layout(); });
    grip.addEventListener("keydown", e => {
      const d = e.key === "ArrowUp" ? -1 : e.key === "ArrowDown" ? 1 : 0; if (!d) return;
      e.preventDefault(); h = clamp(box.offsetHeight + d * (e.shiftKey ? 50 : 10)); layout(); store("liveHeight", h);
    });
    if (acq && !win) {
      const moveW = dx => { acqW = clampW(w0 + (acqSide === "left" ? dx : -dx)); layout(); }; moveW.start = () => { w0 = acq.offsetWidth; };
      drag(vbar, "lv-cols", moveW, () => store("acqWidth", acqW));
      vbar.addEventListener("dblclick", () => { acqW = 260; store("acqWidth", null); layout(); });
      vbar.addEventListener("keydown", e => {
        const d = e.key === "ArrowLeft" ? -1 : e.key === "ArrowRight" ? 1 : 0; if (!d) return;
        e.preventDefault(); acqW = clampW(acq.offsetWidth + (acqSide === "left" ? d : -d) * (e.shiftKey ? 50 : 10)); layout(); store("acqWidth", acqW);
      });
      acq.querySelector(".lv-swap").onclick = () => { acqSide = acqSide === "left" ? "right" : "left"; store("acqSide", acqSide); layout(); };
      acq.querySelector(".lv-close").onclick = () => setShown(false);
    }
    if (window.ResizeObserver) new ResizeObserver(() => layout()).observe(row);
    addEventListener("resize", layout);
    setShown(shown);
    // floating panels are arranged (and raised) again once the read-outs are in: the image list stays on top of them
    if (win) [500, 1300].forEach(t => setTimeout(() => { if (!win.hidden) win.style.zIndex = ++zTop; }, t));
    window.UIKIT && (window.UIKIT.liveView = {layout, toggle: () => setShown(!shown), get shown() { return shown; },
      swap: () => acq && acq.querySelector(".lv-swap").click(), get side() { return acqSide; },
      get floatShown() { return !!win && !win.hidden; },
      placeDefault: () => { if (!win) return; store("acqFloatUser", null); userWin = false; placeWin(); },
      get height() { return box.offsetHeight; }, set height(v) { h = v == null ? null : clamp(v); store("liveHeight", h); layout(); }});
  }

  const start = () => { build(); refresh(); setInterval(refresh, 300);
    cssReady.then(() => { liveSizer(); [400, 1200].forEach(t => setTimeout(() => window.UIKIT && window.UIKIT.liveView && window.UIKIT.liveView.layout(), t)); }); };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
  // every control of this layout: its action, its label and where it is (panel or menu path), for the comparison table
  function inventory() {
    const out = [], lab = b => (b.textContent || "").replace(/\s+/g, " ").trim() || b.getAttribute("aria-label") || "";
    const ptitle = p => { const t = p.querySelector(".ttl span") || p.querySelector(".ttl"); return (t && t.textContent.trim()) || gname(p.dataset.group, (p.className.match(/v-(\w+)/) || [])[1]); };
    document.querySelectorAll(".ux-col > .ux, .ux-float > .ux").forEach(p => p.querySelectorAll("[data-act]").forEach(b => {
      if (b.dataset.act.startsWith("flap:")) return;
      out.push({act: b.dataset.act, label: lab(b), where: "panel " + ptitle(p), group: p.dataset.group}); }));
    [["#uxBar", "status bar"], ["#uxExtra", "toolbar"]].forEach(([sel, w]) => document.querySelectorAll(`${sel} [data-act]`).forEach(b =>
      out.push({act: b.dataset.act, label: lab(b), where: w})));
    document.querySelectorAll("#uxMenu .ux-menu").forEach(m => m.querySelectorAll("[data-menu]").forEach(b =>
      out.push({act: b.dataset.menu, label: lab(b), where: "menu " + m.querySelector(".ux-mtop").textContent})));
    return out;
  }
  window.UIKIT = {skin, level2, seed, inventory, open: openGroup};
})();
