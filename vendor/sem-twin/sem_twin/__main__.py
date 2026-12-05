"""
Run the GeminiSEM twin.

    python -m sem_twin                         # EM API on 127.0.0.1:8300, twin page http://127.0.0.1:8310
    python -m sem_twin --api-port 8400 --page-port 8410 --no-browser

Then, from any SmartSEM Remote API script:

    from sem_twin.client import Dispatch       # instead of: from win32com.client import Dispatch
    sem = Dispatch("CZ.EMApiCtrl.1")
    sem.InitialiseRemoting()
"""

import argparse
import logging
import random
import time
import webbrowser
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


def load_settings(path=None):
    p = Path(path) if path else ROOT / "twin_settings.yaml"
    if p.exists():
        with open(p, encoding="utf-8") as f:
            return yaml.safe_load(f) or {}
    return {}


def _startup_alignment(host, port, log):
    """Load the saved alignment marked 'load at start' (workbench: Alignments > Saved alignments)."""
    from . import alignment_store as store
    name = store.get_startup()
    if not name:
        return
    try:
        from .client import EmApiCtrl
        m = EmApiCtrl(host, port)
        m.InitialiseRemoting()
        done, warn = store.load(m, name, log=lambda t: None)
        m.ClosingControl()
        log.info("Loaded the saved alignment '%s' (%d settings)%s", name, len(done), " - " + warn if warn else "")
    except Exception as ex:
        log.warning("Saved alignment '%s' not loaded: %s", name, ex)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m sem_twin", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--settings")
    ap.add_argument("--instrument")
    ap.add_argument("--host")
    ap.add_argument("--api-port", type=int)
    ap.add_argument("--page-port", type=int)
    ap.add_argument("--workbench-port", type=int)
    ap.add_argument("--no-workbench", action="store_true")
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--seed")
    ap.add_argument("--time-scale", type=float)
    ap.add_argument("--real-page", help="simulation only: the real microscope is its own device, with its page here")
    a = ap.parse_args(argv)
    S = load_settings(a.settings)
    srv, st = S.get("server", {}), S.get("startup", {})
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s", datefmt="%H:%M:%S")
    log = logging.getLogger("sem_twin")

    from .instrument import GeminiSemTwin
    from .server import ApiServer, serve_page

    seed = a.seed or st.get("seed", 20261117)
    seed = random.randrange(1 << 30) if str(seed).lower() == "random" else int(seed)
    twin = GeminiSemTwin(a.instrument or S.get("instrument", "geminisem_500"), seed=seed,
                         time_scale=a.time_scale if a.time_scale is not None else st.get("time_scale"),
                         start_beam_on=bool(st.get("beam_on", True)), real_page=a.real_page,
                         column_model=S.get("column_model", "emtwin"))
    twin.TwinSet("drift", bool(st.get("drift", True)))
    host = a.host or srv.get("host", "127.0.0.1")
    api_port = a.api_port or int(srv.get("api_port", 8300))
    page_port = a.page_port or int(srv.get("page_port", 8310))
    wb_port = a.workbench_port or int(srv.get("workbench_port", 8320))
    use_wb = not a.no_workbench and srv.get("workbench", True)
    connect_host = "127.0.0.1" if host in ("", "0.0.0.0") else host
    url = "http://127.0.0.1:%d" % page_port
    extra = {"api_port": api_port}
    if use_wb:
        extra["workbench_url"] = "http://127.0.0.1:%d/" % wb_port
    try:
        ApiServer(twin, host, api_port).start()
        serve_page(twin, srv.get("web_host", "127.0.0.1"), page_port, extra)
    except OSError as ex:
        log.error("Not started: port %d or %d is in use (%s). Close the other twin or choose --api-port / "
                  "--page-port.", api_port, page_port, ex)
        raise SystemExit(1)
    if use_wb:
        try:
            from .workbench.server import serve
            serve(host=srv.get("web_host", "127.0.0.1"), port=wb_port, scope_host=connect_host, scope_port=api_port,
                  open_browser=False, page_url=url)
        except OSError as ex:
            log.warning("Workbench not started (port %d: %s)", wb_port, ex)
    _startup_alignment(connect_host, api_port, log)
    log.info("%s twin ready: %s, EHT %s, seed %d", twin.prof["name"], twin.st.vacuum, twin.st.runup, seed)
    if not a.no_browser and srv.get("open_browser", True):
        webbrowser.open(url)
    log.info("Twin page: %s   EM API: %s:%d%s   (Ctrl+C to stop)", url, host, api_port,
             ("   Workbench: http://127.0.0.1:%d" % wb_port) if use_wb else "")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
