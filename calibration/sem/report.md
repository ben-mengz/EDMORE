# SEM twin calibration: semcal_sem_20261203-145113 + semcal_sem_20261203-143123

- stage T: SmartSEM limits 0 .. 0 (axis locked or not motorised): the twin keeps its own
- stage M: SmartSEM limits 0 .. 0 (axis locked or not motorised): the twin keeps its own
- **inventory**: 104 of 124 names known, AP_FRAME_TIME in ms, 3 state texts, 2 aliases, 33 constants
- **scan rates**: dwell 62, 112, 216, 415, 815, 1612, 3211, 6409, 12809, 25609, 51209, 102409, 204809, 409609, 819209, 1638409 ns, line overhead 170.7, 88.6, 105.1, 141.6, 168.8, 234.7, 257.9, 306.6, 306.6, 312.4, 312.4, 312.4, 312.4, 312.4, 312.5, 312.7 us
- **stores**: 1024 * 768, 512 * 384, 2048 * 1536, 3072 * 2304, 4096 * 3072, , 6144 * 4608, 8192 * 6144, 12288 * 9216, 16384 * 12288, 24576 * 18432, 32768 * 24576; Grab region convention: None
- **magnification**: field width x mag = 1003.4 mm (twin had 114 mm), mag range [1137.0, 17552678.0]
- **stage x/y**: picture moves 0.892 x the asked move (spread 0.229), backlash 281-760 nm, +x/+y turned -179.0 deg; scan rotation sense -1.0; speed 7.93 mm/s
- **scan rotation**: the picture turns -0.96 deg per deg of AP_SCANROTATION (images: 0->-5.4, 10->-10.6, 30->-26.9, 90->-92.8, -10->4.0)
- **stage rotation**: picture turns -0.58 deg per deg of stage r
- **stage z**: best-focus WD + z = 47.325 mm (twin had 40.0), dWD/dz = -1.099
- **stigmator**: line-focus separation per % = [[-0.541, -0.763], [0.787, -0.491]] um (start residual [0.33, 0.85] um)
- **convergence angle**: 7.46 mrad (twin model 2.54 mrad)
- **aperture alignment**: picture move per defocus per % = [[-0.00048, 0.00029], [0.00016, 0.00029]]
- **stigmator centring**: not measured (AP_STIG_ALIGN_X not known on this SEM: stigmator centring not measured)
- **brightness / contrast**: {'contrast_doubling_pct': 2.9527704457874457} (twin had 0.02 per %, doubling every 10 %)
- **noise**: InLens detects 0.00264 electrons per incident electron (rates ['2us', '4us', '8us', '16us', '32us', '64us', '128us'])
- **detectors**: ['InLens', 'SE2', 'ESB']; by index: {0: '', 1: '', 2: 'SE2', 3: '', 4: '', 5: '', 6: '', 7: '', 8: '', 9: 'InLens', 10: '', 11: ''}
- **drift**: settling 52.3 nm/s decaying in 5 s, steady [-0.26, -0.15] nm/s, random 8.23
- **resolution**: probe FWHM <= 5.8 nm at 5.0 kV (edge widths [3.3] nm)
- **probe current**: 3.7e-09 ... 1.14e-08 A over 8 kV x 7 apertures

### Filled in from semcal_sem_20261203-143123: api.grab_region, response.beam_shift_nm_per_pct, checks.frame_wall_over_readback

  - stage T: SmartSEM limits 0 .. 0 (axis locked or not motorised): the twin keeps its own
  - stage M: SmartSEM limits 0 .. 0 (axis locked or not motorised): the twin keeps its own
  - **inventory**: 104 of 124 names known, AP_FRAME_TIME in ms, 3 state texts, 2 aliases, 33 constants
  - **scan rates**: dwell 66, 114, 215, 416, 815, 1613, 3211, 6409, 12809, 25609, 51209, 102409, 204809, 409609, 819209, 1638409 ns, line overhead 139.4, 80.3, 93.8, 144.9, 178.4, 225.3, 257.9, 306.6, 306.6, 312.4, 312.4, 312.4, 312.4, 312.4, 312.5, 312.7 us
  - frame time: one frame takes 0.38 x what AP_FRAME_TIME says (frames above 0.15 s)
  - **stores**: 1024 * 768, 512 * 384, 2048 * 1536, 3072 * 2304, 4096 * 3072, , 6144 * 4608, 8192 * 6144, 12288 * 9216, 16384 * 12288, 24576 * 18432, 32768 * 24576; Grab region convention: display_1024
  - **magnification**: field width x mag = 1003.4 mm (twin had 114 mm), mag range [1137.0, 17552678.0]
  - **stage_xy**: analysis failed: too few clean stage moves
  ```
Traceback (most recent call last):
  File "calibration\sem\semcal_analyze.py", line 223, in run
    fn()
  File "calibration\sem\semcal_analyze.py", line 404, in a_stage_xy
    raise RuntimeError("too few clean stage moves")
RuntimeError: too few clean stage moves
```
  - **scan rotation**: the picture turns -1.05 deg per deg of AP_SCANROTATION (images: 0->-5.5, 10->-11.9, 30->-31.5, 90->-93.6, -10->2.2)
  - **stage rotation**: picture turns -0.83 deg per deg of stage r
  - **beam shift**: 20 um field: 1465.8 nm/%; matrix [[-1444.6, 284.9], [-276.7, -1432.7]] nm/%
  - **stigmator**: line-focus separation per % = [[-0.613, -0.831], [0.874, -0.588]] um (start residual [0.19, 0.19] um)
  - **convergence angle**: 7.51 mrad (twin model 2.54 mrad)
  - **stigmator centring**: not measured (AP_STIG_ALIGN_X not known on this SEM: stigmator centring not measured)
  - **detectors**: []; by index: {}
  - **probe current**: 3.7e-09 ... 1.14e-08 A over 8 kV x 7 apertures

## Sections not complete on the microscope (semcal_sem_20261203-145113)

- resolution: AP_MAG = 2.00679e+06 outside (1.0, 2000000.0)
