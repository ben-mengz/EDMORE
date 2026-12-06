# Cookbook 10, appendix: every TEM and SEM control in each vendor-like layout

[Cookbook](README.md) · [10. Vendor-like UI layouts of the twins](10-ui-layouts.md)

Each row is one control of the TEM twin; each cell gives its name in that layout and where it is (a panel, the status
bar, the toolbar or a menu). "—" means the layout has no such button. Generated from the layouts themselves by
`vendor/talos-twin/tem_twin3/web/layout-table.html` (open it next to the twin page; it loads each layout and lists every
button of its panels, bars and menus), so it changes when `skins.js` changes. Random mixes these panels; its menus
have one maker's structure with item names drawn from the makers per item.

The names and places follow each maker's operator software as far as operating manuals and facility SOPs describe it:

| Layout | After | What that means here |
|---|---|---|
| JEOL-like | JEOL TEM Controller (TEMCON) | menus File and Maintenance; Maintenance > Alignment opens the "Alignment Panel for Maintenance" (DEF Select, Compensator Tilt X / Y, wobblers); High Voltage Control window; MAG / SA DIFF / STD FOCUS / HT WOBB / COND STIG / OL STIG named as the operation-panel keys; the camera is a separate program (Start View, LiveFFT); a STEM menu and the STEM SCAN, DETECTOR and EDS windows |
| Hitachi-like | Hitachi HT7700 / HT7800 TEM system control window | sections HV/Filament operation, Column mode control (Zoom-1, Diff), Camera (Screen / Main, Run, Save), Stage operation; alignments (BH, GT, MDL, stigma, Align Wobb) under the Maintenance pull-down; Function menu; STEM scan, Signal and EDX panels (Column mode control: Zoom-1, Diff, TEM, Scan) |
| Zeiss-like | Zeiss WinTEM (Libra) | pull-down menus File, View, Control, Alignment (Gun Alignment, Illumination, AIS), Settings; panels named as its tab sheets (Gun, EM Mode, Adjust, Vac, Goniometer, STEM, STEM Detectors, EDX); "Set to panel X Y knobs" |
| Thermo-like | Thermo Fisher TEM UI (Talos, Titan) | no maker menus: worksets Setup, Search, Tune, Alignment, Camera, STEM (STEM Imaging, STEM Detector, EDS); the pop-up panel opens any control panel; Direct Alignments; FEG Control / FEG Registers (Set); Stage2 with the wobbler |

Every layout also has a **View** menu that lists its panels under the maker's names (WinTEM has a View menu; the JEOL,
Hitachi and Thermo software list their windows differently, so there it is the one common entry, and a panel can
always be found), and the twin's own **Tools**,
**Window** and **Help**. Not confirmed from a manual and so guessed: the exact JEOL File menu, the Hitachi alignment
items other than BH and MDL, the order of the makers' menu items, and the makers' names of the STEM and EDS panels
and their keys (no STEM manual of any maker was at hand).

| Control | JEOL-like | Hitachi-like | Zeiss-like | Thermo-like |
|---|---|---|---|---|
| High tension down | ◀ (panel High Voltage Control) | ▼ (panel HV/Filament operation) | − HT (panel Gun) | HT < (panel FEG Control) |
| High tension up | ▶ (panel High Voltage Control) | ▲ (panel HV/Filament operation) | + HT (panel Gun) | HT > (panel FEG Control) |
| FEG register: previous | ◀ (panel High Voltage Control) | ▼ (panel HV/Filament operation) | < (panel Gun) | < (panel FEG Control) |
| FEG register: next | ▶ (panel High Voltage Control) | ▲ (panel HV/Filament operation) | > (panel Gun) | > (panel FEG Control) |
| FEG register: recall | Load (panel High Voltage Control) | Recall (panel HV/Filament operation) | Restore (panel Gun) | Set (panel FEG Control) |
| Specimen holder in / out | Holder IN (panel Specimen / Beam) | Insert/Retract (panel Beam / Column valve) | Holder (panel Gun / Beam); Holder (status bar); Holder (menu Control) | Holder Out (panel Beam Settings) |
| Specimen exchange | Exchange… (panel Specimen / Beam); Specimen Exchange… (menu File); Specimen exchange… (menu Tools) | Specimen… (panel Beam / Column valve); Specimen… (menu File); Specimen exchange… (menu Tools) | Specimen… (panel Gun / Beam); Specimen… (menu File); Specimen exchange… (menu Tools) | Sample Exchange… (panel Beam Settings); Specimen exchange… (menu Tools) |
| Beam on / off | Filament ON (panel Specimen / Beam) | On (panel Beam / Column valve) | Filament On (panel Gun / Beam); Beam (status bar); Filament On (menu Control) | Beam (panel Beam Settings) |
| Column valves | Beam Valve (panel Specimen / Beam) | Open/Close (panel Beam / Column valve) | Column Valves (panel Gun / Beam); Valves (status bar); Column Valves (menu Control) | Col. Valves Closed (panel Beam Settings) |
| Imaging mode | MAG (panel Lens Mode) | Zoom-1 (panel Column mode control); ZM1 (status bar) | Image (panel EM Mode); Image (menu Control) | Imaging (panel Mode) |
| Diffraction mode | DIFF (panel Lens Mode) | Diff (panel Column mode control) | Diffraction (panel EM Mode); Diffraction (menu Control) | Diffraction (panel Mode) |
| TEM | TEM (panel Lens Mode); TEM (menu STEM) | TEM (panel Column mode control) | TEM (panel EM Mode); TEM (menu Control) | TEM (panel Mode) |
| STEM | Scanning (panel Lens Mode); STEM (menu STEM) | Scan (panel Column mode control) | STEM (panel EM Mode); STEM (menu Control) | STEM (panel Mode) |
| Normalize lenses | NTRL (panel Lens Mode); Lens NTRL (menu Maintenance) | Lens reset (panel Column mode control); Lens reset (menu Maintenance) | Lens Normalise (panel EM Mode); Lens Normalise (menu Control) | Normalize All (panel Mode) |
| Beam stop | Beam Stopper (panel Lens Mode) | Beam stopper (panel Column mode control) | Beam Stop (panel EM Mode); Beam Stop (menu Control) | Beam Stop (panel Mode) |
| Magnification down | ◀ (panel MAG / CAM L) | ▼ (panel Magnification); LMag (status bar) | − Mag (panel Magnification); Mag− (toolbar) | < (panel Magnification) |
| Magnification up | ▶ (panel MAG / CAM L) | ▲ (panel Magnification) | + Mag (panel Magnification); Mag+ (toolbar) | > (panel Magnification) |
| Camera length down | ◀ (panel MAG / CAM L) | ▼ (panel Magnification) | − CL (panel Magnification) | CL < (panel Magnification) |
| Camera length up | ▶ (panel MAG / CAM L) | ▲ (panel Magnification) | + CL (panel Magnification) | CL > (panel Magnification) |
| Focus down | ◀ (panel OBJ FOCUS) | ▼ (panel Focus) | − Focus (panel Focus) | < (panel Focus) |
| Focus up | ▶ (panel OBJ FOCUS) | ▲ (panel Focus) | + Focus (panel Focus) | > (panel Focus) |
| Standard (eucentric) focus | STD Focus (panel OBJ FOCUS) | Std (panel Focus); STD (status bar) | Reset (panel Focus); Foc (toolbar) | Eucentric Focus (panel Focus) |
| Fine steps | FINE (panel OBJ FOCUS) | Fine (panel Focus) | Fine (panel Focus) | Fine (panel Focus) |
| Coarse steps | COARSE (panel OBJ FOCUS) | Coarse (panel Focus) | Coarse (panel Focus) | Coarse (panel Focus) |
| Spot size down | ◀ (panel BRIGHTNESS / SPOT SIZE) | ▼ (panel Brightness / Spot) | − Spot (panel Illumination) | Spot < (panel Intensity / Spot size) |
| Spot size up | ▶ (panel BRIGHTNESS / SPOT SIZE) | ▲ (panel Brightness / Spot) | + Spot (panel Illumination) | Spot > (panel Intensity / Spot size) |
| Intensity: smaller beam | ◀ (panel BRIGHTNESS / SPOT SIZE) | ▼ (panel Brightness / Spot) | − Illum. (panel Illumination) | Int. < (panel Intensity / Spot size) |
| Intensity: larger beam | ▶ (panel BRIGHTNESS / SPOT SIZE) | ▲ (panel Brightness / Spot) | + Illum. (panel Illumination) | Int. > (panel Intensity / Spot size) |
| Alignment knob X − | ◀ (panel Alignment Panel for Maintenance) | ◀ (panel Alignment) | ◀ (panel Adjust) | ◀ (panel Direct Alignments) |
| Alignment knob X + | ▶ (panel Alignment Panel for Maintenance) | ▶ (panel Alignment) | ▶ (panel Adjust) | ▶ (panel Direct Alignments) |
| Alignment knob Y + | ▲ (panel Alignment Panel for Maintenance) | ▲ (panel Alignment) | ▲ (panel Adjust) | ▲ (panel Direct Alignments) |
| Alignment knob Y − | ▼ (panel Alignment Panel for Maintenance) | ▼ (panel Alignment) | ▼ (panel Adjust) | ▼ (panel Direct Alignments) |
| Aperture X − | ◀ (panel Aperture) | ◀ (panel Movable aperture) | ◀ (panel Apertures) | ◀ (panel Apertures) |
| Aperture X + | ▶ (panel Aperture) | ▶ (panel Movable aperture) | ▶ (panel Apertures) | ▶ (panel Apertures) |
| Aperture Y + | ▲ (panel Aperture) | ▲ (panel Movable aperture) | ▲ (panel Apertures) | ▲ (panel Apertures) |
| Aperture Y − | ▼ (panel Aperture) | ▼ (panel Movable aperture) | ▼ (panel Apertures) | ▼ (panel Apertures) |
| Aperture in / out (selected) | IN / OUT (panel Aperture) | In/Out (panel Movable aperture) | In / Out (panel Apertures) | — |
| Aperture size down (selected) | ◀ (panel Aperture) | ▼ (panel Movable aperture) | − Size (panel Apertures) | — |
| Aperture size up (selected) | ▶ (panel Aperture) | ▲ (panel Movable aperture) | + Size (panel Apertures) | — |
| Stage X − | ◀ (panel Stage) | — | — | ◀ (panel Stage2) |
| Stage X + | ▶ (panel Stage) | — | — | ▶ (panel Stage2) |
| Stage Y + | ▲ (panel Stage) | — | — | ▲ (panel Stage2) |
| Stage Y − | ▼ (panel Stage) | — | — | ▼ (panel Stage2) |
| Stage to centre | ⌂ (panel Stage) | Reset (panel Stage operation) | — | ⌂ (panel Stage2) |
| Stage go to X / Y | — | Start (panel Stage operation) | Go (panel Goniometer) | Go (panel Stage2) |
| Stage Z down | ◀ (panel Stage) | ▼ (panel Stage operation) | − Z (panel Goniometer) | Z < (panel Stage2) |
| Stage Z up | ▶ (panel Stage) | ▲ (panel Stage operation) | + Z (panel Goniometer) | Z > (panel Stage2) |
| Tilt α down | ◀ (panel Stage) | ▼ (panel Stage operation) | − α (panel Goniometer) | α < (panel Stage2) |
| Tilt α up | ▶ (panel Stage) | ▲ (panel Stage operation) | + α (panel Goniometer) | α > (panel Stage2) |
| Tilt β down | ◀ (panel Stage) | ▼ (panel Stage operation) | − β (panel Goniometer) | β < (panel Stage2) |
| Tilt β up | ▶ (panel Stage) | ▲ (panel Stage operation) | + β (panel Goniometer) | β > (panel Stage2) |
| Tilt α = β = 0 | Stage Neutral (tilt) (panel Stage) | Tilt reset (panel Stage operation) | Zero Tilt (panel Goniometer) | Reset Tilt (panel Stage2) |
| Camera live | Start View (panel Camera View) | Run (panel Camera); RUN (status bar); Run (menu Function) | Live (panel Camera); Live (toolbar) | Search (panel Camera) |
| Acquire image | Acquire (panel Camera View); Save Image… (menu File) | Save (panel Camera); SAVE (status bar); Save file setting… / Save (menu File); Save (menu Function) | Acquire (panel Camera); Grab (toolbar); Save Image (menu File) | Acquire (panel Camera) |
| Live FFT | LiveFFT (panel Camera View) | FFT (panel Camera); FFT (menu Function) | FFT (panel Camera) | Live FFT (panel Camera) |
| Screen up / down | — | Screen / Main (panel Camera); SCRN (status bar); Screen / Main camera (menu Function) | — | — |
| Screen down | DOWN (panel Camera View) | — | Screen Down (panel Camera) | Screen Down (panel Camera) |
| Screen up | UP (panel Camera View) | — | Screen Up (panel Camera) | Screen Lift (panel Camera) |
| Exposure time down | ◀ (panel Camera View) | ▼ (panel Camera) | − Exp. (panel Camera) | Exp. < (panel Camera) |
| Exposure time up | ▶ (panel Camera View) | ▲ (panel Camera) | + Exp. (panel Camera) | Exp. > (panel Camera) |
| Binning down | ◀ (panel Camera View) | ▼ (panel Camera) | − Bin (panel Camera) | Bin < (panel Camera) |
| Binning up | ▶ (panel Camera View) | ▲ (panel Camera) | + Bin (panel Camera) | Bin > (panel Camera) |
| Image correction | Gain / Raw (panel Camera View) | Change (panel Camera) | Correction (panel Camera) | Processing (panel Camera) |
| STEM magnification down | ◀ (panel STEM SCAN) | ▼ (panel STEM scan) | − STEM Mag (panel STEM) | Mag < (panel STEM Imaging) |
| STEM magnification up | ▶ (panel STEM SCAN) | ▲ (panel STEM scan) | + STEM Mag (panel STEM) | Mag > (panel STEM Imaging) |
| STEM camera length down | ◀ (panel STEM SCAN) | ▼ (panel STEM scan) | − CL (panel STEM) | CL < (panel STEM Imaging) |
| STEM camera length up | ▶ (panel STEM SCAN) | ▲ (panel STEM scan) | + CL (panel STEM) | CL > (panel STEM Imaging) |
| Scan rotation − | ◀ (panel STEM SCAN) | ▼ (panel STEM scan) | − Scan Rot (panel STEM) | Rotation < (panel STEM Imaging) |
| Scan rotation + | ▶ (panel STEM SCAN) | ▲ (panel STEM scan) | + Scan Rot (panel STEM) | Rotation > (panel STEM Imaging) |
| Scan: search | SEARCH (panel STEM SCAN); SEARCH (menu STEM) | Fast (panel STEM scan) | Search (panel STEM) | Search (panel STEM Imaging) |
| Scan: preview | PREVIEW (panel STEM SCAN); PREVIEW (menu STEM) | Slow (panel STEM scan) | Preview (panel STEM) | Preview (panel STEM Imaging) |
| Scan stop (park the beam) | SPOT (park) (panel STEM SCAN); SPOT (park) (menu STEM) | Spot (park) (panel STEM scan) | Spot Mode (panel STEM) | Stop (park beam) (panel STEM Imaging) |
| STEM acquire (all shown detectors) | PHOTO (panel STEM SCAN); PHOTO (menu STEM) | Capture (panel STEM scan); Capture (STEM) (menu Function) | Grab (panel STEM) | Acquire (panel STEM Imaging) |
| Main view: scan image | STEM IMAGE (panel STEM SCAN) | Scan image (panel STEM scan) | STEM Image (panel STEM) | Scan (panel STEM Imaging) |
| Main view: screen / camera | SCREEN (panel STEM SCAN) | Screen (panel STEM scan) | Screen (panel STEM) | Flu screen (panel STEM Imaging) |
| STEM beam blank | BLANK (panel STEM SCAN) | Blank (panel STEM scan) | Blank (panel STEM) | Blank (panel STEM Imaging) |
| C2 probe focus down | − (panel STEM SCAN) | − (panel STEM scan) | − (panel STEM) | − (panel STEM Imaging) |
| C2 probe focus up | + (panel STEM SCAN) | + (panel STEM scan) | + (panel STEM) | + (panel STEM Imaging) |
| STEM auto align | AUTO ALIGN (panel STEM SCAN) | Auto align (panel STEM scan) | Auto Align (panel STEM) | STEM auto align (panel STEM Imaging) |
| STEM auto align stop | STOP (panel STEM SCAN) | Stop (panel STEM scan) | Stop (panel STEM) | Stop (panel STEM Imaging) |
| Detector gain down | ◀ (panel DETECTOR) | ▼ (panel Signal) | − Contrast (panel STEM Detectors) | Contrast < (panel STEM Detector) |
| Detector gain up | ▶ (panel DETECTOR) | ▲ (panel Signal) | + Contrast (panel STEM Detectors) | Contrast > (panel STEM Detector) |
| Detector offset down | ◀ (panel DETECTOR) | ▼ (panel Signal) | − Brightness (panel STEM Detectors) | Brightness < (panel STEM Detector) |
| Detector offset up | ▶ (panel DETECTOR) | ▲ (panel Signal) | + Brightness (panel STEM Detectors) | Brightness > (panel STEM Detector) |
| Detector auto contrast / brightness | ACB (panel DETECTOR) | ABCC (panel Signal) | ABC (panel STEM Detectors) | Auto C/B (panel STEM Detector) |
| Display auto contrast | AUTO DISP (panel DETECTOR) | Auto display (panel Signal) | Auto Display (panel STEM Detectors) | Display auto contrast (panel STEM Detector) |
| DPC rotation − | ◀ (panel DETECTOR) | ▼ (panel Signal) | − DPC Rot (panel STEM Detectors) | DPC rotation < (panel STEM Detector) |
| DPC rotation + | ▶ (panel DETECTOR) | ▲ (panel Signal) | + DPC Rot (panel STEM Detectors) | DPC rotation > (panel STEM Detector) |
| EDS detector in / out | IN / OUT (panel EDS) | Insert/Retract (panel EDX) | In / Out (panel EDX) | Insert (panel EDS) |
| EDS live time down | ◀ (panel EDS) | ▼ (panel EDX) | − Live Time (panel EDX) | Live time < (panel EDS) |
| EDS live time up | ▶ (panel EDS) | ▲ (panel EDX) | + Live Time (panel EDX) | Live time > (panel EDS) |
| EDS dispersion down | ◀ (panel EDS) | ▼ (panel EDX) | − eV/ch (panel EDX) | Dispersion < (panel EDS) |
| EDS dispersion up | ▶ (panel EDS) | ▲ (panel EDX) | + eV/ch (panel EDX) | Dispersion > (panel EDS) |
| EDS acquire spectrum | START (panel EDS) | Start (panel EDX) | Acquire (panel EDX) | Acquire (panel EDS) |
| EDS save spectrum (.msa) | SAVE (.msa) (panel EDS) | Save .msa (panel EDX) | Save .msa (panel EDX) | Save .msa (panel EDS) |
| EDS log scale | LOG (panel EDS) | Log (panel EDX) | Log (panel EDX) | Log scale (panel EDS) |
| Select for the X / Y knobs: Beam shift | BRIGHT SHIFT (panel Alignment Panel for Maintenance); DEF Select: BRIGHT SHIFT (menu Maintenance) | BH (Beam horizontal) (panel Alignment); BH (Beam horizontal) (menu Maintenance) | Illumination Shift (panel Adjust); Illumination: Shift (menu Alignment) | Done (panel Direct Alignments); None (panel Direct Alignments) |
| Select for the X / Y knobs: Condenser stigmator | COND STIG (panel Alignment Panel for Maintenance); COND STIG (menu Maintenance) | Cond. (panel Alignment); CS (Cond. stigma) (menu Maintenance) | Condenser Stigmator (panel Adjust); AIS: Condenser Stigmator (menu Alignment) | Condenser (panel Direct Alignments) |
| Select for the X / Y knobs: Objective stigmator | OL STIG (panel Alignment Panel for Maintenance); OL STIG (menu Maintenance) | Obj. (panel Alignment); OS (Obj. stigma) (menu Maintenance) | Objective Stigmator (panel Adjust); AIS: Objective Stigmator (menu Alignment) | Objective (panel Direct Alignments) |
| Select for the X / Y knobs: Diffraction stigmator | IL STIG (panel Alignment Panel for Maintenance); IL STIG (menu Maintenance) | IL (panel Alignment); IS (IL stigma) (menu Maintenance) | Diffraction Stigmator (panel Adjust); AIS: Diffraction Stigmator (menu Alignment) | Diffraction (panel Direct Alignments) |
| Select for the X / Y knobs: Gun tilt | GUN (panel Alignment Panel for Maintenance); DEF Select: GUN (menu Maintenance) | GT (Gun tilt) (panel Alignment); GT (Gun tilt) (menu Maintenance) | Gun Tilt (panel Adjust); Gun Alignment: Gun Tilt (menu Alignment) | Gun tilt (panel Direct Alignments) |
| Select for the X / Y knobs: Gun shift | GUN SHIFT (panel Alignment Panel for Maintenance); DEF Select: GUN SHIFT (menu Maintenance) | GS (Gun shift) (panel Alignment); GS (Gun shift) (menu Maintenance) | Gun Shift (panel Adjust); Gun Alignment: Gun Shift (menu Alignment) | Gun shift (panel Direct Alignments) |
| Select for the X / Y knobs: Condenser lens centre (C2) | CLA (panel Alignment Panel for Maintenance); DEF Select: CLA (menu Maintenance) | Cond. align (panel Alignment); CA (Cond. align) (menu Maintenance) | Condenser Centring (panel Adjust); Illumination: Condenser Centring (menu Alignment) | Condenser lens centering (panel Direct Alignments) |
| Select for the X / Y knobs: Beam tilt pivot point X | Compensator Tilt X (panel Alignment Panel for Maintenance); Compensator Tilt X (menu Maintenance) | Tilt pivot X (panel Alignment); Tilt pivot X (menu Maintenance) | Pivot Point X (panel Adjust); Illumination: Pivot Point X (menu Alignment) | Beam tilt pp X (panel Direct Alignments) |
| Select for the X / Y knobs: Beam tilt pivot point Y | Compensator Tilt Y (panel Alignment Panel for Maintenance); Compensator Tilt Y (menu Maintenance) | Tilt pivot Y (panel Alignment); Tilt pivot Y (menu Maintenance) | Pivot Point Y (panel Adjust); Illumination: Pivot Point Y (menu Alignment) | Beam tilt pp Y (panel Direct Alignments) |
| Select for the X / Y knobs: Rotation centre (beam tilt) | BRIGHT TILT (HT center) (panel Alignment Panel for Maintenance); BRIGHT TILT (HT center) (menu Maintenance) | MDL (Rot. center) (panel Alignment); MDL (Rot. center) (menu Maintenance) | Rotation Centre (panel Adjust); Rotation Centre (menu Alignment) | Rotation center (panel Direct Alignments) |
| Select for the X / Y knobs: Coma-free alignment X | COMA X (panel Alignment Panel for Maintenance); COMA X (menu Maintenance) | Coma free X (panel Alignment); Coma free X (menu Maintenance) | Coma-free X (panel Adjust); Coma-free X (menu Alignment) | Coma-free alignment X (panel Direct Alignments) |
| Select for the X / Y knobs: Coma-free alignment Y | COMA Y (panel Alignment Panel for Maintenance); COMA Y (menu Maintenance) | Coma free Y (panel Alignment); Coma free Y (menu Maintenance) | Coma-free Y (panel Adjust); Coma-free Y (menu Alignment) | Coma-free alignment Y (panel Direct Alignments) |
| Select for the X / Y knobs: Diffraction alignment (projector) | PLA (panel Alignment Panel for Maintenance); DEF Select: PLA (menu Maintenance) | Proj. align (panel Alignment); Proj. align (menu Maintenance) | Diffraction Shift (panel Adjust); Diffraction Shift (menu Alignment) | Diffraction alignment (panel Direct Alignments) |
| Wobbler off | OFF (panel Alignment Panel for Maintenance); Wobbler OFF (menu Maintenance) | Off (panel Alignment); Align Wobb: Off (menu Maintenance) | Off (panel Adjust); Wobble: Off (menu Alignment) | Off (panel Direct Alignments); Off (panel Stage2) |
| Wobbler image | IMAGE WOBB (panel Alignment Panel for Maintenance); IMAGE WOBB (menu Maintenance) | Image (panel Alignment); Align Wobb: Image (menu Maintenance) | Image (panel Adjust); Wobble: Image (menu Alignment) | Image (panel Direct Alignments); Image (panel Stage2) |
| Wobbler focus | FOCUS (panel Alignment Panel for Maintenance) | Focus (panel Alignment); Align Wobb: Focus (menu Maintenance) | Focus (panel Adjust); Wobble: Focus (menu Alignment) | Focus (panel Direct Alignments); Focus (panel Stage2) |
| Wobbler ht | HT WOBB (panel Alignment Panel for Maintenance); HT WOBB (menu Maintenance) | HV (panel Alignment); Align Wobb: HV (menu Maintenance) | HT (panel Adjust); Wobble: HT (menu Alignment) | HT (panel Direct Alignments); HT (panel Stage2) |
| Magnification range LM | LOW MAG (panel MAG / CAM L) | Low Mag (panel Magnification) | LM (panel Magnification) | LM (panel Magnification) |
| Magnification range Mi | Mi (panel MAG / CAM L) | Mi (panel Magnification) | Mi (panel Magnification) | Mi (panel Magnification) |
| Magnification range SA | SA (panel MAG / CAM L) | SA (panel Magnification) | SA (panel Magnification) | SA (panel Magnification) |
| Magnification range Mh | Mh (panel MAG / CAM L) | High Mag (panel Magnification) | Mh (panel Magnification) | Mh (panel Magnification) |
| Scan search: size down | ◀ (panel STEM SCAN) | ▼ (panel STEM scan) | − Search Store (panel STEM) | Search Frame < (panel STEM Imaging) |
| Scan search: size up | ▶ (panel STEM SCAN) | ▲ (panel STEM scan) | + Search Store (panel STEM) | Search Frame > (panel STEM Imaging) |
| Scan search: dwell ÷2 | ÷2 (panel STEM SCAN) | ÷2 (panel STEM scan) | ÷2 (panel STEM) | ÷2 (panel STEM Imaging) |
| Scan search: dwell ×2 | ×2 (panel STEM SCAN) | ×2 (panel STEM scan) | ×2 (panel STEM) | ×2 (panel STEM Imaging) |
| Scan preview: size down | ◀ (panel STEM SCAN) | ▼ (panel STEM scan) | − Preview Store (panel STEM) | Preview Frame < (panel STEM Imaging) |
| Scan preview: size up | ▶ (panel STEM SCAN) | ▲ (panel STEM scan) | + Preview Store (panel STEM) | Preview Frame > (panel STEM Imaging) |
| Scan preview: dwell ÷2 | ÷2 (panel STEM SCAN) | ÷2 (panel STEM scan) | ÷2 (panel STEM) | ÷2 (panel STEM Imaging) |
| Scan preview: dwell ×2 | ×2 (panel STEM SCAN) | ×2 (panel STEM scan) | ×2 (panel STEM) | ×2 (panel STEM Imaging) |
| Scan acquire: size down | ◀ (panel STEM SCAN) | ▼ (panel STEM scan) | − Grab Store (panel STEM) | Acquire Frame < (panel STEM Imaging) |
| Scan acquire: size up | ▶ (panel STEM SCAN) | ▲ (panel STEM scan) | + Grab Store (panel STEM) | Acquire Frame > (panel STEM Imaging) |
| Scan acquire: dwell ÷2 | ÷2 (panel STEM SCAN) | ÷2 (panel STEM scan) | ÷2 (panel STEM) | ÷2 (panel STEM Imaging) |
| Scan acquire: dwell ×2 | ×2 (panel STEM SCAN) | ×2 (panel STEM scan) | ×2 (panel STEM) | ×2 (panel STEM Imaging) |
| Detector HAADF in / out | IN / OUT (panel DETECTOR) | Insert/Retract (panel Signal) | In / Out (panel STEM Detectors) | Insert (panel STEM Detector) |
| Detector BF in / out | IN / OUT (panel DETECTOR) | Insert/Retract (panel Signal) | In / Out (panel STEM Detectors) | Insert (panel STEM Detector) |
| Detector DF2 in / out | IN / OUT (panel DETECTOR) | Insert/Retract (panel Signal) | In / Out (panel STEM Detectors) | Insert (panel STEM Detector) |
| Detector DF4 in / out | IN / OUT (panel DETECTOR) | Insert/Retract (panel Signal) | In / Out (panel STEM Detectors) | Insert (panel STEM Detector) |
| Detector BF-S in / out | IN / OUT (panel DETECTOR) | Insert/Retract (panel Signal) | In / Out (panel STEM Detectors) | Insert (panel STEM Detector) |
| Detector DF-S in / out | IN / OUT (panel DETECTOR) | Insert/Retract (panel Signal) | In / Out (panel STEM Detectors) | Insert (panel STEM Detector) |
| Main image: HAADF | VIEW (panel DETECTOR) | Display (panel Signal) | Show (panel STEM Detectors) | Show (panel STEM Detector) |
| Main image: BF | VIEW (panel DETECTOR) | Display (panel Signal) | Show (panel STEM Detectors) | Show (panel STEM Detector) |
| Main image: DF2 | VIEW (panel DETECTOR) | Display (panel Signal) | Show (panel STEM Detectors) | Show (panel STEM Detector) |
| Main image: DF4 | VIEW (panel DETECTOR) | Display (panel Signal) | Show (panel STEM Detectors) | Show (panel STEM Detector) |
| Main image: BF-S | VIEW (panel DETECTOR) | Display (panel Signal) | Show (panel STEM Detectors) | Show (panel STEM Detector) |
| Main image: DF-S | VIEW (panel DETECTOR) | Display (panel Signal) | Show (panel STEM Detectors) | Show (panel STEM Detector) |
| Main image: DPC | DPC (panel DETECTOR) | DPC (panel Signal) | DPC (panel STEM Detectors) | DPC (panel STEM Detector) |
| Main image: iDPC | iDPC (panel DETECTOR) | iDPC (panel Signal) | iDPC (panel STEM Detectors) | iDPC (panel STEM Detector) |
| Main image: dDPC | dDPC (panel DETECTOR) | dDPC (panel Signal) | dDPC (panel STEM Detectors) | dDPC (panel STEM Detector) |
| DPC segments: DF4 | DF4 (panel DETECTOR) | DF4 (panel Signal) | DF4 (panel STEM Detectors) | DF4 (panel STEM Detector) |
| DPC segments: DF-S | DF-S (panel DETECTOR) | DF-S (panel Signal) | DF-S (panel STEM Detectors) | DF-S (panel STEM Detector) |
| DPC segments: BF-S | BF-S (panel DETECTOR) | BF-S (panel Signal) | BF-S (panel STEM Detectors) | BF-S (panel STEM Detector) |
| Aperture select C2 | CLA (panel Aperture) | Cond. (panel Movable aperture) | C2 (panel Apertures) | Adjust C2 (panel Apertures) |
| C2 aperture in / out | — | — | — | Out (panel Apertures) |
| C2 aperture size down | — | — | — | < (panel Apertures) |
| C2 aperture size up | — | — | — | > (panel Apertures) |
| Aperture select Objective | OLA (panel Aperture) | Obj. (panel Movable aperture) | Objective (panel Apertures) | Adjust Obj. (panel Apertures) |
| Objective aperture in / out | — | — | — | Out (panel Apertures) |
| Objective aperture size down | — | — | — | < (panel Apertures) |
| Objective aperture size up | — | — | — | > (panel Apertures) |
| Aperture select SA | SAA (panel Aperture) | SA (panel Movable aperture) | SA (panel Apertures) | Adjust SA (panel Apertures) |
| SA aperture in / out | — | — | — | Out (panel Apertures) |
| SA aperture size down | — | — | — | < (panel Apertures) |
| SA aperture size up | — | — | — | > (panel Apertures) |
| Scripting | Scripting… (menu Tools) | Scripting… (menu Tools) | Scripting… (menu Tools) | Scripting… (menu Tools) |
| Ray diagram | Ray diagram… (menu Tools) | Ray diagram… (menu Tools) | Ray diagram… (menu Tools) | Ray diagram… (menu Tools) |
| Alignment procedure (guided) | Alignment procedure (guided)… (menu Tools) | Alignment procedure (guided)… (menu Tools) | Alignment procedure (guided)… (menu Tools) | Alignment procedure (guided)… (menu Tools) |
| Ground truth | Ground truth… (menu Tools) | Ground truth… (menu Tools) | Ground truth… (menu Tools) | Ground truth… (menu Tools) |
| Twin settings (misalignment, drift, guide cues) | Twin settings (misalignment, drift, guide cues)… (menu Tools) | Twin settings (misalignment, drift, guide cues)… (menu Tools) | Twin settings (misalignment, drift, guide cues)… (menu Tools) | Twin settings (misalignment, drift, guide cues)… (menu Tools) |
| Show panel: Alignment | Alignment Panel for Maintenance (menu View); Alignment… (menu Maintenance) | Alignment (menu View) | Adjust (menu View) | Direct Alignments (menu View) |
| Show panel: Apertures | Aperture (menu View); Aperture… (menu Maintenance) | Movable aperture… (menu Maintenance); Movable aperture (menu View) | Apertures (menu View); Apertures… (menu Settings) | Apertures (menu View) |
| Show panel: Beam | Specimen / Beam (menu View) | Beam / Column valve (menu View) | Gun / Beam (menu View) | Beam Settings (menu View) |
| Show panel: Camera | Camera View (menu View) | Camera (menu View) | Camera (menu View); Camera… (menu Settings) | Camera (menu View) |
| Show panel: STEM detectors | DETECTOR (menu View); DETECTOR… (menu STEM) | Signal… (menu Function); Signal (menu View) | STEM Detectors (menu View); STEM Detectors… (menu Settings) | STEM Detector (menu View) |
| Show panel: EDS | EDS (menu View); EDS… (menu STEM) | EDX… (menu Function); EDX (menu View) | EDX (menu View); EDX… (menu Settings) | EDS (menu View) |
| Show panel: Focus | OBJ FOCUS (menu View) | Focus (menu View) | Focus (menu View) | Focus (menu View) |
| Show panel: High tension / Gun | High Voltage Control (menu View) | HV/Filament operation (menu View) | Gun (menu View) | FEG Control (menu View) |
| Show panel: Illumination | BRIGHTNESS / SPOT SIZE (menu View) | Brightness / Spot (menu View) | Illumination (menu View) | Intensity / Spot size (menu View) |
| Show panel: Status | Main (menu View) | Information (menu View) | Vac (menu View) | Vacuum (menu View) |
| Show panel: Magnification | MAG / CAM L (menu View) | Magnification (menu View) | Magnification (menu View) | Magnification (menu View) |
| Show panel: Mode | Lens Mode (menu View) | Column mode control (menu View) | EM Mode (menu View) | Mode (menu View) |
| Show panel: STEM scan | STEM SCAN (menu View); STEM SCAN… (menu STEM) | STEM scan… (menu Function); STEM scan (menu View) | STEM (menu View); STEM… (menu Settings) | STEM Imaging (menu View) |
| Show panel: Stage | Stage (menu View) | Stage operation (menu View) | Goniometer (menu View); Goniometer… (menu Control) | Stage2 (menu View) |

## SEM

Each row is one control of the SEM twin page; each cell gives its name in that layout and where it is. Generated the
same way by `vendor/sem-twin/sem_twin/web/layout-table.html` (served by the SEM twin at `/layout-table.html`). Every
layout has every control (no "—"); Random takes each panel from one of them, so it has every control too (checked
with seeds 1–40, with and without floating panels). The external scan is not part of the page.

| Layout | After | What that means here |
|---|---|---|
| JEOL-like | JEOL SEM Center / InTouchScope | operation windows Observation, HT / Gun, Probe Current, FOCUS / STIG, SCAN, Signal, Alignment (OL APT ALIGN, STIG CENTER, OL WOBB), Stage Navigator; keys named as on the operation panel (HT ON, PC, ACB, AFC, ASC, PHOTO, FREEZE); menus Column, Alignment, Scan, Stage |
| Hitachi-like | Hitachi PC-SEM (SU series) | light-blue operation window with ▲ ▼ fields, the green-on-navy data display, an Alignment window (Aperture Align, Stigma Align X/Y, wobbler), Capture, ABCC, Raster Rotation; menus Operation, Alignment, Stage, Vacuum; a button bar at the bottom |
| Zeiss-like | Zeiss SmartSEM | the SEM Control panel's tab sheets (Gun, Beam, Apertures, Detectors, Scanning, Stage, Vacuum) with "Name =" read-outs, Aperture Align and Stigm. Align on the Apertures tab with Focus Wobble; pull-down menus Beam, Detection, Scanning, Image, Stage, Vacuum, Tools (auto functions, Goto Panel); toolbar and the black data zone |
| Tescan-like | Tescan Essence | dark side bar of panels with expandable headers (Info Panel, Electron Beam, Beam Intensity, Vacuum, WD & Focus, View Field, Scanning, SEM Detectors & Mixer, Alignments with Column Centering and Stigmator Centering, Stage Control, Auto Functions); menus SEM, Stage, Options; vertical image toolbar |
| Thermo-like | Thermo Fisher xT microscope control | pages Beam Control, Navigation, Alignments, Detectors over modules with flap-outs (Column, Beam Current, Lens Alignment with Modulator, Focus / Stigmator, Scan, Detectors with TLD / ETD / CBS); menus Detectors, Scan, Beam, Stage, Vacuum; toolbar (Beam On, Pause, Photo, ACB, AF, AS) and the data bar |

Not confirmed from a manual and so guessed: the exact menu items of each maker, the detector names other than the
Thermo TLD / ETD / CBS, and the order of the panels.

| Control | JEOL-like | Hitachi-like | Zeiss-like | Tescan-like | Thermo-like |
|---|---|---|---|---|---|
| Pump | EVAC (panel Specimen Chamber); EVAC (menu Column) | Evac (panel Vacuum); Evac (menu Vacuum) | Pump (panel Vacuum); Pump (menu Vacuum) | PUMP (panel Vacuum); Pump (menu SEM) | Pump (panel Vacuum); Pump (menu Vacuum) |
| Vent | VENT (panel Specimen Chamber); VENT (menu Column) | Air (panel Vacuum); Air (menu Vacuum) | Vent (panel Vacuum); Vent (menu Vacuum) | VENT (panel Vacuum); Vent (menu SEM) | Vent (panel Vacuum); Vent (menu Vacuum) |
| High vacuum mode | HV (panel Specimen Chamber) | High Vac. (panel Vacuum); High Vac. (menu Vacuum) | High Vac (panel Vacuum); High Vacuum (menu Vacuum) | High Vacuum (panel Vacuum) | High Vacuum (panel Vacuum) |
| Variable pressure (NanoVP) mode | LV (panel Specimen Chamber) | Low Vac. (panel Vacuum); Low Vac. (menu Vacuum) | VP Mode (panel Vacuum); VP Mode (menu Vacuum) | Low Vacuum (panel Vacuum) | Low Vacuum (panel Vacuum) |
| EHT on | HT ON (panel HT / Gun); HT ON (menu Column) | On (panel HV / Emission); HV On (menu Operation) | EHT On (panel Gun); EHT (status bar); EHT On (menu Beam) | HV (panel Electron Beam); HV On (menu SEM) | Beam On (panel Column); Beam On (toolbar); Beam On (menu Beam) |
| EHT off | HT OFF (panel HT / Gun); HT OFF (menu Column) | Off (panel HV / Emission); HV Off (menu Operation) | EHT Off (panel Gun); EHT Off (menu Beam) | HV Off (panel Electron Beam); HV Off (menu SEM) | Beam Off (panel Column); Beam Off (menu Beam) |
| Gun valve open | OPEN (panel HT / Gun); Gun Valve OPEN (menu Column) | Open (panel HV / Emission); Gun valve Open (menu Operation) | Open (panel Gun); Gun (status bar); Open Col. Chamber Valve (menu Beam) | Gun Valve Open (panel Electron Beam); Gun Valve Open (menu SEM) | Valve Open (panel Column) |
| Gun valve close | CLOSE (panel HT / Gun); Gun Valve CLOSE (menu Column) | Close (panel HV / Emission); Gun valve Close (menu Operation) | Close (panel Gun); Close Col. Chamber Valve (menu Beam) | Close (panel Electron Beam); Gun Valve Close (menu SEM) | Valve Close (panel Column) |
| EHT down (preset) | ◀ (panel HT / Gun) | ▼ (panel HV / Emission) | − EHT (panel Gun) | − (panel Electron Beam) | < (panel Column) |
| EHT up (preset) | ▶ (panel HT / Gun) | ▲ (panel HV / Emission) | + EHT (panel Gun) | + (panel Electron Beam) | > (panel Column) |
| EHT set (kV) | SET (panel HT / Gun) | Set (panel HV / Emission) | Set (panel Gun) | OK (panel Electron Beam) | Set (panel Column) |
| Aperture smaller | ◀ (panel Probe Current) | ▼ (panel Probe Current / Aperture) | < Aperture (panel Beam) | − (panel Beam Intensity) | < (panel Beam Current) |
| Aperture larger | ▶ (panel Probe Current) | ▲ (panel Probe Current / Aperture) | Aperture > (panel Beam) | + (panel Beam Intensity) | > (panel Beam Current) |
| Probe current down | ◀ (panel Probe Current) | ▼ (panel Probe Current / Aperture) | − I Probe (panel Beam) | − (panel Beam Intensity) | < (panel Beam Current) |
| Probe current up | ▶ (panel Probe Current) | ▲ (panel Probe Current / Aperture) | + I Probe (panel Beam) | + (panel Beam Intensity) | > (panel Beam Current) |
| Probe current set (pA) | SET (panel Probe Current) | Set (panel Probe Current / Aperture) | Set (panel Beam) | OK (panel Beam Intensity) | Set (panel Beam Current) |
| High current | HIGH PC (panel Probe Current) | High (panel Probe Current / Aperture) | High Current (panel Beam); High Current (menu Beam) | High Current (panel Beam Intensity) | High Current mode (panel Beam Current) |
| Beam blanking | BEAM BLANK (panel Probe Current); Beam Blank (menu Column) | Beam Blank (panel Probe Current / Aperture); Beam Blank (menu Operation) | Beam Blanking (panel Beam); Beam Blanking (menu Beam) | Blank (panel Beam Intensity); Blank (menu SEM) | Beam Blank (panel Beam Current); Blank (toolbar); Beam Blank (menu Beam) |
| Aperture align X − | ◀ (panel Alignment) | ◀ (panel Alignment) | ◀ (panel Apertures) | ◀ (panel Alignments) | ◀ (panel Lens Alignment) |
| Aperture align X + | ▶ (panel Alignment) | ▶ (panel Alignment) | ▶ (panel Apertures) | ▶ (panel Alignments) | ▶ (panel Lens Alignment) |
| Aperture align Y + | ▲ (panel Alignment) | ▲ (panel Alignment) | ▲ (panel Apertures) | ▲ (panel Alignments) | ▲ (panel Lens Alignment) |
| Aperture align Y − | ▼ (panel Alignment) | ▼ (panel Alignment) | ▼ (panel Apertures) | ▼ (panel Alignments) | ▼ (panel Lens Alignment) |
| Stigmator centring X − | ◀ (panel Alignment) | ◀ (panel Alignment) | ◀ (panel Apertures) | ◀ (panel Alignments) | ◀ (panel Lens Alignment) |
| Stigmator centring X + | ▶ (panel Alignment) | ▶ (panel Alignment) | ▶ (panel Apertures) | ▶ (panel Alignments) | ▶ (panel Lens Alignment) |
| Stigmator centring Y + | ▲ (panel Alignment) | ▲ (panel Alignment) | ▲ (panel Apertures) | ▲ (panel Alignments) | ▲ (panel Lens Alignment) |
| Stigmator centring Y − | ▼ (panel Alignment) | ▼ (panel Alignment) | ▼ (panel Apertures) | ▼ (panel Alignments) | ▼ (panel Lens Alignment) |
| Focus wobble on / off | OL WOBB (panel Alignment); OL WOBB (menu Alignment) | Aperture Align (Wobb) (panel Alignment) | Focus Wobble (panel Apertures); Focus Wobble (menu Beam) | Wobbler (panel Alignments) | Modulator (panel Lens Alignment) |
| Wobble fast | FAST (panel Alignment) | Fast (panel Alignment) | Fast (panel Apertures) | Fast (panel Alignments) | Fast (panel Lens Alignment) |
| Wobbler off | OFF (panel Alignment); WOBB OFF (menu Alignment) | Off (panel Alignment); Wobbler Off (menu Alignment) | Off (panel Apertures) | Off (panel Alignments) | None (panel Lens Alignment) |
| Wobbler: focus | FOCUS (panel Alignment) | Focus (panel Alignment) | Focus (panel Apertures) | WD (panel Alignments) | Focus (panel Lens Alignment) |
| Wobbler: stigmator X | STIG X (panel Alignment) | Stig X (panel Alignment) | Stig X (panel Apertures) | Stig X (panel Alignments) | Stig X (panel Lens Alignment) |
| Wobbler: stigmator Y | STIG Y (panel Alignment) | Stig Y (panel Alignment) | Stig Y (panel Apertures) | Stig Y (panel Alignments) | Stig Y (panel Lens Alignment) |
| Focus (WD) coarse down | << (panel FOCUS / STIG) | Coarse ▼ (panel Focus / Stigma) | << (panel Focus / Stigmation) | WD −− (panel WD & Focus) | << (panel Focus / Stigmator) |
| Focus (WD) down | ◀ (panel FOCUS / STIG) | ▼ (panel Focus / Stigma) | < (panel Focus / Stigmation); WD− (status bar) | WD − (panel WD & Focus) | < (panel Focus / Stigmator) |
| Focus (WD) up | ▶ (panel FOCUS / STIG) | ▲ (panel Focus / Stigma) | > (panel Focus / Stigmation); WD+ (status bar) | WD + (panel WD & Focus) | > (panel Focus / Stigmator) |
| Focus (WD) coarse up | >> (panel FOCUS / STIG) | Coarse ▲ (panel Focus / Stigma) | >> (panel Focus / Stigmation) | WD ++ (panel WD & Focus) | >> (panel Focus / Stigmator) |
| Working distance set (mm) | SET (panel FOCUS / STIG) | Set (panel Focus / Stigma) | Set (panel Focus / Stigmation) | OK (panel WD & Focus) | Set (panel Focus / Stigmator) |
| Fine steps | FINE (panel FOCUS / STIG) | Fine (panel Focus / Stigma) | Fine (panel Focus / Stigmation) | Fine (panel WD & Focus); Fine (menu Options) | Fine (panel Focus / Stigmator) |
| Coarse steps | COARSE (panel FOCUS / STIG) | Coarse (panel Focus / Stigma) | Coarse (panel Focus / Stigmation) | Coarse (panel WD & Focus); Coarse (menu Options) | Coarse (panel Focus / Stigmator) |
| Stigmator X − | ◀ (panel FOCUS / STIG) | ◀ (panel Focus / Stigma) | ◀ (panel Focus / Stigmation) | ◀ (panel WD & Focus) | ◀ (panel Focus / Stigmator) |
| Stigmator X + | ▶ (panel FOCUS / STIG) | ▶ (panel Focus / Stigma) | ▶ (panel Focus / Stigmation) | ▶ (panel WD & Focus) | ▶ (panel Focus / Stigmator) |
| Stigmator Y + | ▲ (panel FOCUS / STIG) | ▲ (panel Focus / Stigma) | ▲ (panel Focus / Stigmation) | ▲ (panel WD & Focus) | ▲ (panel Focus / Stigmator) |
| Stigmator Y − | ▼ (panel FOCUS / STIG) | ▼ (panel Focus / Stigma) | ▼ (panel Focus / Stigmation) | ▼ (panel WD & Focus) | ▼ (panel Focus / Stigmator) |
| Magnification ÷2 | ½ (panel MAG) | ▼ (panel Magnification) | Mag /2 (panel Scanning: Mag); Mag− (toolbar); Mag /2 (menu Scanning) | −− (panel View Field); Mag− (toolbar) | < (panel Magnification) |
| Magnification ÷1.25 | ◀ (panel MAG) | ▼ fine (panel Magnification) | /1.25 (panel Scanning: Mag) | − (panel View Field) | − (panel Magnification) |
| Magnification ×1.25 | ▶ (panel MAG) | ▲ fine (panel Magnification) | x1.25 (panel Scanning: Mag) | + (panel View Field) | + (panel Magnification) |
| Magnification ×2 | ×2 (panel MAG) | ▲ (panel Magnification) | Mag x2 (panel Scanning: Mag); Mag+ (toolbar); Mag x2 (menu Scanning) | ++ (panel View Field); Mag+ (toolbar) | > (panel Magnification) |
| Magnification set | SET (panel MAG) | Set (panel Magnification) | Set (panel Scanning: Mag) | OK (panel View Field) | Set (panel Magnification) |
| Scan rotation on / off | ON/OFF (panel MAG) | Raster Rotation (panel Magnification) | Scan Rot (panel Scanning: Mag); Scan Rotation (menu Scanning) | Rotation (panel View Field) | Rotation (panel Magnification); Scan Rotation (menu Scan) |
| Scan rotation − | ◀ (panel MAG) | ▼ (panel Magnification) | − Rot (panel Scanning: Mag) | ↺ (panel View Field) | < (panel Magnification) |
| Scan rotation + | ▶ (panel MAG) | ▲ (panel Magnification) | + Rot (panel Scanning: Mag) | ↻ (panel View Field) | > (panel Magnification) |
| Scan rotation set (°) | SET (panel MAG) | Set (panel Magnification) | Set (panel Scanning: Mag) | OK (panel View Field) | Set (panel Magnification) |
| Scan faster | ◀ (panel SCAN); Faster (menu Scan) | ▼ (panel Scan); Fast (status bar); Fast (menu Operation) | Faster (panel Scanning); Fast (toolbar); Faster (menu Scanning) | − (panel Scanning); Speed− (toolbar) | < (panel Scan); Faster (toolbar); Faster (menu Scan) |
| Scan slower | ▶ (panel SCAN); Slower (menu Scan) | ▲ (panel Scan); Slow (status bar); Slow (menu Operation) | Slower (panel Scanning); Slow (toolbar); Slower (menu Scanning) | + (panel Scanning); Speed+ (toolbar) | > (panel Scan); Slower (toolbar); Slower (menu Scan) |
| Store resolution: previous | ◀ (panel SCAN) | ▼ (panel Scan) | < Store (panel Scanning) | − (panel Scanning) | < (panel Scan) |
| Store resolution: next | ▶ (panel SCAN) | ▲ (panel Scan) | Store > (panel Scanning) | + (panel Scanning) | > (panel Scan) |
| Freeze at end of frame | FREEZE (END) (panel SCAN) | Freeze (frame end) (panel Scan) | Freeze (End Frame) (panel Scanning); Freeze (End Frame) (menu Scanning) | Freeze on end (panel Scanning) | Pause End of Frame (panel Scan); Pause End of Frame (menu Scan) |
| Freeze now | FREEZE (panel SCAN); FREEZE (menu Scan) | Freeze (panel Scan); Freeze (status bar); Freeze (menu Operation) | Freeze (panel Scanning); Frz (toolbar); Freeze (menu Scanning) | Freeze (panel Scanning); Freeze (toolbar) | Pause (panel Scan); Pause (toolbar); Pause (menu Scan) |
| Unfreeze | SCAN (panel SCAN); SCAN (menu Scan) | Run (panel Scan); Run (status bar); Run (menu Operation) | Unfreeze (panel Scanning); Run (toolbar); Unfreeze (menu Scanning) | Live (panel Scanning) | Resume (panel Scan); Resume (toolbar); Resume (menu Scan) |
| Acquire image | PHOTO (panel SCAN); Save Image (PHOTO) (menu File); PHOTO (menu Scan) | Capture (panel Scan); Capture (status bar); Capture (menu File) | Grab (panel Scanning); Grab (toolbar); Save Image (menu File); Grab (menu Image) | Acquire (panel Scanning); Acquire (toolbar); Acquire (menu File) | Photo (panel Scan); Photo (toolbar); Photo (menu File); Photo (menu Scan) |
| Beam shift X − | ◀ (panel SCAN) | ◀ (panel Scan) | ◀ (panel Scanning) | ◀ (panel Scanning) | ◀ (panel Scan) |
| Beam shift X + | ▶ (panel SCAN) | ▶ (panel Scan) | ▶ (panel Scanning) | ▶ (panel Scanning) | ▶ (panel Scan) |
| Beam shift Y + | ▲ (panel SCAN) | ▲ (panel Scan) | ▲ (panel Scanning) | ▲ (panel Scanning) | ▲ (panel Scan) |
| Beam shift Y − | ▼ (panel SCAN) | ▼ (panel Scan) | ▼ (panel Scanning) | ▼ (panel Scanning) | ▼ (panel Scan) |
| Detector InLens | UED (panel Signal) | SE(U) (panel Signal / Brightness) | InLens (panel Detectors); Signal A = InLens (menu Detection) | In-Beam SE (panel SEM Detectors & Mixer) | TLD (panel Detectors); TLD (menu Detectors) |
| Detector SE2 | LED (panel Signal) | SE(L) (panel Signal / Brightness) | SE2 (panel Detectors); Signal A = SE2 (menu Detection) | SE (panel SEM Detectors & Mixer) | ETD (panel Detectors); ETD (menu Detectors) |
| Detector ESB | UED-BSE (panel Signal) | BSE (panel Signal / Brightness) | ESB (panel Detectors); Signal A = ESB (menu Detection) | In-Beam BSE (panel SEM Detectors & Mixer) | CBS (panel Detectors); CBS (menu Detectors) |
| Brightness down | ◀ (panel Signal) | ▼ (panel Signal / Brightness) | − Bright. (panel Detectors) | − (panel SEM Detectors & Mixer) | < (panel Detectors) |
| Brightness up | ▶ (panel Signal) | ▲ (panel Signal / Brightness) | + Bright. (panel Detectors) | + (panel SEM Detectors & Mixer) | > (panel Detectors) |
| Contrast down | ◀ (panel Signal) | ▼ (panel Signal / Brightness) | − Contr. (panel Detectors) | − (panel SEM Detectors & Mixer) | < (panel Detectors) |
| Contrast up | ▶ (panel Signal) | ▲ (panel Signal / Brightness) | + Contr. (panel Detectors) | + (panel SEM Detectors & Mixer) | > (panel Detectors) |
| Auto brightness / contrast | ACB (panel Signal); ACB (menu Scan) | ABCC (panel Signal / Brightness); ABCC (status bar); ABCC (menu Operation) | ABC (panel Detectors); ABC (toolbar); Auto Brightness / Contrast (menu Detection); ABC (menu Image) | Auto Signal (panel SEM Detectors & Mixer); Auto C/B (toolbar); Auto Signal (menu SEM) | Auto Contrast Brightness (panel Detectors); ACB (toolbar); Auto Contrast Brightness (menu Detectors) |
| Stage X − | ◀ (panel Stage Navigator) | ◀ (panel Stage) | ◀ (panel Stage) | ◀ (panel Stage Control) | ◀ (panel Stage) |
| Stage X + | ▶ (panel Stage Navigator) | ▶ (panel Stage) | ▶ (panel Stage) | ▶ (panel Stage Control) | ▶ (panel Stage) |
| Stage Y + | ▲ (panel Stage Navigator) | ▲ (panel Stage) | ▲ (panel Stage) | ▲ (panel Stage Control) | ▲ (panel Stage) |
| Stage Y − | ▼ (panel Stage Navigator) | ▼ (panel Stage) | ▼ (panel Stage) | ▼ (panel Stage Control) | ▼ (panel Stage) |
| Stage go to X Y Z T R | GO (panel Stage Navigator) | Go (panel Stage) | Go (panel Stage) | Move (panel Stage Control) | Go To (panel Stage) |
| Stage stop | STOP (panel Stage Navigator); STOP (menu Stage) | Stop (panel Stage); Stop (menu Stage) | Stop (panel Stage); Stop Stage (menu Stage) | Stop (panel Stage Control); Stop (menu Stage) | Stop (panel Stage); Stop (menu Stage) |
| Stage Z −1 mm | Z−1 (panel Stage Navigator) | ▼1 (panel Stage) | −1 (panel Stage) | Z −1 (panel Stage Control) | Z −1 (panel Stage) |
| Stage Z −0.1 mm | Z−0.1 (panel Stage Navigator) | ▼0.1 (panel Stage) | −0.1 (panel Stage) | Z −0.1 (panel Stage Control) | Z −0.1 (panel Stage) |
| Stage Z +0.1 mm | Z+0.1 (panel Stage Navigator) | ▲0.1 (panel Stage) | +0.1 (panel Stage) | Z +0.1 (panel Stage Control) | Z +0.1 (panel Stage) |
| Stage Z +1 mm | Z+1 (panel Stage Navigator) | ▲1 (panel Stage) | +1 (panel Stage) | Z +1 (panel Stage Control) | Z +1 (panel Stage) |
| Stage to stub 1 | Holder 1 (panel Stage Navigator) | Stub 1 (panel Stage) | Stub 1 (panel Stage) | Pos. 1 (panel Stage Control) | Stub 1 (panel Stage) |
| Stage to stub 2 | Holder 2 (panel Stage Navigator) | Stub 2 (panel Stage) | Stub 2 (panel Stage) | Pos. 2 (panel Stage Control) | Stub 2 (panel Stage) |
| Stage to stub 3 | Holder 3 (panel Stage Navigator) | Stub 3 (panel Stage) | Stub 3 (panel Stage) | Pos. 3 (panel Stage Control) | Stub 3 (panel Stage) |
| Click-to-move limit | SET (panel Stage Navigator) | Set (panel Stage) | Set (panel Stage) | OK (panel Stage Control) | Set (panel Stage) |
| Click to move: flip X | FLIP X (panel Stage Navigator) | Flip X (panel Stage) | Flip X (panel Stage) | Flip X (panel Stage Control) | Flip X (panel Stage) |
| Click to move: flip Y | FLIP Y (panel Stage Navigator) | Flip Y (panel Stage) | Flip Y (panel Stage) | Flip Y (panel Stage Control) | Flip Y (panel Stage) |
| Click to move: calibrate | CALIB. (panel Stage Navigator) | Calibrate (panel Stage) | Calibrate (panel Stage) | Calibrate (panel Stage Control) | Calibrate (panel Stage) |
| Auto focus + stigmation | AFC + ASC (panel Auto); ASC (menu Scan) | Auto Stigma / Focus (panel Auto); Auto Stigma / Focus (menu Operation) | Auto Focus / Stig (panel Auto Functions); Auto Focus / Stig (menu Tools) | Auto Stigmator (panel Auto Functions); Auto Stigmator (menu SEM) | Auto Stigmator (panel Auto Functions); AS (toolbar); Auto Stigmator (menu Beam) |
| Auto focus | AFC (panel Auto); AFC (menu Scan) | Auto Focus (panel Auto); AF (status bar); Auto Focus (menu Operation) | Auto Focus (panel Auto Functions); AF (toolbar); Auto Focus (menu Tools) | Auto WD (panel Auto Functions); Auto WD (toolbar); Auto WD (menu SEM) | Auto Focus (panel Auto Functions); AF (toolbar); Auto Focus (menu Beam) |
| Auto focus: coarse search | AFC (wide) (panel Auto) | Focus search (panel Auto) | Coarse Search (panel Auto Functions) | WD Search (panel Auto Functions) | Coarse Focus (panel Auto Functions) |
| Auto focus: calibrate | AFC CAL (panel Auto) | Calibrate (panel Auto) | Calibrate (panel Auto Functions) | Calibrate (panel Auto Functions) | Calibrate (panel Auto Functions) |
| Auto aperture alignment | AUTO OL APT (panel Auto) | Auto Aperture Align (panel Auto); Auto Aperture Align (menu Alignment) | Auto Aperture Align (panel Auto Functions); Auto Aperture Align (menu Tools) | Auto Centering (panel Auto Functions); Auto Centering (menu SEM) | Auto Lens Alignment (panel Auto Functions); Auto Lens Alignment (menu Beam) |
| Auto function abort | STOP (panel Auto) | Stop (panel Auto) | Abort (panel Auto Functions) | Stop (panel Auto Functions) | Stop (panel Auto Functions) |
| Stage tilt 0° | T0 (panel Stage Navigator); Tilt 0 (menu Stage) | 0° (panel Stage); Tilt 0° (menu Stage) | 0° (panel Stage); Tilt 0° (menu Stage) | 0° (panel Stage Control); Tilt 0° (menu Stage) | 0° (panel Stage); Zero Tilt (menu Stage) |
| Stage tilt 30° | T30 (panel Stage Navigator) | 30° (panel Stage) | 30° (panel Stage) | 30° (panel Stage Control) | 30° (panel Stage) |
| Stage tilt 45° | T45 (panel Stage Navigator) | 45° (panel Stage) | 45° (panel Stage) | 45° (panel Stage Control) | 45° (panel Stage) |
| Stage tilt 52° | T52 (panel Stage Navigator) | 52° (panel Stage) | 52° (panel Stage) | 52° (panel Stage Control) | 52° (panel Stage) |
| Stage tilt 70° | T70 (panel Stage Navigator) | 70° (panel Stage) | 70° (panel Stage) | 70° (panel Stage Control) | 70° (panel Stage) |
| Scripting | Scripting… (menu Tools) | Scripting… (menu Tools) | Scripting… (menu Tools) | Scripting… (menu Tools) | Scripting… (menu Tools) |
| Column data (optics model) | Column data (optics model)… (menu Tools) | Column data (optics model)… (menu Tools) | Column data (optics model)… (menu Tools) | Column data (optics model)… (menu Tools) | Column data (optics model)… (menu Tools) |
| Ray diagram | Ray diagram… (menu Tools) | Ray diagram… (menu Tools) | Ray diagram… (menu Tools) | Ray diagram… (menu Tools) | Ray diagram… (menu Tools) |
| Specimen exchange (stubs, specimen variant) | Specimen Exchange… (menu File); Specimen exchange (stubs, specimen variant)… (menu Tools) | Specimen… (menu File); Specimen exchange (stubs, specimen variant)… (menu Tools) | Specimen… (menu File); Specimen exchange (stubs, specimen variant)… (menu Tools) | Specimen… (menu File); Specimen exchange (stubs, specimen variant)… (menu Tools) | Sample… (menu File); Specimen exchange (stubs, specimen variant)… (menu Tools) |
| Imaging procedure (guided), live ray view, API calls | Imaging procedure (guided), live ray view, API calls… (menu Tools) | Imaging procedure (guided), live ray view, API calls… (menu Tools) | Imaging procedure (guided), live ray view, API calls… (menu Tools) | Imaging procedure (guided), live ray view, API calls… (menu Tools) | Imaging procedure (guided), live ray view, API calls… (menu Tools) |
| Ground truth | Ground truth… (menu Tools) | Ground truth… (menu Tools) | Ground truth… (menu Tools) | Ground truth… (menu Tools) | Ground truth… (menu Tools) |
| Twin settings (misalignment, drift, guide cues, ray view, workbench) | Twin settings (misalignment, drift, guide cues, ray view, workbench)… (menu Tools) | Twin settings (misalignment, drift, guide cues, ray view, workbench)… (menu Tools) | Twin settings (misalignment, drift, guide cues, ray view, workbench)… (menu Tools) | Twin settings (misalignment, drift, guide cues, ray view, workbench)… (menu Tools) | Twin settings (misalignment, drift, guide cues, ray view, workbench)… (menu Tools) |
| Show panel: Aperture and stigmator alignment | Alignment (menu View); OL APT Align… (menu Alignment); STIG CENTER… (menu Alignment) | Aperture Align… (menu Alignment); Stigma Align X/Y… (menu Alignment); Alignment (menu View) | Apertures (menu View); Apertures… (menu Beam); Goto Panel: Apertures (menu Tools) | Alignments (menu View); Alignments… (menu SEM) | Lens Alignment (menu View); Lens Alignment… (menu Beam) |
| Show panel: Auto functions | Auto (menu View) | Auto (menu View) | Auto Functions (menu View); Goto Panel: Auto Functions (menu Tools) | Auto Functions (menu View) | Auto Functions (menu View) |
| Show panel: Aperture / probe current | Probe Current (menu View) | Probe Current / Aperture (menu View) | Beam (menu View); Goto Panel: Beam (menu Tools) | Beam Intensity (menu View) | Beam Current (menu View) |
| Show panel: Detectors | Signal (menu View) | Signal / Brightness (menu View) | Detectors (menu View); Goto Panel: Detectors (menu Tools) | SEM Detectors & Mixer (menu View); Detectors & Mixer… (menu SEM) | Detectors (menu View) |
| Show panel: Focus / stigmator | FOCUS / STIG (menu View); FOCUS / STIG… (menu Alignment) | Focus / Stigma (menu View) | Focus / Stigmation (menu View); Focus / Stigmation… (menu Beam); Goto Panel: Focus / Stigmation (menu Tools) | WD & Focus (menu View) | Focus / Stigmator (menu View) |
| Show panel: Gun / EHT | HT / Gun (menu View) | HV / Emission (menu View) | Gun (menu View); Goto Panel: Gun (menu Tools) | Electron Beam (menu View) | Column (menu View) |
| Show panel: Status | Observation (menu View) | Data display (menu View) | SEM Status (menu View); Goto Panel: SEM Status (menu Tools) | Info Panel (menu View) | Status (menu View) |
| Show panel: Magnification / scan rotation | MAG (menu View) | Magnification (menu View) | Scanning: Mag (menu View); Goto Panel: Scanning: Mag (menu Tools) | View Field (menu View) | Magnification (menu View) |
| Show panel: Scanning / beam shift | SCAN (menu View) | Scan (menu View) | Scanning (menu View); Goto Panel: Scanning (menu Tools) | Scanning (menu View); Scanning… (menu Options) | Scan (menu View) |
| Show panel: Stage | Stage Navigator (menu View); Stage Navigator… (menu Stage) | Stage… (menu Stage); Stage (menu View) | Stage (menu View); Stage Navigation… (menu Stage); Goto Panel: Stage (menu Tools) | Stage Control (menu View); Stage Control… (menu Stage) | Stage (menu View); Stage… (menu Stage) |
| Show panel: Vacuum | Specimen Chamber (menu View) | Vacuum (menu View) | Vacuum (menu View); Goto Panel: Vacuum (menu Tools) | Vacuum (menu View) | Vacuum (menu View) |
