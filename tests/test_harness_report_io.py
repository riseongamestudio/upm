"""Check the production harness against a supplied production Data analyzer DLL."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from xml.sax.saxutils import escape

from riseon.dotnet_process import dotnet_env
from tooling_test_support import guard_user_wide_state

ROOT = Path(__file__).resolve().parents[1]


class HarnessReportIoTests(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("RISEON_ANALYZER_DOTNET") and os.environ.get("RISEON_DATA_ANALYZER"),
                         "Production Data analyzer and pinned SDK integration")
    def test_state_io_is_local_and_game_save_still_warns(self):
        guard_user_wide_state(self)
        with tempfile.TemporaryDirectory(prefix="riseon-report-io-") as temporary:
            root = Path(temporary)
            dotnet = Path(os.environ["RISEON_ANALYZER_DOTNET"]).resolve()
            analyzer = Path(os.environ["RISEON_DATA_ANALYZER"]).resolve()
            sdk = dotnet.parent / "sdk/8.0.408/Roslyn/bincore"
            references = {"Microsoft.CodeAnalysis": sdk / "Microsoft.CodeAnalysis.dll",
                          "Microsoft.CodeAnalysis.CSharp": sdk / "Microsoft.CodeAnalysis.CSharp.dll",
                          "RiseOn.Data.Generator": analyzer}
            items = "".join('<Reference Include="' + name + '"><HintPath>' + escape(str(path)) + '</HintPath></Reference>'
                            for name, path in references.items())
            (root / "Probe.csproj").write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net8.0</TargetFramework>'
                '<OutputType>Exe</OutputType></PropertyGroup><ItemGroup>' + items + '</ItemGroup></Project>', encoding="utf-8")
            (root / "global.json").write_text('{"sdk":{"version":"8.0.408","rollForward":"disable"}}', encoding="utf-8")
            (root / "NuGet.Config").write_text('<configuration><packageSources><clear /></packageSources></configuration>', encoding="utf-8")
            (root / "Program.cs").write_text(PROGRAM, encoding="utf-8")
            env = dotnet_env(DOTNET_CLI_HOME=str(root / "home"))
            build = subprocess.run([str(dotnet), "build", "--nologo", "--disable-build-servers"], cwd=root, env=env,
                                   capture_output=True, timeout=120)
            self.assertEqual(build.returncode, 0, (build.stdout + build.stderr).decode(errors="replace"))
            run = subprocess.run([str(dotnet), str(root / "bin/Debug/net8.0/Probe.dll"), str(ROOT)], cwd=root, env=env,
                                 capture_output=True, timeout=60)
            self.assertEqual(run.returncode, 0, (run.stdout + run.stderr).decode(errors="replace"))
            self.assertIn(b"HARNESS_REPORT_IO_PASS baseline=1 fixed=0 game=1", run.stdout)
            print(run.stdout.decode().strip())


PROGRAM = r'''
using System;
using System.Collections.Immutable;
using System.IO;
using System.Linq;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.Diagnostics;
using RiseOn.Data.Generator;
internal static class Program {
    private static int Main(string[] args) {
        try {
            var references = ((string)AppContext.GetData("TRUSTED_PLATFORM_ASSEMBLIES")).Split(Path.PathSeparator)
                .Select(path => MetadataReference.CreateFromFile(path)).ToArray();
            var marker = Compile("RiseOn.Data", "public class DataSdk {}", references);
            using var bytes = new MemoryStream();
            var emitted = marker.Emit(bytes);
            if (!emitted.Success) throw new Exception(string.Join("\n", emitted.Diagnostics));
            var withData = references.Append(MetadataReference.CreateFromImage(bytes.ToArray())).ToArray();
            var root = args[0];
            var source = File.ReadAllText(Path.Combine(root, "sandbox/Editor/RiseOnPackChecks.cs")).Replace("\r\n", "\n");
            var stubs = File.ReadAllText(Path.Combine(root, "tests/fixtures/harness-shadow/UnityStubs.cs"));
            const string start = "        // Harness batch-state IO is not player save data.\n#pragma warning disable RODA001\n";
            const string end = "        }\n#pragma warning restore RODA001\n        public static void InstallOdinDefines()";
            if (!source.Contains(start) || !source.Contains(end)) throw new Exception("Missing constructor-local suppression boundary.");
            var baseline = source.Replace(start, "").Replace(end, "        }\n        public static void InstallOdinDefines()");
            Check("baseline", baseline, "", 1);
            Check("fixed", source, "", 0);
            Check("game", source, "class GameSave { void Save(string path) { System.IO.File.WriteAllText(path, \"save\"); } }", 1);
            Console.WriteLine("HARNESS_REPORT_IO_PASS baseline=1 fixed=0 game=1");
            return 0;
            void Check(string name, string harness, string game, int expected) {
                var compilation = Compile("RiseOn.Sandbox", harness + "\n" + game, withData)
                    .AddSyntaxTrees(CSharpSyntaxTree.ParseText(stubs));
                var errors = compilation.GetDiagnostics().Where(d => d.Severity == DiagnosticSeverity.Error).ToArray();
                if (errors.Length > 0) throw new Exception(string.Join("\n", errors.Select(d => d.ToString())));
                var diagnostics = compilation.WithAnalyzers(ImmutableArray.Create<DiagnosticAnalyzer>(new DataWriteAnalyzer()))
                    .GetAnalyzerDiagnosticsAsync().GetAwaiter().GetResult();
                if (diagnostics.Any(d => d.Id == "AD0001") || diagnostics.Count(d => d.Id == "RODA001" && !d.IsSuppressed) != expected)
                    throw new Exception(name + ": " + string.Join("\n", diagnostics));
            }
        } catch (Exception error) { Console.Error.WriteLine(error); return 1; }
    }
    private static CSharpCompilation Compile(string name, string source, MetadataReference[] references) {
        return CSharpCompilation.Create(name, new[] { CSharpSyntaxTree.ParseText(source) }, references,
            new CSharpCompilationOptions(OutputKind.DynamicallyLinkedLibrary));
    }
}
'''
