"""Execute reusable lint against real consumer checkouts and workspace debris."""
import contextlib
import io
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest

import yaml

from test_tooling import good, write
from tooling_test_support import checkout_snapshot
from riseon.git_process import run_git
from riseon.validate import read_worktree


def git(root, *args):
    return run_git(*args, root=root, check=True, capture_output=True, timeout=60).stdout


def commit(root):
    git(root, '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
        'commit', '-qm', 'fixture')


class ReusableCheckoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory(prefix='riseon-ci-tooling-')
        cls.addClassCleanup(cls.folder.cleanup)
        cls.tooling = Path(cls.folder.name) / 'tooling'
        subject = Path(__file__).resolve().parents[1]
        # Commit the code under test, including edits when developing the fixture.
        paths = git(subject, 'ls-files', '--cached', '-z').decode().split('\0')
        write(cls.tooling, {p: (subject / p).read_bytes() for p in paths if p and (subject / p).is_file()})
        git(cls.tooling, 'init', '-q')
        git(cls.tooling, 'add', '.')
        commit(cls.tooling)
        cls.sha = git(cls.tooling, 'rev-parse', 'HEAD').decode().strip()
        cls.workflow = yaml.safe_load((subject / '.github/workflows/pack-lint.yml').read_bytes())
        cls.steps = cls.workflow['jobs']['lint']['steps']
        checkout = next(s for s in cls.steps if s.get('with', {}).get('repository') == 'riseongamestudio/upm')
        cls.checkout_path = checkout['with']['path']

    def clone_tooling(self, root, path):
        git(root, 'clone', '-q', '--no-hardlinks', str(self.tooling), str(root / path))

    def test_reusable_lint_commands_ignore_workspace_artifacts_root_and_monorepo(self):
        checks = [s for s in self.steps if 'cli.py check ' in s.get('run', '')]
        self.assertEqual(len(checks), 2)
        self.assertTrue(any('--ref HEAD' in s['run'] for s in checks))
        self.assertTrue(any('--worktree' in s['run'] for s in checks))
        verify = next(s for s in self.steps if 'TOOLING_DIGEST' in s.get('env', {}))
        script = verify['run'].split("python - <<'PY'\n", 1)[1].rsplit('\nPY', 1)[0]
        for folder in ('.', 'Core'):
            with self.subTest(folder=folder), tempfile.TemporaryDirectory(prefix='riseon-ci-consumer-') as temp:
                root, reports = Path(temp) / 'pack', Path(temp) / 'reports'
                reports.mkdir()
                files = good(folder)
                write(root, files)
                git(root, 'init', '-q')
                git(root, 'add', '.')
                commit(root)
                self.clone_tooling(root, self.checkout_path)
                self.clone_tooling(root, 'arbitrary-tools')
                prefix = '' if folder == '.' else folder + '/'
                self.clone_tooling(root, prefix + 'Runtime/nested-checkout')
                # None of these names or files are ignored by Git.
                write(root, {'arbitrary-cache/broken.cs': b'not canonical',
                             prefix + 'Runtime/temporary-build/broken.cs': b'not canonical',
                             prefix + 'Runtime/temporary-build/fixture.pass': b'fake credential',
                             prefix + 'Runtime/random-output.json': b'not a package asset'})
                before = checkout_snapshot(root)
                env = dict(os.environ, **verify['env'])
                env['TOOLING_SHA'] = self.sha
                result = subprocess.run([sys.executable, '-B', '-c', script], cwd=root, env=env,
                                        capture_output=True, timeout=60)
                self.assertEqual(result.returncode, 0, result.stderr.decode(errors='replace'))
                for step in checks:
                    args = shlex.split(step['run'])
                    args = [a.replace('$GITHUB_REPOSITORY', 'riseongamestudio/Fixture')
                            .replace('$RUNNER_TEMP', str(reports)) for a in args]
                    args[0:1] = [sys.executable, '-B']
                    result = subprocess.run(args, cwd=root, capture_output=True, timeout=60)
                    self.assertEqual(result.returncode, 0, result.stdout.decode(errors='replace') + result.stderr.decode(errors='replace'))
                    report = json.loads(Path(args[args.index('--json-output') + 1]).read_bytes())
                    self.assertTrue(report['ok'], report)
                    self.assertEqual([p['name'] for p in report['packages']], ['com.riseon.fixture'])
                self.assertEqual(read_worktree(root), files)
                if folder != '.':
                    self.assertEqual(read_worktree(root / folder),
                                     {p.removeprefix(prefix): v for p, v in files.items()})
                self.assertEqual(checkout_snapshot(root), before)

    def test_index_ownership_keeps_new_sources_current_bytes_ignored_names_and_deletions(self):
        for folder in ('.', 'Core'):
            with self.subTest(folder=folder), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                prefix = '' if folder == '.' else folder + '/'
                files = {'.gitignore': b'cache/\n', prefix + 'cache/owned.txt': b'owned',
                         prefix + '.upm/owned.txt': b'owned', prefix + 'Temp/owned.txt': b'owned',
                         prefix + 'old.txt': b'old', prefix + 'removed.txt': b'removed'}
                write(root, files)
                git(root, 'init', '-q')
                git(root, 'add', '-f', '.')
                commit(root)
                write(root, {prefix + 'new source ü.txt': b'new', prefix + 'scratch/cache.txt': b'debris'})
                self.assertEqual(read_worktree(root), files)
                git(root, 'add', prefix + 'new source ü.txt')
                (root / (prefix + 'new source ü.txt')).write_bytes(b'current unstaged bytes')
                (root / (prefix + 'old.txt')).write_bytes(b'changed')
                (root / (prefix + 'removed.txt')).unlink()
                expected = dict(files, **{prefix + 'new source ü.txt': b'current unstaged bytes',
                                         prefix + 'old.txt': b'changed'})
                expected.pop(prefix + 'removed.txt')
                self.assertEqual(read_worktree(root), expected)
                git(root, 'rm', prefix + 'old.txt', '-f')
                expected.pop(prefix + 'old.txt')
                self.assertEqual(read_worktree(root), expected)

    def test_staged_invalid_source_is_still_reported_by_worktree_cli(self):
        from riseon.cli import main
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            write(root, good())
            git(root, 'init', '-q')
            git(root, 'add', '.')
            write(root, {'Runtime/New.cs': b'bad C# bytes'})
            git(root, 'add', 'Runtime/New.cs')
            with contextlib.redirect_stdout(io.StringIO()) as output:
                code = main(['check', '--root', str(root), '--worktree', '--repository', 'riseongamestudio/Fixture'])
            self.assertEqual(code, 3)
            self.assertIn('E_CS_FORMAT', {d['code'] for d in json.loads(output.getvalue())['diagnostics']})

    def test_tracked_directory_is_not_silently_dropped(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            write(root, {'source.txt': b'source'})
            git(root, 'init', '-q')
            git(root, 'add', '.')
            (root / 'source.txt').unlink()
            (root / 'source.txt').mkdir()
            with self.assertRaisesRegex(ValueError, 'Non-regular'):
                read_worktree(root)
