using UnityEditor.TestTools.TestRunner.Api;
using UnityEngine;

namespace RiseOn.Sandbox {
    // Installed only for sessions that request tests; consumers keep declared dependencies only.
    internal static class RiseOnBatchTests {
        private static TestRunnerApi api;
        private static readonly Callbacks callbacks = new Callbacks();

        public static void Register() {
            if (api != null) return;
            api = ScriptableObject.CreateInstance<TestRunnerApi>();
            api.RegisterCallbacks(callbacks);
        }

        public static void Run(string kind, string[] assemblies, string[] names) {
            Register();
            api.Execute(new ExecutionSettings(new Filter {
                testMode = kind == "editmode" ? TestMode.EditMode : TestMode.PlayMode,
                assemblyNames = assemblies, testNames = names
            }));
        }

        private sealed class Callbacks : ICallbacks {
            public void RunStarted(ITestAdaptor tests) { }
            public void TestStarted(ITestAdaptor test) { }
            public void TestFinished(ITestResultAdaptor result) { }
            public void RunFinished(ITestResultAdaptor result) {
                TestRunnerApi.SaveResultToFile(result, RiseOnPackChecks.TestResultPath());
                RiseOnPackChecks.FinishTests(result.PassCount, result.FailCount, result.InconclusiveCount, result.Message);
            }
        }
    }
}