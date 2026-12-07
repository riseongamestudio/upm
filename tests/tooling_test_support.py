"""Compare checkout semantics without observing Git's private storage layout."""
import os
from pathlib import Path
import sys

from riseon.git_process import run_git
from riseon.user_state import PROFILES

WINDOWS = sys.platform == "win32"
PATHS_DIRECTORY = Path("/etc/paths.d")


def checkout_snapshot(root):
    root = Path(root)
    files = {}
    for folder, directories, leaves in os.walk(root, followlinks=False):
        directories[:] = sorted(name for name in directories if name != ".git")
        for name in sorted(directories + leaves):
            if name == ".git":
                continue
            path = Path(folder) / name
            relative = path.relative_to(root).as_posix()
            if path.is_symlink():
                files[relative] = ("symlink", os.readlink(path))
            elif path.is_file():
                files[relative] = ("file", path.read_bytes(), bool(path.stat().st_mode & 0o111))
            else:
                files[relative] = ("directory",)
    state = {}
    if (root / ".git").exists():
        for key, args in {
            "head": ("rev-parse", "--verify", "HEAD"),
            "head_ref": ("symbolic-ref", "-q", "HEAD"),
            "refs": ("for-each-ref", "--format=%(refname) %(objectname) %(symref)"),
            "index": ("ls-files", "--stage", "-v", "-z"),
            "status": ("status", "--porcelain=v1", "--ignored", "--untracked-files=all", "-z"),
        }.items():
            result = run_git(*args, root=root, capture_output=True, timeout=30)
            if key not in {"head", "head_ref"}:
                result.check_returncode()
            state[key] = (result.returncode, result.stdout)
    return {"git": state, "files": files}


def registry_state(winreg, location):
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, location)
    except FileNotFoundError:
        return None
    state = {}
    with key:
        index = 0
        while True:
            try:
                name, value, kind = winreg.EnumValue(key, index)
            except OSError as error:
                if getattr(error, "winerror", None) != 259:
                    raise
                break
            state[name] = (value, kind)
            index += 1
        index = 0
        while True:
            try:
                name = winreg.EnumKey(key, index)
            except OSError as error:
                if getattr(error, "winerror", None) != 259:
                    raise
                break
            state[name + "\\"] = registry_state(winreg, location + "\\" + name)
            index += 1
    return state


def user_wide_state(*, unity=False):
    """Settings outside a tool's own directories that a CLI could persist."""
    state = {}
    if WINDOWS:
        import winreg
        locations = ["Environment", r"Software\Microsoft\SystemCertificates"]
        if unity:
            locations.append(r"Software\Unity Technologies")
        for location in locations:
            state["HKCU\\" + location] = registry_state(winreg, location)
    home = Path.home()
    names = (*PROFILES, ".gitconfig", ".config/git/config", ".nuget/NuGet/NuGet.Config",
             ".config/NuGet/NuGet.Config")
    if unity:
        names += (".config/unity3d/prefs", "Library/Preferences/com.unity3d.UnityEditor5.x.plist")
    for name in names:
        path = home / name
        state[name] = path.read_bytes() if path.is_file() else None
    for name in (".aspnet/https", ".dotnet/corefx/cryptography/x509stores"):
        directory = home / name
        state[name] = {p.relative_to(directory).as_posix(): p.read_bytes()
                       for p in directory.rglob("*") if p.is_file()} if directory.is_dir() else None
    if WINDOWS and os.environ.get("APPDATA"):
        path = Path(os.environ["APPDATA"]) / "NuGet/NuGet.Config"
        state["NuGet.Config"] = path.read_bytes() if path.is_file() else None
    paths = PATHS_DIRECTORY
    state[str(paths)] = {entry.name: entry.read_bytes() for entry in paths.iterdir()} if paths.is_dir() else None
    return state


def guard_user_wide_state(test, *, unity=False):
    # Opt into Unity only when the test actually launches it. Unrelated live
    # Editors refresh session/license/project state even while this suite is idle.
    before = user_wide_state(unity=unity)
    def compare():
        after = user_wide_state(unity=unity)
        changed = sorted(key for key in before.keys() | after.keys() if before.get(key) != after.get(key))
        # Registry values can contain credentials: report names, never contents.
        test.assertFalse(changed, "Tool changed user-wide settings: " + ", ".join(changed))
    test.addCleanup(compare)
