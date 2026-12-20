"""Reproductions for G01 review round 2; exercise the release CLI boundary."""
import contextlib
from functools import lru_cache
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_tooling import good, encoded, write, tgz
from riseon import cli, sandbox


@lru_cache(maxsize=1)
def release_parser():
    # Archive cases use the same CLI grammar; rebuild it only once per test process.
    return cli.create_parser()


def release(files, folder):
    archive = folder / 'exact-final.tgz'
    archive.write_bytes(tgz({'package/' + p: v for p, v in files.items()}))
    output = io.StringIO()
    report, annotations = folder / 'report.json', folder / 'annotations.txt'
    with contextlib.redirect_stdout(output):
        args = release_parser().parse_args(['check', '--archive', str(archive), '--expected-name', 'com.riseon.fixture',
                          '--expected-version', '1.0.0', '--repository', 'riseongamestudio/Fixture',
                          '--release', '--json-output', str(report), '--annotations', str(annotations)])
        status = args.func(args)
    payload = json.loads(output.getvalue())
    assert json.loads(report.read_bytes()) == payload
    return status, payload, annotations.read_text(encoding='utf-8')


class ReleaseRegressions(unittest.TestCase):
    def test_r2_02_asmdef_schema(self):
        path = 'Runtime/RiseOn.Fixture.asmdef'
        with tempfile.TemporaryDirectory() as folder:
            for key in ['autoReferenced', 'allowUnsafeCode', 'overrideReferences', 'noEngineReferences']:
                for value in [None, 0, [], {}, 'false']:
                    files = good(); asm = json.loads(files[path]); asm[key] = value; files[path] = encoded(asm)
                    with self.subTest(key=key, value=value):
                        status, report, _ = release(files, Path(folder))
                        self.assertEqual(status, 3)
                        self.assertTrue(any(d['code'] == 'E_ASMDEF' and d['path'] == path for d in report['diagnostics']))
            for key in ['name', 'expression', 'define']:
                for value in [None, 7, [], {}]:
                    files = good(); asm = json.loads(files[path])
                    item = {'name': 'com.unity.mathematics', 'expression': '1.0.0', 'define': 'FIXTURE_SUPPORT_TEST'}
                    item[key] = value; asm['versionDefines'] = [item]; files[path] = encoded(asm)
                    with self.subTest(key=key, value=value):
                        self.assertEqual(release(files, Path(folder))[0], 3)
            files = good(); asm = json.loads(files[path])
            asm.update(autoReferenced=False, allowUnsafeCode=True, overrideReferences=False, noEngineReferences=False,
                       versionDefines=[{'name': 'com.unity.mathematics', 'expression': '', 'define': 'FIXTURE_SUPPORT_TEST'}])
            files[path] = encoded(asm)
            self.assertEqual(release(files, Path(folder))[0], 0)

    def test_r2_03_corrupt_deflate(self):
        raw = tgz({'package/' + p: v for p, v in good().items()})
        bad = raw[:10] + bytes([(raw[10] & ~6) | 6]) + raw[11:]
        with tempfile.TemporaryDirectory() as folder:
            archive = Path(folder, 'bad.tgz'); archive.write_bytes(bad)
            report = Path(folder, 'report.json'); annotations = Path(folder, 'annotations.txt')
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                status = cli.main(['check', '--archive', str(archive), '--json-output', str(report), '--annotations', str(annotations)])
            self.assertEqual(status, 3)
            payload = json.loads(output.getvalue())
            self.assertEqual(payload['diagnostics'][0]['code'], 'E_ARCHIVE')
            self.assertEqual(json.loads(report.read_bytes()), payload)
            self.assertIn('E_ARCHIVE', annotations.read_text(encoding="utf-8"))

    def test_r2_04_deep_json(self):
        deep = b'{"extra":' + b'[' * 1100 + b'0' + b']' * 1100 + b'}'
        with tempfile.TemporaryDirectory() as folder:
            for path, code in [('package.json', 'E_JSON'), ('riseon-pack.json', 'E_CONFIG'),
                               ('Runtime/RiseOn.Fixture.asmdef', 'E_JSON')]:
                files = good(); files[path] = deep
                if path == 'riseon-pack.json':
                    files[path + '.meta'] = b'guid: 123456789012345678901234567890ab\n'
                with self.subTest(path=path):
                    status, report, annotations = release(files, Path(folder))
                    self.assertEqual(status, 3)
                    self.assertTrue(any(d['code'] == code and d['path'] == path for d in report['diagnostics']))
                    self.assertIn(code, annotations)

    def test_r2_05_code_literals_and_real_links(self):
        snippets = ['```markdown\n[example](not-a-link.md)\n## Fake\n```\n',
                    '~~~~markdown\n[example](not-a-link.md)\n## Fake\n~~~~\n',
                    '`[example](not-a-link.md)`\n', '``[example](not-a-link.md) ` nested``\n',
                    '`## Fake`\n', '`literal\n[example](not-a-link.md)\n`\n',
                    '```markdown\n[example](not-a-link.md)\n````\n',
                    '~~~\n```\n[example](not-a-link.md)\n~~~\n']
        with tempfile.TemporaryDirectory() as folder:
            for snippet in snippets:
                files = good(); files['README.md'] += ('\n' + snippet + '\n## Real `code`\n[real](#real-code)\n## `Only`\n[only](#only)\n').encode()
                with self.subTest(snippet=snippet):
                    self.assertEqual(release(files, Path(folder))[0], 0)
                    files['README.md'] += b'[bad](#fake)\n[bad-file](missing.md)\n'
                    status, report, _ = release(files, Path(folder))
                    self.assertEqual(status, 3)
                    errors = [d for d in report['diagnostics'] if d['code'] == 'E_DOC_LINK']
                    self.assertEqual(len(errors), 2)
                    self.assertEqual(errors[-1]['line'], files['README.md'].decode().splitlines().index('[bad-file](missing.md)') + 1)
            for snippet in ['`unclosed\n\n[bad](missing.md)\n\nclosed`\n',
                            '`unclosed\n## Real\nclosed`\n[bad](missing.md)\n']:
                files = good(); files['README.md'] += snippet.encode()
                self.assertEqual(release(files, Path(folder))[0], 3)
            files = good(); files['README.md'] += b'\n```\n<a id="fake"></a>\n```\n[bad](#fake)\n'
            self.assertEqual(release(files, Path(folder))[0], 3)

    def test_r2_06_exact_odin_terms(self):
        path = 'Runtime/RiseOn.Fixture.asmdef'
        cases = [(['ODIN_INSPECTOR_4_1', '!ODIN_INSPECTOR_4_1_4'], True),
                 (['ODIN_INSPECTOR_4_1', '!XODIN_INSPECTOR_4_1'], True),
                 (['ODIN_INSPECTOR_4_1', '!ODIN_INSPECTOR_4_1_4 || FEATURE'], True),
                 (['ODIN_INSPECTOR_4_1', '! ODIN_INSPECTOR_4_1_4'], False),
                 (['ODIN_INSPECTOR_4_1', '!ODIN_INSPECTOR_4_1 || FEATURE'], False),
                 (['ODIN_INSPECTOR_4_1', '!ODIN_INSPECTOR_4_1'], False),
                 (['ODIN_INSPECTOR_4_1 || FEATURE'], False), (['ODIN_INSPECTOR_4_1'], True),
                 (['ODIN_INSPECTOR_4_1_4'], False), ([], False)]
        with tempfile.TemporaryDirectory() as folder:
            for constraints, valid in cases:
                files = good(); asm = json.loads(files[path]); asm['defineConstraints'] = constraints; files[path] = encoded(asm)
                with self.subTest(constraints=constraints):
                    status, report, _ = release(files, Path(folder))
                    self.assertEqual(status, 0 if valid else 3)
                    if not valid and '! ODIN_INSPECTOR_4_1_4' not in constraints:
                        self.assertIn('E_ODIN_GATE', {d['code'] for d in report['diagnostics']})


class SandboxPlatformRegressions(unittest.TestCase):
    def test_r2_01_constraints_by_context(self):
        cases = [(['UNITY_EDITOR'], ['Editor']), (['!UNITY_EDITOR'], ['Android', 'iOS']),
                 (['UNITY_ANDROID'], ['Android']), (['UNITY_IOS'], ['iOS']),
                 (['UNITY_EDITOR || FEATURE'], ['Editor', 'Android', 'iOS']),
                 (['UNITY_EDITOR', 'FEATURE'], ['Editor']),
                 (['!UNITY_EDITOR || FEATURE'], ['Editor', 'Android', 'iOS']),
                 (['UNITY_EDITOR || UNITY_ANDROID'], ['Editor', 'Android']),
                 (['!UNITY_EDITOR', '!UNITY_ANDROID'], ['iOS']),
                 (['!FEATURE'], ['Editor', 'Android', 'iOS'])]
        for constraints, applies in cases:
            inventory = [{'assemblies': [{'name': 'RiseOn.Fixture', 'defineConstraints': ['ODIN_INSPECTOR_4_1', *constraints]}]}]
            for target in ['Editor', 'Android', 'iOS']:
                with self.subTest(constraints=constraints, target=target):
                    self.assertEqual(bool(sandbox.required_assemblies(inventory, target)), target in applies)

    def test_r2_01_host_symbols_and_forced_editor_target(self):
        for host, suffix, build_target in [('win32', 'WIN', 'win64'), ('darwin', 'OSX', 'osxuniversal'), ('linux', 'LINUX', 'linux64')]:
            with patch.object(sandbox.sys, 'platform', host):
                self.assertEqual(sandbox.editor_target(), build_target)
                for symbol in ['UNITY_EDITOR_' + suffix, 'UNITY_STANDALONE', 'UNITY_STANDALONE_' + suffix]:
                    inventory = [{'assemblies': [{'name': 'RiseOn.Fixture', 'defineConstraints': [symbol]}]}]
                    for target in ['Editor', 'Android', 'iOS']:
                        self.assertEqual(bool(sandbox.required_assemblies(inventory, target)), target == 'Editor')

    def test_r2_01_consent_inventory_cli_and_missing_dll(self):
        inventory = [{'name': 'com.riseon.fixture', 'testAssemblies': [], 'assemblies': [{'name': 'RiseOn.Fixture'}]},
                     {'name': 'com.riseon.consent', 'assemblies': [
                         {'name': 'RiseOn.Consent'},
                         {'name': 'RiseOn.Consent.Platforms.Editor', 'defineConstraints': ['UNITY_EDITOR', 'ODIN_INSPECTOR_4_1']},
                         {'name': 'RiseOn.Consent.Platforms.Android', 'includePlatforms': ['Editor', 'Android']},
                         {'name': 'RiseOn.Consent.Platforms.IOS', 'includePlatforms': ['Editor', 'iOS']}]}]
        with tempfile.TemporaryDirectory() as folder:
            project = Path(folder)
            write(project, {'ProjectSettings/ProjectVersion.txt': ('m_EditorVersion: ' + sandbox.UNITY_VERSION + '\n').encode(),
                            'riseon-sandbox.json': encoded({'schemaVersion': 1, 'profile': 'odin', 'unity': 'Unity.exe', 'unityVersion': sandbox.UNITY_VERSION, 'packages': [{'name': 'com.riseon.fixture'}]})})
            (project / 'Assets/Editor').mkdir(parents=True)
            for target in ['Editor', 'Android', 'iOS']:
                expected = ['RiseOn.Fixture', 'RiseOn.Consent']
                if target == 'Editor':
                    expected += ['RiseOn.Consent.Platforms.Editor', 'RiseOn.Consent.Platforms.Android', 'RiseOn.Consent.Platforms.IOS']
                else:
                    expected += ['RiseOn.Consent.Platforms.' + ('IOS' if target == 'iOS' else target)]
                for missing in [None, *expected]:
                    def run(unity, project_path, steps, log, timeout, **options):
                        Path(log).write_bytes(b"Import completed successfully\n")
                        compile_step = next(step for step in steps if step["kind"] == "compile")
                        self.assertEqual(compile_step["target"], target)
                        self.assertEqual(set(compile_step["expectedAssemblies"]), set(expected))
                        (project / "batch-result.json").write_bytes(encoded({
                            "ok": True, "operations": [dict(step, ok=True) for step in steps],
                            "targets": [{"ok": True, "target": target,
                                         "assemblies": [name + ".dll" for name in expected if name != missing]}]}))
                        return 0
                    with patch.object(sandbox, 'resolved_inventory', return_value=inventory), patch.object(sandbox, 'prepare_batch'), patch.object(sandbox, 'batched_gate', side_effect=run), contextlib.redirect_stdout(io.StringIO()):
                        status = cli.main(['sandbox', 'check', '--project', str(project), '--targets', target, '--timeout', '10'])
                    self.assertEqual(status, 0 if missing is None else 7, (target, missing))


