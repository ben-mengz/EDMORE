import { test } from 'node:test'
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

// The Data panel's file reader (runtime/edmore_data.py) runs in the app's Python. Its checks make small PNG, TIFF,
// .npy, DM3/DM4 and EMD files and read them back; they need numpy, Pillow and h5py, so they run when
// EDMORE_TEST_PYTHON names such a Python (for example the installed runtime's venv\Scripts\python.exe).
const python = process.env.EDMORE_TEST_PYTHON
const here = dirname(fileURLToPath(import.meta.url))

test('the data reader reads every format it offers', { skip: python ? false : 'set EDMORE_TEST_PYTHON to run' }, () => {
  const out = execFileSync(python, [join(here, '..', 'runtime', 'check_edmore_data.py')], { encoding: 'utf8', env: { ...process.env, PYTHONIOENCODING: 'utf-8' } })
  assert.match(out, /^ok: \d+ files read/m)
})
