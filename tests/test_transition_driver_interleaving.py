"""Offline no-Odin classification with interleaved C# driver failures."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import test_existing_consumer
from riseon import compiler_log, consumer, sandbox


PATH = 'Packages/com.riseon.fixture/Editor/Requirements/OdinInspector.cs'
EXPECTED = [{'namespace': 'RiseOn.Fixture', 'paths': [PATH]}]
GOOD = PATH + "(4,8): error CS1029: #error: 'RiseOn.Fixture needs Odin Inspector.'"
TUNDRA = '*** Tundra build failed (0.01 seconds), 1 items updated, 1 evaluated'
CACHE = 'Total cache size after purge 12, took 00:00:00.123'


class DriverInterleavingTests(unittest.TestCase):
    def test_summary_glued_driver_errors_are_not_expected_odin_failures(self):
        for summary in (TUNDRA, CACHE):
            for driver in ('error CS0006: Metadata file missing.dll could not be found',
                           'CSC : error CS2001: Source file missing.cs could not be found',
                           'csc.exe: error CS2012: Cannot open output assembly'):
                for separator in ('', ' ', '\t'):
                    with self.subTest(summary=summary, driver=driver, separator=separator):
                        text = GOOD + '\n' + summary + separator + driver
                        ok, errors = sandbox.no_odin_errors(text, EXPECTED, Path.cwd())
                        self.assertFalse(ok)
                        self.assertIn(driver, errors)

    def test_consumers_keep_exit_profile_and_service_classification(self):
        cases = [('tundra-requirement', 1, TUNDRA, '', 0),
                 ('service-noise', 1, TUNDRA, '\n[Licensing::Client] Error: pipe closed\nSystem.IO.IOException: Pipe is broken.', 0),
                 ('driver-interleaving', 1, TUNDRA, '\n' + TUNDRA + 'error CS0006: Missing metadata', 7),
                 ('cache-driver-interleaving', 1, TUNDRA, '\n' + CACHE + 'CSC : error CS2001: Missing source', 7),
                 ('located-interleaving', 1, TUNDRA, '\n' + TUNDRA + 'Assets/Broken.cs(2,3): error CS0246: Missing', 7),
                 ('unexpected-zero-exit', 0, TUNDRA, '', 7),
                 ('unexpected-exit', 2, TUNDRA, '', 7),
                 ('malformed-prefix', 1, TUNDRA.replace('0.01', 'NaN'), '', 7),
                 ('import-failure', 1, TUNDRA, '\nFailed to import Assets/broken.asset', 7)]
        for label, status, prefix, suffix, expected_exit in cases:
            with self.subTest(label=label), tempfile.TemporaryDirectory() as temp:
                args = test_existing_consumer.ExistingConsumerTests().fixture(Path(temp).resolve())
                args.profile = 'no-odin'
                (args.project / 'Assets/Plugins/Sirenix/Sirenix.OdinInspector.Attributes.dll').unlink()
                (args.project / 'ProjectSettings/ProjectSettings.asset').write_bytes(b'  scriptingDefineSymbols: {}\n')
                source = next((Path(temp) / 'external pack/Editor/Requirements').glob('OdinInspector.cs'))
                text = prefix + str(source) + GOOD[GOOD.index('(4,8)'):] + suffix

                def unity(exe, arguments, log, timeout):
                    log.write_bytes(text.encode('utf-8'))
                    return status

                with patch.object(consumer, 'run_unity', side_effect=unity) as run, \
                     patch.object(consumer, 'registry_bytes', return_value={}), \
                     contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(consumer.check(args), expected_exit)
                self.assertEqual(run.call_count, 1)
                report = json.loads((args.output / 'consumer.json').read_bytes())
                self.assertEqual(report['unityExitCode'], status)
                self.assertEqual(report['ok'], expected_exit == 0)

    def test_shared_diagnostic_api_preserves_service_and_documentation_noise(self):
        noise = '\n'.join(('Documentation mentions error CS0246: Missing type',
                           '[Licensing::Client] Error: IPC handshake failed',
                           'System.IO.IOException: Pipe is broken.',
                           'Unity.ILPP.Runner.ILPostProcessingRunner:PostProcess()'))
        self.assertEqual(compiler_log.errors(noise), [])
        self.assertEqual(compiler_log.errors(TUNDRA + 'error CS0006: Missing metadata'), [])
        self.assertTrue(sandbox.no_odin_errors(GOOD + '\n' + noise, EXPECTED, Path.cwd())[0])

    def test_sandbox_expected_failure_keeps_exit_and_termination_requirements(self):
        termination = 'Exiting without the bug reporter. Application will terminate with return code 1'
        cases = [('expected', 1, '\n' + termination, 0),
                 ('driver', 1, '\n' + TUNDRA + 'error CS0006: Missing metadata\n' + termination, 7),
                 ('missing-termination', 1, '', 7),
                 ('zero-exit', 0, '\n' + termination, 7),
                 ('other-exit', 2, '\n' + termination, 7),
                 ('import-failure', 1, '\nFailed to import Assets/broken.asset\n' + termination, 7)]
        for label, status, suffix, expected_exit in cases:
            with self.subTest(label=label), tempfile.TemporaryDirectory() as temp:
                project = Path(temp).resolve()
                (project / 'Assets/Editor').mkdir(parents=True)
                (project / 'ProjectSettings').mkdir()
                (project / 'ProjectSettings/ProjectVersion.txt').write_text(
                    'm_EditorVersion: ' + sandbox.UNITY_VERSION + '\n', encoding='utf-8')
                (project / 'riseon-sandbox.json').write_text(json.dumps({
                    'schemaVersion': 1, 'profile': 'no-odin', 'unity': str(project / 'Unity.exe'),
                    'unityVersion': sandbox.UNITY_VERSION}), encoding='utf-8')
                args = SimpleNamespace(project=project, targets='Editor', timeout=30)

                def unity(exe, arguments, log, timeout):
                    log.write_bytes((TUNDRA + GOOD + suffix).encode('utf-8'))
                    return status

                with patch.object(sandbox, 'run_unity', side_effect=unity) as run, \
                     patch.object(sandbox, 'resolved_inventory', return_value=[{'requirements': EXPECTED}]), \
                     contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(sandbox.check(args), expected_exit)
                self.assertEqual(run.call_count, 1)

    def test_driver_normalization_requires_exact_anchored_numeric_summary(self):
        driver = 'CSC : error CS2001: Missing source'
        malformed = [TUNDRA.replace('0.01', 'NaN'), TUNDRA.replace('1 items', '-1 items'),
                     TUNDRA.replace('1 evaluated', 'unknown evaluated'),
                     TUNDRA.replace('failed', 'succeeded'), 'Untrusted: ' + TUNDRA,
                     CACHE.replace('00:00:00.123', 'invalid'), CACHE.replace('12,', '-1,')]
        for summary in malformed:
            with self.subTest(summary=summary):
                raw = summary + driver
                self.assertEqual(list(compiler_log.diagnostic_lines(raw)), [raw])


if __name__ == '__main__':
    unittest.main()
