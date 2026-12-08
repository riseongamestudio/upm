"""Exercise repairs and regression guards without touching real account settings."""
import contextlib
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from riseon import user_state as state
from riseon.dotnet_process import dotnet_env, ISOLATION
import tooling_test_support as support


def exhausted():
    error = OSError("No more registry items")
    error.winerror = 259
    return error


class FakeRegistry:
    HKEY_CURRENT_USER, KEY_QUERY_VALUE, KEY_SET_VALUE, REG_SZ, REG_EXPAND_SZ = range(5)

    def __init__(self, value="", kind=None):
        self.data = {"Environment": {"Path": (value, self.REG_EXPAND_SZ if kind is None else kind),
                                     "Other": ("untouched", self.REG_SZ)}}
        self.writes = []

    def OpenKey(self, root, location, *args):
        if location not in self.data:
            raise FileNotFoundError(location)
        class Key(str):
            def __enter__(key):
                return key

            def __exit__(key, *args):
                pass
        return Key(location)

    def QueryValueEx(self, key, name):
        if name not in self.data[key]:
            raise FileNotFoundError(name)
        return self.data[key][name]

    def SetValueEx(self, key, name, reserved, kind, value):
        self.writes.append((key, name, kind, value))
        self.data[key][name] = (value, kind)

    def EnumValue(self, key, index):
        items = list(self.data[key].items())
        if index >= len(items):
            raise exhausted()
        name, (value, kind) = items[index]
        return name, value, kind

    def EnumKey(self, key, index):
        prefix = key + "\\"
        children = sorted({name[len(prefix):].split("\\")[0] for name in self.data if name.startswith(prefix)})
        if index >= len(children):
            raise exhausted()
        return children[index]


class UserStateTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="riseon-user-state-test-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.temp = self.root / "temp"
        self.home = self.root / "home"
        self.temp.mkdir()
        self.home.mkdir()
        self.old = self.temp / "riseon-analyzers-deadbeef/home/.dotnet/tools"
        self.alive = self.temp / "riseon-analyzers-1234abcd/home/.dotnet/tools"
        self.alive.mkdir(parents=True)
        self.keep = [str(self.alive), str(self.temp / "other-deadbeef/home/.dotnet/tools"),
                     str(self.home / "riseon-analyzers-deadbeef/home/.dotnet/tools"),
                     str(self.temp / "riseon-analyzers-deadbeef/other/.dotnet/tools"),
                     str(self.temp / "riseon-analyzers-deadbeef/home/.dotnet/tools/child"),
                     str(self.temp / "riseon-analyzers-manual/home/.dotnet/tools"),
                     str(self.home / ".dotnet/tools"), "%USERPROFILE%\\.dotnet\\tools", "", " "]
        for target, kwargs in (("tempfile.gettempdir", {"return_value": str(self.temp)}),
                               ("pathlib.Path.home", {"return_value": self.home})):
            patcher = patch(target, **kwargs)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_registry_removes_only_missing_owned_entries_and_preserves_kind_and_empty_segments(self):
        for kind in (FakeRegistry.REG_EXPAND_SZ, FakeRegistry.REG_SZ):
            original = ";".join([self.keep[0], str(self.old), *self.keep[1:], str(self.old)])
            registry = FakeRegistry(original, kind)
            with patch.dict(sys.modules, winreg=registry), patch.object(state, "broadcast_environment") as broadcast:
                self.assertEqual(state.clean_windows_path(), 2)
                self.assertEqual(registry.data["Environment"], {"Path": (";".join(self.keep), kind), "Other": ("untouched", registry.REG_SZ)})
                broadcast.assert_called_once_with()
                self.assertEqual(state.clean_windows_path(), 0)
                self.assertEqual(len(registry.writes), 1)

    def test_profiles_preserve_every_unowned_byte_including_complex_shell_statements(self):
        old = os.fsencode(self.old)
        preserved = (b"# custom\r\n" + b"export PATH=\"$PATH:" + os.fsencode(self.keep[1]) + b"\"\n" +
                     b"export PATH=\"$PATH:" + old + b":/my/bin\"\n" +
                     b"echo '" + old + b"'\n" + b"export PATH=\"$PATH:" + old + b"\" # custom\n" +
                     b"export PATH=\"$PATH:" + os.fsencode(self.alive) + b"\"\n" + b"# final without newline")
        for name in state.PROFILES:
            path = self.home / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'export PATH="$PATH:' + old + b'"\r\n' + b'export PATH="' + old + b':$PATH"\n' + preserved)
        self.assertEqual(state.clean_profiles(), 2 * len(state.PROFILES))
        for name in state.PROFILES:
            self.assertEqual((self.home / name).read_bytes(), preserved)
        self.assertEqual(state.clean_profiles(), 0)

    def test_symlink_to_existing_tools_is_never_removed(self):
        # Existing entry is protected by lexists, including a dangling leaf link.
        with patch.object(state.os.path, "lexists", return_value=True):
            self.assertFalse(state.abandoned_tools(str(self.old)))

    def test_migration_runs_once_in_cache_and_failed_repairs_are_not_marked_done(self):
        with patch.object(state, "cache_directory", return_value=self.root / "cache"), \
             patch.object(state, "clean_windows_path", return_value=3) as windows, \
             patch.object(state, "clean_profiles", return_value=3) as profiles, \
             contextlib.redirect_stderr(io.StringIO()) as output:
            repair = windows if sys.platform == "win32" else profiles
            repair.side_effect = OSError("injected denied write")
            with self.assertRaises(OSError):
                state.repair_legacy_path()
            self.assertFalse(list((self.root / "cache").rglob("*.done")))
            repair.side_effect = None
            state.repair_legacy_path()
            state.repair_legacy_path()
            self.assertEqual(repair.call_count, 2)
            self.assertEqual(output.getvalue().splitlines(), ["RiseOn: removed 3 abandoned analyzer PATH entries."])
            self.assertEqual(len(list((self.root / "cache").rglob("*.done"))), 1)

    def test_dotnet_flags_cannot_be_overridden_and_nuget_config_is_isolated(self):
        hostile = dict.fromkeys(ISOLATION, "hostile")
        env = dotnet_env(hostile, **hostile, DOTNET_CLI_HOME=str(self.home))
        self.assertEqual({key: env[key] for key in ISOLATION}, ISOLATION)
        self.assertEqual(env["HOME"], str(self.home))
        self.assertEqual(env["APPDATA"], str(self.home / "AppData/Roaming"))
        self.assertEqual(env["NUGET_PACKAGES"], str(self.home / ".nuget/packages"))

    def test_dotnet_home_exists_before_sdk_folder_lookup(self):
        home = self.root / "new-sdk" / "home"
        self.assertFalse(home.exists())
        env = dotnet_env(DOTNET_CLI_HOME=str(home))
        self.assertTrue(Path(env["HOME"]).is_dir())
        self.assertEqual(Path(env["HOME"]), home.absolute())
        self.assertEqual(Path(env["DOTNET_CLI_HOME"]), home.absolute())

    def test_dotnet_home_preserves_the_supplied_symlink_spelling(self):
        target = self.root / "physical"
        target.mkdir()
        link = self.root / "alias"
        if sys.platform == "win32":
            subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True, timeout=30)
        else:
            link.symlink_to(target, target_is_directory=True)
        env = dotnet_env(DOTNET_CLI_HOME=str(link / "home"))
        self.assertTrue((target / "home").is_dir())
        self.assertEqual(env["HOME"], str(link / "home"))
        self.assertEqual(env["APPDATA"], str(link / "home/AppData/Roaming"))

    def test_guard_detects_real_profile_and_paths_file_changes_and_mock_registry_writes(self):
        registry = FakeRegistry("original")
        paths = self.root / "paths.d"
        paths.mkdir()
        (paths / "dotnet").write_bytes(b"old")
        with patch.dict(sys.modules, winreg=registry), patch.object(support, "WINDOWS", True), patch.object(support, "PATHS_DIRECTORY", paths):
            for change in (lambda: registry.SetValueEx("Environment", "Path", 0, registry.REG_EXPAND_SZ, "polluted"),
                           lambda: (self.home / ".profile").write_bytes(b"export PATH=bad"),
                           lambda: (paths / "dotnet").write_bytes(b"new")):
                class Probe(unittest.TestCase):
                    def runTest(probe):
                        support.guard_user_wide_state(probe)
                        change()
                result = unittest.TestResult()
                Probe().run(result)
                self.assertEqual(len(result.failures), 1, result.errors)
                self.assertIn("Tool changed user-wide settings", result.failures[0][1])

    def test_registry_guard_does_not_swallow_access_errors(self):
        registry = FakeRegistry()
        with patch.object(registry, "EnumValue", side_effect=PermissionError("denied")):
            with self.assertRaises(PermissionError):
                support.registry_state(registry, "Environment")

    def test_real_unity_guard_detects_preferences_without_dumping_values(self):
        registry = FakeRegistry()
        key = r"Software\Unity Technologies"
        registry.data[key] = {"Preference": ("private-before", registry.REG_SZ)}
        with patch.dict(sys.modules, winreg=registry), patch.object(support, "WINDOWS", True):
            class Probe(unittest.TestCase):
                def runTest(probe):
                    support.guard_user_wide_state(probe, unity=True)
                    registry.SetValueEx(key, "Preference", 0, registry.REG_SZ, "private-after")
            result = unittest.TestResult()
            Probe().run(result)
            self.assertEqual(len(result.failures), 1, result.errors)
            message = result.failures[0][1]
            self.assertIn("Tool changed user-wide settings", message)
            self.assertNotIn("private-before", message)
            self.assertNotIn("private-after", message)

    def test_unrelated_live_unity_does_not_change_dotnet_guard_scope(self):
        registry = FakeRegistry()
        key = r"Software\Unity Technologies"
        registry.data[key] = {"Session": ("before", registry.REG_SZ)}
        with patch.dict(sys.modules, winreg=registry), patch.object(support, "WINDOWS", True):
            before = support.user_wide_state()
            registry.SetValueEx(key, "Session", 0, registry.REG_SZ, "after")
            self.assertEqual(support.user_wide_state(), before)

    def test_unity_guard_allows_direct_editorprefs_values(self):
        registry = FakeRegistry()
        root = r"Software\Unity Technologies"
        editor = root + r"\Unity Editor 5.x"
        registry.data[root] = {}
        # Include SDK and arbitrary values, independent of the guard implementation.
        names = ("LastUsedProjectPath_h2772598384", "kProjectBasePath_h4113231939",
                 "kWorkspacePath_h3086459462", "unity.editor_session_count_h4143765000",
                 "unity.editor_sessionid_h3190307865", "UnityConnectUrlConfiguration_h3045770047",
                 "com.applovin.last_update_check_time_v2_h151898779", "FakeEditorPreference", "FakeEditorPreference\\")
        with patch.dict(sys.modules, winreg=registry), patch.object(support, "WINDOWS", True):
            for name in names:
                for operation in ("add", "change", "delete"):
                    with self.subTest(name=name, operation=operation):
                        registry.data[editor] = {} if operation == "add" else {name: ("private-before", registry.REG_SZ)}
                        class Probe(unittest.TestCase):
                            def runTest(probe):
                                support.guard_user_wide_state(probe, unity=True)
                                if operation == "delete":
                                    del registry.data[editor][name]
                                else:
                                    registry.SetValueEx(editor, name, 0, registry.REG_SZ, "private-after")
                        result = unittest.TestResult()
                        Probe().run(result)
                        self.assertTrue(result.wasSuccessful(), result.failures or result.errors)
                        # Diagnostic snapshots retain even the permitted values.
                        if operation != "delete":
                            raw = support.user_wide_state(unity=True)
                            self.assertIn(name, raw["HKCU\\" + root]["Unity Editor 5.x\\"])

    def test_unity_guard_reports_protected_value_names(self):
        registry = FakeRegistry()
        root = r"Software\Unity Technologies"
        editor = root + r"\Unity Editor 5.x"
        registry.data.update({root: {}, editor: {}, root + r"\Unity Hub": {}, editor + r"\Preferences": {}})
        permitted = "LastUsedProjectPath_h2772598384"
        targets = [(key, permitted) for key in (root, root + r"\Unity Hub", editor + r"\Preferences")]
        targets += [(root + r"\Unity Hub", "ProtectedTrailingSlash\\")]
        targets += [("Environment", "Path"), (r"Software\Microsoft\SystemCertificates", "Certificate")]
        registry.data[r"Software\Microsoft\SystemCertificates"] = {}
        with patch.dict(sys.modules, winreg=registry), patch.object(support, "WINDOWS", True):
            for key, name in targets:
                for operation in ("add", "change", "delete"):
                    with self.subTest(key=key, name=name, operation=operation):
                        registry.data[key].pop(name, None)
                        if operation != "add":
                            registry.data[key][name] = ("private-before", registry.REG_SZ)
                        class Probe(unittest.TestCase):
                            def runTest(probe):
                                support.guard_user_wide_state(probe, unity=True)
                                # A simultaneous permitted write cannot hide a protected write.
                                registry.SetValueEx(editor, permitted, 0, registry.REG_SZ, operation)
                                if operation == "delete":
                                    del registry.data[key][name]
                                else:
                                    registry.SetValueEx(key, name, 0, registry.REG_SZ, "private-after")
                        result = unittest.TestResult()
                        Probe().run(result)
                        self.assertFalse(result.errors, result.errors)
                        self.assertEqual(len(result.failures), 1)
                        self.assertIn("Tool changed user-wide settings", result.failures[0][1])
                        self.assertIn(key + "\\" + name, result.failures[0][1])
                        self.assertNotIn("private-before", result.failures[0][1])
                        self.assertNotIn("private-after", result.failures[0][1])


    def test_unity_guard_ignores_only_equivalent_unix_editorprefs_files(self):
        for name in support.UNITY_PREFS_FILES:
            path = self.home / name
            path.parent.mkdir(parents=True, exist_ok=True)
            for operation in ("add", "change", "delete"):
                with self.subTest(name=name, operation=operation):
                    if operation == "add":
                        path.unlink(missing_ok=True)
                    else:
                        path.write_bytes(b"private-before")
                    def change():
                        if operation == "delete":
                            path.unlink()
                        else:
                            path.write_bytes(b"private-after")
                    probe = unittest.FunctionTestCase(change)
                    support.guard_user_wide_state(probe, unity=True)
                    self.assertTrue(support.finish_user_wide_guard(probe)["ok"])

    def test_unity_guard_allows_editorprefs_key_creation_without_hiding_child_keys(self):
        registry = FakeRegistry()
        root = r"Software\Unity Technologies"
        editor = root + r"\uNiTy EdItOr 5.x"
        with patch.dict(sys.modules, winreg=registry), patch.object(support, "WINDOWS", True):
            def create():
                registry.data[root] = {}
                registry.data[editor] = {"FakeEditorPreference": ("EDITORPREFS_FIXTURE_SECRET_59cd", registry.REG_SZ)}
            probe = unittest.FunctionTestCase(create)
            support.guard_user_wide_state(probe, unity=True)
            self.assertTrue(support.finish_user_wide_guard(probe)["ok"])
            child = editor + r"\ProtectedChild"
            def create_child():
                registry.data[child] = {"ProtectedValue": ("EDITORPREFS_FIXTURE_SECRET_59cd", registry.REG_SZ)}
            probe = unittest.FunctionTestCase(create_child)
            support.guard_user_wide_state(probe, unity=True)
            report = support.finish_user_wide_guard(probe)
            self.assertFalse(report["ok"])
            self.assertIn("HKCU\\" + child + "\\ProtectedValue", report["changedNames"])
            self.assertNotIn("EDITORPREFS_FIXTURE_SECRET_59cd", str(report))
