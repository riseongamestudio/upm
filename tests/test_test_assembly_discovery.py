"""Package declarations and semantic Unity test discovery must agree."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
import json

from tools.riseon import sandbox, unity_process
from riseon.dotnet_process import dotnet_env
from tooling_test_support import guard_user_wide_state

ROOT = Path(__file__).resolve().parents[1]


class TestAssemblyDiscoveryTests(unittest.TestCase):
    def test_all_release_packages_declare_assemblies_without_guessing_modes(self):
        inventory = [dict(name=name, testAssemblies=[name + ".Helper"],
                          assemblies=[dict(name=name + suffix) for suffix in (".Helper", ".Runtime")])
                     for name in ("Local.One", "Local.Two", "Dependency")]
        self.assertEqual(sandbox.test_packages(inventory, {"Local.One", "Local.Two"}), [
            dict(name=name, assemblies=[name + ".Helper"], candidateAssemblies=[name + ".Helper", name + ".Runtime"])
            for name in ("Local.One", "Local.Two")])

    def test_zero_package_tests_cannot_be_hidden_by_other_packages_or_placeholders(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            steps = [{"name": mode, "kind": mode, "packageTestAssemblies": ["Pack.Tests", "Other.Tests"]}
                     for mode in ("editmode", "playmode")]
            def launch(*args):
                plan = json.loads((root / "gate.batch-plan.json").read_bytes())
                rows = [dict(step, ok=True, passed=1, failed=0, testAssemblies=["Other.Tests"], compiledTestAssemblies=["Pack.Tests", "Other.Tests"])
                        for step in steps]
                Path(plan["resultPath"]).write_text(json.dumps(dict(ok=True, planId=plan["planId"], operations=rows)))
                return 0
            with self.assertRaisesRegex(ValueError, "incomplete or failed"):
                unity_process.run_batch(Path("Unity"), root, steps, root / "gate.log", 30, launcher=launch,
                    expected_test_packages=[{"name": "com.riseon.pack", "assemblies": ["Pack.Tests"]},
                                            {"name": "com.riseon.other", "assemblies": ["Other.Tests"]}])

    def test_standalone_requested_tests_cannot_return_an_empty_phase(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            step = {"name": "tests", "kind": "editmode"}
            def launch(*args):
                plan = json.loads((root / "gate.batch-plan.json").read_bytes())
                row = dict(step, ok=True, empty=True, passed=0, failed=0,
                           testAssemblies=[], compiledTestAssemblies=[])
                Path(plan["resultPath"]).write_text(json.dumps(dict(ok=True, planId=plan["planId"], operations=[row])))
                return 0
            with self.assertRaisesRegex(ValueError, "incomplete or failed"):
                unity_process.run_batch(Path("Unity"), root, [step], root / "gate.log", 30, launcher=launch)

    def test_package_coverage_cannot_drop_a_mode_or_narrow_owned_assemblies(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            packages = [dict(name="com.riseon.pack", assemblies=["Tests"], candidateAssemblies=["Tests", "Odd.Runtime"])]
            complete = [dict(name=mode, kind=mode, packageTestAssemblies=["Tests", "Odd.Runtime"])
                        for mode in ("editmode", "playmode")]
            def launch(*args):
                self.fail("Invalid package coverage reached Unity")
            for steps in (complete[:1], [dict(item, packageTestAssemblies=["Tests"]) for item in complete],
                          [dict(item, testNames=["OneTest"]) for item in complete]):
                with self.subTest(steps=steps), self.assertRaises(ValueError):
                    unity_process.run_batch(Path("Unity"), root, steps, root / "gate.log", 30,
                                            launcher=launch, expected_test_packages=packages)

    @unittest.skipUnless(os.environ.get("RISEON_ANALYZER_DOTNET"), "Pinned SDK integration")
    def test_semantic_discovery_rejects_zero_and_missing_package_tests(self):
        guard_user_wide_state(self)
        with tempfile.TemporaryDirectory(prefix="riseon-package-tests-") as temporary:
            root = Path(temporary)
            (root / "Adapter.cs").write_bytes((ROOT / "sandbox/Editor/RiseOnBatchTests.cs").read_bytes())
            (root / "Probe.cs").write_text(PROGRAM, encoding="utf-8")
            (root / "global.json").write_text('{"sdk":{"version":"8.0.408","rollForward":"disable"}}', encoding="utf-8")
            (root / "Probe.csproj").write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net8.0</TargetFramework><OutputType>Exe</OutputType></PropertyGroup></Project>', encoding="utf-8")
            dotnet = os.environ["RISEON_ANALYZER_DOTNET"]
            env = dotnet_env(DOTNET_CLI_HOME=str(root / "home"))
            for command in ([dotnet, "build", "--nologo", "--disable-build-servers"],
                            [dotnet, str(root / "bin/Debug/net8.0/Probe.dll")]):
                run = subprocess.run(command, cwd=root, env=env, capture_output=True, timeout=120)
                self.assertEqual(run.returncode, 0, (run.stdout + run.stderr).decode(errors="replace"))


PROGRAM = r'''
using System;
using System.Collections.Generic;
using UnityEditor.TestTools.TestRunner.Api;
namespace UnityEditor.Compilation {
    public enum AssembliesType { Editor }
    public class Assembly { public string name; }
    public static class CompilationPipeline {
        public static Assembly[] GetAssemblies(AssembliesType type) => new[]{new Assembly { name="Odd.Name" }};
    }
}
namespace UnityEngine {
    public class ScriptableObject { public static T CreateInstance<T>() where T : new() => new T(); }
}
namespace UnityEditor.TestTools.TestRunner.Api {
    [Flags] public enum TestMode { EditMode = 1, PlayMode = 2 }
    public enum RunState { Runnable, Explicit, Ignored, Skipped, NotRunnable }
    public interface ITestAdaptor {
        string Name { get; } bool IsTestAssembly { get; } TestMode TestMode { get; }
        string FullName { get; } bool IsSuite { get; } RunState RunState { get; } string SkipReason { get; }
        int TestCaseCount { get; } bool HasChildren { get; } IEnumerable<ITestAdaptor> Children { get; }
    }
    public interface ITestResultAdaptor {
        ITestAdaptor Test { get; } int PassCount { get; } int FailCount { get; } int InconclusiveCount { get; }
        string Message { get; } bool HasChildren { get; } IEnumerable<ITestResultAdaptor> Children { get; }
    }
    public interface ICallbacks {
        void RunStarted(ITestAdaptor test); void TestStarted(ITestAdaptor test);
        void TestFinished(ITestResultAdaptor result); void RunFinished(ITestResultAdaptor result);
    }
    public class Filter { public TestMode testMode; public string[] assemblyNames, testNames; }
    public class ExecutionSettings { public Filter[] filters; public ExecutionSettings(params Filter[] f) { filters = f; } }
    public class Node : ITestAdaptor {
        public string Name { get; set; } public bool IsTestAssembly { get; set; } = true;
        public string FullName => Name;
        public bool IsSuite => Nodes != null;
        public RunState RunState { get; set; } = RunState.Runnable;
        public string SkipReason => "fixture reason";
        public TestMode TestMode { get; set; } = TestMode.EditMode;
        public int TestCaseCount { get; set; } = 1;
        public Node[] Nodes;
        public bool HasChildren => Nodes != null;
        public IEnumerable<ITestAdaptor> Children => Nodes ?? Array.Empty<Node>();
    }
    public class TestRunnerApi {
        public static ITestAdaptor Root;
        public static string[] Executed;
        public static ExecutionSettings Settings;
        public void RegisterCallbacks(ICallbacks callback) { }
        public void UnregisterCallbacks(ICallbacks callback) { }
        public void RetrieveTestList(TestMode mode, Action<ITestAdaptor> callback) { callback(Root); }
        public void Execute(ExecutionSettings settings) { Settings = settings; Executed = System.Linq.Enumerable.ToArray(System.Linq.Enumerable.SelectMany(settings.filters, f => f.assemblyNames)); }
        public static void SaveResultToFile(ITestResultAdaptor result, string path) { }
    }
}
namespace RiseOn.Sandbox {
    public static class RiseOnPackChecks {
        public static string Error; public static bool Empty; public static string[] Active; public static TestSuite[] Suites;
        public static void FailTests(string error) { Error = error; }
        public static void SkipTests(string[] compiled) { Empty = true; }
        public class TestSuite { public string assembly; public int testCases; public TestCase[] cases; }
        public class TestCase { public string fullName, assembly, mode, runState, disposition, explicitSource, reason; public string[] ancestors; }
        public static void BeginTests(string[] names, string[] compiled, TestSuite[] suites) { Active = names; Suites = suites; }
        public static string[] ActiveRequiredTestAssemblies() => Active;
        public static void ExcludeTests() { Empty = true; }
        public static string TestResultPath() => "result.xml";
        public static void FinishTests(int p, int f, int i, string m, string error) { Error = error; }
    }
}
internal static class Program {
    private static int Main() {
        try {
            Check(new Node { Name="Odd.Name.dll" }, new[]{"Odd.Name"}, false, false);
            Check(new Node { IsTestAssembly=false, Nodes=new[] {
                new Node { Name="Odd.Name.dll" }, new Node { Name="Runtime.dll", TestMode=TestMode.EditMode | TestMode.PlayMode },
                new Node { Name="Other.Package.dll" }, new Node { Name="Only.Player.dll", TestMode=TestMode.PlayMode }
            }}, new[]{"Odd.Name", "Runtime"}, false, false);
            Check(new Node { Name="Odd.Name.dll", TestCaseCount=0 }, new[]{"Odd.Name"}, false, true);
            Check(null, new[]{"Odd.Name"}, false, true);
            Check(new Node { Name="Harness.Placeholder.dll" }, new[]{"Odd.Name"}, false, true);
            if (RiseOn.Sandbox.RiseOnPackChecks.Active != null) throw new Exception("Empty mode covered a package");
            var tree = new Node { Name="Odd.Name.dll", TestCaseCount=3, Nodes=new[] {
                new Node { Name="Normal", IsTestAssembly=false },
                new Node { Name="Fault", IsTestAssembly=false, RunState=RunState.Explicit },
                new Node { Name="Fixture", IsTestAssembly=false, RunState=RunState.Explicit, Nodes=new[] {
                    new Node { Name="Fixture.Child", IsTestAssembly=false }
                }}
            }};
            Check(tree, new[]{"Odd.Name"}, false, false);
            AssertSelection();
            RiseOn.Sandbox.RiseOnBatchTests.Run("editmode", new[]{"Odd.Name"}, new[]{"Normal", "Fault", "Fixture"}, null);
            AssertSelection();
            Console.WriteLine("PACKAGE_TEST_DISCOVERY_PASS"); return 0;
        } catch (Exception error) { Console.Error.WriteLine(error); return 1; }
    }
    private static void AssertSelection() {
        if (TestRunnerApi.Settings.filters.Length != 1 || string.Join(",", TestRunnerApi.Settings.filters[0].testNames) != "Normal")
            throw new Exception("Shared selector opted in Explicit cases");
        var cases = RiseOn.Sandbox.RiseOnPackChecks.Suites[0].cases;
        if (cases.Length != 3 || cases[1].disposition != "excluded-explicit" || cases[2].explicitSource != "Fixture")
            throw new Exception("Discovery lost Explicit exclusion metadata");
    }
    private static void Check(ITestAdaptor root, string[] required, bool fail, bool empty) {
        TestRunnerApi.Root=root; TestRunnerApi.Executed=null;
        RiseOn.Sandbox.RiseOnPackChecks.Error=null; RiseOn.Sandbox.RiseOnPackChecks.Empty=false;
        RiseOn.Sandbox.RiseOnPackChecks.Active=null;
        RiseOn.Sandbox.RiseOnBatchTests.Run("editmode", null, null, required);
        if ((RiseOn.Sandbox.RiseOnPackChecks.Error != null) != fail || RiseOn.Sandbox.RiseOnPackChecks.Empty != empty)
            throw new Exception("Wrong semantic discovery result: " + RiseOn.Sandbox.RiseOnPackChecks.Error);
        if (!fail && !empty && string.Join(",", TestRunnerApi.Executed) != string.Join(",", required))
            throw new Exception("Missing package execution or unrelated package selected");
    }
}
'''
