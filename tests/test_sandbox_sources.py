"""Explicit vendor sources are physical directories, not proposed Git snapshots."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_tooling import encoded, good, write
from riseon.git_process import run_git
from riseon import config, sandbox
from riseon.validate import read_directory, read_worktree


class SandboxSourceTests(unittest.TestCase):
    def test_ignored_sdk_and_ignored_dlls_are_copied_in_full(self):
        sdk_files = {"Assemblies/Sirenix.OdinInspector.Attributes.dll": b"attributes",
                     "Assemblies/Editor/Sirenix.OdinInspector.Editor.dll": b"editor",
                     "Assemblies/Sirenix.OdinInspector.Attributes.dll.meta": b"attributes-meta",
                     "Editor/Config.asset": b"config\n"}
        for rule in ("/Assets/Plugins/Vendor/\n", "*.dll\n"):
            with self.subTest(rule=rule), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                repo, output = root / "project", root / "sandbox"
                sdk = repo / "Assets/Plugins/Vendor"
                write(repo, {".gitignore": rule.encode(), "Unity.exe": b"fixture"})
                write(sdk, sdk_files)
                write(repo / "pack", {**good(), "ignored-source.txt": b"omit from package"})
                with (repo / ".gitignore").open("ab") as ignore:
                    ignore.write(b"ignored-source.txt\n")
                run_git("init", "-q", str(repo), check=True, capture_output=True, timeout=30)
                run_git("add", ".", root=repo, check=True, capture_output=True, timeout=30)
                self.assertEqual(read_worktree(sdk), {} if rule.startswith("/") else
                                 {p: data for p, data in sdk_files.items() if not p.endswith(".dll")})
                self.assertEqual(read_directory(sdk), sdk_files)

                def run(unity, arguments, log, timeout):
                    if "-createProject" in arguments:
                        write(output, {"ProjectSettings/ProjectVersion.txt":
                                       ("m_EditorVersion: " + sandbox.UNITY_VERSION).encode(),
                                       "Packages/manifest.json": encoded({"dependencies": {}})})
                    else:
                        self.assertIn("RiseOn.Sandbox.RiseOnPackChecks.InstallOdinDefines", arguments)
                        self.assertEqual(read_directory(output / "Assets/Plugins/Sirenix"), sdk_files)
                        dependencies = json.loads((output / "Packages/manifest.json").read_bytes())["dependencies"]
                        self.assertEqual(dependencies, {"com.unity.mathematics": "1.3.3"})
                    return 0

                args = SimpleNamespace(output=output, unity=repo / "Unity.exe", profile="odin",
                                       odin_source=sdk, source=[repo / "pack"], dependency=["com.riseon.utility=5.1.3", "com.riseon.serialization=3.0.1", "com.unity.mathematics=1.3.3"],
                                       local_root=None, recipe=None, timeout=10)
                with patch.object(sandbox, "run_unity", side_effect=run) as unity, contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(sandbox.create(args), 0)
                self.assertEqual(unity.call_count, 2)
                self.assertEqual(read_directory(output / "Assets/Plugins/Sirenix"), sdk_files)
                self.assertFalse((output / "LocalPackages/com.riseon.fixture/ignored-source.txt").exists())
                self.assertTrue((output / "LocalPackages/com.riseon.fixture/package.json").is_file())
                dependencies = json.loads((output / "Packages/manifest.json").read_bytes())["dependencies"]
                self.assertEqual(dependencies["com.riseon.utility"], "5.1.3")
                self.assertEqual(dependencies["com.riseon.serialization"], "3.0.1")
                self.assertEqual(dependencies["com.unity.mathematics"], "1.3.3")

    def test_no_odin_registry_minima_are_retained_without_bootstrap(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            repo, output = root / "repo", root / "sandbox"
            write(repo, {"Unity.exe": b"fixture"})
            write(repo / "pack", good())
            run_git("init", "-q", str(repo), check=True, capture_output=True, timeout=30)
            run_git("add", ".", root=repo, check=True, capture_output=True, timeout=30)
            def run(unity, arguments, log, timeout):
                self.assertIn("-createProject", arguments)
                write(output, {"ProjectSettings/ProjectVersion.txt": ("m_EditorVersion: " + sandbox.UNITY_VERSION).encode(),
                               "Packages/manifest.json": encoded({"dependencies": {}})})
                return 0
            args = SimpleNamespace(output=output, unity=repo / "Unity.exe", profile="no-odin", odin_source=None,
                source=[repo / "pack"], dependency=["com.riseon.utility=5.1.3"], local_root=None, recipe=None, timeout=10)
            with patch.object(sandbox, "run_unity", side_effect=run) as unity, contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(sandbox.create(args), 0)
            self.assertEqual(unity.call_count, 1)
            self.assertEqual(json.loads((output / "Packages/manifest.json").read_bytes())["dependencies"]["com.riseon.utility"], "5.1.3")

    def test_ignored_credentials_are_rejected_before_read(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            write(root, {".gitignore": b"*.pass\n", "sdk/credential.pass": b"fixture"})
            run_git("init", "-q", str(root), check=True, capture_output=True, timeout=30)
            self.assertEqual(read_worktree(root / "sdk"), {})
            with patch.object(Path, "read_bytes", side_effect=AssertionError("must reject before reading")):
                with self.assertRaisesRegex(ValueError, "Credential-like"):
                    read_directory(root / "sdk")

    def test_directory_reader_retains_all_source_budgets(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            write(root, {"a.dll": b"123", "b.dll": b"456"})
            for setting, limit in (("MAX_FILE_BYTES", 2), ("MAX_TOTAL_BYTES", 5), ("MAX_FILES", 1)):
                with self.subTest(setting=setting), patch.object(config, setting, limit):
                    with self.assertRaisesRegex(ValueError, "Source budget"):
                        read_directory(root)

    def test_directory_reader_retains_path_link_and_regular_file_checks(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            write(root, {"a.dll": b"fixture"})
            with patch("riseon.validate.safe_path", return_value=False):
                with self.assertRaisesRegex(ValueError, "Invalid source path"):
                    read_directory(root)
            with patch.object(Path, "is_symlink", return_value=True):
                with self.assertRaisesRegex(ValueError, "Symlink"):
                    read_directory(root)
            with patch.object(Path, "is_file", return_value=False):
                with self.assertRaisesRegex(ValueError, "Non-regular"):
                    read_directory(root)
