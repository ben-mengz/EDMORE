# 9. Free lens control of the TEM twin

[Cookbook](README.md) · Previous: [8. Build your own plugin, step by step](8-build-a-plugin.md) · Next: [10. Vendor-like UI layouts of the twins](10-ui-layouts.md)

AutoScript, like the operator software of a real TEM, has no call for the current of a single lens. For
[challenge 2.4, column reverse engineering](../../challenges/column-reverse-engineering/README.md), the TEM twin adds
one: **free lens control**. While it is on, the twin's camera looks through a Titan 300 column whose as-built geometry
is hidden (lens positions, field widths, gains, deflector rotations). You set every lens and deflector yourself, and
each BM-Ceta image is ray traced through that column by emtwin (`vendor/emtwin`). From how the images change you work
out the hidden parameters.

**There is no button for it in the app.** You switch it on and off from a script or the assistant, in three ways:

| From | How |
|---|---|
| Your own Python script (this recipe) | AutoScript on port `7524`, the configuration call `twin.column` |
| The assistant, or any MCP client | the TEM twin's MCP tool `free_lens_control` |
| Outside the app (the challenge's evaluation) | `python -m tem_twin3.column_oracle.server`, see the [challenge README](../../challenges/column-reverse-engineering/README.md) |

All three drive the same oracle and give the same images.

| Level | Hidden | Parameters |
|---|---|---|
| L1 | diffraction, intermediate, projector 1 and 2 lenses; upper and lower image deflectors | 18 |
| L2 | L1 + objective, C3, mini-condenser, upper and lower beam deflectors | 33 |
| L3 | the whole column, and lens hysteresis | 52 |

Seeds below 1000 are practice seeds (you may look at their truth); the evaluation uses others.

## The calls

Everything goes through AutoScript's configuration call with the key `twin.column`, and every answer is JSON:

```python
cfg = microscope.service.autoscript.server.configuration
cfg.get_value("twin.column")                                              # status
cfg.get_value('twin.column={"start": {"level": "L1", "seed": 3}}')        # on
cfg.get_value('twin.column={"call": "elements"}')                         # every lens and deflector you can set
cfg.get_value('twin.column={"lens": {"projector_lens_1": 1.02}}')         # excitation, 1.0 = nominal design
cfg.get_value('twin.column={"deflector": {"image_deflector_lower": [0.5, 0]}}')   # x, y in units of 0.1 mT
image = microscope.acquisition.acquire_camera_image(CameraType.BM_CETA, 2048, 0.01)   # image of the hidden column
cfg.get_value('twin.column={"stop": true}')                               # off: the camera is the twin's again
```

The camera size is 4096 / binning: 256, 512, 1024, 2048 or 4096 px, 14 µm per unbinned pixel. `{"specimen": false}`
takes the specimen out, `{"ht_offset": 5}` changes the high tension by 5 V, and `{"call": "<method>", "args": {...}}`
reaches any method of the oracle (`nominal`, `state`, `hidden_parameters`, `reset`, `acquire`).

At the nominal excitations the beam is focused to a small spot on the specimen. Weaken C3 first (`c3_lens` 0.5) to
spread it over the specimen's cross grating, as the challenge's quickstart does.

## What the TEM twin's page shows

While free lens control is on, every TEM twin page (the app's TEM window and any browser page of the twin, in every
UI layout, docked or floating) shows it. This needs the Python engine, which the app uses (`python -m tem_twin3
--engine python` outside the app):

- A banner at the top: **Free lens control on (L1, seed 3)**, the number of images so far, every lens excitation and
  every deflector value you set. Values you changed from the design (excitation 1.000, deflector 0, 0) are in yellow.
- The live view shows the hidden column's last BM-Ceta image, as soon as a script or the assistant takes one, with a
  label (camera size, exposure, image number, time). Before the first image it says it is waiting for one. The live
  view follows your acquisitions, so it changes about once per image (0.8 to 3 s), not continuously. The page crops
  the image to the illuminated spot (a square with a margin, at least 1/16 of the field), so you see the grating
  however small the spot is on the camera. A small map in the top right corner shows where the crop lies in the whole
  camera field, and the label gives its size ("spot: 128 px crop"). The crop is binned to at most 512 px and scaled
  from 0.5 % to 99.5 % of its counts; the .npy files and the AutoScript image keep the whole field and the raw counts.
- The twin is locked. Its controls are greyed out and do not react, and AutoScript or MCP calls that change the twin
  (optics, stage, vacuum, beam, auto functions) are refused with "Free lens control is on ... Stop it ...". Reading
  the twin, `twin.column` calls and BM-Ceta acquisitions keep working.

The page gets only what you set and the images. The hidden column (lens positions, field widths, gains, deflector
rotations) never reaches it. After `{"stop": true}` the banner goes, the controls work again and the live view shows
the twin as before.

![The TEM twin page (Zeiss-like layout) while free lens control is on: the banner with the values set, the hidden column's image in the live view, cropped to the spot, with its place on the camera in the corner map, the controls locked](images/tem-free-lens-control-page.png)

## Run the example

[`examples/tem_free_lens_control.py`](examples/tem_free_lens_control.py) switches free lens control on (L1, seed 3),
spreads the beam, measures the magnification and image rotation from the grating, changes projector lens 1 and the
lower image deflector, measures what the image did, and switches free lens control off again.

```sh
"<the app's python>" tem_free_lens_control.py
```

In Windows PowerShell: `& "<the app's python>" tem_free_lens_control.py`.

Output (run on a MacBook Air, Apple Silicon, against the app on 2026-12-06):

```text
Free lens control on: level L1 seed 3 | bm_ceta, 4096 x 4096 px of 14 um
Hidden at this level:
  diffraction_lens       gain, half_width_mm, z_mm
  intermediate_lens      gain, half_width_mm, z_mm
  projector_lens_1       gain, half_width_mm, z_mm
  projector_lens_2       gain, half_width_mm, z_mm
  image_deflector_upper  gain_mT_per_unit, rotation_deg, z_mm
  image_deflector_lower  gain_mT_per_unit, rotation_deg, z_mm
Lenses: c1_lens, c2_lens, c3_lens, mini_condenser, objective_lens, diffraction_lens, intermediate_lens, projector_lens_1, projector_lens_2
Deflectors: gun_deflector, beam_deflector_upper, beam_deflector_lower, image_deflector_upper, image_deflector_lower, c2_aperture
c3_lens = 0.5: magnification 1460, image rotation 81.9 deg (0.85 s per image)
projector_lens_1 = 1.02: magnification 1269, image rotation 83.5 deg
image_deflector_lower x = 0.5: image moves (-0.119, 0.221) mm on the camera
Acquisitions so far: 3
Free lens control on: False
Saved tem-free-lens-control.png
```

The numbers agree with the challenge's own quickstart for L1 seed 3 (magnification 1457, rotation 81.7°, shift
-0.123, 0.218 mm), which refines the grating peak more finely.

![The hidden column's cross grating: with C3 weakened, after projector lens 1 at 1.02 (smaller), and with the lower image deflector on (shifted)](images/tem-free-lens-control.png)

## From the assistant

The TEM twin's MCP server has the tool `free_lens_control` (it is among the 18 tools under **MCP servers** → Check
connections). Its one argument, `request`, is the JSON of a `twin.column` call. Ask in the workspace, for example:

> Open TEM free lens control (L1, seed 3), set c3_lens to 0.5 and projector_lens_1 to 1.02, take an image, then close it.

The assistant calls the tool four times. The same calls from your own MCP client (the
[MCP servers recipe](2-mcp.md) shows how to connect), with what came back:

```text
{"start": {"level": "L1", "seed": 3}}                      -> {"active": true, "level": "L1", "seed": 3, "acquisitions": 0, ...}
{"lens": {"c3_lens": 0.5, "projector_lens_1": 1.02}}       -> {"lens": {"c3_lens": 0.5, "projector_lens_1": 1.02, ...}, ...}
{"call": "acquire", "args": {"exposure_s": 0.01, "binning": 2}} -> {"image_npy": ".../tem_twin_column/column_....npy", "shape": [2048, 2048], "pixel_size_m": 2.8e-05, ...} + the picture
{"stop": true}                                             -> {"active": false, ...}
```

`{"call": "acquire"}` returns the image as a picture, like `acquire_image`: it shows on the tool's card and lands in
the **Data panel**, with the acquisition's values (pixel size, binning, exposure, counts) under Info. It also saves the
raw counts as a `.npy` file and returns its path. While free lens control is on, the tool `acquire_image` also returns
the hidden column's BM-Ceta image (also in the Data panel). Images your own script takes through AutoScript do not go
to the Data panel; save them yourself (the example saves a PNG).

## The challenge's starter notebook

Christoph Koch's [`challenges/column-reverse-engineering/notebooks/starter.ipynb`](../../challenges/column-reverse-engineering/notebooks/starter.ipynb)
is the experiment code for the challenge itself, on practice seed 3 of L1: the public design and what is hidden,
images (nominal spot, C3 weakened, intermediate lens changed, image deflector on), magnification and rotation from
the grating compared with the truth, how well each hidden parameter can be determined at all (Cramér-Rao bounds), and
scoring a submission.

The notebook runs the oracle in its own process (`ColumnOracle("L1", seed=3)`); it does not need the app and does not
go through free lens control. Its calls (`set_lens`, `set_deflector`, `acquire`, ...) are the same as the
`{"call": ...}` requests of this recipe, so a method worked out in the notebook carries over to the twin.

The app's Python has JupyterLab, so it opens the notebook directly. From your EDMORE folder:

```sh
"<the app's python>" -m jupyter lab challenges/column-reverse-engineering/notebooks/starter.ipynb
```

Run without the browser (as a check), it executes in about 16 s on an Apple Silicon laptop and ends with
`baseline (nominal design): score 0.412, accuracy 0.366, interval 0.480`:

```sh
cd challenges/column-reverse-engineering/notebooks
"<the app's python>" -m jupyter nbconvert --to notebook --execute starter.ipynb --output-dir /tmp
```

Run it from its own folder: it looks for the challenge folder above the working directory.

## Good to know

- Free lens control stays on until `{"stop": true}`, also when your script ends. Check with `twin.column` (status)
  if the twin's camera images look strange.
- The twin's normal optics (spot size, intensity, magnification on its page) are a fast operator-level model without
  lens positions; they are set aside while free lens control is on and come back unchanged after `stop`.
- One image takes about 0.8 s at 2048 px on an Apple Silicon laptop (about 2.6 s on a small Linux cloud machine).
- If the twin refuses a call with "Free lens control is on", stop free lens control first (or check its status with
  `twin.column`): a script that ended early may have left it on.
- The challenge's tests run on the app's Python too (it has `pytest`):
  `"<the app's python>" -m pytest challenges/column-reverse-engineering/tests -q` from your EDMORE folder.
