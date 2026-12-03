---
name: sem-focus-check
description: "Check and fix the focus of the SEM digital twin, and show a before/after picture. Use when the user asks whether the SEM image is sharp, to focus the SEM, or for a quick SEM focus check."
metadata:
  display_name: SEM focus check
  version: "1.0.0"
---

## When to use

The user asks to focus the SEM, whether the SEM image is sharp, or for a quick SEM focus check. This skill is for the
SEM digital twin (MCP server `sem_twin`). It does not apply to the TEM.

## Steps

1. Call `mcp__sem_twin__microscope_status`. Note the magnification, working distance (WD) and detector.
2. If the magnification is below 5 kx, set it to 20 kx with `mcp__sem_twin__set_imaging` (`magnification: 20000`),
   because focus is hard to judge at low magnification. Tell the user you changed it.
3. Take a picture with `mcp__sem_twin__acquire_image` (`store: 1`). Show it and keep its WD as "before".
4. Run `mcp__sem_twin__auto_function` with `kind: "focus"`.
5. Take a second picture the same way. Show it.
6. Answer in three lines: WD before and after in mm (3 decimals), how far focus moved in µm, and whether the second
   picture is visibly sharper. If WD moved less than 2 µm, say the image was already in focus.

## Rules

- Change nothing except magnification and focus.
- If a tool fails, show its error and stop; do not retry more than once.
