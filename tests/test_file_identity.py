"""Physical aliases must not change diagnostic, lock, or containment decisions."""
import contextlib
import ctypes
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import test_existing_consumer
import test_review_regressions
from riseon import consumer, sandbox, upgrade_game
from riseon.file_identity import file_identity


@contextlib.contextmanager
def directory_alias(target, alias):
    if os.name == "nt":
        subprocess.run(["cmd", "/d", "/c", "mklink", "/J", str(alias), str(target)],
                       capture_output=True, check=True)
    else:
        alias.symlink_to(target, target_is_directory=True)
    try:
        yield alias
    finally:
        if os.name == "nt":
            alias.rmdir()
        else:
            alias.unlink()


def diagnostic(path, namespace="RiseOn.Fixture"):
    return str(path) + "(4,8): error CS1029: " + namespace + " needs Odin Inspector"


class FileIdentityTests(unittest.TestCase):
    def test_relative_absolute_separators_and_missing_paths(self):
        with tempfile.TemporaryDirectory() as folder:
            project = Path(folder).resolve()
            source = project / "Assets/source.cs"
            source.parent.mkdir()
            source.write_bytes(b"source")
            for spelling in (source, "Assets/source.cs", r"Assets\source.cs", "Assets/../Assets/source.cs"):
                with self.subTest(path=str(spelling)):
                    self.assertEqual(file_identity(spelling, project), file_identity(source, project))
            self.assertEqual(file_identity("missing/../future.cs", project), file_identity(project / "future.cs", project))
            self.assertNotEqual(file_identity("future.cs", project), file_identity("other.cs", project))

    def test_real_directory_alias_matches_inventory_and_rejects_other_file(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            project = root / "real project"
            inventory = test_review_regressions.SandboxRegressions().inventory(project)
            expected = [r for package in inventory for r in package["requirements"]]
            with directory_alias(project, root / "alias") as alias:
                lines = [diagnostic(alias / Path(r["paths"][0]).relative_to(project), r["namespace"]) for r in expected]
                self.assertTrue(sandbox.no_odin_errors("\n".join(lines), expected, project)[0])
                source = Path(expected[0]["paths"][0])
                self.assertEqual(file_identity(alias / source.relative_to(project), project), file_identity(source, project))
                other = project / "Other/OdinInspector.cs"
                other.parent.mkdir()
                other.write_bytes(source.read_bytes())
                lines[0] = diagnostic(other)
                self.assertFalse(sandbox.no_odin_errors("\n".join(lines), expected, project)[0])

    def test_alias_containment_and_sibling_boundary(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            project = root / "project"
            project.mkdir()
            with directory_alias(project, root / "alias") as alias:
                with self.assertRaisesRegex(upgrade_game.UpgradeError, "E_OUTPUT"):
                    upgrade_game.external(alias / "future/report.json", project)
                self.assertEqual(upgrade_game.external(root / "project-other/report.json", project),
                                 root / "project-other/report.json")

    @unittest.skipUnless(os.name == "nt", "Windows case and 8.3 path spelling")
    def test_windows_case_and_short_name(self):
        with tempfile.TemporaryDirectory(prefix="RiseOn long path ") as folder:
            root = Path(folder).resolve()
            source = root / "OdinInspector.cs"
            source.write_bytes(b"source")
            expected = [{"namespace": "RiseOn.Fixture", "paths": [str(source)]}]
            self.assertTrue(sandbox.no_odin_errors(diagnostic(str(source).swapcase()), expected, root)[0])
            self.assertEqual(file_identity(str(source).swapcase(), root), file_identity(source, root))
            get_short = ctypes.WinDLL("kernel32", use_last_error=True).GetShortPathNameW
            get_short.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint32]
            get_short.restype = ctypes.c_uint32
            size = get_short(str(source), None, 0)
            self.assertGreater(size, 0)
            buffer = ctypes.create_unicode_buffer(size)
            self.assertGreater(get_short(str(source), buffer, size), 0)
            short = buffer.value
            if short.casefold() == str(source).casefold():
                self.skipTest("Filesystem did not create an 8.3 alias; case assertions passed")
            self.assertTrue(Path(short).is_file())
            self.assertEqual(file_identity(short, root), file_identity(source, root))
            self.assertTrue(sandbox.no_odin_errors(diagnostic(short), expected, root)[0])

    def test_consumer_alias_diagnostic_and_local_lock_identity(self):
        for different in (False, True):
            with self.subTest(different=different), tempfile.TemporaryDirectory() as folder:
                root = Path(folder).resolve()
                args = test_existing_consumer.ExistingConsumerTests().fixture(root)
                args.profile = "no-odin"
                (args.project / "Assets/Plugins/Sirenix/Sirenix.OdinInspector.Attributes.dll").unlink()
                (args.project / "ProjectSettings/ProjectSettings.asset").write_bytes(b"  scriptingDefineSymbols: {}\n")
                source = root / "external pack"
                with directory_alias(source, root / "alias") as alias:
                    # The requested dependency and lock deliberately use different physical aliases.
                    manifest = {"dependencies": {"com.riseon.fixture": "file:" + alias.as_posix()}}
                    for path in (args.manifest, args.project / "Packages/manifest.json"):
                        path.write_text(json.dumps(manifest), encoding="utf-8")
                    path = alias / "Editor/Requirements/OdinInspector.cs"
                    if different:
                        path = root / "Other/OdinInspector.cs"
                        path.parent.mkdir()
                        path.write_bytes((source / "Editor/Requirements/OdinInspector.cs").read_bytes())
                    def unity(exe, arguments, log, timeout):
                        log.write_text(diagnostic(path), encoding="utf-8")
                        return 1
                    with patch.object(consumer, "run_unity", side_effect=unity), patch.object(consumer, "registry_bytes", return_value={}), contextlib.redirect_stdout(io.StringIO()):
                        result = consumer.check(args)
                    self.assertEqual(result, 7 if different else 0)
                    report = json.loads((args.output / "consumer.json").read_bytes())
                    self.assertEqual(report["assetImportErrors"], [])

    def test_project_relative_diagnostic_uses_project_not_working_directory(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            source = root / "Assets/OdinInspector.cs"
            source.parent.mkdir()
            source.write_bytes(b"source")
            expected = [{"namespace": "RiseOn.Fixture", "paths": [str(source)]}]
            self.assertTrue(sandbox.no_odin_errors(diagnostic("Assets/OdinInspector.cs"), expected, root)[0])
            self.assertFalse(sandbox.no_odin_errors(diagnostic("Assets/Other.cs"), expected, root)[0])
