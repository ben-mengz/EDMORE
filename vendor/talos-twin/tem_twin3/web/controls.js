// Browser-only controllers. Adapters decode devices; this layer owns input lifecycle and bindings.
(() => {
  "use strict";
  const definitions = new Map(), adapters = new Map(), loading = new Map(), resources = new Map();
  const STORAGE = "twin.controls.v1";
  function define(entry){
    const base = document.currentScript.src;
    definitions.set(entry.id, {
      ...entry,
      scripts: entry.scripts.map(path => new URL(path, base).href),
      styles: (entry.styles || []).map(path => new URL(path, base).href),
    });
  }
  function matches(entry, device){
    return entry.filters.some(filter => {
      if (filter.vendorId !== undefined && filter.vendorId !== device.vendorId) return false;
      if (filter.productId !== undefined && filter.productId !== device.productId) return false;
      if (filter.usagePage === undefined && filter.usage === undefined) return true;
      return device.collections.some(collection =>
        (filter.usagePage === undefined || filter.usagePage === collection.usagePage) &&
        (filter.usage === undefined || filter.usage === collection.usage));
    });
  }
  function loadResource(url, stylesheet = false){
    if (!resources.has(url)){
      const task = new Promise((resolve, reject) => {
        const node = stylesheet ? el("link", {rel: "stylesheet", href: url}) : el("script", {src: url});
        node.onload = resolve;
        node.onerror = () => { node.remove(); reject(new Error(`Could not load ${url}`)); };
        document.head.append(node);
      });
      resources.set(url, task);
      task.catch(() => resources.delete(url));
    }
    return resources.get(url);
  }
  function loadController(entry){
    if (!loading.has(entry.id)){
      const task = (async () => {
        await Promise.all(entry.styles.map(url => loadResource(url, true)));
        for (const url of entry.scripts) await loadResource(url);
        const adapter = adapters.get(entry.id);
        if (!adapter) throw new Error(`Controller ${entry.id} did not register its implementation.`);
        return adapter;
      })();
      loading.set(entry.id, task);
      task.catch(() => loading.delete(entry.id));
    }
    return loading.get(entry.id);
  }
  function el(tag, attrs = {}, text){
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
    if (text !== undefined) node.textContent = text;
    return node;
  }
  function select(options, value){
    const node = el("select");
    for (const [id, label] of options) node.append(el("option", {value: id}, label));
    node.value = value;
    return node;
  }
  function mount(root, host){
    const sessions = new Map(), views = new Map(), opening = new Map();
    let enabled = false, epoch = 0, pending = 0, lastTime = null, raf = 0, disposed = false;
    let wasPaused = true, availability = "", disabledActions = [];
    let saved = {}, pageSteps = host.step ? host.step.get() : null;
    try { saved = JSON.parse(localStorage.getItem(STORAGE)) || {}; } catch(e) { /* Optional preferences. */ }
    enabled = saved.enabled === true;
    const key = (adapter, slot) => `${adapter.id}:${slot}`;
    const message = text => { root.querySelector("[data-message]").textContent = text; };
    const usable = () => window.isSecureContext && !!navigator.hid;
    const paused = () => !enabled || !usable() || document.hidden || !document.hasFocus() || host.busy();
    function persist(){
      const families = {...saved.families, ...Object.fromEntries([...views].map(([id, view]) => [id, view.state.settings]))};
      saved = {enabled, families};
      try { localStorage.setItem(STORAGE, JSON.stringify(saved)); } catch(e) { /* Session settings still work. */ }
    }
    root.innerHTML = `
      <div class="hw-heading"><h2>Physical controllers</h2>
        <label class="hw-input">Input <select data-mode><option value="screen">On-screen only</option><option value="hardware">Hardware + on-screen</option></select></label></div>
      <div class="hw-setup"><div class="row">
        <span class="hw-capability" data-capability-badge role="status"><svg data-ready-icon hidden width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m5 12 4 4L19 6"/></svg><strong data-capability></strong></span>
        <button class="btn hw-recheck" data-check aria-label="Check WebHID again" title="Check WebHID again"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 7v5h-5M20 12a8 8 0 1 0-2.34 5.66"/></svg></button>
        <button class="btn primary" data-detect>Detect controllers</button></div>
        <span class="note" role="status" data-message></span>
        <details data-help><summary>Set up hardware access</summary>
          <p class="hw-help-intro"><span data-help-reason></span> <a href="https://developer.mozilla.org/en-US/docs/Web/API/WebHID_API#browser_compatibility" target="_blank" rel="noopener">Supported browsers</a></p>
          <ol data-http-help>
          <li>Copy this exact origin: <input data-origin readonly aria-label="Current origin"></li>
          <li>Open <code>chrome://flags/#unsafely-treat-insecure-origin-as-secure</code> or <code>edge://flags/#unsafely-treat-insecure-origin-as-secure</code> manually.</li>
          <li>Add the origin under <b>Insecure origins treated as secure</b>, enable it, and relaunch the browser.</li>
          <li>Return here and check again. The scheme, hostname and port must match; do not include a path or use a wildcard.</li></ol>
        </details>
      </div>
      <div data-families></div>`;
    const mode = root.querySelector("[data-mode]"), detect = root.querySelector("[data-detect]");
    mode.value = enabled ? "hardware" : "screen";
    root.querySelector("[data-origin]").value = location.origin;
    function capability(){
      const secure = window.isSecureContext, ready = usable();
      const setup = root.querySelector(".hw-setup"), reason = root.querySelector("[data-help-reason]");
      setup.hidden = !enabled;
      setup.classList.toggle("needs-setup", !ready);
      root.querySelector("[data-capability-badge]").classList.toggle("is-ready", ready);
      root.querySelector("[data-ready-icon]").toggleAttribute("hidden", !ready);
      root.querySelector("[data-capability]").textContent = ready ? "WebHID ready"
        : !secure ? "HTTP hardware setup required" : "WebHID unavailable";
      reason.textContent = !secure
        ? "Use a browser with WebHID, such as desktop Chrome or Edge. HTTP can hide WebHID even in a supported browser; enable the origin exception below."
        : "Use desktop Chrome or Edge. If WebHID is still unavailable there, check whether browser policy disables hardware access.";
      reason.hidden = ready;
      const help = root.querySelector("[data-help]");
      help.hidden = ready;
      help.open = !ready;
      root.querySelector("[data-http-help]").hidden = secure;
      detect.disabled = !enabled || !ready || pending > 0;
    }
    function clear(session, invalidate = false){
      session.relative.clear(); session.levels.clear(); session.buttons.clear(); session.baseline = false;
      if (invalidate) session.decoder.invalidate?.();
    }
    function clearQueuedMotion(adapter){
      for (const session of sessions.values()) if (session.adapter === adapter) session.relative.clear();
    }
    // Create controller state only after a matching implementation has been loaded.
    function addController(adapter){
      if (views.has(adapter.id)) return;
      const view = {
        adapter, state: adapter.createState(saved.families?.[adapter.id], host),
        section: el("section", {hidden: ""}), ui: null,
        slots: new Map(adapter.slots.map(slot => [slot.id, {choices: [], selected: null}])),
      };
      if (host.step) view.state.setSteps?.(host.step.get());
      views.set(adapter.id, view);
      root.querySelector("[data-families]").append(view.section);
    }
    function updateCards(){
      for (const view of views.values()){
        const detected = [...view.slots.values()].some(slot => slot.choices.length > 0);
        view.section.hidden = !enabled || !detected;
        if (!view.ui && enabled && detected){
          view.ui = view.adapter.createUI(view.section, {
            adapter: view.adapter, state: view.state,
            changed(){ clearQueuedMotion(view.adapter); persist(); updateCards(); },
            async selectDevice(slot, device){
              view.slots.get(slot).selected = device;
              await closeSession(key(view.adapter, slot));
              if (device) await openDevice(view.adapter, slot, device);
              updateCards();
            },
            async disconnect(slot){ await closeSession(key(view.adapter, slot)); updateCards(); },
            center(slot){
              const session = sessions.get(key(view.adapter, slot));
              if (session){ clear(session, false); session.decoder.center(); updateCards(); }
            },
          });
          view.ui.setAvailability(disabledActions);
        }
        if (!view.ui) continue;
        const slots = new Map([...view.slots].map(([slot, data]) => {
          const id = key(view.adapter, slot), session = sessions.get(id);
          return [slot, {
            choices: data.choices, selected: session?.device || data.selected,
            connected: !!session, connecting: opening.has(id), error: session?.error || "",
            needsCenter: !!session?.decoder.needsCenter, canCenter: !!session?.decoder.canCenter,
          }];
        }));
        view.ui.update({slots, enabled, available: usable(), pending, paused: paused()});
      }
    }
    function updateAvailability(){
      const disabled = Object.entries(host.actions).filter(([, a]) => a.available && !a.available()).map(([id]) => id);
      const signature = disabled.join(",");
      if (signature === availability) return;
      availability = signature; disabledActions = disabled;
      for (const view of views.values()) view.ui?.setAvailability(disabled);
    }
    async function closeSession(id){
      opening.delete(id);
      const session = sessions.get(id);
      if (!session) return;
      sessions.delete(id); clear(session, true); session.device.removeEventListener("inputreport", session.onReport);
      if (session.device.opened){
        try { await session.device.close(); } catch(e) { message(`Could not close ${session.device.productName}: ${e.message}`); }
      }
    }
    async function openDevice(adapter, slot, device){
      const id = key(adapter, slot), generation = epoch;
      if (!enabled || !usable() || disposed || sessions.has(id) || opening.has(id)) return;
      const ticket = Symbol(id); opening.set(id, ticket);
      pending++; capability();
      updateCards();
      try {
        await device.open();
        if (generation !== epoch || opening.get(id) !== ticket || !enabled || disposed){ await device.close(); return; }
        const session = {adapter, device, decoder: adapter.createDecoder(slot), relative: new Map(), levels: new Map(), buttons: new Map(), baseline: false, error: ""};
        session.onReport = event => {
          let frame;
          try { frame = session.decoder.decode(event.reportId, event.data); }
          catch(e){ clear(session, true); session.error = e.message; updateCards(); return; }
          session.error = "";
          if (frame.gap) clear(session, true);
          if (paused()){ clear(session); return; }
          for (const control of adapter.controls.filter(c => c.slot === slot)){
            const value = frame.readings[control.id];
            if (control.kind === "button"){
              if (session.baseline && value && !session.buttons.get(control.id)) runButton(session, control);
              session.buttons.set(control.id, value);
            } else if (control.kind === "relative"){
              // First frame is a button baseline, but its fresh motion is still a real delta.
              session.relative.set(control.id, (session.relative.get(control.id) || 0) + value);
            } else session.levels.set(control.id, value);
          }
          session.baseline = true; updateCards(); schedule();
        };
        device.addEventListener("inputreport", session.onReport); sessions.set(id, session);
      } catch(e){ message(`Could not open ${device.productName || adapter.name}: ${e.message}. Check device permissions or another tab/program using it.`); }
      finally {
        if (opening.get(id) === ticket) opening.delete(id);
        pending--; capability(); updateCards(); schedule();
      }
    }
    async function discover(){
      if (!enabled || !usable() || disposed) return;
      const generation = epoch;
      try {
        const devices = await navigator.hid.getDevices();
        if (generation !== epoch || !enabled || disposed) return;
        for (const entry of definitions.values()){
          if (views.has(entry.id) || !devices.some(device => matches(entry, device))) continue;
          pending++; capability();
          try {
            const adapter = await loadController(entry);
            if (generation !== epoch || !enabled || disposed) return;
            addController(adapter);
          } catch(e){ message(`Cannot load controller ${entry.id}: ${e.message}`); }
          finally { pending--; capability(); }
        }
        for (const view of views.values()) for (const [slot, card] of view.slots){
          card.choices = devices.filter(d => view.adapter.match(d) === slot);
          const active = sessions.get(key(view.adapter, slot));
          card.selected = active?.device || (card.choices.length === 1 ? card.choices[0] : null);
          if (!active && card.choices.length === 1) await openDevice(view.adapter, slot, card.choices[0]);
        }
      } catch(e){ message(`Cannot read authorized controllers: ${e.message}`); }
      updateCards();
    }
    function runButton(session, control){
      const view = views.get(session.adapter.id), result = view.state.press(control);
      if (result.rebound){
        clearQueuedMotion(session.adapter);
        persist();
      }
      // The hardware Fine/Coarse toggle also sets the page's Step size, and the other way round (tick).
      if (result.steps !== undefined && host.step){ host.step.set(result.steps); pageSteps = result.steps; }
      if (result.action){
        const action = host.actions[result.action];
        if (!action.available || action.available()) Promise.resolve(action.run()).catch(e => message(`${action.label}: ${e.message}`));
      }
      updateCards();
    }
    function apply(session, control, value, dt){
      const command = views.get(session.adapter.id).state.adjust(control, value, dt);
      if (command) host.targets[command.target].run(command.value, command.coarse);
    }
    function syncSteps(){
      if (!host.step) return;
      const coarse = host.step.get();
      if (coarse === pageSteps) return;
      pageSteps = coarse;
      for (const view of views.values()) view.state.setSteps?.(coarse);
      updateCards();
    }
    function schedule(){ if (!raf && enabled && sessions.size && !disposed) raf = requestAnimationFrame(tick); }
    function tick(time){
      raf = 0;
      const isPaused = paused();
      if (isPaused !== wasPaused){
        for (const session of sessions.values()) clear(session);
        wasPaused = isPaused; lastTime = null; updateCards();
      }
      const dt = lastTime === null ? 0 : Math.min((time - lastTime) / 1000, 0.05); lastTime = time;
      updateAvailability();
      syncSteps();
      if (!isPaused){
        host.batch(() => {
          for (const session of sessions.values()){
            for (const control of session.adapter.controls){
              if (control.kind === "relative") apply(session, control, session.relative.get(control.id) || 0, dt);
              if (control.kind === "level" || control.kind === "stick") apply(session, control, session.levels.get(control.id), dt);
            }
            session.relative.clear();
          }
        });
      }
      updateCards(); schedule();
    }
    async function toggle(){
      epoch++; enabled = mode.value === "hardware"; persist(); message("");
      for (const id of [...sessions.keys()]) await closeSession(id);
      wasPaused = paused(); lastTime = null; capability(); updateCards();
      if (enabled) await discover();
    }
    mode.onchange = toggle;
    root.querySelector("[data-check]").onclick = () => { capability(); if (enabled) discover(); };
    detect.onclick = async () => {
      message("");
      // Must precede any await so the chooser retains transient user activation.
      const generation = epoch;
      pending++; capability();
      try {
        const devices = await navigator.hid.requestDevice({filters: [...definitions.values()].flatMap(entry => entry.filters)});
        if (generation !== epoch || !enabled) return;
        if (!devices.length) message("No controller selected.");
        else await discover();
      } catch(e){ if (e.name !== "NotFoundError") message(`Controller permission: ${e.message}`); }
      finally { pending--; capability(); }
    };
    const onConnect = () => discover();
    const onDisconnect = async event => {
      for (const [id, session] of sessions) if (session.device === event.device) await closeSession(id);
      updateCards(); if (enabled) await discover();
    };
    if (navigator.hid){ navigator.hid.addEventListener("connect", onConnect); navigator.hid.addEventListener("disconnect", onDisconnect); }
    const pause = () => {
      for (const session of sessions.values()) clear(session);
      lastTime = null; wasPaused = paused(); updateCards(); schedule();
    };
    window.addEventListener("blur", pause); window.addEventListener("focus", pause); document.addEventListener("visibilitychange", pause);
    // Also refresh mode-dependent choices when no controller is connected yet.
    document.addEventListener("click", () => { updateAvailability(); syncSteps(); });
    document.addEventListener("change", updateAvailability);
    window.addEventListener("pagehide", () => {
      disposed = true; epoch++; cancelAnimationFrame(raf);
      for (const id of [...sessions.keys()]) closeSession(id);
      if (navigator.hid){ navigator.hid.removeEventListener("connect", onConnect); navigator.hid.removeEventListener("disconnect", onDisconnect); }
    }, {once: true});
    capability(); updateCards(); updateAvailability(); wasPaused = paused();
    if (enabled) discover();
    return {
      // The page pairs the multifunction knobs when the user picks an aperture, stigmator or direct alignment on
      // screen, as the microscope does; pair("none", "dir") releases them only if they were on the direct alignment.
      pair(target, only){
        let changedAny = false;
        for (const view of views.values()) if (view.state.pair?.(target, only)) changedAny = true;
        if (changedAny){ for (const view of views.values()) clearQueuedMotion(view.adapter); persist(); }
        updateCards();
      },
      refresh: updateCards,
    };
  }
  // Manifest: id, HID filters, ordered script URLs, optional styles. Implementation loads on a device match.
  // Adapter contract: identity/slots, match/decode, createState(), createUI().
  // State: settings, press(control) -> {action?, rebound?}, adjust(control, value, dt) -> command|null.
  // UI: update(connectionSnapshot), setAvailability(disabledActions); layout is entirely controller-owned.
  window.TwinControls = {define, register: adapter => adapters.set(adapter.id, adapter), mount, ui: {el, select}};
})();
