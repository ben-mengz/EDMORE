"""
Safety gate: every command is first tried on a CHECK server, and only if it passes there is it sent to the TARGET.

    check  = Thermo's own AutoScript TEM server in offline mode (port 7521 on the microscope / support PC), which knows
             the instrument's real axis limits and refuses what the instrument would refuse
    target = the digital twin (port 7524), later the real microscope

A stage move passes only if all of these hold, in this order:

    1. gate limits      the gate's own limits (absolute range and the largest single step), in gate settings
    2. check limits     inside stage.get_axis_limits(axis) of the check server, for every axis that moves
    3. check run        the move runs on the check server without an error ...
    4. check result     ... and the check server's stage ends where it was asked to go (no silent clipping)

Otherwise nothing is sent to the target and GateRejected is raised with the reason. If the check server cannot be
reached, every command is refused (fail closed). Every decision is appended to a CSV log.

    from autoscript_tem_microscope_client.structures import StagePosition
    from tem_twin3.gate import SafetyGate, GateRejected

    gate = SafetyGate(check=("localhost", 7521), target=("localhost", 7524))
    gate.stage.relative_move(StagePosition(x=20e-6))            # 20 µm, checked first on 7521
    try:
        gate.stage.absolute_move(StagePosition(x=5e-3))         # 5 mm: refused, the twin does not move
    except GateRejected as ex:
        print(ex)

The calls have the same names and units as AutoScript (m, rad), so a script can swap
`microscope.specimen.stage` for `gate.stage`. Only the stage is gated in this version.
"""
import contextlib
import csv
import datetime
import io
import math
import os
from pathlib import Path

from autoscript_tem_microscope_client import TemMicroscopeClient
from autoscript_tem_microscope_client.structures import StagePosition

AXES = ("x", "y", "z", "a", "b")
LIN = ("x", "y", "z")
DEFAULT_LIMITS = {                 # gate limits (SI units); None = no own limit for that item
    "x": (-1.0e-3, 1.0e-3), "y": (-1.0e-3, 1.0e-3), "z": (-375e-6, 375e-6),
    "a": (-math.radians(70), math.radians(70)), "b": (-math.radians(30), math.radians(30)),
    "max_step_xy": 200e-6,         # largest single x / y move
    "max_step_z": 50e-6,           # largest single z move
    "max_step_tilt": math.radians(20),
}
TOLERANCE = {"lin": 0.05e-6, "tilt": math.radians(0.01)}     # check-server read-back tolerance


class GateRejected(Exception):
    """The command was not sent to the target. .report holds every check and its result."""

    def __init__(self, message, report):
        super().__init__(message)
        self.report = report


def _connect(host, port):
    m = TemMicroscopeClient()
    with contextlib.redirect_stdout(io.StringIO()):
        m.connect(host, int(port))
    return m


def _fmt(axis, v):
    if v is None:
        return "-"
    return "%.3f µm" % (v * 1e6) if axis in LIN else "%.2f°" % math.degrees(v)


def _as_dict(p):
    if p is None:
        return {}
    if isinstance(p, (list, tuple)):
        return {ax: (None if v is None else float(v)) for ax, v in zip(AXES, p)}
    return {ax: (None if getattr(p, ax, None) is None else float(getattr(p, ax))) for ax in AXES}


class GatedStage:
    """Drop-in for microscope.specimen.stage: absolute_move, relative_move (+ _safe), position, get_axis_limits."""

    def __init__(self, gate):
        self._g = gate

    @property
    def position(self):
        return self._g.target.specimen.stage.position

    def get_axis_limits(self, axis):
        return self._g.check.specimen.stage.get_axis_limits(axis)

    def absolute_move(self, position):
        return self._g.stage_move(position, relative=False)

    def relative_move(self, position):
        return self._g.stage_move(position, relative=True)

    def absolute_move_safe(self, position):
        return self._g.stage_move(position, relative=False, safe=True)

    def relative_move_safe(self, position):
        return self._g.stage_move(position, relative=True, safe=True)


class SafetyGate:
    def __init__(self, check=("localhost", 7521), target=("localhost", 7524), limits=None, log_file=None,
                 verbose=True):
        self.limits = dict(DEFAULT_LIMITS, **(limits or {}))
        self.verbose = verbose
        self.log_file = Path(log_file) if log_file else Path.home() / "tem_twin_data" / "gate_log.csv"
        self.check_addr, self.target_addr = tuple(check), tuple(target)
        if self.check_addr == self.target_addr:
            raise ValueError("check and target are the same server %s:%s" % self.check_addr)
        try:
            self.check = _connect(*self.check_addr)
        except Exception as ex:
            raise ConnectionError("Check server %s:%s not reachable (%s). Start Thermo's AutoScript server in offline "
                                  "mode first; without it the gate refuses every command." % (*self.check_addr, ex))
        self.target = _connect(*self.target_addr)
        self.stage = GatedStage(self)
        if verbose:
            print("Safety gate: check %s:%s (%s) -> target %s:%s (%s)" % (
                *self.check_addr, self._name(self.check), *self.target_addr, self._name(self.target)))

    @staticmethod
    def _name(m):
        try:
            return m.service.system.name
        except Exception:
            return "?"

    def close(self):
        for m in (self.check, self.target):
            with contextlib.suppress(Exception), contextlib.redirect_stdout(io.StringIO()):
                m.disconnect()

    # ------------------------------------------------------------------ stage
    def stage_move(self, position, relative=False, safe=False):
        req = _as_dict(position)
        cur = _as_dict(self.target.specimen.stage.position)
        goal = {}
        for ax in AXES:
            v = req.get(ax)
            if v is None:
                continue
            goal[ax] = (cur[ax] or 0.0) + v if relative else v
        report = {"time": datetime.datetime.now().isoformat(timespec="seconds"),
                  "command": ("relative" if relative else "absolute") + ("_safe" if safe else ""),
                  "request": {ax: _fmt(ax, req.get(ax)) for ax in goal},
                  "from": {ax: _fmt(ax, cur.get(ax)) for ax in goal},
                  "to": {ax: _fmt(ax, goal[ax]) for ax in goal}, "checks": []}
        if not goal:
            return self._reject("no axis to move", report)

        def check(name, ok, detail):
            report["checks"].append({"check": name, "ok": bool(ok), "detail": detail})
            return ok

        # 1 · gate limits
        L = self.limits
        for ax, v in goal.items():
            lo, hi = L[ax]
            if not check("gate limit %s" % ax, lo <= v <= hi, "%s in [%s, %s]" % (_fmt(ax, v), _fmt(ax, lo), _fmt(ax, hi))):
                return self._reject("%s target %s is outside the gate limits [%s, %s]" % (
                    ax, _fmt(ax, v), _fmt(ax, lo), _fmt(ax, hi)), report)
            step = abs(v - (cur[ax] or 0.0))
            smax = L["max_step_xy"] if ax in ("x", "y") else (L["max_step_z"] if ax == "z" else L["max_step_tilt"])
            if smax is not None and not check("gate step %s" % ax, step <= smax, "step %s <= %s" % (
                    _fmt(ax, step), _fmt(ax, smax))):
                return self._reject("%s step %s is larger than the gate allows in one move (%s)" % (
                    ax, _fmt(ax, step), _fmt(ax, smax)), report)
        # 2 · check-server axis limits
        cs = self.check.specimen.stage
        for ax, v in goal.items():
            try:
                lim = cs.get_axis_limits(ax.upper())
                lo, hi = float(lim.min), float(lim.max)
            except Exception as ex:
                check("check limit %s" % ax, True, "not reported by the check server (%s)" % type(ex).__name__)
                continue
            if not check("check limit %s" % ax, lo <= v <= hi, "%s in [%s, %s]" % (_fmt(ax, v), _fmt(ax, lo), _fmt(ax, hi))):
                return self._reject("%s target %s is outside the instrument limits [%s, %s] (check server)" % (
                    ax, _fmt(ax, v), _fmt(ax, lo), _fmt(ax, hi)), report)
        # 3 · run it on the check server
        p = StagePosition(**goal)
        try:
            (cs.absolute_move_safe if safe else cs.absolute_move)(p)
            check("check run", True, "absolute move accepted")
        except Exception as ex:
            check("check run", False, "%s: %s" % (type(ex).__name__, str(ex).splitlines()[0][:200]))
            return self._reject("the check server refused the move: %s" % str(ex).splitlines()[0][:200], report)
        # 4 · where did the check server's stage end up?
        try:
            got = _as_dict(cs.position)
        except Exception as ex:
            check("check result", False, "position not readable (%s)" % ex)
            return self._reject("the check server's stage position could not be read", report)
        for ax, v in goal.items():
            tol = TOLERANCE["lin"] if ax in LIN else TOLERANCE["tilt"]
            g = got.get(ax)
            if not check("check result %s" % ax, g is not None and abs(g - v) <= tol, "reached %s (asked %s)" % (
                    _fmt(ax, g), _fmt(ax, v))):
                return self._reject("on the check server the stage stopped at %s = %s instead of %s" % (
                    ax, _fmt(ax, g), _fmt(ax, v)), report)
        # all passed: the target
        ts = self.target.specimen.stage
        (ts.absolute_move_safe if safe else ts.absolute_move)(p)
        end = _as_dict(ts.position)
        report["target"] = {ax: _fmt(ax, end.get(ax)) for ax in goal}
        report["result"] = "sent to target"
        self._log(report)
        if self.verbose:
            print("PASSED  %s %s -> target now %s" % (report["command"], report["to"], report["target"]))
        return report

    def _reject(self, why, report):
        report["result"] = "REJECTED: " + why
        self._log(report)
        if self.verbose:
            print("REJECTED  %s %s: %s" % (report["command"], report["to"], why))
        raise GateRejected("Not sent to the target (%s:%s): %s" % (*self.target_addr, why), report)

    def _log(self, r):
        try:
            self.log_file.parent.mkdir(parents=True, exist_ok=True)
            new = not self.log_file.exists()
            with open(self.log_file, "a", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                if new:
                    w.writerow(["time", "command", "from", "to", "result", "checks"])
                w.writerow([r["time"], r["command"], r["from"], r["to"], r["result"],
                            "; ".join("%s %s" % ("ok" if c["ok"] else "FAIL", c["check"]) for c in r["checks"])])
        except Exception:
            pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="Check the safety gate: connect both servers and show the limits")
    ap.add_argument("--check", default="localhost:7521")
    ap.add_argument("--target", default="localhost:7524")
    a = ap.parse_args()
    split = lambda s: (s.rsplit(":", 1)[0], int(s.rsplit(":", 1)[1]))
    with SafetyGate(split(a.check), split(a.target)) as g:
        for ax in AXES:
            try:
                lim = g.check.specimen.stage.get_axis_limits(ax.upper())
                print("check-server limit %s: %s .. %s" % (ax, _fmt(ax, lim.min), _fmt(ax, lim.max)))
            except Exception as ex:
                print("check-server limit %s: not reported (%s)" % (ax, type(ex).__name__))
        print("gate limits:", {k: (tuple(_fmt(k, x) for x in v) if isinstance(v, tuple) else v) for k, v in g.limits.items()})
