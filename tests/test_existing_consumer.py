"""Explicit existing consumers keep local dependencies visible in evidence."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_tooling import good, write
from riseon import consumer
from riseon.cli import create_parser
from tooling_test_support import complete_batch_fixture


class ExistingConsumerTests(unittest.TestCase):
    def fixture(self, root):
        project = root / "project"
        local = root / "external pack"
        write(local, good())
        manifest = {"dependencies": {"com.riseon.fixture": "file:" + local.as_posix()}}
        write(project, {"Packages/manifest.json": json.dumps(manifest).encode(),
                        "Packages/packages-lock.json": json.dumps({"dependencies": {"com.riseon.fixture": {
                            "source": "local", "version": "file:" + local.as_posix(), "dependencies": {}}}}).encode(),
                        "ProjectSettings/ProjectVersion.txt": b"m_EditorVersion: 6000.3.19f1\n",
                        "ProjectSettings/ProjectSettings.asset": b"  scriptingDefineSymbols:\n    Standalone: ODIN_INSPECTOR_4_1\n",
                        "Assets/Plugins/Sirenix/Sirenix.OdinInspector.Attributes.dll": b"licensed fixture double",
                        "Library/ScriptAssemblies/RiseOn.Fixture.dll": b"compiled fixture double"})
        return create_parser().parse_args(["consumer-check", "--project", str(project), "--manifest", str(project / "Packages/manifest.json"),
                                          "--output", str(root / "evidence"), "--unity", str(root / "Unity.exe"), "--profile", "odin",
                                          "--existing-project", "--allow-local-packages"])

    def test_existing_external_file_dependency_runs_full_pipeline_without_recreation(self):
        with tempfile.TemporaryDirectory() as temp:
            args = self.fixture(Path(temp).resolve())
            protected = [args.project / p for p in ("Packages/manifest.json", "Packages/packages-lock.json", "ProjectSettings/ProjectSettings.asset")]
            before = {p: p.read_bytes() for p in protected}
            def unity(exe, arguments, log, timeout):
                self.assertNotIn("-createProject", arguments)
                log.write_bytes(b"Import completed successfully\n")
                complete_batch_fixture(arguments)
                if "-riseonAssetResult" in arguments:
                    Path(arguments[arguments.index("-riseonAssetResult") + 1]).write_text('{"ok": true}', encoding="utf-8")
                return 0
            with patch.object(consumer, "run_unity", side_effect=unity) as run, patch.object(consumer, "registry_bytes", return_value={}) as registry:
                self.assertEqual(consumer.check(args), 0)
            self.assertEqual(run.call_count, 1)
            self.assertEqual(registry.call_args.args[1], {})
            report = json.loads((args.output / "consumer.json").read_bytes())
            self.assertFalse(report["freshProject"])
            self.assertFalse(report["registryOnly"])
            self.assertEqual(set(report["localPackages"]), {"com.riseon.fixture"})
            self.assertEqual(before, {p: p.read_bytes() for p in protected})
            self.assertFalse((args.project / "Assets/Editor" / consumer.ASSET_HARNESS.name).exists())

    def test_explicit_flags_manifest_and_external_output_are_required_before_unity(self):
        for case in ("new", "no-local", "manifest", "output", "odin-source"):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as temp:
                args = self.fixture(Path(temp).resolve())
                if case == "new": args.existing_project = False
                if case == "no-local": args.allow_local_packages = False
                if case == "output": args.output = args.project / "evidence"
                if case == "odin-source": args.odin_source = Path(temp)
                if case == "manifest":
                    args.manifest = Path(temp) / "other.json"
                    args.manifest.write_text('{"dependencies":{"com.riseon.fixture":"1.0.0"}}', encoding="utf-8")
                with patch.object(consumer, "run_unity") as run, self.assertRaises(ValueError):
                    consumer.check(args)
                run.assert_not_called()

    def test_import_errors_still_fail_and_cleanup_harness(self):
        with tempfile.TemporaryDirectory() as temp:
            args = self.fixture(Path(temp).resolve())
            def unity(exe, arguments, log, timeout):
                log.write_bytes(b"Failed to import Assets/broken.asset\n")
                complete_batch_fixture(arguments)
                return 0
            with patch.object(consumer, "run_unity", side_effect=unity), patch.object(consumer, "registry_bytes", return_value={}):
                self.assertEqual(consumer.check(args), 7)
            self.assertFalse((args.project / "Assets/Editor" / consumer.ASSET_HARNESS.name).exists())

    def test_any_warning_from_harness_blocks_consumer_in_both_unity_phases(self):
        for phase in ("batched-import-and-force-import",):
            for code in ("RODA001", "ROXX999", "CS0168", "PACK_IO01"):
                with self.subTest(phase=phase, code=code), tempfile.TemporaryDirectory() as temp:
                    args = self.fixture(Path(temp).resolve())
                    def unity(exe, arguments, log, timeout):
                        force = "-riseonAssetResult" in arguments
                        text = f"Assets/Editor/RiseOnAssetChecks.cs(44,17): warning {code}: harness warning\n"
                        log.write_text(text, encoding="utf-8")
                        complete_batch_fixture(arguments)
                        if force:
                            Path(arguments[arguments.index("-riseonAssetResult") + 1]).write_text('{"ok":true}', encoding="utf-8")
                        return 0
                    with patch.object(consumer, "run_unity", side_effect=unity), patch.object(consumer, "registry_bytes", return_value={}):
                        self.assertEqual(consumer.check(args), 7)
                    self.assertEqual(len(json.loads((args.output / "consumer.json").read_bytes())["harnessWarnings"]), 1)
