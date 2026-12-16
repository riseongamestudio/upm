"""Offline translator boundaries. Execute generated checkout code with Git doubles."""
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(os.environ.get('NATIVE_TEST_CANDIDATE', Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(ROOT / 'tools'))
from riseon import prepush, workflows

PIN = '14d0aa3bc266a1fda01dc42425130c898ed40f89'
OPTIONS = dict(repository='riseongamestudio/PackageTemplate', ref=PIN,
               path='.fixtures/PackageTemplate', **{'persist-credentials': False})
CONTEXT = {'runner.os': 'Windows', 'github.sha': 'a' * 40, 'inputs.tooling-sha': 'b' * 40}
CASES = []

def plan(options=None, extra=()):
    step = {'uses': 'actions/checkout@v4', 'with': dict(OPTIONS if options is None else options)}
    job = {'steps': [step, *extra, {'run': 'python tools/test_fixtures.py'}]}
    return prepush.commands_for({}, job, CONTEXT)

class NestedCheckoutTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='checkout-boundary-')
        self.addCleanup(self.temp.cleanup)
        # macOS temporary paths can enter through /var and resolve under /private/var.
        self.root = Path(self.temp.name).resolve(strict=True)
        self.old_cwd = Path.cwd()
        os.chdir(self.root)
        self.addCleanup(os.chdir, self.old_cwd)

    def execute(self, source=None, pin=PIN):
        source = source or plan()[0]['run']
        with patch.object(subprocess, 'run') as run, patch.object(subprocess, 'check_output', return_value=pin) as head:
            exec(compile(source, '<translated-support-checkout>', 'exec'), {})
        return run, head

    def reject_disk(self, label):
        with patch.object(subprocess, 'run') as run, patch.object(subprocess, 'check_output') as head:
            with self.assertRaises((ValueError, OSError)):
                exec(compile(plan()[0]['run'], '<translated-support-checkout>', 'exec'), {})
            run.assert_not_called()
            head.assert_not_called()
        CASES.append(label)

    def test_nested_and_existing_safe_parent_keep_exact_checkout_contract(self):
        for existing in (False, True):
            with self.subTest(existing_parent=existing):
                if existing:
                    (self.root / '.fixtures').mkdir(exist_ok=True)
                with patch.dict(os.environ, {'GIT_CONFIG_COUNT': '1', 'GIT_CONFIG_KEY_0': 'x',
                                             'GIT_CONFIG_VALUE_0': 'x'}):
                    run, head = self.execute()
                calls = run.call_args_list
                self.assertEqual(calls[0].args[0], ['git', 'clone', '--no-checkout',
                    'git@github-riseon:riseongamestudio/PackageTemplate.git', '.fixtures/PackageTemplate'])
                self.assertEqual(calls[1].args[0], ['git', '-C', '.fixtures/PackageTemplate', 'checkout', '--detach', PIN])
                self.assertEqual(head.call_args.args[0], ['git', '-C', '.fixtures/PackageTemplate', 'rev-parse', 'HEAD'])
                for call in [*calls, head.call_args]:
                    env = call.kwargs['env']
                    self.assertEqual((env['GIT_TERMINAL_PROMPT'], env['GCM_INTERACTIVE'], env['GIT_ASKPASS']), ('0', 'Never', ''))
                    self.assertFalse(any(k == 'GIT_CONFIG_COUNT' or k.startswith(('GIT_CONFIG_KEY_', 'GIT_CONFIG_VALUE_')) for k in env))
                self.assertTrue((self.root / '.fixtures').is_dir())
                CASES.append('positive-parent-existing-' + str(existing))

    def test_original_flat_checkout_remains_compatible(self):
        opts = dict(OPTIONS, path='.ci-utils', repository='riseongamestudio/Utils', **{'sparse-checkout': 'tools'})
        run, _ = self.execute(plan(opts)[0]['run'])
        self.assertEqual(run.call_args_list[0].args[0][-1], '.ci-utils')
        CASES.append('legacy-flat-with-sparse-inputs')

    def test_multiple_missing_parents_are_created_and_middle_links_rejected(self):
        opts = dict(OPTIONS, path='fixtures/deep/PackageTemplate')
        source = plan(opts)[0]['run']
        self.execute(source)
        self.assertTrue((self.root / 'fixtures/deep').is_dir())
        (self.root / 'fixtures/deep').rmdir()
        target = self.root / 'sentinel'
        target.mkdir()
        link = self.root / 'fixtures/deep'
        kind = self.make_directory_link(target, link)
        with patch.object(subprocess, 'run') as run, patch.object(subprocess, 'check_output') as head:
            with self.assertRaises(ValueError):
                exec(source, {})
            run.assert_not_called()
            head.assert_not_called()
        link.rmdir() if kind == 'junction' else link.unlink()
        self.assertEqual(list(target.iterdir()), [])
        CASES.append('multi-level-parent-and-middle-' + kind)

    def test_unsafe_lexical_paths_fail_during_planning(self):
        paths = ['', '.', '..', '/', '/tmp/x', '../outside', 'a/../x', './x', 'a/./x',
                 'a//x', 'a/', '//host/share', 'C:/outside', 'C:outside', r'C:\outside',
                 r'..\outside', r'a\x', 'a:x', 'a/x:stream', 'a/%2e%2e/x', 'a/.. /x',
                 'a/x.', 'a/x ', 'a\nx', 'a\x00x', 'a/$x', 'a/${{ github.sha }}',
                 '.git', '.GIT/x', 'a/.git/x', '.upm', '.UPM/x', 'a/.upm/x',
                 'CON', 'a/NUL', 'COM1/x', 'a/Lpt9', 'a/\\?/C:/x', 'a/\u2215x',
                 None, 42, True, ['a', 'b']]
        for value in paths:
            with self.subTest(path=value):
                with self.assertRaises(workflows.WorkflowError):
                    plan(dict(OPTIONS, path=value))
                CASES.append('lexical:' + repr(value))
        self.assertEqual(list(self.root.iterdir()), [])

    def test_pins_credentials_options_and_action_guards_stay_closed(self):
        mutations = [dict(ref='main'), dict(ref='a' * 39), dict(ref='A' * 40),
                     {'persist-credentials': True}, {'persist-credentials': 'true'},
                     {'persist-credentials': None}, dict(repository='https://example/x'),
                     dict(repository='org/repo/extra'), dict(submodules=True), dict(lfs=True),
                     {'fetch-depth': 0}, dict(unknown='value')]
        for mutation in mutations:
            with self.subTest(mutation=mutation):
                with self.assertRaises(workflows.WorkflowError):
                    plan(dict(OPTIONS, **mutation))
                CASES.append('option:' + repr(mutation))
        for action in ('vendor/action@v1', 'actions/checkout@' + '0' * 40):
            with self.assertRaises(workflows.WorkflowError):
                prepush.commands_for({}, {'steps': [{'uses': action}, {'run': 'python verify.py'}]}, CONTEXT)
        for ref in ('main', 'c' * 40):
            with self.assertRaises(workflows.WorkflowError):
                prepush.commands_for({}, {'steps': [{'uses': 'actions/checkout@v4', 'with': {'ref': ref}},
                    {'run': 'python verify.py'}]}, CONTEXT)
        with self.assertRaises(workflows.WorkflowError):
            prepush.commands_for({}, {'steps': [{'run': 'git push origin main'}]}, CONTEXT)
        commands = plan(extra=[{'run': 'python verify.py', 'env': {'GH_TOKEN': 'fixture', 'GITHUB_TOKEN': 'fixture', 'UPM_INDEX_TOKEN': 'fixture', 'KEEP': '1'}}])
        self.assertEqual(commands[1]['env'], {'KEEP': '1'})
        CASES.append('action-ref-publishing-and-token-guards')

    def test_planned_checkout_collisions_rejected_with_portable_casefold(self):
        for target in ('.fixtures/PackageTemplate', '.FIXTURES/packagetemplate', '.fixtures',
                       '.fixtures/PackageTemplate/child'):
            for first, second in ((OPTIONS['path'], target), (target, OPTIONS['path'])):
                with self.subTest(first=first, second=second):
                    extra = [{'uses': 'actions/checkout@v4', 'with': dict(OPTIONS, path=second)}]
                    with self.assertRaises(workflows.WorkflowError):
                        plan(dict(OPTIONS, path=first), extra)
                    CASES.append('overlap:' + first + ':' + second)
        self.assertEqual(len(plan(extra=[{'uses': 'actions/checkout@v4', 'with': dict(OPTIONS, path='.fixtures/Other')} ])), 3)

    def test_existing_destination_file_or_directory_is_never_reused(self):
        parent = self.root / '.fixtures'
        parent.mkdir()
        target = parent / 'PackageTemplate'
        target.write_bytes(b'preserve-file')
        self.reject_disk('collision-file')
        self.assertEqual(target.read_bytes(), b'preserve-file')
        target.unlink()
        target.mkdir()
        self.reject_disk('collision-empty-directory')
        marker = target / 'keep'
        marker.write_bytes(b'preserve-directory')
        self.reject_disk('collision-nonempty-directory')
        self.assertEqual(marker.read_bytes(), b'preserve-directory')

    def test_parent_file_is_rejected_before_git(self):
        parent = self.root / '.fixtures'
        parent.write_bytes(b'keep')
        self.reject_disk('parent-file')
        self.assertEqual(parent.read_bytes(), b'keep')

    def make_directory_link(self, target, link):
        try:
            link.symlink_to(target, target_is_directory=True)
            return 'symlink'
        except OSError:
            if sys.platform != 'win32':
                raise
            import _winapi
            _winapi.CreateJunction(str(target), str(link))
            return 'junction'

    def test_real_parent_and_destination_links_do_not_reach_git(self):
        target = self.root / 'outside-sentinel'
        target.mkdir()
        marker = target / 'keep'
        marker.write_bytes(b'unchanged')
        parent = self.root / '.fixtures'
        kind = self.make_directory_link(target, parent)
        self.reject_disk('actual-parent-' + kind)
        parent.rmdir() if kind == 'junction' else parent.unlink()
        parent.mkdir()
        leaf = parent / 'PackageTemplate'
        kind = self.make_directory_link(target, leaf)
        self.reject_disk('actual-destination-' + kind)
        leaf.rmdir() if kind == 'junction' else leaf.unlink()
        self.assertEqual(marker.read_bytes(), b'unchanged')
        self.assertEqual(sorted(p.name for p in target.iterdir()), ['keep'])

    def test_dangling_parent_and_leaf_links_fail_closed(self):
        missing = self.root / 'missing-target'
        parent = self.root / '.fixtures'
        # On Windows a junction is still a reparse point after its target disappears.
        missing.mkdir()
        kind = self.make_directory_link(missing, parent)
        missing.rmdir()
        self.reject_disk('actual-dangling-parent-' + kind)
        parent.rmdir() if kind == 'junction' else parent.unlink()
        parent.mkdir()
        missing.mkdir()
        leaf = parent / 'PackageTemplate'
        kind = self.make_directory_link(missing, leaf)
        missing.rmdir()
        self.reject_disk('actual-dangling-destination-' + kind)
        leaf.rmdir() if kind == 'junction' else leaf.unlink()
        self.assertFalse(missing.exists())

    def test_other_reparse_points_and_lstat_errors_fail_before_git(self):
        parent = self.root / '.fixtures'
        parent.mkdir()
        real_lstat = os.lstat
        def reparse(path, *args, **kwargs):
            if Path(path) == parent:
                from types import SimpleNamespace
                return SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=0x400)
            return real_lstat(path, *args, **kwargs)
        with patch.object(os, 'lstat', side_effect=reparse):
            self.reject_disk('simulated-other-reparse-point')
        def denied(path, *args, **kwargs):
            if Path(path) == parent:
                raise PermissionError('fixture lstat denial')
            return real_lstat(path, *args, **kwargs)
        with patch.object(os, 'lstat', side_effect=denied):
            self.reject_disk('lstat-denied')

    def test_clone_failure_and_wrong_head_cannot_pass(self):
        source = plan()[0]['run']
        with patch.object(subprocess, 'run', side_effect=subprocess.CalledProcessError(1, 'git')) as run, patch.object(subprocess, 'check_output') as head:
            with self.assertRaises(subprocess.CalledProcessError):
                exec(source, {})
            self.assertEqual(run.call_count, 1)
            head.assert_not_called()
        with self.assertRaises(AssertionError):
            self.execute(source, 'f' * 40)
        CASES.append('clone-error-and-wrong-head')

    def test_actual_workflow_preserves_all_three_os_commands_and_coverage(self):
        files = {p.relative_to(ROOT).as_posix(): p.read_bytes() for p in ROOT.rglob('*') if p.is_file()}
        def no_remote(*args):
            raise AssertionError('Actual push workflow unexpectedly required remote tooling')
        jobs, pins = prepush.inventory(files, 'riseongamestudio/upm', 'a' * 40, loader=no_remote, replay=True)
        self.assertEqual(pins, {})
        self.assertEqual({j['os'] for j in jobs}, {'windows', 'macos', 'linux'})
        self.assertEqual(len(jobs), 3)
        for job in jobs:
            self.assertEqual(job['definition'], '.github/workflows/tooling-tests.yml')
            self.assertFalse(job['conditionSkipped'])
            self.assertEqual(len(job['commands']), 5)
            self.assertIn(PIN, job['commands'][0]['run'])
            self.assertIn('.fixtures/PackageTemplate', job['commands'][0]['run'])
            self.assertEqual(job['commands'][-1]['run'], 'python tools/test_fixtures.py')
            self.assertEqual(job['commands'][-1]['env']['RISEON_TEST_PACKAGE_TEMPLATE'], '${{ github.workspace }}/.fixtures/PackageTemplate')
        self.assertEqual(workflows.coverage(files, [c for j in jobs for c in j['commands']]), [])
        CASES.append('actual-native-replay-plan-three-OS-with-default-coverage')
