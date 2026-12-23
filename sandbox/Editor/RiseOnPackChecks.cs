using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using Unity.Scripting.LifecycleManagement;
using UnityEditor;
using UnityEditor.Build.Player;
using UnityEditor.Build;
using UnityEditor.Compilation;
using UnityEngine;
using UnityEngine.Assemblies;

namespace RiseOn.Sandbox {
    // The static constructor reads the batch state back from SessionState after every code reload.
    [InitializeOnLoad, NoAutoStaticsCleanup]
    internal static class RiseOnPackChecks {
        private const string SessionKey = "RiseOn.Batch.State";
        private static BatchState state;
        private static double resumeAfter;

        // Harness batch-state IO is not player save data.
#pragma warning disable RODA001
        static RiseOnPackChecks() {
            var path = SessionState.GetString(SessionKey, "");
            if (String.IsNullOrEmpty(path) || !File.Exists(path)) return;
            state = JsonUtility.FromJson<BatchState>(File.ReadAllText(path));
            if (state == null) return;
            Register();
        }
#pragma warning restore RODA001
        public static void InstallOdinDefines() {
            var odin = System.Reflection.Assembly.Load("Sirenix.OdinInspector.Attributes");
            if (odin.GetType("Sirenix.OdinInspector.ShowInInspectorAttribute") == null) throw new InvalidOperationException("Licensed Odin attributes are unavailable.");
            foreach (var target in new[] { NamedBuildTarget.Standalone, NamedBuildTarget.Android, NamedBuildTarget.iOS }) {
                var symbols = PlayerSettings.GetScriptingDefineSymbols(target).Split(';').Where(value => !string.IsNullOrEmpty(value)).ToList();
                if (!symbols.Contains("ODIN_INSPECTOR_4_1")) symbols.Add("ODIN_INSPECTOR_4_1");
                PlayerSettings.SetScriptingDefineSymbols(target, string.Join(";", symbols));
            }
            AssetDatabase.SaveAssets();
            EditorApplication.Exit(0);
        }

        public static void Run() {
            var args = Environment.GetCommandLineArgs();
            var targetName = Value(args, "-riseonTarget");
            var resultPath = Value(args, "-riseonResult");
            var report = new Result { target = targetName };
// Harness report and asset inspection IO is not player save data.
#pragma warning disable RODA001
            var expected = JsonUtility.FromJson<Result>(File.ReadAllText(Value(args, "-riseonExpected"))).assemblies;
#pragma warning restore RODA001
            try {
                if (EditorUtility.scriptCompilationFailed) throw new InvalidOperationException("Editor compilation failed.");
                var assemblies = CompilationPipeline.GetAssemblies(AssembliesType.Editor);
                if (!assemblies.Any(assembly => assembly.defines.Contains("ODIN_INSPECTOR_4_1"))) throw new InvalidOperationException("ODIN_INSPECTOR_4_1 is absent; install licensed Odin before checking.");
                report.assemblies = assemblies.Select(assembly => assembly.name).ToArray();
                if (targetName == "Editor") {
                    foreach (var name in expected) {
                        var assembly = assemblies.SingleOrDefault(value => value.name == name);
                        if (assembly == null || !File.Exists(assembly.outputPath) || !assembly.defines.Contains("ODIN_INSPECTOR_4_1")) throw new InvalidOperationException("Required Editor pack assembly is unavailable: " + name);
                    }
                }
                if (targetName != "Editor") {
                    var target = (BuildTarget)Enum.Parse(typeof(BuildTarget), targetName);
                    var group = BuildPipeline.GetBuildTargetGroup(target);
                    if (!BuildPipeline.IsBuildTargetSupported(group, target)) throw new InvalidOperationException("Required target module is unavailable: " + targetName);
                    var settings = new ScriptCompilationSettings {
                        target = target,
                        group = group,
                        options = ScriptCompilationOptions.None
                    };
                    var output = Path.Combine("Library", "RiseOnCompile", targetName);
                    Directory.CreateDirectory(output);
                    var compiled = PlayerBuildInterface.CompilePlayerScripts(settings, output);
                    report.assemblies = compiled.assemblies?.ToArray() ?? Array.Empty<string>();
                    foreach (var name in expected) {
                        if (!report.assemblies.Any(path => Path.GetFileNameWithoutExtension(path) == name && File.Exists(Path.Combine(output, Path.GetFileName(path))))) throw new InvalidOperationException("Required player pack assembly is unavailable: " + name);
                    }
                }
                report.ok = true;
            }
            catch (Exception error) {
                report.error = error.ToString();
                global::UnityEngine.Debug.LogException(error);
            }
// Harness report and asset inspection IO is not player save data.
#pragma warning disable RODA001
            File.WriteAllText(resultPath, JsonUtility.ToJson(report, true));
#pragma warning restore RODA001
            EditorApplication.Exit(report.ok ? 0 : 7);

            static string Value(string[] arguments, string name) {
                var index = Array.IndexOf(arguments, name);
                if (index < 0 || index + 1 >= arguments.Length) throw new ArgumentException("Missing argument: " + name);
                return arguments[index + 1];
            }
        }

        // SessionState survives test-run domain reloads, but never persists across Editors.
        // Harness report IO is not player save data.
#pragma warning disable RODA001
        public static void RunBatch() {
            var args = Environment.GetCommandLineArgs();
            var index = Array.IndexOf(args, "-riseonBatchPlan");
            if (index < 0 || index + 1 >= args.Length) throw new ArgumentException("Missing -riseonBatchPlan");
            var planPath = args[index + 1];
            var plan = JsonUtility.FromJson<BatchPlan>(File.ReadAllText(planPath));
            if (plan == null || plan.operations == null || plan.operations.Length == 0 || String.IsNullOrEmpty(plan.resultPath))
                throw new ArgumentException("Batch plan needs operations and a resultPath");
            if (plan.operations.Any(operation => operation == null || String.IsNullOrEmpty(operation.name)) ||
                plan.operations.Select(operation => operation.name).Distinct().Count() != plan.operations.Length)
                throw new ArgumentException("Batch operation names must be unique and nonempty");
            state = new BatchState { plan = plan, statePath = planPath + ".state.json",
                                     report = new BatchResult { planId = plan.planId } };
            SessionState.SetString(SessionKey, state.statePath);
            Save();
            Register();
        }

        private static void Register() {
            if (state.waiting) TestDriver("Register", null);
            EditorApplication.update -= Advance;
            EditorApplication.update += Advance;
        }

        private static void Save() {
            File.WriteAllText(state.statePath, JsonUtility.ToJson(state, true));
            File.WriteAllText(state.plan.resultPath, JsonUtility.ToJson(state.report, true));
        }

        private static void Advance() {
            if (state == null || state.waiting || EditorApplication.isCompiling || EditorApplication.isUpdating ||
                EditorApplication.isPlayingOrWillChangePlaymode || EditorApplication.timeSinceStartup < resumeAfter) return;
            if (state.report.operations.Length == state.plan.operations.Length ||
                state.report.operations.Any(result => !result.ok && result.kind != "editmode" && result.kind != "playmode")) {
                var discovered = new HashSet<string>(state.report.operations
                    .Where(result => result.kind == "editmode" || result.kind == "playmode")
                    .SelectMany(result => result.compiledTestAssemblies ?? Array.Empty<string>()), StringComparer.Ordinal);
                var missingTests = (state.plan.expectedTestAssemblies ?? Array.Empty<string>())
                    .Where(name => !discovered.Contains(name)).ToArray();
                var executed = new HashSet<string>(state.report.operations
                    .Where(result => result.ok && result.passed > 0)
                    .SelectMany(result => result.discoveredTestSuites
                        .Where(suite => suite.cases.Any(test => test.disposition == "required"))
                        .Select(suite => suite.assembly)), StringComparer.Ordinal);
                var emptyPackages = (state.plan.expectedTestPackages ?? Array.Empty<TestPackage>())
                    .Where(package => (package.assemblies ?? Array.Empty<string>()).Length != 0 &&
                        !(package.candidateAssemblies != null && package.candidateAssemblies.Length != 0
                            ? package.candidateAssemblies : package.assemblies).Any(executed.Contains))
                    .Select(package => package.name).ToArray();
                state.report.ok = state.report.operations.Length == state.plan.operations.Length &&
                                  state.report.operations.All(result => result.ok) && missingTests.Length == 0 && emptyPackages.Length == 0;
                if (missingTests.Length != 0)
                    state.report.error = "Package test assemblies did not compile: " + String.Join(", ", missingTests);
                if (emptyPackages.Length != 0)
                    state.report.error = "Packages with test asmdefs yielded zero passing tests: " + String.Join(", ", emptyPackages);
                Save();
                SessionState.EraseString(SessionKey);
                EditorApplication.update -= Advance;
                EditorApplication.Exit(state.report.ok ? 0 : 7);
                return;
            }
            var operation = state.plan.operations[state.report.operations.Length];
            state.started = EditorApplication.timeSinceStartup;
            var result = new OperationResult { name = operation.name, kind = operation.kind, target = operation.target,
                                               testAssemblies = operation.testAssemblies, testNames = operation.testNames };
            try {
                switch (operation.kind) {
                    case "import":
                        AssetDatabase.Refresh(ImportAssetOptions.ForceSynchronousImport);
                        if (EditorUtility.scriptCompilationFailed) throw new InvalidOperationException("Editor compilation failed.");
                        result.ok = true;
                        break;
                    case "compile":
                        var compiled = CompileTarget(operation.target, operation.expectedAssemblies);
                        result.ok = compiled.ok;
                        result.error = compiled.error;
                        result.assemblies = compiled.assemblies;
                        state.report.targets = state.report.targets.Concat(new[] { compiled }).ToArray();
                        break;
                    case "editmode":
                    case "playmode":
                        state.waiting = true;
                        Save();
                        TestDriver("Run", new object[] { operation.kind, operation.testAssemblies, operation.testNames, operation.packageTestAssemblies });
                        return;
                    case "pack-probe":
                        var methodName = String.IsNullOrEmpty(operation.method) ? "RiseOn.Sandbox.RiseOnAssetChecks.Check" : operation.method;
                        var split = methodName.LastIndexOf('.');
                        if (split <= 0) throw new ArgumentException("Invalid pack probe method");
                        var type = CurrentAssemblies.GetLoadedAssemblies().Select(assembly => assembly.GetType(methodName.Substring(0, split))).FirstOrDefault(value => value != null);
                        var method = type?.GetMethod(methodName.Substring(split + 1), System.Reflection.BindingFlags.Static | System.Reflection.BindingFlags.Public | System.Reflection.BindingFlags.NonPublic,
                                                     null, new[] { typeof(string) }, null);
                        if (method == null || method.ReturnType != typeof(bool)) throw new ArgumentException("Pack probe must be a static bool method(string resultPath): " + methodName);
                        result.resultPath = state.plan.resultPath + "." + state.report.operations.Length + ".probe.json";
                        result.ok = (bool)method.Invoke(null, new object[] { result.resultPath });
                        if (!File.Exists(result.resultPath) || !JsonUtility.FromJson<Result>(File.ReadAllText(result.resultPath)).ok)
                            throw new InvalidOperationException("Pack probe did not write a passing result");
                        break;
                    default:
                        throw new ArgumentException("Unsupported batch operation: " + operation.kind);
                }
            } catch (Exception error) {
                result.ok = false;
                result.error = error.ToString();
                global::UnityEngine.Debug.LogException(error);
            }
            Complete(result);
        }

        private static void Complete(OperationResult result) {
            result.seconds = EditorApplication.timeSinceStartup - state.started;
            state.report.operations = state.report.operations.Concat(new[] { result }).ToArray();
            state.waiting = false;
            Save();
            resumeAfter = EditorApplication.timeSinceStartup + 1;
        }

        private static void TestDriver(string method, object[] arguments) {
            var type = typeof(RiseOnPackChecks).Assembly.GetType("RiseOn.Sandbox.RiseOnBatchTests");
            var callback = type?.GetMethod(method, System.Reflection.BindingFlags.Static | System.Reflection.BindingFlags.Public);
            if (callback == null) throw new InvalidOperationException("Requested test phase requires RiseOnBatchTests and com.unity.test-framework");
            callback.Invoke(null, arguments);
        }

        public static string TestResultPath() {
            return state.plan.resultPath + "." + state.report.operations.Length + "." + state.plan.operations[state.report.operations.Length].kind + ".xml";
        }

        internal static string[] ActiveRequiredTestAssemblies() {
            return state.discoveredTestSuites.Where(suite => suite.cases.Any(test => test.disposition == "required"))
                .Select(suite => suite.assembly).ToArray();
        }

        public static void BeginTests(string[] assemblies, string[] discovered, TestSuite[] suites) {
            state.activeTestAssemblies = assemblies ?? Array.Empty<string>();
            state.compiledTestAssemblies = discovered ?? Array.Empty<string>();
            state.discoveredTestSuites = suites ?? Array.Empty<TestSuite>();
            Save();
        }

        public static void SkipTests(string[] discovered) {
            var operation = state.plan.operations[state.report.operations.Length];
            Complete(new OperationResult { name = operation.name, kind = operation.kind,
                ok = true, empty = true, passed = 0, failed = 0, caseEvidenceVersion = 1,
                testAssemblies = Array.Empty<string>(), compiledTestAssemblies = discovered ?? Array.Empty<string>(), testNames = operation.testNames });
        }

        internal static void ExcludeTests() {
            var operation = state.plan.operations[state.report.operations.Length];
            var onlyExplicit = state.discoveredTestSuites.SelectMany(suite => suite.cases)
                .All(test => test.disposition == "excluded-explicit");
            Complete(new OperationResult { name = operation.name, kind = operation.kind,
                ok = onlyExplicit, empty = true, caseEvidenceVersion = 1,
                testAssemblies = state.activeTestAssemblies, compiledTestAssemblies = state.compiledTestAssemblies,
                discoveredTestSuites = state.discoveredTestSuites, testNames = operation.testNames,
                error = onlyExplicit ? "" : "Requested test filter selected zero non-Explicit cases" });
        }

        public static void FinishTests(int passed, int failed, int inconclusive, string message, string assemblyError) {
            if (state == null || !state.waiting) throw new InvalidOperationException("Unexpected test callback");
            var operation = state.plan.operations[state.report.operations.Length];
            Complete(new OperationResult {
                name = operation.name, kind = operation.kind, resultPath = TestResultPath(),
                testAssemblies = state.activeTestAssemblies, testNames = operation.testNames,
                compiledTestAssemblies = state.compiledTestAssemblies,
                discoveredTestSuites = state.discoveredTestSuites,
                caseEvidenceVersion = 1,
                ok = failed == 0 && inconclusive == 0 && passed > 0 && assemblyError == null && File.Exists(TestResultPath()),
                passed = passed, failed = failed,
                error = assemblyError ?? (passed == 0 ? "Requested test phase ran no passing tests" : message)
            });
        }

        public static void FailTests(string message) {
            if (state == null || !state.waiting) throw new InvalidOperationException("Unexpected test callback");
            var operation = state.plan.operations[state.report.operations.Length];
            Complete(new OperationResult {
                name = operation.name, kind = operation.kind,
                testAssemblies = Array.Empty<string>(), compiledTestAssemblies = Array.Empty<string>(), testNames = operation.testNames,
                ok = false, failed = 1, error = message
            });
        }

        private static Result CompileTarget(string targetName, string[] expected) {
            var report = new Result { target = targetName };
            try {
                if (EditorUtility.scriptCompilationFailed) throw new InvalidOperationException("Editor compilation failed.");
                if (expected == null || expected.Length == 0) throw new ArgumentException("Compile needs target-specific expectedAssemblies");
                var assemblies = CompilationPipeline.GetAssemblies(AssembliesType.Editor);
                if (!assemblies.Any(assembly => assembly.defines.Contains("ODIN_INSPECTOR_4_1")))
                    throw new InvalidOperationException("ODIN_INSPECTOR_4_1 is absent; install licensed Odin before checking.");
                report.assemblies = assemblies.Select(assembly => assembly.name).ToArray();
                if (targetName == "Editor") {
                    foreach (var name in expected) {
                        var assembly = assemblies.SingleOrDefault(value => value.name == name);
                        if (assembly == null || !File.Exists(assembly.outputPath)) throw new InvalidOperationException("Required Editor pack assembly is unavailable: " + name);
                    }
                } else {
                    var target = (BuildTarget)Enum.Parse(typeof(BuildTarget), targetName);
                    var group = BuildPipeline.GetBuildTargetGroup(target);
                    if (!BuildPipeline.IsBuildTargetSupported(group, target)) throw new InvalidOperationException("Required target module is unavailable: " + targetName);
                    var release = CompilePlayer("Release");
                    // The symbols a Tester build of com.riseon.debug adds; the packs' Debug assemblies exist only there.
                    var tester = CompilePlayer("Tester", "DEBUG_BUILD_TESTER", "DEBUG_TOOLS", "DEBUG_REQUEST_ADAPTER");
                    report.assemblies = release.Union(tester).ToArray();
                    foreach (var name in expected)
                        if (!report.assemblies.Contains(name)) throw new InvalidOperationException("Required player pack assembly is unavailable: " + name);

                    string[] CompilePlayer(string build, params string[] symbols) {
                        var settings = new ScriptCompilationSettings { target = target, group = group, options = ScriptCompilationOptions.None, extraScriptingDefines = symbols };
                        var output = Path.Combine("Library", "RiseOnCompile", targetName + "-" + build);
                        Directory.CreateDirectory(output);
                        var compiled = PlayerBuildInterface.CompilePlayerScripts(settings, output).assemblies;
                        if (compiled == null || compiled.Count == 0) throw new InvalidOperationException(targetName + " " + build + " scripts do not compile; see the compiler errors in the log.");
                        return compiled.Where(path => File.Exists(Path.Combine(output, Path.GetFileName(path)))).Select(Path.GetFileNameWithoutExtension).ToArray();
                    }
                }
                report.ok = true;
            } catch (Exception error) {
                report.error = error.ToString();
                global::UnityEngine.Debug.LogException(error);
            }
            return report;
        }

        [Serializable]
        private sealed class Result {
            public bool ok;
            public string target;
            public string error;
            public string[] assemblies = Array.Empty<string>();
        }

        [Serializable]
        private sealed class BatchPlan {
            public string planId;
            public string resultPath;
            public string[] expectedTestAssemblies = Array.Empty<string>();
            public TestPackage[] expectedTestPackages = Array.Empty<TestPackage>();
            public Operation[] operations = Array.Empty<Operation>();
        }

        [Serializable]
        private sealed class TestPackage {
            public string name;
            public string[] assemblies;
            public string[] candidateAssemblies;
        }

        [Serializable]
        private sealed class Operation {
            public string name, kind, target, method;
            public string[] expectedAssemblies;
            public string[] testAssemblies, testNames, packageTestAssemblies;
        }

        [Serializable]
        public sealed class TestSuite {
            public string assembly;
            public int testCases;
            public TestCase[] cases = Array.Empty<TestCase>();
        }

        [Serializable]
        internal sealed class TestCase {
            public string fullName, assembly, mode, runState, disposition, explicitSource, reason;
            public string[] ancestors;
        }

        [Serializable]
        private sealed class OperationResult {
            public string name, kind, target, error, resultPath;
            public bool ok;
            public bool empty;
            public int passed, failed;
            public int caseEvidenceVersion;
            public double seconds;
            public string[] assemblies = Array.Empty<string>();
            public string[] testAssemblies = Array.Empty<string>();
            public string[] compiledTestAssemblies = Array.Empty<string>();
            public TestSuite[] discoveredTestSuites = Array.Empty<TestSuite>();
            public string[] testNames = Array.Empty<string>();
        }

        [Serializable]
        private sealed class BatchState {
            public BatchPlan plan;
            public string statePath;
            public bool waiting;
            public string[] activeTestAssemblies = Array.Empty<string>();
            public string[] compiledTestAssemblies = Array.Empty<string>();
            public TestSuite[] discoveredTestSuites = Array.Empty<TestSuite>();
            public double started;
            public BatchResult report = new BatchResult();
        }

        [Serializable]
        private sealed class BatchResult {
            public string planId;
            public bool ok;
            public string error;
            public OperationResult[] operations = Array.Empty<OperationResult>();
            public Result[] targets = Array.Empty<Result>();
        }
#pragma warning restore RODA001
    }
}