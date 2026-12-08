"""Read-only Windows process evidence without an elevated event-trace session."""
import ctypes as C
from ctypes import wintypes as W
import datetime
import json
from pathlib import Path
import threading
import time

from .file_identity import physical_path


def utc():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


class Entry(C.Structure):
    _fields_ = [("size", W.DWORD), ("usage", W.DWORD), ("pid", W.DWORD),
                ("heap", C.c_size_t), ("module", W.DWORD), ("threads", W.DWORD),
                ("parent", W.DWORD), ("priority", W.LONG), ("flags", W.DWORD),
                ("name", W.WCHAR * 260)]


K = C.WinDLL("kernel32", use_last_error=True)
for name, args, result in (
    ("CreateToolhelp32Snapshot", [W.DWORD, W.DWORD], W.HANDLE),
    ("Process32FirstW", [W.HANDLE, C.POINTER(Entry)], W.BOOL),
    ("Process32NextW", [W.HANDLE, C.POINTER(Entry)], W.BOOL),
    ("OpenProcess", [W.DWORD, W.BOOL, W.DWORD], W.HANDLE),
    ("CloseHandle", [W.HANDLE], W.BOOL),
    ("GetExitCodeProcess", [W.HANDLE, C.POINTER(W.DWORD)], W.BOOL),
    ("GetProcessTimes", [W.HANDLE, *([C.POINTER(C.c_ulonglong)] * 4)], W.BOOL),
    ("WaitForSingleObject", [W.HANDLE, W.DWORD], W.DWORD),
    ("GetShortPathNameW", [W.LPCWSTR, W.LPWSTR, W.DWORD], W.DWORD),
):
    function = getattr(K, name)
    function.argtypes, function.restype = args, result


def snapshot():
    handle = K.CreateToolhelp32Snapshot(2, 0)
    if handle == C.c_void_p(-1).value:
        raise C.WinError(C.get_last_error())
    try:
        item = Entry(size=C.sizeof(Entry))
        more = K.Process32FirstW(handle, C.byref(item))
        result = []
        while more:
            result.append({"pid": item.pid, "parentPid": item.parent, "name": item.name})
            more = K.Process32NextW(handle, C.byref(item))
        if C.get_last_error() != 18:
            raise C.WinError(C.get_last_error())
        return result
    finally:
        K.CloseHandle(handle)


def times(handle):
    values = [C.c_ulonglong() for _ in range(4)]
    if not K.GetProcessTimes(handle, *map(C.byref, values)):
        raise C.WinError(C.get_last_error())
    return values[0].value, values[1].value


def command_line(handle):
    # ProcessCommandLineInformation reads only processes for which the token has access.
    function = C.WinDLL("ntdll").NtQueryInformationProcess
    function.argtypes = [W.HANDLE, C.c_int, C.c_void_p, W.ULONG, C.POINTER(W.ULONG)]
    function.restype = W.LONG
    length = W.ULONG()
    function(handle, 60, None, 0, C.byref(length))
    if not length.value:
        return None
    buffer = C.create_string_buffer(length.value)
    if function(handle, 60, buffer, length, C.byref(length)) < 0:
        return None
    class Unicode(C.Structure):
        _fields_ = [("length", W.USHORT), ("maximum", W.USHORT), ("text", C.c_void_p)]
    value = Unicode.from_buffer(buffer)
    return C.wstring_at(value.text, value.length // 2)


def restart_manager_path(path):
    """RM's legacy file query rejects paths over MAX_PATH, even extended paths.

    Identity and evidence keep the physical long name. Only this legacy API
    receives an existing 8.3 alias when available; never treat an API error as
    proof that a file has no lockers.
    """
    path = str(physical_path(path, Path.cwd()))
    if len(path) >= 260:
        buffer = C.create_unicode_buffer(32768)
        extended = path if path.startswith('\\\\?\\') else '\\\\?\\UNC\\' + path[2:] if path.startswith('\\\\') else '\\\\?\\' + path
        size = K.GetShortPathNameW(extended, buffer, len(buffer))
        if 0 < size < len(buffer):
            short = buffer.value
            if short.startswith('\\\\?\\UNC\\'):
                short = '\\\\' + short[8:]
            elif short.startswith('\\\\?\\'):
                short = short[4:]
            if len(short) < 260:
                return short
    return path


def file_lockers(path):
    """Restart Manager query only; never request shutdown or restart."""
    class Unique(C.Structure):
        _fields_ = [("pid", W.DWORD), ("start", W.FILETIME)]
    class Info(C.Structure):
        _fields_ = [("process", Unique), ("app", W.WCHAR * 256), ("service", W.WCHAR * 64),
                    ("type", C.c_int), ("status", W.ULONG), ("session", W.DWORD), ("restartable", W.BOOL)]
    rm = C.WinDLL("rstrtmgr")
    session = W.DWORD()
    key = C.create_unicode_buffer(33)
    error = rm.RmStartSession(C.byref(session), 0, key)
    if error:
        return {"error": error}
    try:
        files = (W.LPCWSTR * 1)(restart_manager_path(path))
        error = rm.RmRegisterResources(session, 1, files, 0, None, 0, None)
        if error:
            return {"error": error}
        needed, count, reasons = W.UINT(), W.UINT(), W.DWORD()
        error = rm.RmGetList(session, C.byref(needed), C.byref(count), None, C.byref(reasons))
        for _ in range(4):
            if error != 234:
                break
            count.value = needed.value
            entries = (Info * count.value)()
            error = rm.RmGetList(session, C.byref(needed), C.byref(count), entries, C.byref(reasons))
        if error:
            return {"error": error}
        return {"error": 0, "lockers": [{"pid": x.process.pid, "app": x.app,
                "createdFileTime": (x.process.start.dwHighDateTime << 32) | x.process.start.dwLowDateTime}
                for x in (entries[:count.value] if count.value else [])]}
    finally:
        rm.RmEndSession(session)


class Trace:
    """Poll all machine PIDs; retained handles supply real exit codes and times.

    Shorter-than-snapshot processes can be missed. This is not an audit of the
    caller of TerminateProcess. Consumers must keep their own termination ledger.
    """
    names = {"unity.exe", "unitypackagemanager.exe", "unity.licensing.client.exe", "taskkill.exe"}

    def __init__(self, path, interval=0.01):
        self.path, self.interval = Path(path), interval
        self.stop = threading.Event()
        self.ready = threading.Event()
        self.failure = None

    def __enter__(self):
        self.worker = threading.Thread(target=self._run, daemon=True)
        self.worker.start()
        self.ready.wait(10)
        if self.failure:
            raise self.failure
        if not self.ready.is_set():
            raise RuntimeError("Process observer did not start")
        return self

    def _run(self):
        entries = {}
        max_gap, samples, previous = 0, 0, time.monotonic()
        try:
            with self.path.open("x", encoding="utf-8", buffering=1) as output:
                def write(**value):
                    output.write(json.dumps({"utc": utc(), **value}) + "\n")
                write(kind="traceStart", source="Toolhelp32 + retained handles", interval=self.interval,
                      limitation="Processes between snapshots and external termination callers are not observable")
                while True:
                    now = time.monotonic()
                    max_gap = max(max_gap, now - previous)
                    previous, samples = now, samples + 1
                    for item in snapshot():
                        if item["name"].lower() not in self.names or item["pid"] in entries:
                            continue
                        handle = K.OpenProcess(0x101000, False, item["pid"])
                        if not handle:
                            write(kind="openFailed", error=C.get_last_error(), **item)
                            continue
                        created, _ = times(handle)
                        entries[item["pid"]] = [handle, False]
                        write(kind="processStart", createdFileTime=created,
                              commandLine=command_line(handle), **item)
                    self.ready.set()
                    for pid, entry in entries.items():
                        if not entry[1] and K.WaitForSingleObject(entry[0], 0) == 0:
                            code = W.DWORD()
                            if not K.GetExitCodeProcess(entry[0], C.byref(code)):
                                raise C.WinError(C.get_last_error())
                            created, exited = times(entry[0])
                            write(kind="processStop", pid=pid, exitCode=code.value,
                                  createdFileTime=created, exitedFileTime=exited)
                            entry[1] = True
                    if self.stop.wait(self.interval):
                        write(kind="traceStop", samples=samples, maximumSnapshotGapSeconds=max_gap,
                              stillRunning=[pid for pid, (_, exited) in entries.items() if not exited])
                        break
        except Exception as error:
            self.failure = error
            self.ready.set()
        finally:
            for handle, _ in entries.values():
                K.CloseHandle(handle)

    def __exit__(self, *_):
        self.stop.set()
        self.worker.join(15)
        if self.worker.is_alive():
            raise RuntimeError("Process observer did not stop")
        if self.failure:
            raise self.failure
