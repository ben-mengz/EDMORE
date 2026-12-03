# Closed-loop test of the calibration (2026-12-02)

The notebook's code (`semcal.py`) was run against the SEM twin standing in for the microscope, and `semcal_analyze.py`
had to find the numbers the twin was set to. Twin at `--time-scale 0.05`, so frame and stage timings are not
meaningful here; drift was measured for 30 s only.

## 1. The uncalibrated twin

17 sections, 365 images, 94 MB zip, every parameter back at its start value at the end.

| Quantity | Twin | Found |
|---|---|---|
| field width x magnification | 114 mm | 114.0 mm |
| dwell per scan rate | 50 ns x 2^n | exact |
| beam shift | 100 nm/% (diagonal) | 99.9 / 99.9 nm/%, cross < 0.02 |
| aperture alignment: shift per defocus per % | 0.004 | 0.00397 / 0.00400 |
| stigmator centring | 1.5e-9 m/%^2 | 1.51e-9 |
| stage scale | 1 | 1.0005 |
| stage z: WD + z | 40.0 mm | 40.003 mm |
| scan rotation sense / stage rotation | +1 / +1 deg per deg | +0.99 / +0.98 |
| convergence angle | 4.00 mrad | 3.84 mrad |
| stigmator: line-focus separation per % | identity (1 um/%) | [[0.90, 0.19], [0.19, 1.10]] |
| drift after a move | 12 nm/s, 30 s | 12.2 nm/s, 30 s |
| detectors | InLens SE2 ESB AsB STEM | same |

## 2. A made-up "real SEM"

The twin loaded a calibration file with deliberately different numbers (rotated beam shift, mirrored-in-one-axis
aperture response, scan rotation sense -1, 37 deg between stage and scan axes, stage scale 0.93 with 40-60 nm
backlash, z_top 47.86 mm, AP_FRAME_TIME in ms, store texts "1024 * 768", Grab region in store pixels, SmartSEM state
texts, a probe-current table, ...).

| Quantity | Set | Found |
|---|---|---|
| AP_FRAME_TIME unit, state texts, aliases, constants, Grab convention | ms, 3, 2, 3, store | ms, 3, 2, 3, store |
| field width x magnification | 1003.4 mm | 1003.4 mm |
| dwell, line overhead | 100-28800 ns, 30 us | exact |
| scan offset / scan rotation sense / stage r sense | 37 deg / -1 / +1 | 37.0 deg / -1 / +1 |
| stage scale, backlash | 0.93, 40-60 nm | 0.931, 58-68 nm |
| z_top | 47.86 mm | 47.835 mm |
| beam shift (nm/%) | [[180, 40], [-30, 170]] | [[180.0, 39.8], [-30.3, 170.0]] |
| aperture alignment response | [[0, 0.006], [-0.006, 0]] | [[0.0, 0.00599], [-0.0060, 0.0]] |
| stigmator centring | 3.0e-9 | 3.01e-9 |
| convergence-angle scale | 0.70 | 0.68-0.73 |
| brightness per %, contrast doubling | 0.012, 14 % | 0.0120, 14.0 % |
| stigmator (um/%) | [[0.5, -0.5], [0.5, 0.5]] | [[0.69, -0.44], [0.37, 0.53]] |
| detected electrons per incident (InLens) | 0.08 | 0.04-0.05 |
| apertures, probe-current table, detectors | as set | as set |

Known limits: the stigmator response comes out within about 0.2 um/% (direction right, size +-30 %); the shot-noise
number is within a factor of two (the twin's own black level is not a zero-signal level); the stage backlash is
read a little high. Everything else is within a few per cent.
