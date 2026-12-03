# Calibrating the SEM twin against the real GeminiSEM

The SEM digital twin (`vendor/sem-twin`) simulates a ZEISS GeminiSEM 500 behind the SmartSEM Remote API. Out of the
box its numbers are typical values. This folder measures the real microscope once and turns the measurement into a
calibration file the twin loads, so that every control of the twin (magnification, focus, stigmator, beam shift,
scan rotation, stage, scan speed, brightness / contrast, detectors, probe current, ...) answers in the units and with
the response of the real SEM. It mirrors how the Talos twin was calibrated (`vendor/talos-twin/tem_twin3/calibration.py`
and `instruments/talos_f200x_calibration.yaml`).

| File | Runs where | What it does |
|---|---|---|
| `sem_calibration.ipynb` | microscope PC | the run: 17 sections, ~30-45 min, collects everything into one bundle (folder + `.zip`) |
| `semcal.py` | microscope PC | the measurements and the safety checks the notebook uses (numpy + Pillow + pywin32) |
| `semcal_analyze.py` | anywhere | bundle -> `vendor/sem-twin/instruments/geminisem_500_calibration.yaml` + a report |

This folder is not part of the Microscopy Hackathon app: the app carries no code that reaches a real microscope
(`vendor/sem-twin/PROVENANCE.md`). Only the calibration file goes into the app.

## Run on the microscope

1. Copy `sem_calibration.ipynb` and `semcal.py` into one folder on the SEM PC.
2. In SmartSEM: high vacuum, EHT on (e.g. 5 kV), InLens, a flat conductive specimen with plenty of detail (a gold or
   tin resolution standard is ideal), focused and stigmated at about 5 um field, brightness / contrast unsaturated,
   stage on a flat area with 1.5 mm free around it.
3. In cell A1 set `TARGET = "microscope"`, `CONFIRM = "I am at the microscope"` and `OUT_DIR`. Run All.
4. Send back the `.zip` the last cell prints.

What the run never sends: vent / pump / vacuum mode, EHT on / off, stage tilt, stage moves towards the pole piece
(z only goes down, at most 0.5 mm). Every write is checked against a window around the starting value; each section
puts back what it changed (also after an error), and the end puts everything back and returns the stage to the start.
The EHT, aperture and high-current changes (only in the last section, `current_table`) have their own switches.

To try it without a microscope: start the twin (`python -m sem_twin`) and run the notebook with `TARGET = "twin"`.

## How the images are taken

By default (`semcal.Session(..., acquire="external")`) every image comes from the **external scan**, as the SEM
version of EDMORE and the twin's `extscan.py` take them: SmartSEM hands the scan over (`DP_EXT_SCAN_CONTROL` On,
`Ext 1`), an NI PCIe-6363 (`Dev1`) drives the beam (ao0 = Y, ao1 = X) and reads InLens (ai0) and SE2 (ai1); the fast
blanker (ctr2 -> PFI14) is open only during a frame. The pixel <-> volt mapping and the raster are the twin's. Images are
16-bit PNGs of the signal in volts (`volts = value / 13107 - 2.5`) with their own pixel size (`images[].ext.pixel_m`).
SmartSEM's Grab is not used and `CMD_FREEZE_ALL` is never sent (a freeze after an external scan could not be undone on
this SEM). `acquire="grab"` gives the older Grab-based run.

## Make the calibration

    python calibration/sem/semcal_analyze.py semcal_sem_YYYYMMDD-HHMMSS.zip [--fill other_bundle.zip ...] \
        --out vendor/sem-twin/instruments/geminisem_500_calibration.yaml --report calibration/sem/report.md

`--fill` adds what the first bundle did not measure. The file in the repository is from the 2026-12-03 runs on the
GeminiSEM 500: the external-scan run `semcal_sem_20261203-145113`, filled in from the Grab run
`semcal_sem_20261203-143123` (beam shift, Grab region convention). See `report.md`. Not calibrated from these runs:
the brightness offset (the external scan measures volts, not SmartSEM grey levels; kept as
`checks.extscan_brightness_v_per_pct`) and the stigmator centring (this SEM has no `AP_STIG_ALIGN_X`).

`instruments/geminisem_500.yaml` names that file (`calibration:`); the twin uses it as soon as it exists.
`SEM_TWIN_CALIBRATION=off` starts the twin uncalibrated. Inside the file, `profile` replaces profile keys, `api` makes
the API answer as SmartSEM does, `response` sets what the controls do to the picture, `sources` names the measurement
behind every number and `checks` keeps measured numbers the twin does not use.

## What is calibrated

| Twin control / unit | Measured in section | Calibration key |
|---|---|---|
| API names, state texts, units (AP_FRAME_TIME in ms on SmartSEM), limits, read-only values | `inventory` | `api.*` |
| store resolutions, scan rate -> dwell and line overhead, Grab region convention | `stores_rates` | `profile.store_resolutions`, `profile.scan_rate_dwell_s`, `profile.scan_line_overhead_s`, `api.grab_region` |
| magnification -> field width; magnification range against WD | `magnification` | `profile.magnification`, `api.mag_limits_vs_wd` |
| stigmator % -> astigmatism (size and direction); convergence angle (depth of field) | `focus_stig` | `response.stigmator_sep_um_per_pct`, `response.alpha_scale` |
| aperture alignment % -> image movement through focus | `aperture_wobble` | `response.aperture_shift_per_defocus_per_pct` |
| stigmator centring % -> image movement when the stigmator changes | `stig_centring` | `response.stig_centring_m_per_pct2` |
| beam shift % -> nm at the specimen and direction | `beam_shift` | `response.beam_shift_nm_per_pct` |
| scan rotation sense, stage rotation sense, angle between stage and scan axes | `stage_xy`, `scan_rotation`, `stage_r` | `response.scan` |
| stage x / y: scale, backlash, speed, ranges | `stage_xy`, `inventory` | `response.stage`, `profile.stage` |
| stage z <-> working distance | `stage_z` | `profile.stage.z_top_mm` |
| brightness / contrast -> grey level | `brightness_contrast` | `response.brightness_contrast` |
| shot noise against dwell | `noise_dwell` | `response.detected_electrons_per_incident` |
| detector names | `detectors` | `profile.detectors` |
| drift after a stage move | `drift` | `response.drift` |
| probe size (resolution), SmartSEM auto-focus time | `resolution` | `response.probe_scale`, `checks` |
| probe current per EHT, aperture and high current; aperture sizes | `current_table` | `response.probe_current`, `profile.apertures_um` |

Not measured: the external scan (NI card voltages, already from the real scan generator, `sem_twin/extscan.py`),
variable pressure and charge compensation (not fitted / not used), stage tilt, the true field width against a
length standard (the stage-based scale includes it).

## Closed-loop test

`semcal_analyze.py` was checked by running the notebook against twins whose numbers are known, and comparing what the
analysis found with what was set: see `closed_loop.md`.
