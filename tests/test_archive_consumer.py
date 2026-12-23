"""Prepublication consumers install immutable tarballs into fresh projects."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_tooling import good, tgz, write
from riseon import consumer
from riseon.cli import create_parser
from tooling_test_support import complete_batch_fixture


class ArchiveConsumerTests(unittest.TestCase):
    def fixture(self, root, profile="odin"):
        files = good()
        archive = root / "fixture with spaces.tgz"
        archive.write_bytes(tgz({"package/" + p: b for p, b in files.items()}))
        manifest = root / "manifest.json"
        manifest.write_text(json.dumps({"dependencies": {"com.riseon.fixture": "file:" + archive.as_posix()}}), encoding="utf-8")
        odin = root / "licensed-odin"
        write(odin, {"Sirenix.OdinInspector.Attributes.dll": b"licensed fixture double"})
        argv = ["consumer-check", "--project", str(root / "project"), "--manifest", str(manifest),
                "--output", str(root / "evidence"), "--unity", str(root / "Unity.exe"),
                "--profile", profile, "--allow-local-packages"]
        if profile == "odin":
            argv += ["--odin-source", str(odin)]
        args = create_parser().parse_args(argv)
        # Simulate the package-only cold resolver; the batch transport is tested separately.
        if profile == "odin":
            resolver = patch.object(consumer, "prepare_batch", side_effect=lambda unity, project, log, timeout:
                                    self.unity(args, files, archive)(unity, [], log, timeout))
            resolver.start()
            self.addCleanup(resolver.stop)
        return args, files, archive

    def unity(self, args, files, archive, tamper=None):
        def run(exe, arguments, log, timeout):
            if "-createProject" in arguments:
                write(args.project, {"Packages/manifest.json": b"{}",
                                    "ProjectSettings/ProjectVersion.txt": b"m_EditorVersion: 6000.7.0f1\n",
                                    "ProjectSettings/ProjectSettings.asset": b"  scriptingDefineSymbols: {}\n"})
                log.write_bytes(b"Created project\n")
                return 0
            cache = args.project / "Library/PackageCache/com.riseon.fixture@fixture"
            write(cache, files)
            manifest = json.loads(files["package.json"])
            manifest["_fingerprint"] = "wrong" if tamper == "fingerprint" else hashlib.md5(archive.read_bytes()).hexdigest()
            (cache / "package.json").write_text(json.dumps(manifest), encoding="utf-8")
            if tamper == "cache":
                (cache / "Runtime/Fixture.cs").write_bytes(b"different code")
            if tamper == "archive":
                archive.write_bytes(archive.read_bytes() + b"changed during import")
            lock = {"dependencies": {"com.riseon.fixture": {"source": "local-tarball", "version": "file:" + archive.as_posix(), "dependencies": {}}}}
            if tamper == "source":
                lock["dependencies"]["com.riseon.fixture"]["source"] = "registry"
                lock["dependencies"]["com.riseon.fixture"]["version"] = "1.0.0"
            if tamper == "path":
                lock["dependencies"]["com.riseon.fixture"]["version"] = "file:" + archive.with_name("other.tgz").as_posix()
            write(args.project, {"Packages/packages-lock.json": json.dumps(lock).encode(),
                                "Library/ScriptAssemblies/RiseOn.Fixture.dll": b"compiled fixture double"})
            if args.profile == "no-odin":
                requirement = cache / "Editor/Requirements/OdinInspector.cs"
                log.write_text(str(requirement) + "(2,8): error CS1029: #error: 'RiseOn.Fixture needs Odin Inspector.'\n", encoding="utf-8")
                return 1
            log.write_bytes(b"Compiled and imported\n")
            complete_batch_fixture(arguments)
            if "-riseonAssetResult" in arguments:
                Path(arguments[arguments.index("-riseonAssetResult") + 1]).write_text('{"ok":true}', encoding="utf-8")
            return 0
        return run

    def test_fresh_tarball_full_pipeline_both_profiles_and_exact_bytes(self):
        for profile in ("odin", "no-odin"):
            with self.subTest(profile=profile), tempfile.TemporaryDirectory() as temp:
                args, files, archive = self.fixture(Path(temp).resolve(), profile)
                digest = hashlib.sha256(archive.read_bytes()).hexdigest()
                with patch.object(consumer, "run_unity", side_effect=self.unity(args, files, archive)) as run, patch.object(consumer, "registry_bytes", return_value={}) as registry:
                    self.assertEqual(consumer.check(args), 0)
                self.assertEqual(run.call_count, 2)
                self.assertEqual(registry.call_args.args[1], {})
                report = json.loads((args.output / "consumer.json").read_bytes())
                self.assertTrue(report["freshProject"])
                self.assertFalse(report["registryOnly"])
                self.assertEqual(report["packages"]["com.riseon.fixture"]["sha256"], digest)
                self.assertEqual(report["localPackages"]["com.riseon.fixture"]["source"], "local-tarball")
                self.assertFalse((args.project / "Assets/Editor" / consumer.ASSET_HARNESS.name).exists())

    def test_unapproved_folder_wrong_identity_and_invalid_archive_fail_before_unity(self):
        for case in ("flag", "folder", "name", "archive"):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as temp:
                args, files, archive = self.fixture(Path(temp).resolve())
                if case == "flag":
                    args.allow_local_packages = False
                elif case == "folder":
                    args.manifest.write_text(json.dumps({"dependencies": {"com.riseon.fixture": "file:" + str(Path(temp).resolve())}}), encoding="utf-8")
                elif case == "name":
                    args.manifest.write_text(json.dumps({"dependencies": {"com.riseon.other": "file:" + archive.as_posix()}}), encoding="utf-8")
                else:
                    archive.write_bytes(b"not an archive")
                with patch.object(consumer, "run_unity") as run, self.assertRaises(ValueError):
                    consumer.check(args)
                run.assert_not_called()

    def test_cached_manifest_is_tied_to_its_archive_by_fingerprint_or_folder(self):
        digest = "9451494ba58094f54cc22950be50fbbc8a653f12"
        plain, marked = b'{"name":"a"}', json.dumps({"name": "a", "_fingerprint": digest}).encode()
        other = marked.replace(digest.encode(), b"0" * 40)
        for actual, folder, accepted in ((marked, "a@fixture", True), (plain, "a@9451494ba580", True),
                                         (other, "a@9451494ba580", False), (plain, "a@000000000000", False),
                                         (plain, "a@", False), (plain, "a", False)):
            with self.subTest(actual=actual, folder=folder):
                self.assertEqual(consumer.cached_manifest(actual, Path(folder), digest), {"name": "a"} if accepted else None)

    def test_changed_cache_input_and_lock_do_not_pass(self):
        for case in ("cache", "archive", "source", "path", "fingerprint"):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as temp:
                args, files, archive = self.fixture(Path(temp).resolve())
                with patch.object(consumer, "run_unity", side_effect=self.unity(args, files, archive, case)), patch.object(consumer, "registry_bytes", return_value={}):
                    self.assertEqual(consumer.check(args), 7)
                self.assertFalse((args.project / "Assets/Editor" / consumer.ASSET_HARNESS.name).exists())
