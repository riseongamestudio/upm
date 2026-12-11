"""Reproductions for G01-R01 through G01-R12."""
import contextlib
import io
import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

from test_tooling import good, encoded, write, tgz, codes
from riseon import cli, config, sandbox
from riseon.validate import Registry, Report, validate_files


def call_cli(files, *arguments):
    output = io.StringIO()
    with patch('riseon.cli.read_worktree', return_value=files), contextlib.redirect_stdout(output):
        status = cli.main(['check', '--repository', 'riseongamestudio/Fixture', *arguments])
    return status, json.loads(output.getvalue())


class ValidatorRegressions(unittest.TestCase):
    def test_r13_namespace_root_is_derived_for_new_package_ids(self):
        invalid = good(name="com.riseon.other", namespace="RiseOn.Wrong")
        self.assertIn("E_NAMESPACE", codes(invalid))
        valid = good(name="com.riseon.analytics.appsflyer", namespace="RiseOn.Analytics.AppsFlyer")
        self.assertNotIn("E_NAMESPACE", codes(valid))

    def test_r04_newlines_pending_version_and_date(self):
        for newline in ['\n', '\r\n']:
            for heading, release, valid in [('Unreleased', False, True), ('Unreleased', True, False),
                                          ('1.0.0] - Chưa phát hành', False, True),
                                          ('1.0.0] - Chưa phát hành', True, False),
                                          ('1.0.0] - 2026-12-02', True, True),
                                          ('1.0.0] - 2026-02-30', True, False)]:
                files = good()
                label = '## [' + heading + (']' if ']' not in heading else '')
                files['CHANGELOG.md'] = (label + '\n\n- Change\n').replace('\n', newline).encode()
                raw = files['CHANGELOG.md']
                with self.subTest(newline=newline, heading=heading, release=release):
                    self.assertEqual('E_CHANGELOG' not in codes(files, release=release), valid)
                    self.assertEqual(files['CHANGELOG.md'], raw)
            self.assertNotIn('E_CHANGELOG', codes({**good(), 'CHANGELOG.md': good()['CHANGELOG.md'].replace(b'\n', newline.encode())}, release=True))

    def test_r05_invalid_asmdef_types_through_cli(self):
        for value in [None, 3, [], {}]:
            for path, key, replacement in [
                ('Runtime/RiseOn.Fixture.asmdef', 'versionDefines', [{'define': value}]),
                ('Runtime/RiseOn.Fixture.asmdef', 'versionDefines', [value]),
                ('Editor/Requirements/RiseOn.Fixture.Requirements.asmdef', 'name', value),
                ('Runtime/RiseOn.Fixture.asmdef', 'includePlatforms', value),
                ('Runtime/RiseOn.Fixture.asmdef', 'references', value),
            ]:
                if key in ("includePlatforms", "references") and value == []:
                    continue
                files = good(); asm = json.loads(files[path]); asm[key] = replacement; files[path] = encoded(asm)
                with self.subTest(value=value, path=path, key=key):
                    status, report = call_cli(files)
                    self.assertEqual(status, 3)
                    self.assertTrue(any(x['code'] == 'E_ASMDEF' for x in report['diagnostics']))
            files = good(); files['riseon-pack.json'] = encoded({'schemaVersion': 1, 'repository': 'riseongamestudio/Fixture', 'packages': value})
            self.assertIn('E_CONFIG', {x['code'] for x in call_cli(files)[1]['diagnostics']})

    def test_r06_truncated_gzip_cli(self):
        raw = tgz({'package/' + p: v for p, v in good().items()})
        with tempfile.TemporaryDirectory() as folder:
            archive = Path(folder, 'truncated.tgz')
            for data in [raw[:1], raw[:8], raw[:len(raw)//2], raw[:-8]]:
                archive.write_bytes(data)
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    status = cli.main(['check', '--archive', str(archive)])
                self.assertEqual(status, 3)
                self.assertEqual(json.loads(output.getvalue())['diagnostics'][0]['code'], 'E_ARCHIVE')

    def test_r07_archive_uses_paired_tooling_meta_exemption(self):
        for path in ['tools/launcher.py', 'riseon-pack.json', 'riseon-tooling.json', 'CONTRIBUTING.md']:
            files = good(); files[path] = b'{}'
            if path == 'riseon-pack.json':
                files[path] = encoded({'schemaVersion': 1, 'repository': 'riseongamestudio/Fixture', 'packages': [{'path': '.', 'name': 'com.riseon.fixture', 'namespace': 'RiseOn.Fixture'}]})
            self.assertNotIn('E_META', codes(files, source='anything.tgz', source_kind='ref'))
            self.assertNotIn('E_META', codes(files, source='not-an-extension', source_kind='archive', release=True))
        # Exported tooling uses the same optional paired metadata policy as source.
        files = good(); files['CONTRIBUTING.md'] = b'# Contribution'; files['CONTRIBUTING.md.meta'] = b'guid: 123456789012345678901234567890ab\n'
        self.assertNotIn('E_META', codes(files, source_kind='archive'))
        raw = tgz({'package/' + p: v for p, v in {**good(), 'tools/launcher.py': b'x'}.items()})
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'final.tgz'); path.write_bytes(raw)
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                status = cli.main(['check', '--archive', str(path), '--release', '--repository', 'riseongamestudio/Fixture', '--expected-name', 'com.riseon.fixture', '--expected-version', '1.0.0'])
            self.assertEqual(status, 0)
            self.assertNotIn('E_META', {x['code'] for x in json.loads(output.getvalue())['diagnostics']})

    def test_r08_authoritative_repository_in_both_workflow_commands(self):
        files = good(); files['riseon-pack.json'] = encoded({'schemaVersion': 1, 'repository': 'riseongamestudio/Fixture', 'packages': [{'path': '.', 'name': 'com.riseon.fixture', 'namespace': 'RiseOn.Fixture'}]})
        report = validate_files(files, repository='riseongamestudio/Other')
        self.assertTrue({'E_CONFIG', 'E_REPOSITORY', 'E_DOC_URL'}.issubset({x.code for x in report.diagnostics}))
        workflow = (Path(__file__).resolve().parents[1] / '.github/workflows/pack-lint.yml').read_text(encoding='utf-8')
        commands = [line for line in workflow.splitlines() if 'run: python .upm/tools/riseon/cli.py check' in line]
        self.assertEqual(len(commands), 2)
        self.assertTrue(all('--repository "$GITHUB_REPOSITORY"' in line for line in commands))

    def test_r09_non_json_constants_nested(self):
        for token in ['NaN', 'Infinity', '-Infinity']:
            for path, expected in [('package.json', 'E_JSON'), ('riseon-pack.json', 'E_CONFIG'), ('Runtime/RiseOn.Fixture.asmdef', 'E_JSON')]:
                files = good(); files[path] = b'{"author":{"name":' + token.encode() + b'}}'
                self.assertIn(expected, {x['code'] for x in call_cli(files)[1]['diagnostics']})

    def test_r10_module_contract(self):
        calls = []
        for name, version, valid in [('com.unity.modules.androidjni', '1.0.0', True), ('com.unity.modules.doesnotexist', '1.0.0', False), ('com.unity.modules.audio', '2.0.0', False)]:
            report = Report('fixture'); Registry(fetch=lambda url: calls.append(url), sleep=lambda _: None).check({name: version}, report, 'package.json')
            self.assertEqual(report.exit_code == 0, valid)
        self.assertEqual(calls, [])
        self.assertIn('com.unity.modules.audio', config.UNITY_MODULES)

    def test_r11_reports_outside_package_allow_repeated_lint(self):
        with tempfile.TemporaryDirectory() as folder:
            package = Path(folder, "pack"); reports = Path(folder, "reports")
            reports.mkdir(); files = good(); write(package, files)
            for _ in range(2):
                with contextlib.redirect_stdout(io.StringIO()):
                    status = cli.main(["check", "--root", str(package), "--repository", "riseongamestudio/Fixture",
                                       "--json-output", str(reports / "worktree.json"), "--annotations", str(reports / "worktree.annotations")])
                self.assertEqual(status, 0)
            self.assertEqual({p.relative_to(package).as_posix(): p.read_bytes() for p in package.rglob("*") if p.is_file()}, files)

    def test_r12_directory_links_root_and_mono(self):
        for folder in ['.', 'Core']:
            prefix = '' if folder == '.' else folder + '/'
            files = good(folder)
            files[prefix + 'README.md'] += b'\n[runtime](Runtime/)\n[requirements](Editor/Requirements)\n[parent](./)\n[folder fragment](Runtime/#ignored)'
            self.assertNotIn('E_DOC_LINK', codes(files))
            files[prefix + 'Runtime/README.md'] = b'# Runtime\n[parent](../)\n[source](Fixture.cs)'
            files[prefix + 'Runtime/README.md.meta'] = b'guid: 123456789012345678901234567890ab\n'
            self.assertNotIn('E_DOC_LINK', codes(files))
            files[prefix + 'README.md'] += b'\n[missing](Missing/)'
            self.assertIn('E_DOC_LINK', codes(files))


class SandboxRegressions(unittest.TestCase):
    def inventory(self, project):
        packages = [('com.riseon.fixture', 'RiseOn.Fixture', 'LocalPackages/com.riseon.fixture', 'local'),
                    ('com.riseon.parent', 'RiseOn.Parent', 'Library/PackageCache/com.riseon.parent@abc', 'registry'),
                    ('com.riseon.child', 'RiseOn.Child', 'Library/PackageCache/com.riseon.child@def', 'registry')]
        lock = {}
        for name, namespace, rel, source in packages:
            write(project / rel, good(name=name, namespace=namespace))
            lock[name] = {'source': source, 'version': 'file:../LocalPackages/' + name if source == 'local' else '1.0.0', 'dependencies': {}}
        lock['com.riseon.fixture']['dependencies'] = {'com.riseon.parent': '1.0.0'}
        lock['com.riseon.parent']['dependencies'] = {'com.riseon.child': '1.0.0'}
        write(project, {'Packages/packages-lock.json': encoded({'dependencies': lock}), 'riseon-sandbox.json': encoded({'schemaVersion': 1, 'profile': 'odin', 'unity': 'Unity.exe', 'packages': [{'name': 'com.riseon.fixture'}]})})
        return sandbox.resolved_inventory(project, {'packages': [{'name': 'com.riseon.fixture'}]})

    def test_r02_registry_transitive_requirements_and_paths(self):
        with tempfile.TemporaryDirectory() as folder:
            project = Path(folder); inventory = self.inventory(project)
            expected = [r for x in inventory for r in x['requirements']]
            lines = [r['paths'][1] + "(2,8): error CS1029: #error: '" + r['namespace'] + " needs Odin Inspector.'" for r in expected]
            self.assertEqual(len(expected), 3)
            self.assertTrue(sandbox.no_odin_errors('\n'.join(lines), expected, project)[0])
            self.assertFalse(sandbox.no_odin_errors('\n'.join(lines[:-1]), expected, project)[0])
            self.assertFalse(sandbox.no_odin_errors('\n'.join(lines) + '\nOther/Editor/Requirements/OdinInspector.cs(2,8): error CS1029: RiseOn.Child needs Odin Inspector', expected, project)[0])

    def test_r03_non_compiler_logs_do_not_become_compiler_diagnostics(self):
        expected = [{'namespace': 'RiseOn.Fixture', 'paths': ['Packages/com.riseon.fixture/Editor/Requirements/OdinInspector.cs']}]
        line = expected[0]['paths'][0] + '(2,8): error CS1029: RiseOn.Fixture needs Odin Inspector'
        for extra in ['error: assembly Foo has incompatible references', 'Fatal Error: license system failed', '[Package Manager] Error resolving packages', 'Importer failed: source', 'Unhandled Exception: broken', 'Aborting batchmode due to failure']:
            self.assertEqual(sandbox.no_odin_errors(line + '\n' + extra, expected, Path.cwd()), (True, [line]), extra)
        warning = '[Licensing::Module] Error: Access token is unavailable; failed to update'
        self.assertEqual(sandbox.no_odin_errors(line + '\n' + warning, expected, Path.cwd()), (True, [line]))
        self.assertTrue(sandbox.no_odin_errors(line + '\n' + warning + '\n[Licensing::Client] Successfully updated license, isAsync: True', expected, Path.cwd())[0])

    def test_r03_requires_compiler_exit_and_termination(self):
        with tempfile.TemporaryDirectory() as folder:
            project = Path(folder); inventory = self.inventory(project)
            state = json.loads((project / "riseon-sandbox.json").read_bytes()); state["profile"] = "no-odin"
            (project / "riseon-sandbox.json").write_bytes(encoded(state)); (project / "Assets/Editor").mkdir(parents=True)
            expected = [r for x in inventory for r in x["requirements"]]
            lines = [r["paths"][1] + "(2,8): error CS1029: " + r["namespace"] + " needs Odin Inspector" for r in expected]
            for status, terminated in [(1, True), (0, True), (2, True), (-9, True), (1, False)]:
                text = "\n".join(lines) + ("\nExiting without the bug reporter. Application will terminate with return code 1" if terminated else "")
                (project / "no-odin.log").write_bytes(text.encode())
                with patch.object(sandbox, "run_unity", return_value=status), contextlib.redirect_stdout(io.StringIO()):
                    result = sandbox.check(SimpleNamespace(project=project, targets="Editor", timeout=10))
                self.assertEqual(result, 0 if status == 1 and terminated else 7)

    def test_r01_missing_base_or_platform_dll_fails_each_target(self):
        with tempfile.TemporaryDirectory() as folder:
            project = Path(folder); self.inventory(project)
            (project / 'Assets/Editor').mkdir(parents=True)
            inventory = [{'name': 'com.riseon.fixture', 'assemblies': [{'name': 'RiseOn.Fixture'}, {'name': 'RiseOn.Fixture.Android', 'includePlatforms': ['Editor', 'Android']}, {'name': 'RiseOn.Fixture.IOS', 'includePlatforms': ['Editor', 'iOS']}]}]
            for target in ['Editor', 'Android', 'iOS']:
                required = sandbox.required_assemblies(inventory, target)
                for missing in required + [None]:
                    actual = [name + ('.dll' if target != 'Editor' else '') for name in required if name != missing] + ['Unity.Mathematics.dll']
                    def run(unity, arguments, log, timeout):
                        Path(log).write_bytes(b"Import completed successfully\n")
                        if '-riseonResult' in arguments:
                            Path(arguments[arguments.index('-riseonResult') + 1]).write_bytes(encoded({'ok': True, 'target': target, 'assemblies': actual}))
                        return 0
                    with patch.object(sandbox, 'resolved_inventory', return_value=inventory), patch.object(sandbox, 'run_unity', side_effect=run), contextlib.redirect_stdout(io.StringIO()):
                        status = sandbox.check(SimpleNamespace(project=project, targets=target, timeout=10))
                    self.assertEqual(status, 0 if missing is None else 7, (target, missing))


if __name__ == '__main__':
    unittest.main()
