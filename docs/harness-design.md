# Harness design

[Documentation home](../README.md) · [Architecture](architecture.md) · Next: [Developing Cordis plugins](cordis-plugins.md)

This document explains the assistant side of the app: what DeepSeek Harness is, how EDMORE is built on it, and how the
pieces fit. It is for people changing or extending the assistant.

Versions described here: `@deepseek-ai/dsh` 0.2.1-rc.5 and `@deepseek-ai/cordis` 4.0.5, pinned in
[`client/package-lock.json`](../client/package-lock.json). Each Harness package has its own README under
`client/node_modules/@deepseek-ai/<package>/README.md`, and those are the authority for package behaviour.

## What DeepSeek Harness is

[DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness) (`dsh`, MIT licensed) is an agent runtime made of
plugins. It has no fixed application: the agent loop, tools, sessions, model providers, the web server and the UI are
all separate packages, and a **profile** chooses which ones run. Terminal, web, headless and SDK apps are different
profiles of the same launcher.

Three ideas cover most of it:

| Idea | What it is | Where |
|---|---|---|
| **Plugin** | A Cordis module that uses and provides services | `name`, `inject`, `apply` |
| **Bundle** | A package holding a `cordis.patch.yml`: a list of plugins with their configuration | `dsh.bundle` in `package.json` |
| **Profile** | An ordered list of bundles plus your overrides | `$DSH_HOME/profiles/<name>/` |

EDMORE is a Harness application: one bundle, several plugin packages, and the profile `edmore-client`. It does not fork
the Harness or run a second agent runtime.

## Cordis in one page

[Cordis](https://github.com/cordiverse/cordis) is the plugin framework underneath. The Harness uses a build published
as `@deepseek-ai/cordis`.

- **Context (`ctx`)** is what a plugin receives. It reaches services and registers things.
- **Services** are shared objects on the context, such as `ctx.tools` or `ctx.agents`. A plugin provides one with
  `ctx.provide('name', value)`.
- **`inject`** lists the services a plugin needs. Cordis holds the plugin as *pending* until they all exist, which gives
  start-up ordering without anyone writing an order.
- **Fibers** own lifecycle. Everything a plugin registers is cleaned up when its fiber is disposed, so plugins can be
  reloaded or turned off.
- **Events** go through `ctx.on`, `ctx.emit`, `ctx.serial` and similar.

[![Plugins meet through a shared service](diagrams/cordis-services.png)](diagrams/cordis-services.png)

## How a profile is composed

Boot builds one plugin tree by layering patches over an empty root, in this order. Later layers win.

[![The four patch layers that compose a profile](diagrams/profile-layers.png)](diagrams/profile-layers.png)

A patch is a YAML list. Each row either inserts plugins or changes an existing row by `id`:

```yaml
- insert:
    - id: my-plugin
      name: my-plugin-package
      config: { greeting: Hello }
- id: computer-use
  disabled: true
```

Values may be computed at boot with `!!js`, for example `!!js dshHomePath('edmore/events.jsonl')`.

Useful commands, run from `client/` with `DSH_HOME` set:

```sh
npx dsh --profile edmore-client --dump-config         # the composed tree
npx dsh --profile edmore-client --dump-config-schema  # accepted configuration
```

## How a turn runs

[![How one conversation turn runs](diagrams/agent-turn.png)](diagrams/agent-turn.png)

The orchestrator is the agent role you talk to. `maxParallelToolCalls` is 1 in this profile, so tools run one at a time.
A failed tool call becomes a normal `Error: <message>` result for the model and does not end the turn.

## The tool pipeline

`dsh-tools` provides `ctx.tools`. Registering a tool is enough for it to reach the model.

[![The stages of a tool call](diagrams/tool-pipeline.png)](diagrams/tool-pipeline.png)

| Hook | Use it for |
|---|---|
| `ctx.tools.restrict({ allow })` | Hide tools from one agent; hidden tools cost no prompt tokens |
| `tools/pre-execute` event | Decide allow, deny or ask |
| `ctx.tools.guard(fn)` | Owner policy that later listeners cannot override |
| `tools/execute` event | Wrap dispatch for timeouts or metrics |

EDMORE uses these directly; role allowlists use `restrict`.

## MCP

`dsh-mcp-client` connects to external MCP servers. Tools appear as `mcp__<server>__<tool>`. In this app the two
twins' own MCP servers are built in as servers `tem_twin` and `sem_twin`: the desktop app adds one `dsh-mcp-client`
entry for each (streamable HTTP, `http://127.0.0.1:<port>/mcp`) to the profile patch, unless you switch it off under
**MCP servers**. Servers you connect there are added the same way. See
[Ports, MCP servers and the MCP tools](twins-ports-and-tools.md).

## Skills

`dsh-skill` keeps one catalog of task instructions, and `dsh-skill-filesystem` reads `SKILL.md` files from
`client/skills/` and custom folders. A skill is guidance for the model, not code. Skills that declare a
`references/workflow.yaml` also carry an EDMORE workflow contract, which only applies when the Workflow Engine is on.
In this package they act as ordinary skills.

## Models and credentials

`@deepseek-ai/dsh-edmore-runtime` manages provider profiles and stores them in `$DSH_HOME/edmore/llm-providers.json`.
Keys are held by `dsh-credentials-local` in `$DSH_HOME/edmore/.credentials.yaml`, by reference name, and never in
profile files.

| Provider | Source | Notes |
|---|---|---|
| HU LLM (`llm3-hu`, model `llm3`) | Built in | **Default in the app.** Needs no personal key |
| Claude | `@edmore/plugin-claude` | Needs `ANTHROPIC_API_KEY` in Settings |
| Bonsai, Strata | Feature plugins | Deployment dependent |
| OpenAI | Built in | Hidden in the app with `EDMORE_HIDDEN_PROVIDERS` |

`EDMORE_DEFAULT_PROVIDER` and `EDMORE_HIDDEN_PROVIDERS` are set by the desktop app. A source client without them keeps
its previous behaviour.

## EDMORE on the Harness

Everything below lives in [`client/packages/`](../client/packages).

[![EDMORE packages on top of DeepSeek Harness](diagrams/edmore-packages.png)](diagrams/edmore-packages.png)

| Package | Responsibility |
|---|---|
| `backend-profile` | The EDMORE bundle: its `cordis.patch.yml` is the plugin list |
| `core` | Required. Provides `edmoreEvents`, `edmoreActions`, `edmoreToolPolicy`, `edmoreTasks`, `edmoreCapabilities`, `edmoreConversationExtensions` |
| `runtime` | Model providers and agent roles; runs agents on the native loop |
| `backend` | HTTP API under `/api/edmore` |
| `webui` | The workspace page |
| `optional-feature` | Loads a feature, and reports its status instead of stopping the app if it fails |
| `workspace`, `session-state` | Projects, conversations and persisted evidence |
| `mcp-bridge` | Connects MCP tools to EDMORE events and policy |
| `plugin-*` | Feature packages with a `plugin.json` manifest; see [feature plugins](../client/docs/feature-plugins.md) |

### Agent roles

| Role | Tools | Used in the app |
|---|---|---|
| `orchestrator` | All | Yes, this is the assistant |
| `title_generator` | None | Yes, names conversations |
| `planner`, `judge`, `executor:*` | Restricted by `allowedToolNamesForRole` | No, Workflow Engine only |

### Capabilities

`GET /api/edmore/capabilities` reports each feature's status: `ready`, `unavailable`, or for optional features also
`loading`, `blocked` and `failed`. The workspace uses this to adapt: with `edmore-plan-judge` unavailable it adds the `no-workflow` class and hides all Workflow UI. A capability
showing `unavailable` can be normal.

### Conversation extensions

`edmoreConversationExtensions` lets a plugin add a panel to the workspace sidebar, keep per-conversation state, add to
the prompt, and deny tool calls. The Instruments panel of `plugin-tango`, in
[`plugin-tango/src/conversation.mjs`](../client/packages/plugin-tango/src/conversation.mjs), is the reference
implementation; it is not loaded in this app.

## Choosing an extension point

| You want to | Use | Code? |
|---|---|---|
| Teach the assistant a procedure | [Skill](../client/skills) | No |
| Connect an existing tool server | Control panel → **MCP servers** → **+ Connect an MCP server** | No |
| Change or add a twin tool | Twin card → **Edit MCP tools** (the Workbench's MCP tools tab), or **Expose to MCP** on a Workbench function | Python |
| Add a tool, event listener or policy | [Cordis plugin](cordis-plugins.md) | JavaScript |
| Add a model provider or desktop feature | [Feature package](../client/docs/feature-plugins.md) | Built into the app |

## Design rules

These are decisions, so check them before changing the design:

- **One control path.** The assistant reaches each twin through that twin's MCP server, not by a second route.
- **The Harness owns execution.** EDMORE extends the native loop and does not run its own.
- **Optional means optional.** A feature can fail or be turned off without stopping the assistant.
- **State has one owner**, and credentials stay out of browsers and shared files.
- **Tools report what happened.** A result never claims more than was verified, and instrument calls are not retried.

## Known limits

- At boot the log reports `tool-fs`, `tool-bash` and `tool-skill` as waiting for the `workingDirectory` service. The
  EDMORE profile does not mount `dsh-working-directory`, so these tools do not activate. Reading and writing local
  files, shell access and the `skill` tool may therefore be missing for the assistant.
- `client/runtime/` is a retired snapshot and is not used at run time.
