"""The engine behind the server's own interfaces (no page, no reference from the page): things that golden_check.py
cannot see because they go through tem_twin3's server modules.

    python -m pytest engine_check/link_check.py -q
"""
import json

import numpy as np
import pytest

from tem_twin3.engine.link import Engine, EngineError, EngineLink

SI = {"name": "Si film", "particles": None, "film": {"type": "crystal", "name": "Si", "thickness_nm": 40, "V0": 12,
      "absorb_per_nm": 0.004, "holes": 0.0, "orientation_deg": 12, "fringes": [{"d": 0.3135, "amp": 0.4, "ang": 0}]}}


def ready(link):
    link.set(ht=200, spec=True)
    eng = link.engine
    eng.col.VAC.t = 0                                    # skip the airlock wait
    link.call("holder", **{"in": True})
    link.set(valves=True, beam=True)
    return eng


def test_link_answers_like_the_page_link():
    link = EngineLink()
    assert link.connected and link.wait_serving() and link.wait_connected()
    ready(link)
    st = link.state()
    assert {"S", "current", "illum", "observe", "lens"} <= set(st)
    data, info = link.frame()
    assert data.shape == (256, 256) and data.dtype == np.float32 and info["w"] == 256
    r = link.call("stem_set", on=True)                   # STEM: nanoprobe, projector in diffraction
    assert r["S"]["stem"]["on"] and r["S"]["mode"] == "diff" and r["fov_nm"] > 0
    sig = link.call("stem_signals", size=64, chans=["HAADF"])
    assert sig["n"] == 64 and set(sig["E"]) == {"HAADF"}
    assert link.call("stem_set", on=False)["S"]["mode"] == "img"
    link.engine.col.apply_instrument({"name": "TEM only", "operation_modes": ["tem_imaging", "tem_diffraction"]})
    with pytest.raises(EngineError):
        link.call("stem_set", on=True)                   # an instrument without STEM: a clear error, no silent TEM


def test_subscribers_get_the_state_after_every_call():
    link = EngineLink()
    seen = []
    link.engine.listeners.append(seen.append)
    link.set(spot=5)
    assert seen and seen[-1]["S"]["spot"] == 5
    json.dumps(seen[-1])                                 # what a view receives must be plain JSON


def test_exit_wave_from_the_library_reaches_the_engine(tmp_path, monkeypatch):
    """exitwave.use() -> the listener the server installs -> EngineLink.send_event; other tilts are read on demand."""
    from tem_twin3 import exitwave
    monkeypatch.setattr(exitwave, "library_dir", lambda: tmp_path)
    n, T, tilts = 64, [2.0, 6.0, 10.0], [[0.0, 0.0], [5.0, 0.0], [0.0, 5.0]]
    y, x = np.mgrid[0:n, 0:n] / n
    psi = np.array([[np.exp(1j * 0.1 * t * (np.cos(2 * np.pi * (2 * x + 0.02 * k)) + np.cos(2 * np.pi * 3 * y))) for t in T]
                    for k in range(len(tilts))])
    exitwave._save("check", psi, 0.1, {"extent_A": [8.0, 8.0], "thicknesses_nm": T, "tilts_mrad": tilts, "kv": 200.0,
                                       "series": True, "formula": "X", "zone": [0, 0, 1]})
    link = EngineLink(Engine(clock=lambda: 1000.0))      # a stopped clock: no drift between the frames compared below
    eng = ready(link)
    link.call("sample", spec=SI)
    link.set(mag=41, bright=52, dfc=-40)
    own, _ = link.frame()                                # the twin's own crystal model
    fn = lambda payload: link.send_event(**payload)      # as tem_twin3.__main__ does
    exitwave.on_change(fn)
    try:
        exitwave.use("check")
        W = eng.spec.waves
        assert W.on and W.E.name == "check" and list(W.E.data) == [0]
        zone, _ = link.frame()
        assert np.abs(zone - own).max() > 1e-3 * own.max()
        link.set(btilt={"x": 5, "y": 0})                 # 5 mrad off the zone axis: tilt 1, fetched from the library
        tilted, _ = link.frame()
        assert 1 in W.E.data and np.abs(tilted - zone).max() > 1e-4 * zone.max()
        exitwave.use(None)
        assert not W.on
        link.set(btilt={"x": 0, "y": 0})
        back, _ = link.frame()
        np.testing.assert_allclose(back, own, rtol=1e-6, atol=1e-6 * own.max())
    finally:
        exitwave._listeners.remove(fn)
        exitwave.use(None)


def test_multiscale_specimen_from_the_server(monkeypatch):
    """twin_bridge.activate() -> the engine asks for a map as the page does (msmap) and renders the specimen from it."""
    from tem_twin3.multiscale import twin_bridge
    link = EngineLink(Engine(clock=lambda: 1000.0))

    def on_event(msg):                                   # the part of tem_twin3.__main__'s handler that matters here
        if msg.get("type") in ("msmap", "msimg"):
            twin_bridge.page_request(link, msg)
    link.on_event = on_event
    eng = ready(link)
    link.set(mag=22, bright=55)
    empty, _ = link.frame()
    try:
        twin_bridge.activate(next(iter(twin_bridge.EXAMPLES)), link)
        assert eng.col.SAMPLE.server
        frame, _ = link.frame()                          # waits for the first map
        M = eng.spec.multi
        assert len(M.maps) == 1 and M.maps[0].k == M.optKey and not M.err
        assert np.abs(frame - empty).max() > 1e-3 * empty.max()        # the specimen is in the picture
        assert link.call("classmap", n=64)["n"] == 64
    finally:
        twin_bridge.deactivate(link)
    assert not eng.col.SAMPLE.server


def test_column_stability_keeps_the_misalignment():
    """misalign with params keep (the Column stability menu): drift numbers change, the hidden misalignment does not;
    without keep a level still moves the column (the AutoScript/MCP misalign command)."""
    link = EngineLink()
    assert link.connected and link.wait_serving() and link.wait_connected()
    col = ready(link).col
    H = json.dumps(col.snapshot()["H"], sort_keys=True)
    r = link.call("misalign", level="severe", params={"keep": True})
    assert r["level"] == "severe" and r["params"]["hyst"] == 3 and r["params"]["htDrift"] == 1
    assert json.dumps(col.snapshot()["H"], sort_keys=True) == H
    r = link.call("misalign", level="", params={"keep": True})
    assert r["level"] == "" and json.dumps(col.snapshot()["H"], sort_keys=True) == H
    link.call("misalign", level="severe")
    assert json.dumps(col.snapshot()["H"], sort_keys=True) != H
