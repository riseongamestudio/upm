using System;
using System.Collections.Generic;
using System.Linq;
using System.Threading;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.Diagnostics;
using Microsoft.CodeAnalysis.Operations;

namespace RiseOn.Analyzers
{
    internal static class AnalyzerUtils
    {
        internal static bool IsExempt(Compilation compilation, params string[] assemblies)
        {
            return assemblies.Contains(compilation.AssemblyName, StringComparer.Ordinal);
        }

        internal static bool References(Compilation compilation, string assembly, CancellationToken cancellationToken = default)
        {
            return ReferencedAssemblies(compilation, cancellationToken).Any(candidate => candidate.Name == assembly);
        }

        internal static IEnumerable<IAssemblySymbol> ReferencedAssemblies(Compilation compilation, CancellationToken cancellationToken = default)
        {
            var seen = new HashSet<ISymbol>(SymbolEqualityComparer.Default);
            var pending = new Stack<IAssemblySymbol>(compilation.SourceModule.ReferencedAssemblySymbols);
            while (pending.Count > 0)
            {
                cancellationToken.ThrowIfCancellationRequested();
                var assembly = pending.Pop();
                if (!seen.Add(assembly)) continue;
                yield return assembly;
                foreach (var module in assembly.Modules)
                foreach (var reference in module.ReferencedAssemblySymbols)
                    pending.Push(reference);
            }
        }

        internal static INamedTypeSymbol? TrustedType(Compilation compilation, string metadataName, params string[] assemblies)
        {
            INamedTypeSymbol? result = null;
            foreach (var assembly in ReferencedAssemblies(compilation))
            {
                if (!assemblies.Contains(assembly.Name, StringComparer.Ordinal)) continue;
                var candidate = assembly.GetTypeByMetadataName(metadataName);
                if (candidate == null || !assemblies.Contains(candidate.ContainingAssembly.Name, StringComparer.Ordinal)) continue;
                if (result != null && !SymbolEqualityComparer.Default.Equals(result, candidate)) return null;
                result = candidate;
            }
            return result;
        }

        internal static bool Matches(ISymbol symbol, INamedTypeSymbol? trustedType, params string[] members)
        {
            if (trustedType == null) return false;
            if (symbol is IMethodSymbol method && method.ReducedFrom != null) symbol = method.ReducedFrom;
            for (ISymbol? current = symbol.OriginalDefinition; current != null; current = Overridden(current))
            {
                if (members.Contains(current.Name, StringComparer.Ordinal) &&
                    SymbolEqualityComparer.Default.Equals(current.ContainingType?.OriginalDefinition, trustedType.OriginalDefinition))
                    return true;
            }
            return false;

            static ISymbol? Overridden(ISymbol current)
            {
                return current switch
                {
                    IMethodSymbol candidate => candidate.OverriddenMethod,
                    IPropertySymbol candidate => candidate.OverriddenProperty,
                    IEventSymbol candidate => candidate.OverriddenEvent,
                    _ => null
                };
            }
        }

        internal static void RegisterAccesses(CompilationStartAnalysisContext context, Action<OperationAnalysisContext, ISymbol> analyze)
        {
            context.RegisterOperationAction(operationContext =>
            {
                for (var parent = operationContext.Operation.Parent; parent != null; parent = parent.Parent)
                    if (parent is INameOfOperation) return;
                var symbol = operationContext.Operation switch
                {
                    IInvocationOperation call => call.TargetMethod,
                    IObjectCreationOperation creation => creation.Constructor,
                    IPropertyReferenceOperation property => property.Property,
                    IEventAssignmentOperation assignment when assignment.EventReference is IEventReferenceOperation reference => reference.Event,
                    IMethodReferenceOperation reference => (ISymbol)reference.Method,
                    _ => null
                };
                if (symbol != null) analyze(operationContext, symbol);
            }, OperationKind.Invocation, OperationKind.ObjectCreation, OperationKind.PropertyReference,
                OperationKind.EventAssignment, OperationKind.MethodReference);
        }

        internal static void Report(OperationAnalysisContext context, DiagnosticDescriptor rule, ISymbol symbol)
        {
            var location = context.Operation.Syntax.GetLocation();
            if (location.IsInSource)
                context.ReportDiagnostic(Diagnostic.Create(rule, location, symbol.ToDisplayString()));
        }
    }
}