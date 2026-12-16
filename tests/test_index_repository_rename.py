"""Immutable repository IDs preserve registry history across approved renames."""
import json
import unittest
import urllib.request

import index
from test_index_doctor import FakeHttp, FixtureBase, NAME, REPO, SITE, SHA, asset
import test_index_doctor as fixtures
from tools.riseon import doctor

NEW_REPO = "riseongamestudio/RenamedFixture"
IDENTITY = 123456


class RenameTests(FixtureBase, unittest.TestCase):
    def configure(self, **changes):
        value = json.loads(self.sources.read_bytes())
        source = value["sources"][0]
        source.update(repository=NEW_REPO, repositoryId=IDENTITY, repositoryAliases=[REPO])
        source.update(changes)
        index.write_json(self.sources, value)
        return source

    def remote(self, http, repository=NEW_REPO, identity=IDENTITY, private=False):
        http.data[f"https://api.github.com/repositories/{IDENTITY}"] = {
            "id": identity, "full_name": repository, "private": private}
        for name in (REPO, NEW_REPO):
            http.data[f"https://api.github.com/repos/{name}"] = {
                "id": identity, "full_name": repository, "private": private}
        return http

    def test_before_after_rename_preserves_every_snapshot_byte_and_old_dist(self):
        http, _, seed = self.seed(("1.0.0", "2.0.0"))
        before = index.snapshot_files(seed)
        self.configure()
        for repository in (REPO, NEW_REPO):
            with self.subTest(repository=repository):
                self.remote(http, repository)
                http.calls.clear()
                report, stage = self.build(http, source=seed)
                self.assertEqual(report["added"], [])
                self.assertFalse(report["deploy"])
                self.assertEqual(index.snapshot_files(stage), before)
                self.assertEqual(http.calls[0], f"https://api.github.com/repositories/{IDENTITY}")
                self.assertTrue(any(f"/repos/{repository}/releases?" in call for call in http.calls))
                self.assertFalse(any(call.endswith(".tgz") for call in http.calls))
                if repository == NEW_REPO:
                    self.assertFalse(any(f"/repos/{REPO}/" in call for call in http.calls))

    def test_new_asset_uses_only_current_verified_repository(self):
        http, _, seed = self.seed(("1.0.0",))
        old = (seed / NAME).read_bytes()
        self.configure()
        value, data = asset("2.0.0", 2)
        value["browser_download_url"] = value["browser_download_url"].replace(REPO, NEW_REPO)
        http = self.remote(FakeHttp([(value, data)]))
        report, stage = self.build(http, source=seed)
        doc = json.loads((stage / NAME).read_bytes())
        self.assertEqual(report["added"], [NAME + "@2.0.0"])
        self.assertEqual(doc["versions"]["1.0.0"], json.loads(old)["versions"]["1.0.0"])
        self.assertEqual(doc["versions"]["2.0.0"]["dist"]["tarball"], value["browser_download_url"])
        old_value, data = asset("3.0.0", 3)
        with self.assertRaisesRegex(index.IndexFailure, "E_ASSET_URL"):
            self.build(self.remote(FakeHttp([(old_value, data)])), source=seed)

    def test_reused_old_name_wrong_id_unapproved_rename_or_private_fail_before_staging(self):
        _, _, seed = self.seed(("1.0.0",))
        before = index.snapshot_files(seed)
        self.configure()
        for args in ({"identity": IDENTITY + 1}, {"repository": "intruder/Stolen"},
                     {"private": True}, {"identity": True}):
            with self.subTest(args=args):
                http = self.remote(FakeHttp(), **args)
                with self.assertRaisesRegex(index.IndexFailure, "E_OWNERSHIP"):
                    self.build(http, source=seed)
                self.assertEqual(len(http.calls), 1)
                self.assertEqual(index.snapshot_files(seed), before)
                self.assertFalse((self.root / f"stage-{self.sequence}").exists())

    def test_missing_identity_propagates_without_following_name_or_redirect(self):
        self.configure()
        http = FakeHttp()
        http.errors[f"https://api.github.com/repositories/{IDENTITY}"] = index.IndexFailure("HTTP_404", "gone")
        with self.assertRaisesRegex(index.IndexFailure, "HTTP_404"):
            self.build(http)
        self.assertEqual(http.calls, [f"https://api.github.com/repositories/{IDENTITY}"])
        handler = index.NoApiRedirect()
        request = urllib.request.Request("https://api.github.com/repos/old/Name", headers={"Authorization": "Bearer fixture"})
        with self.assertRaisesRegex(index.IndexFailure, "E_REDIRECT"):
            handler.redirect_request(request, None, 301, "moved", {}, "https://api.github.com/repos/new/Name")

    def test_aliases_do_not_allow_foreign_served_urls(self):
        _, _, seed = self.seed(("1.0.0",))
        self.configure()
        doc = json.loads((seed / NAME).read_bytes())
        doc["versions"]["1.0.0"]["dist"]["tarball"] = doc["versions"]["1.0.0"]["dist"]["tarball"].replace(REPO, "intruder/Repo")
        index.write_json(seed / NAME, doc)
        with self.assertRaisesRegex(index.IndexFailure, "E_OWNERSHIP"):
            self.build(self.remote(FakeHttp()), source=seed)

    def test_invalid_or_overlapping_scope_rejected_before_http(self):
        for fields in ({"repositoryId": None}, {"repositoryId": True}, {"repositoryId": 0},
                       {"repositoryAliases": []}, {"repositoryAliases": None},
                       {"repositoryAliases": [REPO, REPO.lower()]}, {"repositoryAliases": [NEW_REPO]},
                       {"repositoryAliases": ["https://github.com/old/Name"]}):
            with self.subTest(fields=fields):
                self.configure(**fields)
                with self.assertRaises(index.IndexFailure):
                    index.load_sources(self.sources)
        for collision in ({"repository": REPO, "kind": "riseon", "packages": {"com.riseon.other": "."}},
                          {"repository": "other/Repo", "repositoryId": IDENTITY,
                           "repositoryAliases": ["other/Old"], "kind": "riseon", "packages": {"com.riseon.other": "."}}):
            self.configure()
            value = json.loads(self.sources.read_bytes())
            value["sources"].append(collision)
            index.write_json(self.sources, value)
            with self.assertRaises(index.IndexFailure):
                index.load_sources(self.sources)


    def test_doctor_renamed_api_verifies_original_dist_bytes(self):
        http, seed, old_prefix = fixtures.DoctorTests.remote(self)
        self.configure()
        self.remote(http)
        for url, value in list(http.data.items()):
            if url.startswith(old_prefix):
                http.data[url.replace(REPO, NEW_REPO)] = value
        for value in http.assets:
            previous = value["browser_download_url"]
            current = previous.replace(REPO, NEW_REPO)
            value["browser_download_url"] = current
            http.data[current] = http.data[previous]
        before = index.snapshot_files(seed)
        result = doctor.diagnose(NAME, "1.0.0", sources=self.sources, site=SITE, http=http, expected_sha=SHA)
        self.assertEqual(result["state"], "SERVED_VERIFIED")
        self.assertEqual(result["repository"], NEW_REPO)
        original = json.loads((seed / NAME).read_bytes())["versions"]["1.0.0"]["dist"]["tarball"]
        self.assertIn(original, http.calls)
        self.assertEqual(index.snapshot_files(seed), before)
        served = http.data[SITE + "/" + NAME]["versions"]["1.0.0"]["dist"]
        served["tarball"] = original.replace(REPO, "intruder/Repo")
        with self.assertRaisesRegex(index.IndexFailure, "E_SERVED_URL"):
            doctor.diagnose(NAME, "1.0.0", sources=self.sources, site=SITE, http=http)

    def test_real_core_policy_preserves_legacy_owners_without_early_retirement(self):
        _, owners, retired = index.load_sources()
        for suffix, folder in (("", "Core"), (".litmotion", "LitMotion"), (".network", "Network"),
                               (".pause", "Pause"), (".ui", "UI")):
            self.assertIs(owners["com.riseon.utils" + suffix], owners["com.riseon.core" + suffix])
            self.assertNotIn("com.riseon.utils" + suffix, retired)
            self.assertEqual(owners["com.riseon.core" + suffix]["packages"]["com.riseon.core" + suffix], folder)
        source = owners["com.riseon.core"]
        self.assertEqual(source["repositoryId"], 1380851246)
        self.assertEqual(source["repositoryAliases"], ["riseongamestudio/Utils"])
        self.assertIs(owners["com.riseon.utils.renderers"], owners["com.riseon.core.renderer"])
        self.assertIn("com.riseon.core.platformkit", source["packages"])


if __name__ == "__main__":
    unittest.main()
