# openscript

An open Python client for the EDMORE TEM twin with the names of the AutoScript TEM API. Scripts written for
AutoScript run against the twin with one changed import, and the twin, its workbench, its MCP server and the
cookbook examples no longer need the vendor's AutoScript wheels.

```python
from openscript import TemMicroscopeClient
from openscript.enumerations import CameraType
from openscript.structures import StagePosition

m = TemMicroscopeClient()
m.connect("127.0.0.1", 7524)                       # the TEM twin (Microscopy Hackathon 3 app)
m.optics.magnification.value = m.optics.magnification.available_values[20]
m.specimen.stage.absolute_move(StagePosition(x=1e-6, y=0))
img = m.acquisition.acquire_camera_image(CameraType.BM_CETA, 512, 0.1)
img.save("first.tif")
```

## Twin and real microscope

`TemMicroscopeClient.connect()` first greets the server as openscript. A twin answers; a real AutoScript server does
not, and then, **if the vendor's AutoScript TEM client is installed**, openscript connects through it and passes every
call on (openscript structures such as `Point` or `StagePosition` are converted to the vendor's). So one script runs on
the twin and on the microscope PC. `m.is_twin` tells which. Without the vendor client, connecting to a real
microscope raises `ConnectionError`. `openscript.connect(host, port)` does the same in one call.

## How it works

- `_api.py`: the interface tables (object ids, call names, Python names, parameter names, structure fields,
  enumeration values) of the AutoScript TEM API 1.17. They are names and signatures only, written by
  `tools/scan_api.py` from an installed client with `inspect` (as `docs/cookbook/reference/generate.py` does for the
  cookbook's API reference). No code of the vendor client is copied.
- `client.py`: builds `m.optics.magnification.value`, `m.detectors.get_camera_detector(...)` and every other path from
  the tables; dynamic objects (aperture mechanisms, detectors, ...) are classes of the same names.
- `structures.py`, `enumerations.py`: the 75 structures and 45 enumerations, plus the few methods scripts use
  (`AdornedImage.save/width/height/bit_depth`, `Variant.value`, `Limits.is_in`, ...).
- `_wire.py`, `server.py`: openscript's own protocol (framed JSON with binary attachments for images). The twin
  serves it on its usual port 7524 (`tem_twin3/api_server.py`) and recognises the client by its greeting, so the same
  port also serves the vendor's AutoScript client when the wheels are installed.

## What is different from the vendor client

- Only the twin speaks openscript; on a real microscope openscript needs the vendor client (see above).
- `AdornedSpectrumImage.save` and the vendor's XML metadata helpers (`metadata_as_xml`, `create_from_xml`) are not
  implemented. Calls the twin does not model are answered as before from its typed state store.
- `service.autoscript.client.version` reports openscript's version.

## Tests

```sh
python -m pytest vendor/talos-twin/openscript/tests -q        # no twin needed
python scripts/check_twins_from_source.py                      # both twins, the cookbook examples, the MCP servers
```

## Licence and names

Apache-2.0, written for EDMORE. openscript is not made, endorsed or supported by Thermo Fisher Scientific.
"AutoScript" is their trademark and is used only to say which API the names follow.
