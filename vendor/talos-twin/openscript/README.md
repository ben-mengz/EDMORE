# openscript

An open Python client for the EDMORE TEM twin. The twin, its workbench, its MCP server and the cookbook examples all
use it.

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

openscript talks to the twin only. Connecting to any other server raises `ConnectionError`.

Saving: images as TIFF, PNG or JPEG (`AdornedImage.save`), an EDS spectrum as `.msa` (`AdornedSpectrum.save`), an EDS
spectrum image as `.emd` with the STEM images recorded along with it (`AdornedSpectrumImage.save`). Both EDS files open
in HyperSpy.

## How it works

- `_api.py`: the interface tables (object ids, call names, Python names, parameter names, structure fields,
  enumeration values). Names and signatures only.
- `client.py`: builds `m.optics.magnification.value`, `m.detectors.get_camera_detector(...)` and every other path from
  the tables; dynamic objects (aperture mechanisms, detectors, ...) are classes of the same names.
- `structures.py`, `enumerations.py`: the 75 structures and 45 enumerations, plus the few methods scripts use
  (`AdornedImage.save/width/height/bit_depth`, `AdornedSpectrum.save`, `Variant.value`, `Limits.is_in`, ...).
- `_wire.py`, `server.py`: openscript's own protocol (framed JSON with binary attachments for images). The twin serves
  it on port 7524 (`tem_twin3/api_server.py`).

Calls the twin does not model are answered from its typed state store.
`service.openscript.client.version` reports openscript's version.

Every object and member: [TEM API reference](../../../docs/cookbook/reference/tem-api.md).

## Tests

```sh
python -m pytest vendor/talos-twin/openscript/tests -q        # no twin needed
python scripts/check_twins_from_source.py                      # both twins, the cookbook examples, the MCP servers
```

## Licence

Apache-2.0, written for EDMORE. openscript is not made, endorsed or supported by any microscope vendor.
