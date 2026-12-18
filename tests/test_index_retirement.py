"""Retirement affects discovery, never historical ownership or served bytes."""
import json
import unittest

import index
import test_index_doctor as fixtures
from test_index_doctor import FakeHttp, FixtureBase, NAME, asset

NEW = "com.riseon.replacement"
OTHER = "com.riseon.unrelated"


class RetirementTests(FixtureBase, unittest.TestCase):
    def configure(self, retired=None):
        value = json.loads(self.sources.read_bytes())
        value["sources"][0]["packages"].update({NEW: ".", OTHER: "."})
        if retired is not None:
            value["retiredPackages"] = retired
        index.write_json(self.sources, value)

    def test_seeded_retirement_preserves_history_and_is_idempotent(self):
        self.configure()
        values = [asset("1.0.0", 1), asset("2.0.0", 2), asset(identity=3, name=NEW), asset(identity=4, name=OTHER)]
        http = FakeHttp(values)
        _, seed = self.build(http)
        # A served legacy tag is historical policy, even if a newer version exists.
        legacy = json.loads((seed / NAME).read_bytes())
        legacy["dist-tags"]["latest"] = "1.0.0"
        legacy["dist-tags"]["legacy"] = "2.0.0"
        index.write_json(seed / NAME, legacy)
        before = index.snapshot_files(seed)
        old = json.loads(before[NAME])
        self.assertIn(NAME, json.loads(before["-/all"]))
        self.configure({NAME: NEW})
        _, owners, retired = index.load_sources(self.sources)
        self.assertEqual(owners[NAME]["repository"], "riseongamestudio/Fixture")
        self.assertEqual(retired, {NAME: NEW})
        http.calls.clear()
        report, stage = self.build(http, source=seed)
        after = index.snapshot_files(stage)
        self.assertNotEqual(report["revision"], json.loads(before["-/revision.json"])["revision"])
        self.assertTrue(report["deploy"])
        self.assertEqual(report["added"], [])
        self.assertEqual(before[NAME], after[NAME])
        self.assertEqual(before["-/assets.json"], after["-/assets.json"])
        self.assertEqual(old["dist-tags"], json.loads(after[NAME])["dist-tags"])
        self.assertEqual(old["versions"], json.loads(after[NAME])["versions"])
        all_active = json.loads(after["-/all"])
        search = json.loads(after["-/v1/search"])
        self.assertEqual(set(all_active) - {"_updated"}, {NEW, OTHER})
        self.assertEqual({x["package"]["name"] for x in search["objects"]}, {NEW, OTHER})
        self.assertEqual(search["total"], 2)
        self.assertFalse(any(url.endswith(".tgz") for url in http.calls))
        index.record_deployment(stage, report["revision"], "offline-fixture")
        before_again = index.snapshot_files(stage)
        again, rerun = self.build(http, source=stage)
        self.assertFalse(again["deploy"])
        self.assertEqual(again["revision"], report["revision"])
        self.assertEqual(before_again, index.snapshot_files(rerun))

    def test_legacy_backfill_keeps_served_versions_and_tags(self):
        self.configure()
        http = FakeHttp([asset("2.0.0", 1), asset(identity=2, name=NEW)])
        _, seed = self.build(http)
        old = json.loads((seed / NAME).read_bytes())
        old["dist-tags"]["legacy"] = "2.0.0"
        index.write_json(seed / NAME, old)
        self.configure({NAME: NEW})
        http = FakeHttp([asset("1.0.0", 3), asset("3.0.0", 4)])
        report, stage = self.build(http, source=seed)
        doc = json.loads((stage / NAME).read_bytes())
        self.assertEqual(doc["dist-tags"], old["dist-tags"])
        self.assertEqual(doc["versions"]["2.0.0"], old["versions"]["2.0.0"])
        self.assertEqual(set(report["added"]), {NAME + "@1.0.0", NAME + "@3.0.0"})
        self.assertNotIn(NAME, json.loads((stage / "-/all").read_bytes()))

    def test_invalid_mapping_rejected_before_network_or_staging(self):
        for value in [[], None, {NAME: None}, {NAME: "com.riseon.missing"},
                      {"com.riseon.missing": NEW}, {NAME: NAME}, {NAME: NEW, NEW: NAME},
                      {NAME: NEW, NEW: OTHER}, {NAME: {"replacement": NEW}}, {NAME: 1}]:
            with self.subTest(value=value):
                self.configure()
                sources = json.loads(self.sources.read_bytes())
                sources["retiredPackages"] = value
                index.write_json(self.sources, sources)
                http = FakeHttp([asset()])
                with self.assertRaisesRegex(index.IndexFailure, "E_LIFECYCLE"):
                    self.build(http)
                self.assertEqual(http.calls, [])
                self.assertFalse((self.root / f"stage-{self.sequence}").exists())

    def test_replacement_must_be_served_before_retired_is_hidden(self):
        self.configure({NAME: NEW})
        with self.assertRaisesRegex(index.IndexFailure, "has no served packument"):
            self.build(FakeHttp([asset()]))
        self.assertFalse((self.root / f"stage-{self.sequence}").exists())

    def test_retirement_does_not_allow_foreign_owner(self):
        self.configure({NAME: NEW})
        _, seed = self.build(FakeHttp([asset(), asset(identity=2, name=NEW)]))
        before = index.snapshot_files(seed)
        sources = json.loads(self.sources.read_bytes())
        sources["sources"][0]["repository"] = "other/Repository"
        index.write_json(self.sources, sources)
        with self.assertRaisesRegex(index.IndexFailure, "E_OWNERSHIP"):
            self.build(FakeHttp(), source=seed)
        self.assertEqual(before, index.snapshot_files(seed))

    def test_2d_retirement_preserves_exact_installs_and_source_records(self):
        for legacy, replacement in [("com.riseon.wipe2d", "com.riseon.paint"),
                                    ("com.riseon.outline2d", "com.riseon.outline")]:
            with self.subTest(legacy=legacy):
                self.configure()
                value = json.loads(self.sources.read_bytes())
                value["sources"][0]["packages"].update({legacy: ".", replacement: "."})
                value.pop("retiredPackages", None)
                index.write_json(self.sources, value)
                http = FakeHttp([asset(name=legacy), asset(identity=2, name=replacement)])
                _, seed = self.build(http)
                before = index.snapshot_files(seed)
                value["retiredPackages"] = {legacy: replacement}
                index.write_json(self.sources, value)
                _, owners, retired = index.load_sources(self.sources)
                self.assertIn(legacy, owners)
                self.assertIn(replacement, owners)
                self.assertEqual(retired, {legacy: replacement})
                _, stage = self.build(http, source=seed)
                after = index.snapshot_files(stage)
                self.assertEqual(before[legacy], after[legacy])
                self.assertEqual(before[replacement], after[replacement])
                self.assertEqual(before["-/assets.json"], after["-/assets.json"])
                self.assertIn("1.0.0", json.loads(after[legacy])["versions"])
                self.assertNotIn(legacy, json.loads(after["-/all"]))
                self.assertIn(replacement, json.loads(after["-/all"]))

    def test_real_policy_retires_declared_legacy_packages(self):
        _, owners, retired = index.load_sources()
        self.assertEqual(retired, {
            "com.riseon.adimpression": "com.riseon.ads",
            "com.riseon.wipe2d": "com.riseon.paint",
            "com.riseon.outline2d": "com.riseon.outline",
            "com.riseon.utils": "com.riseon.core",
            "com.riseon.utils.litmotion": "com.riseon.core.litmotion",
            "com.riseon.utils.network": "com.riseon.core.network",
            "com.riseon.utils.pause": "com.riseon.core.pause",
            "com.riseon.utils.renderers": "com.riseon.core.renderer",
            "com.riseon.utils.ui": "com.riseon.core.ui",
            "com.riseon.bootstrapper": "com.riseon.bootstrap",
            "com.riseon.propositions": "com.riseon.proposition",
            "com.riseon.serializables": "com.riseon.serialization",
            "com.riseon.transitions": "com.riseon.transition",
            "com.riseon.audio.scene": "com.riseon.audio",
        })
        self.assertEqual(owners["com.riseon.firebase.remoteconfig"]["repository"], "riseongamestudio/Firebase")
        self.assertEqual(owners["com.riseon.audio"]["repository"], "riseongamestudio/Audio")
        self.assertEqual(owners["com.riseon.paint"]["repository"], "riseongamestudio/Paint")
        self.assertEqual(owners["com.riseon.outline"]["repository"], "riseongamestudio/Outline")
        self.assertNotIn("com.riseon.remoteconfig", owners)
        self.assertNotIn("com.riseon.audio.scene", owners)
        self.assertNotIn("com.riseon.wipe2d", owners)
        self.assertNotIn("com.riseon.outline2d", owners)


class LegacyDoctorTests(FixtureBase, unittest.TestCase):
    remote = fixtures.DoctorTests.remote
    diagnose = fixtures.DoctorTests.diagnose

    def test_legacy_exact_still_verifies_with_retirement_diagnostic(self):
        http, stage, _ = self.remote()
        sources = json.loads(self.sources.read_bytes())
        sources["sources"][0]["packages"][NEW] = "."
        sources["retiredPackages"] = {NAME: NEW}
        index.write_json(self.sources, sources)
        before = index.snapshot_files(stage)
        result = self.diagnose(http, snapshot=stage)
        self.assertEqual(result["state"], "SERVED_VERIFIED")
        self.assertEqual(result["lifecycle"], {"state": "retired", "replacement": NEW})
        self.assertEqual(before, index.snapshot_files(stage))

    def test_both_ids_have_actionable_diagnostic_before_remote_requests(self):
        from tools.riseon import doctor
        sources = json.loads(self.sources.read_bytes())
        sources["sources"][0]["packages"][NEW] = "."
        sources["retiredPackages"] = {NAME: NEW}
        index.write_json(self.sources, sources)
        manifest = self.root / "manifest.json"
        lock = manifest.with_name("packages-lock.json")
        for direct, transitive in [({NAME: "1.0.0", NEW: "1.0.0"}, {}),
                                   ({NEW: "1.0.0"}, {NAME: {"version": "1.0.0"}})]:
            with self.subTest(direct=direct):
                index.write_json(manifest, {"dependencies": direct})
                index.write_json(lock, {"dependencies": transitive})
                http = FakeHttp()
                with self.assertRaisesRegex(index.IndexFailure, "E_RETIRED_CONFLICT.*remove.*migrate"):
                    doctor.diagnose(NAME, "1.0.0", sources=self.sources, client_manifest=manifest, http=http)
                self.assertEqual(http.calls, [])

