"""Analyzer contract fixtures; set RISEON_ANALYZER_DOTNET for real locked builds."""
import copy
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from riseon.git_process import run_git
from riseon import analyzers as ana, bytes_format, config, tooling_pin
from riseon.cli import main
from riseon.validate import Report, read_ref, read_worktree, validate_files
from test_tooling import good, write
from tooling_test_support import guard_user_wide_state
from riseon.dotnet_process import ISOLATION, dotnet_env

FIXTURE = Path(__file__).parent / "fixtures/analyzers"
PACK = {"name": "com.riseon.scene", "path": ".", "namespace": "RiseOn.Scene"}
MESSAGE = "Use RiseOn.Scene.SceneSdk instead of {0}; suppress locally with #pragma warning disable RSC1001."


def fixture(folder="."):
    pack = dict(PACK, path=folder)
    entry, source = ana.scaffold_files(pack, "Runtime/RiseOn.Scene.Core.asmdef")
    source.pop("Generator~/PackAnalyzer.cs")
    source["Generator~/ProbeAnalyzer.cs"] = (FIXTURE / "ProbeAnalyzer.cs").read_bytes()
    source["Generator~/Tests/Program.cs"] = (FIXTURE / "Program.cs").read_bytes()
    rules = [{"id": "RSC1001", "message": MESSAGE, "exemptAssemblies": ["RiseOn.Scene.Core", "RiseOn.Scene.Editor", "RiseOn.Scene.Adapter"],
              "severity": "Warning", "enabledByDefault": True}]
    entry["diagnostics"] = rules
    source[entry["inventory"]] = json.dumps({"schemaVersion": 1, "sdk": [{"assembly": "Vendor.Sdk", "version": "fixture"}], "diagnostics": rules}).encode()
    entry["inputs"] = sorted(p for p in source if not p.endswith(".meta"))
    entry["sourceSha256"] = ana.digest({p: source[p] for p in entry["inputs"]})
    pack["analyzers"] = [entry]
    settings = {"schemaVersion": 1, "repository": "riseongamestudio/Fixture", "packages": [pack]}
    prefix = "" if folder == "." else folder + "/"
    files = good(folder, pack["name"], pack["namespace"])
    files[prefix + "Runtime/RiseOn.Scene.Core.asmdef"] = files.pop(prefix + "Runtime/RiseOn.Scene.asmdef")
    asm = json.loads(files[prefix + entry["scope"]]); asm["name"] = asm["rootNamespace"] = "RiseOn.Scene.Core"
    files[prefix + entry["scope"]] = json.dumps(asm).encode()
    files[prefix + entry["scope"] + ".meta"] = files.pop(prefix + "Runtime/RiseOn.Scene.asmdef.meta")
    files.update({prefix + p: data for p, data in source.items()})
    files[prefix + entry["output"]] = b"MZ fixture binary; integration replaces with real build"
    files["riseon-pack.json"] = json.dumps(settings).encode()
    files["global.json"] = json.dumps(ana.SDK_PIN).encode()
    files[".github/workflows/analyzers.yml"] = b"""name: Analyzer checks
on: [push, pull_request]
jobs:
  analyzers:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/setup-python@v5
        with:
          python-version: '3.11'
      - uses: actions/setup-dotnet@v4
        with:
          dotnet-version: '8.0.408'
      - run: python tools/riseon.py analyzers check --root . --ref HEAD
"""
    if folder == ".":
        files["global.json.meta"] = b"fileFormatVersion: 2\nguid: 1234567890abcdef1234567890abcdef\n"
    return files, settings, entry


def errors(files, settings):
    report = Report("fixture")
    ana.static_check(files, settings, report)
    return {d.code for d in report.diagnostics if d.severity == "error"}


class AnalyzerContractTests(unittest.TestCase):
    def test_registry_has_disjoint_ranges_and_reserved_legacy_ids(self):
        registry = ana.registry()
        self.assertEqual(len(registry["packs"]), 20)
        prefixes = [p["prefix"] for p in registry["packs"].values()]
        self.assertEqual(len(set(prefixes)), len(prefixes))
        self.assertEqual(registry["reservedLegacy"]["com.riseon.transitions"], ["RTR001", "RTR002", "RTR003", "RTR004"])
        self.assertIn("com.riseon.notifications", registry["unallocated"])
        self.assertEqual(registry["packs"]["com.riseon.remoteconfig"]["prefix"], "RRC")
        self.assertNotIn("com.riseon.firebase.remoteconfig", registry["packs"])

    def test_scaffold_root_and_monorepo_validate(self):
        for folder in (".", "Core"):
            files, settings, _ = fixture(folder)
            self.assertEqual(errors(files, settings), set())
            self.assertEqual(config.load(files["riseon-pack.json"]), settings)
            report = validate_files(files, repository="riseongamestudio/Fixture")
            self.assertEqual(report.exit_code, 0, report.to_dict())
            for p, data in files.items():
                if p.endswith(".cs"):
                    self.assertEqual(bytes_format.inspect(data), [], p)

    def test_schema_rejects_ambiguous_or_untrusted_declarations(self):
        _, settings, entry = fixture()
        mutations = [lambda e: e.update(output="../escape.dll"), lambda e: e.update(scope="/Runtime/Scope.asmdef"),
                     lambda e: e.update(inputs=["Generator~/*.cs"]), lambda e: e.update(inputs=[None]),
                     lambda e: e.update(project=4), lambda e: e.update(helperSha256=None),
                     lambda e: e["diagnostics"][0].update(id="BOOT001"),
                     lambda e: e["diagnostics"][0].update(id="RIP1001"),
                     lambda e: e["diagnostics"][0].update(id="RSC2000"),
                     lambda e: e["diagnostics"][0].update(message="Use an API"),
                     lambda e: e["diagnostics"][0].update(severity="Error"),
                     lambda e: e["diagnostics"][0].update(enabledByDefault=False),
                     lambda e: e["diagnostics"][0].update(exemptAssemblies=["RiseOn.*"]),
                     lambda e: e["diagnostics"][0].update(exemptAssemblies=["*.Tests"]),
                     lambda e: e.update(unknown=True), lambda e: e.update(diagnostics=[None])]
        for mutation in mutations:
            value = copy.deepcopy(settings)
            mutation(value["packages"][0]["analyzers"][0])
            with self.subTest(value=value), self.assertRaises(ValueError):
                config.load(json.dumps(value).encode())
        value = copy.deepcopy(settings)
        value["packages"][0]["analyzers"].append(copy.deepcopy(entry))
        with self.assertRaises(ValueError):
            config.load(json.dumps(value).encode())

    def test_missing_files_stale_fingerprints_and_unlisted_inputs(self):
        files, settings, entry = fixture()
        for path in (*entry["inputs"], entry["output"], entry["output"] + ".meta", entry["scope"]):
            changed = dict(files); del changed[path]
            with self.subTest(path=path):
                self.assertIn("E_ANALYZER_MISSING", errors(changed, settings))
        changed = dict(files); changed["Generator~/ProbeAnalyzer.cs"] += b" "
        self.assertIn("E_ANALYZER_FINGERPRINT", errors(changed, settings))
        changed["Generator~/Unlisted.cs"] = b"// unlisted"
        self.assertIn("E_ANALYZER_INPUTS", errors(changed, settings))
        changed = copy.deepcopy(settings); changed["packages"][0]["analyzers"][0]["helperSha256"] = "0" * 64
        self.assertIn("E_ANALYZER_HELPER", errors(files, changed))
        changed = dict(files); changed[entry["inventory"]] = b"{}"
        self.assertIn("E_ANALYZER_INVENTORY", errors(changed, settings))

    def test_sdk_lock_import_overrides_and_dll_are_checked(self):
        files, settings, entry = fixture()
        changes = {"global.json": b'{}', "Generator~/packages.lock.json": b'{}', entry["output"]: b"not a DLL",
                   entry["project"]: b'<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutDir>../../Runtime</OutDir></PropertyGroup></Project>'}
        for path, data in changes.items():
            changed = dict(files); changed[path] = data
            with self.subTest(path=path):
                self.assertTrue(errors(changed, settings) - {"E_ANALYZER_FINGERPRINT"})

    def test_importer_platforms_label_guid_and_scope(self):
        files, settings, entry = fixture()
        path = entry["output"] + ".meta"
        for data in (files[path].replace(b"enabled: 0", b"enabled: 1", 1), files[path].replace(b"RoslynAnalyzer", b"Other"),
                     files[path].replace(b"isExplicitlyReferenced: 1", b"isExplicitlyReferenced: 0"), b"[]", b"null"):
            changed = dict(files); changed[path] = data
            with self.subTest(meta=data):
                self.assertIn("E_ANALYZER_META", errors(changed, settings))
        changed = dict(files); changed["Runtime/Analyzer/Accidental.asmdef"] = b'{"name":"Nested"}'
        self.assertIn("E_ANALYZER_SCOPE", errors(changed, settings))
        changed = dict(files); changed["Runtime/Analyzer/Microsoft.CodeAnalysis.dll"] = b"MZ"
        self.assertIn("E_ANALYZER_DEPENDENCY", errors(changed, settings))

    def test_standard_check_calls_only_static_part_and_checks_duplicate_guids(self):
        files, _, entry = fixture()
        files["Runtime/Fixture.cs.meta"] = files[entry["output"] + ".meta"]
        with patch.object(ana.subprocess, "run", side_effect=AssertionError("No build in static check")):
            report = validate_files(files, repository="riseongamestudio/Fixture")
        self.assertTrue(any(d.code == "E_META" and "duplicate GUID" in d.message for d in report.diagnostics))
        files["Generator~/ProbeAnalyzer.cs"] += b" "
        report = validate_files(files, repository="riseongamestudio/Fixture")
        self.assertTrue(any(d.code == "E_ANALYZER_FINGERPRINT" for d in report.diagnostics))

    def test_static_check_is_byte_only_and_no_analyzers_does_not_require_sdk(self):
        files = good()
        self.assertEqual(validate_files(files, repository="riseongamestudio/Fixture").exit_code, 0)
        with tempfile.TemporaryDirectory() as root:
            files, settings, _ = fixture(); write(root, files)
            before = read_worktree(root)
            report = Report("fixture"); ana.static_check(before, settings, report)
            self.assertEqual(read_worktree(root), before)
        with patch.object(ana.subprocess, "run", side_effect=AssertionError("No SDK needed")):
            self.assertTrue(ana.run_checks(Path.cwd(), {}, {"packages": []})["ok"])

    def test_bundle_covers_helpers_templates_and_canonical_launcher(self):
        root = Path(__file__).resolve().parents[1]
        spec = importlib.util.spec_from_file_location("launcher", root / "tools/riseon.py")
        launcher = importlib.util.module_from_spec(spec); spec.loader.exec_module(launcher)
        files = {p.relative_to(root).as_posix(): p.read_bytes() for p in launcher.bundle_files(root)}
        fingerprint = tooling_pin.fingerprint(files, True)
        for path in ("tools/analyzers/Shared/AnalyzerUtils.cs", "tools/analyzers/AssemblyInfo.cs", "tools/analyzers/Analyzer.props", "tools/analyzers/Templates/Analyzer.csproj.template", "tools/riseon.py"):
            changed = dict(files); changed[path] += b" "
            self.assertNotEqual(tooling_pin.fingerprint(changed, True), fingerprint, path)
        launcher.verify(root, {"sha256": fingerprint})

    def test_scaffold_and_fingerprint_cli_are_explicit_and_keep_guids(self):
        with tempfile.TemporaryDirectory() as root:
            files = good(name=PACK["name"], namespace=PACK["namespace"])
            files["riseon-pack.json"] = json.dumps({"schemaVersion": 1, "repository": "riseongamestudio/Fixture", "packages": [PACK]}).encode()
            write(root, files)
            arguments = ["--root", root, "--pack", PACK["name"]]
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(main(["analyzers", "scaffold", *arguments, "--scope", "Runtime/RiseOn.Scene.asmdef", "--dry-run"]), 0)
                self.assertEqual(read_worktree(root), files)
                self.assertEqual(main(["analyzers", "scaffold", *arguments, "--scope", "Runtime/RiseOn.Scene.asmdef", "--apply"]), 0)
                staged = read_worktree(root)
                settings = config.load(staged["riseon-pack.json"])
                entry = settings["packages"][0]["analyzers"][0]
                self.assertEqual(errors(staged, settings), {"E_ANALYZER_MISSING"})
                metadata = staged[entry["output"] + ".meta"]
                source = Path(root) / "Generator~/PackAnalyzer.cs"
                source.write_bytes(source.read_bytes() + b" ")
                before = read_worktree(root)
                self.assertEqual(main(["analyzers", "fingerprint", *arguments, "--dry-run"]), 0)
                self.assertEqual(read_worktree(root), before)
                self.assertEqual(main(["analyzers", "fingerprint", *arguments, "--apply"]), 0)
                after = read_worktree(root)
                self.assertEqual(after[entry["output"] + ".meta"], metadata)
                self.assertEqual(errors(after, config.load(after["riseon-pack.json"])), {"E_ANALYZER_MISSING"})

    def test_every_dotnet_call_suppresses_user_wide_first_run_writes(self):
        files, settings, _ = fixture()
        hostile = {key: "true" if value == "false" else "0" for key, value in ISOLATION.items()}
        self.assertEqual({key: dotnet_env(hostile, **hostile)[key] for key in ISOLATION}, ISOLATION)
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, hostile):
            with patch.object(ana.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, b"9.0.321\n", b"")) as run:
                ana.run_checks(root, files, settings)
            env = run.call_args.kwargs["env"]
            self.assertEqual({key: env[key] for key in ISOLATION}, ISOLATION)
            self.assertTrue(env["DOTNET_CLI_HOME"])

    def test_wrong_sdk_or_checkout_temp_fails_before_build(self):
        files, settings, _ = fixture()
        with tempfile.TemporaryDirectory() as root:
            with patch.object(ana.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, b"9.0.321\n", b"")) as run:
                result = ana.run_checks(root, files, settings)
                self.assertEqual(run.call_count, 1)
                self.assertIn("E_ANALYZER_SDK", {d["code"] for d in result["diagnostics"]})
            with patch.object(ana.tempfile, "gettempdir", return_value=root), self.assertRaisesRegex(ValueError, "outside checkout"):
                ana.run_checks(root, files, settings)


@unittest.skipUnless(os.environ.get("RISEON_ANALYZER_DOTNET"), "Set RISEON_ANALYZER_DOTNET for SDK 8.0.408 integration")
class AnalyzerBuildTests(unittest.TestCase):
    def setUp(self):
        guard_user_wide_state(self)

    def test_new_scaffold_can_build_and_export_without_an_existing_dll(self):
        with tempfile.TemporaryDirectory(prefix="riseon-scaffold-") as root, tempfile.TemporaryDirectory(prefix="riseon-export-") as exported:
            files = good(name=PACK["name"], namespace=PACK["namespace"])
            files["riseon-pack.json"] = json.dumps({"schemaVersion": 1, "repository": "riseongamestudio/Fixture", "packages": [PACK]}).encode()
            write(root, files)
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(main(["analyzers", "scaffold", "--root", root, "--pack", PACK["name"], "--scope", "Runtime/RiseOn.Scene.asmdef", "--apply"]), 0)
                before = read_worktree(root)
                self.assertEqual(main(["analyzers", "build", "--root", root, "--pack", PACK["name"], "--output-directory", exported, "--dotnet", os.environ["RISEON_ANALYZER_DOTNET"]]), 0)
                self.assertEqual(read_worktree(root), before)
                dll = Path(exported) / "Runtime/Analyzer/RiseOn.Scene.Analyzers.dll"
                self.assertTrue(dll.read_bytes().startswith(b"MZ"))

    def test_real_binary_parity_semantics_and_failures_leave_checkout_unchanged(self):
        dotnet = os.environ["RISEON_ANALYZER_DOTNET"]
        with tempfile.TemporaryDirectory(prefix="riseon-fixture-build-") as initial, tempfile.TemporaryDirectory(prefix="riseon-fixture-checkout-") as root:
            files, settings, entry = fixture()
            write(initial, files)
            props = ["-p:RiseOnAnalyzerTooling=" + ana.ASSETS.as_posix(), "-p:RiseOnAnalyzerRepositoryRoot=" + Path(initial).as_posix()]
            # First produce an independent baseline, then check a clean fake Git checkout.
            result = subprocess.run([dotnet, "build", entry["project"], "-c", "Release", *props], cwd=initial, env=dotnet_env(DOTNET_CLI_HOME=str(Path(initial) / "home")), capture_output=True, timeout=300)
            self.assertEqual(result.returncode, 0, (result.stdout + result.stderr).decode(errors="replace"))
            files[entry["output"]] = (Path(initial) / "Generator~/bin/Release/netstandard2.0/RiseOn.Scene.Analyzers.dll").read_bytes()
            # PDB identities include the compiler host runtime, even with a pinned SDK.
            image = files[entry["output"]]
            pe = struct.unpack_from("<I", image, 0x3c)[0]
            optional = pe + 24
            directories = optional + (96 if struct.unpack_from("<H", image, optional)[0] == 0x10b else 112)
            debug_rva, debug_size = struct.unpack_from("<II", image, directories + 6 * 8)
            sections = optional + struct.unpack_from("<H", image, pe + 20)[0]
            for index in range(struct.unpack_from("<H", image, pe + 6)[0]):
                virtual_size, rva, raw_size, raw = struct.unpack_from("<IIII", image, sections + index * 40 + 8)
                if rva <= debug_rva < rva + max(virtual_size, raw_size):
                    debug_offset = raw + debug_rva - rva
                    break
            self.assertEqual([struct.unpack_from("<I", image, debug_offset + offset + 12)[0]
                              for offset in range(0, debug_size, 28)], [16],
                             "DLL must contain only the reproducible marker, without CodeView/PDB checksum metadata")
            self.assertFalse((Path(initial) / "Generator~/bin/Release/netstandard2.0/RiseOn.Scene.Analyzers.pdb").exists())
            write(root, files)
            run_git("init", "-q", root, check=True)
            run_git("-C", root, "add", ".", check=True, capture_output=True)
            run_git("-C", root, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qm", "fixture", check=True)
            baseline = read_ref(root, "HEAD")
            before = read_worktree(root)
            result = ana.run_checks(root, files, settings, dotnet=dotnet, baseline=baseline)
            self.assertTrue(result["ok"], json.dumps(result, indent=2))
            self.assertEqual(result["analyzers"][0]["builtSha256"], (FIXTURE / "binary-sha256.txt").read_text(encoding="utf-8").strip(), "Pinned fixture DLL must be identical on Windows and Linux")
            self.assertIn("cases passed", result["analyzers"][0]["steps"][-1]["log"])
            print("Analyzer fixture SHA-256: " + result["analyzers"][0]["builtSha256"] + "; " + result["analyzers"][0]["steps"][-1]["log"].strip())
            self.assertEqual(read_worktree(root), before)
            stale = dict(baseline); stale[entry["output"]] = b"MZ stale committed binary"
            result = ana.run_checks(root, files, settings, dotnet=dotnet, baseline=stale)
            self.assertIn("E_ANALYZER_PARITY", {d["code"] for d in result["diagnostics"]})
            self.assertEqual(result["analyzers"][0]["steps"][-1]["exitCode"], 0)
            self.assertEqual(read_worktree(root), before)
            changed = dict(files)
            lock = "Generator~/packages.lock.json"
            content = json.loads(changed[lock])
            content["dependencies"][".NETStandard,Version=v2.0"]["Microsoft.CodeAnalysis.CSharp"]["contentHash"] = "A" * 88
            changed[lock] = json.dumps(content).encode()
            changed_settings = copy.deepcopy(settings)
            changed_settings["packages"][0]["analyzers"][0]["sourceSha256"] = ana.digest({p: changed[p] for p in entry["inputs"]})
            result = ana.run_checks(root, changed, changed_settings, dotnet=dotnet, baseline=baseline)
            self.assertIn("E_ANALYZER_BUILD", {d["code"] for d in result["diagnostics"]})
            self.assertEqual(read_worktree(root), before)
            changed = dict(files)
            changed["Generator~/Tests/Program.cs"] = changed["Generator~/Tests/Program.cs"].replace(b"return 0;", b"return 1;")
            changed_settings["packages"][0]["analyzers"][0]["sourceSha256"] = ana.digest({p: changed[p] for p in entry["inputs"]})
            result = ana.run_checks(root, changed, changed_settings, dotnet=dotnet, baseline=baseline)
            self.assertIn("E_ANALYZER_TEST", {d["code"] for d in result["diagnostics"]})
            self.assertEqual(read_worktree(root), before)


if __name__ == "__main__":
    unittest.main()
