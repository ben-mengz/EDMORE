# 1. Drive the digital twins from Python

[Cookbook](README.md) · Next: [2. Use the MCP servers](2-mcp.md)

Each twin speaks the scripting API of the real microscope, so a script you write here runs on the instrument with a
different address. No assistant and no model are involved.

| Twin | API | Port | Client |
|---|---|---|---|
| TEM (Titan 300 by default; Talos F200X in **Twins & ports**) | Thermo Fisher AutoScript | `7524` | `autoscript_tem_microscope_client.TemMicroscopeClient` |
| SEM (GeminiSEM 500) | ZEISS SmartSEM Remote API (EM API) | `8300` | `sem_twin.client.EmApiCtrl` (on a real GeminiSEM: `win32com.client.Dispatch("CZ.EMApiCtrl.1")`) |

The TEM twin is the [TEM Alignment Twin](https://github.com/ManishKumarDhillon/tem-alignment-twin) (`tem_twin3`) by
Manish Kumar and Meng Zhao. Who contributed to each twin:

| Twin | Contributors |
|---|---|
| SEM (GeminiSEM 500) | Manish Kumar, Meng Zhao, Christoph T. Koch |
| TEM, Titan 300 profile | Hüseyin Çelik, Tolga Wagner, Manish Kumar, Meng Zhao, Christoph T. Koch |
| TEM, Talos F200X profile | Manish Kumar, Meng Zhao, Jaqueline Leddin, Walid Hetaba, Christoph T. Koch |

Every call of both APIs is listed in the reference: [TEM AutoScript API](reference/tem-api.md) (each object and
member, and whether the twin simulates it) and [SEM EM API](reference/sem-api.md) (methods, every `AP_*`, `DP_*` and
`CMD_*` name with its unit, and the return codes).

Run the examples with [the app's Python](README.md#two-things-every-recipe-uses), from a folder where you want the
pictures saved.

## TEM: first image and a defocus series

[`examples/tem_first_image.py`](examples/tem_first_image.py) prepares the column the way you would on the real microscope,
takes one camera image, saves it, and records how the image contrast changes with defocus.

The core of it:

```python
from autoscript_tem_microscope_client import TemMicroscopeClient
from autoscript_tem_microscope_client.enumerations import CameraType
from autoscript_tem_microscope_client.structures import CameraAcquisitionSettings

m = TemMicroscopeClient()
m.connect("127.0.0.1", 7524)

m.service.simulator.set_specimen_holder("SingleTilt")   # twin only: insert the holder
# ... wait until m.vacuum.state is Ready (the airlock pumps first)
m.vacuum.column_valves.open()
m.optics.unblank()
m.optics.intensity = 0.55                               # spread the beam over the camera

image = m.acquisition.acquire_camera_image_advanced(CameraAcquisitionSettings(CameraType.BM_CETA, 512, 0.5))
print(image.data.shape, image.metadata.binary_result.pixel_size.x)
```

Run it:

```sh
"<the app's python>" tem_first_image.py
```

In Windows PowerShell: `& "<the app's python>" tem_first_image.py` (the **Copy** button adds the `&`).

Output (the twin's numbers vary a little from run to run):

```text
Connected to TEM Alignment Twin
Vacuum: Ready
Column valves: Opened | beam blanked: False
Magnification: SA 58000 x
Saved tem_first_image.png: 512 px, 2.004 nm/px, mean 22864 counts

defocus (nm)  contrast
       -2000  0.0442
       -1000  0.0503
        -500  0.0511
           0  0.0511
         500  0.0676
Defocus restored.
```

![The TEM twin's first image: gold particles on holey carbon at 58 kx](images/tem-first-image.png)

Whichever microscope you pick (Titan 300 is the default), the TEM twin follows the AutoScript rules and calibration
of the real Talos F200X. Things it does like the real Talos, which a script must handle:

- The column starts cold: holder out, column valves closed, beam blanked. Opening the valves before the vacuum is
  ready raises `ApiException: Column valves cannot be opened: the column vacuum is not ready`.
- It behaves as a two-condenser (Talos) system, so `optics.beam_diameter` is refused ("only available on systems
  with three condenser lenses"), also on the Titan profile; the beam size follows `optics.intensity`
  (C2), with the crossover near 0.48. Below it the beam is a small disc on the camera.
- Some calls print `DeprecationWarning` because the twin uses the AutoScript version of the real instrument. The
  example hides them.

Twin-only extras (useful for benchmarks), through the server configuration:

```python
config = m.service.autoscript.server.configuration
config.get_value("twin.randomize=42")   # a new, reproducible misaligned column
config.get_value("twin.metrics")        # the true errors, as JSON
```

## SEM: first frame and a focus sweep

[`examples/sem_first_image.py`](examples/sem_first_image.py) reads the column, grabs a frame to a TIFF, then steps the
working distance at 20 kx and scores each frame's sharpness.

The core of it:

```python
from sem_twin.client import EmApiCtrl        # on the microscope PC: win32com.client.Dispatch("CZ.EMApiCtrl.1")

sem = EmApiCtrl("127.0.0.1", 8300)
sem.InitialiseRemoting()
code, mag = sem.Get("AP_MAG", 0)             # every call returns a code first; 0 means it worked
sem.Grab(0, 0, 1024, 768, 0, "frame.tif")    # x, y, width, height, reduction, file
sem.Set("AP_WD", 0.00542)                    # working distance in m
```

Output on a freshly started twin:

```text
Magnification: 1137.0 | EHT (V): 5000.0 | WD (m): 0.0054073
Grab: ok -> /path/to/sem_first_image.tif
Frame 1024 x 768 px, mean 92.2

At 20 kx:
WD (mm)  sharpness
  5.367  16.87
  5.387  20.46
  5.407  23.80
  5.427  19.95
  5.447  16.70
Working distance and magnification restored.
```

The sharpness peaks at the twin's true focus (5.407 mm here). The sweep runs at 20 kx (a 50 µm field): at the lowest
magnification, 1137 x, the field is almost 1 mm wide, as on the real GeminiSEM, and 40 µm of defocus barely shows.

![The SEM twin's first frame: tin balls at 1137 x](images/sem-first-image.png)

Every parameter and command the twin knows, with units and whether the name is verified on a real ZEISS, is in
[the SEM API reference](reference/sem-api.md#parameters-states-and-commands). The same list comes from
`python -m sem_twin.catalog` with the app's Python, or from the `list_parameters` MCP tool ([recipe 2](2-mcp.md)).

## From the twin to the microscope

- **TEM:** connect to the microscope's AutoScript server instead (`m.connect("<microscope PC>", 7521)`), and remove
  the `service.simulator` and `twin.*` calls. Load the holder by hand.
- **SEM:** on the GeminiSEM PC, replace the first two lines with `win32com.client.Dispatch("CZ.EMApiCtrl.1")`, or use
  `sem_twin.client.connect()`, which picks the real control when it is registered.
- A result on the twin is not a hardware result. Try every script on the microscope with someone who knows it.

## Next

- [2. Use the MCP servers](2-mcp.md): let an assistant do the same through tools
- [5. The Python Workbench](5-workbench.md): every twin function as a script you can click
