"""MAX dependencies must use the vendor registry in validation and Unity."""
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from riseon import config, sandbox
from riseon.validate import Registry, Report


class AppLovinRegistryTests(unittest.TestCase):
    def test_vendor_and_edm_closure_use_their_own_registries(self):
        calls = []
        def fetch(url):
            calls.append(url)
            name = url.rsplit("/", 1)[-1]
            version = "8.6.5" if name == "com.applovin.mediation.ads" else "1.2.182"
            deps = {"com.google.external-dependency-manager": "1.2.182"} if name == "com.applovin.mediation.ads" else {}
            return {"name": name, "versions": {version: {"name": name, "version": version, "dependencies": deps}}}
        report = Report("fixture")
        Registry(fetch=fetch, sleep=lambda _: None).check({"com.applovin.mediation.ads": "8.6.5"}, report, "Max/package.json")
        self.assertEqual(report.diagnostics, [])
        self.assertEqual(calls, ["https://unity.packages.applovin.com/com.applovin.mediation.ads",
                                 "https://package.openupm.com/com.google.external-dependency-manager"])

    def test_missing_vendor_version_stays_missing_without_fallback(self):
        calls = []
        def fetch(url):
            calls.append(url)
            return {"name": "com.applovin.mediation.ads", "versions": {}}
        report = Report("fixture")
        Registry(fetch=fetch, sleep=lambda _: None).check({"com.applovin.mediation.ads": "8.6.5"}, report, "package.json")
        self.assertEqual([d.code for d in report.diagnostics], ["E_DEP_MISSING"])
        self.assertEqual(calls, ["https://unity.packages.applovin.com/com.applovin.mediation.ads"])

    def test_custom_mapping_does_not_inherit_default_vendor_scope(self):
        with self.assertRaisesRegex(ValueError, "No registry mapping"):
            config.registry_for("com.applovin.mediation.ads", {"com.google": "https://package.openupm.com"})

    def test_created_unity_manifest_resolves_max_to_vendor(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            source = home / "source"
            source.mkdir()
            (source / "package.json").write_bytes(b'{"name":"com.riseon.fixture","version":"1.0.0"}')
            unity = home / "Unity.exe"
            unity.write_bytes(b"fixture")
            output = home / "project"
            def create_project(exe, arguments, log, timeout):
                (output / "ProjectSettings").mkdir()
                (output / "ProjectSettings/ProjectVersion.txt").write_bytes(("m_EditorVersion: " + config.UNITY_VERSION).encode())
                (output / "Packages").mkdir()
                (output / "Packages/manifest.json").write_bytes(b'{"dependencies":{}}')
                return 0
            args = SimpleNamespace(output=output, unity=unity, profile="no-odin", odin_source=None,
                                   dependency=["com.applovin.mediation.ads=8.6.5"], source=[source],
                                   local_root=None, recipe=None, timeout=20)
            with patch.object(sandbox, "run_unity", create_project):
                self.assertEqual(sandbox.create(args), 0)
            manifest = json.loads((output / "Packages/manifest.json").read_bytes())
            mapping = {scope: item["url"] for item in manifest["scopedRegistries"] for scope in item["scopes"]}
            self.assertEqual(config.registry_for("com.applovin.mediation.ads", mapping), "https://unity.packages.applovin.com")
            self.assertEqual(manifest["dependencies"]["com.applovin.mediation.ads"], "8.6.5")
