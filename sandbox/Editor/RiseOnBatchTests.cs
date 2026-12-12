using System;
using System.Collections.Generic;
using System.Linq;
using System.IO;
using UnityEditor.Compilation;
using UnityEditor.TestTools.TestRunner.Api;
using UnityEngine;

namespace RiseOn.Sandbox {
    // Installed only for sessions that request tests; consumers keep declared dependencies only.
    internal static class RiseOnBatchTests {
        private static TestRunnerApi api;
        private static readonly Callbacks callbacks = new Callbacks();

        public static void Register() {
            if (api != null) return;
            api = ScriptableObject.CreateInstance<TestRunnerApi>();
            api.RegisterCallbacks(callbacks);
        }

        public static void Run(string kind, string[] assemblies, string[] names, string[] packageAssemblies) {
            Register();
            var mode = kind == "editmode" ? TestMode.EditMode : TestMode.PlayMode;
            // Unity Test Framework owns test assembly discovery. The declared
            // package assemblies are a required subset of that semantic tree;
            // they are never accepted merely because an asmdef exists on disk.
            api.RetrieveTestList(mode, root => {
                var discovered = Discover(root, mode);
                var automatic = packageAssemblies != null && packageAssemblies.Length != 0;
                var declared = packageAssemblies ?? System.Array.Empty<string>();
                if (automatic) {
                    var compiled = CompilationPipeline.GetAssemblies(AssembliesType.Editor)
                        .Select(assembly => assembly.name);
                    var compiledDeclared = declared.Intersect(compiled, StringComparer.Ordinal).ToArray();
                    var available = discovered.Where(suite => declared.Contains(suite.assembly, StringComparer.Ordinal)).ToArray();
                    if (available.Length == 0) {
                        // A package can have EditMode-only or PlayMode-only
                        // assemblies. The final batch receipt unions both
                        // modes and fails if an assembly is absent everywhere.
                        RiseOnPackChecks.SkipTests(compiledDeclared);
                        return;
                    }
                    var selected = available.Select(suite => suite.assembly).ToArray();
                    RiseOnPackChecks.BeginTests(selected, compiledDeclared, available);
                    Execute(mode, selected, names);
                    return;
                }
                var discoveredNames = discovered.Select(suite => suite.assembly).ToArray();
                var required = assemblies ?? discoveredNames;
                var missing = required.Where(name => !discoveredNames.Contains(name, StringComparer.Ordinal)).ToArray();
                if (required.Length == 0 || discovered.Length == 0)
                    RiseOnPackChecks.FailTests("Unity Test Framework discovered no test assemblies for " + kind);
                else if (missing.Length != 0)
                    RiseOnPackChecks.FailTests("Requested test assemblies were not discovered by Unity Test Framework: " + string.Join(", ", missing));
                else {
                    RiseOnPackChecks.BeginTests(required, required, discovered.Where(suite => required.Contains(suite.assembly)).ToArray());
                    Execute(mode, required, names);
                }
            });
        }

        private static void Execute(TestMode mode, string[] assemblies, string[] names) {
            api.Execute(new ExecutionSettings(new Filter {
                testMode = mode, assemblyNames = assemblies, testNames = names
            }));
        }

        private static RiseOnPackChecks.TestSuite[] Discover(ITestAdaptor root, TestMode mode) {
            var assemblies = new List<ITestAdaptor>();
            Visit(root, mode, assemblies);
            return assemblies.Where(test => test.TestCaseCount > 0)
                .Select(test => new RiseOnPackChecks.TestSuite {
                    assembly = AssemblyName(test.Name), testCases = test.TestCaseCount
                }).OrderBy(suite => suite.assembly).ToArray();
        }

        private static string AssemblyName(string name) {
            return name != null && name.EndsWith(".dll", StringComparison.OrdinalIgnoreCase)
                ? name.Substring(0, name.Length - 4) : name;
        }

        private static void Visit(ITestAdaptor test, TestMode mode, System.Collections.Generic.ICollection<ITestAdaptor> assemblies) {
            if (test == null) return;
            if (test.IsTestAssembly && (test.TestMode & mode) != 0) {
                assemblies.Add(test);
                return;
            }
            if (!test.HasChildren) return;
            foreach (var child in test.Children) Visit(child, mode, assemblies);
        }

        private sealed class Callbacks : ICallbacks {
            public void RunStarted(ITestAdaptor tests) { }
            public void TestStarted(ITestAdaptor test) { Record("started", test.Name); }
            public void TestFinished(ITestResultAdaptor result) { Record("finished", result.Test.Name); }
            public void RunFinished(ITestResultAdaptor result) {
                var path = RiseOnPackChecks.TestResultPath();
                TestRunnerApi.SaveResultToFile(result, path);
                var assemblyError = VerifyResultAssemblies(result, RiseOnPackChecks.ActiveTestAssemblies());
                RiseOnPackChecks.FinishTests(result.PassCount, result.FailCount, result.InconclusiveCount, result.Message, assemblyError);
            }
        }

        // Test progress is retained even if a package test hangs or exits the Editor.
#pragma warning disable RODA001
        private static void Record(string phase, string name) {
            File.AppendAllText(RiseOnPackChecks.TestResultPath() + ".progress.log",
                DateTime.UtcNow.ToString("O") + " " + phase + " " + name + Environment.NewLine);
        }
#pragma warning restore RODA001

        private static string VerifyResultAssemblies(ITestResultAdaptor result, string[] expected) {
            var actual = new System.Collections.Generic.HashSet<string>(
                Results(result).Where(item => item.Test != null && item.Test.IsTestAssembly && item.PassCount > 0 && item.FailCount == 0)
                    .Select(item => AssemblyName(item.Test.Name)), StringComparer.Ordinal);
            var missing = (expected ?? System.Array.Empty<string>()).Where(name => !actual.Contains(name)).ToArray();
            return missing.Length == 0 ? null : "Requested test assemblies did not run: " + string.Join(", ", missing);
        }

        private static IEnumerable<ITestResultAdaptor> Results(ITestResultAdaptor result) {
            if (result == null) yield break;
            yield return result;
            if (!result.HasChildren) yield break;
            foreach (var child in result.Children)
                foreach (var nested in Results(child)) yield return nested;
        }
    }
}