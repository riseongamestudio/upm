"""Fail-closed identity checks at the real Index/Doctor boundaries, offline."""
import json
import unittest

import index
from test_index_doctor import FakeHttp, FixtureBase, NAME, REPO, SITE, SHA
import test_index_doctor as fixtures
from tools.riseon import doctor

NEW = 'riseongamestudio/RenamedFixture'
RID = 123456


class NameContinuityTests(FixtureBase, unittest.TestCase):
    def policy(self, http, current=NEW):
        value = json.loads(self.sources.read_bytes())
        value['sources'][0].update(repository=NEW, repositoryId=RID, repositoryAliases=[REPO])
        index.write_json(self.sources, value)
        remote = dict(id=RID, full_name=current, private=False)
        http.data[f'https://api.github.com/repositories/{RID}'] = dict(remote)
        for name in (NEW, REPO):
            http.data[f'https://api.github.com/repos/{name}'] = dict(remote)

    def assert_denied(self, http, seed):
        before = index.snapshot_files(seed)
        with self.assertRaises(index.IndexFailure):
            self.build(http, source=seed)
        self.assertEqual(index.snapshot_files(seed), before)
        self.assertFalse((self.root / f'stage-{self.sequence}').exists())
        self.assertFalse(any('/releases?' in url or '/tags?' in url or url.endswith('.tgz')
                             for url in http.calls))

    def test_current_and_historical_names_are_both_rechecked_for_reuse(self):
        http, _, seed = self.seed(('1.0.0',))
        for current in (REPO, NEW):
            for name in (REPO, NEW):
                with self.subTest(current=current, name=name):
                    self.policy(http, current)
                    http.data[f'https://api.github.com/repos/{name}'] = dict(id=RID + 1, full_name=name, private=False)
                    http.calls.clear()
                    self.assert_denied(http, seed)

    def test_name_visibility_and_current_name_must_agree_with_identity(self):
        http, _, seed = self.seed(('1.0.0',))
        for name in (REPO, NEW):
            for changes in (dict(private=True), dict(private=None), dict(private=0),
                            dict(full_name='other/Repository'), dict(full_name=None), dict(id=True)):
                with self.subTest(name=name, changes=changes):
                    self.policy(http)
                    http.data[f'https://api.github.com/repos/{name}'].update(changes)
                    http.calls.clear()
                    self.assert_denied(http, seed)

    def test_only_unused_destination_404_is_allowed(self):
        http, _, seed = self.seed(('1.0.0',))
        for current in (REPO, NEW):
            for name in (REPO, NEW):
                with self.subTest(current=current, missing=name):
                    http.errors.clear()
                    self.policy(http, current)
                    http.errors[f'https://api.github.com/repos/{name}'] = index.IndexFailure('HTTP_404', 'absent')
                    http.calls.clear()
                    if current == REPO and name == NEW:
                        before = index.snapshot_files(seed)
                        report, stage = self.build(http, source=seed)
                        self.assertFalse(report['deploy'])
                        self.assertEqual(index.snapshot_files(stage), before)
                    else:
                        self.assert_denied(http, seed)

    def test_doctor_also_rejects_reused_current_name_before_download(self):
        http, seed, _ = fixtures.DoctorTests.remote(self)
        self.policy(http)
        http.data[f'https://api.github.com/repos/{NEW}'] = dict(id=RID + 1, full_name=NEW, private=False)
        http.calls.clear()
        before = index.snapshot_files(seed)
        with self.assertRaisesRegex(index.IndexFailure, 'E_OWNERSHIP'):
            doctor.diagnose(NAME, '1.0.0', sources=self.sources, site=SITE, http=http, expected_sha=SHA)
        self.assertEqual(index.snapshot_files(seed), before)
        self.assertFalse(any(url.endswith('.tgz') for url in http.calls))
