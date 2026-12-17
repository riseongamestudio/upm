"""Offline cutover: freeze mirror history without polling or advertising it."""
import contextlib
import io
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import index
from riseon import repo_meta
from test_index_doctor import FakeHttp, FixtureBase, asset

GPG = "com.google.play.games"
MIRROR = "riseongamestudio/GooglePlayGamesMirror"


class HistoricalSourceTests(FixtureBase, unittest.TestCase):
    def configure(self, historical=False):
        index.write_json(self.sources, {"schemaVersion": 1, "sources": [{
            "repository": MIRROR, "kind": "mirror", "historicalOnly": historical,
            "packages": {GPG: "."}}]})

    def test_seeded_cutover_preserves_exact_history_and_never_polls(self):
        self.configure()
        values = [asset("2.2.0", 1, name=GPG), asset("2.3.0", 2, name=GPG)]
        for value, _ in values:
            value["browser_download_url"] = value["browser_download_url"].replace(
                "riseongamestudio/Fixture", MIRROR)
        _, seed = self.build(FakeHttp(values))
        doc = json.loads((seed / GPG).read_bytes())
        doc["dist-tags"] = {"latest": "2.2.0", "legacy": "2.3.0"}
        index.write_json(seed / GPG, doc)
        before = index.snapshot_files(seed)
        self.configure(True)
        http = FakeHttp()
        # No GitHub, mirror tarball, or fallback request is allowed at all.
        with patch.object(http, "get", side_effect=AssertionError("retired source requested")):
            report, stage = self.build(http, source=seed)
        after = index.snapshot_files(stage)
        self.assertEqual(report["exitCode"], 0)
        self.assertEqual(report["added"], [])
        self.assertTrue(report["deploy"])
        self.assertEqual(before[GPG], after[GPG])
        self.assertEqual(before["-/assets.json"], after["-/assets.json"])
        self.assertNotIn(GPG, json.loads(after["-/all"]))
        self.assertEqual(json.loads(after["-/v1/search"]), {"objects": [], "total": 0})
        # Cutover is idempotent and keeps original exact-version URLs and tags.
        index.record_deployment(stage, report["revision"], "offline-fixture")
        with patch.object(http, "get", side_effect=AssertionError("retired source requested")):
            again, restaged = self.build(http, source=stage)
        self.assertFalse(again["deploy"])
        self.assertEqual(index.snapshot_files(stage), index.snapshot_files(restaged))

    def test_active_sources_continue_indexing_beside_frozen_history(self):
        self.configure()
        value, data = asset(name=GPG)
        value["browser_download_url"] = value["browser_download_url"].replace(
            "riseongamestudio/Fixture", MIRROR)
        _, seed = self.build(FakeHttp([(value, data)]))
        self.configure(True)
        policy = json.loads(self.sources.read_bytes())
        policy["sources"].append({"repository": "riseongamestudio/Fixture", "kind": "riseon",
                                  "packages": {"com.riseon.fixture": "."}})
        index.write_json(self.sources, policy)
        http = FakeHttp([asset(identity=2)])
        original = http.get
        def active_only(url, **kwargs):
            self.assertNotIn("GooglePlayGamesMirror", url)
            return original(url, **kwargs)
        with patch.object(http, "get", side_effect=active_only):
            report, stage = self.build(http, source=seed)
        self.assertEqual(report["added"], ["com.riseon.fixture@1.0.0"])
        self.assertEqual(set(json.loads((stage / "-/all").read_bytes())) - {"_updated"},
                         {"com.riseon.fixture"})
        self.assertEqual((seed / GPG).read_bytes(), (stage / GPG).read_bytes())

    def test_unseeded_history_does_not_fetch_or_add_versions(self):
        self.configure(True)
        http = FakeHttp([asset(name=GPG)])
        with patch.object(http, "get", side_effect=AssertionError("retired source requested")):
            with self.assertRaisesRegex(index.IndexFailure, "empty registry"):
                self.build(http)

    def test_historical_flag_requires_real_boolean(self):
        for value in ("false", "true", 0, 1, None, [], {}):
            with self.subTest(value=value):
                self.configure(value)
                with self.assertRaisesRegex(index.IndexFailure, "historicalOnly must be a boolean"):
                    index.load_sources(self.sources)

    def test_historical_owner_does_not_weaken_served_dist_validation(self):
        self.configure()
        value, data = asset(name=GPG)
        value["browser_download_url"] = value["browser_download_url"].replace(
            "riseongamestudio/Fixture", MIRROR)
        _, seed = self.build(FakeHttp([(value, data)]))
        doc = json.loads((seed / GPG).read_bytes())
        doc["versions"]["1.0.0"]["dist"]["tarball"] = "https://github.com/other/Repo/releases/download/v1.0.0/" + value["name"]
        index.write_json(seed / GPG, doc)
        self.configure(True)
        with self.assertRaisesRegex(index.IndexFailure, "E_OWNERSHIP"):
            self.build(FakeHttp(), source=seed)

    def test_retired_mirror_is_not_processed_by_topic_automation(self):
        item = {"name": "GooglePlayGamesMirror", "isArchived": False, "isPrivate": False}
        for mode in ("check", "apply"):
            with self.subTest(mode=mode), patch.object(repo_meta, "_repo_list", return_value=[item]), \
                    patch.object(repo_meta, "expected", side_effect=AssertionError("retired source inspected")), \
                    patch.object(repo_meta, "_set", side_effect=AssertionError("retired source mutated")), \
                    contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(repo_meta.execute(SimpleNamespace(mode=mode, repo=None, local=False)), 0)
                self.assertEqual(json.loads(output.getvalue())["rows"], [])


if __name__ == "__main__":
    unittest.main()
