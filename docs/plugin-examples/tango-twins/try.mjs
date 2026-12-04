// Try the plugin without the assistant: node try.mjs (needs the app open and twin_devices.py running).
// Set PYTHON to a Python with PyTango, for example PYTHON=~/tango-env/bin/python node try.mjs
// Without PYTHON it works as in the app: give it EDMORE_PYTHON (the app's Python), EDMORE_UV and EDMORE_DATA_DIR, and it
// installs PyTango and starts its own device server. The settings page needs the assistant's web server, so it is
// left out here (webServer is undefined).
const registered = []
const stops = []
const ctx = { tools: { register(tool) { registered.push(tool); return () => {} } }, effect: start => stops.push(start()) }
const plugin = await import('./index.js')
plugin.apply(ctx, { python: process.env.PYTHON })
await new Promise(resolve => setTimeout(resolve, 500))   // the plugin reads its settings.json first
const tool = registered[0]
for (const args of [
  { device: 'tem' },
  { device: 'tem', command: 'prepare_column' },
  { device: 'tem', attribute: 'defocus', value: -5e-8 },
  { device: 'tem', command: 'set_magnification', value: 74000 },
  { device: 'tem', command: 'acquire_image', value: 512 },
  { device: 'sem', command: 'get_status' },
  { device: 'sem', attribute: 'working_distance' },
  { device: 'sem', command: 'grab', value: 512 },
]) console.log(JSON.stringify(args), '->', JSON.stringify(await tool.execute(args)))
for (const stop of stops) stop()
