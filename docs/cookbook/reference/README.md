# Reference

[Cookbook](../README.md)

Everything the two twins offer, generated from the app's code. The recipes show how to use it; these pages list all of it.

| Page | What it lists |
|---|---|
| [MCP tools of both twins](mcp-tools.md) | All 18 tools of `tem_twin` and all 15 of `sem_twin`, with every argument, its type, default and meaning |
| [TEM twin: the AutoScript API](tem-api.md) | Every object, property and method of the AutoScript TEM client, and what the twin does with each (simulated, kept, or accepted); the twin-only calls and `twin.*` keys |
| [SEM twin: the SmartSEM EM API](sem-api.md) | The EM API methods, the twin-only `Twin*` methods, every `AP_*` parameter, `DP_*` state and `CMD_*` command with unit and access, and the return codes |

## Keep them up to date

The pages are written by [`generate.py`](generate.py), which reads the twins' code and both MCP servers without
connecting to anything. After changing a twin or an MCP server, run it with
[the app's Python](../README.md#two-things-every-recipe-uses) (or any Python with the runtime's packages) from the
repository:

```sh
python docs/cookbook/reference/generate.py           # rewrite the pages
python docs/cookbook/reference/generate.py --check   # only check: exit 1 if a page is out of date
```

Tools you add in a Workbench's **MCP tools** tab, or with **Expose to MCP**, live in your data folder, not in the repository, so they are not on these
pages.
