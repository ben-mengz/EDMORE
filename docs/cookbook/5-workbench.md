# 5. The Python Workbench

[Cookbook](README.md) · Previous: [4. Install a plugin](4-plugins.md) · Next: [6. Control the twins through Tango](6-tango.md)

Each twin has a Python Workbench: a browser page that lists every microscope function as a short Python script. You
pick a function, fill in its parameters, press **Run**, and see the result as tables, plots and images. You can read
and edit each script, and write your own. Your own functions can also be called by the assistant (see
[below](#let-the-assistant-run-your-function)).

| | TEM Workbench | SEM Workbench |
|---|---|---|
| Open | Overview → TEM card → **Python Workbench** | Overview → SEM card → **Python Workbench** |
| Address | `http://127.0.0.1:8780/` | `http://127.0.0.1:8320/` |
| API in the scripts | AutoScript (`ctx.m` is the `TemMicroscopeClient`) | SmartSEM EM API (`ctx.m` is the `EmApiCtrl`) |
| Your functions | data folder → `workbench/tem` | data folder → `workbench/sem` |

The Workbench runs any Python you give it, as you, without a login. That is why it listens on `127.0.0.1` only.

## The page

![The SEM Workbench running the cookbook's focus sweep](images/workbench-sem-focus-sweep.png)

- **Top bar:** the connection (`twin · 127.0.0.1:8300`) and the live column state (EHT or HT, beam, magnification,
  WD or defocus, current, aperture, detector, stage). **Reload** reads every script again; **New function** starts
  your own.
- **Left:** the functions by category (Column, Beam or Illumination, Imaging, Detectors, Stage, Auto functions,
  Alignments, Sample, Analysis, ...), with a search box. **twin** marks functions that exist only on the twin; **user**
  marks your own. At the bottom: **Live image** (SEM) or **Live camera** (TEM) keeps a picture updating.
- **Middle:** the selected function's description, a form built from its parameters, **Run** and **Stop**, and the
  **Output** of every run: tables, plots, images and log lines.
- **Right:** the function's source. **Save** writes it and reloads the functions; **Revert** drops your changes.
- **Expose to MCP** (under the function's name): the assistant gets this function as a tool of its own. See
  [below](#let-the-assistant-run-your-function).

**MCP tools** (next to **Alignments**) is where you change the tools the assistant gets: see
[recipe 2](2-mcp.md#change-the-tools-the-assistant-gets).

**Alignments** (next to **Functions**) is a separate view with one page per alignment step (for the SEM: focus,
aperture alignment, stigmator centring, astigmatism, brightness/contrast; for the TEM: beam shift and C2 aperture
through coma-free alignment). The SEM pages have **Check (measure only)**, **Align**, manual controls, the manual
procedure as on the real instrument, a live image, and the Python of the step; **Run all steps** runs the sequence.
The TEM has no automatic alignment in this app: its pages have the manual controls, the procedure and the live camera,
and you align by hand (or write your own alignment as a Workbench function). The TEM's only auto function is the
beam-tilt autofocus.

![The SEM Workbench's alignment view](images/workbench-sem-alignments.png)

## Run a built-in function

1. Open the Workbench from the twin's card.
2. Click a function, for example **Imaging → Through-focus series** (SEM) or **Column → Prepare column** (TEM).
3. Change the parameters if you like, and press **Run**. **Stop** ends a long run at the next step.

On the TEM twin, run **Column → Prepare column** first: the twin starts with the holder out, the valves closed and the
beam blanked, as the real column would be.

## Write your own function

1. Press **New function**. Give it a **Title** and a **Category**, pick a **Template** (*Microscope function*,
   *Machine-learning model* or *Sample for the twin*) and press **Create**. The file is created in your folder
   (*Created in .../workbench/sem*) and named after the title (*My analysis* becomes `my_analysis.py`). The
   **Category** box suggests the existing categories that match what is typed; clear it to see them all, or type a new
   one.

   ![New function: title, category, template](images/workbench-new-function.png)

2. Replace the template with your code and press **Save**. The function appears in its category, marked **your file**.
3. Run it.

A function is a plain Python function with the `@function` decorator. Its parameters become the form; `Param(default,
min, max, help=...)` sets the limits. It gets a `ctx` and returns a dict, which is shown as a table.

### Example: SEM focus sweep

[`examples/workbench/sem_focus_sweep.py`](examples/workbench/sem_focus_sweep.py):

```python
import numpy as np
from sem_twin.workbench import Param, function


@function("Imaging", "Focus sweep (cookbook)",
          span_um=Param(100.0, 5.0, 500.0, help="total sweep around the current WD, µm"),
          steps=Param(11, 3, 31, help="number of frames"))
def focus_sweep(ctx, span_um=100.0, steps=11):
    """Step the working distance through span_um around the current value, score each frame by its mean gradient,
    plot the curve, and set the sharpest WD."""
    start = ctx.get("AP_WD")
    wds = start + np.linspace(-span_um / 2, span_um / 2, int(steps)) * 1e-6
    scores = []
    for i, wd in enumerate(wds):
        ctx.check()                                    # lets the Stop button end the sweep
        ctx.set("AP_WD", float(wd))
        frame, _ = ctx.acquire(store=1)
        scores.append(float(np.mean(np.abs(np.diff(frame, axis=1)))))
        ctx.progress((i + 1) / len(wds), "WD %.4f mm" % (wd * 1e3))
    index = int(np.argmax(scores))
    best = float(wds[index])
    if index in (0, len(wds) - 1):
        ctx.log("The sharpest frame is at the end of the sweep: run again with a larger span.")
    ctx.set("AP_WD", best)
    ctx.plot(wds * 1e3, [scores], title="Sharpness against working distance", xlabel="WD (mm)", ylabel="mean gradient")
    frame, pixel = ctx.acquire(store=1)
    ctx.image(frame, title="At the sharpest WD", pixel_size=pixel)
    return {"start_wd_mm": round(start * 1e3, 4), "best_wd_mm": round(best * 1e3, 4), "moved_um": round((best - start) * 1e6, 1)}
```

Tested at 20 kx, starting 30 µm out of focus (WD 5.4373 mm): the curve peaks at 5.4073 mm, the function sets it and
returns `start_wd_mm 5.4373, best_wd_mm 5.4073, moved_um -30` (screenshot at the top of this page).

### Example: TEM contrast against defocus

[`examples/workbench/tem_defocus_contrast.py`](examples/workbench/tem_defocus_contrast.py) takes one camera image per
defocus step, plots contrast (std / mean) against defocus, shows the image with the most contrast, and restores the
defocus. Tested at 58 kx with the beam spread (C2 0.55): the most contrast was at +1500 nm.

![The TEM Workbench running the cookbook's defocus-contrast function](images/workbench-tem-defocus-contrast.png)

### What `ctx` gives you

| | SEM | TEM |
|---|---|---|
| The microscope | `ctx.m` (EM API: `Get`, `Set`, `Execute`, `Grab`, ...), `ctx.get(name)`, `ctx.set(name, value)`, `ctx.execute(cmd)`, `ctx.wait(name, busy_value)` | `ctx.m` (AutoScript client: `ctx.m.optics`, `ctx.m.specimen.stage`, ...) |
| A picture | `ctx.acquire(scan_rate=None, store=None)` → `(array, pixel size in m)` | `ctx.acquire(exposure=0.2, size=512)` → `(array, pixel size in m)` |
| Stage | `ctx.stage()`, `ctx.move_stage(x, y, z, t, r)` | through `ctx.m.specimen.stage` |
| Output | `ctx.image(a, title=, pixel_size=)`, `ctx.plot(x, [ys], title=, xlabel=, ylabel=)`, `ctx.table(rows)`, `ctx.text(s)`, `ctx.log(...)`, `ctx.progress(fraction, text)` | same |
| Control | `ctx.check()` (stops here when **Stop** was pressed), `ctx.sleep(s)`, `ctx.run(function_id, **params)` (another function) | same |
| Files | `ctx.save(array, name)` into `ctx.data_dir` | same |
| Twin only | `ctx.twin(key, value)`, `ctx.truth()` (the hidden true state) | `ctx.twin(key, value)`, `ctx.twin_sample(spec)` |

## Let the assistant run your function

Tick **Expose to MCP** under the function's name. The twin's MCP server then offers the function as a tool of its
own, named `wb_` and the function's id (for the defocus-contrast function above:
`wb_tem_defocus_contrast_defocus_contrast`), with the function's parameters, defaults and description. This works on
both twins. The MCP server needs no restart: it reads the functions again whenever a client lists or calls tools, so
**Try a tool** in the MCP tools tab has it at once. The assistant, though, reads the tools when it starts: restart it
(control panel, **Restart**) and the new tool is there in chat (control panel → MCP servers → Check connections counts
one more tool). The same goes for an edit to an exposed function, such as a new parameter, and for an untick.

The ticks are kept in `mcp_tools.json` in your functions folder. In code, `@function(..., mcp=True)` does the same;
the box is then ticked and cannot be unticked in the Workbench. The **MCP tools** tab lists the tools, with
**Workbench** next to these, and **Try a tool** runs one as the assistant would.

The TEM MCP server can also run every TEM Workbench function, exposed or not, through `list_workbench_functions` and
`run_workbench_function`:

```python
await tem.call_tool("run_workbench_function",
                    {"id": "tem_defocus_contrast.defocus_contrast", "params": {"span_nm": 2000, "steps": 5}})
```

It returns the function's tables, plots and log, and a summary of each image. See [recipe 2](2-mcp.md#run-your-own-workbench-function-through-mcp).

## Where your work is kept

- **Your functions** (made with **New function**, or files you copy into `workbench/tem` or `workbench/sem` in the data
  folder, then **Reload**) are kept when you update the app.
- **Edits to built-in functions** are saved inside the app's installed runtime and are **replaced by the next app
  version**. To keep a change, copy the function into a new file of your own (with a different title) and edit that.
- A script with an error does not stop the others: the Workbench shows the error and loads the rest.

## From the twin to the microscope

The same Workbench code runs on a microscope PC: the scripts only use the instrument's own API through `ctx.m`.
Functions marked **twin** exist only on the twin. In the app, the Workbench is always connected to the twin.
