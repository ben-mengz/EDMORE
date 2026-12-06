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

## Install a skill from GitHub, or a whole skill folder

Many skills on GitHub are a folder: `SKILL.md` plus `scripts/`, `references/` or templates it points to. The app keeps
the whole folder, the way Claude Code does: the assistant loads `SKILL.md` first and reads the other files with its
`read` tool when the instructions need them.

- **In the conversation**: paste the link and ask, for example
  `Install this skill: https://github.com/Linwei-Chen/paper-deep-reader-skill/blob/main/SKILL.md`.
  A link to the repository, a folder (`…/tree/…`) or a `SKILL.md` (`…/blob/…`) all work. The assistant calls
  `install_skill`; the conversation shows the skill's name, description and every file it brings, with **Install** and
  **Don't install**. Nothing is installed until you press **Install**. If the repository holds several skills, the
  assistant asks which one. For example, `Install this skill:
  https://github.com/mattpocock/skills/tree/main/skills/engineering/codebase-design` shows this card:

  ![The install card for codebase-design](images/skill-install-card.png)

  After **Install**, the assistant says where the skill went and which files it brought:

  ![codebase-design installed under dsh/edmore/skills](images/skill-installed.png)
- **In the control panel**: **Skills** → **Import folder / zip** (on Windows: **Import folder** or **Import zip**),
  choose the folder or the `.zip` (a GitHub *Download ZIP* works), and confirm.

Installed skills are kept in the data folder under `dsh/edmore/skills/<name>/`.

### Worked example: paper-deep-reader

[paper-deep-reader](https://github.com/Linwei-Chen/paper-deep-reader-skill) writes a guided report on one paper. It
is a whole folder: `SKILL.md`, a `references/` folder the instructions read step by step, and two Python scripts in
`scripts/`. Tested on macOS and Windows with HU llm3:

1. In the workspace, ask:
   `Install this skill: https://github.com/Linwei-Chen/paper-deep-reader-skill/blob/main/SKILL.md`
2. The assistant calls `install_skill`. A card shows **paper-deep-reader**, its own description (this skill's is in
   Chinese), its source, the files it brings (20 files, 201.7 KB, folded) and the scripts it may run, with
   **Install** and **Don't install**, like the card above. Press **Install**.

3. Workspace **Settings → Skills** now lists `paper-deep-reader`.
4. Check that the assistant can run the skill's script. Ask:
   `Run the paper-deep-reader script extract_pdf_assets.py with --help and tell me its subcommands.`
   The assistant runs, with its `bash` tool,

   ```sh
   python3 scripts/extract_pdf_assets.py --help
   ```

   in the skill's folder, and answers that the script has two subcommands: `inventory` (find every figure and table
   in a PDF and save candidate crops) and `crop` (cut one region of a page by hand). On Windows the assistant uses
   its `pwsh` tool and `python` instead of `python3`:

   ![On Windows the assistant runs the skill's script with its pwsh tool](images/skill-script-run.png)

To use it on a paper, attach the PDF or give its link, DOI or title, and ask `Explain this paper with
paper-deep-reader.` The figure crops need PyMuPDF, which the app's Python does not have. Without it the script
stops and says how to run it with PyMuPDF (`uv run --isolated --with pymupdf python …`), and the skill can still write
a text-only report. That part was not tested for this recipe.

When a skill's instructions say to run one of its scripts, the assistant runs it with its shell: `bash` on macOS,
`pwsh` (PowerShell) on Windows. `python` (and on macOS `python3`) there is the app's own Python, with the twins'
packages. The shell runs in a
sandbox: it can read anywhere, but write only in the workspace folder (and the temporary folder), so a script's output
files land in the workspace. The assistant also has `write` and `edit` for files in the workspace.

On Windows the sandbox needs **Full control** of the folder it runs in. The app gives you full control of its own
workspace folder when it starts (only that folder). If a project uses another folder, for example on `F:\`, and the
shell answers `SetNamedSecurityInfoW failed (Win32 5)`, give yourself full control of that folder once: Properties →
Security → your user → Full control, or `icacls "F:\path\to\folder" /grant "%USERNAME%:(OI)(CI)F"`.

## Use it

In the workspace, ask for example:

- `Is the SEM image sharp?`
- `Focus the SEM and show me before and after.`

The assistant picks the skill from its description and follows the steps. The tool calls it makes are the same ones
[recipe 2](2-mcp.md#from-python-an-autofocus-through-mcp) runs from Python, where moving the focus by 40 µm and running
the autofocus brought the WD back from 5.447 mm to 5.409 mm (the true focus is at 5.407 mm).

## Tips

- Try the steps yourself first, with the [Try a tool](2-mcp.md#change-the-tools-the-assistant-gets) in the Workbench's MCP tools tab or a
  short script, so you know each call works with those arguments.
- If the assistant does not pick your skill, make the description closer to how people ask.
- A skill can only use tools that exist. To add a tool, change the MCP code ([recipe 2](2-mcp.md#change-the-tools-the-assistant-gets)),
  write a Workbench function ([recipe 5](5-workbench.md)) or a plugin ([recipe 4](4-plugins.md)).

## Next

- [4. Install a plugin](4-plugins.md): add a tool in JavaScript
