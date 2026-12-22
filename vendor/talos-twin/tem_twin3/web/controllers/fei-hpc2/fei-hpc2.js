// FEI HPC2 wire format and browser-side input decoding.
// One decoder per physical panel; reportId is separate from the 20-byte payload.
(() => {
  "use strict";
  const button = (id, label, side, byte, mask, action, configurable = false) =>
    ({id, label, slot: side, kind: "button", byte, mask, action, configurable});
  const relative = (id, label, side, byte, sign, target, gain, group, sensitivity, configurable = false) =>
    ({id, label, slot: side, kind: "relative", byte, sign, target, gain, group, sensitivity, configurable,
      axis: target.endsWith("Y") ? "Y" : "X"});
  const controls = [
    button("beamFine", "Trackball −", "left", 2, 0x01, "fine:beam"),
    button("beamCoarse", "Trackball +", "left", 2, 0x02, "coarse:beam"),
    // L1-L3 / R1-R3 defaults as on the Titan 80-300 (lower-left box of its user interface): Beam blank,
    // Normalize all, Spotsize - / Screen lift, Reset defocus, Spotsize +.
    button("L1", "L1", "left", 2, 0x04, "beam", true),
    button("L2", "L2", "left", 2, 0x08, "normalize", true),
    button("L3", "L3", "left", 2, 0x10, "spotDown", true),
    button("mfFine", "Multifunction Fine", "left", 2, 0x20, "fine:multifunction"),
    button("mfCoarse", "Multifunction Coarse", "left", 2, 0x40, "coarse:multifunction"),
    button("exposure", "Exposure", "left", 2, 0x80, "acquire"),
    button("stigmator", "Stigmator", "left", 3, 0x01, "pair:stig"),
    button("intensityCoarse", "Intensity Coarse", "left", 3, 0x02, "coarse:intensity"),
    button("intensityFine", "Intensity Fine", "left", 3, 0x04, "fine:intensity"),
    relative("beamX", "Trackball X", "left", 12, 1, "beamX", 0.10, "beam", "trackball"),
    relative("beamY", "Trackball Y", "left", 13, -1, "beamY", 0.10, "beam", "trackball"),
    relative("intensity", "Intensity", "left", 14, 1, "intensity", 1, "intensity", "encoders"),
    relative("mfX", "Multifunction X", "left", 17, 1, "stigX", 0.25, "multifunction", "encoders", true),
    button("stageFine", "Joystick −", "right", 2, 0x01, "fine:stage"),
    button("stageCoarse", "Joystick +", "right", 2, 0x02, "coarse:stage"),
    button("darkField", "Dark field", "right", 2, 0x04, "pair:df"),
    button("diffraction", "Diffraction", "right", 2, 0x08, "diffraction"),
    button("wobbler", "Wobbler", "right", 2, 0x10, "wobbler"),
    button("eucentric", "Eucentric focus", "right", 2, 0x20, "standardFocus"),
    button("R1", "R1", "right", 2, 0x40, "screen", true),
    button("R2", "R2", "right", 2, 0x80, "resetDefocus", true),
    button("R3", "R3", "right", 3, 0x01, "spotUp", true),
    relative("focus", "Focus", "right", 14, 1, "focus", 0.25, "focus", "encoders"),
    relative("focusStep", "Focus step", "right", 15, -1, "focusStep", 1, "focus", null),
    relative("magnification", "Magnification", "right", 16, 1, "magnification", 1, null, null),
    relative("mfY", "Multifunction Y", "right", 17, 1, "stigY", 0.25, "multifunction", "encoders", true),
    {id: "alpha", label: "Alpha tilt", slot: "left", kind: "level", target: "alpha", group: "stage", sensitivity: "pressure", gain: 1},
    {id: "beta", label: "Beta tilt", slot: "left", kind: "level", target: "beta", group: "stage", sensitivity: "pressure", gain: 1},
    {id: "z", label: "Stage Z", slot: "right", kind: "level", target: "z", group: "stage", sensitivity: "pressure", gain: 2},
    {id: "joystick", label: "Stage joystick", slot: "right", kind: "stick", target: "stage", group: "stage", sensitivity: "joystick", gain: 10},
  ];
  const pressure = (data, byte) => Math.min(data.getUint8(byte) / 15, 1);
  const SCALES = {trackball: 1, joystick: 1, encoders: 1, pressure: 1};
  const MAGNIFICATION_COUNTS_PER_STEP = 4;
  const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
  // Defaults of earlier versions: a saved binding that still equals one of them takes the new default.
  const OLD_DEFAULTS = {L1: ["pair:ap"], L2: ["aperture", "pair:stig"], L3: ["pair:dir"], R1: ["toggleSteps"], R2: ["beam", "screen"], R3: ["toggleSteps", "beam"]};
  const VERSION = 2;
  function defaults(){
    return {
      version: VERSION,
      bindings: Object.fromEntries(controls.filter(c => c.configurable).map(c => [c.id, c.action || c.target])),
      scales: {...SCALES}, deadZone: 0.08, invertX: false, invertY: false,
    };
  }
  function createState(saved, catalog){
    const actions = {
      ...catalog.actions,
      "pair:ap": {label: "Multifunction → selected aperture"},
      "pair:stig": {label: "Multifunction → selected stigmator"},
      "pair:dir": {label: "Multifunction → selected direct alignment"},
      "pair:df": {label: "Multifunction → beam tilt (dark field)"},
      toggleSteps: {label: "Step size Fine/Coarse (all knobs and the page)"},
    };
    const targets = {...catalog.targets, focus: {...catalog.targets.focus, configurable: false}};
    const uiCatalog = {actions, targets};
    let settings = defaults();
    const groups = Object.fromEntries(controls.filter(c => c.group).map(c => [c.group, false]));
    if (saved && typeof saved === "object"){
      for (const control of controls.filter(c => c.configurable)){
        const id = saved.bindings?.[control.id], choices = control.kind === "button" ? actions : targets;
        if (Object.hasOwn(choices, id) && choices[id].configurable !== false) settings.bindings[control.id] = id;
      }
      // Upgrade earlier default assignments to the Titan ones without overwriting customized assignments.
      if (saved.version !== VERSION){
        const fresh = defaults().bindings;
        for (const [id, old] of Object.entries(OLD_DEFAULTS)) if (old.includes(saved.bindings?.[id])) settings.bindings[id] = fresh[id];
      }
      for (const name of Object.keys(SCALES)){
        const value = saved.scales?.[name];
        if (Number.isFinite(value)) settings.scales[name] = clamp(value, 0.25, 4);
      }
      if (Number.isFinite(saved.deadZone)) settings.deadZone = clamp(saved.deadZone, 0, 0.3);
      settings.invertX = saved.invertX === true; settings.invertY = saved.invertY === true;
    }
    const binding = control => settings.bindings[control.id] ?? control.action ?? control.target;
    // Pairs both multifunction knobs with a target family (ap, stig, dir, df, bs) or releases them ("none").
    // only: change them only while they are paired with that family (e.g. the direct alignment's Off button).
    function pair(target, only){
      const knobs = controls.filter(c => c.configurable && c.kind === "relative");
      if (only && !knobs.some(c => settings.bindings[c.id] === only + c.axis)) return false;
      for (const c of knobs) settings.bindings[c.id] = target === "none" ? "none" : target + c.axis;
      return true;
    }
    const setSteps = coarse => { Object.keys(groups).forEach(group => { groups[group] = coarse; }); };
    return {
      pair, setSteps,
      get settings(){ return settings; }, groups, binding, catalog: uiCatalog,
      reset(){ settings = defaults(); Object.keys(groups).forEach(group => { groups[group] = false; }); },
      press(control){
        const id = binding(control);
        if (id.startsWith("fine:") || id.startsWith("coarse:")){
          const [step, group] = id.split(":"); groups[group] = step === "coarse";
        } else if (id === "toggleSteps"){
          const coarse = !Object.values(groups).every(Boolean);
          setSteps(coarse);
          return {steps: coarse};
        } else if (id.startsWith("pair:")){
          pair(id.split(":")[1]);
          return {rebound: true, action: control.id === "stigmator" ? "showStigmators" : null};
        } else return {action: id};
        return {};
      },
      adjust(control, value, dt){
        const target = binding(control), coarse = !!groups[control.group];
        if (target === "none") return null;
        if (target === "focusStep"){
          if (value) groups.focus = value > 0;
          return null;
        }
        const scale = settings.scales[control.sensitivity] || 1;
        if (control.kind === "stick"){
          if (!value) return null;
          let [x, y] = value;
          const length = Math.hypot(x, y);
          if (length <= settings.deadZone) return null;
          const radius = (clamp(length, 0, 1) - settings.deadZone) / (1 - settings.deadZone);
          const gain = control.gain * scale * dt * radius / length;
          x *= gain * (settings.invertX ? -1 : 1); y *= gain * (settings.invertY ? -1 : 1);
          return {target, value: [x, y], coarse};
        }
        if (!value) return null;
        let gain = control.gain * scale * (control.kind === "level" ? dt : 1);
        if (target.endsWith("X") && settings.invertX || target.endsWith("Y") && settings.invertY) gain *= -1;
        return {target, value: value * gain, coarse};
      },
    };
  }
  function createDecoder(side){
    let sequence = null, joystick = side === "right" ? [0, 0] : null;
    let magnificationCounts = 0;
    return {
      reset(){ sequence = null; joystick = null; magnificationCounts = 0; },
      center(){ if (side === "right") joystick = [0, 0]; },
      invalidate(){ joystick = null; magnificationCounts = 0; },
      get canCenter(){ return side === "right"; },
      get needsCenter(){ return side === "right" && joystick === null; },
      decode(reportId, data){
        if (reportId !== 0 || data.byteLength !== 20) throw new Error("Expected an unnumbered 20-byte FEI HPC2 report.");
        const next = data.getUint8(1);
        const duplicate = next === sequence;
        const gap = sequence !== null && next !== (sequence + 1) % 256;
        sequence = next;
        if (gap){ joystick = null; magnificationCounts = 0; }
        const readings = {};
        for (const control of controls){
          if (control.slot !== side) continue;
          if (control.kind === "button") readings[control.id] = !!(data.getUint8(control.byte) & control.mask);
          if (control.kind === "relative") readings[control.id] = duplicate ? 0 : data.getInt8(control.byte) * control.sign;
        }
        if (side === "left"){
          readings.alpha = pressure(data, 6) - pressure(data, 7);
          readings.beta = pressure(data, 4) - pressure(data, 5);
        } else {
          // Accumulate encoder counts across reports; emit whole magnification detents.
          magnificationCounts += readings.magnification;
          readings.magnification = Math.trunc(magnificationCounts / MAGNIFICATION_COUNTS_PER_STEP);
          magnificationCounts -= readings.magnification * MAGNIFICATION_COUNTS_PER_STEP;
          readings.z = pressure(data, 5) - pressure(data, 4);
          if (joystick){
            joystick[0] += data.getInt8(12);
            joystick[1] -= data.getInt8(13);
          }
          readings.joystick = joystick ? joystick.map(v => v / 90) : null;
        }
        return {readings, gap};
      },
    };
  }
  window.TwinControls.register({
    id: "fei-hpc2", name: "FEI HPC2", reference: new URL("fei-panels.svg", document.currentScript.src).href,
    slots: [{id: "left", label: "Left panel"}, {id: "right", label: "Right panel"}],
    match(device){
      if (device.vendorId !== 0x0f3f || !device.collections.some(c => c.usagePage === 0xff00 && c.usage === 1)) return null;
      return ({256: "left", 257: "right"})[device.productId] || null;
    },
    controls, createDecoder, createState, createUI: window.FEIHPC2UI,
  });
})();
