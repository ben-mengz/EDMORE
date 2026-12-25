"""Start both digital twins from this checkout (no app), run the cookbook's examples against them, and check the results.

    python scripts/check_twins_from_source.py [--keep] [--no-start [--app-data DIR]] [--out DIR]

Needs a Python 3.12 with desktop/runtime/requirements.in (the TEM examples use openscript from vendor/talos-twin);
the app's own Python has all of it. The TEM twin runs on the Python engine, as in the app. Works on Windows, macOS and
Linux.

--no-start uses twins that are already running (for example the app's, on the default ports) instead of starting them.
It then copies the cookbook's two Workbench functions into the app's data folder (workbench/tem, workbench/sem; a file
of yours with the same name is kept) and reloads the Workbenches. --app-data names that folder if it is not the default
(macOS ~/Library/Application Support/EDMORE Desktop, Windows %APPDATA%\\EDMORE Desktop, or "Microscopy Hackathon 3" if you had that app).
The run uses the default ports, so quit the app first unless you pass --no-start.

What it checks (each line prints PASS or FAIL):
  - every port listens: TEM OpenScript 7524, Workbench 8780, MCP 8000; SEM EM API 8300, page 8310, Workbench 8320, MCP 8001
  - recipe 1: tem_first_image.py and sem_first_image.py run and save their pictures; the SEM focus sweep peaks at the
    twin's true focus (the calibrated SEM twin must start in focus)
  - recipe 2: mcp_tour.py runs, the servers list 22 (TEM) and 15 (SEM) tools, the SEM autofocus brings the WD closer to
    the true focus; the TEM server runs the cookbook's Workbench function
  - recipe 5: the cookbook's SEM focus sweep, run in the SEM Workbench, finds the true focus
  - the SEM twin is calibrated (AP_WIDTH x AP_MAG = 1003 mm, as on the real GeminiSEM)
"""
import argparse
import asyncio
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEM_DIR, SEM_DIR = ROOT / "vendor" / "talos-twin", ROOT / "vendor" / "sem-twin"
EXAMPLES = ROOT / "docs" / "cookbook" / "examples"
LAUNCHER = ROOT / "desktop" / "runtime" / "twin_mcp.py"
PORTS = {"TEM OpenScript": 7524, "TEM Workbench": 8780, "TEM MCP": 8000,
         "SEM EM API": 8300, "SEM page": 8310, "SEM Workbench": 8320, "SEM MCP": 8001}
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS  " if ok else "FAIL  ") + name + (": " + str(detail) if detail else ""), flush=True)
    return ok


def listening(port):
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def wait_for(log, text, proc, seconds=180):
    t0 = time.time()
    while time.time() - t0 < seconds:
        body = log.read_text(encoding="utf-8", errors="replace") if log.exists() else ""
        if text in body:
            return True
        if proc.poll() is not None:
            print(body[-3000:])
            return False
        time.sleep(1)
    return False


def start(out, env):
    procs = []
    flags = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {}

    def launch(args, cwd, log):
        f = open(out / log, "w", encoding="utf-8")
        p = subprocess.Popen([sys.executable, *args], cwd=cwd, stdout=f, stderr=subprocess.STDOUT,
                             env={**env, "PYTHONPATH": str(cwd)}, **flags)
        procs.append(p)
        return p

    busy = [n for n, p in PORTS.items() if listening(p)]
    if busy:
        raise SystemExit("Ports in use (%s): quit the app or the other twins first, or pass --no-start." % ", ".join(busy))
    sem = launch(["-m", "sem_twin", "--no-browser", "--api-port", "8300", "--page-port", "8310", "--workbench-port", "8320"],
                 SEM_DIR, "sem.log")
    tem = launch(["-m", "tem_twin3", "--engine", "python", "--port", "7524", "--workbench-port", "8780"], TEM_DIR, "tem.log")
    if not check("SEM twin starts", wait_for(out / "sem.log", "twin ready", sem)):
        return procs
    if not check("TEM twin starts", wait_for(out / "tem.log", "Twin ready", tem)):
        return procs
    launch([str(LAUNCHER), "tem_twin3", "--", "--transport", "http", "--http-host", "127.0.0.1", "--http-port", "8000",
            "--openscript-host", "127.0.0.1", "--openscript-port", "7524", "--start-twin", "no"], TEM_DIR, "tem-mcp.log")
    launch([str(LAUNCHER), "sem_twin", "--", "--transport", "http", "--http-host", "127.0.0.1", "--http-port", "8001",
            "--host", "127.0.0.1", "--port", "8300", "--start-twin", "no"], SEM_DIR, "sem-mcp.log")
    t0 = time.time()
    while time.time() - t0 < 60 and not (listening(8000) and listening(8001)):
        time.sleep(1)
    return procs


def run_example(script, out, env, timeout=600):
    r = subprocess.run([sys.executable, str(EXAMPLES / script)], cwd=out, env=env, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=timeout)
    (out / (Path(script).stem + ".out.txt")).write_text(r.stdout + r.stderr, encoding="utf-8")
    check(script + " runs", r.returncode == 0, "" if r.returncode == 0 else (r.stderr or r.stdout)[-800:])
    return r.stdout


async def mcp_checks():
    from fastmcp import Client
    async with Client("http://127.0.0.1:8000/mcp") as tem, Client("http://127.0.0.1:8001/mcp") as sem:
        nt, ns = len(await tem.list_tools()), len(await sem.list_tools())
        check("TEM MCP lists 22 tools", nt == 22, nt)
        check("SEM MCP lists 15 tools", ns == 15, ns)
        truth = json.loads((await sem.call_tool("ground_truth", {})).content[0].text)
        check("SEM twin starts near focus", abs(truth["defocus_m"]) < 50e-6, "defocus %.1f um" % (truth["defocus_m"] * 1e6))
        await sem.call_tool("set_imaging", {"magnification": 20000})
        await sem.call_tool("set_imaging", {"focus_change_um": 40})
        before = json.loads((await sem.call_tool("ground_truth", {})).content[0].text)["defocus_m"]
        await sem.call_tool("auto_function", {"kind": "focus"})
        after = json.loads((await sem.call_tool("ground_truth", {})).content[0].text)["defocus_m"]
        check("SEM autofocus through MCP improves focus", abs(after) < abs(before) - 10e-6,
              "defocus %.1f -> %.1f um" % (before * 1e6, after * 1e6))
        r = await tem.call_tool("run_workbench_function", {"id": "tem_defocus_contrast.defocus_contrast",
                                                           "params": {"span_nm": 2000, "steps": 5}})
        text = r.content[0].text
        check("TEM MCP runs the cookbook Workbench function", "most_contrast_at_nm" in text, text[:160])


def sem_workbench_sweep():
    """Recipe 5: 30 um out of focus at 20 kx, run the cookbook focus sweep in the SEM Workbench, expect the true focus."""
    sys.path.insert(0, str(SEM_DIR))
    from sem_twin.client import EmApiCtrl

    def post(path, body):
        req = urllib.request.Request("http://127.0.0.1:8320" + path, json.dumps(body).encode(),
                                     {"Content-Type": "application/json", "Origin": "http://127.0.0.1:8320"})
        return json.load(urllib.request.urlopen(req, timeout=30))

    async def truth():
        from fastmcp import Client
        async with Client("http://127.0.0.1:8001/mcp") as sem:
            return json.loads((await sem.call_tool("ground_truth", {})).content[0].text)

    funcs = json.load(urllib.request.urlopen("http://127.0.0.1:8320/api/functions?reload=1", timeout=30))
    if not check("SEM Workbench lists the cookbook focus sweep", "sem_focus_sweep.focus_sweep" in json.dumps(funcs)):
        return
    sem = EmApiCtrl("127.0.0.1", 8300)
    sem.InitialiseRemoting()
    true_wd = asyncio.run(truth())["true_wd_m"]
    sem.Set("AP_MAG", 20000)
    sem.Set("AP_WD", true_wd + 30e-6)
    job = post("/api/run", {"id": "sem_focus_sweep.focus_sweep", "params": {"span_um": 100, "steps": 11}})["job"]
    t0, view = time.time(), {}
    while time.time() - t0 < 300:
        view = json.load(urllib.request.urlopen("http://127.0.0.1:8320/api/job?id=%s" % job, timeout=30))
        if view.get("state") not in ("running", "queued", None):
            break
        time.sleep(1)
    rows = {r.get("name"): r.get("value") for it in view.get("items", []) if it.get("type") == "table"
            for r in it.get("rows", [])} if view else {}
    best = rows.get("best_wd_mm")
    check("SEM Workbench focus sweep finds the true focus", best is not None and abs(best - true_wd * 1e3) <= 0.011,
          "best %s mm, true %.4f mm (state %s %s)" % (best, true_wd * 1e3, view.get("state"), view.get("error") or ""))


def default_app_data():
    if sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    elif os.name == "nt":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    folder, former = base / "EDMORE Desktop", base / "Microscopy Hackathon 3"    # as desktop/product.mjs
    return former if former.is_dir() and not folder.is_dir() else folder


def install_workbench_functions(app_data):
    """--no-start: the running twins read Workbench functions from the app's data folder, so put the cookbook's there."""
    if not app_data.is_dir():
        check("App data folder found", False, "%s (pass --app-data)" % app_data)
        return
    for twin, f in (("tem", "tem_defocus_contrast.py"), ("sem", "sem_focus_sweep.py")):
        dest, src = app_data / "workbench" / twin / f, EXAMPLES / "workbench" / f
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists() and dest.read_bytes() != src.read_bytes():
            print("Kept your own %s (it differs from the cookbook's)" % dest)
        elif not dest.exists():
            shutil.copy(src, dest)
            print("Copied %s" % dest)
    for port in (8780, 8320):                          # make both Workbenches read the folder again
        try:
            urllib.request.urlopen("http://127.0.0.1:%d/api/functions?reload=1" % port, timeout=30).read()
        except OSError as ex:
            print("Workbench on %d not reloaded: %s" % (port, ex))


def main():
    sys.stdout.reconfigure(errors="replace")   # Windows consoles in GBK and other code pages
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--no-start", action="store_true", help="use twins that are already running")
    ap.add_argument("--app-data", help="the app's data folder, with --no-start (default: the app's usual folder)")
    ap.add_argument("--keep", action="store_true", help="leave the twins running afterwards")
    ap.add_argument("--out", help="folder for pictures and logs (default: a new temporary folder)")
    a = ap.parse_args()
    out = Path(a.out or tempfile.mkdtemp(prefix="twin-check-")).resolve()
    out.mkdir(parents=True, exist_ok=True)
    wb = out / "workbench"
    for twin, f in (("tem", "tem_defocus_contrast.py"), ("sem", "sem_focus_sweep.py")):
        (wb / twin).mkdir(parents=True, exist_ok=True)
        shutil.copy(EXAMPLES / "workbench" / f, wb / twin / f)
    env = {**os.environ, "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8",
           "TEM_TWIN_PLUGINS": str(wb / "tem"), "SEM_TWIN_PLUGINS": str(wb / "sem"),
           "PYTHONPATH": os.pathsep.join([str(SEM_DIR), str(TEM_DIR), os.environ.get("PYTHONPATH", "")])}
    print("Output folder:", out)
    if a.no_start:
        install_workbench_functions(Path(a.app_data).expanduser() if a.app_data else default_app_data())
    procs = [] if a.no_start else start(out, env)
    try:
        for name, port in PORTS.items():
            check("%s listens on %d" % (name, port), listening(port))
        if not all(results):
            return 1
        sys.path.insert(0, str(SEM_DIR))
        from sem_twin.client import EmApiCtrl
        sem = EmApiCtrl("127.0.0.1", 8300)
        sem.InitialiseRemoting()
        start_mag = sem.Get("AP_MAG", 0)[1]
        sem.Set("AP_MAG", 20000)
        width = sem.Get("AP_WIDTH", 0)[1] * 20000
        check("SEM twin is calibrated (AP_WIDTH x AP_MAG = 1003 mm)", abs(width - 1.0034) < 0.01, "%.1f mm" % (width * 1e3))
        sem.Set("AP_MAG", start_mag)

        tem_out = run_example("tem_first_image.py", out, env)
        check("TEM first image saved", (out / "tem_first_image.png").exists(), tem_out.strip().splitlines()[-1:] or "")
        sem_out = run_example("sem_first_image.py", out, env)
        check("SEM first frame saved", (out / "sem_first_image.tif").exists())
        sweep = [l.split() for l in sem_out.splitlines() if l.strip() and l.split()[0].replace(".", "").isdigit()]
        if sweep:
            peak = max(sweep, key=lambda r: float(r[1]))[0]
            check("SEM focus sweep (recipe 1) peaks at the start WD", peak == sweep[len(sweep) // 2][0],
                  "peak at %s mm of %s" % (peak, [r[0] for r in sweep]))
        run_example("mcp_tour.py", out, env)
        check("MCP tour saved both SEM pictures",
              (out / "sem_before_autofocus.png").exists() and (out / "sem_after_autofocus.png").exists())
        asyncio.run(mcp_checks())
        sem_workbench_sweep()
    finally:
        if procs and not a.keep:
            for p in procs:
                p.terminate()
            for p in procs:
                try:
                    p.wait(10)
                except subprocess.TimeoutExpired:
                    p.kill()
    failed = results.count(False)
    print("\n%d checks, %d failed. Pictures and logs: %s" % (len(results), failed, out))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
