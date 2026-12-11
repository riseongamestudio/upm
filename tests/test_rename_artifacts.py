"""Fail-closed artifact regressions; all Git transports are local."""
import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from rename import rename as migration
from rename.artifacts import inventory, requirements, coverage
from rename.build_generators import source_digest, recipe_digest
from tooling_test_support import guard_user_wide_state


class ArtifactTests(unittest.TestCase):
    def test_inventory_does_not_depend_on_repo_names_or_recipe_membership(self):
        for folder, project in [('Generator~', b'<Project/>'), ('Compiler', b'''<Project xmlns="http://schemas.microsoft.com/developer/msbuild/2003"><ItemGroup><PackageReference Version='4.3.1' Include='Microsoft.CodeAnalysis.CSharp'/></ItemGroup></Project>''')]:
            with self.subTest(folder=folder):
                before = {folder + '/Code.cs': b'using RiseOn.Utils;', folder + '/Tool.csproj': project,
                          'Plugins/HistoricalName.dll': b'old', 'Plugins/HistoricalName.dll.meta': b'labels:\n- RoslynAnalyzer\nPluginImporter: {}'}
                after = dict(before, **{folder + '/Code.cs': b'using RiseOn.Utility;'})
                obligation = requirements(before, after, after)
                self.assertEqual(obligation['requiredOutputs'], ['Plugins/HistoricalName.dll'])
                self.assertIn('Missing generator recipe', '; '.join(coverage(obligation, [])))
                self.assertIn(folder + '/Code.cs', inventory(after)[0])
                self.assertFalse(requirements(before, before, before)['requiredOutputs'])
                changed_binary = dict(before, **{'Plugins/HistoricalName.dll': b'changed'})
                self.assertTrue(requirements(before, before, changed_binary)['requiredOutputs'])

    def test_verify_requires_complete_successful_source_bound_receipts(self):
        guard_user_wide_state(self)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            migration.git(root, 'init', '-q')
            files = {'Generator~/Code.cs': b'using RiseOn.Utils; class X {}',
                     'Analyzer/Tool.dll': b'old', 'Analyzer/Tool.dll.meta': b'labels:\n- RoslynAnalyzer\nPluginImporter: {}'}
            for path, raw in files.items():
                (root/path).parent.mkdir(parents=True, exist_ok=True)
                (root/path).write_bytes(raw)
            migration.git(root, 'add', '.')
            migration.git(root, '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid', 'commit', '-qm', '~Fixture')
            after, _ = migration.plan(files, 'fixture', {})
            migration.apply_plan(root, files, after)
            recipe = dict(repo='fixture', sources=['Generator~/Code.cs'], output='Analyzer/Tool.dll', assembly='Tool', tests='Tests/Checks.csproj')
            mapping = dict(migration.MAPPING, generators=[recipe])
            with patch.dict(migration.MAPPING, mapping):
                result = migration.verify(root, 'HEAD', 'fixture', {})
                self.assertFalse(result['ok'])  # The untouched stale DLL used to pass.
                self.assertIn('Missing generator build receipt', '; '.join(result['unexpected']))
                (root/'Analyzer/Tool.dll').write_bytes(b'rebuilt')
                receipt = dict(schemaVersion=2, ok=True, repo='fixture', base=migration.git(root, 'rev-parse', 'HEAD').decode().strip(),
                               sourceDigest=source_digest(root), recipeDigest=recipe_digest('fixture'),
                               artifacts=[dict(path='Analyzer/Tool.dll', sha256=hashlib.sha256(b'rebuilt').hexdigest())],
                               commands=[dict(label='Tool-build', exitCode=0), dict(label='Tool-tests', exitCode=0)])
                self.assertTrue(migration.verify(root, 'HEAD', 'fixture', {}, receipt)['ok'])
                for field, value in [('artifacts', []), ('ok', False), ('sourceDigest', 'stale'), ('recipeDigest', 'stale'),
                                     ('commands', []), ('commands', [dict(label='Tool-build', exitCode=0), dict(label='Tool-tests', exitCode=1)])]:
                    invalid = dict(receipt, **{field: value})
                    self.assertFalse(migration.verify(root, 'HEAD', 'fixture', {}, invalid)['ok'], field)
                missing_recipe = dict(mapping, generators=[])
                with patch.dict(migration.MAPPING, missing_recipe):
                    self.assertFalse(migration.verify(root, 'HEAD', 'fixture', {}, receipt)['ok'])


class ExternalContractTests(unittest.TestCase):
    def test_excluded_owner_contracts_are_transformed_in_dependents_only(self):
        files = {'package.json': json.dumps(dict(name='com.riseon.scene', dependencies={'com.riseon.transitions': '1.1.0', 'com.riseon.serializables': '3.0.2'})).encode(),
                 'Runtime/Effect.cs': b'using RiseOn.Transitions; using RiseOn.Serializables; class Effect {}',
                 'Runtime/Core.asmdef': b'{"references":["RiseOn.Transitions","RiseOn.Serializables"]}',
                 'Runtime/Core.asmref': b'{"reference":"RiseOn.Transitions"}',
                 'README.md': b'| `com.riseon.transitions` | 1.1.0 |\n| `com.riseon.serializables` | 3.0.2 |\nRiseOn.Transitions riseongamestudio/Serializables'}
        versions = {'com.riseon.transition': '2.0.0', 'com.riseon.serialization': '4.0.0'}
        after, _ = migration.plan(files, 'scene', versions)
        self.assertEqual(json.loads(after['package.json'])['dependencies'], versions)
        for path in ['Runtime/Effect.cs', 'Runtime/Core.asmdef']:
            self.assertIn(b'RiseOn.Transition', after[path])
            self.assertIn(b'RiseOn.Serialization', after[path])
            self.assertNotIn(b'RiseOn.Transitions', after[path])
            self.assertNotIn(b'RiseOn.Serializables', after[path])
        self.assertEqual(json.loads(after['Runtime/Core.asmref'])['reference'], 'RiseOn.Transition')
        self.assertIn(b'com.riseon.transition` | 2.0.0', after['README.md'])
        self.assertIn(b'com.riseon.serialization` | 4.0.0', after['README.md'])
        self.assertIn(b'riseongamestudio/Serialization', after['README.md'])
        for repo in ['Serializables', 'Serialization', 'Transitions', 'Transition', 'UI']:
            with self.assertRaisesRegex(ValueError, 'Excluded repository'):
                migration.plan(files, repo, versions)

    def test_external_versions_are_consumed_without_increment_or_mutation(self):
        guard_user_wide_state(self)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            migration.git(root, 'init', '-q')
            path = root/'package.json'
            raw = b'{"name":"com.riseon.serialization","version":"4.2.1"}'
            path.write_bytes(raw)
            migration.git(root, 'add', '.')
            self.assertEqual(migration.wave_versions([], [root]), {'com.riseon.serialization': '4.2.1'})
            self.assertEqual(path.read_bytes(), raw)
            path.write_bytes(raw.replace(b'serialization', b'serializables'))
            with self.assertRaisesRegex(ValueError, 'already use its renamed ID'):
                migration.wave_versions([], [root])
