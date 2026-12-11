# Batched Unity gates

The package maintainer selects operations for the changed risk path. A batch runs import, target compilation, tests and pack probes in one owned Editor session. Keep the session receipt and its immutable plan/result files for review.

```python
from riseon.unity_process import run_batch

run_batch(unity, project, [
    {"name": "import", "kind": "import"},
    {"name": "compile-Editor", "kind": "compile", "target": "Editor",
     "expectedAssemblies": ["RiseOn.Widget", "RiseOn.Widget.Editor"]},
    {"name": "EditMode", "kind": "editmode", "packageTestAssemblies": ["RiseOn.Widget.Tests"]},
    {"name": "PlayMode", "kind": "playmode", "packageTestAssemblies": ["RiseOn.Widget.Tests"]},
    {"name": "assets", "kind": "pack-probe"}
], log, timeout, expected_test_packages=[
    {"name": "com.riseon.widget", "assemblies": ["RiseOn.Widget.Tests"]}
])
```

Every operation needs a unique name and an explicit kind. Compile operations support Editor, Android and iOS, and each carries its own nonempty expected assembly set. Test operations require the installed test framework and the optional `RiseOnBatchTests.cs` adapter. Package plans declare all test asmdefs of every package under release. All declared test assemblies must compile. `TestRunnerApi` owns mode selection and test discovery; the adapter runs every discovered package assembly with test cases in each mode. Shared helper assemblies may contain no test cases. A package with test asmdefs must contribute passing tests to the combined mode receipts, and every selected runnable assembly must run and pass. Harness placeholder tests cannot satisfy this requirement. Package suite operations cannot narrow tests by name. Standalone focused operations may use `testAssemblies` and `testNames` instead.

The default pack probe calls `RiseOnAssetChecks.Check`. A custom probe supplies `method` as a qualified static method with signature `bool Check(string resultPath)`. It must write a JSON result with `ok: true` and return true. Unsupported operations, missing/duplicate results, mismatched plan identities and incomplete assembly sets fail.

`sandbox check` runs both test modes by default. For a patch whose test path is untouched, select the required targets and pass an empty `--tests` value. The sandbox needs a test framework dependency and package testables when running package tests. Fresh consumers run import, Editor compile and asset loading in their one batch, with no test framework dependency.

Before opening a cold package graph, `prepare_batch` resolves dependencies with user Assets parked so the API Updater profile can list the exact vendor DLLs before pack import. Warm projects skip this preparatory resolver. The no-Odin contract intentionally prevents C# compilation, so that negative consumer uses its compiler log and expected Requirements diagnostics rather than an executable batch harness.
