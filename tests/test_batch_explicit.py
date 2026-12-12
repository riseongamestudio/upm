"""Opt-in, one-session Unity proof of production discovery and shared selection."""
import json
import os
from pathlib import Path
import shutil
import unittest

from riseon.unity_process import run_batch
from tooling_test_support import guard_user_wide_state

ROOT = Path(__file__).resolve().parents[1]


class ExplicitBatchIntegration(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("RISEON_EXPLICIT_UNITY"), "One-session Unity Explicit fixture")
    def test_shared_automatic_and_named_filters_never_opt_in_explicit(self):
        guard_user_wide_state(self, unity=True)
        work = Path(os.environ["RISEON_EXPLICIT_WORK"]).resolve()
        project = work / "project"
        self.assertTrue(not project.exists() or os.environ.get("RISEON_EXPLICIT_RESUME") == "1",
                        "Keep previous evidence; opt in explicitly to resume the same fixture")
        editor = project / "Assets/Editor"
        editor.mkdir(parents=True, exist_ok=True)
        for name in ("RiseOnPackChecks.cs", "RiseOnBatchTests.cs"):
            shutil.copyfile(ROOT / "sandbox/Editor" / name, editor / name)
        for folder, assembly, source in (("EditorCases", "Explicit.Editor", "Cases.cs"), ("PlayerCases", "Explicit.Player", "Play.cs")):
            destination = project / "Assets" / folder
            destination.mkdir(exist_ok=True)
            shutil.copyfile(ROOT / "tests/fixtures/explicit-batch" / source, destination / source)
            (destination / (assembly + ".asmdef")).write_text(json.dumps(dict(name=assembly,
                optionalUnityReferences=["TestAssemblies"], includePlatforms=["Editor"] if folder == "EditorCases" else [])), encoding="utf-8")
        for directory in ("Packages", "ProjectSettings", "UserSettings"):
            (project / directory).mkdir(exist_ok=True)
        # Seed the exact installed framework offline, avoiding a second Editor
        # just for package resolution. Unity owns import and actual discovery.
        cache = Path(os.environ["RISEON_EXPLICIT_PACKAGE_CACHE"])
        lock = {}
        for name in ("com.unity.test-framework", "com.unity.ext.nunit"):
            source = next(cache.glob(name + "@*"))
            destination = project / "Packages" / name
            if not destination.exists():
                shutil.copytree(source, destination)
            manifest = json.loads((destination / "package.json").read_bytes())
            lock[name] = dict(version="file:" + name, depth=0, source="embedded", dependencies=manifest.get("dependencies", {}))
        for name in ("com.unity.modules.imgui", "com.unity.modules.jsonserialize"):
            lock[name] = dict(version="1.0.0", depth=1, source="builtin", dependencies={})
        (project / "Packages/packages-lock.json").write_text(json.dumps(dict(dependencies=lock)), encoding="utf-8")
        (project / "Packages/manifest.json").write_text(json.dumps(dict(dependencies={})), encoding="utf-8")
        (project / "ProjectSettings/ProjectVersion.txt").write_text("m_EditorVersion: 6000.3.19f1\n", encoding="utf-8")
        packages = [dict(name="fixture", assemblies=["Explicit.Editor", "Explicit.Player"])]
        steps = [dict(name=mode, kind=mode, packageTestAssemblies=packages[0]["assemblies"]) for mode in ("editmode", "playmode")]
        normal = "ExplicitBatchFixture.Shared.Normal"
        steps += [dict(name="named-method", kind="editmode", testAssemblies=["Explicit.Editor"],
                       testNames=[normal, "ExplicitBatchFixture.Shared.ProcessFaultCanary"]),
                  dict(name="named-fixture", kind="editmode", testAssemblies=["Explicit.Editor"],
                       testNames=["ExplicitBatchFixture.Shared", "ExplicitBatchFixture.Inherited"])]
        code = run_batch(os.environ["RISEON_EXPLICIT_UNITY"], project, steps, work / "fixture.log", 600,
                         expected_test_packages=packages)
        self.assertEqual(code, 0)
        self.assertFalse((project / "explicit-canary-ran.txt").exists())
        result = json.loads((project / "batch-result.json").read_bytes())
        for row in result["operations"]:
            cases = [case for suite in row["discoveredTestSuites"] for case in suite["cases"]]
            self.assertEqual(row["passed"], 1)
            self.assertEqual(sum(c["disposition"] == "required" for c in cases), 1)
            excluded = [c for c in cases if c["disposition"] == "excluded-explicit"]
            self.assertEqual(len(excluded), 1 if row["kind"] == "playmode" else 3)
            self.assertTrue(all(c["reason"] and c["explicitSource"] for c in excluded))
