# SPDX-License-Identifier: BSD-3-Clause
"""NOMAD dashboard: EDMORE's digital twins, started in the user's own NORTH container and opened from the dashboards.

Served at ``{api_base_path}/dashboards/edmore/``. The page starts the user's EDMORE NORTH tool
(:mod:`edmore_nomad.north_tools`) through NOMAD's API with the user's NOMAD login (the ``Authorization`` cookie of the
NOMAD GUI; no API token needed), waits until it runs and opens it. The twins never run in the NOMAD app itself: their
workbenches execute Python, which belongs in the user's container.

Environment variables of the NOMAD app process:

* ``EDMORE_NORTH_TOOL``    -- name of the NORTH tool (default: the tool whose name or image contains ``edmore``)
* ``EDMORE_NOMAD_API``     -- API URL the dashboard uses (default: this NOMAD inside its container, then the public URL)
* ``EDMORE_NORTH_BASE``    -- path of JupyterHub as the browser sees it (default ``<api base>/north``)
* ``EDMORE_DASHBOARD_URL`` -- serve the page elsewhere and only link it from NOMAD (``external_url``)
"""

import os
import urllib.parse

from nomad.config.models.plugins import DashboardEntryPoint

TOOL_PATH = "edmore/"          # the gateway in the container (jupyter-server-proxy)


def nomad_token(cookies):
    """Access token of the NOMAD GUI from its ``Authorization`` cookie ('Bearer <token>', URL-encoded)."""
    raw = (cookies or {}).get("Authorization") or ""
    tok = urllib.parse.unquote(str(raw)).strip()
    return tok[7:].strip() if tok.lower().startswith("bearer ") else tok


def api_base_path(root_path):
    """``/backend`` from the dashboard's mount point ``/backend/dashboards/edmore``."""
    return (root_path or "").split("/dashboards/")[0].rstrip("/")


def api_candidates(headers, root_path):
    base = api_base_path(root_path)
    out = []
    if os.environ.get("EDMORE_NOMAD_API"):
        out.append(os.environ["EDMORE_NOMAD_API"].rstrip("/"))
    out.append(f"http://localhost:8000{base}/api/v1")
    host = headers.get("x-forwarded-host") or headers.get("host")
    proto = (headers.get("x-forwarded-proto") or "http").split(",")[0].strip()
    if host:
        out.append(f"{proto}://{host.split(',')[0].strip()}{base}/api/v1")
    try:
        from nomad.config import config
        out.append(config.api_url(ssl=False, api_host="localhost").rstrip("/") + "/v1")
    except Exception:  # noqa: BLE001
        pass
    return list(dict.fromkeys(out))


def tool_url(root_path, username, tool):
    north = os.environ.get("EDMORE_NORTH_BASE") or (api_base_path(root_path) + "/north")
    return f"{north.rstrip('/')}/user/{urllib.parse.quote(username)}/{urllib.parse.quote(tool)}/{TOOL_PATH}"


class NomadSession:
    """The NOMAD API as the user who opened the dashboard."""

    def __init__(self, token, candidates):
        self.token, self.candidates, self.api = token, candidates, None

    async def _request(self, client, method, path, **kw):
        import httpx
        headers = {"Authorization": f"Bearer {self.token}"}
        last = None
        for api in ([self.api] if self.api else self.candidates):
            try:
                r = await client.request(method, f"{api}{path}", headers=headers, timeout=30, **kw)
            except httpx.HTTPError as ex:
                last = ex
                continue
            self.api = api
            return r
        raise RuntimeError(f"NOMAD API not reachable ({last})")

    async def username(self, client):
        r = await self._request(client, "GET", "/users/me")
        if r.status_code != 200:
            return None
        return r.json().get("username")

    async def tool_name(self, client):
        want = os.environ.get("EDMORE_NORTH_TOOL")
        if want:
            return want
        r = await self._request(client, "GET", "/north/tools")
        if r.status_code == 200:
            tools = r.json()
            tools = tools.get("data", tools) if isinstance(tools, dict) else tools
            for t in tools or []:
                name = (t.get("name") or "") if isinstance(t, dict) else ""
                image = (t.get("image") or "") if isinstance(t, dict) else ""
                if name == "edmore" or "edmore" in name or "/edmore" in image:
                    return name
        return "edmore"

    async def state(self, client, tool):
        r = await self._request(client, "GET", f"/north/servers/{tool}")
        if r.status_code != 200:
            return {"state": "error", "detail": r.text[:300]}
        return r.json()

    async def start(self, client, tool):
        r = await self._request(client, "POST", f"/north/servers/{tool}")
        return r.status_code, r.text[:300]


PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>EDMORE digital twins</title>
<style>
 body{font:15px/1.45 system-ui,-apple-system,Segoe UI,sans-serif;margin:0;background:#f6f7f9;color:#1d2330}
 main{max-width:720px;margin:0 auto;padding:40px 24px} h1{font-size:24px;margin:0 0 8px}
 .card{background:#fff;border:1px solid #dde1e8;border-radius:10px;padding:22px 24px;margin-top:18px}
 button{font:inherit;padding:9px 16px;border-radius:7px;border:0;background:#2554c7;color:#fff;font-weight:500;cursor:pointer}
 button.sec{background:#eef2fb;color:#2554c7} button:disabled{opacity:.6;cursor:default}
 #msg{margin-top:14px;color:#4a5263;min-height:1.4em} .bar{height:6px;background:#eef0f4;border-radius:3px;overflow:hidden;margin-top:12px}
 .bar i{display:block;height:100%;width:30%;background:#2554c7;animation:mv 1.4s infinite ease-in-out}
 @keyframes mv{0%{margin-left:-30%}100%{margin-left:100%}}
</style></head><body><main>
<h1>EDMORE digital twins</h1>
<div>A simulated Thermo Fisher Talos / Titan TEM and a simulated ZEISS GeminiSEM 500, in your own container next to
NOMAD: the twins' pages, their Python workbenches, and JupyterLab to script them with AutoScript and the SmartSEM API.
Your NOMAD uploads are available in the container.</div>
<div class="card">
 <button id="go">Open the twins</button> <button class="sec" id="tab">Open in a new tab</button>
 <div class="bar" id="bar" hidden><i></i></div><div id="msg"></div>
</div>
</main><script>
const msg = t => document.getElementById("msg").textContent = t;
let newTab = false;
async function call(path, opt){ const r = await fetch(path, Object.assign({cache:"no-store"}, opt||{})); return r.json(); }
async function open_(){
  document.getElementById("go").disabled = document.getElementById("tab").disabled = true;
  document.getElementById("bar").hidden = false;
  let s = await call("api/start", {method:"POST"});
  if (s.error){ msg(s.error); document.getElementById("bar").hidden = true;
    document.getElementById("go").disabled = document.getElementById("tab").disabled = false; return; }
  msg("Starting your EDMORE container (the first start pulls the image and takes a few minutes)…");
  for (let i = 0; i < 600; i++){
    s = await call("api/status");
    if (s.state === "running"){
      msg("Running. Opening the twins…");
      if (newTab) { window.open(s.url, "_blank"); document.getElementById("bar").hidden = true;
        document.getElementById("go").disabled = document.getElementById("tab").disabled = false;
        msg("Opened in a new tab."); }
      else { location.href = s.url; }
      return;
    }
    if (s.error){ msg(s.error); break; }
    await new Promise(r => setTimeout(r, 2000));
  }
  document.getElementById("bar").hidden = true;
  document.getElementById("go").disabled = document.getElementById("tab").disabled = false;
}
document.getElementById("go").onclick = () => { newTab = false; open_(); };
document.getElementById("tab").onclick = () => { newTab = true; open_(); };
</script></body></html>"""


def create_app():
    import httpx
    from fastapi import FastAPI, Request
    from fastapi.responses import HTMLResponse, JSONResponse

    app = FastAPI(title="EDMORE dashboard", docs_url=None, redoc_url=None, openapi_url=None)

    def session(request: Request):
        token = nomad_token(request.cookies)
        if not token:
            return None
        return NomadSession(token, api_candidates(request.headers, request.scope.get("root_path", "")))

    @app.get("/", response_class=HTMLResponse)
    async def page():
        return HTMLResponse(PAGE)

    @app.get("/healthz")
    async def healthz():
        return JSONResponse({"status": "ok"})

    async def _who(request, client):
        s = session(request)
        if s is None:
            return None, None, None, JSONResponse({"error": "Please log in to NOMAD first."})
        try:
            user = await s.username(client)
        except RuntimeError as ex:
            return None, None, None, JSONResponse({"error": str(ex)})
        if not user:
            return None, None, None, JSONResponse({"error": "Your NOMAD login has expired: reload NOMAD and log in."})
        return s, user, await s.tool_name(client), None

    @app.post("/api/start")
    async def start(request: Request):
        async with httpx.AsyncClient() as client:
            s, user, tool, err = await _who(request, client)
            if err:
                return err
            st = await s.state(client, tool)
            if st.get("state") in ("running", "starting"):
                return JSONResponse({"state": st.get("state"), "tool": tool})
            code, text = await s.start(client, tool)
            if code >= 400:
                return JSONResponse({"error": f"NOMAD could not start the EDMORE tool ({code}): {text}"})
            return JSONResponse({"state": "starting", "tool": tool})

    @app.get("/api/status")
    async def status(request: Request):
        async with httpx.AsyncClient() as client:
            s, user, tool, err = await _who(request, client)
            if err:
                return err
            st = await s.state(client, tool)
            out = {"state": st.get("state"), "tool": tool}
            if st.get("state") == "error":
                out["error"] = "NOMAD reports an error for the EDMORE tool: %s" % st.get("detail", "")
            if st.get("state") == "running":
                out["url"] = tool_url(request.scope.get("root_path", ""), user, tool)
            return JSONResponse(out)

    return app


class EDMOREDashboardEntryPoint(DashboardEntryPoint):
    def load(self):
        return create_app()


edmore_dashboard = EDMOREDashboardEntryPoint(
    name="EDMORE digital twins",
    description="EDMORE's simulated TEM (Talos / Titan, AutoScript) and SEM (GeminiSEM 500, SmartSEM API), in your own "
                "container next to NOMAD: the twins' pages, Python workbenches and JupyterLab to script them.",
    id_url_safe="edmore",
    launch_modes=["embedded", "tab"],
    external_url=os.environ.get("EDMORE_DASHBOARD_URL") or None,
)
