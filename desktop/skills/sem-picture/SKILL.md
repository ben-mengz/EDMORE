---
name: sem-picture
description: "Take a picture with the SEM digital twin and report its magnification and working distance. Use when the user asks for an SEM image, an SEM picture, or what the SEM shows now."
metadata:
  display_name: SEM picture (example)
  version: "1.0.0"
---

An example skill: copy it with **Duplicate**, or import your own SKILL.md, to make one of your own.

## Steps

1. Call `mcp__sem_twin__acquire_image` with `store: 1`. The workspace shows the picture on the tool card.
2. Answer in one line: magnification and working distance (in mm), from the tool's result.

## Rules

- Change nothing on the microscope.
- If the tool fails, show its error and stop.
