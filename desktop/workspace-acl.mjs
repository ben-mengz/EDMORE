// On Windows the assistant's shell (pwsh) runs in a sandbox that, before each command, adds its own write grant and a
// Low integrity label to the workspace folder. Setting that label needs full control of the folder. Under the user's
// own folder (C:\Users\<name>) the user has it; on another drive the folder often inherits only "Modify" for
// Authenticated Users (for example F:\ with its default ACL), and every shell command then fails with
// "SetNamedSecurityInfoW failed (Win32 5)". The app therefore gives the current user full control of its own
// workspace folder, and of nothing else.
import { execFile } from 'node:child_process'
import { promisify } from 'node:util'

const run = promisify(execFile)

/** The current user's SID from the output of `whoami /user /fo csv /nh` ("domain\user","S-1-5-..."). */
export function parseUserSid(output) {
  const match = /"(S-1-[0-9-]+)"\s*$/m.exec(String(output ?? '').trim())
  return match ? match[1] : undefined
}

/** icacls arguments that give one SID full control of a folder, inherited by everything inside it. */
export function icaclsGrantArgs(folder, sid) {
  if (!folder || !/^S-1-[0-9-]+$/.test(sid ?? '')) throw new Error('A folder and a SID are needed')
  return [folder, '/grant', `*${sid}:(OI)(CI)F`]
}

/** Gives the current user full control of the workspace folder. Never throws: a failure is logged and the app goes on. */
export async function grantWorkspaceToUser(folder, { platform = process.platform, exec = run, log = console.warn } = {}) {
  if (platform !== 'win32') return false
  try {
    const { stdout } = await exec('whoami', ['/user', '/fo', 'csv', '/nh'], { windowsHide: true })
    const sid = parseUserSid(stdout)
    if (!sid) throw new Error(`no SID in whoami output: ${String(stdout).trim()}`)
    await exec('icacls', icaclsGrantArgs(folder, sid), { windowsHide: true })
    return true
  } catch (error) {
    log(`Could not give the user full control of the workspace folder ${folder}: ${error.message}`)
    return false
  }
}
