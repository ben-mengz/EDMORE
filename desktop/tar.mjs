// The tar to run. On Windows it is the system's own bsdtar (System32\tar.exe, Windows 10 and later), named by its full
// path: in Git Bash or with MSYS on the PATH, "tar" is GNU tar, which reads "C:\..." as a remote host
// ("Cannot connect to C: resolve failed") and cannot unpack .zip files.
import { existsSync } from 'node:fs'
import { join } from 'node:path'

export function tarCommand(platform = process.platform, env = process.env, exists = existsSync) {
  if (platform !== 'win32') return 'tar'
  const system = join(env.SystemRoot || env.SYSTEMROOT || env.windir || 'C:\\Windows', 'System32', 'tar.exe')
  return exists(system) ? system : 'tar'
}
