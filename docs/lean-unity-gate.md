# Batched Unity gates

The package maintainer selects operations for the changed risk path. A batch runs import, target compilation, tests and pack probes in one owned Editor session. Keep the session receipt and its immutable plan/result files for review.

```python
from riseon.unity_process import run_batch

run_batch(unity, project, [
    {"name": "import", "kind": "import"},
    {"name": "compile-Editor", "kind": "compile", "target": "Editor",
     "expectedAssemblies": ["RiseOn.Widget", "RiseOn.Widget.Editor"]},
    {"name": "EditMode", "kind": "editmode", "testAssemblies": ["RiseOn.Widget.Editor.Tests"]},
    {"name": "PlayMode", "kind": "playmode", "testAssemblies": ["RiseOn.Widget.PlayMode.Tests"]},
    {"name": "assets", "kind": "pack-probe"}
], log, timeout)
```

Every operation needs a unique name and an explicit kind. Compile operations support Editor, Android and iOS, and each carries its own nonempty expected assembly set. Test operations require the installed test framework and the optional `RiseOnBatchTests.cs` adapter; `testAssemblies` and `testNames` narrow the selected tests. A requested test phase with no passing tests fails.

The default pack probe calls `RiseOnAssetChecks.Check`. A custom probe supplies `method` as a qualified static method with signature `bool Check(string resultPath)`. It must write a JSON result with `ok: true` and return true. Unsupported operations, missing/duplicate results, mismatched plan identities and incomplete assembly sets fail.

`sandbox check` runs both test modes by default. For a patch whose test path is untouched, select the required targets and pass an empty `--tests` value. The sandbox needs a test framework dependency and package testables when running package tests. Fresh consumers run import, Editor compile and asset loading in their one batch, with no test framework dependency.

Before opening a cold package graph, `prepare_batch` resolves dependencies with user Assets parked so the API Updater profile can list the exact vendor DLLs before pack import. Warm projects skip this preparatory resolver. The no-Odin contract intentionally prevents C# compilation, so that negative consumer uses its compiler log and expected Requirements diagnostics rather than an executable batch harness.
