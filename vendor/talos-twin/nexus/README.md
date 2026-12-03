# NeXus (NXem) instrument models

The column of the TEM Alignment Twin 3, written as NeXus files in YAML, one file per operating mode:

| File | Mode | Solved with emtwin |
|---|---|---|
| `talos_f200x_tem.yaml` | TEM imaging | 16 LM steps at 120 and 200 kV. Standard TEM ray model at 200 kV gives Cs 1.22 mm and Cc 2.28 mm at the camera |
| `talos_f200x_diffraction.yaml` | selected-area diffraction | 250 mm projector setting at 120 and 200 kV |
| `talos_f200x_stem.yaml` | STEM: probe formed by the objective pre-field | semi-angle 15.5 mrad (50 µm C2), camera length 429 mm |
| `titan_3217_tem.yaml` | 300 kV TEM imaging | 16 LM steps and Titan column geometry |
| `titan_3217_diffraction.yaml` | 300 kV selected-area diffraction | 21 projector settings from 18.5 to 2050 mm |

`make_talos_config.py` writes all three (`python make_talos_config.py [folder that contains emtwin]`).

## Structure: the NeXus EM standard

The files follow the NXem application definition and the EM base classes
(https://manual.nexusformat.org/classes/base_classes/em-structure.html); YAML instead of HDF5 so that they
can be read and edited by hand. emtwin (Koch group) reads YAML, JSON and HDF5/NeXus as the same tree:
a group is a mapping with `"@NX_class"`, a field is a value or `{value: ..., "@units": ...}`.

```
/entry1                                 NXentry   (definition: NXem)
  column_reference_frame                NXcoordinate_system   origin = virtual source, +z = beam direction
  measurement                           NXem_measurement
    instrument                          NXem_instrument   (name, type: tem, fabrication: NXfabrication)
      ebeam_column                      NXebeam_column
        electron_source                 NXsource                  200 kV X-FEG
        gun_lens, accelerator           NXelectromagnetic_lens    electrostatic
        gun_deflector                   NXdeflector               gun shift / tilt
        c1_lens, c2_lens                NXelectromagnetic_lens    spot size, intensity
        c2_aperture                     NXaperture                + positioner_x / positioner_y (NXpositioner), holes
        condenser_stigmator             NXdeflector (quadrupole)
        beam_deflector_upper / _lower   NXdeflector               beam shift / tilt, pivot points
        objective_lens                  NXelectromagnetic_lens    S-TWIN type; aberrations (NXaberration_model): Cs, Cc
        objective_aperture              NXaperture                + positioners, holes 10 / 20 / 40 um
        objective_stigmator             NXdeflector (quadrupole)
        image_deflector_upper / _lower  NXdeflector               image / diffraction shift
        sa_aperture                     NXaperture                + positioners, holes 10 / 40 / 100 / 200 um
        diffraction_lens, intermediate_lens, projector_lens_1, projector_lens_2   NXelectromagnetic_lens
      optics                            NXem_optical_system       probe, magnification / camera length,
                                                                  semi-convergence angle, defocus
      viewing_screen                    NXdetector                fluorescent screen (SmartCam / FluCam)
      bm_ceta                           NXdetector                4096 x 4096, 14 um
      stage                             NXmanipulator             positioner_x/y/z/alpha/beta: soft limits
  sample                                NXsample                  MoS2 monolayer (emtwin's wave simulation)
```

Positions are `NXtransformations` chains (`depends_on`). emtwin extensions inside the elements:
`optics_model` (field model: Glaser lens, einzel lens, multipole; excitation condition: focus / crossover /
parallel; `hysteresis`: Jiles-Atherton yoke model) and `geometry` (for drawing).

## Use in the twin

### 1. Instrument parameters (live, at every start)

The instrument profile (`instruments/<name>.yaml`) names the NeXus files of its column under `nexus:`. At start the
twin reads the first one (`tem_imaging` first) and takes from it, where present (`tem_twin3/nexus_params.py`):

| NeXus field | Twin |
|---|---|
| `ebeam_column/objective_lens/aberrations/c_3_0/magnitude` | Cs for the live model and the standard TEM image phase; 0 or negative for a corrected column |
| `ebeam_column/objective_lens/aberrations/c_5_0/magnitude` | C5 (corrected columns) |
| `ebeam_column/image_corrector/aberrations/c_3_0`, `c_5_0` (NXcorrector_cs) | residual Cs / C5 after an image corrector: replace the objective's for TEM |
| `ebeam_column/probe_corrector/aberrations/c_3_0`, `c_5_0` (NXcorrector_cs) | residual Cs / C5 of the STEM probe after a probe corrector |
| `ebeam_column/objective_lens/aberrations/c_c/magnitude` | Cc in the kinetic-energy convention (−E × defocus change per eV) |
| `ebeam_column/electron_source/optics_model/energy_spread` | gun energy spread in eV FWHM |
| `ebeam_column/{c2,objective,sa}_aperture/holes/hole_*/diameter` | aperture sizes: twin page, AutoScript `apertures`, aligners |
| `bm_ceta/number_of_pixels`, `x_pixel_size` | BM-Ceta size and pixel (AutoScript pixel size, image sizes) |
| `viewing_screen/x_pixel_size` | SmartCam (Flucam) pixel |
| `stage/positioner_{x,y,z,alpha,beta}/soft_limit_min`, `soft_limit_max` | stage limits: AutoScript `get_axis_limits`, moves outside are refused, page sliders |

Anything the file does not have keeps the built-in Talos value. The same values can also be written directly in
the instrument profile (`column:` section, see `instruments/README.md`); those win over the NeXus file. The server log shows what was taken, e.g.
`Column from NeXus talos_f200x_tem.yaml: objective aperture 10/20/40 um; camera 4096 px x 14 um; stage ...; Cs 1.2 mm`.
Check a file without starting the twin: `python -m tem_twin3.nexus_params nexus/talos_f200x_tem.yaml`.

Your own microscope: copy `talos_f200x_tem.yaml`, change the values (e.g. Cs, the aperture holes, the camera, the
stage limits), copy an instrument profile and point its `nexus: tem_imaging:` to the new file, then start the twin
with that instrument.

### 2. Full simulation (on request)

The twin's own fast model stays the default. On request, `tem_twin3/fullsim.py` puts the twin's current state
into the NeXus model of the selected mode and runs emtwin. Each instrument can specify its own models under
`nexus:` in its profile. Profiles with a configured model or mechanical column geometry require an explicit model
for the requested mode. Legacy profiles without models use the Talos defaults. The simulation resolves fitted
aperture diameters and detector sampling from the active profile before tracing.
The calculation uses Runge-Kutta ray tracing (TEMGYM Advanced field models), rays ->
illuminating wave, abTEM multislice through the specimen, propagation to the camera, NeXus output. The twin's
state at that moment is stored under `/entry1/measurement/event1` (NXem_event_data: optics, column, stage) with the
twin's hidden misalignments in `event1/twin_state`.

    cfg = microscope.service.autoscript.server.configuration
    r = json.loads(cfg.get_value("twin.fullsim"))              # current mode, camera size from twin_settings.yaml
    r = json.loads(cfg.get_value("twin.fullsim=stem,1024"))    # mode and camera size

or the workbench: Column > Full simulation (emtwin). Settings: `full_simulation` in `twin_settings.yaml`.

Carried over from the twin: mode, high tension, C2 / objective / SA apertures (size, in or out), true defocus
(focus + specimen height), objective astigmatism (calibrated on the objective stigmator), beam tilt off the
coma-free axis (both beam deflectors, no shift at the specimen), objective-aperture offset, camera readout.
In standard TEM imaging, the camera pixel is scaled to the twin's field at the selected magnification.
The configured Cs and Cc calibrate the image wave phase. Cs sets the spherical term at the nominal energy.
Cc gives the slope of defocus with electron energy at the specimen, −Cc/E, applied to each energy mode.
The live model multiplies the magnitude of this slope by the Gaussian standard deviation of the source energy
to get RMS focal spread. The NeXus result `image_aberration_calibration` records both the ray-traced and
applied values. The exported `first_order` properties continue to describe the magnetic field model.

An LM step selects `optics.low_magnification_program` in the TEM model. Each row specifies kV, nominal
magnification, and peak fields in tesla for the listed lenses. The objective field is zero. The diffraction
lens forms the first intermediate image and takes the defocus adjustment. The condenser crossover offset
is relative to the C2 aperture plane. The objective aperture acts as a field stop when inserted and the
SA aperture limits the accepted rays. The BM-Ceta keeps its physical pixel size for the selected binning.
The output includes actual camera magnification, object pixel size, and defocus. The LM detector image
uses paraxial bright-field projection of a copper mesh with perforated carbon support.

For TEM diffraction, `optics.camera_length_program` specifies the projector fields by high tension and nominal
camera length. Each `settings` row contains kV, mm, then one peak field in tesla per entry in `lenses`.
The full simulation selects the row before tracing and checks the angular magnification and diffraction focus
at the camera. The detector retains its physical pixel size for the selected binning.

## Limits (estimates)

* The Glaser lens profile is an effective magnetic field. Its ray-traced aberrations follow from that field
  and the optical geometry. Image-phase calibration incorporates the configured Cs and Cc.
* STEM: the specimen sits in the middle of the objective gap (pre-field forms the probe); probe Cs 0.59 mm.
* The multislice specimen is a MoS2 monolayer. LM uses the macroscopic reference mesh.
* Not carried over yet: condenser misalignments, gun tilt / shift, drift, the hysteresis state of the twin's
  lenses (the YAML files carry the Jiles-Atherton models; emtwin.Imperfections can apply them).
* A C2 aperture taken out is modelled as a 300 um opening (the beam is limited further up; wider rays leave the
  range of the third-order field expansion); in STEM the largest C2 aperture (150 um) is used.
