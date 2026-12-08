using System;
using System.IO;
using System.Linq;
using System.Reflection;
using UnityEditor;
using UnityEditor.Build.Player;
using UnityEditor.Compilation;
using UnityEditor.PackageManager;
using UnityEditor.PackageManager.Requests;
using UnityEngine;

namespace RiseOn.Upgrade {
    [InitializeOnLoad]
    internal static class ResolveAndCheck {
        private const string PendingKey = "RiseOn.Upgrade.ResolvePending";
        private static ListRequest request;
        private static double readyAfter;

        static ResolveAndCheck() {
            if (SessionState.GetBool(PendingKey, false)) {
                readyAfter = EditorApplication.timeSinceStartup + 2;
                EditorApplication.update += Poll;
            }
        }

        public static void Run() {
            try {
                if (EditorUtility.scriptCompilationFailed) throw new InvalidOperationException("Editor compilation failed.");
                if (Value("-riseonPhase") == "resolve") {
                    SessionState.SetBool(PendingKey, true);
                    readyAfter = EditorApplication.timeSinceStartup + 2;
                    Client.Resolve();
                    EditorApplication.update -= Poll;
                    EditorApplication.update += Poll;
                    return;
                }
                CheckPlayer();
                Finish(null);
            }
            catch (Exception error) {
                Finish(error);
            }

            static void CheckPlayer() {
                var target = (BuildTarget)Enum.Parse(typeof(BuildTarget), Value("-riseonTarget"));
                var group = BuildPipeline.GetBuildTargetGroup(target);
                if (EditorUserBuildSettings.activeBuildTarget != target) throw new InvalidOperationException("Active build target differs from the reviewed target.");
                if (!BuildPipeline.IsBuildTargetSupported(group, target)) throw new InvalidOperationException("Target module is unavailable.");
                var output = Path.Combine("Library", "RiseOnUpgradeCompile", Guid.NewGuid().ToString("N"));
                Directory.CreateDirectory(output);
                var settings = new ScriptCompilationSettings { target = target, group = group, options = ScriptCompilationOptions.None };
                var result = PlayerBuildInterface.CompilePlayerScripts(settings, output);
                var expected = CompilationPipeline.GetAssemblies(AssembliesType.Player).Where(assembly => assembly.sourceFiles.Length > 0).Select(assembly => assembly.name).ToArray();
                if (expected.Length == 0) throw new InvalidOperationException("No player source assemblies were found.");
                foreach (var name in expected) {
                    if (result.assemblies == null || !result.assemblies.Any(path => Path.GetFileNameWithoutExtension(path) == name && File.Exists(Path.Combine(output, Path.GetFileName(path))))) throw new InvalidOperationException("Missing compiled player assembly: " + name);
                }
                var qualified = Value("-riseonSmoke");
                var separator = qualified.LastIndexOf('.');
                var types = AppDomain.CurrentDomain.GetAssemblies().Select(assembly => assembly.GetType(qualified.Substring(0, separator))).Where(type => type != null).ToArray();
                if (types.Length != 1) throw new InvalidOperationException("Smoke test type must resolve uniquely.");
                var method = types[0].GetMethod(qualified.Substring(separator + 1), BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic, null, Type.EmptyTypes, null);
                if (method == null || method.ReturnType != typeof(bool) || !(bool)method.Invoke(null, null)) throw new InvalidOperationException("Reviewed smoke test did not return true.");
            }
        }

        private static void Poll() {
            try {
                if (EditorApplication.isCompiling || EditorApplication.isUpdating || EditorApplication.timeSinceStartup < readyAfter) return;
                if (request == null) {
                    request = Client.List(false, true);
                    return;
                }
                if (!request.IsCompleted) return;
                if (request.Status is StatusCode.Failure) throw new InvalidOperationException(request.Error.message);
                if (EditorUtility.scriptCompilationFailed) throw new InvalidOperationException("Editor compilation failed after resolve.");
                if (!request.Result.Any()) throw new InvalidOperationException("Package Manager returned an empty inventory.");
                if (!CompilationPipeline.GetAssemblies(AssembliesType.Editor).Any()) throw new InvalidOperationException("No Editor assemblies were compiled.");
                Finish(null);
            }
            catch (Exception error) {
                Finish(error);
            }
        }

        private static void Finish(Exception error) {
            EditorApplication.update -= Poll;
            SessionState.SetBool(PendingKey, false);
            try {
                if (error != null) global::UnityEngine.Debug.LogException(error);
                var result = new Result { ok = error == null, phase = Value("-riseonPhase"), target = Value("-riseonTarget"), unity = Application.unityVersion };
// Harness report and asset inspection IO is not player save data.
#pragma warning disable RODA001
                File.WriteAllText(Value("-riseonResult"), JsonUtility.ToJson(result, true));
#pragma warning restore RODA001
                EditorApplication.Exit(error == null ? 0 : 7);
            }
            catch (Exception outputError) {
                global::UnityEngine.Debug.LogException(outputError);
                EditorApplication.Exit(7);
            }
        }

        private static string Value(string name) {
            var args = Environment.GetCommandLineArgs();
            var index = Array.IndexOf(args, name);
            if (index < 0 || index + 1 >= args.Length) throw new ArgumentException("Missing argument: " + name);
            return args[index + 1];
        }

        [Serializable]
        private sealed class Result {
            public bool ok;
            public string phase;
            public string target;
            public string unity;
        }
    }
}