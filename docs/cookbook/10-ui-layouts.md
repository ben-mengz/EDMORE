# 10. Vendor-like UI layouts of the twins

[Cookbook](README.md) · Previous: [9. Free lens control of the TEM twin](9-free-lens-control.md) · Next: [11. User manual of the digital twins](11-twin-manual.md)

Both twin pages can look like the operator software of different microscope makers: the same microscope and the same
controls, arranged the way a JEOL, Hitachi, Zeiss, Thermo Fisher or Tescan user would expect. No product or model
name appears in these layouts (the heading reads "TEM twin" or "SEM twin"). They are for working with, and for
testing agents on, unfamiliar instrument GUIs: an agent that operates the microscope through its screen should cope
with any of them.

The layouts only change the page. Their panels press the page's own controls, so AutoScript, the SEM EM API, the MCP
tools and the Workbench see the same microscope whatever the page looks like.

| Twin | Layouts |
|---|---|
| TEM | TEM Twin (the page's own), JEOL-like, Hitachi-like, Zeiss-like, Thermo-like, Nion Swift-like, Random |
| SEM | SEM Twin (the page's own), JEOL-like, Hitachi-like, Zeiss-like, Tescan-like, Thermo-like, Random |

## Choose the layout in the app

The layout of a twin window is chosen before it opens, on the control panel's **Overview**: each twin's card has
**UI layout** and **Floating panels** (level 2, below). A change is saved at once and kept for the next start. The
twin windows themselves have no layout menu, so the TEM and SEM windows behave the same way.

If the twin window is open when you change it, it loads its page again in the new layout:

Both twins compute their microscope in their Python process and the page is a view of it, so nothing is lost: the
microscope keeps its state (high tension, holder, alignment) and only its look changes.

Only the layout changed: the twin's ports, AutoScript, the MCP servers and the assistant keep running.

In a vendor-like layout the twin page's own tabs are hidden and the panels carry the microscope's controls, laid out
and named the way each maker does it:

| Panel | What it has |
|---|---|
| Status, High tension / Gun | high tension, vacuum, FEG register (alignment file, condition memory, gun settings) |
| Beam | specimen holder in / out, specimen exchange, beam on, column valves |
| Mode | imaging / diffraction, TEM / STEM, lens normalization, beam stop |
| Magnification | magnification, the ranges LM, Mi, SA, Mh, camera length (in diffraction) |
| Focus | defocus, standard (eucentric) focus, Fine / Coarse steps |
| Illumination | spot size, intensity (brightness) |
| Alignment | a selector for what the X / Y knobs move: beam shift, gun tilt and shift, condenser centre, beam tilt pivot points, rotation centre, coma-free alignment, diffraction alignment, the condenser, objective and diffraction stigmators; the wobbler |
| Apertures | C2, objective, SA: size, in / out, centring with the X / Y knobs |
| Stage | X / Y, Z, tilt α and β |
| Camera | live, acquire, exposure time, binning, image correction, screen up / down, live FFT |
| STEM scan | STEM magnification, camera length, scan rotation, search / preview / stop (park the beam), acquire, the size and dwell time of each scan preset, main view (scan image or screen), blank, C2 probe focus, STEM auto align |
| STEM detectors | each detector (HAADF, BF, DF2, DF4, Panther BF-S / DF-S) in / out and shown, DPC / iDPC / dDPC, gain and offset, auto contrast / brightness, display auto contrast, DPC segments and rotation, a copy of the screen / Ronchigram with the detector layout |
| EDS | detector in / out, live time, dispersion, acquire, save (.msa), log scale, the spectrum |

The three STEM panels are there whenever the microscope offers STEM (both the Titan 300 and the Talos F200X do); a
profile without STEM or EDS hides them, and its TEM / STEM keys, as the page hides its STEM tab.

On the SEM every control of the twin page's tabs is on a panel too (the external scan is not part of the page):

| Panel | What it has |
|---|---|
| Status, Vacuum | EHT, probe current, magnification, WD, detector, vacuum; pump / vent, high vacuum / variable pressure |
| Gun / EHT | EHT on / off, gun (column chamber) valve, EHT target: up / down through the presets, or a value |
| Aperture / probe current | aperture size, probe current (up / down or a value), high current, beam blanking, probe size |
| Aperture and stigmator alignment | aperture alignment X / Y and stigmator centring X / Y (X / Y knobs), focus wobble and Fast, the wobbler (off, focus, stigmator X, stigmator Y) |
| Focus / stigmator | working distance (fine and coarse steps, or a value), Fine / Coarse, stigmator X / Y |
| Magnification / scan rotation | magnification ÷2, ÷1.25, ×1.25, ×2 or a value, field width, scan rotation on / off, its angle |
| Scanning / beam shift | scan speed, store resolution, freeze at end of frame, freeze, unfreeze, acquire, beam (image) shift X / Y |
| Detectors | InLens, SE2, ESB, brightness, contrast, auto brightness / contrast |
| Stage | X / Y knobs, go to X Y Z T R, stop, Z steps, tilt 0 / 30 / 45 / 52 / 70°, the three stubs, click to move (limit, flip X / Y, calibrate) |
| Auto functions | auto focus, auto focus + stigmation, coarse search, calibrate, auto aperture alignment, abort, status and result |

Each maker's layout also has its own menus, after its operator software: JEOL-like **File**, **Maintenance**
(Alignment Panel for Maintenance) and **STEM**, Hitachi-like **Maintenance** and **Function**, Zeiss-like **Control**,
**Alignment** and **Settings**, none for Thermo-like, which works with worksets and its pop-up panel, and Nion
Swift-like **File**, **Processing**, **Instrument** (alignments, stigmators, wobbler) and **Window**, which lists the
panels as Swift's Window menu does. On the SEM,
JEOL-like (after SEM Center) has **Column**, **Alignment**, **Scan** and **Stage**, Hitachi-like (after PC-SEM)
**Operation**, **Alignment**, **Stage** and **Vacuum**, Zeiss-like (after SmartSEM) **Beam**, **Detection**,
**Scanning**, **Image**, **Stage**, **Vacuum** and **Tools** (auto functions, Goto Panel), Tescan-like (after Essence)
**SEM**, **Stage** and **Options**, and Thermo-like (after the xT microscope control) **Detectors**, **Scan**, **Beam**,
**Stage** and **Vacuum**, with its pages Beam Control, Navigation, Alignments and Detectors over the modules. Every
layout keeps one common **View** menu listing its panels under that maker's names. Where every control is, what it is
called, and the sources: [the control table](10-ui-layouts-controls.md) (TEM and SEM).

An X / Y control has four arrows and a knob in the middle that is dragged, like the multifunction knobs of a real
column; Fine / Coarse sets the step. The Thermo-like layout shows its panels in worksets (Setup, Search, Tune, Alignment,
Camera, STEM), as the operator software does. The Nion Swift-like layout (TEM only) follows the look of Nion Swift, the
open-source acquisition and analysis program: the **Data Panel** with the acquired images at the left, the live view as
a black display panel with a header strip in the middle, and the control panels docked at the right as Swift's
inspector sections (click a section title to fold it). Camera Control and Scan Control are named as in Swift's
instrumentation (View / Acquire; scan profiles Focus and Fast, Record), and the lenses use Nion's aberration names
(C10 defocus, C12 objective stigmator, C21 coma). Only the look is followed: Swift is GPL-3.0, and no Swift code or
artwork is in the twin.

**Tools** has only what the twin has and a microscope does not, each in a window that holds the page's own controls:
**Specimen exchange** (choose and build the specimen; also under **File** and next to the holder button), **Twin
settings** (new misalignment and the column stability, simulated drift, guide cues, ray view, segmentation, Python
workbench), **Alignment procedure (guided)**, **Ray diagram**, **Ground truth** and **Scripting**. Closing such a
window puts its controls back in the page. On the SEM, Tools has **Specimen exchange** (stubs, specimen variant), **Twin settings** (misalignment, drift, guide
cues, ray view, workbench), **Imaging procedure (guided), live ray view, API calls**, **Ray diagram**, **Column data
(optics model)**, **Ground truth** and **Scripting**. **Window → Expert tabs (twin page)** still shows the page's own tabs,
**Help → About this layout** names the layout.

## Live view and image list

In every layout (the twins' own ones too) the acquired images sit beside the live view as a vertical list, as tall
as the live view, so they are always in sight:

- the grip under the live view (a short bar at its bottom edge) makes it taller or shorter, and the image scales with
  it; the bar between the live view and the list sets the width of the list; double-click either for the default,
  or use the arrow keys when it has focus (Shift: larger steps);
- **⇄** in the list's header swaps the live view and the list left and right, **×** hides the list;
- the list has the maker's name for it and opens where the maker has it, from the menu named below (the twins' own
  layouts: a button in the page header, next to the layout pull-down);
- with floating panels (`&float=1`) the list is a floating window like the others (title bar in the maker's look,
  move it by the title, resize it at its corner), opened at the edge of the live view away from the panels.

| Layout | Name of the list | Shown / hidden from | Where it opens |
|---|---|---|---|
| TEM Twin, SEM Twin | Acquired images | header button | right of the live view |
| JEOL-like | Image gallery (SEM Center; TEM Center: thumbnail view) | Window | right |
| Hitachi-like | Captured images (PC-SEM: Captured Images window, bottom left) | Window | left, next to the controls; floating: at the bottom |
| Zeiss-like | Thumbnails (SmartSEM Thumbnails panel, in the docking panel) | View | next to the controls |
| Thermo-like | Saved images (xT has no list in its main window, only File → Open) | File (SEM), Window (TEM) | right |
| Tescan-like | Image Manager (Essence: File → Image Manager) | File | right |
| Nion Swift-like | Data Panel (Swift's Data Panel, left of the workspace) | Window | left |
| Random | the name of the menu bar's maker | that maker's menu | that maker's place |

The page remembers the live view's height, the list's width, side and shown / hidden (in this browser, apart for
the TEM and the SEM page). The makers' names and places are from their user manuals; where a manual does not say
where the list sits, the twin puts it on the right.

## The layouts

Screenshots at 1440 × 900, taken from source (TEM at b48e8ae, with the built-in FEG registers and the new floating panels; TEM twin on its Python engine, Titan 300 profile; the TEM after
[recipe 1](1-digital-twins.md)'s `tem_first_image.py`, so its beam is on and the specimen is in; TEM Twin on its Imaging tab). The SEM
screenshots were taken from source on 2026-12-06 with the new SEM layouts, the twin as it starts (calibrated, 5 kV). All screenshots were taken again on 2026-12-06 with the
image list beside the live view (nothing acquired yet).

### TEM

| | |
|---|---|
| ![TEM Twin: the page's own layout](images/layout-tem-twin.png) TEM Twin | ![JEOL-like](images/layout-tem-jeol.png) JEOL-like |
| ![Hitachi-like](images/layout-tem-hitachi.png) Hitachi-like | ![Zeiss-like](images/layout-tem-zeiss.png) Zeiss-like |
| ![Thermo-like](images/layout-tem-tfs.png) Thermo-like | ![Random, seed 7](images/layout-tem-random.png) Random (seed 7) |
| ![Nion Swift-like](images/layout-tem-nion.png) Nion Swift-like (2026-12-08, beam on, one image acquired) | |

### SEM

| | |
|---|---|
| ![SEM Twin: the page's own layout](images/layout-sem-twin.png) SEM Twin | ![Zeiss-like](images/layout-sem-zeiss.png) Zeiss-like |
| ![JEOL-like](images/layout-sem-jeol.png) JEOL-like | ![Hitachi-like](images/layout-sem-hitachi.png) Hitachi-like |
| ![Tescan-like](images/layout-sem-tescan.png) Tescan-like | ![Thermo-like](images/layout-sem-tfs.png) Thermo-like |
| ![Random, seed 7](images/layout-sem-random.png) Random (seed 7) | |

**Random** mixes the panels of the vendor-like looks: a look per control group, their order, the side and the bars.
Its menus are drawn too: which menus there are and what each opens come from one maker, each item's name from a
maker drawn for that item, the panel it opens is in the look drawn for that panel, and a floating panel opens at a
random place. Every docked panel has a flap-out arrow (►) that floats it out, to a random place (the panel
leaves the column while it floats and comes back when its window is closed). The makers may
coincide; a seed fixes everything.
Each page load draws a new mix unless a seed fixes it (below).

## More options: in a browser

In the app, the Overview cards offer the layout and floating panels. In a browser the page takes more options in its
address, and has the **UI layout: ...** pull-down at the top right:

| Option | What it does |
|---|---|
| `?skin=<layout>` | `twin`, `random`, or a look: `jeol`, `hitachi`, `zeiss`, `tfs`, `nion` (TEM); `jeol`, `hitachi`, `zeiss`, `tescan`, `tfs` (SEM) |
| `&seed=N` | fixes the Random mix and the floating panels, so a test sees the same page each time |
| `&float=1` | level 2: every control group is a floating window and there is no docked column. The windows open where the layout docks its panels: stacked from the layout's side in its order, and a panel that does not fit below the last one starts the next column inward (Random: its own drawn side and order). Move them by the title bar, close them with × (reopen from **View** or the maker's menus), and **Window → Arrange floating panels** puts them back in that arrangement. The menu bar stays above the floating windows. Without it, every group is docked in the column |
| `&minsize=WxH` | the page keeps at least this size, so a smaller window has to be scrolled (for example `minsize=1900x1250`) |
| `&title=...` | the window title |
| `&layoutmenu=0` | no layout pull-down (the app's windows use this) |

The addresses, with the default ports (change them if you changed the ports under **Twins & ports**):

| Twin | Address | Note |
|---|---|---|
| SEM | `http://127.0.0.1:8310/?skin=zeiss&float=1&seed=3` | the same SEM as in the app: the page is a view of the twin's Python process |
| TEM | `http://127.0.0.1:8770/?skin=zeiss&float=1&seed=3` | the same TEM as in the app: the page is a view of the twin's Python engine |

Level 2 with seed 3, Zeiss-like:

| | |
|---|---|
| ![TEM, Zeiss-like with floating panels](images/layout-tem-float.png) TEM | ![SEM, Zeiss-like with floating panels](images/layout-sem-float.png) SEM |

Random with floating panels, seed 7 (`?skin=random&float=1&seed=7`):

| | |
|---|---|
| ![TEM, Random with floating panels](images/layout-tem-random-float.png) TEM | ![SEM, Random with floating panels](images/layout-sem-random-float.png) SEM |

## Good to know

- In a browser the pull-down's choice is remembered per browser; an address with `?skin=` wins over it. In the app
  the layout is the one chosen on the Overview card.
