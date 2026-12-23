using System;
using System.Collections.Generic;

namespace RiseOn.Debug { public sealed class Shadow { } }
namespace UnityEngine {
    public static class Debug {
        public static int Count;
        public static void LogException(Exception error) { Count++; }
    }
    public static class Application { public static string unityVersion = "fixture"; }
    public static class JsonUtility {
        public static T FromJson<T>(string value) => (T)Activator.CreateInstance(typeof(T), true);
        public static string ToJson(object value, bool pretty) => System.Text.Json.JsonSerializer.Serialize(value, value.GetType(), new System.Text.Json.JsonSerializerOptions { IncludeFields = true });
    }
}
namespace Unity.Scripting.LifecycleManagement { public sealed class NoAutoStaticsCleanupAttribute : Attribute { } }
namespace UnityEngine.Assemblies {
    public static class CurrentAssemblies { public static IEnumerable<System.Reflection.Assembly> GetLoadedAssemblies() => AppDomain.CurrentDomain.GetAssemblies(); }
}
namespace UnityEditor {
    public sealed class InitializeOnLoadAttribute : Attribute { }
    public enum BuildTarget { Android }
    public enum BuildTargetGroup { Android }
    public static class EditorUtility { public static bool scriptCompilationFailed = true; }
    public static class EditorUserBuildSettings { public static BuildTarget activeBuildTarget; }
    public static class SessionState {
        public static string GetString(string key, string fallback) => fallback;
        public static void SetString(string key, string value) { }
        public static void EraseString(string key) { }
        public static bool GetBool(string key, bool fallback) => fallback;
        public static void SetBool(string key, bool value) { }
    }
    public static class EditorApplication {
        public static int ExitCode;
        public static double timeSinceStartup;
        public static bool isCompiling, isUpdating, isPlayingOrWillChangePlaymode;
        public static event Action update;
        public static void Exit(int code) { ExitCode = code; }
    }
    public static class PlayerSettings {
        public static string GetScriptingDefineSymbols(Build.NamedBuildTarget target) => "";
        public static void SetScriptingDefineSymbols(Build.NamedBuildTarget target, string symbols) { }
    }
    public enum ImportAssetOptions { ForceSynchronousImport }
    public static class AssetDatabase {
        public static void SaveAssets() { }
        public static void Refresh(ImportAssetOptions options) { }
    }
    public static class BuildPipeline {
        public static BuildTargetGroup GetBuildTargetGroup(BuildTarget target) => BuildTargetGroup.Android;
        public static bool IsBuildTargetSupported(BuildTargetGroup group, BuildTarget target) => true;
    }
}
namespace UnityEditor.Build {
    public struct NamedBuildTarget { public static NamedBuildTarget Standalone, Android, iOS; }
}
namespace UnityEditor.Build.Player {
    public enum ScriptCompilationOptions { None }
    public struct ScriptCompilationSettings { public UnityEditor.BuildTarget target; public UnityEditor.BuildTargetGroup group; public ScriptCompilationOptions options; public string[] extraScriptingDefines; }
    public struct ScriptCompilationResult { public System.Collections.ObjectModel.ReadOnlyCollection<string> assemblies; }
    public static class PlayerBuildInterface {
        public static ScriptCompilationResult CompilePlayerScripts(ScriptCompilationSettings settings, string output) => default;
    }
}
namespace UnityEditor.Compilation {
    public enum AssembliesType { Editor, Player }
    public sealed class Assembly { public string name, outputPath; public string[] defines = Array.Empty<string>(), sourceFiles = Array.Empty<string>(); }
    public static class CompilationPipeline { public static Assembly[] GetAssemblies(AssembliesType type) => Array.Empty<Assembly>(); }
}
namespace UnityEditor.PackageManager {
    public enum StatusCode { Success, Failure }
    public sealed class PackageInfo { }
    public sealed class Error { public string message; }
    public static class Client {
        public static void Resolve() { }
        public static Requests.ListRequest List(bool offline, bool indirect) => new Requests.ListRequest();
    }
}
namespace UnityEditor.PackageManager.Requests {
    public sealed class ListRequest {
        public bool IsCompleted;
        public UnityEditor.PackageManager.StatusCode Status;
        public UnityEditor.PackageManager.Error Error;
        public IEnumerable<UnityEditor.PackageManager.PackageInfo> Result = Array.Empty<UnityEditor.PackageManager.PackageInfo>();
    }
}