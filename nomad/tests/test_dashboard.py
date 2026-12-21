"""The dashboard: the user's NOMAD login, starting the NORTH tool and the URL it opens."""
import socket
import sys
import threading
import time
import types

import pytest

try:                                                       # NOMAD itself is not needed to test the dashboard
    import nomad.config.models.plugins  # noqa: F401
except Exception:  # noqa: BLE001
    from pydantic import BaseModel

    class _EntryPoint(BaseModel):
        name: str = ""
        description: str = ""
        id_url_safe: str = ""
        launch_modes: list = []
        external_url: str | None = None

    for mod in ("nomad", "nomad.config", "nomad.config.models", "nomad.config.models.plugins"):
        sys.modules.setdefault(mod, types.ModuleType(mod))
    sys.modules["nomad.config.models.plugins"].DashboardEntryPoint = _EntryPoint

from edmore_nomad import dashboard as db  # noqa: E402


def test_token_and_paths():
    assert db.nomad_token({"Authorization": "Bearer%20abc"}) == "abc"
    assert db.nomad_token({}) == ""
    assert db.api_base_path("/backend/dashboards/edmore") == "/backend"
    assert db.tool_url("/backend/dashboards/edmore", "alice", "edmore") == "/backend/north/user/alice/edmore/edmore/"


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture()
def fake_nomad(monkeypatch):
    """NOMAD's API as far as the dashboard uses it: users/me, north/tools, north/servers/<tool>."""
    import uvicorn
    from fastapi import FastAPI, Header

    state = {"server": "stopped", "starts": 0}
    app = FastAPI()

    def ok(auth):
        return auth == "Bearer good"

    @app.get("/api/v1/users/me")
    def me(authorization: str = Header("")):
        return {"username": "alice"} if ok(authorization) else ({"detail": "no"})

    @app.get("/api/v1/north/tools")
    def tools():
        return [{"name": "jupyter", "image": "x/jupyter"}, {"name": "edmore", "image": "ghcr.io/x/edmore:main"}]

    @app.get("/api/v1/north/servers/{name}")
    def server(name: str):
        return {"name": name, "state": state["server"]}

    @app.post("/api/v1/north/servers/{name}")
    def start(name: str, authorization: str = Header("")):
        state["starts"] += 1
        state["server"] = "starting"
        return {}

    port = _free_port()
    monkeypatch.setenv("EDMORE_NOMAD_API", "http://127.0.0.1:%d/api/v1" % port)
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    t = threading.Thread(target=srv.run, daemon=True)
    t.start()
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", port), 0.2).close()
            break
        except OSError:
            time.sleep(0.05)
    yield state
    srv.should_exit = True
    t.join(5)


def test_start_and_open(fake_nomad):
    from fastapi.testclient import TestClient

    c = TestClient(db.create_app(), root_path="/backend/dashboards/edmore")
    assert "Open the twins" in c.get("/").text
    assert "log in" in c.post("/api/start").json()["error"]                       # no NOMAD login
    c.cookies.set("Authorization", "Bearer%20good")
    assert c.post("/api/start").json() == {"state": "starting", "tool": "edmore"}
    assert c.post("/api/start").json()["state"] == "starting"                      # not started twice
    assert fake_nomad["starts"] == 1
    assert "url" not in c.get("/api/status").json()
    fake_nomad["server"] = "running"
    s = c.get("/api/status").json()
    assert s["state"] == "running" and s["url"] == "/backend/north/user/alice/edmore/edmore/"


def test_expired_login(fake_nomad):
    from fastapi.testclient import TestClient

    c = TestClient(db.create_app(), root_path="/backend/dashboards/edmore")
    c.cookies.set("Authorization", "Bearer%20expired")
    assert "expired" in c.post("/api/start").json()["error"]
