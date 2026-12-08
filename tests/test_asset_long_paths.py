"""The asset harness retains YAML sniffing on Windows Mono long native-source paths."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from riseon.dotnet_process import dotnet_env
from tooling_test_support import guard_user_wide_state

ROOT = Path(__file__).resolve().parents[1]


class AssetLongPathTests(unittest.TestCase):
    def test_real_harness_imports_assets_and_reads_long_nonasset_sources(self):
        guard_user_wide_state(self)
        with tempfile.TemporaryDirectory(prefix="riseon-asset-path-") as temp:
            root = Path(temp).resolve()
            package = root / "package"
            parent = package
            while len(str(parent / "Bridge.java")) <= 280:
                parent /= "nested-native-source"
            deep = parent / "Bridge.java"
            deep.parent.mkdir(parents=True)
            deep.write_bytes(b"public class Bridge {}")
            (package / "fixture.asset").write_bytes(b"%YAML 1.1\n--- !u!114 &1\n")
            (package / "fixture.unknown").write_bytes(b"%YAML 1.1\n--- !u!114 &2\n")
            self.assertGreater(len(str(deep)), 260)
            source = (ROOT / "sandbox/Editor/RiseOnAssetChecks.cs").read_text(encoding="utf-8-sig")
            # The controlled Unity reproduction proves Mono's unprefixed OpenRead failure.
            # Model that boundary while compiling and executing the complete production harness.
            (root / "Harness.cs").write_text("using File = Fixture.FileIO;\n" + source, encoding="utf-8")
            (root / "Stubs.cs").write_text(STUBS, encoding="utf-8")
            (root / "global.json").write_text('{"sdk":{"version":"8.0.408","rollForward":"disable"}}', encoding="utf-8")
            (root / "Fixture.csproj").write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net8.0</TargetFramework><OutputType>Exe</OutputType></PropertyGroup></Project>', encoding="utf-8")
            output = root / "result.json"
            env = dotnet_env(DOTNET_CLI_HOME=str(root / "home"))
            env["FIXTURE_PACKAGE"] = str(package)
            dotnet = os.environ.get("RISEON_ANALYZER_DOTNET", "dotnet")
            result = subprocess.run([dotnet, "run", "--project", str(root / "Fixture.csproj"), "--", "-riseonAssetResult", str(output)], env=env, capture_output=True, timeout=180)
            self.assertEqual(result.returncode, 0, (result.stdout + result.stderr).decode(errors="replace"))
            report = json.loads(output.read_bytes())
            self.assertTrue(report["ok"], report)
            self.assertEqual(set(report["assets"]), {"Packages/com.riseon.fixture/fixture.asset", "Packages/com.riseon.fixture/fixture.unknown"})
            if os.name == "nt":
                control = source.replace("var diskRoot = DiskPath(package.resolvedPath);", "var diskRoot = package.resolvedPath;")
                control = control.replace("File.OpenRead(DiskPath(path))", "File.OpenRead(path)")
                self.assertNotEqual(control, source)
                (root / "Harness.cs").write_text("using File = Fixture.FileIO;\n" + control, encoding="utf-8")
                failed = subprocess.run([dotnet, "run", "--project", str(root / "Fixture.csproj"), "--", "-riseonAssetResult", str(output)], env=env, capture_output=True, timeout=180)
                self.assertNotEqual(failed.returncode, 0)
                self.assertIn("Windows Mono long path boundary", json.loads(output.read_bytes())["error"])


STUBS = r'''
using System;
using System.IO;
using System.Text.Json;
namespace Fixture {
    public static class Program { public static void Main() { RiseOn.Sandbox.RiseOnAssetChecks.Run(); } }
    public static class FileIO {
        public static Stream OpenRead(string path) {
            if (Path.DirectorySeparatorChar == '\\' && path.Length >= 260 && !path.StartsWith(@"\\?\")) throw new DirectoryNotFoundException("Windows Mono long path boundary");
            return System.IO.File.OpenRead(path);
        }
        public static void WriteAllText(string path, string text) { System.IO.File.WriteAllText(path, text); }
    }
}
namespace UnityEngine {
    public enum LogType { Error, Exception, Assert }
    public static class Application { public static event Action<string,string,LogType> logMessageReceived; }
    public static class Debug { public static void LogException(Exception e) { Console.Error.WriteLine(e); } }
    public static class JsonUtility { public static string ToJson(object value, bool pretty) { return JsonSerializer.Serialize(value,value.GetType(),new JsonSerializerOptions { IncludeFields=true }); } }
}
namespace UnityEditor {
    [Flags] public enum ImportAssetOptions { ForceUpdate=1, ForceSynchronousImport=2 }
    public static class AssetDatabase {
        public static void ImportAsset(string path, ImportAssetOptions options) { if (!path.StartsWith("Packages/com.riseon.fixture/")) throw new Exception("Invalid asset path"); }
        public static object[] LoadAllAssetsAtPath(string path) { return new object[] { new object() }; }
    }
    public static class EditorApplication { public static void Exit(int code) { if(code!=0) throw new Exception("Harness failed"); } }
}
namespace UnityEditor.PackageManager {
    public sealed class PackageInfo {
        public string name="com.riseon.fixture";
        public string resolvedPath=Environment.GetEnvironmentVariable("FIXTURE_PACKAGE").Replace('\\','/');
        public static PackageInfo[] GetAllRegisteredPackages() { return new[] { new PackageInfo() }; }
    }
}
'''
