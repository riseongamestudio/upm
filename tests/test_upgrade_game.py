"""G23: read-only plans, GUID-scoped data migration and local transactions."""
import argparse
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from riseon import config, upgrade_game as up, yaml_migration as yaml
from riseon.release import dump, sha
from riseon.validate import Registry

NAME = "com.riseon.fixture"
OTHER = "com.riseon.other"
GUID = "1" * 32
ASSET = "a" * 32


def write(root, path, data):
    path = root / path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data if isinstance(data, bytes) else data.encode())


class UpgradeTests(unittest.TestCase):
    def setUp(self):
        base = os.environ.get("RISEON_TEST_ROOT")
        if base:
            Path(base).mkdir(parents=True, exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(prefix="g23-", dir=base)
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        self.root = self.base / "game with spaces"
        self.root.mkdir()
        self.manifest = {"dependencies": {NAME: "1.0.0"}, "scopedRegistries": [
            {"name": "RiseOn", "url": up.RISEON, "scopes": ["com.riseon", "com.google.firebase"]}]}
        self.lock = {NAME: {"version": "1.0.0", "depth": 0, "source": "registry", "url": up.RISEON, "dependencies": {}}}
        self.docs = {NAME: {"name": NAME, "dist-tags": {"latest": "2.0.0"}, "versions": {
            v: {"name": NAME, "version": v, "unity": "6000.3", "dependencies": {}} for v in ("1.0.0", "2.0.0")}}}
        self.save()
        write(self.root, "ProjectSettings/ProjectVersion.txt", "m_EditorVersion: " + config.UNITY_VERSION + "\n")
        write(self.root, "ProjectSettings/ProjectSettings.asset", "bundleVersion: 1.0\nAndroidBundleVersionCode: 17\n")
        write(self.root, ".gitignore", "Temp/\nLibrary/\n")
        subprocess.run(["git", "init", "-b", "main", str(self.root)], check=True, capture_output=True)
        up.git(self.root, "config", "user.name", "Fixture")
        up.git(self.root, "config", "user.email", "fixture@example.invalid")
        up.git(self.root, "config", "core.autocrlf", "false")
        # Keep background Git housekeeping out of byte-for-byte read-only assertions.
        up.git(self.root, "config", "maintenance.auto", "false")
        up.git(self.root, "config", "gc.auto", "0")
        self.commit()

    def save(self):
        write(self.root, up.MANIFEST, dump(self.manifest))
        write(self.root, up.LOCK, dump({"dependencies": self.lock}))

    def commit(self):
        up.git(self.root, "add", "--", ".")
        up.git(self.root, "commit", "-m", "Fixture")

    def registry(self):
        def fetch(url):
            name = url.split("?")[0].rsplit("/", 1)[-1]
            return self.docs.get(name, {"name": name, "versions": {}})
        return Registry(up.mappings(self.manifest), fetch=fetch)

    def plan(self, **kwargs):
        return up.make_plan(self.root, [NAME], registry=self.registry(), **kwargs)

    def assert_code(self, expected, call):
        with self.assertRaises(up.UpgradeError) as caught:
            call()
        self.assertEqual(caught.exception.code, expected)

    def test_plan_is_read_only_and_uses_exact_scope(self):
        before = {p.relative_to(self.root): p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        plan = self.plan()
        self.assertTrue(plan["readOnly"])
        self.assertTrue(plan["packages"][0]["ok"])
        self.assertEqual(plan["packages"][0]["target"], "2.0.0")
        after = {p.relative_to(self.root): p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        self.assertEqual(before, after)
        merged = up.mappings({"scopedRegistries": self.manifest["scopedRegistries"] + [
            {"url": up.RISEON, "scopes": ["com.riseon"]},
            {"url": "https://package.openupm.com", "scopes": ["com.google"]}]})
        self.assertEqual(config.registry_for("com.google.firebase.app", merged), up.RISEON)
        self.assert_code("E_SCOPE_CONFLICT", lambda: up.mappings({"scopedRegistries": [
            *self.manifest["scopedRegistries"], {"url": "https://example.invalid", "scopes": ["com.riseon"]}]}))

    def test_resolved_root_override_is_baseline_and_prevents_downgrade(self):
        self.manifest["dependencies"][OTHER] = "1.0.0"
        self.lock[NAME]["version"] = "1.1.0"
        self.lock[OTHER] = {"version": "1.0.0", "depth": 0, "source": "registry", "url": up.RISEON,
                            "dependencies": {NAME: "1.1.0"}}
        self.docs[NAME]["versions"]["1.1.0"] = {"name": NAME, "version": "1.1.0", "dependencies": {}}
        self.save()
        self.commit()
        entry = self.plan()["packages"][0]
        self.assertTrue(entry["ok"], entry)
        self.assertEqual(entry["requested"], "1.0.0")
        self.assertEqual(entry["current"], "1.1.0")
        self.assertEqual(entry["changedPackages"][NAME], {"from": "1.1.0", "to": "2.0.0"})
        self.assertEqual(self.plan(version="1.0.0")["packages"][0]["error"], "E_DOWNGRADE")
        self.lock[NAME]["version"] = "0.9.0"
        self.save()
        self.assertEqual(self.plan()["packages"][0]["error"], "E_LOCK")

    def test_other_direct_root_uses_resolved_override_without_manifest_change(self):
        self.manifest["dependencies"].update({OTHER: "1.0.0", "com.riseon.retained": "1.0.0"})
        self.lock[OTHER] = {"version": "1.1.0", "depth": 0, "source": "registry", "url": up.RISEON, "dependencies": {}}
        self.lock["com.riseon.retained"] = {"version": "1.0.0", "depth": 0, "source": "registry", "url": up.RISEON,
                                         "dependencies": {OTHER: "1.1.0"}}
        self.docs[NAME]["versions"]["2.0.0"]["dependencies"] = {OTHER: "1.1.0"}
        self.docs[OTHER] = {"name": OTHER, "versions": {"1.1.0": {"name": OTHER, "version": "1.1.0", "dependencies": {}}}}
        self.save()
        self.commit()
        plan = self.plan()
        self.assertTrue(plan["packages"][0]["ok"], plan)
        self.assertEqual(plan["packages"][0]["graph"][OTHER]["version"], "1.1.0")
        self.assertEqual(self.apply(self.args_review(plan), plan), 0)
        self.assertEqual(up.read_json(self.root / up.MANIFEST)["dependencies"][OTHER], "1.0.0")

    def test_removed_dependency_closure_requires_review_then_commits(self):
        leaf = "com.riseon.leaf"
        self.lock[NAME]["dependencies"] = {OTHER: "1.0.0"}
        self.lock[OTHER] = {"version": "1.0.0", "depth": 1, "source": "registry", "url": up.RISEON,
                            "dependencies": {leaf: "1.0.0", NAME: "1.0.0"}}
        self.lock[leaf] = {"version": "1.0.0", "depth": 2, "source": "registry", "url": up.RISEON, "dependencies": {}}
        self.save()
        self.commit()
        plan = self.plan()
        entry = plan["packages"][0]
        self.assertTrue(entry["ok"], entry)
        self.assertEqual(entry["removedPackages"], [leaf, OTHER])
        for name in (OTHER, leaf):
            self.assertEqual(entry["changedPackages"][name], {"from": "1.0.0", "to": None})
        args = self.args_review(plan)
        self.assert_code("E_MIGRATION_REQUIRED", lambda: self.apply(args, plan))
        self.assertEqual(up.status(self.root), b"")
        review = up.read_json(args.review)
        for name in (OTHER, leaf):
            review["packages"][name] = {"changelog": "Reviewed removal", "apiAndData": "No remaining consumers or serialized data"}
        args.review.write_bytes(dump(review))
        def resolve(*a, **kw):
            self.lock.pop(OTHER, None)
            self.lock.pop(leaf, None)
            self.lock[NAME]["dependencies"] = {}
            self.fake_unity(*a, **kw)
        self.assertEqual(self.apply(args, plan, resolve), 0)
        self.assertEqual(set(up.read_json(self.root / up.LOCK)["dependencies"]), {NAME})
        self.assertEqual(up.status(self.root), b"")

    def test_resolver_cannot_keep_approved_orphan(self):
        self.lock[NAME]["dependencies"] = {OTHER: "1.0.0"}
        self.lock[OTHER] = {"version": "1.0.0", "depth": 1, "source": "registry", "url": up.RISEON, "dependencies": {}}
        self.save()
        self.commit()
        plan = self.plan()
        args = self.args_review(plan)
        review = up.read_json(args.review)
        review["packages"][OTHER] = {"changelog": "Reviewed removal", "apiAndData": "No remaining consumers"}
        args.review.write_bytes(dump(review))
        self.assert_code("E_UNITY_RESOLVE", lambda: self.apply(args, plan))
        self.assertEqual(up.git(self.root, "rev-parse", "HEAD").stdout.decode().strip(), plan["head"])

    def test_removed_edge_keeps_dependency_reachable_from_other_root(self):
        retained = "com.riseon.retained"
        self.manifest["dependencies"][retained] = "1.0.0"
        self.lock[NAME]["dependencies"] = {OTHER: "1.0.0"}
        self.lock[OTHER] = {"version": "1.0.0", "depth": 1, "source": "registry", "url": up.RISEON, "dependencies": {}}
        self.lock[retained] = {"version": "1.0.0", "depth": 0, "source": "registry", "url": up.RISEON,
                               "dependencies": {OTHER: "1.0.0"}}
        self.save()
        self.commit()
        plan = self.plan()
        entry = plan["packages"][0]
        self.assertTrue(entry["ok"], entry)
        self.assertEqual(entry["removedPackages"], [])
        self.assertNotIn(OTHER, entry["changedPackages"])
        args = self.args_review(plan)
        baseline = copy.deepcopy(self.lock)
        def missing(*a, **kw):
            removed = self.lock.pop(OTHER)
            try:
                self.fake_unity(*a, **kw)
            finally:
                self.lock[OTHER] = removed
        self.assert_code("E_UNITY_RESOLVE", lambda: self.apply(args, plan, missing))
        self.assertEqual(up.git(self.root, "rev-parse", "HEAD").stdout.decode().strip(), plan["head"])
        self.lock = baseline
        self.save()
        args.report_dir = self.base / "retained-reports"
        write(self.root, up.MANIFEST, dump(self.manifest))
        def resolve(*a, **kw):
            self.lock[NAME]["dependencies"] = {}
            self.fake_unity(*a, **kw)
        self.assertEqual(self.apply(args, plan, resolve), 0)
        self.assertEqual(up.read_json(self.root / up.LOCK)["dependencies"][OTHER], self.lock[OTHER])

    def test_shared_git_dependency_preserves_resolved_hash_and_source(self):
        retained = "com.example.local"
        self.manifest["dependencies"][retained] = "file:../local"
        self.lock[NAME]["dependencies"] = {OTHER: "1.0.0"}
        self.lock[OTHER] = {"version": "https://example.invalid/pack.git", "depth": 1, "source": "git",
                            "hash": "1" * 40, "dependencies": {}}
        self.lock[retained] = {"version": "file:../local", "depth": 0, "source": "local",
                               "dependencies": {OTHER: "1.0.0"}}
        self.save()
        self.commit()
        plan = self.plan()
        self.assertTrue(plan["packages"][0]["ok"], plan)
        self.assertEqual(plan["packages"][0]["removedPackages"], [])
        before = copy.deepcopy(self.lock)
        args = self.args_review(plan)
        def changed_hash(*a, **kw):
            self.lock[OTHER]["hash"] = "2" * 40
            self.fake_unity(*a, **kw)
        self.assert_code("E_UNITY_RESOLVE", lambda: self.apply(args, plan, changed_hash))
        self.lock = before
        self.save()
        args.report_dir = self.base / "shared-git-reports"
        write(self.root, up.MANIFEST, dump(self.manifest))
        self.assertEqual(self.apply(args, plan), 0)
        self.assertEqual(up.read_json(self.root / up.LOCK)["dependencies"][OTHER], before[OTHER])
        self.assertEqual(up.read_json(self.root / up.MANIFEST)["dependencies"][retained], "file:../local")

    def test_retained_dependency_depth_can_change_but_unrelated_entries_cannot(self):
        retained = "com.riseon.retained"
        self.manifest["dependencies"][retained] = "1.0.0"
        self.lock[NAME]["dependencies"] = {OTHER: "1.0.0"}
        self.lock[OTHER] = {"version": "1.0.0", "depth": 1, "source": "registry", "url": up.RISEON, "dependencies": {}}
        self.lock[retained] = {"version": "1.0.0", "depth": 0, "source": "registry", "url": up.RISEON,
                               "dependencies": {"com.riseon.bridge": "1.0.0"}}
        self.lock["com.riseon.bridge"] = {"version": "1.0.0", "depth": 1, "source": "registry", "url": up.RISEON,
                                         "dependencies": {OTHER: "1.0.0"}}
        self.save()
        self.commit()
        plan = self.plan()
        self.assertTrue(plan["packages"][0]["ok"], plan)
        def bad(*a, **kw):
            self.lock[NAME]["dependencies"] = {}
            self.lock[OTHER]["depth"] = 2
            self.lock[retained]["depth"] = 9
            self.fake_unity(*a, **kw)
        args = self.args_review(plan)
        self.assert_code("E_UNEXPECTED_DIFF", lambda: self.apply(args, plan, bad))
        self.lock[NAME]["version"] = "1.0.0"
        self.lock[NAME]["dependencies"] = {OTHER: "1.0.0"}
        self.lock[OTHER]["depth"] = 1
        self.lock[retained]["depth"] = 0
        self.save()
        args.report_dir = self.base / "depth-reports"
        def good(*a, **kw):
            self.lock[NAME]["dependencies"] = {}
            self.lock[OTHER]["depth"] = 2
            self.fake_unity(*a, **kw)
        self.assertEqual(self.apply(args, plan, good), 0)

    def test_dirty_and_open_editor_are_apply_blockers(self):
        write(self.root, "unrelated.txt", "user work")
        write(self.root, "Temp/UnityLockfile", "open")
        plan = self.plan()
        self.assertEqual(plan["blockers"], ["E_DIRTY", "E_PROJECT_OPEN"])
        self.assert_code("E_DIRTY", lambda: up.apply_upgrade(argparse.Namespace(project=self.root), plan))

    def test_nonregistry_sources_remain_unchanged(self):
        for source in ("git", "local", "embedded"):
            with self.subTest(source=source):
                self.manifest["dependencies"][NAME] = {"git": "https://example.invalid/pack.git", "local": "file:../pack", "embedded": "1.0.0"}[source]
                self.lock[NAME]["source"] = source
                self.save()
                if source == "embedded":
                    write(self.root, "Packages/" + NAME + "/package.json", "{}")
                self.assertEqual(self.plan()["packages"][0]["error"], "E_SOURCE_KIND")
                self.assertEqual(up.read_json(self.root / up.MANIFEST), self.manifest)

    def test_downgrade_prerelease_minimum_and_missing_version(self):
        self.assertEqual(self.plan(version="0.9.0")["packages"][0]["error"], "E_DOWNGRADE")
        self.assertEqual(self.plan(version="9.0.0")["packages"][0]["error"], "E_DEP_MISSING")
        self.docs[NAME]["dist-tags"]["latest"] = "3.0.0-preview.1"
        self.assertEqual(self.plan()["packages"][0]["error"], "E_NO_COMPATIBLE_VERSION")
        self.docs[NAME]["dist-tags"]["latest"] = "2.0.0"
        self.docs[NAME]["versions"]["2.0.0"]["unity"] = "6000.4"
        self.assertEqual(self.plan()["packages"][0]["error"], "E_NO_COMPATIBLE_VERSION")
        self.assertLess(up.unity_tuple("6000.3.19b9"), up.unity_tuple("6000.3.19f1"))

    def test_dependency_graph_available_missing_conflict_and_builtin(self):
        self.docs[NAME]["versions"]["2.0.0"]["dependencies"] = {OTHER: "1.0.0"}
        self.assertEqual(self.plan()["packages"][0]["error"], "E_DEP_MISSING")
        self.docs[OTHER] = {"name": OTHER, "versions": {"1.0.0": {"name": OTHER, "version": "1.0.0"}}}
        self.assertEqual(self.plan()["packages"][0]["graph"][OTHER]["version"], "1.0.0")
        self.manifest["dependencies"][OTHER] = "0.9.0"
        self.lock[OTHER] = {"source": "registry", "version": "0.9.0", "url": up.RISEON}
        self.save()
        self.assertEqual(self.plan()["packages"][0]["error"], "E_DEP_CONFLICT")
        self.docs[NAME]["versions"]["2.0.0"]["dependencies"] = {"com.unity.ugui": "1.0.0"}
        plan = self.plan()["packages"][0]
        self.assertEqual(plan["graph"]["com.unity.ugui"]["version"], "2.0.0")
        self.assertEqual(plan["graph"]["com.unity.modules.ui"]["source"], "builtin")

    def test_firebase_family_cannot_upgrade_multiple_roots(self):
        a, b = "com.google.firebase.app", "com.google.firebase.analytics"
        self.docs[NAME]["versions"]["2.0.0"]["dependencies"] = {a: "14.0.0"}
        self.manifest["dependencies"].update({a: "13.0.0", b: "13.0.0"})
        self.lock.update({n: {"source": "registry", "version": "13.0.0"} for n in (a, b)})
        self.save()
        self.assertEqual(self.plan()["packages"][0]["error"], "E_GROUP_POLICY")

    def args_review(self, plan):
        unity = self.base / "Unity.exe"
        unity.write_bytes(b"fixture")
        review = self.base / "review.json"
        review.write_bytes(dump({"schemaVersion": 1, "planSha256": plan["planSha256"],
            "execution": {"targets": ["StandaloneWindows64"], "smokeMethod": "Fixture.Check.Run"},
            "packages": {NAME: {"changelog": "1.0.0 through 2.0.0 reviewed", "apiAndData": "Fixture has no API/data changes"}}}))
        return argparse.Namespace(project=self.root, review=review, unity=unity, report_dir=self.base / "reports",
            target=["StandaloneWindows64"], smoke_method="Fixture.Check.Run", timeout=20)

    def fake_unity(self, args, root, reports, phase, target="Editor"):
        self.lock[NAME]["version"] = "2.0.0"
        self.lock[NAME]["dependencies"] = copy.deepcopy(self.docs[NAME]["versions"]["2.0.0"].get("dependencies", {}))
        write(root, up.LOCK, dump({"dependencies": self.lock}))

    def apply(self, args, plan, unity=None):
        original_run = subprocess.run
        def run(cmd, **kwargs):
            if cmd == [str(args.unity), "-version"]:
                return subprocess.CompletedProcess(cmd, 0, (config.UNITY_VERSION + "\n").encode(), b"")
            return original_run(cmd, **kwargs)
        with patch.object(up.subprocess, "run", side_effect=run), patch.object(up, "invoke_unity", side_effect=unity or self.fake_unity):
            return up.apply_upgrade(args, plan)

    def test_transaction_only_commits_approved_root_and_unity_lock(self):
        plan = self.plan()
        args = self.args_review(plan)
        head = plan["head"]
        settings = (self.root / "ProjectSettings/ProjectSettings.asset").read_bytes()
        self.assertEqual(self.apply(args, plan), 0)
        self.assertEqual(up.git(self.root, "rev-parse", "HEAD^").stdout.decode().strip(), head)
        paths = up.git(self.root, "diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD").stdout.decode().splitlines()
        self.assertEqual(set(paths), {up.MANIFEST, up.LOCK})
        self.assertEqual((self.root / "ProjectSettings/ProjectSettings.asset").read_bytes(), settings)
        self.assertFalse((self.root / "Assets/RiseOnUpgrade").exists())
        self.assertEqual(up.status(self.root), b"")
        self.assertEqual(up.read_json(args.report_dir / "journal.json")["state"], "COMMITTED")

    def test_missing_migration_review_blocks_before_writes(self):
        plan = self.plan()
        args = self.args_review(plan)
        review = up.read_json(args.review)
        review["packages"] = {}
        args.review.write_bytes(dump(review))
        self.assert_code("E_MIGRATION_REQUIRED", lambda: self.apply(args, plan))
        self.assertEqual(up.status(self.root), b"")

    def test_compile_failure_preserves_changes_and_does_not_commit(self):
        plan = self.plan()
        args = self.args_review(plan)
        def failed(*args, **kwargs):
            up.fail("E_COMPILE", "fixture compile failure", 7)
        self.assert_code("E_COMPILE", lambda: self.apply(args, plan, failed))
        self.assertEqual(up.git(self.root, "rev-parse", "HEAD").stdout.decode().strip(), plan["head"])
        self.assertEqual(up.read_json(args.report_dir / "journal.json")["state"], "CHECK_FAILED")
        self.assertFalse((self.root / "Assets/RiseOnUpgrade").exists())

    def test_commit_failure_leaves_staged_files_and_journal(self):
        plan = self.plan()
        args = self.args_review(plan)
        original = up.git
        def git(root, *cmd, **kwargs):
            if cmd[0] == "commit":
                return subprocess.CompletedProcess(cmd, 1, b"", b"hook rejected")
            return original(root, *cmd, **kwargs)
        with patch.object(up, "git", side_effect=git):
            self.assert_code("E_COMMIT", lambda: self.apply(args, plan))
        self.assertEqual(up.read_json(args.report_dir / "journal.json")["state"], "COMMIT_FAILED")
        self.assertTrue(up.git(self.root, "diff", "--cached", "--name-only").stdout)

    def test_unexpected_generated_file_blocks_commit(self):
        plan = self.plan()
        args = self.args_review(plan)
        def extra(*a, **kw):
            self.fake_unity(*a, **kw)
            write(self.root, "Assets/unreviewed.asset", "generated")
        self.assert_code("E_UNEXPECTED_DIFF", lambda: self.apply(args, plan, extra))
        self.assertEqual(up.git(self.root, "rev-parse", "HEAD").stdout.decode().strip(), plan["head"])

    def asset(self, text):
        write(self.root, "Assets/base.prefab", text.replace("\n", "\r\n").encode())
        write(self.root, "Assets/base.prefab.meta", "guid: " + ASSET + "\n")

    def test_yaml_type_guid_nested_list_overrides_values_and_idempotence(self):
        self.asset("""%YAML 1.1
--- !u!114 &10
MonoBehaviour:
  m_Script: {fileID: 11500000, guid: """ + GUID + """, type: 3}
  config:
    items:
    - old: 42
    - old: 7
--- !u!114 &11
MonoBehaviour:
  m_Script: {fileID: 11500000, guid: 22222222222222222222222222222222, type: 3}
  config:
    items:
    - old: 99
--- !u!1001 &20
PrefabInstance:
  m_Modification:
    m_Modifications:
    - target: {fileID: 10, guid: """ + ASSET + """, type: 3}
      propertyPath: config.items.Array.data[1].old
      value: 123
      objectReference: {fileID: 0}
""")
        rules = [{"type": "Fixture.Config", "scriptGuid": GUID, "old": "config.items.Array.data[].old",
            "new": "config.items.Array.data[].value", "expectedKeys": 2, "expectedOverrides": 1}]
        before = (self.root / "Assets/base.prefab").read_bytes()
        changes, counts = yaml.migrate(self.root, rules)
        self.assertEqual(counts, [{"keys": 2, "overrides": 1}])
        after = changes["Assets/base.prefab"]
        self.assertIn(b"- old: 99", after)
        self.assertIn(b"- value: 42", after)
        self.assertIn(b"- value: 7", after)
        self.assertIn(b"propertyPath: config.items.Array.data[1].value", after)
        self.assertIn(b"value: 123", after)
        self.assertEqual(after.replace(b"- value:", b"- old:").replace(b"data[1].value", b"data[1].old"), before)
        write(self.root, "Assets/base.prefab", after)
        self.assertEqual(yaml.migrate(self.root, rules), ({}, [{"keys": 0, "overrides": 0}]))
        rules[0]["expectedKeys"] = 3
        self.assert_code("E_MIGRATION_PRECONDITION", lambda: yaml.migrate(self.root, rules))

    def test_yaml_siblings_after_sequences_preserve_paths_values_and_overrides(self):
        self.asset("""%YAML 1.1
--- !u!114 &10
MonoBehaviour:
  m_Script: {fileID: 11500000, guid: """ + GUID + """, type: 3}
  config:
    items:
    - amount: 7
    old: 42
    mapping:
      old: 43
    nextItems:
    - old: 44
      children:
      - amount: 8
      oldAfter: 45
    - old: 46
      children:
      - amount: 9
      oldAfter: 47
    oldAfterAll: 48
--- !u!1001 &20
PrefabInstance:
  m_Modification:
    m_Modifications:
    - target: {fileID: 10, guid: """ + ASSET + """, type: 3}
      propertyPath: config.old
      value: 142
      objectReference: {fileID: 0}
    - target: {fileID: 10, guid: """ + ASSET + """, type: 3}
      propertyPath: config.mapping.old
      value: 143
      objectReference: {fileID: 0}
    - target: {fileID: 10, guid: """ + ASSET + """, type: 3}
      propertyPath: config.nextItems.Array.data[1].oldAfter
      value: 147
      objectReference: {fileID: 0}
""")
        pairs = [("config.old", "config.value", 1, 1), ("config.mapping.old", "config.mapping.value", 1, 1),
                 ("config.nextItems.Array.data[].old", "config.nextItems.Array.data[].value", 2, 0),
                 ("config.nextItems.Array.data[].oldAfter", "config.nextItems.Array.data[].valueAfter", 2, 1),
                 ("config.oldAfterAll", "config.valueAfterAll", 1, 0)]
        rules = [{"type": "Fixture.Config", "scriptGuid": GUID, "old": old, "new": new,
                  "expectedKeys": keys, "expectedOverrides": overrides} for old, new, keys, overrides in pairs]
        before = (self.root / "Assets/base.prefab").read_bytes()
        changes, counts = yaml.migrate(self.root, rules)
        self.assertEqual(counts, [{"keys": keys, "overrides": overrides} for _, _, keys, overrides in pairs])
        after = changes["Assets/base.prefab"]
        expected = before.replace(b"old: 42", b"value: 42").replace(b"old: 43", b"value: 43")
        expected = expected.replace(b"- old:", b"- value:").replace(b"oldAfter:", b"valueAfter:")
        expected = expected.replace(b"oldAfterAll:", b"valueAfterAll:").replace(b"config.old", b"config.value")
        expected = expected.replace(b"mapping.old", b"mapping.value").replace(b"data[1].oldAfter", b"data[1].valueAfter")
        self.assertEqual(after, expected)
        write(self.root, "Assets/base.prefab", after)
        self.assertEqual(yaml.migrate(self.root, rules), ({}, [{"keys": 0, "overrides": 0} for _ in rules]))

    def test_yaml_binary_and_serialize_reference_are_rejected(self):
        rules = [{"type": "Fixture.Config", "scriptGuid": GUID, "old": "old", "new": "value", "expectedKeys": 0, "expectedOverrides": 0}]
        for content in (b"\0binary", b"%YAML 1.1\n--- !u!114 &1\nMonoBehaviour:\n  references: {}\n"):
            write(self.root, "Assets/data.asset", content)
            self.assert_code("E_MIGRATION_PRECONDITION", lambda: yaml.migrate(self.root, rules))

    def test_all_riseon_apply_and_unsafe_paths_are_rejected(self):
        self.assert_code("E_GROUP_POLICY", lambda: up.command(argparse.Namespace(project=self.root, all_riseon=True, apply=True)))
        for path in ("../outside", "Assets//a", "Assets/./a", "Assets/.private/a", "C:/secrets", "Assets/a/../../x"):
            self.assert_code("E_PATH", lambda: up.project_path(self.root, path))

    def test_ignored_replacement_and_harness_metadata_collision_block_before_writes(self):
        write(self.root, ".gitignore", "Temp/\nLibrary/\nAssets/ignored.cs\n")
        self.commit()
        plan = self.plan()
        args = self.args_review(plan)
        review = up.read_json(args.review)
        content = self.base / "reviewed.cs"
        content.write_bytes(b"// reviewed\n")
        review["files"] = [{"path": "Assets/ignored.cs", "beforeSha256": None,
            "afterSha256": sha(content.read_bytes()), "contentFile": content.name}]
        args.review.write_bytes(dump(review))
        self.assert_code("E_REVIEW", lambda: self.apply(args, plan))
        self.assertFalse((self.root / "Assets/ignored.cs").exists())
        write(self.root, "Assets/RiseOnUpgrade.meta", "existing metadata")
        self.commit()
        plan = self.plan()
        args = self.args_review(plan)
        self.assert_code("E_HARNESS", lambda: self.apply(args, plan))
        self.assertEqual(up.status(self.root), b"")

    def test_transitive_review_is_required_and_unrelated_local_root_is_preserved(self):
        self.docs[NAME]["versions"]["2.0.0"]["dependencies"] = {OTHER: "1.0.0"}
        self.docs[OTHER] = {"name": OTHER, "versions": {"1.0.0": {"name": OTHER, "version": "1.0.0"}}}
        self.manifest["dependencies"]["com.example.local"] = "file:../pack"
        self.lock["com.example.local"] = {"source": "local", "version": "file:../pack", "dependencies": {}}
        self.save()
        self.commit()
        plan = self.plan()
        self.assertTrue(plan["packages"][0]["ok"])
        args = self.args_review(plan)
        self.assert_code("E_MIGRATION_REQUIRED", lambda: self.apply(args, plan))
        self.assertEqual(up.read_json(self.root / up.MANIFEST), self.manifest)

    def test_unity_lock_disagreement_and_build_version_change_prevent_commit(self):
        for mode in ("lock", "version"):
            with self.subTest(mode=mode):
                plan = self.plan()
                args = self.args_review(plan)
                args.report_dir = self.base / ("reports-" + mode)
                def bad(*a, **kw):
                    if mode == "lock":
                        return
                    self.fake_unity(*a, **kw)
                    write(self.root, "ProjectSettings/ProjectSettings.asset", "bundleVersion: 999\n")
                self.assert_code("E_UNITY_RESOLVE" if mode == "lock" else "E_UNEXPECTED_DIFF",
                    lambda: self.apply(args, plan, bad))
                self.assertEqual(up.git(self.root, "rev-parse", "HEAD").stdout.decode().strip(), plan["head"])
                self.save()
                write(self.root, "ProjectSettings/ProjectSettings.asset", "bundleVersion: 1.0\nAndroidBundleVersionCode: 17\n")
                self.lock[NAME]["version"] = "1.0.0"
                self.save()

    def test_http_auth_failure_is_not_a_missing_package(self):
        import urllib.error
        def failed(url):
            raise urllib.error.HTTPError(url, 403, "Forbidden", {}, None)
        registry = Registry(up.mappings(self.manifest), fetch=failed)
        plan = up.make_plan(self.root, [NAME], version="2.0.0", registry=registry)
        self.assertEqual(plan["packages"][0]["error"], "E_NETWORK")

    def test_yaml_nested_prefab_source_keeps_unrelated_type_untouched(self):
        self.asset("""%YAML 1.1
--- !u!114 &10
MonoBehaviour:
  m_Script: {fileID: 11500000, guid: """ + GUID + """, type: 3}
  old: 42
""")
        write(self.root, "Assets/variant.prefab", """%YAML 1.1
--- !u!114 &20 stripped
MonoBehaviour:
  m_CorrespondingSourceObject: {fileID: 10, guid: """ + ASSET + """, type: 3}
--- !u!1001 &30
PrefabInstance:
  m_Modification:
    m_Modifications:
    - target: {fileID: 20, guid: bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb, type: 3}
      propertyPath: old
      value: 99
      objectReference: {fileID: 0}
""")
        write(self.root, "Assets/variant.prefab.meta", "guid: bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb\n")
        rules = [{"type": "Fixture.Config", "scriptGuid": GUID, "old": "old", "new": "value",
            "expectedKeys": 1, "expectedOverrides": 1}]
        changes, counts = yaml.migrate(self.root, rules)
        self.assertEqual(counts, [{"keys": 1, "overrides": 1}])
        self.assertIn(b"propertyPath: value", changes["Assets/variant.prefab"])
        for path, raw in changes.items():
            write(self.root, path, raw)
        self.assertEqual(yaml.migrate(self.root, rules), ({}, [{"keys": 0, "overrides": 0}]))


    def test_only_exact_recovered_license_advisories_are_accepted(self):
        advisory = "[Licensing::Module] Error: Access token is unavailable; failed to update"
        recovery = "[Licensing::Client] Successfully updated license, isAsync: True, time: 0.01"
        self.assertTrue(up.unity_log_errors(advisory))
        self.assertEqual(up.unity_log_errors(advisory + "\n" + recovery), [])
        self.assertTrue(up.unity_log_errors(recovery + "\n" + advisory))
        for error in ("Importer error: broken asset", "Assets/a.cs(1,2): error CS0123: broken",
                      "[Licensing::Module] Licensing failed: unavailable", "Exception: smoke failed"):
            self.assertTrue(up.unity_log_errors(advisory + "\n" + recovery + "\n" + error))


if __name__ == "__main__":
    unittest.main()
