"""Offline delisting: drop current metadata without contacting a deleted mirror."""
import contextlib
import io
import json
import shutil
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import index
from riseon import repo_meta
from test_index_doctor import FakeHttp, FixtureBase, NAME, asset

GPG = "com.google.play.games"
MIRROR = "riseongamestudio/GooglePlayGamesMirror"


class DelistedSourceTests(FixtureBase, unittest.TestCase):
    def configure(self, delisted=False):
        value = {"schemaVersion": 1, "sources": [{
            "repository": "riseongamestudio/Fixture", "kind": "riseon",
            "packages": {NAME: "."}}]}
        if delisted:
            value["delistedPackages"] = [GPG]
        else:
            value["sources"].append({"repository": MIRROR, "kind": "mirror", "packages": {GPG: "."}})
        index.write_json(self.sources, value)

    def seed_mirror(self):
        self.configure()
        value, data = asset("2.3.0", 2, name=GPG)
        value["browser_download_url"] = value["browser_download_url"].replace(
            "riseongamestudio/Fixture", MIRROR)
        http = FakeHttp([asset()])
        original = http.get
        def route(url, **kwargs):
            if url.startswith("https://api.github.com/repos/" + MIRROR + "/"):
                if "/releases?" in url and url.endswith("&page=1"):
                    return index.encoded([{"draft": False, "prerelease": False, "assets": [value]}])
                return b"[]"
            if url == value["browser_download_url"]:
                return data
            return original(url, **kwargs)
        with patch.object(http, "get", side_effect=route):
            _, seed = self.build(http)
        return seed

    def test_seeded_delisting_removes_dangling_metadata_and_keeps_audit_ledger(self):
        seed = self.seed_mirror()
        before = index.snapshot_files(seed)
        self.configure(True)
        http = FakeHttp()
        original = http.get
        def no_mirror(url, **kwargs):
            self.assertNotIn("GooglePlayGamesMirror", url)
            return original(url, **kwargs)
        with patch.object(http, "get", side_effect=no_mirror):
            report, stage = self.build(http, source=seed)
        after = index.snapshot_files(stage)
        self.assertEqual(report["exitCode"], 0)
        self.assertEqual(report["added"], [])
        self.assertTrue(report["deploy"])
        self.assertNotIn(GPG, after)
        self.assertEqual(before[NAME], after[NAME])
        self.assertEqual(before["-/assets.json"], after["-/assets.json"])
        self.assertEqual(set(json.loads(after["-/all"])) - {"_updated"}, {NAME})
        self.assertEqual({x['package']['name'] for x in json.loads(after['-/v1/search'])['objects']}, {NAME})
        # Input snapshot and prior history have not been mutated.
        self.assertEqual(index.snapshot_files(seed), before)
        index.record_deployment(stage, report["revision"], "offline-fixture")
        with patch.object(http, "get", side_effect=no_mirror):
            again, restaged = self.build(http, source=stage)
        self.assertFalse(again["deploy"])
        self.assertEqual(index.snapshot_files(stage), index.snapshot_files(restaged))

    def test_saved_snapshot_copy_requires_one_time_root_packument_removal(self):
        seed = self.seed_mirror()
        self.configure(True)
        report, stage = self.build(FakeHttp(), source=seed)
        # Reproduce existing index.yml cp -a behavior without changing it.
        saved = self.root / 'saved-registry'
        shutil.copytree(seed, saved)
        shutil.copytree(stage, saved, dirs_exist_ok=True)
        self.assertNotEqual(index.revision(index.snapshot_files(saved)), report['revision'])
        # Owner-approved deletion is exactly this one current root file.
        ledger = (saved / '-/assets.json').read_bytes()
        (saved / GPG).unlink()
        self.assertEqual(index.revision(index.snapshot_files(saved)), report['revision'])
        self.assertEqual((saved / '-/assets.json').read_bytes(), ledger)

    def test_active_sources_continue_publishing_after_delisting(self):
        seed = self.seed_mirror()
        self.configure(True)
        report, stage = self.build(FakeHttp([asset("1.0.1", 3)]), source=seed)
        self.assertEqual(report['added'], [NAME + '@1.0.1'])
        self.assertNotIn(GPG, index.snapshot_files(stage))
        self.assertEqual(json.loads((stage / NAME).read_bytes())['dist-tags']['latest'], '1.0.1')

    def test_delisting_requires_unique_valid_ids_without_owners(self):
        for value in ('not-a-list', None, {}, [None], ['../outside'], [GPG, GPG], [NAME]):
            with self.subTest(value=value):
                self.configure(True)
                policy = json.loads(self.sources.read_bytes())
                policy['delistedPackages'] = value
                index.write_json(self.sources, policy)
                with self.assertRaisesRegex(index.IndexFailure, 'E_LIFECYCLE'):
                    index.load_sources(self.sources)

    def test_unlisted_unowned_packuments_still_fail(self):
        seed = self.seed_mirror()
        self.configure(True)
        policy = json.loads(self.sources.read_bytes())
        policy['delistedPackages'] = []
        index.write_json(self.sources, policy)
        with self.assertRaisesRegex(index.IndexFailure, 'E_SNAPSHOT.*unowned'):
            self.build(FakeHttp(), source=seed)

    def test_deleted_mirror_is_not_a_doctor_source(self):
        from tools.riseon import doctor
        self.configure(True)
        with patch.object(doctor.registry_index, 'http_client', side_effect=AssertionError('network requested')):
            with self.assertRaisesRegex(index.IndexFailure, 'E_OWNERSHIP'):
                doctor.diagnose(GPG, '2.3.0', sources=self.sources)

    def test_archived_mirror_is_not_processed_by_topic_automation(self):
        item = {"name": "GooglePlayGamesMirror", "isArchived": True, "isPrivate": False}
        for mode in ("check", "apply"):
            with self.subTest(mode=mode), patch.object(repo_meta, "_repo_list", return_value=[item]), \
                    patch.object(repo_meta, "expected", side_effect=AssertionError("retired source inspected")), \
                    patch.object(repo_meta, "_set", side_effect=AssertionError("retired source mutated")), \
                    contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(repo_meta.execute(SimpleNamespace(mode=mode, repo=None, local=False)), 0)
                self.assertEqual(json.loads(output.getvalue())["rows"], [])


if __name__ == '__main__':
    unittest.main()
