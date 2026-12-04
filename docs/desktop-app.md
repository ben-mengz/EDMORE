# Desktop app

[Documentation home](../README.md) · [Architecture](architecture.md) · [Development](development.md)

How the app is packaged, what first run does, and how it behaves when updated. The code is in [`desktop/`](../desktop).

## What is in the installer

[![What the installer holds and what downloads on first run](diagrams/installer-contents.png)](diagrams/installer-contents.png)

Private code ships in the installer, so users need no access to private repositories. Public dependencies download on
first launch, pinned by `client/package-lock.json` and `desktop/runtime/requirements.lock` with hashes.

| Choice | Reason |
|---|---|
| Bundled official Node 24, not Electron's Node | The Harness loader accepts only specific Electron builds, so sharing would tie Electron updates to it |
| `npm ci --ignore-scripts` | Third-party install scripts do not run on user machines; the one needed effect, a `node-pty` permission, is applied directly |
| Install into the final folder, `ready.json` last | Python environments cannot be moved. A folder without the marker is wiped on the next try |
| Runtime `<id>` hashes all content | A code-only change must also replace the runtime |

## First run

[![What happens at launch](diagrams/first-run.png)](diagrams/first-run.png)

The installer is [`desktop/runtime-install.mjs`](../desktop/runtime-install.mjs), and the setup window is
[`desktop/setup.mjs`](../desktop/setup.mjs).

## Updates

Any content change gives a new runtime, so opening a new version repeats the download. On that launch the app also:

- points the profile at the new runtime, which the client otherwise refuses
- reinstalls your plugins, and lists any that failed on the Plugins page
- keeps sessions, settings, credentials, ports, edited MCP tools and skills

## Windows

| Window | Role |
|---|---|
| Control panel | The app's home, opened at launch: twins and ports, tool editor, MCP servers, plugins, skills, models, settings; `Cmd+,` or the menu bar icon |
| Workspace | Conversation, opened at launch |
| TEM digital twin | Its page holds the simulation; hidden, shown with **Open twin** |
| SEM digital twin | A view of the simulation; shown with **Open twin** |
| Python Workbench | One per twin, opened from its card |

The app keeps running in the menu bar after its windows close. To stop everything, use **Quit Completely** in the
menu bar (Windows: system tray) icon or the app menu, or press `Cmd+Q` (Windows: `Ctrl+Q`).

## Design system

Colours and fonts are defined once, in `client/packages/webui/static/tokens.css`, and `desktop/renderer/tokens.css` is
an identical copy, which a test enforces. Components use tokens only, so dark mode follows the system.

Interface text is English by default. The control panel uses `desktop/locale.mjs`. The workspace translates by exact
source text in `client/packages/webui/static/i18n.js`, and never translates user content, model output or logs.

## Build

Build each installer on its own platform:

```bash
cd desktop && npm ci && npm run package:mac -- --arm64      # on a Mac
cd desktop && npm ci && npm run package:win                 # on Windows (PowerShell or cmd)
```

`prepackage` assembles `desktop/payload` from tracked and unignored files, checks for private files, and verifies each
tool download by SHA-256. See [Development](development.md).

The runtime carries the two twins (`vendor/talos-twin`, `vendor/sem-twin`), the MCP launcher and client
(`desktop/runtime/twin_mcp.py`, `mcp_call.py`) and the Python lock file, which pins `fastmcp`. Nothing else is built.

## Not yet done

- **Signing:** installers are not signed with a paid certificate (macOS builds are ad-hoc signed and not notarized), so
  Gatekeeper and SmartScreen warn on first open. [Getting started](getting-started.md#install) shows users how to open
  the app anyway. No certificate is planned.
- **Windows:** the build is set up for Windows; test each new installer there before sharing it.
- **Linux:** the target is configured but not built or tested.
- **AutoScript wheels** are bundled. Confirm the licence before distributing outside the group.
- **Auto-update** is not implemented. Users install each new version by hand; see
  [Get a new version](getting-started.md#get-a-new-version).
