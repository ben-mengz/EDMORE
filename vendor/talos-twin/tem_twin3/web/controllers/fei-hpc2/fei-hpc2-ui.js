// FEI-specific presentation. Other controllers can provide completely different createUI implementations.
(() => {
  "use strict";
  const {el, select} = window.TwinControls.ui;
  const GROUP_LABELS = {beam: "Beam shift", stage: "Stage", intensity: "Intensity", focus: "Focus", multifunction: "Multifunction"};
  const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
  window.FEIHPC2UI = function(root, {adapter, state, changed, selectDevice, disconnect: disconnectDevice, center: centerDevice}){
    const host = state.catalog;
    function groupName(id){ return GROUP_LABELS[id] || id; }
    function labelFor(view, control){
      const id = state.binding(control);
      let label;
      if (control.kind !== "button") label = host.targets[id].label;
      else if (id.startsWith("fine:") || id.startsWith("coarse:")){
        const [step, group] = id.split(":"); label = `${step === "fine" ? "Fine" : "Coarse"} · ${groupName(group)}`;
      } else label = host.actions[id].label;
      return `${control.label} · ${label}${control.group ? ` · ${view.groups[control.group] ? "Coarse" : "Fine"}` : ""}`;
    }
    function updateReference(view){
      for (const control of view.adapter.controls){
        view.legend.get(control.id).textContent = labelFor(view, control);
        const svg = view.svgDocument;
        if (svg){
          const shape = svg.getElementById(control.id);
          if (shape){
            shape.setAttribute("aria-label", labelFor(view, control));
            shape.querySelector("title").textContent = labelFor(view, control);
          }
        }
      }
    }
    function showControl(view, id){
      if (!view.svgDocument) return;
      for (const node of view.svgDocument.querySelectorAll("[data-control]")) node.classList.toggle("active", node.id === id);
      const control = view.adapter.controls.find(c => c.id === id);
      if (control) view.description.textContent = labelFor(view, control);
    }
    function reference(view){
      const wrap = el("div", {class: "hw-reference"});
      const button = el("button", {class: "btn hw-action hw-reference-button", "aria-expanded": "false", "aria-controls": `ref-${view.adapter.id}`}, "Panel reference");
      const pop = el("div", {class: "hw-popover", id: `ref-${view.adapter.id}`, role: "region", "aria-label": `${view.adapter.name} panel reference`, hidden: ""});
      const close = el("button", {class: "btn hw-close", "aria-label": "Close panel reference"}, "Close");
      const object = el("object", {type: "image/svg+xml", data: view.adapter.reference, "aria-label": `${view.adapter.name} panels`});
      object.append(el("p", {}, "Panel illustration unavailable; use the control list below."));
      view.description = el("p", {class: "hw-ref-caption"}, "Hover or focus a control to see its current assignment.");
      const list = el("ul", {class: "hw-legend"});
      view.legend = new Map();
      for (const control of view.adapter.controls){
        const item = el("li", {tabindex: "0"}); view.legend.set(control.id, item);
        item.onfocus = item.onmouseenter = () => showControl(view, control.id);
        list.append(item);
      }
      const details = el("details", {open: ""}); details.append(el("summary", {}, "All control assignments"), list);
      pop.append(close, object, view.description, details); wrap.append(button, pop);
      let pinned = false, dismissed = false, timer;
      const open = () => { if (!dismissed){ pop.hidden = false; button.setAttribute("aria-expanded", "true"); } };
      const hide = () => { pop.hidden = true; button.setAttribute("aria-expanded", "false"); };
      const dismiss = () => { pinned = false; dismissed = true; hide(); button.focus(); };
      wrap.onmouseenter = () => { clearTimeout(timer); dismissed = false; open(); };
      wrap.onmouseleave = () => { dismissed = false; timer = setTimeout(() => { if (!pinned && !wrap.contains(document.activeElement)) hide(); }, 150); };
      button.onfocus = open;
      wrap.onfocusout = () => { timer = setTimeout(() => { if (!pinned && !wrap.matches(":hover") && !wrap.contains(document.activeElement)) hide(); }, 150); };
      button.onclick = () => { pinned = !pinned; dismissed = false; if (pinned) open(); else hide(); };
      close.onclick = dismiss;
      wrap.onkeydown = e => { if (e.key === "Escape"){ e.preventDefault(); dismiss(); } };
      object.onload = () => {
        view.svgDocument = object.contentDocument;
        if (!view.svgDocument) return; // Some file:// webviews isolate embedded SVG; the HTML list remains available.
        for (const node of view.svgDocument.querySelectorAll("[data-control]")){
          node.onfocus = node.onmouseenter = () => showControl(view, node.id);
        }
        view.svgDocument.addEventListener("keydown", e => { if (e.key === "Escape") dismiss(); });
        updateReference(view);
      };
      return wrap;
    }
    // On-screen assignment box, like the lower-left corner of the Titan user interface: what the multifunction
    // knobs and the L/R buttons do right now. Shown on the page (outside the Controls tab) while a panel is connected.
    const shortTarget = id => { const t = host.targets[id]; return !t || id === "none" ? "—" : (t.detail?.() || t.short || t.label); };
    const shortAction = id => {
      if (id.startsWith("fine:") || id.startsWith("coarse:")){ const [step, group] = id.split(":"); return `${step === "fine" ? "Fine" : "Coarse"} ${groupName(group)}`; }
      const a = host.actions[id]; return !a || id === "none" ? "—" : (a.short || a.label);
    };
    const statusBox = el("div", {class: "hw-status", role: "status", "aria-label": "Hand panel assignments", hidden: ""});
    document.body.append(statusBox);
    let statusText = "";
    function renderStatus(show){
      statusBox.hidden = !show;
      if (!show) return;
      const b = id => shortAction(state.binding(adapter.controls.find(c => c.id === id)));
      const t = id => shortTarget(state.binding(adapter.controls.find(c => c.id === id)));
      const coarse = Object.values(state.groups).every(Boolean), fine = !Object.values(state.groups).some(Boolean);
      const rows = [["MF X:", t("mfX"), "MF Y:", t("mfY")], ["L1:", b("L1"), "R1:", b("R1")], ["L2:", b("L2"), "R2:", b("R2")],
        ["L3:", b("L3"), "R3:", b("R3")], ["Step:", coarse ? "Coarse" : fine ? "Fine" : "Mixed", "", ""]];
      const text = JSON.stringify(rows);
      if (text === statusText) return;
      statusText = text;
      statusBox.replaceChildren(...rows.map(row => {
        const line = el("div", {class: "hw-status-row"});
        row.forEach((cell, i) => line.append(el("span", {class: i % 2 ? "hw-status-val" : "hw-status-key"}, cell)));
        return line;
      }));
    }
    const view = {adapter, get settings(){ return state.settings; }, get groups(){ return state.groups; }, slots: new Map(), mappings: new Map()};
    const section = root;
    section.classList.add("hw-family", "fei-controls");
    section.setAttribute("aria-label", adapter.name);
    const header = el("div", {class: "row"}), actions = el("div", {class: "hw-family-actions"});
    actions.append(reference(view));
    header.append(el("h3", {}, adapter.name), actions);
    const devices = el("div", {class: "hw-devices"});
    for (const slot of adapter.slots){
      const card = el("div", {class: "hw-device"}), status = el("span", {class: "note", role: "status"}, "Not connected");
      const choice = select([["", "No authorized device"]], ""); choice.setAttribute("aria-label", `${adapter.name} ${slot.label}`);
      const disconnect = el("button", {class: "btn", disabled: ""}, "Disconnect");
      const center = el("button", {class: "btn", hidden: ""}, "Center joystick");
      const centering = el("div", {class: "hw-centering"});
      const confirm = el("div", {class: "hw-center", role: "group", "aria-label": "Center joystick", hidden: ""});
      confirm.append(el("p", {class: "note"}, "Release the joystick to its physical center, then confirm."));
      const centered = el("button", {class: "btn"}, "Joystick is centered"); confirm.append(centered);
      center.onclick = () => { confirm.hidden = !confirm.hidden; };
      centered.onclick = () => {
        centerDevice(slot.id);
        confirm.hidden = true;
      };
      disconnect.onclick = () => disconnectDevice(slot.id);
      choice.onchange = async () => {
        const device = choice.value === "" ? null : view.slots.get(slot.id).choices[+choice.value];
        await selectDevice(slot.id, device);
      };
      centering.append(center, confirm);
      card.append(el("strong", {}, slot.label), choice, status, disconnect, centering); devices.append(card);
      view.slots.set(slot.id, {choice, choices: [], status, disconnect, center, confirm});
    }
    const mappings = el("div", {class: "hw-mappings"});
    for (const ids of [["L1", "L2", "L3", "mfX"], ["R1", "R2", "R3", "mfY"]]){
      const column = el("div", {class: "hw-mapping-column"});
      for (const id of ids){
        const control = adapter.controls.find(c => c.id === id);
        const row = el("label", {class: "hw-binding"});
        const catalog = control.kind === "button" ? host.actions : host.targets;
        const input = select(Object.entries(catalog).filter(([, value]) => value.configurable !== false).map(([id, value]) => [id, value.label]), state.binding(control));
        input.onchange = () => { view.settings.bindings[control.id] = input.value; changed(); };
        input.onfocus = () => showControl(view, control.id);
        row.append(el("span", {}, control.label), input); column.append(row); view.mappings.set(control.id, input);
      }
      mappings.append(column);
    }
    const unavailable = el("p", {class: "note"}); view.unavailable = unavailable;
    const tuning = el("details", {class: "hw-tuning"}); tuning.append(el("summary", {}, "Sensitivity & axes"));
    const fields = el("div", {class: "hw-mappings"});
    for (const name of Object.keys(view.settings.scales)){
      const row = el("label", {class: "hw-binding"});
      const input = select([0.25, 0.5, 1, 2, 4].map(v => [String(v), `${v}×`]), String(view.settings.scales[name]));
      input.onchange = () => { view.settings.scales[name] = +input.value; changed(); };
      row.append(el("span", {}, `${name[0].toUpperCase()}${name.slice(1)}`), input); fields.append(row);
      input.dataset.scale = name;
    }
    const deadRow = el("label", {class: "hw-binding"}), dead = el("input", {type: "number", min: "0", max: "30", step: "1"});
    dead.value = Math.round(view.settings.deadZone * 100);
    dead.onchange = () => { view.settings.deadZone = clamp(Number(dead.value) || 0, 0, 30) / 100; dead.value = Math.round(view.settings.deadZone * 100); changed(); };
    deadRow.append(el("span", {}, "Joystick dead zone (%)"), dead);
    const inversions = el("div", {class: "hw-axis-toggles"});
    for (const axis of ["X", "Y"]){
      const label = el("label"), input = el("input", {type: "checkbox"}); input.checked = view.settings[`invert${axis}`];
      input.onchange = () => { view.settings[`invert${axis}`] = input.checked; changed(); };
      label.append(input, document.createTextNode(` Invert ${axis} movement`)); inversions.append(label); input.dataset.invert = axis;
    }
    fields.append(inversions, deadRow);
    const reset = el("button", {class: "btn hw-action hw-reset"}, "Reset defaults");
    reset.onclick = () => { state.reset(); changed(); };
    view.steps = el("p", {class: "note hw-steps"});
    actions.append(reset);
    tuning.append(fields);
    section.append(header, devices, view.steps, mappings, unavailable, tuning);

    let settingsSignature = "";
    function refreshSettings(){
      const signature = JSON.stringify([state.settings, state.groups]);
      if (signature === settingsSignature) return;
      settingsSignature = signature;
      for (const [id, input] of view.mappings) input.value = view.settings.bindings[id];
      for (const input of fields.querySelectorAll("[data-scale]")) input.value = String(view.settings.scales[input.dataset.scale]);
      for (const input of inversions.querySelectorAll("input")) input.checked = view.settings[`invert${input.dataset.invert}`];
      dead.value = Math.round(view.settings.deadZone * 100);
      view.steps.textContent = Object.entries(view.groups).map(([group, coarse]) => `${groupName(group)}: ${coarse ? "Coarse" : "Fine"}`).join(" · ");
      updateReference(view);
    }
    return {
      update(model){
        refreshSettings();
        renderStatus(model.enabled && [...model.slots.values()].some(data => data.connected));
        for (const [slot, card] of view.slots){
          const data = model.slots.get(slot);
          if (card.choices !== data.choices){
            card.choices = data.choices;
            card.choice.replaceChildren(el("option", {value: ""}, card.choices.length ? "Choose a device" : "No authorized device"));
            card.choices.forEach((device, i) => card.choice.append(el("option", {value: String(i)}, `${device.productName || adapter.name}${card.choices.length > 1 ? ` (${i + 1})` : ""}`)));
          }
          card.choice.value = data.selected ? String(card.choices.indexOf(data.selected)) : "";
          card.status.textContent = data.connecting ? "Connecting…" : !data.connected ? "Not connected" : data.error || (model.paused ? "Paused" : data.needsCenter ? "Connected · center joystick to enable stage X/Y" : "Connected");
          card.disconnect.disabled = !data.connected;
          card.choice.disabled = !model.enabled || !model.available || model.pending > 0;
          card.center.hidden = !data.connected || !data.canCenter;
          if (!data.connected) card.confirm.hidden = true;
        }
      },
      setAvailability(disabled){
        for (const input of view.mappings.values()) for (const option of input.options) option.disabled = disabled.includes(option.value);
        view.unavailable.textContent = disabled.length ? `Unavailable in the current mode/instrument: ${disabled.map(id => host.actions[id].label).join(", ")}.` : "";
      },
    };
  };
})();
