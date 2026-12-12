"""Production Index and CLI imports in fresh interpreters with no path preload."""
import os
from pathlib import Path
import subprocess
import sys
import unittest

from tooling_test_support import guard_user_wide_state

ROOT = Path(__file__).resolve().parents[1]


class ValidatorImportTests(unittest.TestCase):
    def test_clean_root_and_cli_entrypoints_share_naming_gate(self):
        guard_user_wide_state(self)
        environment = dict(os.environ, GIT_TERMINAL_PROMPT='0', GCM_INTERACTIVE='Never', GIT_ASKPASS='')
        environment.pop('PYTHONPATH', None)
        environment.pop('PYTHONHOME', None)
        for mode, directory in (('root-validator', ROOT), ('index', ROOT), ('cli-import', ROOT / 'tools'),
                                ('cli-script', ROOT), ('rename-script', ROOT)):
            with self.subTest(mode=mode):
                result = subprocess.run([sys.executable, '-E', '-s', '-B', '-c', PROBE, mode],
                                        cwd=directory, env=environment, capture_output=True, timeout=30)
                self.assertEqual(result.returncode, 0, (result.stdout + result.stderr).decode('utf-8', errors='replace'))
                self.assertIn(('IMPORT_OK ' + mode).encode(), result.stdout)


PROBE = r'''
import importlib
import json
from pathlib import Path
import runpy
import sys

def offline(event, arguments):
    if event in ('socket.connect', 'socket.getaddrinfo', 'urllib.Request', 'http.client.connect'):
        raise AssertionError('Import smoke attempted network: ' + event)
sys.addaudithook(offline)
mode = sys.argv[1]
before = list(sys.path)
if mode in ('cli-script', 'rename-script'):
    script = Path('tools') / ('riseon/cli.py' if mode == 'cli-script' else 'rename/rename.py')
    sys.argv = [str(script), '--help']
    try:
        runpy.run_path(str(script), run_name='__main__')
    except SystemExit as error:
        assert error.code == 0, error.code
else:
    package = 'riseon' if mode == 'cli-import' else 'tools.riseon'
    if mode == 'index':
        entrypoint = importlib.import_module('index')
    validator = importlib.import_module(package + '.validate')
    assert sys.path == before, 'Import changed interpreter search path'
    naming = importlib.import_module('rename.rename' if mode == 'cli-import' else 'tools.rename.rename')
    assert validator.RENAME_MAPPING is naming.MAPPING
    assert validator.namespace_name is naming.namespace_name
    assert validator.sdk_name is naming.sdk_name
    assert validator.sdk_classes is naming.sdk_classes
    if mode == 'index':
        assert entrypoint.read_archive is validator.read_archive
        assert entrypoint.valid_dependencies is validator.valid_dependencies
    files = {'package.json': json.dumps({'name': 'com.riseon.notifications', 'version': '1.0.0'}).encode(),
             'Runtime/Entry.cs': b'public static class WrongSdk { public static object Boot { get; } }'}
    report = validator.validate_files(files, repository='riseongamestudio/Fixture', network=False)
    codes = {diagnostic.code for diagnostic in report.diagnostics}
    assert {'E_LEGACY_NAME', 'E_SDK_NAME'} <= codes, sorted(codes)
print('IMPORT_OK ' + mode)
'''
