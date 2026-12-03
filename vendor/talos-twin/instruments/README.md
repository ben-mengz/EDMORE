# Instrument profiles

One YAML file per microscope. It says which microscope the twin is: what it offers (modes, high tension,
detectors), its lens tables (magnifications, camera lengths, probe convergence) and its column (Cs, C5, Cc, energy
spread, correctors, apertures, camera, stage limits). **To make a twin of another microscope, copy
[`_template.yaml`](_template.yaml), change the values and choose the file; no code changes.** The twin then offers
only what is listed:

- **Twin page:** the title shows the instrument. Tabs and buttons for missing modes are hidden: STEM tab,
  Diffraction button, EDS, unfitted scanning detectors, high-tension values.
- **AutoScript:** a call to a missing mode is refused with a clear message, as on an instrument without that option.
  For example, `optics.optical_mode = OpticalMode.STEM` on a Talos L120C gives "STEM is not available on Talos
  L120C". `detectors.scanning_detectors` lists only the fitted detectors.
- **Workbench:** function groups for missing modes are hidden.

| File | Instrument | Operation modes | High tension | Detectors |
|---|---|---|---|---|
| `talos_f200x.yaml` | Talos F200X (default) | TEM imaging, diffraction, STEM, EDS | 120, 200 kV | BM-Ceta, FluCam, HAADF/BF/DF2/DF4, Panther, Super-X |
| `talos_f200c.yaml` | Talos F200C | TEM imaging, diffraction, STEM | 120, 200 kV | BM-Ceta, FluCam, HAADF, BF |
| `talos_l120c.yaml` | Talos L120C | TEM imaging, diffraction | 120 kV | Ceta, FluCam |
| `spectra_ultra_300.yaml` | Spectra Ultra 300 (probe and image corrected) | TEM imaging, diffraction, STEM, EDS | 30-300 kV | Ceta-S, FluCam, HAADF/BF/DF2/DF4, Panther, Ultra-X |
| `titan_3217.yaml` | Titan 300 (3217), uncorrected | TEM imaging, diffraction | 300 kV | BM-Ceta, FluCam |
| `_template.yaml` | template with every key and its Talos value (not offered as an instrument) | | | |

The Spectra values marked `CHECK` in its file are typical or datasheet values: replace them with your instrument's.

## Choosing one

In `twin_settings.yaml`:

```yaml
server:
  instrument: talos_l120c        # a name from this folder, or a path to your own .yaml
```

Or on the command line: `python -m tem_twin3 --instrument talos_l120c`. The choice applies to the whole run of the
twin, so restart the twin to change instrument.

To check a profile: `python -m tem_twin3.instrument talos_l120c`. It prints what the twin will offer and any
warnings.

From a script:

```python
import json
p = json.loads(microscope.service.autoscript.server.configuration.get_value("twin.instrument"))
p["name"], p["operation_modes"], p["high_tension_kv"], p["detectors"]
```

## Writing your own

Copy `talos_f200x.yaml` and change it. The keys:

| Key | Meaning |
|---|---|
| `id`, `name`, `vendor`, `model`, `description`, `location` | shown on the twin page and returned by `twin.instrument` |
| `high_tension_kv` | values the instrument offers; the twin models 120 and 200 kV, other values are left out with a warning |
| `operation_modes` | `tem_imaging`, `tem_diffraction`, `stem`, `eds` (what the twin models). Other names, such as `eels`, `4d_stem`, `lorentz` or `holography`, may be listed: they are reported as "not modelled" |
| `high_tension_kv` | any values from 20 to 400 kV (e.g. `[30, 60, 80, 120, 200, 300]`); the wavelength, interaction constant and focal spread follow |
| `detectors.cameras` | cameras (informational) |
| `detectors.scanning` | `HAADF`, `BF`, `DF2`, `DF4`, `BF-S`, `DF-S` |
| `detectors.eds` | `Super-X`, another name, or `null` |
| `autoscript.host`, `autoscript.port` | address of the real instrument, kept for reference; port 7521 is the AutoScript default |
| `optics.gun` | gun name (ray diagram) |
| `optics.magnifications` | TEM imaging steps per range `LM`, `Mi`, `SA`, `Mh` (an empty list hides that range); half field on the camera = 50 mm / magnification. Twin page and AutoScript `optics.magnification` use the same list |
| `optics.preserve_magnification_order` | Set to `true` to use the listed order within each TEM range. By default the steps in each range are sorted numerically. |
| `optics.stem_magnifications` | STEM magnification steps |
| `optics.camera_lengths_mm` | camera lengths (STEM detectors, `optics.camera_length`) |
| `optics.tem_camera_lengths_mm` | nominal optical camera lengths for TEM diffraction, default `[250]`. The diffraction angular field scales inversely with the selected length. |
| `optics.stem_convergence_mrad_per_um` | probe semi-angle per µm of C2 aperture diameter (Talos 0.15: 50 µm -> 7.5 mrad; probe-corrected ~0.5) |
| `column.cs_mm`, `column.c5_mm` | objective Cs and C5 for TEM imaging (after an image corrector: its residuals; 0 or negative allowed) |
| `column.probe_cs_mm`, `column.probe_c5_mm` | STEM probe Cs and C5 after a probe corrector (left out: the same as for TEM) |
| `column.cc_mm`, `column.energy_spread_ev` | Cc in the kinetic-energy convention (−E × defocus change per eV) and gun energy spread (FWHM) |
| `column.apertures_um` | hole diameters of the `c2`, `objective` and `sa` mechanisms |
| `column.camera` | `pixels`, `pixel_um` of the main camera (BM-Ceta model) |
| `column.screen_pixel_um` | SmartCam pixel referred to the screen |
| `column.stage_limits` | `x_um`, `y_um`, `z_um`, `alpha_deg`, `beta_deg`: [min, max]; moves outside are refused |
| `nexus` | NeXus NXem column files per mode (`nexus/`): read for the column values (the `column:` section wins) and used by the full simulation |
| `column_geometry` | optional mechanical layout available via **Show column geometry** in the **Ray diagram** tab and via `twin.instrument` |

Every key is optional: what a profile leaves out keeps the Talos F200X value. Check a profile before starting:
`python -m tem_twin3.instrument spectra_ultra_300` (prints what the twin will use and any warnings). At start the
server log and the twin page's log list what was taken, e.g. `Column from the instrument profile: Cs -0.01 mm ·
C5 5 mm · STEM probe Cs 0.001 mm ...` and `Optics from the instrument profile: magnifications ...`.

What stays the twin's own model for every instrument: the lens system behind the tables (condenser, objective
pre-field, projector, hysteresis), the spot sizes (1-9), the BM-Ceta-type camera model and the alignment
procedures. On an aberration-corrected column (|Cs| < 0.1 mm) the coma-free alignment by Zemlin defocus differences
is skipped (coma is tuned with the corrector). Correctors themselves (tuning, higher-order aberrations beyond C5),
monochromators, EELS and 4D-STEM are not modelled.

## Mechanical column layout

`column_geometry.elements` lists individual components. Each entry has a unique `id`, a `kind`
(`lens`, `aperture`, `deflector`, `stigmator`, `blanker`, `specimen`, `screen`, or `detector`)
and `z_mm`, with zero at the specimen and positive values towards the source. Optional fields are
`label`, `note`, and `diameters_um` for aperture references. The plot also displays the simulated
aperture sizes from `column.apertures_um` when an element's id matches one of its keys.
`pole_piece_gap_mm` describes a gap centered on the specimen. These coordinates describe the
mechanical layout. The live rays use the existing schematic optical model.

## NeXus column file (Cs, apertures, cameras, stage limits)

`nexus:` names the NeXus NXem files of the column, one per mode. The first one (`tem_imaging` first) also sets the
twin's live column at start: objective Cs / Cc, energy spread, the C2 / objective / SA aperture sizes, the BM-Ceta
(pixels, pixel size), the SmartCam pixel and the stage limits. See `nexus/README.md` ("Instrument parameters").
For your own microscope: copy `nexus/talos_f200x_tem.yaml`, edit it, and point `nexus: tem_imaging:` to it.
