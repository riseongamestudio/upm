using System.Collections.Immutable;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.Diagnostics;
using RiseOn.Analyzers;

namespace RiseOn.Scene.Analyzers
{
    [DiagnosticAnalyzer(LanguageNames.CSharp)]
    public sealed class ProbeAnalyzer : DiagnosticAnalyzer
    {
        private static readonly DiagnosticDescriptor rule = new DiagnosticDescriptor("RSC1001", "Fixture",
            "Use RiseOn.Scene.SceneSdk instead of {0}; suppress locally with #pragma warning disable RSC1001.",
            "Usage", DiagnosticSeverity.Warning, true);

        public override ImmutableArray<DiagnosticDescriptor> SupportedDiagnostics => ImmutableArray.Create(rule);

        public override void Initialize(AnalysisContext context)
        {
            context.ConfigureGeneratedCodeAnalysis(GeneratedCodeAnalysisFlags.None);
            context.EnableConcurrentExecution();
            context.RegisterCompilationStartAction(start =>
            {
                if (!AnalyzerUtils.References(start.Compilation, "RiseOn.Scene.Core") ||
                    AnalyzerUtils.IsExempt(start.Compilation, "RiseOn.Scene.Core", "RiseOn.Scene.Editor", "RiseOn.Scene.Adapter")) return;
                var sdk = AnalyzerUtils.TrustedType(start.Compilation, "Vendor.Api", "Vendor.Sdk");
                var extensions = AnalyzerUtils.TrustedType(start.Compilation, "Vendor.Extensions", "Vendor.Sdk");
                AnalyzerUtils.RegisterAccesses(start, (operation, symbol) =>
                {
                    if (AnalyzerUtils.Matches(symbol, sdk, "Call", "Execute", "Value", "Changed", ".ctor") ||
                        AnalyzerUtils.Matches(symbol, extensions, "Run")) AnalyzerUtils.Report(operation, rule, symbol);
                });
            });
        }
    }
}