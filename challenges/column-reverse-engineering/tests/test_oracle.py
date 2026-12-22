"""Tests of the column oracle and of free lens control in the TEM twin (emtwin: EDMORE's vendor/emtwin).

    python -m pytest challenges/column-reverse-engineering/tests -q
"""
import json
import sys
import threading
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "vendor" / "talos-twin"))
try:
    from tem_twin3 import edmore_emtwin
    edmore_emtwin.load()
    import numba  # noqa: F401
except ImportError:                                   # pragma: no cover
    pytest.skip("emtwin needs numba", allow_module_level=True)

from tem_twin3.column_oracle import ColumnOracle  # noqa: E402
from tem_twin3.column_oracle.score import score  # noqa: E402


@pytest.fixture(scope="module")
def oracle():
    return ColumnOracle("L1", seed=3)


def test_hidden_column_is_reproducible_and_differs_by_seed():
    a, b, c = ColumnOracle("L1", 3), ColumnOracle("L1", 3), ColumnOracle("L1", 4)
    assert a.truth() == b.truth()
    assert a.truth() != c.truth()
    with pytest.raises(PermissionError):
        ColumnOracle("L1", 5000).truth()


def test_maps_are_accurate(oracle):
    m = oracle._maps()
    assert m["A"].residual < 1e-9 and m["B"].residual < 2e-6        # < 0.15 camera pixel


def test_inaccurate_camera_map_uses_current_settings_for_direct_trace():
    o = ColumnOracle("L2", seed=3)
    o.set_lens("c3_lens", 0.5)
    assert o._maps()["B"] is None

    # Leave the tracer on a different setting while the requested setting is cached.
    o.set_deflector("image_deflector_lower", 0.5, 0)
    o._apply_commands()
    o.set_deflector("image_deflector_lower", 0, 0)

    shot = o.acquire(binning=16)
    assert o.scope.element("image_deflector_lower").params["field_y"] == 0
    assert shot["image"].shape == (256, 256)
    assert shot["image"].dtype == np.uint32
    assert shot["image"].sum() > 0


def test_image_responds_to_commands(oracle):
    oracle.reset()
    oracle.set_lens("c3_lens", 0.5)
    im0 = oracle.acquire(binning=4)["image"].astype(float)
    oracle.set_deflector("image_deflector_lower", 1.0, 0.0)
    im1 = oracle.acquire(binning=4)["image"].astype(float)
    y, x = np.indices(im0.shape)
    shift = (im1 * x).sum() / im1.sum() - (im0 * x).sum() / im0.sum()
    assert abs(shift) > 2                                               # pixels
    oracle.reset()


def test_hysteresis_depends_on_direction():
    o = ColumnOracle("L3", seed=3)
    o.set_lens("intermediate_lens", 1.05); o.set_lens("intermediate_lens", 1.0)
    f_down = o.B_nominal["intermediate_lens"] * o.lens["intermediate_lens"]
    o._apply_commands(); down = o.scope.element("intermediate_lens").params["peak_field"]
    o.set_lens("intermediate_lens", 0.95); o.set_lens("intermediate_lens", 1.0)
    o._apply_commands(); up = o.scope.element("intermediate_lens").params["peak_field"]
    assert up > down and f_down > 0


def test_score_nominal_vs_truth(oracle):
    t = oracle.truth()
    perfect = {"estimates": {n: {k: [v, 1e-6] for k, v in d.items()} for n, d in t.items()}}
    nominal = {"estimates": {n: {k: [oracle.public_nominal[n].get(k, 0.0) if k != "gain" else 1.0, 1.0]
                                 for k in d} for n, d in t.items()}}
    assert score(perfect, t, oracle.public_nominal)["total"] > 0.99
    assert score(nominal, t, oracle.public_nominal)["total"] < 0.6


def test_server_round_trip():
    from http.server import ThreadingHTTPServer
    from tem_twin3.column_oracle.server import Service, make_handler
    from tem_twin3.column_oracle.client import ColumnClient
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(Service("L1", 3, budget=1)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        col = ColumnClient(port=srv.server_address[1])
        assert col.info()["level"] == "L1"
        col.set_lens("c3_lens", 0.5)
        shot = col.acquire(binning=16)                                  # costs 1/4 of a full acquisition
        assert shot["image"].shape == (256, 256) and shot["image"].sum() > 0 and shot["cost"] == 0.25
        col.acquire(binning=4)                                          # 1/2: 0.75 used
        with pytest.raises(RuntimeError):
            col.acquire(binning=1)                                      # a full one does not fit into 1
        col.acquire(binning=16)                                         # 1/4 still does
        assert col.info()["budget_used"] == 1.0
        with pytest.raises(RuntimeError):
            col.acquire(binning=16)                                     # budget of 1 used up
        assert "z_mm" in json.dumps(col.truth())
    finally:
        srv.shutdown()


def test_free_lens_control_configuration():
    """twin.column: the configuration call of the TEM twin (without the OpenScript server)."""
    from tem_twin3 import column_mode
    st = json.loads(column_mode.configure("twin.column"))
    assert st["active"] is False and "L1" in st["levels"]
    st = json.loads(column_mode.configure('twin.column={"start": {"level": "L1", "seed": 3}}'))
    assert st["active"] and st["level"] == "L1" and "projector_lens_1" in st["hidden"]
    s = json.loads(column_mode.configure('twin.column={"specimen": true, "lens": {"projector_lens_1": 1.02}}'))
    assert s["specimen_in"] and abs(s["lens"]["projector_lens_1"] - 1.02) < 1e-12
    r = json.loads(column_mode.configure('twin.column={"call": "acquire", "args": {"binning": 16, "exposure_s": 0.01}}'))
    img = np.load(r["image_npy"])
    assert img.shape == (256, 256) and img.sum() > 0
    a, px, b, _ = column_mode.camera_image(256, 0.01)
    assert a.shape == (256, 256) and b == 16 and abs(px - 14e-6 * 16) < 1e-12
    with pytest.raises(ValueError):
        column_mode.camera_image(300, 0.01)
    assert json.loads(column_mode.configure('twin.column={"stop": true}'))["active"] is False


def test_acquisition_cost():
    from tem_twin3.column_oracle.oracle import acquisition_cost as c
    assert c(0.01, 1) == 1 and c(9.99, 1) == 1 and c(10, 1) == 2 and c(14.99, 1) == 2 and c(15, 1) == 3
    assert c(0.01, 4) == 0.5 and c(0.01, 16) == 0.25 and c(15, 4) == 1.5


def test_server_time_limit():
    import time
    from tem_twin3.column_oracle.server import Service
    s = Service("L1", 3, budget=3000, time_limit_s=0.5)
    s.call("set_lens", {"name": "c3_lens", "excitation": 0.5})       # the clock starts with the first call
    time.sleep(0.7)
    with pytest.raises(RuntimeError):
        s.call("acquire", {"binning": 16})
    assert s.call("info", {})["time_limit_s"] == 0.5                 # info() still answers
