"""Exercise archive readers and cold launchers with real bundle bytes."""
import importlib.util
import io
import gzip
import json
import os
from pathlib import Path, PurePosixPath
import subprocess
import sys
import tarfile
import tempfile
import unittest

from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from riseon.git_process import run_git
from riseon import analyzers as ana, tooling_pin
from riseon.release import ReleaseError
from test_analyzers import fixture
from test_tooling import write
from tooling_test_support import checkout_snapshot as snapshot, guard_user_wide_state

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("canonical_launcher", ROOT / "tools/riseon.py")
launcher = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(launcher)


def archive_bytes(files, extra=()):
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w") as archive:
        directories = {"upm-sha"}
        for name in files:
            directories.update(str(parent) for parent in PurePosixPath("upm-sha", name).parents if str(parent) != ".")
        for name in sorted(directories):
            item = tarfile.TarInfo(name + "/")
            item.type = tarfile.DIRTYPE
            archive.addfile(item)
        for name, value in sorted(files.items()):
            item = tarfile.TarInfo("upm-sha/" + name)
            item.size = len(value)
            archive.addfile(item, io.BytesIO(value))
        for item, value in extra:
            archive.addfile(item, io.BytesIO(value) if value is not None else None)
    return gzip.compress(output.getvalue(), mtime=0)


class ToolingBootstrapTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.files = {p.relative_to(ROOT).as_posix(): p.read_bytes() for p in launcher.bundle_files(ROOT)}
        cls.pin = {"schemaVersion": 1, "repository": "riseongamestudio/upm", "commit": "a" * 40,
                   "sha256": tooling_pin.fingerprint(cls.files, True)}

    def test_plain_python_launcher_disables_bytecode_before_imports_and_in_child(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            write(root, {"tools/riseon.py": self.files["tools/riseon.py"],
                         "riseon-tooling.json": json.dumps(self.pin).encode(),
                         "tools/argparse.py": b"import sys, sysconfig\nfrom pathlib import Path\nassert sys.dont_write_bytecode\nexec(compile((Path(sysconfig.get_path('stdlib')) / 'argparse.py').read_bytes(), __file__, 'exec'))\n"})
            write(root / ".riseon-cache" / self.pin["commit"], self.files)
            before = snapshot(root)
            environment = {k: v for k, v in os.environ.items() if k not in {"PYTHONDONTWRITEBYTECODE", "PYTHONPYCACHEPREFIX"}}
            for arguments in (["bootstrap"], ["--version"]):
                result = subprocess.run([sys.executable, str(root / "tools/riseon.py"), *arguments],
                                        env=environment, capture_output=True, timeout=60)
                self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
                self.assertEqual(snapshot(root), before)

    def test_git_archive_directories_download_and_verify(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            write(root / "source", dict(self.files, **{".gitattributes": b"* -text\n"}))
            run_git("init", "-q", str(root / "source"), check=True, capture_output=True)
            run_git("-C", str(root / "source"), "add", ".", check=True, capture_output=True)
            run_git("-C", str(root / "source"), "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qm", "fixture", check=True, capture_output=True)
            data = run_git("-C", str(root / "source"), "archive", "--format=tar.gz", "--prefix=upm-sha/", "HEAD", check=True, stdout=subprocess.PIPE).stdout
            with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
                self.assertTrue(any(member.isdir() and member.name.startswith("upm-sha/tools/analyzers/") for member in archive))
            with patch.object(launcher.urllib.request, "urlopen", return_value=io.BytesIO(data)):
                launcher.download(root / "cache", self.pin)
            launcher.verify(root / "cache", self.pin)
            with patch.object(tooling_pin.urllib.request, "urlopen", return_value=io.BytesIO(data)):
                self.assertEqual(tooling_pin.public_files(self.pin), self.files)

    def test_unsafe_selected_entries_rejected_by_both_readers(self):
        attacks = []
        for kind in (tarfile.SYMTYPE, tarfile.LNKTYPE, tarfile.FIFOTYPE):
            item = tarfile.TarInfo("upm-sha/tools/analyzers/unsafe")
            item.type, item.linkname = kind, "Shared/AnalyzerUtils.cs"
            attacks.append((kind, item, None))
        for name in ("upm-sha/tools/analyzers/../escape", "upm-sha/./tools/analyzers/escape",
                     "upm-sha/tools/analyzers/back\\slash", "/tools/analyzers/escape"):
            for kind in (tarfile.REGTYPE, tarfile.DIRTYPE):
                item = tarfile.TarInfo(name)
                item.type = kind
                attacks.append((name + repr(kind), item, b"" if kind == tarfile.REGTYPE else None))
        duplicate = tarfile.TarInfo("upm-sha/tools/riseon.py")
        duplicate.size = 1
        attacks.append(("duplicate", duplicate, b"x"))
        for label, item, value in attacks:
            with self.subTest(attack=label):
                self.assert_rejected(archive_bytes(self.files, [(item, value)]))

    def test_archive_file_size_total_and_count_budgets(self):
        cases = {
            "file size": {"tools/analyzers/large": b"x" * (4 * 1024 * 1024 + 1)},
            "total size": {"tools/analyzers/large" + str(i): b"x" * (4 * 1024 * 1024) for i in range(5)},
            "file count": {"tools/analyzers/file" + str(i): b"" for i in range(203)},
        }
        for label, files in cases.items():
            with self.subTest(budget=label):
                self.assert_rejected(archive_bytes(files))

    def assert_rejected(self, data):
        with tempfile.TemporaryDirectory() as folder:
            cache = Path(folder) / "cache"
            with patch.object(launcher.urllib.request, "urlopen", return_value=io.BytesIO(data)), self.assertRaises(ValueError):
                launcher.download(cache, self.pin)
            self.assertFalse(cache.exists())
        with patch.object(tooling_pin.urllib.request, "urlopen", return_value=io.BytesIO(data)), self.assertRaisesRegex(ReleaseError, "E_TOOLING_ARCHIVE"):
            tooling_pin.public_files(self.pin)

    def test_download_checks_digest_before_installing_cache(self):
        files = dict(self.files)
        files["tools/analyzers/Shared/AnalyzerUtils.cs"] += b"changed"
        data = archive_bytes(files)
        with tempfile.TemporaryDirectory() as folder:
            cache = Path(folder) / "cache"
            with patch.object(launcher.urllib.request, "urlopen", return_value=io.BytesIO(data)), self.assertRaisesRegex(ValueError, "digest differs"):
                launcher.download(cache, self.pin)
            self.assertFalse(cache.exists())

    @unittest.skipUnless(os.environ.get("RISEON_ANALYZER_DOTNET"), "set RISEON_ANALYZER_DOTNET for locked cold-launcher build")
    def test_cold_check_and_analyzers_check_leave_checkout_unchanged(self):
        guard_user_wide_state(self)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "pack"
            files, settings, entry = fixture()
            files.pop(entry["output"])
            write(root, files)
            report = ana.run_checks(root, files, settings, dotnet=os.environ["RISEON_ANALYZER_DOTNET"],
                                    export_directory=Path(folder) / "artifacts")
            self.assertTrue(report["ok"], json.dumps(report, indent=2))
            files[entry["output"]] = (Path(folder) / "artifacts" / entry["output"]).read_bytes()
            files[".gitattributes"] = b"* -text\n"
            files["tools/riseon.py"] = self.files["tools/riseon.py"]
            files["riseon-tooling.json"] = json.dumps(self.pin).encode()
            write(root, files)
            run_git("init", "-q", str(root), check=True, capture_output=True)
            run_git("-C", str(root), "add", ".", check=True, capture_output=True)
            run_git("-C", str(root), "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qm", "fixture", check=True, capture_output=True)
            before = snapshot(root)
            data = archive_bytes(self.files)
            for arguments in (["check", "--root", str(root), "--all", "--worktree"],
                              ["analyzers", "check", "--root", str(root), "--ref", "HEAD", "--dotnet", os.environ["RISEON_ANALYZER_DOTNET"]]):
                with self.subTest(command=arguments[:2]), patch.object(launcher, "__file__", str(root / "tools/riseon.py")), \
                        patch.object(launcher.urllib.request, "urlopen", return_value=io.BytesIO(data)) as network:
                    self.assertEqual(launcher.main(arguments), 0)
                    network.assert_called_once()
                self.assertEqual(snapshot(root), before)
                self.assertFalse((root / ".riseon-cache").exists())

    def test_extracted_bundle_contains_rename_verify_dependency(self):
        self.assertIn("tools/rename/artifacts.py", self.files)
        with tempfile.TemporaryDirectory() as folder:
            bundle = Path(folder) / "bundle"
            with patch.object(launcher.urllib.request, "urlopen", return_value=io.BytesIO(archive_bytes(self.files))):
                launcher.download(bundle, self.pin)
            launcher.verify(bundle, self.pin)
            # Exercise every documented script entry point in source and in the
            # distributed tree; imported build() calls hide script shadowing.
            for source in (ROOT, bundle):
                for script in ('rename.py', 'build_generators.py'):
                    with self.subTest(source=str(source), script=script):
                        result = subprocess.run(
                            [sys.executable, '-B', str(source / 'tools/rename' / script), '--help'],
                            cwd=source, capture_output=True, text=True, timeout=60)
                        self.assertEqual(result.returncode, 0, result.stderr)
                        self.assertIn('usage:', result.stdout)
            repo = Path(folder) / "repo"
            write(repo, {"README.txt": b"fixture\n"})
            run_git("init", "-q", str(repo), check=True, capture_output=True)
            run_git("-C", str(repo), "add", ".", check=True, capture_output=True)
            run_git("-C", str(repo), "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                    "commit", "-qm", "fixture", check=True, capture_output=True)
            versions = Path(folder) / "versions.json"
            versions.write_text("{}\n", encoding="utf-8")
            report = Path(folder) / "verify.json"
            result = subprocess.run(
                [sys.executable, "-B", str(bundle / "tools/rename/rename.py"), "verify",
                 "--root", str(repo), "--repo", "fixture", "--versions", str(versions),
                 "--report", str(report)], capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(json.loads(report.read_text(encoding="utf-8"))["ok"])


if __name__ == "__main__":
    unittest.main()
