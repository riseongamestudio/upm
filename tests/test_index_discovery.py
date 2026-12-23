"""Release collection lag and upload ordering, using the Utils 3.0.0 incident."""
import json
import unittest
from unittest.mock import patch

import index
from test_index_doctor import FakeHttp, FixtureBase, NAME, REPO, asset


class DiscoveryTests(FixtureBase, unittest.TestCase):
    def lagging(self, monorepo=False):
        http, _, stage = self.seed(("2.1.0",))
        new, data = asset("3.0.0", 823066523)
        tag = NAME + "/3.0.0" if monorepo else "v3.0.0"
        if monorepo:
            sources = json.loads(self.sources.read_bytes())
            sources["sources"][0]["packages"][NAME] = "Core"
            index.write_json(self.sources, sources)
        endpoint = f"https://api.github.com/repos/{REPO}/releases/tags/" + index.urllib.parse.quote(tag, safe="")
        tags = f"https://api.github.com/repos/{REPO}/tags?per_page=100&page=1"
        release = dict(tag_name=tag, draft=False, prerelease=False, assets=[new])
        http.data[new["browser_download_url"]] = data
        original = http.get
        def get(url, **kwargs):
            if url == tags:
                http.calls.append(url)
                return index.encoded([{"name": tag}])
            return original(url, **kwargs)
        http.get = get
        http.data[endpoint] = release
        return http, stage, endpoint, release, new

    def test_uploaded_release_missing_from_collection_is_indexed_root_and_monorepo(self):
        for mono in (False, True):
            with self.subTest(monorepo=mono):
                http, stage, endpoint, release, new = self.lagging(mono)
                old = json.loads((stage/NAME).read_bytes())["versions"]["2.1.0"]
                report, saved = self.build(http, source=stage)
                self.assertEqual(report["added"], [NAME + "@3.0.0"])
                self.assertTrue(report["deploy"])
                self.assertFalse(report["partial"])
                doc = json.loads((saved/NAME).read_bytes())
                self.assertEqual(doc["versions"]["2.1.0"], old)
                self.assertEqual(doc["dist-tags"]["latest"], "3.0.0")
                self.assertEqual(json.loads((saved/"-/assets.json").read_bytes())[NAME+"@3.0.0"]["assetId"], 823066523)
                index.record_deployment(saved, report["revision"], "fixture")
                http.calls.clear()
                again, _ = self.build(http, source=saved)
                self.assertFalse(again["deploy"])
                self.assertEqual(again["added"], [])
                self.assertNotIn(endpoint, http.calls)
                self.assertNotIn(new["browser_download_url"], http.calls)

    def test_listed_release_spends_no_request_of_its_own(self):
        http, stage, endpoint, release, new = self.lagging()
        original = http.get
        def get(url, **kwargs):
            if "/releases?" in url and url.endswith("&page=1"):
                http.calls.append(url)
                return index.encoded([release])
            return original(url, **kwargs)
        http.get = get
        release["assets"] = [dict(new, name="com.riseon.retired-3.0.0.tgz")]
        list(index.releases(http, REPO, {"kind": "riseon", "packages": {NAME: "."}}, {}, retired=("com.riseon.retired",)))
        self.assertNotIn(endpoint, http.calls)
        self.assertFalse([url for url in http.calls if url.endswith("&page=2")])

    def test_only_tags_newer_than_the_served_versions_are_asked_about(self):
        for version, asked in (("2.0.9", False), ("2.1.1", True), ("10.0.0", True)):
            with self.subTest(version=version):
                http = FakeHttp()
                original = http.get
                endpoint = f"https://api.github.com/repos/{REPO}/releases/tags/v{version}"
                http.errors[endpoint] = index.IndexFailure("HTTP_404", "No release")
                http.get = lambda url, **kwargs: index.encoded([{"name": "v" + version}]) if "/tags?" in url else original(url, **kwargs)
                list(index.releases(http, REPO, {"kind": "riseon", "packages": {NAME: "."}}, {NAME: {"versions": {"2.1.0": {}}}}))
                self.assertEqual(endpoint in http.calls, asked)

    def test_upload_visible_on_bounded_retry(self):
        http, stage, endpoint, release, new = self.lagging()
        original = http.object
        count = []
        def obj(url, **kwargs):
            count.append(url)
            return dict(release, assets=[]) if len(count) == 1 else original(url, **kwargs)
        http.object = obj
        with patch.object(http, "sleep") as sleep:
            report, _ = self.build(http, source=stage)
        self.assertEqual(report["added"], [NAME+"@3.0.0"])
        sleep.assert_called_once_with(2)

    def test_missing_upload_fails_visibly_without_staging(self):
        http, stage, endpoint, release, _ = self.lagging()
        release["assets"] = []
        with patch.object(http, "sleep") as sleep:
            with self.assertRaisesRegex(index.IndexFailure, "ASSET_PENDING"):
                self.build(http, source=stage)
        self.assertEqual(sleep.call_count, 2)
        self.assertFalse((self.root/f"stage-{self.sequence}").exists())

    def test_unpublished_tag_and_draft_do_not_become_packages(self):
        for draft in (False, True):
            http, stage, endpoint, release, _ = self.lagging()
            if draft:
                release["draft"] = True
            else:
                http.errors[endpoint] = index.IndexFailure("HTTP_404", "no release")
            report, _ = self.build(http, source=stage)
            self.assertEqual(report["added"], [])

    def test_direct_endpoint_preserves_validation_and_infrastructure_failures(self):
        for failure in ("digest", "HTTP_403"):
            http, stage, endpoint, release, new = self.lagging()
            if failure == "digest":
                new["digest"] = "sha256:wrong"
                report, _ = self.build(http, source=stage)
                self.assertTrue(report["partial"])
                self.assertEqual(report["issues"][0]["reason"], "E_DIGEST")
            else:
                http.errors[endpoint] = index.IndexFailure(failure, "denied")
                with self.assertRaisesRegex(index.IndexFailure, failure):
                    self.build(http, source=stage)

    def root_alias(self):
        http, stage, endpoint, release, new = self.lagging()
        sources = json.loads(self.sources.read_bytes())
        sources["sources"][0]["packages"]["com.riseon.legacy"] = "."
        index.write_json(self.sources, sources)
        return http, stage, endpoint, release, new

    def test_root_alias_recovers_by_asset_without_rechecking_served_tag(self):
        for name in (NAME, "com.riseon.legacy"):
            with self.subTest(name=name):
                http, stage, endpoint, release, _ = self.root_alias()
                new, data = asset("3.0.0", 77, name=name)
                release["assets"] = [new]
                http.data[new["browser_download_url"]] = data
                report, saved = self.build(http, source=stage)
                self.assertEqual(report["added"], [name + "@3.0.0"])
                self.assertEqual(http.calls.count(endpoint), 1)
                http.calls.clear()
                again, _ = self.build(http, source=saved)
                self.assertFalse(again["added"])
                self.assertNotIn(endpoint, http.calls)

    def test_root_alias_listed_release_needs_no_lookup(self):
        http, stage, endpoint, _, new = self.root_alias()
        http.assets.append(new)
        report, _ = self.build(http, source=stage)
        self.assertEqual(report["added"], [NAME + "@3.0.0"])
        self.assertNotIn(endpoint, http.calls)

    def test_root_alias_pending_does_not_guess_unrelated_asset(self):
        http, stage, endpoint, release, _ = self.root_alias()
        release["assets"] = [asset("3.0.1", 78, name="com.riseon.legacy")[0]]
        with self.assertRaisesRegex(index.IndexFailure, "ASSET_PENDING"):
            self.build(http, source=stage)
        self.assertEqual(http.calls.count(endpoint), 3)

    def test_root_alias_rejects_ambiguous_exact_endpoint(self):
        http, stage, _, release, _ = self.root_alias()
        release["assets"].append(asset("3.0.0", 79, name="com.riseon.legacy")[0])
        with self.assertRaisesRegex(index.IndexFailure, "E_COLLISION"):
            self.build(http, source=stage)
