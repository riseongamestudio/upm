"""Compiler diagnostics stay separate from Unity service noise and import failures."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import test_existing_consumer
from riseon import asset_import, compiler_log, consumer, sandbox, upgrade_game


NOISE = """Unexpected exception in HttpConnection.ProcessRequestsAsync.
System.IO.IOException: Pipe is broken.
   at System.IO.Pipes.PipeStream.CheckWriteOperations()
Unity.ILPP.Runner.ILPostProcessingRunner:PostProcess()
[Worker0] Retrying after failed connection
Documentation mentions error CS0246: Missing type
Assets/source.cs(4): error CS0246: Missing column
Assets/source.cs(4,8): warning CS0168: unused variable
Scripts have compiler errors.
"""


class CompilerLogTests(unittest.TestCase):
    def test_recorded_cache_purge_interleaving_preserves_strict_requirement_checks(self):
        text = (Path(__file__).parent / "fixtures/unity-cache-purge-compiler.txt").read_text(encoding="utf-8")
        expected_line = text.split("Library", 1)[1]
        expected_line = "Library" + expected_line.strip()
        self.assertEqual(compiler_log.errors(text), [expected_line])
        source = compiler_log.ERROR.fullmatch(expected_line)["path"]
        expected = [{"namespace": "RiseOn.Auth", "paths": [source]}]
        self.assertEqual(sandbox.no_odin_errors(text, expected, Path.cwd()), (True, [expected_line]))
        for extra in ("Assets/source.cs(1,2): error CS0246: Missing type",
                      "Assets/source.cs(1,2): error CS1029: RiseOn.Auth needs Odin Inspector",
                      "Unexpected failure: " + text.strip(),
                      text.replace("CS1029", "CS0246"),
                      text.replace("RiseOn.Auth", "RiseOn.Other")):
            self.assertFalse(sandbox.no_odin_errors(text + "\n" + extra, expected, Path.cwd())[0])
        prefix = "Total cache size after purge 267026308, took 00:00:01.1635572"
        self.assertEqual(compiler_log.errors(prefix), [])
        warning = "Assets/Editor/RiseOnAssetChecks.cs(1,2): warning CS0168: unused variable"
        self.assertEqual(compiler_log.harness_warnings(prefix + warning), [warning])

    def test_consumer_cache_purge_interleaving_does_not_hide_other_errors(self):
        for extra in ("", "Assets/source.cs(1,2): error CS0246: Missing type"):
            with self.subTest(extra=extra), tempfile.TemporaryDirectory() as temp:
                args = test_existing_consumer.ExistingConsumerTests().fixture(Path(temp).resolve())
                args.profile = "no-odin"
                (args.project / "Assets/Plugins/Sirenix/Sirenix.OdinInspector.Attributes.dll").unlink()
                (args.project / "ProjectSettings/ProjectSettings.asset").write_bytes(b"  scriptingDefineSymbols: {}\n")
                source = str(next((Path(temp) / "external pack/Editor/Requirements").glob("OdinInspector.cs")))
                text = ("Total cache size after purge 267026308, took 00:00:01.1635572" + source +
                        "(4,8): error CS1029: RiseOn.Fixture needs Odin Inspector\n" + extra)
                def unity(exe, arguments, log, timeout):
                    log.write_bytes(text.encode())
                    return 1
                with patch.object(consumer, "run_unity", side_effect=unity), patch.object(consumer, "registry_bytes", return_value={}), contextlib.redirect_stdout(io.StringIO()):
                    result = consumer.check(args)
                self.assertEqual(result, 7 if extra else 0)

    def test_only_located_csharp_errors_are_diagnostics(self):
        real = [r"Library\PackageCache\com.riseon.localization@5356a30ab7d8\Editor\Requirements\OdinInspector.cs(4,8): error CS1029: #error: 'RiseOn.Localization needs Odin Inspector. Install it from the Asset Store.'",
                "D:/project with spaces/Assets/source.cs(12,3): error CS0246: Missing type"]
        self.assertEqual(compiler_log.errors(NOISE + "\n".join(real)), real)
        self.assertEqual(compiler_log.errors(NOISE), [])
        self.assertEqual(upgrade_game.unity_log_errors(NOISE.replace("Scripts have compiler errors.\n", "")), [])
        self.assertEqual(upgrade_game.unity_log_errors(real[1]), [real[1]])

    def test_recorded_unity_ilpp_excerpt_does_not_add_compiler_errors(self):
        text = (Path(__file__).parent / "fixtures/unity-ilpp-noise.txt").read_text(encoding="utf-8")
        diagnostics = compiler_log.errors(text)
        self.assertEqual(len(diagnostics), 1)
        path = compiler_log.ERROR.fullmatch(diagnostics[0])["path"].replace("\\", "/")
        self.assertEqual(sandbox.no_odin_errors(text, [{"namespace": "RiseOn.Localization", "paths": [path]}], Path.cwd()), (True, diagnostics))

    def test_no_odin_accepts_only_expected_requirements_even_with_noise(self):
        path = "Packages/com.riseon.fixture/Editor/Requirements/OdinInspector.cs"
        expected = [{"namespace": "RiseOn.Fixture", "paths": [path]}]
        line = path + "(4,8): error CS1029: #error: 'RiseOn.Fixture needs Odin Inspector.'"
        self.assertEqual(sandbox.no_odin_errors(NOISE + line, expected, Path.cwd()), (True, [line]))
        for extra in ("Assets/source.cs(1,2): error CS0246: Missing type",
                      "Assets/source.cs(1,2): error CS1029: Another #error",
                      "Other/OdinInspector.cs(1,2): error CS1029: RiseOn.Fixture needs Odin Inspector"):
            self.assertFalse(sandbox.no_odin_errors(line + "\n" + extra, expected, Path.cwd())[0])
        self.assertFalse(sandbox.no_odin_errors(NOISE, expected, Path.cwd())[0])
        self.assertFalse(sandbox.no_odin_errors(line, [*expected, {"namespace": "RiseOn.Other", "paths": []}], Path.cwd())[0])
        self.assertTrue(asset_import.errors("Failed to import Assets/broken.asset"))

    def test_consumer_no_odin_keeps_noise_out_but_rejects_real_errors(self):
        for extra, status in (("", 1), ("Assets/source.cs(1,2): error CS0246: Missing type", 1),
                              ("Failed to import Assets/broken.asset", 1), ("", 0), ("", 2)):
            with self.subTest(extra=extra, status=status), tempfile.TemporaryDirectory() as temp:
                args = test_existing_consumer.ExistingConsumerTests().fixture(Path(temp).resolve())
                args.profile = "no-odin"
                (args.project / "Assets/Plugins/Sirenix/Sirenix.OdinInspector.Attributes.dll").unlink()
                (args.project / "ProjectSettings/ProjectSettings.asset").write_bytes(b"  scriptingDefineSymbols: {}\n")
                requirement = str(next((Path(temp) / "external pack/Editor/Requirements").glob("OdinInspector.cs"))).replace("\\", "/")
                text = NOISE + requirement + "(4,8): error CS1029: RiseOn.Fixture needs Odin Inspector\n" + extra
                def unity(exe, arguments, log, timeout):
                    log.write_bytes(text.encode())
                    return status
                with patch.object(consumer, "run_unity", side_effect=unity), patch.object(consumer, "registry_bytes", return_value={}), contextlib.redirect_stdout(io.StringIO()):
                    result = consumer.check(args)
                self.assertEqual(result, 0 if not extra and status == 1 else 7)
                report = json.loads((args.output / "consumer.json").read_bytes())
                self.assertTrue(all(compiler_log.ERROR.fullmatch(line) for line in report["compilerDiagnostics"]))
