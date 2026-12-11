"""Live view of a multiscale specimen: newest request wins, cancelled computations, drift without recomputing
(Christoph Koch, 2026-12-07).

    python -m pytest engine_check/live_view_check.py -q
"""
import threading
import time

import numpy as np

from tem_twin3.engine.link import Engine, EngineLink
from tem_twin3.engine.multi import MS_SETTLE, N

from engine_check.link_check import ready


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def _link(clock):
    from tem_twin3.multiscale import twin_bridge
    link = EngineLink(Engine(clock=clock))
    sent = []

    def on_event(msg):
        if msg.get("type") in ("msmap", "msimg"):
            sent.append(msg)
            twin_bridge.page_request(link, msg)
    link.on_event = on_event
    return link, sent, twin_bridge


def _view(eng):
    """One frame as ViewHub renders it (only acquisitions wait for a map)."""
    with eng.lock:
        eng.frame()
    return eng.spec.multi


def _wait(cond, timeout=60.0):
    t0 = time.time()
    while not cond():
        assert time.time() - t0 < timeout
        time.sleep(0.02)


def test_newer_request_cancels_the_running_one():
    """A request for another view cancels the live image being computed: the server answers it with a quiet
    'cancelled' and computes the newest one."""
    clock = Clock()
    link, sent, tb = _link(clock)
    answers = []
    send = link.send_event

    def spy(**msg):
        answers.append(msg)
        send(**msg)
    link.send_event = spy
    eng = ready(link)
    try:
        tb.activate("FeOx_core_shell", link)
        o = link.call("optics")
        sp = tb.current()
        from tem_twin3.multiscale import gallery
        c, _ = gallery._particle_centre(tb._state["engine"], ((0.0, 0.0),))
        slow = {"type": "msimg", "key": "slow", "n": 512, "field": 12.0, "centre": list(c), "optics": dict(o, stage_deg=[0, 0])}
        tb.page_request(link, slow)                      # atomic level of detail: seconds
        _wait(lambda: tb._running["kind"] == "msimg")
        time.sleep(0.3)
        t0 = time.time()
        tb.page_request(link, dict(slow, key="new", n=64, field=200.0))
        _wait(lambda: any(a.get("key") == "new" for a in answers))
        assert time.time() - t0 < 5.0
        old = [a for a in answers if a.get("key") == "slow"]
        assert old and old[0]["type"] == "mserr" and old[0].get("cancelled") and not old[0]["error"]
        assert sp is tb.current()
    finally:
        tb.deactivate(link)


def test_drift_moves_the_view_inside_the_computed_image():
    """Small moves and drift: the computed image (MS_PAD × the field) is cut at the new place, nothing is asked for;
    beyond half its margin a recentred image is asked for while the shifted one stays on the screen."""
    clock = Clock()
    link, sent, tb = _link(clock)
    eng = ready(link)
    link.set(mag=38, drift=False)
    try:
        tb.activate("FeOx_core_shell", link)
        mu = eng.spec.multi
        for _ in range(3):                                   # map, then the image once the controls are still
            _view(eng)
            clock.t += MS_SETTLE + 50
            _wait(lambda: not mu.mapBusy and not mu.imgBusy)
        _view(eng)
        assert mu.state == "computed" and mu.img.n > N
        first = [m for m in sent if m["type"] == "msimg"]
        assert len(first) == 1 and first[0]["n"] == mu.img.n
        field = 2 * eng.col.MAGS[eng.col.S.mag].R
        marg_nm = (mu.img.n - N) / 2 * field / N
        x0 = eng.col.S.stage.x
        link.set(stage={"x": x0 + 0.3 * marg_nm})            # inside the margin, less than half of it
        clock.t += MS_SETTLE + 50
        _view(eng)
        assert mu.state == "computed"
        assert len([m for m in sent if m["type"] == "msimg"]) == 1
        link.set(stage={"x": x0 + 0.8 * marg_nm})            # still shown, recentred image asked for
        clock.t += MS_SETTLE + 50
        _view(eng)
        assert mu.state == "computed"
        assert len([m for m in sent if m["type"] == "msimg"]) == 2
    finally:
        tb.deactivate(link)


def test_view_frames_do_not_wait_for_a_map():
    """A view's frame never waits for the coarse map (it holds the engine lock: every control would wait too)."""
    clock = Clock()
    link, sent, tb = _link(clock)
    eng = ready(link)
    gate = threading.Event()
    orig = tb._page_map

    def slow_map(msg):
        gate.wait(10)
        return orig(msg)
    tb._page_map = slow_map
    try:
        tb.activate("FeOx_core_shell", link)
        t0 = time.time()
        _view(eng)
        assert time.time() - t0 < 2.0
        t0 = time.time()
        link.set(mag=30)                                     # a control during the computation
        assert time.time() - t0 < 2.0
    finally:
        gate.set()
        tb._page_map = orig
        tb.deactivate(link)


def test_live_view_is_computed_one_and_a_half_times_the_field():
    """The computed field is 1.5× the view (Meng 2026-12-08), so drift has a wider margin before a recompute."""
    from tem_twin3.engine.multi import MS_PAD
    assert MS_PAD == 1.5
    assert int(round(N * MS_PAD / 2)) * 2 == 384


def test_startup_column_stability_is_slightly_off_and_keeps_the_misalignment():
    """Default startup.column_stability = slight (Meng 2026-12-08): drift numbers of 'slight', the calibrated
    misalignment H stays; alignment_level, when set, wins; 'start' leaves the calibrated drift."""
    import copy
    import logging
    from tem_twin3 import __main__ as main
    from tem_twin3.engine.core import MIS_LEVELS
    from tem_twin3.settings import DEFAULTS
    st = copy.deepcopy(DEFAULTS["startup"])
    assert st["column_stability"] == "slight"
    log = logging.getLogger("test")

    link = EngineLink(Engine(clock=Clock()))
    eng = ready(link)
    H = copy.deepcopy(eng.col.H)
    main._apply_level(st, link, log)
    assert eng.col.MIS.level == "slight"
    assert eng.col.MIS.creep == MIS_LEVELS["slight"]["creep"]
    assert eng.col.H == H

    link2 = EngineLink(Engine(clock=Clock()))
    eng2 = ready(link2)
    main._apply_level(dict(st, column_stability="start"), link2, log)
    assert eng2.col.MIS.level in ("", None)

    link3 = EngineLink(Engine(clock=Clock()))
    eng3 = ready(link3)
    main._apply_level(dict(st, alignment_level="poor"), link3, log)
    assert eng3.col.MIS.level == "poor"


def test_one_coarse_map_at_every_screen_resolution():
    """At 512 or 1024 px the coarse map (the preview model of a 256 px frame) is enough: before, a new map was asked
    for every few seconds and each one cancelled the computed image, which never arrived (v0.4.2 Mac test 2.10)."""
    clock = Clock()
    link, sent, tb = _link(clock)
    eng = ready(link)
    link.set(mag=24, drift=False)
    link.call("screen", n=1024)
    try:
        tb.activate("MgO_cubes_on_lacey", link)
        mu = eng.spec.multi
        for _ in range(4):
            _view(eng)
            clock.t += MS_SETTLE + 50
            _wait(lambda: not mu.mapBusy and not mu.imgBusy, timeout=180)
        _view(eng)
        assert len([m for m in sent if m["type"] == "msmap"]) == 1
        assert mu.state == "computed" and mu.img.n > 1024
    finally:
        tb.deactivate(link)
        link.call("screen", n=256)


def test_atomic_detail_does_not_depend_on_the_screen_resolution():
    """A live image (field x MS_PAD) of the same field is atomic at 256, 512 and 1024 px, and so is a 4k acquisition;
    1024 px used to stay meso up to ~2 Mx (v0.4.2 Windows test 3.11)."""
    from tem_twin3.multiscale import build
    from tem_twin3.multiscale.engine import LOD_ATOMIC, Engine
    from tem_twin3.multiscale.wave import default_optics
    from tem_twin3.engine.multi import MS_PAD
    e = Engine(build("MgO_cubes_on_lacey"))
    o = dict(default_optics(), ht_kv=300)
    for field in (60.0, 34.0):
        for n in (256, 512, 1024):
            assert e.plan(o, MS_PAD * field, int(MS_PAD * n))[1] == LOD_ATOMIC, (field, n)
        assert e.plan(o, field, 4096)[1] == LOD_ATOMIC, field
