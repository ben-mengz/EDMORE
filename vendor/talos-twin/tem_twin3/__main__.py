"""
Run the AutoScript server for the TEM Alignment Twin.

    python -m tem_twin3                 # opens the twin in your default browser
    python -m tem_twin3 --headless      # runs the twin in headless Chromium (needs playwright)
    python -m tem_twin3 --no-browser    # you open web/tem-alignment-twin.html yourself

The Python workbench (every function as an editable script) opens at http://127.0.0.1:8780.

Then, from any AutoScript script:

    from autoscript_tem_microscope_client import TemMicroscopeClient
    microscope = TemMicroscopeClient()
    microscope.connect("localhost", 7524)         # twin 3 port (the first twin uses 7521)
"""

import argparse
import logging
import threading
import time
import webbrowser
from pathlib import Path
from urllib.parse import urlencode

from .handlers import TwinMicroscope, implemented_calls, unavailable_calls, RETURN_TYPE
from .orc_server import OrcServer
from .twin_link import TwinLink

PAGE = Path(__file__).resolve().parent / "web" / "tem-alignment-twin.html"


def _connect_host(host):
    """Address local clients use to reach a listener (wildcards are bind addresses only)."""
    return "127.0.0.1" if host in ("", "0.0.0.0") else host


def _run_headless(url, stop):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 1000})
        page.goto(url)
        while not stop.is_set():
            page.wait_for_timeout(500)
        browser.close()


def _load_startup_alignment(port, log, host="127.0.0.1"):
    """Load the alignment marked 'load at start' in the workbench (Alignments > Saved alignments)."""
    from . import alignment_store as store
    name = store.get_startup()
    if not name:
        return
    try:
        from autoscript_tem_microscope_client import TemMicroscopeClient
        import contextlib, io
        m = TemMicroscopeClient()
        with contextlib.redirect_stdout(io.StringIO()):
            m.connect(host, port)
        done, warn = store.load(m, name, log=lambda t: None)
        log.info("Loaded the saved alignment '%s' (%d settings): the column is aligned.", name, len(done))
        m.disconnect()
    except Exception as ex:
        log.warning("Saved alignment '%s' not loaded: %s", name, ex)


def _apply_calibration(port, link, log, host="127.0.0.1"):
    """The twin calibrated to the real instrument (tem_twin3/calibration.py): page constants, camera counts, the
    column as the operator left it (aligned, C2, magnification, intensity, spot)."""
    from . import calibration
    if not calibration.active():
        log.info("Calibration to a real instrument: none (%s)", calibration.summary().get("why"))
        return
    start, cam = calibration.section("start"), calibration.section("camera")
    patch = calibration.page_patch({"c2_um": start.get("c2_aperture_um")} if start.get("c2_aperture_um") else None)
    r = link.call("calibrate", **patch)
    if cam.get("counts_per_e"):
        link.set(cam={"model": {"counts_per_e": float(cam["counts_per_e"])}})
    calibration.stage.reset()
    try:
        from autoscript_tem_microscope_client import TemMicroscopeClient
        import contextlib, io
        m = TemMicroscopeClient()
        with contextlib.redirect_stdout(io.StringIO()):
            m.connect(host, port)
        try:
            if start.get("magnification"):
                values = list(m.optics.magnification.available_values)
                pick = next((v for v in values if v.label == start["magnification"]), None)
                target = calibration._label_mag(start["magnification"])
                if pick is None and target and values:     # another instrument's steps (Titan with the Talos
                    import math                             # calibration): the nearest step of this column
                    pick = min(values, key=lambda v: abs(math.log(float(v.nominal) / float(target))))
                if pick is not None:
                    m.optics.magnification.value = pick
            if start.get("spot_size_index"):
                m.optics.spot_size_index = int(start["spot_size_index"])
            if start.get("intensity") is not None:
                m.optics.intensity = float(start["intensity"])
        finally:
            with contextlib.redirect_stdout(io.StringIO()):
                m.disconnect()
    except Exception as ex:                          # noqa: BLE001 - the page is calibrated; the start state is extra
        log.warning("Calibration start state not set: %s", ex)
    log.info("Calibrated to %s: %s", patch.get("name"), "; ".join(r.get("done") or []))


def _apply_level(st, link, log):
    """startup.alignment_level (TEM_TWIN_ALIGNMENT_LEVEL): the column's misalignment and drift level, set after the
    calibration so that it starts from the calibrated column. Empty: the calibrated start (residual 0.05, fixed ishift)."""
    import os
    level = (os.environ.get("TEM_TWIN_ALIGNMENT_LEVEL", "").strip() or st.get("alignment_level") or "")
    if not level or str(level).lower() in ("none", "start", "calibrated"):
        _apply_stability(st, link, log)
        return
    params = st.get("misalignment") or {}
    try:
        r = link.call("misalign", level=str(level), params=params)
        log.info("Alignment level %s: rotation centre %.2f mrad off, beam %.0f nm per unit of intensity", level,
                 r.get("rotation_centre_mrad") or 0, r.get("intensity_walk_nm_per_unit") or 0)
    except Exception as ex:                          # noqa: BLE001
        log.warning("Alignment level %s not set: %s", level, ex)


def _apply_stability(st, link, log):
    """startup.column_stability (TEM_TWIN_COLUMN_STABILITY): how much the column drifts at the start, as the Column
    stability menu sets it (keep: the calibrated misalignment stays). Default slight (Meng 2026-12-08: new users were
    confused by the calibrated drift recomputing the live view). Only when no alignment_level is set: that sets both."""
    import os
    level = (os.environ.get("TEM_TWIN_COLUMN_STABILITY", "").strip() or st.get("column_stability") or "")
    if not level or str(level).lower() in ("none", "start", "calibrated"):
        return
    try:
        link.call("misalign", level=str(level), params={"keep": True})
        log.info("Column stability %s (drift only; the calibrated misalignment stays)", level)
    except Exception as ex:                          # noqa: BLE001
        log.warning("Column stability %s not set: %s", level, ex)


def _apply_startup(port, st, link, log, host="127.0.0.1"):
    """startup section of the settings file: seed, realism switches, specimen, holder, valves, beam."""
    import json
    if st["seed"] != 20260925:                       # the page itself starts with seed 20260925
        seed = None if str(st["seed"]).strip().lower() == "random" else int(st["seed"])
        log.info("Misalignment seed %s (settings)", link.call("randomize", seed=seed))
    import os
    link.set(drift=bool(st["drift"]), projector=bool(st["projector_distortion"]))
    shift = os.environ.get("TEM_TWIN_INTENSITY_SHIFT_NM", "").strip() or st.get("intensity_beam_shift_nm", 2000.0)
    auto = shift is None or str(shift).strip().lower() in ("auto", "physical", "misalignment")
    link.set(ishift=None if auto else float(shift or 0.0))   # None: from the misalignment (C2 lens off axis, C2 aperture)
    spec = st["specimen"]
    if spec not in (None, "default"):
        try:
            link.call("sample", spec=json.loads(spec) if isinstance(spec, str) else spec)
            log.info("Specimen from the settings file: %s", link.call("sample", spec=None).get("name"))
        except Exception as ex:
            log.warning("Specimen in the settings file not used: %s", ex)
    if not (st["insert_holder"] or st["open_column_valves"] or st["beam_on"]):
        return
    from autoscript_tem_microscope_client import TemMicroscopeClient
    import contextlib, io
    m = TemMicroscopeClient()
    with contextlib.redirect_stdout(io.StringIO()):
        m.connect(host, port)
    try:
        if st["insert_holder"] or st["open_column_valves"]:
            m.service.autoscript.server.configuration.get_value("twin.holder=in")
            log.info("Specimen holder inserted (settings)")
        if st["open_column_valves"]:
            for _ in range(60):                       # the interlock: valves open only at vacuum Ready
                if str(m.vacuum.state) == "Ready":
                    m.vacuum.column_valves.open()
                    log.info("Column vacuum Ready: column valves opened (settings)")
                    break
                time.sleep(0.5)
            else:
                log.warning("Column vacuum not Ready after 30 s: valves left closed")
        if st["beam_on"]:
            if str(m.vacuum.column_valves.state) == "Opened":
                m.optics.blanker.unblank()
                log.info("Beam on (settings)")
            else:
                log.warning("Beam left off: the column valves are closed (set open_column_valves: true)")
    finally:
        with contextlib.redirect_stdout(io.StringIO()):
            m.disconnect()


def _alignment_spot(link):
    """Multiscale specimen: move the stage to support film near the current position before an auto alignment
    (eucentric height, rotation centre, astigmatism and coma need a specimen in view; lacey carbon is mostly
    holes).  Returns the stage position to restore afterwards, or None when nothing was moved."""
    try:
        from .multiscale import twin_bridge
        if not twin_bridge.active():
            return None
        S = link.state()["S"]["stage"]
        c = twin_bridge.alignment_spot(float(S["x"]), float(S["y"]))
        if c is None:
            return None
        link.set(stage=dict(S, x=c[0], y=c[1]))
        link.send_event(type="log", text="  multiscale specimen: aligning on support film at %.2f, %.2f µm (stage moved back afterwards)"
                        % (c[0] / 1000, c[1] / 1000))
        return dict(S)
    except Exception as ex:                                   # never block an alignment
        logging.getLogger("tem_twin").warning("alignment spot: %s", ex)
        return None


def _busy_ports(host, ports):
    """[(name, port)] of the ports another program is already listening on."""
    import os
    import socket
    busy = []
    for name, port in ports:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sk:   # something answers on the port
            sk.settimeout(0.5)
            if sk.connect_ex((_connect_host(host), int(port))) == 0:
                busy.append((name, int(port)))
                continue
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sk:   # or the port cannot be bound
            if os.name != "nt":          # as the servers bind: ignore connections of a closed twin still in TIME_WAIT
                sk.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sk.bind((host, int(port)))
            except OSError:
                busy.append((name, int(port)))
    return busy


def _who_is_on(port, host="127.0.0.1"):
    """Name of the twin's instrument answering AutoScript on this port, or None."""
    try:
        import contextlib, io, json
        from autoscript_tem_microscope_client import TemMicroscopeClient
        m = TemMicroscopeClient()
        with contextlib.redirect_stdout(io.StringIO()):
            m.connect(host, int(port))
        try:
            return json.loads(m.service.autoscript.server.configuration.get_value("twin.instrument"))["name"]
        except Exception:
            return m.service.system.name
        finally:
            with contextlib.redirect_stdout(io.StringIO()):
                m.disconnect()
    except Exception:
        return None


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m tem_twin3", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--settings", help="settings file (YAML; default twin_3/twin_settings.yaml). Options given here "
                    "override the file")
    ap.add_argument("--host", help="interface for AutoScript clients (0.0.0.0 to allow other computers)")
    ap.add_argument("--web-host", help="interface for the workbench and twin WebSocket (default 127.0.0.1; "
                    "0.0.0.0 exposes the workbench, including Python execution, to the network)")
    ap.add_argument("--port", type=int, help="AutoScript server port (default 7524 for twin 3; the first twin and the microscope PC use 7521)")
    ap.add_argument("--link-port", type=int, help="WebSocket port the twin page connects to (default 8777)")
    ap.add_argument("--engine", choices=["page", "python"], help="where the microscope is computed: page (the twin "
                    "page in a browser, default) or python (tem_twin3.engine in this process: no page needed, every "
                    "client shares the one microscope; TEM, STEM and EDS)")
    ap.add_argument("--no-browser", action="store_true", default=None, help="do not open the twin page automatically")
    ap.add_argument("--headless", action="store_true", default=None, help="run the twin page in headless Chromium (pip install playwright; playwright install chromium)")
    ap.add_argument("--no-workbench", action="store_true", default=None, help="do not start the Python workbench (http://127.0.0.1:8780)")
    ap.add_argument("--workbench-port", type=int, help="port of the workbench page (default 8780)")
    ap.add_argument("--page-port", type=int, help="serve the twin page on its own port too (http://127.0.0.1:PORT/), as "
                    "the SEM twin does; off by default (the workbench serves it at /twin)")
    ap.add_argument("--as-is", action="store_true", help="do not switch on HT or apply the startup settings when the page connects")
    ap.add_argument("--mode", choices=["tem", "stem"], help="application mode: TEM only or STEM only (the desktop apps); "
                    "default both, switched with optics.optical_mode")
    ap.add_argument("--instrument", help="instrument profile: a name in twin_3/instruments (talos_f200x, talos_f200c, "
                    "talos_l120c) or a .yaml path; the twin offers only its operation modes")
    ap.add_argument("--skin", choices=["twin", "jeol", "hitachi", "zeiss", "tfs", "nion", "random"],
                    help="UI layout of the twin page: twin (its own), jeol / hitachi / zeiss / tfs / nion (vendor-like looks), "
                         "random (their panels mixed; add &seed=N to the page address to fix it); same controls and API")
    ap.add_argument("--minsize", help="WxH in px: the twin page keeps at least this size, so a smaller window has to be "
                    "scrolled (GUI-agent tests)")
    ap.add_argument("--floating", action="store_true", help="vendor-like layouts with floating control panels (some open "
                    "over other controls, the others in the View menu)")
    ap.add_argument("-v", "--verbose", action="store_true", default=None)
    a = ap.parse_args(argv)
    import os
    if a.settings:                                # every process of this twin (workbench, aligner) reads the same file
        os.environ["TEM_TWIN_SETTINGS"] = os.path.abspath(a.settings)
    from . import settings as settings_mod
    S = settings_mod.get(reload=True)
    srv = S["server"]
    a.host = a.host or srv["host"]
    a.web_host = a.web_host or srv["web_host"]
    scope_host = _connect_host(a.host)
    web_host = _connect_host(a.web_host)
    a.port = a.port or int(srv["autoscript_port"])
    a.link_port = a.link_port or int(srv["link_port"])
    a.workbench_port = a.workbench_port or int(srv["workbench_port"])
    win = str(srv["window"]).lower()
    a.headless = a.headless if a.headless is not None else win == "headless"
    a.no_browser = a.no_browser if a.no_browser is not None else win == "none"
    a.no_workbench = a.no_workbench if a.no_workbench is not None else not srv["workbench"]
    a.verbose = a.verbose if a.verbose is not None else str(srv["log_level"]).lower() == "debug"
    if not a.mode and str(srv["mode"]).lower() in ("tem", "stem"):
        a.mode = str(srv["mode"]).lower()
    if a.mode:                                   # read by the STEM handlers, the workbench (function list, /twin)
        os.environ["TEM_TWIN_MODE"] = a.mode
        os.environ["TEM_TWIN_LINK"] = str(a.link_port)
        os.environ["TEM_TWIN_PORT"] = str(a.port)
    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO,
                        format="%(asctime)s %(name)s: %(message)s", datefmt="%H:%M:%S")
    logging.getLogger("websockets").setLevel(logging.WARNING)
    log = logging.getLogger("tem_twin")
    log.info("Settings: %s", settings_mod.path() or "defaults (no %s)" % settings_mod.FILE_NAME)
    from . import instrument as instr
    try:
        prof, warn = instr.use(a.instrument or srv.get("instrument") or instr.DEFAULT)
    except Exception as ex:
        log.warning("Instrument profile not used (%s): the twin offers everything it models", ex)
        prof, warn = instr.current(), []
    for w in warn:
        log.warning("Instrument %s: %s", prof["name"], w)
    log.info("Instrument: %s · modes %s · %s kV", prof["name"], ", ".join(prof["operation_modes"]),
             "/".join(str(v) for v in prof["high_tension_kv"]))
    col = prof.get("column") or {}
    if col.get("error"):
        log.warning("NeXus %s not read (%s): built-in Talos values", col.get("file"), col["error"])
    elif col:
        from . import nexus_params
        src = ("NeXus %s" % Path(col["file"]).name) if col.get("file") else "the instrument profile"
        if col.get("from_profile") and col.get("file"):
            src += " + profile (%s)" % ", ".join(col["from_profile"])
        log.info("Column from %s: %s", src, "; ".join(nexus_params.apply(col)))
    if a.mode == "stem" and not instr.has("stem"):
        log.warning("STEM application started, but %s has no STEM", prof["name"])

    engine = (a.engine or str(srv.get("engine", "page"))).lower() == "python"
    if engine:                                   # the workbench's /twin page connects to the engine's views
        os.environ["TEM_TWIN_LINK"] = str(a.link_port)
    ports = [("twin page views" if engine else "twin page link", a.link_port)]
    if not a.no_workbench:
        ports.append(("workbench", a.workbench_port))
    if a.page_port:
        ports.append(("twin page", a.page_port))
    busy = _busy_ports(a.host, [("AutoScript", a.port)]) + _busy_ports(a.web_host, ports)
    if busy:                                     # a second twin on the same ports would be unreachable: stop here
        who = _who_is_on(a.port, scope_host) if any(n == "AutoScript" for n, _ in busy) else None
        log.error("Not started: port%s %s already in use%s. Close the other twin (its console window or app), or give "
                  "this one other ports in twin_settings.yaml (server: autoscript_port, link_port, workbench_port), "
                  "e.g. %d / %d / %d.", "s" if len(busy) > 1 else "",
                  ", ".join("%d (%s)" % (p, n) for n, p in busy),
                  " - port %d is %s" % (a.port, ("a twin of the " + who) if who else "another program") if any(
                      n == "AutoScript" for n, _ in busy) else "", a.port + 10, a.link_port + 10, a.workbench_port + 10)
        raise SystemExit(1)
    if engine:                                     # the microscope runs here; there is no page to wait for
        from .engine.link import EngineLink
        from .engine.views import ViewHub
        link = EngineLink()
        views = ViewHub(link, host=a.web_host, port=a.link_port)   # twin pages show this engine; none computes
        a.headless = False                         # a headless page would only be another view
        log.info("Microscope computed by the Python engine; twin pages are views of it")
    else:
        link = TwinLink(host=a.web_host, port=a.link_port)
    if not link.wait_serving(5.0):                 # the page link could not open its port: nothing would reach the page
        log.error("Not started: the twin page link could not open port %d (%s). Another program holds it, often a twin "
                  "that did not close completely: close all twin windows (Task Manager: end python.exe), or set "
                  "server: link_port in twin_settings.yaml to another value, e.g. %d.",
                  a.link_port, link.error or "no answer", a.link_port + 10)
        raise SystemExit(1)
    twin = TwinMicroscope(link)
    server = OrcServer(twin, host=a.host, port=a.port)
    server.start()
    n_twin, n_na = len(implemented_calls()), len(unavailable_calls())
    log.info("AutoScript calls: %d act on the twin, %d report 'not modelled', %d answered from a typed state store",
             n_twin, n_na, len(RETURN_TYPE) - n_twin - n_na)

    # The hackathon app has no Auto align on the twin page (Meng 2026-12-04): the page no longer asks for one.

    from . import exitwave as _ew
    _ew.on_change(lambda payload: link.send_event(**payload))   # wave chosen by AutoScript or the workbench -> page

    _sim = {"gen": 0, "stopped": None}           # Specimen tab simulations: the newest one wins (Meng, 2026-12-07)

    class _SimStopped(Exception):
        pass

    def on_event(msg):
        kind = msg.get("type")
        if kind in ("msmap", "msimg"):                  # live view of a multiscale specimen (tem_twin3/multiscale)
            from .multiscale import twin_bridge
            twin_bridge.page_request(link, msg)
            return
        if kind in ("msload", "msoff", "msstate"):      # Specimen tab: multiscale specimens (examples, polycrystal from CIF)
            from .multiscale import twin_bridge
            threading.Thread(target=twin_bridge.page_command, args=(link, msg), daemon=True).start()
            return
        if kind in ("nxs_meta", "nxs_chunk", "nxs_save", "nomad_upload"):   # acquired images as NeXus (NXem), NOMAD
            from . import nexus_export
            if kind == "nxs_chunk":
                nexus_export.handle(link, msg)
            else:
                threading.Thread(target=nexus_export.handle, args=(link, msg), daemon=True).start()
            return
        if kind in ("cif_load", "simulate", "cifstate"):   # Specimen tab: CIF crystals and atomistic simulation
            from . import cif_service
            if kind == "cif_load":                       # the page's own specimen replaces a multiscale one
                from .multiscale import twin_bridge
                twin_bridge.deactivate(restore=False)
            if kind == "simulate":                       # the newest request wins; {"stop": true} stops the running one
                _sim["gen"] += 1
                if msg.get("stop"):
                    _sim["stopped"] = _sim["gen"]
                    return
            gen = _sim["gen"]

            def work(msg=msg, kind=kind, gen=gen):
                try:
                    if kind == "cifstate":
                        link.send_event(type="cifstate", state=cif_service.current())
                    elif kind == "cif_load":
                        link.send_event(type="cif", **cif_service.load(link, msg))
                    else:
                        def prog(f, text=None):          # a newer request or Stop: the computation ends at its next step
                            if _sim["gen"] != gen:
                                raise _SimStopped()
                            link.send_event(type="simprog", f=float(f), text=text)
                        res = cif_service.simulate(link, msg, progress=prog)
                        if _sim["gen"] != gen:           # abTEM reports no steps: its result is dropped instead
                            raise _SimStopped()
                        link.send_event(type="sim", **res)
                except _SimStopped:
                    if _sim.get("stopped") == _sim["gen"]:   # stopped (a newer request answers for itself)
                        link.send_event(type="sim", ok=False, error="stopped")
                except Exception as ex:
                    log.warning("%s failed: %s", kind, ex)
                    link.send_event(type="cif" if kind == "cif_load" else "sim", ok=False, error=str(ex))
            threading.Thread(target=work, daemon=True).start()
            return
        if kind == "exitwave":                       # Specimen tab: abTEM exit-wave library (live view at HR magnifications)
            from . import exitwave

            def ew(msg=msg):
                try:
                    if "tilt" in msg:                # the page needs another tilt of the selected wave
                        try:
                            link.send_event(type="exitwave_tilt", **exitwave.tilt_payload(int(msg["tilt"])))
                        except Exception as ex:      # e.g. a tilt of a dataset that is still being computed
                            link.send_event(type="exitwave_tilt", k=int(msg["tilt"]), error=str(ex))
                        return
                    elif "use" in msg:
                        exitwave.use(msg["use"])     # the listener sends the wave to the page
                    else:
                        link.send_event(**exitwave.page_payload())
                except Exception as ex:
                    log.warning("exit wave: %s", ex)
                    link.send_event(type="exitwave", error=str(ex))
            threading.Thread(target=ew, daemon=True).start()
            return
        if kind == "instrument":                     # the page asks which instrument it stands for
            from . import instrument as instr
            link.send_event(type="instrument", profile=instr.summary())
            return
        if kind == "sources":                        # the page's script viewer asks for the Python alignment code
            import os
            from . import autoalign
            try:
                steps = autoalign.step_sources()
                here = os.path.dirname(os.path.abspath(autoalign.__file__))
                files = [{"name": f, "path": os.path.join(here, f)} for f in ("autoalign.py", "user_alignments.py", "autofunctions.py")]
                link.send_event(type="sources", steps=steps, files=files)
            except Exception as ex:
                link.send_event(type="log", text="Could not read the alignment scripts: %s" % ex)
            return

    link.on_event = on_event
    if engine:
        views.on_event = on_event
        if not views.wait_serving(5.0):
            log.error("Not started: the twin page views could not open port %d (%s)", a.link_port, views.error)
            raise SystemExit(1)

    if not a.no_workbench:
        try:
            from .workbench.server import serve
            serve(host=a.web_host, port=a.workbench_port, scope_host=scope_host, scope_port=a.port,
                  open_browser=not (a.no_browser or a.headless))
        except Exception as ex:
            log.warning("Workbench not started: %s", ex)
            a.no_workbench = True

    if a.page_port:                                # the twin page on its own port (the desktop app's "Twin page")
        try:
            from .page_server import serve as serve_page
            serve_page(a.web_host, a.page_port, a.link_port, None if a.no_workbench else a.workbench_port,
                       {"mode": a.mode} if a.mode else None)
        except Exception as ex:
            log.error("Not started: the twin page could not open port %d (%s)", a.page_port, ex)
            raise SystemExit(1)

    # served over http by the workbench (browsers keep http tabs alive; file:// also works without the workbench)
    url = (("http://%s:%d/twin" % (web_host, a.workbench_port)) if not a.no_workbench else PAGE.as_uri())
    query = {}
    if a.mode:
        query["mode"] = a.mode
    skin = a.skin or str(srv.get("skin", "twin")).lower()
    if skin and skin not in ("twin", "standard"):
        query["skin"] = skin
    if a.floating:
        query["float"] = 1
    if a.minsize or srv.get("minsize"):
        query["minsize"] = a.minsize or srv.get("minsize")
    if a.mode or a.link_port != 8777:
        query["link"] = a.link_port
    if a.no_workbench:
        query["link-host"] = web_host
    if query:
        url += "?" + urlencode(query)
    stop = threading.Event()
    if a.headless:
        threading.Thread(target=_run_headless, args=(url, stop), daemon=True).start()
        log.info("Twin running headless")
    elif not a.no_browser:
        webbrowser.open(url)
        log.info("Opened the twin page in your browser: %s", url)
    else:
        log.info("Open the twin page in a browser: %s%s", url, " (any number of pages: each shows the one engine)" if engine else "")

    was = False
    try:
        while True:
            if link.connected and not was and not a.as_is:
                try:
                    # as on the instrument: the gun is at 200 kV, but the column valves stay closed and the beam
                    # off; insert the holder, wait for the column vacuum, then open the valves (Specimen / Column tabs)
                    kv = int(S["startup"]["high_tension_kv"])
                    allowed = instr.current()["high_tension_kv"]
                    if kv and kv not in allowed:
                        log.warning("Start-up high tension %d kV: %s offers %s kV; %d kV used",
                                    kv, instr.current()["name"], allowed, max(allowed))
                        kv = max(allowed)
                    link.set(ht=kv)
                    link.send_event(type="instrument", profile=instr.summary())
                    from . import feg_registers
                    reg = feg_registers.startup()
                    if reg:                                 # preliminary gun / condenser alignment done once before
                        link.call("feg", state=reg[1]["state"], name=reg[0])
                        log.info("FEG register '%s' recalled (gun and condenser alignment).", reg[0])
                    from .alignment_store import get_startup
                    if get_startup():
                        _load_startup_alignment(a.port, log, scope_host)
                    _apply_startup(a.port, S["startup"], link, log, scope_host)
                    _apply_calibration(a.port, link, log, scope_host)
                    _apply_level(S["startup"], link, log)
                    st = S["startup"]
                    if not (st["open_column_valves"] and st["beam_on"]):
                        log.info("Twin ready at %d kV: column valves closed, beam off. Insert the specimen holder (Specimen "
                                 "tab), wait for the column vacuum (Column tab: Ready), open the column valves, beam on."
                                 % kv)
                    else:
                        log.info("Twin ready at %d kV: holder in, column valves open, beam on." % kv)
                    from .handlers import MAGS
                    page = [(m["mag"], m["sub"]) for m in link.call("mags")]
                    if page != [(m[0], m[1]) for m in MAGS]:
                        log.warning("The twin page has a different magnification table than the server; update both.")
                except Exception as ex:
                    log.warning("Could not prepare the twin: %s", ex)
            was = link.connected
            time.sleep(0.5)
    except KeyboardInterrupt:
        stop.set()
        server.stop()


if __name__ == "__main__":
    main()
