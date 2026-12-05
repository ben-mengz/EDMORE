# emtwin (part of EDMORE)

emtwin is Christoph T. Koch's ray tracer for electron-optical columns. It reads a column described as a NeXus (NXem)
tree in YAML, JSON or HDF5 and traces rays through it with a Runge-Kutta integrator (Dormand-Prince 5(4)). Fields are
third-order off-axis expansions of Glaser-bell magnetic lenses, tanh-step electrostatic potentials and multipoles.

From the traced rays it computes:

- first-order transfer maps;
- Krivanek wave aberrations;
- Cs and Cc.

It can also turn the ray bundle at the specimen into a coherent wave, propagate it through a specimen with abTEM,
and store everything as a NeXus file.

EDMORE uses it in three places, all importing this copy (no separate installation, no `emtwin_path`):

| Where | What |
|---|---|
| TEM twin, `twin.fullsim` (`vendor/talos-twin/tem_twin3/fullsim.py`) | full simulation: rays through the Titan column, wave, abTEM, NeXus |
| TEM twin, `twin.column` free lens control (`vendor/talos-twin/tem_twin3/column_oracle`) | camera images of a column with hidden as-built geometry, for challenge 2.4 |
| SEM twin, `column_model: emtwin` (`vendor/sem-twin/sem_twin/emtwin_column.py`) | probe of the GeminiSEM 500 (convergence angle, source image, current, Cs, Cc) for every high tension, condenser excitation, aperture and working distance |

`edmore_emtwin.py` in this folder puts the package on `sys.path`. The twins call `edmore_emtwin.load()`. An emtwin that is
pip-installed in the environment takes precedence only if `EDMORE_EMTWIN=installed` is set.

Dependencies: numpy, scipy, numba, pyyaml, h5py, matplotlib; abTEM and ASE only for the full simulation.

## Licence

This copy of emtwin is distributed under the licence of EDMORE, the Apache License 2.0 (see `LICENSE` in the
repository root and `NOTICE` in this folder), except `emtwin/TwinSim.py` and `emtwin/WaveSim.py`. These two contain
code by Hüseyin Çelik contributed under GPL-3.0 and are distributed under GPL-3.0 (`LICENSE.GPL-3.0`), as is
`vendor/talos-twin/tem_twin3/fullsim.py`, which uses them. See `NOTICE`.

## Provenance

The copy was taken from `emtwin_koch/` of
[ManishKumarDhillon/tem-alignment-twin](https://github.com/ManishKumarDhillon/tem-alignment-twin) at commit
`70dcc14` ("Add modular Titan TEM optics"), the version that `tem_twin3/fullsim.py` needs. Changes for EDMORE:

- `temgym_rk.py` is left out. It held drop-in replacements for TEMGYM Advanced's integrators and a patcher for
  TEMGYM's scripts. None of the modules here use it.
- `__version__` is `0.1.0+edmore`.
