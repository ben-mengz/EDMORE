// Try the plugin without the assistant: node try.mjs (needs the app open and twin_devices.py running).
// Set PYTHON to a Python with PyTango, for example PYTHON=~/tango-env/bin/python node try.mjs
const registered = []
const ctx = { tools: { register(tool) { registered.push(tool); return () => {} } } }
const plugin = await import('./index.js')
plugin.apply(ctx, { python: process.env.PYTHON })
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
