"""
Drop-in replacement for the SmartSEM Remote API COM control, talking to the twin.

On the microscope PC:                                   With the twin:

    import win32com.client                              from sem_twin.client import Dispatch
    sem = win32com.client.Dispatch("CZ.EMApiCtrl.1")    sem = Dispatch("CZ.EMApiCtrl.1")     # localhost:8300
    sem.InitialiseRemoting()                            sem.InitialiseRemoting()
    sem.Get("AP_MAG", 0)[1]                             sem.Get("AP_MAG", 0)[1]

Everything after the Dispatch line is the same script.  Return values have the shapes win32com gives:
Get / Set -> (code, value), GetStagePosition -> (code, x, y, z, t, r, m), Execute / Grab / MoveStage -> code.
pythoncom VARIANT arguments (Set("AP_WD", VARIANT(pythoncom.VT_R4, 0.005))) are accepted.

To run a script unchanged on either machine:

    from sem_twin.client import connect
    sem = connect()          # the real control when it is registered (microscope PC), else the twin
"""

import itertools
import json
import os
import socket
import threading

DEFAULT_HOST = os.environ.get("SEM_TWIN_HOST", "127.0.0.1")
DEFAULT_PORT = int(os.environ.get("SEM_TWIN_PORT", "8300"))


def _plain(v):
    """pythoncom VARIANT -> its value; everything else as is."""
    if hasattr(v, "varianttype") and hasattr(v, "value"):
        return v.value
    if hasattr(v, "item") and not isinstance(v, (str, bytes)):
        try:
            return v.item()
        except Exception:
            return v
    return v


def _tuple(v):
    return tuple(_tuple(x) for x in v) if isinstance(v, list) else v


class TwinConnectionError(ConnectionError):
    pass


class EmApiCtrl:
    """Proxy object with the methods of CZ.EMApiCtrl.1."""

    def __init__(self, host=DEFAULT_HOST, port=DEFAULT_PORT, timeout=120.0):
        self._addr = (host, int(port))
        self._timeout = timeout
        self._sock = None
        self._file = None
        self._ids = itertools.count(1)
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ transport
    def _connect(self):
        try:
            self._sock = socket.create_connection(self._addr, timeout=self._timeout)
        except OSError as ex:
            raise TwinConnectionError("SEM twin not reachable at %s:%d (start it with: python -m sem_twin) - %s"
                                      % (self._addr + (ex,))) from None
        self._sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self._file = self._sock.makefile("rwb")

    def _call(self, method, *args):
        with self._lock:
            if self._file is None:
                self._connect()
            rid = next(self._ids)
            msg = json.dumps({"id": rid, "method": method, "args": [_plain(a) for a in args]}) + "\n"
            try:
                self._file.write(msg.encode())
                self._file.flush()
                line = self._file.readline()
            except OSError:
                self.close()
                raise
            if not line:
                self.close()
                raise TwinConnectionError("the SEM twin closed the connection")
            res = json.loads(line)
        if "error" in res:
            raise RuntimeError(res["error"])
        return _tuple(res["result"])

    def close(self):
        for o in (self._file, self._sock):
            try:
                o and o.close()
            except OSError:
                pass
        self._file = self._sock = None

    # ------------------------------------------------------------------ SmartSEM Remote API
    def InitialiseRemoting(self):
        return self._call("InitialiseRemoting")

    def ClosingControl(self):
        try:
            return self._call("ClosingControl")
        finally:
            self.close()

    def Get(self, name, value=0):
        return self._call("Get", name, value)

    def Set(self, name, value):
        return self._call("Set", name, value)

    def GetValue(self, name):
        return self._call("GetValue", name)

    def SetValue(self, name, value):
        return self._call("SetValue", name, value)

    def GetState(self, name):
        return self._call("GetState", name)

    def SetState(self, name, value):
        return self._call("SetState", name, value)

    def Execute(self, command):
        return self._call("Execute", command)

    def Grab(self, x, y, width, height, reduction, filename):
        return self._call("Grab", x, y, width, height, reduction, os.path.abspath(filename))

    def GetStagePosition(self):
        return self._call("GetStagePosition")

    def MoveStage(self, x, y, z, t, r, m=0.0):
        return self._call("MoveStage", x, y, z, t, r, m)

    def GetLimits(self, name):
        return self._call("GetLimits", name)

    # ------------------------------------------------------------------ twin only (not on the microscope)
    def TwinTruth(self):
        return self._call("TwinTruth")

    def TwinLastTruth(self, fields=None):
        return self._call("TwinLastTruth", fields)

    def TwinProbe(self, defocus_m=(0.0,)):
        return self._call("TwinProbe", list(defocus_m))

    def TwinColumn(self, settings=None):
        """Probe-forming column (emtwin): present state, or {"kv", "aperture", "high_current", "condenser" |
        "current_A", "wd_mm", "defocus_nm", "astig_nm"} without changing the twin."""
        return self._call("TwinColumn", settings)

    def TwinRandomize(self, seed=None):
        return self._call("TwinRandomize", seed)

    def TwinSet(self, key, value):
        return self._call("TwinSet", key, value)

    def TwinStatus(self):
        return self._call("TwinStatus")

    def TwinAcquire(self, width=512):
        return self._call("TwinAcquire", width)

    def TwinSaveState(self):
        return self._call("TwinSaveState")

    # external scan: the twin's stand-in for the NI card (see sem_twin.extscan)
    def TwinDaqScan(self, volts, rate, inputs=("ai0", "ai1")):
        """One frame: `volts` is an array (2, N) of y and x voltages, `rate` in samples per second.
        Returns a float32 array (len(inputs), N) of the analog-input samples in volts."""
        import base64

        import numpy as np
        blob = base64.b64encode(np.ascontiguousarray(volts, dtype=np.float32).tobytes()).decode()
        res = self._call("TwinDaqScan", blob, float(rate), list(inputs))
        return np.frombuffer(base64.b64decode(res["data_b64"]), dtype=np.float32).reshape(res["shape"])

    def TwinDaqBlanker(self, blanked):
        return self._call("TwinDaqBlanker", bool(blanked))

    def TwinDaqPark(self, y_volt, x_volt):
        return self._call("TwinDaqPark", float(y_volt), float(x_volt))

    def TwinExtScan(self, action="status", params=None):
        return self._call("TwinExtScan", action, params)


def Dispatch(progid="CZ.EMApiCtrl.1", host=None, port=None):
    """Same call as win32com.client.Dispatch, returns the twin's control."""
    return EmApiCtrl(host or DEFAULT_HOST, port or DEFAULT_PORT)


def connect(prefer="twin", host=None, port=None):
    """The twin's control. The Microscopy Hackathon app has the digital twin only: it never opens SmartSEM."""
    if prefer == "microscope":
        raise RuntimeError("this app has only the digital twin")
    return Dispatch(host=host, port=port)
