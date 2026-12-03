# Challenge 2.4: reverse engineering of the microscope column

Microscopy Hackathon 3 · Christoph Koch, Manish Kumar, Meng Zhao (HU Berlin)

You get a transmission electron microscope column whose **as-built** geometry is hidden. The design drawing is
public. You can change the excitation of every lens and deflector, put a calibration specimen in or take it out,
change the high tension slightly, and record images on the camera. Nothing else: no positions, no fields, no
ray diagram. From the images, work out where the lenses and deflectors really are and how strong they are, and
say which of these properties can be determined well, only coarsely, or not at all.

The column is the Titan 300 (3217) of the TEM twin (`vendor/talos-twin/nexus/titan_3217_tem.yaml`, 300 kV). The
images are computed with emtwin, the ray tracer behind the twin's full simulation: Runge-Kutta tracing through
Glaser lens fields and multipole deflectors. The live TEM twin itself cannot be used for this challenge: its
images come from a fast model of operator-level controls (spot size, intensity, magnification) and contain no
lens positions.

## Levels

Everything not hidden at a level is exactly the nominal design.

| Level | Hidden | Parameters |
|---|---|---|
| **L1** | projection system: diffraction, intermediate, projector 1 and 2 lenses; upper and lower image deflectors | 18 |
| **L2** | L1 + objective lens, C3, mini-condenser, upper and lower beam deflectors | 33 |
| **L3** | the whole column: L2 + C1, C2, C2-aperture height, gun deflector, and lens hysteresis | 52 |
| SEM | planned: the same task for the GeminiSEM 500 column, once its emtwin column file is added (`--column`) | |

Hidden per lens: position along the column (`z_mm`), half-width of the Glaser field (`half_width_mm`), gain of
the excitation (`gain`, 1 = nominal) and, at L3, hysteresis (`hysteresis`: the field is higher by this fraction
after an increase of the excitation, lower after a decrease). Per deflector: position (`z_mm`), gain
(`gain_mT_per_unit`) and coil rotation (`rotation_deg`). The deviations from the design are drawn per seed: 2 mm
for positions, 15 % for field widths, 5 % for lens gains, 10 % for deflector gains, 5° for rotations (1 sigma,
cut at 2.5 sigma). Seeds below 1000 are practice seeds whose truth you can look at; the final evaluation uses
secret seeds on the organisers' server.

## What you can do

| Call | Effect |
|---|---|
| `elements()` | controllable elements, their command range and whether they are hidden at this level |
| `nominal()` | the public design: positions, field widths, nominal gains |
| `hidden_parameters()` | the names of the parameters to estimate |
| `set_lens(name, excitation)` | excitation relative to the nominal design, 0-2 (1 = focused nominal column, about 1100× on the camera) |
| `set_deflector(name, x, y)` | deflector current in units of nominally 0.1 mT, ±10 |
| `set_specimen(inserted)` | calibration specimen in or out: a cross grating (463 nm period, bars 35 % wide) on a gold [001] film that scatters 25 % of the electrons into the four {200} reflections |
| `set_ht_offset(volts)` | high-tension offset, ±20 V (for chromatic effects) |
| `reset()` | all commands back to nominal; the hidden column and any hysteresis history stay |
| `acquire(exposure_s, binning)` | a camera image (BM-Ceta, 4096 × 4096 px of 14 µm, binning 1-16) with shot noise; also returns the beam current |
| `state()` | the present commands and the number of acquisitions |

The calibration specimen sits at the nominal specimen height, the objective and selected-area apertures are
retracted, and the C2 aperture (70 µm) is always in. The beam current through it follows the source solid angle it
accepts, so it changes with C1 and C2.

A new set of commands takes about 1 s (the oracle traces a few hundred rays through the hidden column and fits
third-order transfer maps); an image with the same commands takes about 1 s more.

## Getting started

```sh
# emtwin: installed, or EMTWIN_PATH=/path/to/folder/with/emtwin, or the vendor/tem-alignment-twin submodule
pip install numpy scipy numba pyyaml h5py

cd challenges/column-reverse-engineering
python -m column_oracle.server --level L1 --seed 3          # http://127.0.0.1:8790
python examples/quickstart.py                                # measure magnification and a deflector response
```

From Python, through the server (what the evaluation uses):

```python
from column_oracle.client import ColumnClient
col = ColumnClient()                                  # host, port of the server
col.set_lens("c3_lens", 0.5)                          # wider beam
shot = col.acquire(exposure_s=0.01, binning=2)        # shot["image"]: uint32 counts, shot["pixel_size_m"]
```

or without a server, `from column_oracle import ColumnOracle; col = ColumnOracle("L1", seed=3)` (same methods).
The [starter notebook](notebooks/starter.ipynb) shows images, a magnification measurement, the identifiability
analysis and the scoring.

**Rules.** Your code talks to the oracle only through these calls (the client, or the MCP/agent tools built on
them). Reading the oracle's internal state, its random generator or emtwin's objects is not allowed. Building
your own model of the column, from the public design and with emtwin or anything else, is allowed and
encouraged. Each acquisition counts; the final runs have a budget (planned: 3000 acquisitions per level).

## What to hand in

A JSON file per level and seed with an estimate and a 1-sigma uncertainty for every hidden parameter, your
verdict for each (well / coarse / not identifiable) and the number of acquisitions used:

```json
{"team": "name", "level": "L1", "seed": 3, "acquisitions": 812,
 "estimates": {"intermediate_lens": {"z_mm": [1157.2, 0.3], "half_width_mm": [5.18, 0.05], "gain": [1.075, 0.002]}},
 "identifiability": {"intermediate_lens.z_mm": "well"}}
```

plus your code and a short write-up of the method and of the identifiability map.

## Scoring

`python -m column_oracle.score submission.json` (practice seeds). Per hidden parameter:

- accuracy = max(0, 1 − |error| / prior sigma); guessing the nominal design scores about 0.2;
- interval score of the ±2-sigma interval (Gneiting & Raftery 2007), normalised by the prior: honest and narrow
  uncertainties score best, overconfident ones are punished.

Total = 0.6 × mean accuracy + 0.4 × mean interval score, averaged over the secret seeds; ties are broken by the
number of acquisitions. The identifiability map is compared with the organisers' reference analysis and judged by
the jury.

## How far can you get? Reference analysis

`column_oracle.identifiability.fisher(level)` computes the Cramér-Rao bound of every hidden parameter for an
experiment design on the public nominal column: the smallest uncertainty any method can reach with those
images. Its observables are what can be measured from the images (beam position and tilt at the specimen, beam
position and size on the camera, illuminated area, convergence, magnification, rotation and defocus), with
measurement noise of 2 camera pixels, 1-2 %, 0.1 % in magnification, 0.01 mrad in tilt and 2 nm or 1 % in
defocus. For the default design (every hidden lens stepped by ±3 % and ±10 %, every deflector excited in x and y,
alone and with its neighbouring lenses changed; 37 to 87 settings), `reference/identifiability_L*.json` holds the
result. Verdict: bound / prior sigma below 0.1 = well, below 0.5 = coarse, otherwise not identifiable.

| Level | well | coarse | not identifiable |
|---|---|---|---|
| L1 | all 18 | | |
| L2 | 31 | beam deflector positions | |
| L3 | 37 | C1 gain and field width, C2 field width, C3 position, beam deflector positions, gun-deflector rotation, hysteresis of C1, C2, C3 | C1 and C2 positions, C2 gain, C2-aperture height, gun-deflector position |

These are bounds for one design and one noise model, from a linear analysis around the nominal column. Better
experiments can do better; real image analysis will do worse. Part of the challenge is to find out how close you
can get.

## Files

| Path | What |
|---|---|
| `column_oracle/oracle.py` | the hidden column, its commands and the image formation |
| `column_oracle/server.py`, `client.py` | HTTP server and client (standard library + numpy) |
| `column_oracle/identifiability.py` | Cramér-Rao analysis on the nominal column, default experiment design |
| `column_oracle/score.py` | scoring of a submission |
| `examples/quickstart.py` | magnification and deflector response from images |
| `examples/reference_identifiability.py` | regenerates `reference/identifiability_L*.json` |
| `notebooks/starter.ipynb` | images, measurements, identifiability and scoring, with outputs |
| `tests/test_oracle.py` | `python -m pytest challenges/column-reverse-engineering/tests -q` |

## Licence

emtwin is distributed under the GPL-3.0 (it re-uses the field expansions and equations of motion of TEMGYM
Advanced). This folder imports emtwin and is therefore also offered under the GPL-3.0; the rest of EDMORE keeps its
Apache-2.0 licence.
