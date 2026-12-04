using System;
using System.Collections.Immutable;
using System.IO;
using System.Linq;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.Diagnostics;

namespace RiseOn.Analyzers.Testing
{
    internal static class AnalyzerHarness
    {
        private static readonly ImmutableArray<MetadataReference> platformReferences =
            ((string)AppContext.GetData("TRUSTED_PLATFORM_ASSEMBLIES")!).Split(Path.PathSeparator)
            .Select(path => (MetadataReference)MetadataReference.CreateFromFile(path)).ToImmutableArray();

        internal static CSharpCompilation Compile(string assembly, string source, params MetadataReference[] references)
        {
            return CSharpCompilation.Create(assembly,
                new[] { CSharpSyntaxTree.ParseText(source, new CSharpParseOptions(LanguageVersion.CSharp9), "Consumer.cs") },
                platformReferences.AddRange(references), new CSharpCompilationOptions(OutputKind.DynamicallyLinkedLibrary));
        }

        internal static PortableExecutableReference Reference(CSharpCompilation compilation)
        {
            using var stream = new MemoryStream();
            var emitted = compilation.Emit(stream);
            if (!emitted.Success) throw new InvalidOperationException(string.Join("\n", emitted.Diagnostics));
            return MetadataReference.CreateFromImage(stream.ToArray());
        }

        internal static ImmutableArray<Diagnostic> Diagnostics(DiagnosticAnalyzer analyzer, CSharpCompilation compilation)
        {
            var errors = compilation.GetDiagnostics().Where(diagnostic => diagnostic.Severity is DiagnosticSeverity.Error).ToArray();
            if (errors.Length > 0) throw new InvalidOperationException(string.Join("\n", errors.Select(error => error.ToString())));
            var diagnostics = compilation.WithAnalyzers(ImmutableArray.Create(analyzer)).GetAnalyzerDiagnosticsAsync().GetAwaiter().GetResult();
            if (diagnostics.Any(diagnostic => diagnostic.Id is "AD0001"))
                throw new InvalidOperationException(string.Join("\n", diagnostics));
            return diagnostics.OrderBy(diagnostic => diagnostic.Location.SourceSpan.Start).ThenBy(diagnostic => diagnostic.Id).ToImmutableArray();
        }

        internal static void AssertDiagnostics(DiagnosticAnalyzer analyzer, CSharpCompilation compilation, params string[] ids)
        {
            var diagnostics = Diagnostics(analyzer, compilation);
            if (!diagnostics.Select(diagnostic => diagnostic.Id).SequenceEqual(ids) || diagnostics.Any(diagnostic => !diagnostic.Location.IsInSource))
                throw new InvalidOperationException("Expected [" + string.Join(", ", ids) + "]; received [" + string.Join(", ", diagnostics) + "]");
        }
    }
}