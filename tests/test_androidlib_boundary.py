import hashlib
from pathlib import Path
import tempfile
import unittest

from test_tooling import good, tgz, write
from riseon.git_process import run_git
from riseon.validate import read_archive, read_ref, read_worktree, validate_files


def plugin(folder="."):
    prefix = "" if folder == "." else folder + "/"
    root = prefix + "Runtime/Fixture.androidlib"
    files = good(folder)
    files[root + ".meta"] = b"fileFormatVersion: 2\nguid: 0123456789abcdef0123456789abcdef\n"
    files[root + "/AndroidManifest.xml"] = b"<manifest package='com.riseon.fixture'/>"
    files[root + "/src/main/java/com/riseon/Fixture.java"] = b"package com.riseon; class Fixture {}"
    files[root + "/res/values/strings.xml"] = b"<resources/>"
    files[root + "/project.properties"] = b"android.library=true"
    return files, root


def meta_errors(files, kind="worktree"):
    report = validate_files(files, repository="riseongamestudio/Fixture", source_kind=kind)
    return [(d.path, d.message) for d in report.diagnostics if d.code == "E_META"]


class AndroidLibraryTests(unittest.TestCase):
    def test_plugin_contents_are_not_unity_assets(self):
        for folder in (".", "Core"):
            files, root = plugin(folder)
            for kind in ("worktree", "ref", "archive"):
                with self.subTest(folder=folder, kind=kind):
                    report = validate_files(files, repository="riseongamestudio/Fixture", source_kind=kind)
                    self.assertEqual(report.exit_code, 0, report.to_dict())

    def test_plugin_root_still_requires_meta(self):
        files, root = plugin()
        del files[root + ".meta"]
        self.assertEqual(meta_errors(files), [(root, "Missing .meta; generate in a sandbox and commit it")])

    def test_plugin_root_guid_still_checked(self):
        files, root = plugin()
        files[root + ".meta"] = b"fileFormatVersion: 2\nguid: invalid\n"
        self.assertEqual(meta_errors(files), [(root + ".meta", "Expected one lowercase 32-hex GUID")])
        files[root + ".meta"] = files["README.md.meta"]
        self.assertTrue(meta_errors(files))
        self.assertTrue(any("Duplicate GUID" in message for path, message in meta_errors(files)))

    def test_native_meta_is_not_a_unity_guid(self):
        files, root = plugin()
        files[root + "/src/Native.meta"] = b"not a Unity asset"
        self.assertEqual(meta_errors(files), [])
        files[root + "/src/Native.meta"] = files["README.md.meta"]
        self.assertEqual(meta_errors(files), [])

    def test_compile_sdk_follows_the_game(self):
        follow = b"compileSdkVersion rootProject.project(':unityLibrary').android.compileSdkVersion"
        for text, bad in ((b"    compileSdkVersion 35", True), (b"compileSdk = 34", True), (b"compileSdkVersion 'android-36'", True),
                          (b"    " + follow, False), (b"// compileSdkVersion 35", False)):
            with self.subTest(text=text):
                files, root = plugin()
                files[root + "/build.gradle"] = b"android {\n" + text + b"\n}"
                report = validate_files(files, repository="riseongamestudio/Fixture", source_kind="worktree")
                self.assertEqual([d.path for d in report.diagnostics if d.code == "E_COMPILE_SDK"], [root + "/build.gradle"] if bad else [])

    def test_unity_neighbors_still_require_meta(self):
        files, root = plugin()
        files["Runtime/Neighbor.txt"] = b"asset"
        files["Runtime/Almost.androidlibrary/data.txt"] = b"asset"
        files["Runtime/Other.androidlib.txt"] = b"asset"
        paths = {path for path, message in meta_errors(files)}
        self.assertEqual(paths, {"Runtime/Neighbor.txt", "Runtime/Almost.androidlibrary", "Runtime/Almost.androidlibrary/data.txt", "Runtime/Other.androidlib.txt"})

    def test_orphan_plugin_meta_still_rejected(self):
        files, root = plugin()
        files = {p: data for p, data in files.items() if not p.startswith(root + "/")}
        self.assertEqual(meta_errors(files), [(root + ".meta", "Orphan .meta")])

    def test_native_archive_safety_is_preserved(self):
        files, root = plugin()
        attacks = [
            {"package/" + root + "/../../escape": b"x"},
            {"package/" + root + "/link": None},
            {"package/" + root + "/collision": b"x", "package/" + root + "/collision/child": b"x"},
        ]
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory, "fixture.tgz")
            for attack in attacks:
                archive.write_bytes(tgz({"package/" + p: data for p, data in files.items()} | attack))
                with self.subTest(paths=list(attack)), self.assertRaises(ValueError):
                    read_archive(archive)

    def test_native_payload_is_preserved_by_all_readers(self):
        files, root = plugin()
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory, "repo")
            repo.mkdir()
            write(repo, files)
            run_git("init", "-q", str(repo), check=True, timeout=30)
            run_git("-C", str(repo), "-c", "core.autocrlf=false", "add", "--", *files, check=True, timeout=30, capture_output=True)
            run_git("-C", str(repo), "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qm", "fixture", check=True, timeout=30)
            archive = Path(directory, "fixture.tgz")
            archive.write_bytes(tgz({"package/" + p: data for p, data in files.items()}))
            for kind, actual in (("worktree", read_worktree(repo)), ("ref", read_ref(repo, "HEAD")), ("archive", read_archive(archive))):
                with self.subTest(kind=kind):
                    self.assertEqual(actual, files)
                    self.assertEqual(meta_errors(actual, kind), [])
                    for path, data in files.items():
                        if path.startswith(root + "/"):
                            self.assertEqual(hashlib.sha256(actual[path]).digest(), hashlib.sha256(data).digest())
