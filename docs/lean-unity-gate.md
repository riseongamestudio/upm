# Batched Unity gates

The package maintainer selects operations for the changed risk path. A batch runs import, target compilation, tests and pack probes in one owned Editor session. Keep the session receipt and its immutable plan/result files for review.

```python
from riseon.unity_process import run_batch

run_batch(unity, project, [
    {"name": "import", "kind": "import"},
    {"name": "compile-Editor", "kind": "compile", "target": "Editor",
     "expectedAssemblies": ["RiseOn.Widget", "RiseOn.Widget.Editor"]},
    {"name": "EditMode", "kind": "editmode", "packageTestAssemblies": ["RiseOn.Widget", "RiseOn.Widget.Tests"]},
    {"name": "PlayMode", "kind": "playmode", "packageTestAssemblies": ["RiseOn.Widget", "RiseOn.Widget.Tests"]},
    {"name": "assets", "kind": "pack-probe"}
], log, timeout, expected_test_packages=[
    {"name": "com.riseon.widget", "assemblies": ["RiseOn.Widget.Tests"],
     "candidateAssemblies": ["RiseOn.Widget", "RiseOn.Widget.Tests"]}
])
```

Every operation needs a unique name and an explicit kind. Compile operations support Editor, Android and iOS, and each carries its own nonempty expected assembly set. Test operations require the installed test framework and the optional `RiseOnBatchTests.cs` adapter. Package plans identify all owned assemblies, plus the minimum test assemblies declared by test asmdefs. All declared test assemblies must compile. `TestRunnerApi` owns mode selection and discovery across every owned assembly, including tests outside conventional folders. Package coverage runs both modes exactly once and cannot narrow tests by name. Shared helper assemblies may contain no test cases; a package declaring tests must contribute passing tests across the two modes.

The adapter records every discovered suite and leaf case before selection, including full name, assembly, mode, ancestor names and Unity/NUnit run state. Shared operations always exclude Explicit leaves and descendants of Explicit fixtures, even when testNames names them. Exact per-assembly leaf allowlists prevent assembly or fixture filters from opting them in. Each excluded case retains its Explicit source and reason; it is never counted as passed. This runner has no Explicit opt-in operation. A process-isolated test requires a separately declared process outside the shared batch.

The launcher parses Unity's NUnit XML with the standard XML library and verifies every required case, assembly, execution counter and aggregate outcome. Non-Explicit ignored, skipped, inconclusive, failed or missing cases fail. Only proven Explicit exclusions can explain NUnit aggregate Skipped/Skipped:Ignored propagation; arbitrary skip messages cannot. A package declaring tests must still contribute real passing non-Explicit cases. NUnit testcasecount describes its unfiltered source tree and may exceed executed total; the discovery inventory and all execution counters are checked independently. New receipts use caseEvidenceVersion 1. Legacy receipts require case-level or ancestor XML runstate="Explicit" as exclusion evidence, and cannot prove the corrected selector. A separate validation.json records the normalized exclusions without changing Unity results. A phase label, compiled DLL, placeholder suite or positive aggregate cannot prove execution. Keep the XML beside the immutable plan and result. Standalone focused operations may use `testAssemblies` and `testNames` instead.

The default pack probe calls `RiseOnAssetChecks.Check`. A custom probe supplies `method` as a qualified static method with signature `bool Check(string resultPath)`. It must write a JSON result with `ok: true` and return true. Unsupported operations, missing/duplicate results, mismatched plan identities and incomplete assembly sets fail.

`sandbox check` runs both test modes by default. For a patch whose test path is untouched, select the required targets and pass an empty `--tests` value. The sandbox needs a test framework dependency and package testables when running package tests. Fresh consumers run import, Editor compile and asset loading in their one batch, with no test framework dependency.

Before opening a cold package graph, `prepare_batch` resolves dependencies with user Assets parked so the API Updater profile can list the exact vendor DLLs before pack import. Warm projects skip this preparatory resolver. The no-Odin contract intentionally prevents C# compilation, so that negative consumer uses its compiler log and expected Requirements diagnostics rather than an executable batch harness.
