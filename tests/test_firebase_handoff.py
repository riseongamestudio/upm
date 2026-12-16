"""Firebase producer inventory and Index handoff; all HTTP is replayed offline."""
import json
import os
from pathlib import Path
import tempfile
import unittest

from test_index_doctor import FakeHttp, asset
import index

ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = "riseongamestudio/FirebaseMirror"
# MODULES snapshot: FirebaseMirror 57a6a33cbc9d6fd9faa616c847518976d49b8c7e, mirror.py.
MODULES = (
    "app", "analytics", "app-check", "auth", "crashlytics", "database", "firebaseai",
    "firestore", "functions", "installations", "messaging", "remote-config", "storage",
    "dynamic-links", "instance-id",
)
HISTORICAL = (("dynamic-links", "12.10.1"), ("instance-id", "7.2.0"))


def firebase_asset(module, version, identity, data=None):
    name = "com.google.firebase." + module
    item, data = asset(version, identity, data, name)
    item["browser_download_url"] = f"https://github.com/{REPOSITORY}/releases/download/{version}/{item['name']}"
    return item, data


class HandoffHttp(FakeHttp):
    def __init__(self, assets=(), release_flags=None):
        super().__init__(assets, release_flags)
        # Independent witnesses for the real allowlist, in resolution order.
        # Do not derive trusted IDs from the policy under test.
        self.identities = {}
        for identity, current, previous in (
            (1483259041, "Bootstrap", "Bootstrapper"),
            (1484716909, "Friend", "Friends"),
            (1483357869, "Notification", "Notifications"),
            (1380862239, "Proposition", "Propositions"),
            (1380879125, "Serialization", "Serializables"),
            (1444190346, "Transition", "Transitions"),
            (1380851246, "Core", "Utils"),
        ):
            witness = dict(id=identity, private=False, full_name=f"riseongamestudio/{current}")
            for endpoint in (f"repositories/{identity}", f"repos/riseongamestudio/{current}",
                             f"repos/riseongamestudio/{previous}"):
                self.identities["https://api.github.com/" + endpoint] = dict(witness)

    def get(self, url, **kwargs):
        if url in self.identities:
            self.calls.append(url)
            return index.encoded(self.identities[url])
        if url.startswith("https://api.github.com/repos/") and "/releases?" in url:
            self.calls.append(url)
            assets = [a for a in self.assets if url.startswith(
                "https://api.github.com/repos/" + a["browser_download_url"].split("github.com/", 1)[1].split("/releases/")[0] + "/releases?")]
            return index.encoded([dict(self.flags, assets=assets)]) if assets and url.endswith("&page=1") else b"[]"
        return super().get(url, **kwargs)


class FirebaseHandoffTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="firebase-handoff-", dir=os.environ.get("RISEON_TEST_ROOT"))
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.site = self.root / "site"
        self.site.mkdir()
        self.sources = ROOT / "sources.json"

    def historical_assets(self):
        return [firebase_asset(module, version, 9001 + n) for n, (module, version) in enumerate(HISTORICAL)]

    def build(self, http):
        return index.build(self.site, self.root / "stage", sources=self.sources, http=http, bootstrap=True)

    def test_inventory_has_one_expected_owner(self):
        _, owners, _ = index.load_sources(self.sources)
        expected = {"com.google.firebase." + module for module in MODULES}
        self.assertEqual({name for name, owner in owners.items() if owner["repository"] == REPOSITORY}, expected)
        for name in expected:
            self.assertEqual(owners[name]["kind"], "mirror")
            self.assertEqual(owners[name]["packages"][name], ".")

    def test_historical_modules_stage_together_with_good_package(self):
        # Add a normal RiseOn package beside the vendor inventory using the real allowlist.
        normal, normal_data = asset(name="com.riseon.consent")
        normal["browser_download_url"] = normal["browser_download_url"].replace("riseongamestudio/Fixture", "riseongamestudio/Consent")
        values = [(normal, normal_data)] + self.historical_assets()
        http = HandoffHttp(values)
        report = self.build(http)
        self.assertEqual(report["state"], "COMPLETE")
        self.assertEqual(report["exitCode"], 0)
        self.assertFalse(report["issues"])
        self.assertEqual(http.calls[:len(http.identities)], list(http.identities))
        expected = {"com.riseon.consent@1.0.0"} | {"com.google.firebase." + module + "@" + version for module, version in HISTORICAL}
        self.assertEqual(set(report["added"]), expected)
        for item, data in values:
            manifest = index.read_manifest(data)
            doc = json.loads((self.root / "stage" / manifest["name"]).read_bytes())
            self.assertEqual(doc["versions"][manifest["version"]]["dist"]["shasum"], index.hashes(data)["shasum"])
            self.assertIn(item["browser_download_url"], http.calls)
        self.assertEqual(list(self.site.iterdir()), [])

    def assert_hard_stop(self, http, code):
        with self.assertRaises(index.IndexFailure) as caught:
            self.build(http)
        self.assertEqual(caught.exception.code, code)
        self.assertEqual(caught.exception.exit_code, 3)
        self.assertFalse((self.root / "stage").exists())
        self.assertEqual(list(self.site.iterdir()), [])
        self.assertFalse(set(http.data).intersection(http.calls))

    def test_unknown_module_stops_before_any_download_or_staging(self):
        values = self.historical_assets() + [firebase_asset("unknown", "1.0.0", 9999)]
        self.assert_hard_stop(HandoffHttp(values), "E_OWNERSHIP")

    def test_duplicate_asset_stops_before_any_download_or_staging(self):
        values = self.historical_assets()
        duplicate = dict(values[0][0], id=9999)
        self.assert_hard_stop(HandoffHttp(values + [(duplicate, values[0][1])]), "E_COLLISION")

    def test_duplicate_owner_stops_before_any_http_or_staging(self):
        mapping = json.loads(self.sources.read_bytes())
        mapping["sources"].append(dict(repository="other/Mirror", kind="mirror", packages={"com.google.firebase.instance-id": "."}))
        self.sources = self.root / "duplicate-sources.json"
        index.write_json(self.sources, mapping)
        http = HandoffHttp(self.historical_assets())
        self.assert_hard_stop(http, "E_OWNERSHIP")
        self.assertEqual(http.calls, [])

    def test_wrong_repository_stops_before_any_download_or_staging(self):
        values = self.historical_assets()
        item, data = values[0]
        misplaced = dict(item, browser_download_url=item["browser_download_url"].replace(REPOSITORY, "riseongamestudio/AppsFlyerMirror"))
        self.assert_hard_stop(HandoffHttp([(misplaced, data)] + values[1:]), "E_OWNERSHIP")

    def test_unrelated_allowlist_identity_mismatch_stops_before_download_or_staging(self):
        self.assert_identity_rejected("repositories/")

    def test_unrelated_allowlist_alias_reuse_stops_before_download_or_staging(self):
        self.assert_identity_rejected("repos/")

    def assert_identity_rejected(self, prefix):
        for url in HandoffHttp().identities:
            if not url.startswith("https://api.github.com/" + prefix):
                continue
            with self.subTest(endpoint=url):
                http = HandoffHttp(self.historical_assets())
                http.identities[url]["id"] = 999999
                self.assert_hard_stop(http, "E_OWNERSHIP")
                expected = list(http.identities)
                self.assertEqual(http.calls, expected[:expected.index(url) + 1])
