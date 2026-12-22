"""The current authoring floor must not rewrite historical distributions."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import index
from riseon import config, consumer, init_pack, sandbox, upgrade_game
from riseon.validate import Registry, validate_files
import test_init_keywords
from test_tooling import good


class UnityBaselineTests(unittest.TestCase):
    def test_unity_minimum_rejects_noncanonical_or_oversized_fields(self):
        for unity, release in (("06000.7", "0f1"), ("6000.07", "0f1"),
                               ("6000.7", "00f1"), ("6000.7", "0f01"),
                               ("9" * 5000 + ".7", "0f1"), ("6000.7", "9" * 5000 + "f1")):
            with self.subTest(unityLength=len(unity), releaseLength=len(release)):
                self.assertFalse(config.unity_minimum_supported(unity, release))

    def test_inventory_matches_installed_editor_snapshot(self):
        inventory = json.loads((Path(__file__).parent / "fixtures/unity6000.7-builtins.json").read_bytes())
        self.assertEqual(config.UNITY_VERSION, inventory["unityVersion"])
        self.assertEqual(config.UNITY_MODULES, set(inventory["modules"]))
        self.assertEqual(config.UNITY_BUILTIN_PACKAGES, inventory["packages"])
        self.assertFalse(set(inventory["excludedFeatureSets"]) & config.UNITY_BUILTIN_PACKAGES.keys())
        recipe = json.loads((Path(__file__).parents[1] / "sandbox/sandbox.json").read_bytes())
        self.assertEqual(recipe["unity"], config.UNITY_VERSION)

    def test_current_source_rejects_older_missing_malformed_and_preview_minimum(self):
        for unity, release in (("6000.3", "19f1"), ("6000.6", "9f1"),
                               ("6000.7", "0b9"), ("6000.7", "0a1"),
                               ("6000.7", None), ("6000.7", "invalid"),
                               ("6000.7.0f1", None), (None, None), (6000.7, "0f1")):
            files = good()
            manifest = json.loads(files["package.json"])
            manifest["unity"] = unity
            manifest.pop("unityRelease", None)
            if release is not None:
                manifest["unityRelease"] = release
            files["package.json"] = json.dumps(manifest).encode()
            for kind in ("worktree", "ref"):
                with self.subTest(unity=unity, release=release, kind=kind):
                    report = validate_files(files, release=True, source_kind=kind,
                                            repository="riseongamestudio/Fixture")
                    self.assertIn("E_UNITY_MINIMUM", {d.code for d in report.diagnostics})

    def test_current_source_accepts_floor_and_newer_minimum(self):
        for unity, release in (("6000.7", "0f1"), ("6000.7", "1f1"),
                               ("6000.7", "0p1"), ("6000.8", None), ("6001.0", None)):
            files = good()
            manifest = json.loads(files["package.json"])
            manifest["unity"] = unity
            manifest.pop("unityRelease", None)
            if release is not None:
                manifest["unityRelease"] = release
            files["package.json"] = json.dumps(manifest).encode()
            with self.subTest(unity=unity, release=release):
                report = validate_files(files, release=True, repository="riseongamestudio/Fixture")
                self.assertNotIn("E_UNITY_MINIMUM", {d.code for d in report.diagnostics})

    def test_init_overrides_historical_skeleton_minimum_in_root_and_monorepo(self):
        fixture = test_init_keywords.InitKeywordTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.manifest.update(unity="2022.3", unityRelease="1f1")
        fixture.skeleton["package.json"] = json.dumps(fixture.manifest).encode()
        for folder in (".", "Core"):
            with self.subTest(folder=folder), patch.object(init_pack, "read_ref", return_value=fixture.skeleton):
                _, files, _ = init_pack.build(fixture.args(path=folder))
                manifest = json.loads(files[("" if folder == "." else folder + "/") + "package.json"])
                self.assertEqual((manifest["unity"], manifest.get("unityRelease")), ("6000.7", "0f1"))

    def test_historical_archive_and_index_keep_old_minimum(self):
        files = good()
        manifest = json.loads(files["package.json"])
        manifest.update(unity="6000.3", unityRelease="19f1")
        files["package.json"] = json.dumps(manifest).encode()
        report = validate_files(files, release=True, source_kind="archive",
                                repository="riseongamestudio/Fixture")
        self.assertNotIn("E_UNITY_MINIMUM", {d.code for d in report.diagnostics})
        from test_tooling import tgz
        result = index.read_manifest(tgz({"package/" + p: b for p, b in files.items()}))
        self.assertEqual((result["unity"], result["unityRelease"]), ("6000.3", "19f1"))

    def test_vendor_metadata_has_no_riseon_authoring_floor(self):
        files = {"package.json": json.dumps({"name": "com.vendor.fixture", "version": "1.0.0",
                                             "unity": "2022.3"}).encode()}
        report = validate_files(files, profile="vendor")
        self.assertNotIn("E_UNITY_MINIMUM", {d.code for d in report.diagnostics})

    def test_upgrade_plan_rejects_older_project_before_editor_launch(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "ProjectSettings").mkdir()
            path = root / "ProjectSettings/ProjectVersion.txt"
            path.write_text("m_EditorVersion: 6000.3.19f1\n", encoding="utf-8")
            with self.assertRaisesRegex(upgrade_game.UpgradeError, "E_UNITY_VERSION"):
                upgrade_game.editor_version(root)
            path.write_text("m_EditorVersion: 6000.7.0f1\n", encoding="utf-8")
            self.assertEqual(upgrade_game.editor_version(root), "6000.7.0f1")

    def test_upgrade_builtin_closure_uses_67_inventory_without_git(self):
        name = "com.riseon.fixture"
        def fetch(url):
            self.assertTrue(url.endswith("/" + name))
            return {"name": name, "versions": {"2.0.0": {
                "name": name, "version": "2.0.0", "unity": "6000.7", "unityRelease": "0f1",
                "dependencies": {"com.unity.ugui": "1.0.0"}}}}
        locked = {name: {"version": "1.0.0", "source": "registry", "url": upgrade_game.RISEON, "dependencies": {}}}
        manifest = {"dependencies": {name: "1.0.0"}}
        chosen, items, _, _ = upgrade_game.graph(Path("unused"), manifest, locked, name, "2.0.0",
                                                Registry(fetch=fetch), config.UNITY_VERSION)
        self.assertEqual(chosen["com.unity.ugui"], "2.7.0")
        self.assertTrue(items["com.unity.modules.ui"]["builtin"])

    def test_sandbox_installs_the_baseline_test_framework(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            source.mkdir()
            unity = root / "Unity.exe"
            unity.write_bytes(b"fixture, never executed")
            odin = root / "Odin"
            odin.mkdir()
            output = root / "project"
            def launch(exe, arguments, log, timeout):
                if "-createProject" in arguments:
                    (output / "Packages").mkdir()
                    (output / "ProjectSettings").mkdir()
                    (output / "ProjectSettings/ProjectVersion.txt").write_text(
                        "m_EditorVersion: 6000.7.0f1\n", encoding="utf-8")
                    (output / "Packages/manifest.json").write_text('{"dependencies":{}}', encoding="utf-8")
                return 0
            args = SimpleNamespace(output=output, unity=unity, profile="odin", odin_source=odin,
                                   source=[source], dependency=[], recipe=None, local_root=None, timeout=10)
            snapshot = {**good(), "Tests/Fixtures~/Host.cs": b"fixture"}
            sdk = {"Sirenix.OdinInspector.Attributes.dll": b"fixture", "Sirenix.OdinInspector.Editor.dll": b"fixture"}
            with patch.object(sandbox, "read_worktree", return_value=snapshot), \
                 patch.object(sandbox, "read_directory", return_value=sdk), \
                 patch.object(sandbox, "run_git", return_value=SimpleNamespace(returncode=1)), \
                 patch.object(sandbox, "run_unity", side_effect=launch):
                self.assertEqual(sandbox.create(args), 0)
            manifest = json.loads((output / "Packages/manifest.json").read_bytes())
            self.assertEqual(manifest["dependencies"]["com.unity.test-framework"], "1.9.0")
            self.assertEqual((output / "Assets/TestFixtures/com.riseon.fixture/Host.cs").read_bytes(), b"fixture")

    def test_existing_consumer_rejects_old_editor_without_launch(self):
        import test_existing_consumer
        with TemporaryDirectory() as temporary:
            args = test_existing_consumer.ExistingConsumerTests().fixture(Path(temporary))
            (args.project / "ProjectSettings/ProjectVersion.txt").write_text(
                "m_EditorVersion: 6000.3.19f1\n", encoding="utf-8")
            with patch.object(consumer, "run_unity") as launch, self.assertRaisesRegex(ValueError, "pinned version"):
                consumer.check(args)
            launch.assert_not_called()


class SandboxBaselineTests(unittest.TestCase):
    def test_check_rejects_old_missing_or_mismatched_state_before_writes(self):
        for recorded, project_version in (("6000.3.19f1", "6000.3.19f1"),
                                          ("6000.3.19f1", "6000.7.0f1"),
                                          ("6000.7.0f1", "6000.3.19f1"),
                                          ("6000.7.0f1", "6000.7.0f10"),
                                          (None, "6000.7.0f1")):
            with self.subTest(recorded=recorded, project=project_version), TemporaryDirectory() as temporary:
                project = Path(temporary)
                (project / "Assets/Editor").mkdir(parents=True)
                (project / "ProjectSettings").mkdir()
                (project / "ProjectSettings/ProjectVersion.txt").write_text(
                    "m_EditorVersion: " + project_version + "\n", encoding="utf-8")
                state = dict(schemaVersion=1, profile="no-odin", unity="Unity.exe", unityVersion=recorded, packages=[])
                (project / "riseon-sandbox.json").write_text(json.dumps(state), encoding="utf-8")
                before = {p.relative_to(project): p.read_bytes() for p in project.rglob("*") if p.is_file()}
                with patch.object(sandbox, "run_unity", side_effect=AssertionError("Editor must not launch")) as launch:
                    with self.assertRaisesRegex(ValueError, "requires Unity 6000.7.0f1"):
                        sandbox.check(SimpleNamespace(project=project, targets="Editor", timeout=10))
                    launch.assert_not_called()
                self.assertEqual(before, {p.relative_to(project): p.read_bytes() for p in project.rglob("*") if p.is_file()})

    def test_create_rejects_version_prefix_collision(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            unity = root / "Unity.exe"
            unity.write_bytes(b"fixture")
            source = root / "source"
            source.mkdir()
            output = root / "project"
            def launch(*unused):
                (output / "ProjectSettings").mkdir()
                (output / "ProjectSettings/ProjectVersion.txt").write_text(
                    "m_EditorVersion: 6000.7.0f10\n", encoding="utf-8")
                (output / "Packages").mkdir()
                (output / "Packages/manifest.json").write_text('{"dependencies":{}}', encoding="utf-8")
                return 0
            args = SimpleNamespace(output=output, unity=unity, profile="no-odin", odin_source=None,
                                   source=[source], dependency=[], recipe=None, local_root=None, timeout=10)
            with patch.object(sandbox, "read_worktree", return_value=good()), \
                 patch.object(sandbox, "run_git", return_value=SimpleNamespace(returncode=1)), \
                 patch.object(sandbox, "run_unity", side_effect=launch), \
                 self.assertRaisesRegex(ValueError, "requires Unity 6000.7.0f1"):
                sandbox.create(args)

    def test_create_rejects_old_recipe_before_launch(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            unity = root / "Unity.exe"
            unity.write_bytes(b"fixture")
            recipe = root / "recipe.json"
            recipe.write_text(json.dumps(dict(schemaVersion=1, unity="6000.3.19f1", packages=[dict(source="Pack")])), encoding="utf-8")
            args = SimpleNamespace(output=root / "project", unity=unity, profile="no-odin", odin_source=None,
                                   source=[], dependency=[], recipe=recipe, local_root=root, timeout=10)
            with patch.object(sandbox, "read_worktree", return_value=good()), \
                 patch.object(sandbox, "run_git", return_value=SimpleNamespace(returncode=1)), \
                 patch.object(sandbox, "run_unity", side_effect=AssertionError("Editor must not launch")) as launch:
                with self.assertRaisesRegex(ValueError, "requires Unity 6000.7.0f1"):
                    sandbox.create(args)
                launch.assert_not_called()
            self.assertFalse(args.output.exists())
