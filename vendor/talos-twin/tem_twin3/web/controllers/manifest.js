// Lightweight device identities and asset paths. Paths are relative to this manifest.
window.TwinControls.define({
  id: "fei-hpc2",
  filters: [0x0100, 0x0101].map(productId => ({vendorId: 0x0f3f, productId, usagePage: 0xff00, usage: 1})),
  scripts: ["fei-hpc2/fei-hpc2-ui.js", "fei-hpc2/fei-hpc2.js"],
  styles: ["fei-hpc2/fei-hpc2.css"],
});
