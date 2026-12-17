"""Offline defaults/consumer tests. Google Play Games and EDM use OpenUPM."""
import json
from pathlib import Path
import re
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
from riseon import config, sandbox
from riseon.validate import Registry, Report

OPENUPM = 'https://package.openupm.com'
RISEON = 'https://upm.riseongamestudio.com'
GPG = 'com.google.play.games'
EDM = 'com.google.external-dependency-manager'
FIREBASE = 'com.google.firebase.app'

def routes(manifest):
    return {scope: entry['url'].rstrip('/') for entry in manifest['scopedRegistries'] for scope in entry['scopes']}

class PlayGamesRegistryTests(unittest.TestCase):
    def assert_routes(self, mapping):
        self.assertEqual(config.registry_for(GPG, mapping), OPENUPM)
        self.assertEqual(config.registry_for(EDM, mapping), OPENUPM)
        self.assertEqual(config.registry_for(FIREBASE, mapping), RISEON)
        self.assertEqual(config.registry_for('com.riseon.auth', mapping), RISEON)

    def test_default_exact_version_closure_uses_openupm_and_preserves_firebase(self):
        self.assert_routes(config.REGISTRIES)
        calls = []
        def fetch(url):
            calls.append(url)
            name = url.rsplit('/', 1)[-1]
            versions = {GPG: '2.3.0', EDM: '1.2.182', FIREBASE: '13.6.0'}
            item = {'name': name, 'version': versions[name], 'dependencies': {EDM: '1.2.182'} if name == GPG else {}}
            return {'name': name, 'versions': {item['version']: item}}
        report = Report('fixture')
        Registry(fetch=fetch).check({GPG: '2.3.0', FIREBASE: '13.6.0'}, report, 'package.json')
        self.assertEqual(report.diagnostics, [])
        self.assertEqual(calls, [OPENUPM + '/' + GPG, OPENUPM + '/' + EDM, RISEON + '/' + FIREBASE])

    def test_missing_openupm_version_does_not_silently_use_mirror(self):
        calls = []
        def fetch(url):
            calls.append(url)
            return {'name': GPG, 'versions': {}}
        report = Report('fixture')
        Registry(fetch=fetch).check({GPG: '2.3.0'}, report, 'package.json')
        self.assertEqual([item.code for item in report.diagnostics], ['E_DEP_MISSING'])
        self.assertEqual(calls, [OPENUPM + '/' + GPG])

    def test_historical_explicit_mirror_mapping_remains_supported(self):
        mapping = dict(config.REGISTRIES, **{GPG: RISEON})
        self.assertEqual(config.registry_for(GPG, mapping), RISEON)
        self.assertEqual(config.registry_for(EDM, mapping), OPENUPM)
        sources = json.loads((ROOT / 'sources.json').read_bytes())
        self.assertTrue(any(item['repository'] == 'riseongamestudio/GooglePlayGamesMirror' and GPG in item['packages'] for item in sources['sources']))

    def test_readme_default_scope_example_agrees_with_tooling(self):
        text = (ROOT / 'README.md').read_text(encoding='utf-8')
        match = re.search(r'```json\s*("scopedRegistries".*?)(?:\s*```)', text, re.S)
        self.assertIsNotNone(match)
        self.assert_routes(routes(json.loads('{' + match.group(1) + '}')))

    def test_project_template_scope_snapshot_agrees_with_tooling(self):
        self.assert_routes(routes(json.loads((ROOT / 'tests/fixtures/projecttemplate-openupm-routes.json').read_bytes())))

    def test_generated_consumer_routes_gpg_without_running_unity(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            source = home / 'source'
            source.mkdir()
            (source / 'package.json').write_text('{"name":"com.riseon.fixture","version":"1.0.0"}', encoding='utf-8')
            unity = home / 'Unity.exe'
            unity.write_bytes(b'fixture only')
            output = home / 'project'
            def create_project(exe, arguments, log, timeout):
                (output / 'ProjectSettings').mkdir()
                (output / 'ProjectSettings/ProjectVersion.txt').write_text('m_EditorVersion: ' + config.UNITY_VERSION, encoding='utf-8')
                (output / 'Packages').mkdir()
                (output / 'Packages/manifest.json').write_text('{"dependencies":{}}', encoding='utf-8')
                return 0
            args = SimpleNamespace(output=output, unity=unity, profile='no-odin', odin_source=None,
                                   dependency=[GPG + '=2.3.0'], source=[source], local_root=None, recipe=None, timeout=20)
            with patch.object(sandbox, 'run_unity', create_project):
                self.assertEqual(sandbox.create(args), 0)
            manifest = json.loads((output / 'Packages/manifest.json').read_bytes())
            self.assert_routes(routes(manifest))
            self.assertEqual(manifest['dependencies'][GPG], '2.3.0')

if __name__ == '__main__':
    unittest.main()
