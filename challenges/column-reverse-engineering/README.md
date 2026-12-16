# Challenge 2.4: reverse engineering of the microscope column

Microscopy Hackathon 3 · Christoph Koch, Manish Kumar, Tolga Wagner, Hüseyin Çelik, Meng Zhao (HU Berlin)

You get a transmission electron microscope column whose **as-built** geometry is hidden. The design drawing is
public. You can change the excitation of every lens and deflector, put a calibration specimen in or take it out,
change the high tension slightly, and record images on the camera. Nothing else: no positions, no fields, no
ray diagram. From the images, work out where the lenses and deflectors really are and how strong they are, and
say which of these properties can be determined well, only coarsely, or not at all.

The column is the Titan 300 (3217) of the TEM twin (`vendor/talos-twin/nexus/titan_3217_tem.yaml`, 300 kV). The
images are computed with emtwin (EDMORE's `vendor/emtwin`), the ray tracer behind the twin's full simulation:
Runge-Kutta tracing through Glaser lens fields and multipole deflectors. The hidden column is the TEM twin's
**free lens control** (`vendor/talos-twin/tem_twin3/column_oracle`). Three ways reach it, with the same calls and the
same images:

- **AutoScript, on the running TEM twin** (port 7524): `twin.column` configuration calls switch free lens control on
  and set lenses and deflectors. `acquire_camera_image(CameraType.BM_CETA, ...)` then returns the hidden column's
  image. The twin's normal optics (spot size, intensity, magnification) are a fast operator-level model without lens
  positions, so they are set aside while free lens control is on.
- **HTTP server**, as in the evaluation: `python -m tem_twin3.column_oracle.server`.
- **In-process**: `ColumnOracle`.

## Levels

Everything not hidden at a level is exactly the nominal design.

| Level | Hidden | Parameters |
|---|---|---|
| **L1** | projection system: diffraction, intermediate, projector 1 and 2 lenses; upper and lower image deflectors | 18 |
| **L2** | L1 + objective lens, C3, mini-condenser, upper and lower beam deflectors | 33 |
| **L3** | the whole column: L2 + C1, C2, C2-aperture height, gun deflector, and lens hysteresis | 52 |
| SEM | planned: the same task for the GeminiSEM 500 column (`vendor/sem-twin/instruments/geminisem_500_column.yaml`, `--column`) | |

Hidden per lens: position along the column (`z_mm`), half-width of the Glaser field (`half_width_mm`), gain of
the excitation (`gain`, 1 = nominal) and, at L3, hysteresis (`hysteresis`: the field is higher by this fraction
after an increase of the excitation, lower after a decrease). Per deflector: position (`z_mm`), gain
(`gain_mT_per_unit`) and coil rotation (`rotation_deg`). The deviations from the design are drawn per seed: 2 mm
for positions, 15 % for field widths, 5 % for lens gains, 10 % for deflector gains, 5° for rotations (1 sigma,
cut at 2.5 sigma). Seeds below 1000 are practice seeds whose truth you can look at; for the final evaluation the
organisers run your uploaded solution on 3 secret seeds (1000 and above) per level, against the oracle server
(see "What to hand in").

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
| `acquire(exposure_s, binning)` | a camera image (BM-Ceta, 4096 × 4096 px of 14 µm, binning 1, 2, 4, 8 or 16) with shot noise; also returns the beam current, its budget `cost` and the `budget_used` so far |
| `state()` | the present commands and the number of acquisitions |

The calibration specimen sits at the nominal specimen height, the objective and selected-area apertures are
retracted, and the C2 aperture (70 µm) is always in. The beam current through it follows the source solid angle it
accepts, so it changes with C1 and C2.

With a valid camera transfer map, a new set of commands takes about 1 s to fit and an image at the same setting
takes about 1 s more. If the camera fit exceeds its error tolerance, the oracle traces a smaller sample directly
from the specimen to the camera. Those acquisitions can take longer and may give sparser images.

## Getting started

emtwin is part of EDMORE (`vendor/emtwin`); nothing to install apart from the Python packages:

```sh
pip install numpy scipy numba pyyaml h5py matplotlib

cd vendor/talos-twin
python -m tem_twin3.column_oracle.server --level L1 --seed 3     # http://127.0.0.1:8790
python ../../challenges/column-reverse-engineering/examples/quickstart.py   # magnification and a deflector response
```

From Python, through the server (what the evaluation uses), with `vendor/talos-twin` on the path:

```python
from tem_twin3.column_oracle.client import ColumnClient
col = ColumnClient()                                  # host, port of the server
col.set_lens("c3_lens", 0.5)                          # wider beam
shot = col.acquire(exposure_s=0.01, binning=2)        # shot["image"]: uint32 counts, shot["pixel_size_m"]
```

or without a server, `from tem_twin3.column_oracle import ColumnOracle; col = ColumnOracle("L1", seed=3)` (same
methods). The [starter notebook](notebooks/starter.ipynb) shows images, a magnification measurement, the
identifiability analysis and the scoring.

Through AutoScript on the running TEM twin (EDMORE app or `python -m tem_twin3 --headless`):

```python
import json
from autoscript_tem_microscope_client import TemMicroscopeClient
from autoscript_tem_microscope_client.enumerations import CameraType
m = TemMicroscopeClient(); m.connect("127.0.0.1", 7524)
cfg = m.service.autoscript.server.configuration
cfg.get_value('twin.column={"start": {"level": "L1", "seed": 3}}')           # free lens control on
cfg.get_value('twin.column={"lens": {"projector_lens_1": 1.02}, "deflector": {"image_deflector_upper": [2, 0]}}')
cfg.get_value('twin.column={"specimen": true, "ht_offset": 5}')
img = m.acquisition.acquire_camera_image(CameraType.BM_CETA, 512, 0.05)   # 512 px = binning 8 of 4096
json.loads(cfg.get_value('twin.column={"call": "nominal"}'))               # any call of the table above
cfg.get_value('twin.column={"stop": true}')                                 # the normal twin again
```

`{"call": "acquire", "args": {"binning": 8, "exposure_s": 0.05}}` returns the image as an `.npy` path
(`image_npy`; add `"inline": true` for base64). The EDMORE assistant has the same through the TEM MCP tool
`free_lens_control`.

**Rules.** Your code talks to the oracle only through these calls (the client, or the MCP/agent tools built on
them). Reading the oracle's internal state, its random generator or emtwin's objects is not allowed. Building
your own model of the column, from the public design and with emtwin or anything else, is allowed and
encouraged.

**Acquisition budget: 3000 full acquisitions per seed.** One image costs max(1, floor(exposure_s / 5)) /
sqrt(binning) full acquisitions: an unbinned image with an exposure of up to 9.99 s costs 1, 10-14.99 s cost 2,
15 s cost 3 (exposures are meant to be at most 5 s; longer ones count several times), and binning reduces the cost
by 1/sqrt(binning): 1/2 at binning 4, 1/4 at binning 16. The server refuses an image that would exceed the budget
(`python -m tem_twin3.column_oracle.server ... --budget 3000`); `info()` and `state()` report `budget_used`.

**Time limit: 1.5 h of wall clock per seed**, counted from your program's first call to the column; after that the server refuses every call but `info()` (`--time-limit 5400`), so write your submission JSON before then.

## What to hand in

**Your solution, as a program the organisers run.** Start from [examples/solve.py](examples/solve.py) and
keep its command line: the organisers start the oracle server with a secret seed and the budget, and run

```sh
python solve.py --level L2 --seed <secret> --url http://127.0.0.1:8790 --out L2_<secret>.json --team "name"
```

for 3 secret seeds per level, for every level you enter. Your program talks to the column only through the
client calls above and writes the submission JSON; `--local` runs the oracle in-process for practice. Without a
method the template submits the public design with the prior uncertainty (score about 0.4).

The JSON per level and seed holds an estimate and a 1-sigma uncertainty for every hidden parameter, your verdict
for each (well / coarse / not identifiable, from your own posterior: sigma / prior sigma below 0.1, 0.1-0.5, 0.5
or more) and the full acquisitions used:

```json
{"team": "name", "level": "L1", "seed": 3, "acquisitions": 812,
 "estimates": {"intermediate_lens": {"z_mm": [1157.2, 0.3], "half_width_mm": [5.18, 0.05], "gain": [1.075, 0.002]}},
 "identifiability": {"intermediate_lens.z_mm": "well"}}
```

plus your code and a short write-up of the method and of the identifiability map.

## Scoring

`python -m tem_twin3.column_oracle.score submission.json` (practice seeds; from `vendor/talos-twin`). Per hidden parameter:

- accuracy = max(0, 1 − |error| / prior sigma); guessing the nominal design scores about 0.2;
- interval score of the ±2-sigma interval (Gneiting & Raftery 2007), normalised by the prior: honest and narrow
  uncertainties score best, overconfident ones are punished.

Total = 0.6 × mean accuracy + 0.4 × mean interval score, averaged over the 3 secret seeds of a level; each
level is scored separately. Ties are broken by the full acquisitions used. The identifiability map is compared with the organisers' reference analysis and judged by
the jury.

## How far can you get? Reference analysis

`tem_twin3.column_oracle.identifiability.fisher(level)` computes the Cramér-Rao bound of every hidden parameter for an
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
| `vendor/talos-twin/tem_twin3/column_oracle/oracle.py` | the hidden column, its commands and the image formation |
| `.../column_oracle/server.py`, `client.py` | HTTP server and client (standard library + numpy) |
| `.../column_oracle/identifiability.py` | Cramér-Rao analysis on the nominal column, default experiment design |
| `.../column_oracle/score.py` | scoring of a submission |
| `vendor/talos-twin/tem_twin3/column_mode.py` | free lens control in the TEM twin (`twin.column`, camera) |
| `examples/quickstart.py` | magnification and deflector response from images |
| `examples/solve.py` | template solution with the command line the organisers run (budget counting, submission JSON) |
| `examples/reference_identifiability.py` | regenerates `reference/identifiability_L*.json` |
| `notebooks/starter.ipynb` | images, measurements, identifiability and scoring, with outputs |
| `tests/test_oracle.py` | `python -m pytest challenges/column-reverse-engineering/tests -q` |

## Licence

Apache-2.0, like the rest of EDMORE, emtwin included (`vendor/emtwin/NOTICE`).
