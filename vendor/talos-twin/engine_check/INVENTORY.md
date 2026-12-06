# Page physics in the Python engine: inventory

Written by `python engine_check/inventory.py`; do not edit by hand.

The twin page (`tem_twin3/web/tem-alignment-twin.html`) has 372 functions. 184 are in the Python engine; 184 of those ran inside the golden check (20 scenarios, 413 steps, every value compared with the page). 28 are STEM display or the page's own STEM procedures, 160 are operator procedures or display code that the engine does not need.

## Ported

| Page function | Python | Ran in a passing golden scenario |
|---|---|---|
| `apCentre` | engine/core.py `ap_centre` | yes |
| `apInterp` | engine/core.py `apply_column` | yes |
| `apMechanisms` | engine/core.py `ap_mechanisms` | yes |
| `apNear` | engine/core.py `apply_column` | yes |
| `applyCalibration` | engine/core.py `apply_calibration` | yes |
| `applyColumn` | engine/core.py `apply_column` | yes |
| `applyInstrument` | engine/core.py `apply_instrument` | yes |
| `applyLevel` | engine/core.py `apply_level` | yes |
| `applyOptics` | engine/core.py `apply_optics` | yes |
| `arealAt` | engine/stem.py `areal_map` | yes |
| `autoBeam` | engine/auto.py `beam` | yes |
| `autoBeamCore` | engine/auto.py `beam_core` | yes |
| `autoBeamShift` | engine/auto.py `beamshift` | yes |
| `autoGun` | engine/auto.py `gun` | yes |
| `autoStig` | engine/auto.py `c2stig` | yes |
| `b64f32` | engine/imaging.py `b64` | yes |
| `b64OfTyped` | engine/imaging.py `b64` | yes |
| `bandFrac` | engine/stem.py `band_frac` | yes |
| `beamCurrent` | engine/core.py `beam_current` | yes |
| `beamFrac` | engine/core.py `beam_frac` | yes |
| `beamNm` | engine/core.py `beam_nm` | yes |
| `beamPosition` | engine/stem.py `beam_position` | yes |
| `bfFraction` | engine/specimen.py `bf_fraction` | yes |
| `bfTable` | engine/specimen.py `bf_table` | yes |
| `boxBlur` | engine/specimen.py `box_blur` | yes |
| `braggTable` | engine/stem.py `bragg_table` | yes |
| `bridgeCommand` | engine/link.py `command` | yes |
| `brightForRadius` | engine/core.py `bright_for_radius` | yes |
| `buildMags` | engine/core.py `build_mags` | yes |
| `c2OffAxis` | engine/core.py `c2_off_axis` | yes |
| `cameraDetail` | engine/imaging.py `camera_detail` | yes |
| `camLive` | engine/imaging.py `cam_live` | yes |
| `chanRegions` | engine/stem.py `chan_regions` | yes |
| `circleOverlap` | engine/imaging.py `circle_overlap` | yes |
| `clamp` | engine/jsmath.py `clamp` | yes |
| `classMap` | engine/imaging.py `class_map` | yes |
| `classMapArray` | engine/imaging.py `class_map_array` | yes |
| `clMm` | engine/core.py `cl_mm` | yes |
| `clRot` | engine/core.py `cl_rot` | yes |
| `coherentT` | engine/stem.py `coherent_t` | yes |
| `colDetRings` | engine/column.py `on_det` | yes |
| `columnCL` | engine/column.py `camera_length` | yes |
| `columnOps` | engine/column.py `ops` | yes |
| `columnPlanes` | engine/column.py `planes` | yes |
| `columnRays` | engine/column.py `rays` | yes |
| `columnReport` | engine/column.py `report` | yes |
| `columnSetup` | engine/column.py `setup` | yes |
| `columnTrace` | engine/column.py `trace` | yes |
| `coverage` | engine/imaging.py `coverage` | yes |
| `crystalDiffraction` | engine/specimen.py `crystal_diffraction` | yes |
| `crystalTilt` | engine/specimen.py `crystal_tilt` | yes |
| `deepMerge` | engine/jsmath.py `deep_merge` | yes |
| `detAngles` | engine/stem.py `det_angles` | yes |
| `detFitted` | engine/core.py `det_fitted` | yes |
| `detGO` | engine/stem.py `det_go` | yes |
| `diffField` | engine/core.py `tem_diff_half` | yes |
| `discFrac` | engine/stem.py `disc_frac` | yes |
| `edsAreal` | engine/stem.py `eds_areal` | yes |
| `edsEff` | engine/stem.py `eds_eff` | yes |
| `edsFwhm` | engine/stem.py `eds_fwhm` | yes |
| `edsProfiles` | engine/stem.py `eds_profiles` | yes |
| `ewBandLimited` | engine/waves.py `band_limited` | yes |
| `ewBandMap` | engine/waves.py `band_limited` | yes |
| `ewBfTable` | engine/waves.py `bf_table` | yes |
| `ewDec` | engine/waves.py `dec` | yes |
| `ewDiffraction` | engine/waves.py `diffraction` | yes |
| `ewFilmK` | engine/waves.py `film_k` | yes |
| `ewSample` | engine/waves.py `sample` | yes |
| `ewStoreTilt` | engine/waves.py `store_tilt` | yes |
| `ewThick` | engine/waves.py `thick` | yes |
| `ewTiltK` | engine/waves.py `tilt_k` | yes |
| `exitWave` | engine/imaging.py `exit_wave` | yes |
| `fegApply` | engine/core.py `feg_apply` | yes |
| `fegSnap` | engine/core.py `feg_snap` | yes |
| `fft1` | numpy.fft | yes |
| `fft2` | numpy.fft (specimen.multislice, imaging.hr_image) | yes |
| `filmThickness` | engine/specimen.py `film_thickness` | yes |
| `findBeam` | engine/auto.py `find_beam` | yes |
| `findSite` | engine/specimen.py `find_site` | yes |
| `frame` | engine/link.py `frame` | yes |
| `gauss` | engine/core.py `gauss` | yes |
| `geometry` | engine/imaging.py `geometry` | yes |
| `hash` | engine/jsmath.py `hash3` | yes |
| `holderToggle` | engine/core.py `holder_toggle` | yes |
| `hrImage` | engine/imaging.py `hr_image` | yes |
| `hyp` | engine/auto.py `hyp` | yes |
| `inRegs` | engine/stem.py `in_regs` | yes |
| `instrHas` | engine/core.py `instr_has` | yes |
| `intensityWalk` | engine/core.py `intensity_walk` | yes |
| `lambdaNm` | engine/core.py `lambda_nm` | yes |
| `liveExposure` | engine/imaging.py `live_exposure` | yes |
| `log` | engine/core.py `log` | yes |
| `loop` | engine/core.py `update_realism` | yes |
| `lutAt` | engine/stem.py `lut_at` | yes |
| `magIndex` | engine/core.py `mag_index` | yes |
| `magLabel` | engine/core.py `mag_label` | yes |
| `matElements` | engine/stem.py `mat_elements` | yes |
| `matZ` | engine/stem.py `mat_z` | yes |
| `metrics` | engine/imaging.py `metrics` | yes |
| `misState` | engine/core.py `mis_state` | yes |
| `model` | engine/core.py `model` | yes |
| `msEvent` | engine/multi.py `event` | yes |
| `msF32` | engine/multi.py `f32` | yes |
| `msImageKey` | engine/multi.py `image_key` | yes |
| `msLive` | engine/multi.py `live` | yes |
| `msMaps` | engine/multi.py `maps_wanted` | yes |
| `msNearTilt` | engine/multi.py `near_tilt` | yes |
| `msOptKey` | engine/multi.py `opt_key` | yes |
| `msRequest` | engine/multi.py `request` | yes |
| `msU8` | engine/multi.py `u8` | yes |
| `msWorld` | engine/multi.py `world` | yes |
| `multislice` | engine/specimen.py `multislice` | yes |
| `nearestIdx` | engine/core.py `sync` | yes |
| `needBeam` | engine/auto.py `need_beam` | yes |
| `niceStep` | engine/core.py `nice_step` | yes |
| `observe` | engine/imaging.py `observe` | yes |
| `onScreen` | engine/imaging.py `on_screen` | yes |
| `opsToCanvas` | engine/column.py `png` | yes |
| `opsToSVG` | engine/column.py `svg` | yes |
| `pctF` | engine/stem.py `pct_f` | yes |
| `pixArea` | engine/core.py `pix_area` | yes |
| `polar` | engine/jsmath.py `polar` | yes |
| `probeC5` | engine/stem.py `probe_c5` | yes |
| `probeCs` | engine/stem.py `probe_cs` | yes |
| `probeInfo` | engine/stem.py `probe_info` | yes |
| `probeK` | engine/stem.py `probe_k` | yes |
| `probeOTF` | engine/stem.py `probe_otf` | yes |
| `projParams` | engine/core.py `proj_params` | yes |
| `randomize` | engine/core.py `randomize` | yes |
| `regAngles` | engine/stem.py `reg_angles` | yes |
| `render` | engine/imaging.py `render` | yes |
| `resetControls` | engine/link.py `reset_controls` | yes |
| `resetHyst` | engine/core.py `reset_hyst` | yes |
| `resetTherm` | engine/core.py `reset_therm` | yes |
| `rng` | engine/jsmath.py `rng` | yes |
| `rProbe` | engine/core.py `r_probe` | yes |
| `rutherford` | engine/stem.py `rutherford` | yes |
| `scatterRings` | engine/imaging.py `scatter_rings` | yes |
| `segNames` | engine/core.py `seg_names` | yes |
| `segRegions` | engine/stem.py `seg_regions` | yes |
| `selectedArea` | engine/imaging.py `selected_area` | yes |
| `setExitWave` | engine/waves.py `set` | yes |
| `setSample` | engine/core.py `set_sample` | yes |
| `settle` | engine/auto.py `settle` | yes |
| `sigmaE` | engine/core.py `sigma_e` | yes |
| `smooth` | engine/jsmath.py `smooth` | yes |
| `specimenImage` | engine/imaging.py `specimen_image` | yes |
| `stemAcquire` | engine/stem.py `acquire` | yes |
| `stemAutoCB` | engine/stem.py `auto_cb` | yes |
| `stemCentre` | engine/stem.py `centre` | yes |
| `stemCompute` | engine/stem.py `compute` | yes |
| `stemContext` | engine/stem.py `context` | yes |
| `stemDefaults` | engine/core.py `stem_defaults` | yes |
| `stemFov` | engine/core.py `stem_fov` | yes |
| `stemKey` | engine/stem.py `key` | yes |
| `stemLive` | engine/stem.py `live` | yes |
| `stemLiveChans` | engine/stem.py `live_chans` | yes |
| `stemMaterials` | engine/stem.py `materials` | yes |
| `stemPattern` | engine/stem.py `pattern` | yes |
| `stemProbe` | engine/stem.py `probe` | yes |
| `stemScreenHalf` | engine/core.py `stem_screen_half` | yes |
| `stemSetOn` | engine/core.py `stem_set_on` | yes |
| `stemTile` | engine/stem.py `tile` | yes |
| `stemTileSync` | engine/stem.py `tile` | yes |
| `stemUsable` | engine/stem.py `stem_usable` | yes |
| `stopHit` | engine/imaging.py `stop_hit` | yes |
| `sub` | engine/jsmath.py `sub` | yes |
| `sync` | engine/core.py `sync` | yes |
| `temDiffHalf` | engine/core.py `tem_diff_half` | yes |
| `thermKick` | engine/core.py `therm_kick` | yes |
| `thickF` | engine/core.py `thick_f` | yes |
| `tiltRad` | engine/core.py `tilt_rad` | yes |
| `toSpec` | engine/core.py `to_spec` | yes |
| `truthClass` | engine/imaging.py `truth_map` | yes |
| `truthMap` | engine/imaging.py `truth_map` | yes |
| `twinOptics` | engine/imaging.py `twin_optics` | yes |
| `unit` | engine/core.py `unit` | yes |
| `updateRealism` | engine/core.py `update_realism` | yes |
| `vacuum` | engine/core.py `vacuum` | yes |
| `vacWatch` | engine/core.py `vac_watch` | yes |
| `viewOrigin` | engine/core.py `view_origin` | yes |
| `vnoise` | engine/specimen.py `vnoise` | yes |
| `world` | engine/multi.py `world` | yes |
| `wrapPi` | engine/stem.py `wrap_pi` | yes |

## STEM in the page only (display, the page's own acquisitions, its STEM Auto align)

The live scan lines with noise, the DPC colour wheel, thumbnails, the spectrum plot and EMSA download, the page's own STEM acquisitions and its STEM Auto align tab (operator procedures). With a server, AutoScript gets the expected signals from the engine (stem_signals, stem_eds, ported above) and tem_twin3/stem.py and stem_handlers.py add the counting noise, the analog gain / offset, the DPC / iDPC / dDPC composites and the EDS counts in Python.

28 functions: `bindStemStage`, `buildStemUI`, `compositeImage`, `detOut`, `dpcFrom`, `edsAcquireUI`, `edsSpectrum`, `emsa`, `frameTime`, `idpcFrom`, `meanSharp`, `paintScan`, `renderStemAlign`, `segDraw`, `segLabelsTruth`, `segPaint`, `segTick`, `stemAcquireUI`, `stemAutoAlign`, `stemCentreDisc`, `stemFocusStep`, `stemImageFrom`, `stemInset`, `stemOverlays`, `stemRow`, `stemShot`, `stemThumbs`, `syncStem`

## Specimen tab of the page (stays in the page)

Forms that build a specimen description (polycrystal, powder, defects, phases, multiscale JSON) and send it to the server, and the multiscale status display. The specimens themselves are computed in Python (tem_twin3/multiscale, cif_service.py); how the engine uses them is ported, see above.

19 functions: `bindSpec`, `defSpec`, `msBadge`, `msJsonShow`, `msJsonSpec`, `msLoadingOverlay`, `msLoadSpec`, `msRelease`, `msRoi`, `msStateEvent`, `msTiltStep`, `onSpecEvent`, `phAdd`, `phList`, `phMat`, `phRender`, `polySpec`, `powderSpec`, `syncSpec`

## The page's Auto align tab (not ported: operator procedures, not physics)

They drive the microscope through the same controls a user has, for the page's own Auto align tab. With a server the same procedures run in tem_twin3/autoalign.py and autofunctions.py over AutoScript. The four routines AutoScript reaches through the `auto` command (beam shift, beam / C2 aperture, gun, condenser stigmator) are ported, see above.

38 functions: `apertureDisc`, `apertureRef`, `apUm`, `apWant`, `autoAlign`, `autoDone`, `beamTiltFocus`, `blur5`, `buildSteps`, `centralSpot`, `centreAperture`, `centreOnStructure`, `checkSteps`, `codeSteps`, `ctfModels`, `discCentre`, `fshift`, `guard`, `highlight`, `imageShift`, `maxSearch`, `measureAstig`, `measureDefocus`, `measureTau`, `parabolaStep`, `pxNm`, `refFilmSpot`, `refreshSteps`, `remoteAlign`, `renderAlignList`, `setEngine`, `sharpness`, `showCode`, `simulateDrift`, `solve3`, `standardFocus`, `visibleSteps`, `xcorrShift`

## Display, controls and file export (stay in the page)

Drawing, panels, buttons, the image viewer, downloads, NeXus export dialogs. No microscope state is computed here.

103 functions: `acqState`, `action`, `addToGallery`, `apObj`, `askApertures`, `bilinear`, `bindColumn`, `bindFeg`, `bindRayDock`, `bindSeg`, `brightToKnob`, `buildMagSelect`, `cachePut`, `cameraAcquireUI`, `cameraRoi`, `camGeom`, `camOverlay`, `canDiff`, `canScreen`, `cetaAcquire`, `colReadout`, `columnExport`, `controlSync`, `download`, `download_`, `downloadBlob`, `drawColumn`, `drawDetLayout`, `drawDock`, `drawEds`, `esc`, `escA`, `f1`, `f2`, `fegApi`, `fegFill`, `fegRefresh`, `fftTab`, `fillApSize`, `fmtAng`, `fmtLen`, `fmtPa`, `fx0`, `grab`, `holdRepeat`, `hud`, `imgName`, `ivDraw`, `ivFFT`, `ivHist`, `ivLabels`, `ivMap`, `ivSet`, `knobStep`, `knobToBright`, `liveCrop`, `makePad`, `markTabCues`, `nativeCounts`, `nudge`, `nudgeKey`, `nxsDialog`, `nxsEvent`, `nxsMetadata`, `nxsName`, `nxsRequest`, `nxsSave`, `onLinkEvent`, `openViewer`, `overlays`, `pct`, `pixelView`, `poisson`, `press`, `randn`, `readoutFrac`, `regionAtCentre`, `renderGallery`, `saBlocks`, `sameList`, `setColumnGeometryView`, `setImagingMode`, `setMag`, `setRayDock`, `setScreen`, `showColumnGeometry`, `showTab`, `smartCam`, `statusBar`, `stepIntensity`, `syncCamera`, `temOnly`, `tick`, `tiff16`, `toDisplay`, `toggleAperture`, `toggleBeam`, `truthTable`, `updateCamPanel`, `updateFFT`, `updateWhy`, `vacUI`, `zipStore`

## Engine functions with no page function of the same name

Page code that is not a named function (the `TEM` object, top-level blocks, `bridgeCommand` cases) and helpers.

`auto.clampv`, `auto.run`, `auto.search`, `column.apG`, `column.apert`, `column.coil`, `column.fixed`, `column.font`, `column.go`, `column.hl`, `column.kick`, `column.lab`, `column.lens`, `column.lensG`, `column.num`, `column.out`, `column.rgba`, `column.ring`, `core.cal_get`, `core.clear_caches`, `core.first`, `core.fr`, `core.get`, `core.interp`, `core.js_num`, `core.lam`, `core.mags`, `core.nearest_idx`, `core.sg`, `core.snapshot` (not run by the check), `core.stem_on`, `core.tick` (not run by the check), `core.um`, `imaging.add`, `imaging.beam_on`, `imaging.det`, `imaging.h`, `imaging.lcg_noise`, `imaging.r`, `jsmath.clone`, `jsmath.imul`, `jsmath.js_round`, `jsmath.nxt`, `jsmath.obj`, `jsmath.plain`, `jsmath.sign`, `link.call` (not run by the check), `link.connected` (not run by the check), `link.finite` (not run by the check), `link.notify` (not run by the check), `link.send_event` (not run by the check), `link.state` (not run by the check), `link.wait_connected` (not run by the check), `link.wait_serving` (not run by the check), `multi.bl`, `multi.class_label`, `multi.fx`, `multi.js`, `multi.reset`, `specimen.blur`, `specimen.box1`, `specimen.class_name`, `specimen.hash_np`, `specimen.region` (not run by the check), `specimen.smooth_np`, `specimen.snap`, `specimen.to_spec_np`, `specimen.vnoise_np`, `specimen.white`, `stem.detectors`, `stem.dpc_names`, `stem.one`, `stem.q`, `stem.sec`, `stem.toDet`, `stem.to_precision`, `stem.w`, `waves.at`, `waves.beam_world`, `waves.on`
