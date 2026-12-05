using System;
using System.IO;

internal static class Program {
    private static int Main(string[] args) {
        try {
            RiseOn.Sandbox.RiseOnPackChecks.Run();
            if (UnityEditor.EditorApplication.ExitCode != 7 || UnityEngine.Debug.Count != 1) throw new InvalidOperationException("Sandbox failure was not logged and returned.");
            var result = args[Array.IndexOf(args, "-riseonResult") + 1];
            if (!File.ReadAllText(result).Contains("Editor compilation failed.")) throw new InvalidOperationException("Sandbox report lost the original exception.");
            RiseOn.Upgrade.ResolveAndCheck.Run();
            if (UnityEditor.EditorApplication.ExitCode != 7 || UnityEngine.Debug.Count != 2) throw new InvalidOperationException("Upgrade failure was not logged and returned.");
            if (!File.ReadAllText(result).Contains("\"ok\":false")) throw new InvalidOperationException("Upgrade did not write a failed result.");
            Console.WriteLine("HARNESS_SHADOW_PASS");
            return 0;
        }
        catch (Exception error) { Console.Error.WriteLine(error); return 1; }
    }
}