"""Checkout invariants survive housekeeping and reject real Git/worktree writes."""
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from test_tooling import write
from riseon.git_process import run_git
from tooling_test_support import checkout_snapshot


class CheckoutTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="RiseOn checkout có dấu ")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        write(self.root, {"tracked.txt": b"original\n", ".gitignore": b"ignored/\n", ".gitattributes": b"* -text\n"})
        self.git("init", "-q")
        self.git("config", "user.name", "Fixture")
        self.git("config", "user.email", "fixture@example.invalid")
        self.git("add", ".")
        self.git("commit", "-qm", "fixture")

    def git(self, *args):
        return run_git(*args, root=self.root, check=True, capture_output=True, timeout=30).stdout

    def test_housekeeping_lock_objects_and_index_refresh_do_not_change_checkout(self):
        before = checkout_snapshot(self.root)
        lock = self.root / ".git/objects/maintenance.lock"
        lock.write_bytes(b"")
        self.assertEqual(checkout_snapshot(self.root), before)
        lock.unlink()
        self.git("repack", "-ad")
        self.git("pack-refs", "--all")
        self.git("update-index", "--refresh")
        self.assertEqual(checkout_snapshot(self.root), before)

    def test_tracked_untracked_ignored_and_empty_directory_writes_are_detected(self):
        for path in ("tracked.txt", "new có dấu.txt", "ignored/cache.pyc"):
            with self.subTest(path=path):
                before = checkout_snapshot(self.root)
                write(self.root, {path: b"mutation\n"})
                self.assertNotEqual(checkout_snapshot(self.root), before)
        before = checkout_snapshot(self.root)
        (self.root / "empty").mkdir()
        self.assertNotEqual(checkout_snapshot(self.root), before)

    def test_index_refs_and_head_changes_are_detected(self):
        before = checkout_snapshot(self.root)
        # Change only the index, keeping worktree bytes unchanged.
        self.git("update-index", "--force-remove", "tracked.txt")
        self.assertNotEqual(checkout_snapshot(self.root)["git"]["index"], before["git"]["index"])
        self.git("add", "tracked.txt")
        before = checkout_snapshot(self.root)
        self.git("update-ref", "refs/heads/extra", "HEAD")
        self.assertNotEqual(checkout_snapshot(self.root)["git"]["refs"], before["git"]["refs"])
        before = checkout_snapshot(self.root)
        self.git("commit", "--allow-empty", "-qm", "new HEAD")
        self.assertNotEqual(checkout_snapshot(self.root)["git"]["head"], before["git"]["head"])

    def test_git_runner_disables_housekeeping_without_changing_config(self):
        self.git("config", "gc.auto", "1")
        self.git("config", "maintenance.auto", "true")
        config = (self.root / ".git/config").read_bytes()
        self.assertEqual(self.git("config", "--get", "gc.auto").strip(), b"0")
        self.assertEqual(self.git("config", "--get", "maintenance.auto").strip(), b"false")
        self.assertEqual((self.root / ".git/config").read_bytes(), config)
        with patch("riseon.git_process.subprocess.run", return_value=subprocess.CompletedProcess([], 0)) as process:
            run_git("status", root=self.root, timeout=30)
        command = process.call_args.args[0]
        self.assertIn("--no-optional-locks", command)
        self.assertEqual(command[command.index("-c"):command.index("-C")],
                         ["-c", "gc.auto=0", "-c", "maintenance.auto=false"])

    def test_fixture_archives_are_independent_of_clock_and_mapping_order(self):
        import test_index_doctor
        from test_tooling import tgz
        from test_tooling_bootstrap import archive_bytes
        members = {"package/z.txt": b"last", "package/a.txt": b"first"}
        for builder in (tgz, archive_bytes, lambda files: test_index_doctor.archive(entries=files)):
            with self.subTest(builder=builder):
                with patch("time.time", return_value=1):
                    first = builder(members)
                with patch("time.time", return_value=2):
                    second = builder(dict(reversed(list(members.items()))))
                self.assertEqual(first, second)
                self.assertEqual(int.from_bytes(first[4:8], "little"), 0)
