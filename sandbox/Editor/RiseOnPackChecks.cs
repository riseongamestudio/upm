using System;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEditor.Build.Player;
using UnityEditor.Build;
using UnityEditor.Compilation;
using UnityEngine;

namespace RiseOn.Sandbox {
    internal static class RiseOnPackChecks {
        public static void InstallOdinDefines() {
            var odin = System.Reflection.Assembly.Load("Sirenix.OdinInspector.Attributes");
            if (odin.GetType("Sirenix.OdinInspector.ShowInInspectorAttribute") == null) throw new InvalidOperationException("Licensed Odin attributes are unavailable.");
            foreach (var target in new[] { NamedBuildTarget.Standalone, NamedBuildTarget.Android, NamedBuildTarget.iOS }) {
                var symbols = PlayerSettings.GetScriptingDefineSymbols(target).Split(';').Where(value => !string.IsNullOrEmpty(value)).ToList();
                if (!symbols.Contains("ODIN_INSPECTOR")) symbols.Add("ODIN_INSPECTOR");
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
                if (!assemblies.Any(assembly => assembly.defines.Contains("ODIN_INSPECTOR"))) throw new InvalidOperationException("ODIN_INSPECTOR is absent; install licensed Odin before checking.");
                report.assemblies = assemblies.Select(assembly => assembly.name).ToArray();
                if (targetName == "Editor") {
                    foreach (var name in expected) {
                        var assembly = assemblies.SingleOrDefault(value => value.name == name);
                        if (assembly == null || !File.Exists(assembly.outputPath) || !assembly.defines.Contains("ODIN_INSPECTOR")) throw new InvalidOperationException("Required Editor pack assembly is unavailable: " + name);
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

        // The lean gate sends all compatible compile/probe work through one
        // Editor lifetime.  Unity still reports each target separately so a
        // failed target remains actionable in the single session receipt.
        public static void RunBatch() {
            var args = Environment.GetCommandLineArgs();
            var index = Array.IndexOf(args, "-riseonBatchPlan");
            if (index < 0 || index + 1 >= args.Length) throw new ArgumentException("Missing -riseonBatchPlan");
            var planPath = args[index + 1];
            var plan = JsonUtility.FromJson<BatchPlan>(File.ReadAllText(planPath));
            if (plan == null) throw new ArgumentException("Batch plan is missing");
            var results = new BatchResult { steps = plan.steps ?? Array.Empty<string>() };
            var ok = true;
            foreach (var target in plan.targets ?? Array.Empty<string>()) {
                var result = CompileTarget(target, plan.expectedPath);
                results.targets = results.targets.Concat(new[] { result }).ToArray();
                ok &= result.ok;
            }
            results.ok = ok;
            if (!String.IsNullOrEmpty(plan.resultPath)) File.WriteAllText(plan.resultPath, JsonUtility.ToJson(results, true));
            EditorApplication.Exit(ok ? 0 : 7);
        }

        private static Result CompileTarget(string targetName, string expectedPath) {
            var report = new Result { target = targetName };
            try {
                if (EditorUtility.scriptCompilationFailed) throw new InvalidOperationException("Editor compilation failed.");
                var expected = JsonUtility.FromJson<Result>(File.ReadAllText(expectedPath)).assemblies;
                var assemblies = CompilationPipeline.GetAssemblies(AssembliesType.Editor);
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
                    var settings = new ScriptCompilationSettings { target = target, group = group, options = ScriptCompilationOptions.None };
                    var output = Path.Combine("Library", "RiseOnCompile", targetName);
                    Directory.CreateDirectory(output);
                    var compiled = PlayerBuildInterface.CompilePlayerScripts(settings, output);
                    report.assemblies = compiled.assemblies?.ToArray() ?? Array.Empty<string>();
                    foreach (var name in expected)
                        if (!report.assemblies.Any(path => Path.GetFileNameWithoutExtension(path) == name && File.Exists(Path.Combine(output, Path.GetFileName(path)))))
                            throw new InvalidOperationException("Required player pack assembly is unavailable: " + name);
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
            public string[] targets = Array.Empty<string>();
            public string resultPath;
            public string expectedPath;
            public string[] steps = Array.Empty<string>();
        }

        [Serializable]
        private sealed class BatchResult {
            public bool ok;
            public string[] steps = Array.Empty<string>();
            public Result[] targets = Array.Empty<Result>();
        }
    }
}