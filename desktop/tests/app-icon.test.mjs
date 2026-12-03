import test from 'node:test'
import assert from 'node:assert/strict'
import { existsSync, readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const root = join(dirname(fileURLToPath(import.meta.url)), '..')
const { build } = JSON.parse(readFileSync(join(root, 'package.json'), 'utf8'))

test('every installer target points at an icon that exists', () => {
  for (const target of ['mac', 'win', 'linux']) {
    assert.ok(build[target].icon, `${target} has no icon, so it would ship the default Electron icon`)
    assert.ok(existsSync(join(root, build[target].icon)), `${build[target].icon} is missing`)
  }
})
