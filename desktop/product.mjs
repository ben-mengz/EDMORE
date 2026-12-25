// The app's name and the folder that holds its data.
import { existsSync } from 'node:fs'
import { join } from 'node:path'

export const productName = 'EDMORE'
// Not "EDMORE" alone: the EDMORE that drives a real microscope is another app and keeps its data in a folder of that name.
export const dataName = 'EDMORE Desktop'
// The app was called "Microscopy Hackathon 3" up to 0.5.0.
export const formerDataName = 'Microscopy Hackathon 3'

// Data saved under the former name stays where it is, so models, keys, plugins and conversations are kept. One folder
// also means one instance: the former app and this one use the same ports and cannot run at the same time.
export function dataFolder(appData, { exists = existsSync } = {}) {
  const folder = join(appData, dataName), former = join(appData, formerDataName)
  return !exists(folder) && exists(former) ? former : folder
}
