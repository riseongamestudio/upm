"""Compare checkout semantics without observing Git's private storage layout."""
import os
from pathlib import Path
import sys

from riseon.git_process import run_git
from riseon.user_state import PROFILES
import json


def complete_batch_fixture(arguments):
    """Supply the batch protocol in existing consumer artifact/diagnostic doubles."""
    if "-riseonBatchPlan" not in arguments:
        return
    plan = json.loads(Path(arguments[arguments.index("-riseonBatchPlan") + 1]).read_bytes())
    results = []
    for index, operation in enumerate(plan["operations"]):
        row = dict(operation, ok=True)
        if operation["kind"] == "pack-probe":
            path = Path(plan["resultPath"] + "." + str(index) + ".probe.json")
            path.write_text('{"ok":true}', encoding="utf-8")
            row["resultPath"] = str(path)
        if operation["kind"] == "compile":
            row["assemblies"] = operation["expectedAssemblies"]
        results.append(row)
    Path(plan["resultPath"]).write_text(json.dumps(dict(ok=True, planId=plan["planId"], operations=results)), encoding="utf-8")

WINDOWS = sys.platform == "win32"
PATHS_DIRECTORY = Path("/etc/paths.d")
# EditorPrefs are shared by every live Editor and editor package. Ignore only
# direct values in this exact key during Unity runs, never its child keys.
UNITY_EDITOR_KEY = "Unity Editor 5.x\\"
UNITY_PREFS_FILES = (".config/unity3d/prefs", "Library/Preferences/com.unity3d.UnityEditor5.x.plist")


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
        names += UNITY_PREFS_FILES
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


def changed_setting_names(before, after, prefix=""):
    """Return changed leaf paths, including additions/deletions, without values."""
    if isinstance(before, dict) or isinstance(after, dict):
        old = before if isinstance(before, dict) else {}
        new = after if isinstance(after, dict) else {}
        names = []
        for key in sorted(old.keys() | new.keys()):
            path = prefix + ("" if not prefix or prefix.endswith("\\") else "\\") + key
            left, right = old.get(key), new.get(key)
            if key not in old or key not in new or left != right:
                names.extend(changed_setting_names(left, right, path))
        return names or ([prefix] if before != after else [])
    return [prefix] if before != after else []


def finish_user_wide_guard(test):
    """Finish an external command's FunctionTestCase and retain guard diagnostics."""
    import unittest
    result = unittest.TestResult()
    test.run(result)
    return {"ok": result.wasSuccessful(),
            "changedNames": getattr(test, "user_wide_state_changes", []),
            "failures": [message for _, message in result.failures],
            "errors": [message for _, message in result.errors]}


def guard_user_wide_state(test, *, unity=False):
    def snapshot():
        state = user_wide_state(unity=unity)
        if unity:
            registry = state.get(r"HKCU\Software\Unity Technologies")
            if isinstance(registry, dict):
                editor_key = next((name for name in registry if name.casefold() == UNITY_EDITOR_KEY.casefold()), None)
                editor = registry.get(editor_key)
                if isinstance(editor, dict):
                    # Registry values are (data, kind) tuples; retain only child-key snapshots.
                    protected = {name: value for name, value in editor.items() if not isinstance(value, tuple)}
                    if protected:
                        registry[editor_key] = protected
                    else:
                        registry.pop(editor_key)
                if not registry:
                    state[r"HKCU\Software\Unity Technologies"] = None
            for name in UNITY_PREFS_FILES:
                state.pop(name, None)
        return state

    # Tooling itself must never write EditorPrefs; enforce that by code review.
    # Other account state remains protected even while Unity is running.
    before = snapshot()
    def compare():
        after = snapshot()
        changed = changed_setting_names(before, after)
        test.user_wide_state_changes = changed
        # Registry values can contain credentials: report names, never contents.
        test.assertFalse(changed, "Tool changed user-wide settings: " + ", ".join(changed))
    test.addCleanup(compare)
