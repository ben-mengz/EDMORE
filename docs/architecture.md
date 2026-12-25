# Architecture

[Documentation home](../README.md) · Next: [Digital twins](digital-twin.md) · [Ports, MCP servers and the MCP tools](twins-ports-and-tools.md) · [Harness design](harness-design.md)

EDMORE is one desktop app with two parts: an **assistant** (the Harness) and **two digital twins**, a
simulated TEM and a simulated SEM. Each twin brings its own MCP server, and the assistant reaches the twins only through
those servers. Other harnesses can use the same servers, and scripts can drive each twin through its own API.

## System overview

```mermaid
flowchart LR
  subgraph app[EDMORE]
    panel[Control panel]
    assistant[Assistant<br/>127.0.0.1:7480]
    subgraph tem[TEM twin]
      temmcp[MCP server :8000]
      temapi[OpenScript :7524]
      temwb[Workbench :8780]
    end
    subgraph sem[SEM twin]
      semmcp[MCP server :8001]
      semapi[EM API :8300]
      sempage[Page :8310]
      semwb[Workbench :8320]
    end
  end
  assistant -- MCP --> temmcp --> temapi
  assistant -- MCP --> semmcp --> semapi
  other[Other harness<br/>Claude Code, Codex, ...] -- MCP --> temmcp
  other -- MCP --> semmcp
  script[Your Python script] --> temapi
  script --> semapi
```

| Boundary | Interface | Notes |
|---|---|---|
| Assistant to twin | MCP over streamable HTTP | Built-in servers `tem_twin` and `sem_twin`; tools appear as `mcp__tem_twin__<tool>` |
| Other harness to twin | The same MCP servers | No token; loopback only |
| MCP server to twin | OpenScript (TEM), SmartSEM EM API (SEM) | The twins' own clients; a script uses the same API |

Every default port is listed in [Ports, MCP servers and the MCP tools](twins-ports-and-tools.md#ports), and all can be
changed in the control panel.

## Processes

Started by the app. All listen on `127.0.0.1` only.

| Process | Started | Stops with | Port |
|---|---|---|---|
| Electron app | You open it | Quit | none |
| TEM twin (`python -m tem_twin3`) | App launch, or **Start twin** | **Stop twin**, or app | OpenScript 7524, Workbench 8780, page link chosen per run |
| TEM MCP server (`twin_mcp.py tem_twin3`) | With the TEM twin, and after a save in its Workbench's MCP tools tab | With the twin | 8000 |
| SEM twin (`python -m sem_twin`) | App launch, or **Start twin** | **Stop twin**, or app | EM API 8300, page 8310, Workbench 8320 |
| SEM MCP server (`twin_mcp.py sem_twin`) | With the SEM twin, and after a save in its Workbench's MCP tools tab | With the twin | 8001 |
| Harness client (the assistant) | App launch, after both twins | App | 7480 |

At launch both twins and their MCP servers start first, so the assistant finds both servers when it starts.

## Where data lives

Under `Application Support/EDMORE Desktop` on macOS (the Electron user data folder on other systems, for
example `%APPDATA%\EDMORE Desktop` on Windows):

If the app was installed as "Microscopy Hackathon 3" (up to 0.5.0) before, it goes on using the folder of that name
([`desktop/product.mjs`](../desktop/product.mjs)).

| Path | Contents | Survives an update |
|---|---|---|
| `runtime/<id>/` | Installed client, twins, MCP launcher, Python environment | No, replaced |
| `dsh/` | Sessions, model settings, credentials, profile | Yes |
| `ports.json` | Your ports | Yes |
| `tools/` | Your edited MCP tool code (`tem_mcp_server.py`, `sem_mcp_server.py`) | Yes |
| `workbench/tem`, `workbench/sem` | Your Python Workbench functions | Yes |
| `plugins/` | Your plugin selection, MCP servers and switches | Yes |

User plugins are installed into `runtime/<id>/client/node_modules`, so they are reinstalled after an update.
The app never reads or writes `~/.dsh`, which belongs to a source checkout of EDMORE.

## Trust boundaries

- **Everything is local.** Every port listens on `127.0.0.1`, and the MCP servers and Workbenches need no token. Any
  program on this computer running as you can drive the twins. That is the point of a playground, and the twins reach no
  hardware.
- **Voice control works outside the twins.** `/talk` uses the real mouse and keyboard in any program on the screen, from
  the moment the user types it until they end it ([recipe 12](cookbook/12-voice-control.md)).
- **The Workbenches (with their MCP tools tab) run arbitrary Python** on this computer, as you.
- **There is no per-call confirmation.** The assistant runs twin tools without asking.
- **User plugins are trusted code.** They run inside the assistant process. See
  [security](cordis-plugins.md#security).

## What this package leaves out

The desktop package is the Harness with the two twins. These parts of EDMORE stay in the source tree but are left out
of the app (`desktop/main.mjs` forces them off or does not load them):

| Left out | Effect |
|---|---|
| Real microscopes, Tango and the device services | The app reaches only the two twins |
| Wiki, remote connection, login and multiple users | One local user, no knowledge base |
| Plan Judge, also called the Workflow Engine | No plans, approvals of plans, or workflow UI |
| Jev decisions | No calls to the external Jev service |
| Computer use (`cua-driver`) | The assistant sees and drives your desktop only through `/talk`, which you start |
| OpenAI provider | Hidden from the model list; use an OpenAI-compatible model instead |

## Read next

- [Digital twins](digital-twin.md): what the twins simulate and how the app hosts them
- [Ports, MCP servers and the MCP tools](twins-ports-and-tools.md)
- [Harness design](harness-design.md): how the assistant is composed
- [Desktop app](desktop-app.md): packaging and first run
