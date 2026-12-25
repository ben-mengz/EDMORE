import test from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { join } from 'node:path'
import { dataFolder, productName } from '../product.mjs'
import { updateChannel } from '../update-channel.mjs'

test('data of the former app name stays in use; a new installation gets its own folder', () => {
  const at = (...names) => ({ exists: path => names.some(name => path === join('/data', name)) })
  assert.equal(dataFolder('/data', at()), join('/data', 'EDMORE Desktop'))
  assert.equal(dataFolder('/data', at('Microscopy Hackathon 3')), join('/data', 'Microscopy Hackathon 3'))
  assert.equal(dataFolder('/data', at('Microscopy Hackathon 3', 'EDMORE Desktop')), join('/data', 'EDMORE Desktop'))
  assert.equal(dataFolder('/data', at('EDMORE')), join('/data', 'EDMORE Desktop'))
})

test('the installer carries the name and app id that this branch updates from', async () => {
  const { build, version } = JSON.parse(await readFile(new URL('../package.json', import.meta.url), 'utf8'))
  assert.equal(build.productName, productName)
  assert.equal(build.appId, updateChannel.bundleId)
  assert.match(`${build.productName}-${version}-arm64.dmg`, updateChannel.product)
  assert.match(`${build.productName} Setup ${version}.exe`, updateChannel.product)
})
