# edmore-nomad: EDMORE's digital twins in NOMAD

EDMORE's TEM twin (Talos F200X / Titan 300, scripted with EDMORE's openscript client) and SEM twin (ZEISS GeminiSEM 500, SmartSEM Remote
API) in a [NOMAD](https://nomad-lab.eu) Oasis, each user with their own instance.

| Part | Where it runs | What it does |
|---|---|---|
| Dashboard **EDMORE digital twins** (`edmore_nomad.dashboard`) | the NOMAD app, at `<api base>/dashboards/edmore/` | Starts the user's EDMORE NORTH tool through NOMAD's API with the user's NOMAD login, waits until it runs, opens it |
| NORTH tool **edmore** (`edmore_nomad.north_tools`) | a container per user, spawned by NOMAD's JupyterHub | JupyterLab with the EDMORE twins; the user's uploads in `~/uploads` |
| Gateway (`edmore_nomad.gateway`) | in that container, served by jupyter-server-proxy at `<server>/edmore/` | Starts both twins, serves their pages and Python workbenches under one path, and an overview page |

The twins never run in the NOMAD app itself: their workbenches execute Python, which belongs in the user's own
container.

## The gateway

The twins' pages assume they own a host: they fetch root-absolute paths (`/api`, `/images`) and open WebSockets on
other ports (`ws://<host>:8777`). Behind NOMAD there is one origin and a path prefix. The gateway forwards
`/p/<port>/...` (HTTP and WebSocket) to the twin server on that port (twin ports only, on 127.0.0.1), makes the
root-absolute URLs of markup and CSS relative, and injects `shim.js` at the top of each page, which rewrites the URLs
scripts build (fetch, XMLHttpRequest, WebSocket, EventSource, window.open, src / href). No change to the twins.

| Twin | Server | Port | Through the gateway |
|---|---|---|---|
| TEM | TEM API for openscript (TCP, for scripts in the container) | 7524 | – |
| TEM | twin page views (WebSocket) | 8777 | `p/8777/` |
| TEM | workbench and twin page | 8780 | `p/8780/`, `p/8780/twin` |
| SEM | SmartSEM EM API | 8300 | `p/8300/` |
| SEM | twin page | 8310 | `p/8310/` |
| SEM | workbench | 8320 | `p/8320/` |

The TEM twin runs with the Python engine (`--engine python`): no browser is needed in the container, and every open
twin page is a view of it. The gateway copies the example notebook to `~/edmore-examples` (once).

## Scripting the TEM twin

`edmore_nomad.tem` chooses the TEM client in one place:

```python
from edmore_nomad.tem import connect, enumerations, twin_setting
microscope = connect()                       # localhost:7524
twin_setting(microscope, "twin.holder=in")   # settings of the twin (twin.*)
image = microscope.acquisition.acquire_camera_image(enumerations().CameraType.BM_CETA, 512, 0.1)
```

The client is the module named by `EDMORE_TEM_CLIENT`, by default `openscript` (`vendor/talos-twin/openscript`).
To use another client with the same interface, install it in the image and set `EDMORE_TEM_CLIENT` to its module
name; the gateway then also lets the twin serve clients that do not speak openscript's protocol
(`TEM_TWIN_OPENSCRIPT_ONLY=0`).
Scripts that use `edmore_nomad.tem` stay as they are. The NORTH image of the distribution has build arguments for
this (`TEM_CLIENT`, `TEM_WHEELS`; see its `north/edmore/Dockerfile`).

Run it outside NOMAD: `EDMORE_HOME=<EDMORE checkout> python -m edmore_nomad.gateway --port 8888`, then open
http://127.0.0.1:8888/.

## Installation in a NOMAD distribution

* NOMAD app: `edmore-nomad @ git+https://github.com/ben-mengz/EDMORE.git@<commit>#subdirectory=nomad` among the
  plugins (registers the dashboard and the NORTH tool).
* NORTH image: JupyterLab with `/opt/edmore` (the `vendor/` twins, without `vendor/talos-twin/wheels`),
  `edmore-nomad[north]` and `openscript` (`vendor/talos-twin/openscript`) importable in notebooks; see
  `north/edmore/Dockerfile` of [christophys/nomad-oasis-distro](https://github.com/christophys/nomad-oasis-distro).
  The TEM twin runs with `TEM_TWIN_OPENSCRIPT_ONLY=1`: only openscript's protocol and types, no vendor code.

Environment variables of the NOMAD app: `EDMORE_NORTH_IMAGE` (image of the tool), `EDMORE_NORTH_TOOL` (its name, if
not found automatically), `EDMORE_NOMAD_API`, `EDMORE_NORTH_BASE` (JupyterHub's path, default `<api base>/north`),
`EDMORE_DASHBOARD_URL` (only link a page served elsewhere).

## Tests

`pip install -e ".[dev]" && pytest tests` (NOMAD is not needed: the dashboard tests use a stand-in for its API).
