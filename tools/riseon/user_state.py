"""Remove only abandoned PATH entries emitted by the released analyzer runner."""
from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import platform
import re
import sys
import tempfile

PROFILES = (".profile", ".bash_profile", ".bash_login", ".bashrc", ".zprofile", ".zshrc", ".zshenv", ".config/fish/config.fish")


def abandoned_tools(value):
    # tempfile has always used eight lowercase/digit/underscore random characters.
    # Match direct children of this account's temp directory, never arbitrary homes.
    candidate = os.path.normcase(value)
    roots = {tempfile.gettempdir(), str(Path(tempfile.gettempdir()).resolve())}
    if sys.platform == "win32":
        roots.update(os.environ[k] for k in ("TEMP", "TMP") if os.environ.get(k))
        value = os.path.expandvars(value)
        candidate = os.path.normcase(value)
    for root in roots:
        prefix = os.path.normcase(str(Path(root))) + os.sep
        pattern = re.escape(prefix) + r"riseon-analyzers-[a-z0-9_]{8}" + re.escape(os.sep + "home" + os.sep + ".dotnet" + os.sep + "tools")
        if re.fullmatch(pattern, candidate) and not os.path.lexists(value):
            return True
    return False


def broadcast_environment():
    import ctypes
    from ctypes import wintypes
    send = ctypes.WinDLL("user32", use_last_error=True).SendMessageTimeoutW
    send.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPCWSTR,
                     wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t))
    send.restype = wintypes.LPARAM
    result = ctypes.c_size_t()
    if not send(0xffff, 0x001a, 0, "Environment", 2, 5000, ctypes.byref(result)):
        raise OSError("Could not broadcast the repaired user environment")


def clean_windows_path():
    import winreg
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE)
    except FileNotFoundError:
        return 0
    with key:
        try:
            original, kind = winreg.QueryValueEx(key, "Path")
        except FileNotFoundError:
            return 0
        if kind not in (winreg.REG_SZ, winreg.REG_EXPAND_SZ):
            return 0
        entries = original.split(";")
        kept = [entry for entry in entries if not abandoned_tools(entry)]
        count = len(entries) - len(kept)
        if count:
            winreg.SetValueEx(key, "Path", 0, kind, ";".join(kept))
            broadcast_environment()
        return count


def clean_profiles():
    count = 0
    for name in PROFILES:
        path = Path.home() / name
        if not path.is_file():
            continue
        before = path.read_bytes()
        kept = []
        for line in before.splitlines(keepends=True):
            # Only a complete SDK PATH append/prepend statement is owned here.
            match = re.fullmatch(rb'export PATH="(?:\$PATH:([^"\r\n]+)|([^"\r\n]+):\$PATH)"(?:\r?\n)?', line)
            value = os.fsdecode(match[1] or match[2]) if match else None
            if value is not None and abandoned_tools(value):
                count += 1
            else:
                kept.append(line)
        after = b"".join(kept)
        if before != after:
            path.write_bytes(after)
    return count


def cache_directory():
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local")) / "RiseOn/Cache"
    if sys.platform == "darwin":
        return Path.home() / "Library/Caches/RiseOn"
    return Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "riseon"


@contextmanager
def migration_lock(path):
    # OS locks are released even when a command is killed; no stale lock recovery.
    with path.open("a+b") as lock:
        lock.seek(0)
        if sys.platform == "win32":
            import msvcrt
            if not path.stat().st_size:
                lock.write(b"0")
                lock.flush()
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            yield
        finally:
            lock.seek(0)
            if sys.platform == "win32":
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(lock, fcntl.LOCK_UN)


def repair_legacy_path():
    machine = hashlib.sha256(platform.node().encode()).hexdigest()[:16]
    cache = cache_directory() / "migrations"
    marker = cache / ("analyzer-path-v1-" + machine + ".done")
    if marker.is_file():
        return
    cache.mkdir(parents=True, exist_ok=True)
    with migration_lock(marker.with_suffix(".lock")):
        if marker.is_file():
            return
        count = clean_windows_path() if sys.platform == "win32" else clean_profiles()
        marker.write_text(str(count), encoding="ascii")
        print(f"RiseOn: removed {count} abandoned analyzer PATH entries.", file=sys.stderr)
