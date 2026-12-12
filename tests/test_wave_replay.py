"""Release replay keeps current owner content and reviewed caller metadata."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import test_tooling_pin
from tooling_test_support import guard_user_wide_state
from rename import rename
from riseon import wave_replay


class WaveReplayTests(unittest.TestCase):
    def test_exact_reviewed_documentation_keeps_advanced_owner_and_frozen_contract(self):
        guard_user_wide_state(self)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            def git(*args):
                return wave_replay.git(root, *args)
            def write(path, text):
                target = root / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(text, encoding='utf-8')
            git('init', '-b', 'main')
            git('config', '--local', 'user.name', 'Replay fixture')
            git('config', '--local', 'user.email', 'fixture@example.invalid')
            write('Core/README.md', 'Owner introduction\n\nOld placement\n\nOwner tail\n')
            write('Runtime.cs', 'original owner code')
            git('add', '-A'); git('commit', '-qm', '~Base')
            git('switch', '-c', 'reviewed-docs')
            write('Core/README.md', 'Owner introduction\n\nReviewed Requirements placement\n\nOwner tail\n')
            git('add', '-A'); git('commit', '-qm', '~Reviewed docs')
            reviewed = git('rev-parse', 'HEAD')
            git('switch', 'main')
            git('switch', '-c', 'wave')
            write('CONTRIBUTING.md', 'Reviewed tooling rules')
            git('add', '-A'); git('commit', '-qm', '~Wave tooling')
            wave = git('rev-parse', 'HEAD')
            git('switch', 'main')
            write('Core/README.md', 'Current owner introduction\n\nOld placement\n\nOwner tail\n')
            write('Runtime.cs', 'advanced owner code')
            git('add', '-A'); git('commit', '-qm', '~Owner advances')
            wave_replay.merge_wave(root, wave, frozen=True, message='~Replay', read_tree=rename.read_tree)
            before = git('rev-parse', 'HEAD')
            with patch.dict(wave_replay.REVIEWED_DOCUMENTATION,
                            {'Analytics': (reviewed, 'Core/README.md')}, clear=True):
                result = wave_replay.merge_reviewed_documentation(root, 'Analytics', message='~Owner docs')
            self.assertEqual(result['before'], before)
            self.assertEqual(git('rev-parse', 'HEAD^2'), reviewed)
            self.assertEqual((root / 'Core/README.md').read_text(encoding='utf-8'),
                             'Current owner introduction\n\nReviewed Requirements placement\n\nOwner tail\n')
            self.assertEqual((root / 'Runtime.cs').read_text(encoding='utf-8'), 'advanced owner code')
            self.assertEqual((root / 'CONTRIBUTING.md').read_text(encoding='utf-8'), 'Reviewed tooling rules')
            git('switch', 'wave')
            write('Core/README.md', 'Unreviewed Markdown content')
            git('add', '-A'); git('commit', '-qm', '~Forbidden Markdown')
            bad = git('rev-parse', 'HEAD')
            git('switch', 'main')
            with self.assertRaisesRegex(ValueError, 'Frozen wave contains package content'):
                wave_replay.merge_wave(root, bad, frozen=True, message='~Must stop', read_tree=rename.read_tree)
            git('switch', 'reviewed-docs')
            write('Runtime.cs', 'unrelated edit')
            git('add', '-A'); git('commit', '-qm', '~Contaminated documentation input')
            bad = git('rev-parse', 'HEAD')
            git('switch', 'main')
            with patch.dict(wave_replay.REVIEWED_DOCUMENTATION,
                            {'Analytics': (bad, 'Core/README.md')}, clear=True):
                with self.assertRaisesRegex(ValueError, 'unexpected paths'):
                    wave_replay.merge_reviewed_documentation(root, 'Analytics', message='~Must stop')

    def test_advanced_frozen_main_keeps_content_and_receives_wave_tooling(self):
        guard_user_wide_state(self)
        fixture = test_tooling_pin.ToolingPinTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            def git(*args):
                return wave_replay.git(root, *args)
            def write(path, raw):
                target = root / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(raw)
            git('init', '-b', 'main')
            git('config', '--local', 'user.name', 'Replay fixture')
            git('config', '--local', 'user.email', 'fixture@example.invalid')
            old = 'b' * 40
            write('package.json', b'{"name":"com.riseon.analytics","version":"1.0.0"}\n')
            write('Runtime.cs', b'original owner code')
            write('riseon-tooling.json', json.dumps(dict(fixture.manifest, commit=old)).encode())
            write('tools/riseon.py', b'old launcher')
            write('CONTRIBUTING.md', ('Rules https://github.com/riseongamestudio/upm/blob/' + old + '/CONTRIBUTING.md\n').encode())
            for kind in ('lint', 'release'):
                write('.github/workflows/' + kind + '.yml', (
                    f'uses: riseongamestudio/upm/.github/workflows/pack-{kind}.yml@{old}\n'
                    f'with:\n  tooling-sha: {old}\n\n# Owner jobs\n').encode())
            git('add', '-A'); git('commit', '-qm', '~Base')
            git('switch', '-c', 'wave')
            write('riseon-tooling.json', json.dumps(fixture.manifest).encode())
            write('tools/riseon.py', fixture.files['tools/riseon.py'])
            for path in ['CONTRIBUTING.md', '.github/workflows/lint.yml', '.github/workflows/release.yml']:
                write(path, (root / path).read_bytes().replace(old.encode(), fixture.sha.encode()))
            git('add', '-A'); git('commit', '-qm', '~Reviewed tooling')
            wave = git('rev-parse', 'HEAD')
            git('switch', 'main')
            write('Runtime.cs', b'advanced owner code')
            write('package.json', b'{"name":"com.riseon.analytics","version":"2.1.0"}\n')
            with (root / '.github/workflows/lint.yml').open('ab') as stream:
                stream.write(b'\n# New owner job on current main\n')
            git('add', '-A'); git('commit', '-qm', '~Owner release')
            head = git('rev-parse', 'HEAD')
            wave_replay.merge_wave(root, wave, frozen=True, message='~Replay', read_tree=rename.read_tree)
            files = rename.read_tree(root, 'HEAD')
            self.assertEqual(files['Runtime.cs'], b'advanced owner code')
            self.assertIn(b'2.1.0', files['package.json'])
            self.assertIn(b'New owner job', files['.github/workflows/lint.yml'])
            self.assertEqual(git('rev-parse', 'HEAD^1'), head)
            self.assertEqual(git('rev-parse', 'HEAD^2'), wave)
            self.assertTrue(wave_replay.verify_tooling(files, fixture.manifest, fixture.files)['ok'])
            for path in ['riseon-tooling.json', '.github/workflows/lint.yml', 'CONTRIBUTING.md']:
                broken = dict(files)
                broken[path] = broken[path].replace(fixture.sha.encode(), old.encode())
                with self.subTest(stale=path), self.assertRaises(ValueError):
                    wave_replay.verify_tooling(broken, fixture.manifest, fixture.files)
            git('switch', 'wave')
            write('Runtime.cs', b'forbidden stale package edit')
            git('add', '-A'); git('commit', '-qm', '~Forbidden content')
            bad = git('rev-parse', 'HEAD')
            git('switch', 'main')
            with self.assertRaisesRegex(ValueError, 'Frozen wave contains package content'):
                wave_replay.merge_wave(root, bad, frozen=True, message='~Must stop', read_tree=rename.read_tree)
