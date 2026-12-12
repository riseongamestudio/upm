using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEditor.PackageManager;
using UnityEngine;

namespace RiseOn.Sandbox {
    internal static class RiseOnAssetChecks {
        public static void Run() {
            var args = Environment.GetCommandLineArgs();
            var index = Array.IndexOf(args, "-riseonAssetResult");
            if (index < 0 || index + 1 >= args.Length) throw new ArgumentException("Missing -riseonAssetResult");
            EditorApplication.Exit(Check(args[index + 1]) ? 0 : 7);
        }

        public static bool Check(string resultPath) {
            var report = new Result();
            var errors = new List<string>();
            Application.logMessageReceived += Capture;
            try {
                var extensions = new HashSet<string>(StringComparer.OrdinalIgnoreCase) { ".prefab", ".asset", ".unity", ".mat", ".controller", ".anim", ".overridecontroller", ".mask", ".playable", ".rendertexture", ".guiskin", ".physicmaterial", ".physicsmaterial2d", ".flare", ".lighting", ".terrainlayer", ".spriteatlas", ".preset", ".uxml", ".uss" };
                var assets = new List<string>();
                foreach (var package in UnityEditor.PackageManager.PackageInfo.GetAllRegisteredPackages().Where(value => value.name.StartsWith("com.riseon.", StringComparison.Ordinal))) {
                    var diskRoot = DiskPath(package.resolvedPath);
                    foreach (var file in Directory.GetFiles(diskRoot, "*", SearchOption.AllDirectories)) {
                        var relative = file.Substring(diskRoot.Length + 1).Replace('\\', '/');
                        if (relative.Split('/').Any(part => part.StartsWith(".") || part.EndsWith("~"))) continue;
                        if (!extensions.Contains(Path.GetExtension(file)) && !IsYaml(file)) continue;
                        var path = "Packages/" + package.name + "/" + relative;
                        AssetDatabase.ImportAsset(path, ImportAssetOptions.ForceUpdate | ImportAssetOptions.ForceSynchronousImport);
                        if (AssetDatabase.LoadAllAssetsAtPath(path).Length == 0) throw new InvalidOperationException("Failed to load asset: " + path);
                        assets.Add(path);
                    }
                }
                report.assets = assets.ToArray();
                if (errors.Count != 0) throw new InvalidOperationException(string.Join("\n", errors));
                report.ok = true;
            }
            catch (Exception error) {
                report.error = error.ToString();
                global::UnityEngine.Debug.LogException(error);
            }
            finally {
                Application.logMessageReceived -= Capture;
// Harness report and asset inspection IO is not player save data.
#pragma warning disable RODA001
                if (resultPath.Length != 0) File.WriteAllText(DiskPath(resultPath), JsonUtility.ToJson(report, true));
#pragma warning restore RODA001
            }
            return report.ok;

            static bool IsYaml(string path) {
// Harness report and asset inspection IO is not player save data.
#pragma warning disable RODA001
                using var input = File.OpenRead(DiskPath(path));
#pragma warning restore RODA001
                var header = new byte[8];
                var count = input.Read(header, 0, header.Length);
                return System.Text.Encoding.UTF8.GetString(header, 0, count).TrimStart((char)0xfeff).StartsWith("%YAML", StringComparison.Ordinal);
            }

            static string DiskPath(string path) {
                if (Path.DirectorySeparatorChar != '\\') return path;
                path = path.Replace('/', '\\');
                if (path.StartsWith(@"\\?\", StringComparison.Ordinal)) return path;
                return path.StartsWith(@"\\", StringComparison.Ordinal) ? @"\\?\UNC\" + path.Substring(2) : @"\\?\" + path;
            }

            void Capture(string condition, string stack, LogType type) {
                if (type == LogType.Error || type == LogType.Exception || type == LogType.Assert) errors.Add(condition);
            }
        }

        [Serializable]
        private sealed class Result {
            public bool ok;
            public string error;
            public string[] assets = Array.Empty<string>();
        }
    }
}