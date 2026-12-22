"""Exercise target-specific expectations in the compiled production batch harness."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from riseon.dotnet_process import dotnet_env
from tooling_test_support import guard_user_wide_state

ROOT = Path(__file__).resolve().parents[1]


class BatchHarnessTests(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("RISEON_ANALYZER_DOTNET"), "Pinned SDK integration")
    def test_each_target_requires_only_its_own_assemblies_and_rejects_union(self):
        guard_user_wide_state(self)
        with tempfile.TemporaryDirectory(prefix="riseon-batch-targets-") as temporary:
            root = Path(temporary)
            stubs = (ROOT / "tests/fixtures/harness-shadow/UnityStubs.cs").read_text(encoding="utf-8-sig")
            stubs = stubs.replace("enum BuildTarget { Android }", "enum BuildTarget { Android, iOS }")
            stubs = stubs.replace("scriptCompilationFailed = true", "scriptCompilationFailed = false")
            stubs = stubs.replace("=> default;", """{
                var tester = Array.IndexOf(settings.extraScriptingDefines, "DEBUG_TOOLS") >= 0;
                if (Environment.GetEnvironmentVariable("PROBE_BROKEN") == (tester ? "Tester" : "Release")) return default;
                var names = tester ? new[] { "RiseOn.Runtime", "RiseOn." + settings.target, "RiseOn.Debug" } : new[] { "RiseOn.Runtime", "RiseOn." + settings.target };
                foreach (var name in names) System.IO.File.WriteAllText(System.IO.Path.Combine(output, name + ".dll"), "");
                return new ScriptCompilationResult { assemblies = System.Array.AsReadOnly(System.Array.ConvertAll(names, name => name + ".dll")) };
            }""")
            stubs = stubs.replace("=> Array.Empty<Assembly>();", """=> new[] {
                new Assembly { name="RiseOn.Runtime", outputPath="Runtime.dll", defines=new[]{"ODIN_INSPECTOR_4_1"} },
                new Assembly { name="RiseOn.Editor", outputPath="Editor.dll", defines=new[]{"ODIN_INSPECTOR_4_1"} }
            };""")
            (root / "Stubs.cs").write_text(stubs, encoding="utf-8")
            (root / "Harness.cs").write_bytes((ROOT / "sandbox/Editor/RiseOnPackChecks.cs").read_bytes())
            (root / "Program.cs").write_text(PROGRAM, encoding="utf-8")
            (root / "global.json").write_text('{"sdk":{"version":"8.0.408","rollForward":"disable"}}', encoding="utf-8")
            (root / "Probe.csproj").write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net8.0</TargetFramework><OutputType>Exe</OutputType></PropertyGroup></Project>', encoding="utf-8")
            env = dotnet_env(DOTNET_CLI_HOME=str(root / "home"))
            dotnet = os.environ["RISEON_ANALYZER_DOTNET"]
            build = subprocess.run([dotnet, "build", "--nologo", "--disable-build-servers"], cwd=root, env=env, capture_output=True, timeout=120)
            self.assertEqual(build.returncode, 0, (build.stdout + build.stderr).decode(errors="replace"))
            run = subprocess.run([dotnet, str(root / "bin/Debug/net8.0/Probe.dll")], cwd=root, env=env, capture_output=True, timeout=30)
            self.assertEqual(run.returncode, 0, (run.stdout + run.stderr).decode(errors="replace"))
            self.assertIn(b"BATCH_TARGETS_PASS", run.stdout)


PROGRAM = r'''
using System;
using System.IO;
using System.Reflection;
internal static class Program {
    private static int Main() {
        try {
            File.WriteAllText("Runtime.dll", "");
            File.WriteAllText("Editor.dll", "");
            var method = typeof(RiseOn.Sandbox.RiseOnPackChecks).GetMethod("CompileTarget", BindingFlags.NonPublic | BindingFlags.Static);
            var union = new[] { "RiseOn.Runtime", "RiseOn.Editor", "RiseOn.Android", "RiseOn.iOS" };
            foreach (var target in new[] { "Editor", "Android", "iOS" }) {
                Check(target, new[] { "RiseOn.Runtime", "RiseOn." + target }, true);
                Check(target, union, false);
                Check(target, null, false);
            }
            Check("Android", new[] { "RiseOn.Runtime", "RiseOn.Debug" }, true);
            foreach (var build in new[] { "Release", "Tester" }) {
                Environment.SetEnvironmentVariable("PROBE_BROKEN", build);
                Check("Android", new[] { "RiseOn.Runtime" }, false);
            }
            Environment.SetEnvironmentVariable("PROBE_BROKEN", null);
            PackageCoverage("OnlyExplicit", false);
            PackageCoverage("Other", true);
            Console.WriteLine("BATCH_TARGETS_PASS");
            return 0;
            void Check(string target, string[] expected, bool ok) {
                var result = method.Invoke(null, new object[] { target, expected });
                if ((bool)result.GetType().GetField("ok").GetValue(result) != ok)
                    throw new Exception("Wrong assembly expectation result for " + target);
            }
        } catch (Exception error) { Console.Error.WriteLine(error); return 1; }
    }
    private static void PackageCoverage(string packageAssembly, bool expected) {
        var owner = typeof(RiseOn.Sandbox.RiseOnPackChecks);
        object New(string name) => Activator.CreateInstance(owner.GetNestedType(name, BindingFlags.NonPublic), true);
        void Set(object obj, string field, object value) => obj.GetType().GetField(field).SetValue(obj, value);
        Array One(string name, object value) { var array = Array.CreateInstance(owner.GetNestedType(name, BindingFlags.NonPublic), 1); array.SetValue(value, 0); return array; }
        var state = New("BatchState"); var plan = New("BatchPlan"); var report = New("BatchResult");
        var operation = New("Operation"); var row = New("OperationResult"); var package = New("TestPackage");
        Set(package, "name", "fixture"); Set(package, "assemblies", new[]{packageAssembly});
        Set(plan, "operations", One("Operation", operation)); Set(plan, "expectedTestPackages", One("TestPackage", package));
        Set(plan, "resultPath", "coverage-result.json");
        Set(row, "ok", true); Set(row, "passed", 1);
        Set(row, "testAssemblies", new[]{"OnlyExplicit", "Other"});
        Set(row, "compiledTestAssemblies", new[]{"OnlyExplicit", "Other"});
        Set(row, "discoveredTestSuites", new[] {
            new RiseOn.Sandbox.RiseOnPackChecks.TestSuite { assembly="OnlyExplicit", cases=new[] {
                new RiseOn.Sandbox.RiseOnPackChecks.TestCase { disposition="excluded-explicit" } } },
            new RiseOn.Sandbox.RiseOnPackChecks.TestSuite { assembly="Other", cases=new[] {
                new RiseOn.Sandbox.RiseOnPackChecks.TestCase { disposition="required" } } }
        });
        Set(report, "operations", One("OperationResult", row)); Set(state, "report", report); Set(state, "plan", plan);
        Set(state, "statePath", "coverage-state.json");
        owner.GetField("state", BindingFlags.NonPublic | BindingFlags.Static).SetValue(null, state);
        owner.GetMethod("Advance", BindingFlags.NonPublic | BindingFlags.Static).Invoke(null, null);
        if ((bool)report.GetType().GetField("ok").GetValue(report) != expected)
            throw new Exception("Explicit-only package bypassed the native zero-test gate");
    }
}
'''
