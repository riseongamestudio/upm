"""Apple producer/Index/routing contract; all HTTP and Unity calls are offline."""
import json
from pathlib import Path
import re
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_firebase_handoff import HandoffHttp
from test_index_doctor import archive, asset
import index

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from riseon import config, sandbox
from riseon.validate import Registry, Report
from tools.riseon import doctor

REPO = "riseongamestudio/AppleMirror"
REGISTRY = "https://upm.riseongamestudio.com"
CORE = "com.apple.unityplugin.core"
GAMEKIT = "com.apple.unityplugin.gamekit"
VERSIONS = {CORE: "3.3.0", GAMEKIT: "4.1.0"}
MANIFESTS = {
    name: {"name": name, "version": version,
           "dependencies": {CORE: "3.3.0"} if name == GAMEKIT else {}}
    for name, version in VERSIONS.items()
}


def apple_assets():
    values = []
    for identity, (name, manifest) in enumerate(MANIFESTS.items(), 12001):
        data = archive(entries={"package/package.json": index.encoded(manifest),
                                "package/LICENSE.txt": b"offline vendor notice fixture"})
        item, data = asset(manifest["version"], identity, data, name)
        item["browser_download_url"] = (
            f"https://github.com/{REPO}/releases/download/{manifest['version']}/{item['name']}")
        values.append((item, data))
    return values


def routes(manifest):
    return {scope: item["url"] for item in manifest["scopedRegistries"] for scope in item["scopes"]}


class AppleRegistryTests(unittest.TestCase):
    def test_exact_owner_and_no_other_apple_packages(self):
        _, owners, _ = index.load_sources()
        self.assertEqual({n for n, owner in owners.items() if owner["repository"] == REPO}, set(VERSIONS))
        for name in VERSIONS:
            self.assertEqual(owners[name]["kind"], "mirror")
            self.assertEqual(owners[name]["packages"][name], ".")

    def test_dependency_closure_routes_both_versions_to_riseon(self):
        calls = []
        def fetch(url):
            calls.append(url)
            name = url.rsplit("/", 1)[-1]
            return {"name": name, "versions": {VERSIONS[name]: MANIFESTS[name]}}
        report = Report("fixture")
        Registry(fetch=fetch).check({GAMEKIT: "4.1.0"}, report, "package.json")
        self.assertEqual(report.diagnostics, [])
        self.assertEqual(calls, [REGISTRY + "/" + GAMEKIT, REGISTRY + "/" + CORE])

    def test_missing_core_does_not_fall_back_to_another_registry(self):
        calls = []
        def fetch(url):
            calls.append(url)
            name = url.rsplit("/", 1)[-1].split("?", 1)[0]
            return {"name": name, "versions": {"4.1.0": MANIFESTS[GAMEKIT]} if name == GAMEKIT else {}}
        report = Report("fixture")
        Registry(fetch=fetch, sleep=lambda _: None).check({GAMEKIT: "4.1.0"}, report, "package.json")
        self.assertEqual([d.code for d in report.diagnostics], ["E_DEP_MISSING"])
        self.assertEqual([url.split("?", 1)[0] for url in calls],
                         [REGISTRY + "/" + GAMEKIT] + [REGISTRY + "/" + CORE] * 4)

    def test_scope_is_narrow_and_respects_custom_longest_match(self):
        self.assertNotIn("com.apple", config.REGISTRIES)
        with self.assertRaisesRegex(ValueError, "No registry mapping"):
            config.registry_for("com.apple.other")
        mapping = {"com.apple": "https://vendor.test", **config.REGISTRIES}
        self.assertEqual(config.registry_for(GAMEKIT, mapping), REGISTRY)
        self.assertEqual(config.registry_for("com.apple.other", mapping), "https://vendor.test")

    def test_readme_scope_and_version_contract(self):
        text = (ROOT / "README.md").read_text(encoding="utf-8")
        match = re.search(r'```json\s*("scopedRegistries".*?)\s*```', text, re.S)
        mapping = routes(json.loads("{" + match.group(1) + "}"))
        for name in VERSIONS:
            self.assertEqual(config.registry_for(name, mapping), REGISTRY)
        doc = (ROOT / "docs/apple-mirror.md").read_text(encoding="utf-8")
        for item, _ in apple_assets():
            self.assertIn(item["name"], doc)
        self.assertIn("ffe61740e2fad5015948b14d41dbc0486664aed0", doc)

    def test_generated_sandbox_scope_is_optional_not_an_install(self):
        for dependencies in ([], [GAMEKIT + "=4.1.0"]):
            with self.subTest(dependencies=dependencies), tempfile.TemporaryDirectory() as temp:
                home = Path(temp)
                source = home / "source"
                source.mkdir()
                (source / "package.json").write_text('{"name":"com.riseon.fixture","version":"1.0.0"}')
                unity = home / "Unity.exe"
                unity.write_bytes(b"offline fixture")
                output = home / "project"
                def create_project(exe, arguments, log, timeout):
                    (output / "ProjectSettings").mkdir()
                    (output / "ProjectSettings/ProjectVersion.txt").write_text("m_EditorVersion: " + config.UNITY_VERSION)
                    (output / "Packages").mkdir()
                    (output / "Packages/manifest.json").write_text('{"dependencies":{}}')
                    return 0
                args = SimpleNamespace(output=output, unity=unity, profile="no-odin", odin_source=None,
                                       dependency=dependencies, source=[source], local_root=None, recipe=None, timeout=20)
                with patch.object(sandbox, "run_unity", create_project):
                    self.assertEqual(sandbox.create(args), 0)
                manifest = json.loads((output / "Packages/manifest.json").read_bytes())
                self.assertEqual(config.registry_for(GAMEKIT, routes(manifest)), REGISTRY)
                self.assertNotIn(CORE, manifest["dependencies"])
                if dependencies:
                    self.assertEqual(manifest["dependencies"][GAMEKIT], "4.1.0")
                else:
                    self.assertNotIn(GAMEKIT, manifest["dependencies"])


class AppleIndexHandoffTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="apple-index-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.site = self.root / "site"
        self.site.mkdir()
        self.stage = self.root / "stage"

    def test_both_package_versions_stage_with_exact_dependencies_and_digests(self):
        values = apple_assets()
        http = HandoffHttp(values)
        report = index.build(self.site, self.stage, http=http, bootstrap=True)
        self.assertEqual(report["state"], "COMPLETE")
        self.assertEqual(report["issues"], [])
        self.assertEqual(set(report["added"]), {n + "@" + v for n, v in VERSIONS.items()})
        for item, data in values:
            manifest = index.read_manifest(data)
            doc = json.loads((self.stage / manifest["name"]).read_bytes())
            served = doc["versions"][manifest["version"]]
            self.assertEqual({k: v for k, v in served.items() if k != "dist"}, manifest)
            self.assertEqual(served["dist"]["tarball"], item["browser_download_url"])
            self.assertEqual(served["dist"]["integrity"], index.hashes(data)["integrity"])
            self.assertEqual(doc["dist-tags"]["latest"], manifest["version"])
            # Doctor selects the independent plain-version mirror tags, never a shared vendor tag.
            name, version = manifest["name"], manifest["version"]
            prefix = f"https://api.github.com/repos/{REPO}/"
            sha = "a" * 40
            http.data[prefix + "git/ref/tags/" + version] = {"object": {"sha": sha, "type": "commit"}}
            http.data[prefix + f"actions/workflows/mirror.yml/runs?head_sha={sha}&per_page=100"] = {"workflow_runs": []}
            http.data[prefix + "releases/tags/" + version] = {"draft": False, "assets": [item]}
            http.data[REGISTRY + "/" + name] = doc
            http.data[REGISTRY + "/-/revision.json"] = {"revision": report["revision"]}
            result = doctor.diagnose(name, version, http=http, snapshot=self.stage, expected_sha=sha)
            self.assertEqual(result["state"], "SERVED_VERIFIED")
            self.assertEqual(result["tag"], version)
        self.assertEqual(list(self.site.iterdir()), [])

    def test_unknown_package_or_duplicate_asset_stops_before_staging(self):
        values = apple_assets()
        unknown, raw = asset(name="com.apple.unityplugin.unknown")
        unknown["browser_download_url"] = unknown["browser_download_url"].replace("riseongamestudio/Fixture", REPO)
        for extra, expected in (([(unknown, raw)], "E_OWNERSHIP"), ([values[0]], "E_COLLISION")):
            with self.subTest(expected=expected):
                http = HandoffHttp(values + extra)
                with self.assertRaises(index.IndexFailure) as caught:
                    index.build(self.site, self.stage, http=http, bootstrap=True)
                self.assertEqual(caught.exception.code, expected)
                self.assertFalse(self.stage.exists())
                self.assertFalse(set(http.data).intersection(http.calls))


if __name__ == "__main__":
    unittest.main()
