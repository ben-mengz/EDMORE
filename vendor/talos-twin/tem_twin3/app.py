"""
Desktop applications of the twin: TEM Twin and STEM Twin, each in its own native window (pywebview: WebKit on macOS,
WebView2 on Windows, Qt/GTK on Linux) with its own AutoScript server, so both can run at the same time.

    python -m tem_twin3.app --mode tem       # TEM Twin:  AutoScript localhost:7524, workbench http://127.0.0.1:8780
    python -m tem_twin3.app --mode stem      # STEM Twin: AutoScript localhost:7525, workbench http://127.0.0.1:8781

TEM Twin has no STEM; STEM Twin starts and stays in STEM (nanoprobe, scanning, detectors, EDS) and hides the TEM
imaging and TEM auto-align tabs. AutoScript scripts connect to the port of the application they are meant for; setting
optics.optical_mode to the other mode raises an error that names the other application. Closing the window stops the
application and its servers. On a Mac, make_mac_apps.command builds "TEM Twin 3.app" and "STEM Twin 3.app".

Needs: pip install pywebview
"""

import argparse
import logging
import os
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path

MODES = {
    "tem": dict(title="TEM Twin 3", port=7524, link=8777, workbench=8780),
    "stem": dict(title="STEM Twin 3", port=7525, link=8778, workbench=8781),
}
HERE = Path(__file__).resolve().parent
ICONS = HERE / "web" / "icons"


def _busy(port, host="127.0.0.1"):
    with socket.socket() as s:
        s.settimeout(0.3)
        return s.connect_ex((host, port)) == 0


def _wait(port, timeout=40.0, host="127.0.0.1"):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if _busy(port, host):
            return True
        time.sleep(0.2)
    return False


def _mac_identity(title, icon):
    """Menu-bar name and Dock icon of the Python process (the .app launcher runs Python, which would show 'Python')."""
    if sys.platform != "darwin":
        return lambda: None
    try:
        from Foundation import NSBundle
        info = NSBundle.mainBundle().localizedInfoDictionary() or NSBundle.mainBundle().infoDictionary()
        if info is not None:
            info["CFBundleName"] = title
    except Exception:
        pass

    def set_icon():
        try:
            from AppKit import NSApplication, NSImage
            from PyObjCTools import AppHelper
            img = NSImage.alloc().initWithContentsOfFile_(str(icon))
            if img is not None:
                AppHelper.callAfter(NSApplication.sharedApplication().setApplicationIconImage_, img)
        except Exception:
            pass
    return set_icon


class Api:
    """Called from the twin page (window.pywebview.api)."""

    def __init__(self, cfg):
        self.cfg, self.wb_window = cfg, None

    def open_workbench(self):
        import webview
        url = "http://%s:%d/" % (self.cfg.get("web_host", "127.0.0.1"), self.cfg["workbench"])
        try:
            if self.wb_window is not None:
                self.wb_window.show()
                return
        except Exception:
            pass
        self.wb_window = webview.create_window(self.cfg["title"] + " · Python workbench", url, width=1400, height=950,
                                               min_size=(900, 600), text_select=True)
        try:
            self.wb_window.events.closed += lambda: setattr(self, "wb_window", None)
        except Exception:
            pass


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m tem_twin3.app", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mode", choices=sorted(MODES), default="tem")
    ap.add_argument("--port", type=int, help="AutoScript server port (TEM 7524, STEM 7525)")
    ap.add_argument("--link-port", type=int, help="WebSocket port between the server and the window (TEM 8777, STEM 8778)")
    ap.add_argument("--workbench-port", type=int, help="workbench port (TEM 8780, STEM 8781)")
    ap.add_argument("--host", help="interface for AutoScript clients (0.0.0.0 for other computers; default from "
                    "twin_settings.yaml, server.host)")
    ap.add_argument("--web-host", help="interface for the workbench and twin WebSocket (default from "
                    "server.web_host; 0.0.0.0 exposes Python execution to the network)")
    ap.add_argument("--debug", action="store_true", help="web inspector in the window")
    a = ap.parse_args(argv)
    cfg = dict(MODES[a.mode])
    for k, v in (("port", a.port), ("link", a.link_port), ("workbench", a.workbench_port)):
        if v:
            cfg[k] = v
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s", datefmt="%H:%M:%S")
    log = logging.getLogger("tem_twin.app")

    try:
        import webview
    except ImportError:
        sys.exit("The desktop application needs pywebview:  %s -m pip install pywebview" % sys.executable)

    icon = ICONS / ("%s.icns" % a.mode if sys.platform == "darwin" else "%s.png" % a.mode)
    set_icon = _mac_identity(cfg["title"], icon)
    from . import __main__ as twin, settings
    srv = settings.get()["server"]
    a.host = a.host or srv["host"]
    a.web_host = a.web_host or srv["web_host"]
    cfg["web_host"] = twin._connect_host(a.web_host)
    listeners = [
        (cfg["port"], twin._connect_host(a.host)),
        (cfg["link"], cfg["web_host"]),
        (cfg["workbench"], cfg["web_host"]),
    ]
    busy = [port for port, host in listeners if _busy(port, host)]
    if busy:
        msg = ("%s is already running, or another program uses port %s. Close the other %s window (or the twin started "
               "with start_twin3.command) and open %s again." % (cfg["title"], ", ".join(map(str, busy)), cfg["title"], cfg["title"]))
        log.error(msg)
        webview.create_window(cfg["title"], html="<body style='font:15px -apple-system,Segoe UI,sans-serif;padding:24px;"
                              "background:#15181d;color:#e6e9ee'><h3>%s</h3><p>%s</p></body>" % (cfg["title"], msg),
                              width=560, height=240)
        webview.start(set_icon)
        return

    args = ["--no-browser", "--mode", a.mode, "--host", a.host, "--port", str(cfg["port"]),
            "--web-host", a.web_host, "--link-port", str(cfg["link"]), "--workbench-port", str(cfg["workbench"])]
    threading.Thread(target=twin.main, args=(args,), daemon=True, name="twin-server").start()
    if not _wait(cfg["workbench"], host=cfg["web_host"]):
        log.error("The twin server did not start (port %d); see the log above.", cfg["workbench"])
    url = "http://%s:%d/twin?mode=%s&link=%d" % (cfg["web_host"], cfg["workbench"], a.mode, cfg["link"])
    log.info("%s: AutoScript %s:%d, workbench http://%s:%d/", cfg["title"], twin._connect_host(a.host),
             cfg["port"], cfg["web_host"], cfg["workbench"])

    api = Api(cfg)
    try:
        webview.settings["ALLOW_DOWNLOADS"] = True                # Save .msa / TIFF / CSV from the page
        webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
    except Exception:
        pass
    win = webview.create_window(cfg["title"], url, js_api=api, width=1500, height=1000, min_size=(1100, 700),
                                text_select=True, background_color="#15181d")
    menu = []
    try:
        from webview.menu import Menu, MenuAction, MenuSeparator
        menu = [Menu(cfg["title"].split()[0], [
            MenuAction("Python workbench", api.open_workbench),
            MenuAction("Open the twin in the web browser", lambda: webbrowser.open(url)),
            MenuSeparator(),
            MenuAction("Reload the twin page", lambda: win.load_url(url)),
        ])]
    except Exception:
        pass
    store = Path.home() / (("Library/Application Support" if sys.platform == "darwin" else ".local/share")) / "TEM twin 3" / a.mode
    store.mkdir(parents=True, exist_ok=True)
    kw = dict(debug=a.debug, private_mode=False, storage_path=str(store))
    if menu:
        kw["menu"] = menu
    if sys.platform != "darwin" and (ICONS / ("%s.png" % a.mode)).is_file():
        kw["icon"] = str(ICONS / ("%s.png" % a.mode))
    if "cv2" in os.environ.get("QT_QPA_PLATFORM_PLUGIN_PATH", ""):   # opencv points Qt at its own plugins (Linux Qt GUI)
        os.environ.pop("QT_QPA_PLATFORM_PLUGIN_PATH")
    try:
        webview.start(set_icon, **kw)
    except TypeError:                                            # older pywebview without menu / icon arguments
        kw.pop("menu", None), kw.pop("icon", None)
        webview.start(set_icon, **kw)
    log.info("%s closed", cfg["title"])
    os._exit(0)                                                  # stops the AutoScript server and the workbench


if __name__ == "__main__":
    main()
