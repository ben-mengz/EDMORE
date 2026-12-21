"""The gateway's URL rewriting, and forwarding of HTTP and WebSockets to a stand-in twin server."""
import socket
import threading
import time

import pytest

from edmore_nomad import gateway as gw


def test_relative_root():
    assert gw._relative_root("") == "./"
    assert gw._relative_root("twin") == "./"
    assert gw._relative_root("a/b") == "../"
    assert gw._relative_root("a/b/c") == "../../"


def test_rewrite_html_attributes_and_shim():
    html = '<html><head><link href="/x.css"></head><body><img src="/live.jpg"><a href="//cdn/x">c</a>' \
           '<a href="https://example.org/y">e</a><div style="background:url(/bg.png)"></div></body></html>'
    out = gw.rewrite_html(html, 8780, "twin")
    assert 'href="./x.css"' in out and 'src="./live.jpg"' in out and "url(./bg.png)" in out
    assert 'href="//cdn/x"' in out and 'href="https://example.org/y"' in out      # other hosts untouched
    head = out.index("<head>") + len("<head>")
    assert out[head:].startswith("<script>/* edmore gateway */")                 # first in <head>
    assert '"/p/8780/twin"' in out and '"8780"' in out


def test_rewrite_html_nested_document():
    out = gw.rewrite_html('<head></head><img src="/a.png">', 8310, "images/sub/page")
    assert 'src="../../a.png"' in out


def test_rewrite_location():
    assert gw.rewrite_location("/twin?link=8777", 8780, "twin") == "./twin?link=8777"
    assert gw.rewrite_location("http://127.0.0.1:8780/x", 8780, "") == "./x"
    assert gw.rewrite_location("http://127.0.0.1:8310/", 8780, "") == "./../8310/"
    assert gw.rewrite_location("https://example.org/", 8780, "") == "https://example.org/"
    assert gw.rewrite_location("http://127.0.0.1:9999/", 8780, "") == "http://127.0.0.1:9999/"   # not a twin port


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture()
def upstream(monkeypatch):
    """A stand-in twin server: an HTML page, a JSON API, a redirect and an echo WebSocket."""
    import uvicorn
    from starlette.applications import Starlette
    from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse
    from starlette.routing import Route, WebSocketRoute

    async def page(request):
        return HTMLResponse('<html><head></head><body><img src="/live.jpg"></body></html>')

    async def api(request):
        body = await request.body()
        return JSONResponse({"method": request.method, "q": dict(request.query_params), "body": body.decode()})

    async def redirect(request):
        return RedirectResponse("/page", status_code=302)

    async def echo(ws):
        await ws.accept()
        while True:
            try:
                m = await ws.receive_text()
            except Exception:  # noqa: BLE001
                break
            await ws.send_text("echo:" + m)

    app = Starlette(routes=[Route("/page", page), Route("/api", api, methods=["GET", "POST"]),
                            Route("/go", redirect), WebSocketRoute("/ws", echo)])
    port = _free_port()
    monkeypatch.setattr(gw, "FORWARD", gw.FORWARD + (port,))
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", ws="websockets"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    for _ in range(100):
        if gw.port_open(port):
            break
        time.sleep(0.05)
    yield port
    server.should_exit = True
    t.join(5)


def test_forward_http_and_websocket(upstream):
    from starlette.testclient import TestClient

    port = upstream
    with TestClient(gw.create_app(twins={}, start=False)) as c:
        r = c.get("/p/%d/page" % port)
        assert r.status_code == 200 and 'src="./live.jpg"' in r.text and "edmore gateway" in r.text
        r = c.post("/p/%d/api?x=1" % port, content=b"hello")
        assert r.json() == {"method": "POST", "q": {"x": "1"}, "body": "hello"}
        r = c.get("/p/%d/go" % port, follow_redirects=False)
        assert r.status_code == 302 and r.headers["location"] == "./page"
        assert c.get("/p/1/x").status_code == 404                                   # not a twin port
        with c.websocket_connect("/p/%d/ws" % port) as ws:
            ws.send_text("hi")
            assert ws.receive_text() == "echo:hi"


def test_landing_and_status():
    from starlette.testclient import TestClient

    with TestClient(gw.create_app(twins={}, start=False)) as c:
        r = c.get("/")
        assert r.status_code == 200 and "EDMORE digital twins" in r.text and "p/8780/twin" in r.text
        assert c.get("/status").json() == {}


def test_jupyter_server_proxy_entry():
    cfg = gw.setup_jupyter_server_proxy()
    assert "{port}" in cfg["command"] and cfg["absolute_url"] is False
