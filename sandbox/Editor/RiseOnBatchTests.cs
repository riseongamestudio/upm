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
            if (api == null) api = ScriptableObject.CreateInstance<TestRunnerApi>();
            // Unity may destroy the API object between runs while retaining the
            // global callback holder. Remove this instance before registering.
            api.UnregisterCallbacks(callbacks);
            api.RegisterCallbacks(callbacks);
        }

        public static void Run(string kind, string[] assemblies, string[] names, string[] packageAssemblies) {
            Register();
            var mode = kind == "editmode" ? TestMode.EditMode : TestMode.PlayMode;
            // Unity Test Framework owns test assembly discovery. The declared
            // package assemblies are a required subset of that semantic tree;
            // they are never accepted merely because an asmdef exists on disk.
            api.RetrieveTestList(mode, root => {
                try {
                    var discovered = Discover(root, mode, names);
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
                        Execute(mode, available);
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
                        var available = discovered.Where(suite => required.Contains(suite.assembly)).ToArray();
                        RiseOnPackChecks.BeginTests(required, required, available);
                        Execute(mode, available);
                    }
                } catch (Exception error) { RiseOnPackChecks.FailTests(error.ToString()); }
            });
        }

        private static void Execute(TestMode mode, RiseOnPackChecks.TestSuite[] suites) {
            // Exact leaf allowlists prevent assembly/fixture filters from opting in
            // Explicit descendants. Never send an empty filter (it means run all).
            var filters = suites.Select(suite => new Filter {
                testMode = mode, assemblyNames = new[] { suite.assembly },
                testNames = suite.cases.Where(test => test.disposition == "required").Select(test => test.fullName).ToArray()
            }).Where(filter => filter.testNames.Length != 0).ToArray();
            if (filters.Length == 0) RiseOnPackChecks.ExcludeTests();
            else api.Execute(new ExecutionSettings(filters));
        }

        private static RiseOnPackChecks.TestSuite[] Discover(ITestAdaptor root, TestMode mode, string[] names) {
            var assemblies = new List<ITestAdaptor>();
            Visit(root, mode, assemblies);
            return assemblies.Where(test => test.TestCaseCount > 0)
                .Select(test => {
                    var cases = new List<RiseOnPackChecks.TestCase>();
                    Cases(test, null, AssemblyName(test.Name), mode, names, Array.Empty<string>(), cases);
                    if (cases.Count != test.TestCaseCount || cases.Select(item => item.fullName).Distinct().Count() != cases.Count)
                        throw new InvalidOperationException("Invalid Unity case discovery: " + test.Name);
                    return new RiseOnPackChecks.TestSuite {
                        assembly = AssemblyName(test.Name), testCases = test.TestCaseCount, cases = cases.ToArray()
                    };
                }).OrderBy(suite => suite.assembly).ToArray();

            static void Cases(ITestAdaptor test, ITestAdaptor explicitSource, string assembly, TestMode mode,
                                      string[] names, string[] ancestors,
                                      ICollection<RiseOnPackChecks.TestCase> cases) {
                if (test.RunState is RunState.Explicit) explicitSource = test;
                var lineage = ancestors.Concat(new[] { test.FullName }).ToArray();
                var included = names == null || names.Length == 0 || names.All(name => name.StartsWith("!", StringComparison.Ordinal)) || names.Any(lineage.Contains);
                var excluded = names != null && names.Any(name => name.StartsWith("!", StringComparison.Ordinal) && lineage.Contains(name.Substring(1)));
                if (test.IsSuite) {
                    foreach (var child in test.Children) Cases(child, explicitSource, assembly, mode, names, lineage, cases);
                    return;
                }
                if (string.IsNullOrEmpty(test.FullName) || test.FullName.StartsWith("!", StringComparison.Ordinal))
                    throw new InvalidOperationException("Invalid Unity case name");
                cases.Add(new RiseOnPackChecks.TestCase {
                    fullName = test.FullName, ancestors = ancestors, assembly = assembly, mode = mode is TestMode.EditMode ? "editmode" : "playmode",
                    runState = explicitSource == null ? test.RunState.ToString() : "Explicit",
                    disposition = explicitSource != null ? "excluded-explicit" : (included && !excluded ? "required" : "not-selected"),
                    explicitSource = explicitSource?.FullName ?? "",
                    reason = explicitSource == null ? "" : (string.IsNullOrEmpty(explicitSource.SkipReason) ? "NUnit Explicit" : explicitSource.SkipReason)
                });
            }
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
                var assemblyError = VerifyResultAssemblies(result, RiseOnPackChecks.ActiveRequiredTestAssemblies());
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