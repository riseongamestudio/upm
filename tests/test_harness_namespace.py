"""Compile the real Unity harnesses with RiseOn.Debug, then exercise their failure reports."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from riseon.dotnet_process import dotnet_env
from tooling_test_support import guard_user_wide_state


class HarnessNamespaceTests(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("RISEON_ANALYZER_DOTNET"), "Set RISEON_ANALYZER_DOTNET to run the real C# compiler")
    def test_real_harnesses_report_failures_with_a_sibling_debug_namespace(self):
        guard_user_wide_state(self)
        root = Path(__file__).resolve().parents[1]
        dotnet = os.environ["RISEON_ANALYZER_DOTNET"]
        with tempfile.TemporaryDirectory(prefix="riseon-harness-shadow-") as temporary:
            project = Path(temporary)
            env = dotnet_env(DOTNET_CLI_HOME=str(project / "home"))
            for source in sorted((root / "tests/fixtures/harness-shadow").glob("*.cs")):
                shutil.copyfile(source, project / source.name)
            for name in ("RiseOnPackChecks.cs", "ResolveAndCheck.cs"):
                shutil.copyfile(root / "sandbox/Editor" / name, project / name)
            (project / "global.json").write_text(json.dumps({"sdk": {"version": "8.0.408", "rollForward": "latestFeature", "allowPrerelease": False}}), encoding="utf-8")
            (project / "Probe.csproj").write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType><TargetFramework>net8.0</TargetFramework><NuGetAudit>false</NuGetAudit></PropertyGroup></Project>', encoding="utf-8")
            build = subprocess.run([dotnet, "build", "--nologo", "--verbosity", "quiet", "--disable-build-servers"], cwd=project, env=env, capture_output=True, timeout=120)
            self.assertEqual(build.returncode, 0, (build.stdout + build.stderr).decode("utf-8", "replace"))
            expected = project / "expected.json"
            expected.write_text('{"assemblies":[]}', encoding="utf-8")
            result = project / "result.json"
            run = subprocess.run([dotnet, str(project / "bin/Debug/net8.0/Probe.dll"), "-riseonTarget", "Android", "-riseonPhase", "check", "-riseonExpected", str(expected), "-riseonResult", str(result)], cwd=project, env=env, capture_output=True, timeout=30)
            self.assertEqual(run.returncode, 0, (run.stdout + run.stderr).decode("utf-8", "replace"))
            self.assertIn(b"HARNESS_SHADOW_PASS", run.stdout)
            self.assertFalse(json.loads(result.read_bytes())["ok"])
            for name in ("RiseOnPackChecks.cs", "ResolveAndCheck.cs"):
                source = project / name
                source.write_bytes(source.read_bytes().replace(b"global::UnityEngine.Debug.LogException", b"Debug.LogException"))
            regression = subprocess.run([dotnet, "build", "--no-restore", "--nologo", "--verbosity", "quiet", "--disable-build-servers"], cwd=project, env=env, capture_output=True, timeout=120)
            self.assertNotEqual(regression.returncode, 0)
            self.assertIn(b"CS0234", regression.stdout + regression.stderr)
