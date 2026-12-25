"""Which processes are MiniSkydive itself: its own windows are never the "current window"."""
from __future__ import annotations

import os
import subprocess
import sys


def own_process_ids() -> set[int]:
    """This process and its ancestors (the desktop app starts the brain as a child process).

    Only ancestors that belong to MiniSkydive count: a terminal that started it is a normal app.
    """
    pids = {os.getpid()}
    try:
        if sys.platform == "win32":
            chain = _windows_ancestors()
        else:
            chain = _posix_ancestors()
    except Exception:
        chain = []
    for pid, name in chain:
        low = name.lower()
        if "skydive" in low or "python" in low:
            pids.add(pid)
        else:
            break
    return pids


def _posix_ancestors() -> list[tuple[int, str]]:
    out: list[tuple[int, str]] = []
    pid = os.getppid()
    while pid > 1 and len(out) < 8:
        res = subprocess.run(["ps", "-o", "ppid=,comm=", "-p", str(pid)], capture_output=True, text=True, timeout=2)
        parts = res.stdout.strip().split(None, 1)
        if len(parts) != 2:
            break
        out.append((pid, os.path.basename(parts[1])))
        pid = int(parts[0])
    return out


def _windows_ancestors() -> list[tuple[int, str]]:
    import ctypes
    from ctypes import wintypes

    class Entry(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", wintypes.LONG),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * 260),
        ]

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    k32.Process32FirstW.argtypes = k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(Entry)]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    snap = k32.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
    procs: dict[int, tuple[int, str]] = {}
    try:
        e = Entry()
        e.dwSize = ctypes.sizeof(Entry)
        ok = k32.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            procs[int(e.th32ProcessID)] = (int(e.th32ParentProcessID), e.szExeFile)
            ok = k32.Process32NextW(snap, ctypes.byref(e))
    finally:
        k32.CloseHandle(snap)
    out: list[tuple[int, str]] = []
    pid = procs.get(os.getpid(), (0, ""))[0]
    while pid in procs and len(out) < 8:
        parent, name = procs[pid]
        out.append((pid, name))
        pid = parent
    return out
