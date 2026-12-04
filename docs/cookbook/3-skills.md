# 3. Import a skill

[Cookbook](README.md) · Previous: [2. Use the MCP servers](2-mcp.md) · Next: [4. Install a plugin](4-plugins.md)

A skill is a Markdown file, `SKILL.md`, that tells the assistant when and how to do a task with the tools it already
has. It holds no code. Use a skill when the tools exist (here: the twins' MCP tools) and you want the assistant to use
them in a fixed, checked order.

## The example: an SEM focus check

[`examples/sem-focus-check/SKILL.md`](examples/sem-focus-check/SKILL.md):

```markdown
---
name: sem-focus-check
description: "Check and fix the focus of the SEM digital twin, and show a before/after picture. Use when the user asks whether the SEM image is sharp, to focus the SEM, or for a quick SEM focus check."
metadata:
  display_name: SEM focus check
  version: "1.0.0"
---

## When to use

The user asks to focus the SEM, whether the SEM image is sharp, or for a quick SEM focus check. ...

## Steps

1. Call `mcp__sem_twin__microscope_status`. Note the magnification, working distance (WD) and detector.
2. If the magnification is below 5 kx, set it to 20 kx with `mcp__sem_twin__set_imaging` (`magnification: 20000`) ...
3. Take a picture with `mcp__sem_twin__acquire_image` (`store: 1`). Show it and keep its WD as "before".
4. Run `mcp__sem_twin__auto_function` with `kind: "focus"`.
5. Take a second picture the same way. Show it.
6. Answer in three lines: WD before and after in mm, how far focus moved in µm, and whether the second picture is
   visibly sharper. ...

## Rules

- Change nothing except magnification and focus.
- If a tool fails, show its error and stop; do not retry more than once.
```

What matters:

| Part | Why |
|---|---|
| `name` | Lower case with hyphens; the folder and the id of the skill |
| `description` | The assistant reads only this to decide whether the skill fits. Say what it does **and** when to use it, in the user's words |
| `## Steps` | Name the exact tools (`mcp__<server>__<tool>`) and arguments. Numbered steps are followed more reliably than prose |
| `## Rules` | What the assistant must not do |

## Import it

1. Control panel → **Skills** → **Import SKILL.md**, and choose the file.
2. The form shows the skill's name, description and instructions. Change anything you like, then **Save Skill**.
3. The skill now shows as **SEM focus check · Custom · Skills** in the list. It is saved in the data folder under
   `dsh/edmore/skills/sem-focus-check/`, and it is kept when you update the app.

Check that the assistant has it: in the workspace, **Settings → Skills** lists `sem-focus-check` with its description.
(Or, with the app open: `curl http://127.0.0.1:7480/api/edmore/skills`.)

**Add Skill** on the same page writes a new skill in the form instead of importing a file.

The app ships one built-in example, **SEM picture (example)** (`sem-picture`): three steps, one tool. Select it and
press **Duplicate** to start a skill of your own from it.

## Use it

In the workspace, ask for example:

- `Is the SEM image sharp?`
- `Focus the SEM and show me before and after.`

The assistant picks the skill from its description and follows the steps. The tool calls it makes are the same ones
[recipe 2](2-mcp.md#from-python-an-autofocus-through-mcp) runs from Python, where moving the focus by 40 µm and running
the autofocus brought the WD back from 5.447 mm to 5.409 mm (the true focus is at 5.407 mm).

## Tips

- Try the steps yourself first, with the [tool editor's Run](2-mcp.md#change-the-tools-the-assistant-gets) or a
  short script, so you know each call works with those arguments.
- If the assistant does not pick your skill, make the description closer to how people ask.
- A skill can only use tools that exist. To add a tool, change the MCP code ([recipe 2](2-mcp.md#change-the-tools-the-assistant-gets)),
  write a Workbench function ([recipe 5](5-workbench.md)) or a plugin ([recipe 4](4-plugins.md)).

## Next

- [4. Install a plugin](4-plugins.md): add a tool in JavaScript
