"""Caller updates use committed bytes and preserve unrelated workflow content."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_tooling import write
from tooling_test_support import checkout_snapshot
import test_tooling_pin
from riseon import tooling_pin
from riseon.cli import create_parser


class ToolingUpdateTests(unittest.TestCase):
    def fixture(self, root):
        fixture = test_tooling_pin.ToolingPinTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        old = "b" * 40
        write(root, {"riseon-tooling.json": json.dumps(dict(fixture.manifest, commit=old)).encode(),
                     "tools/riseon.py": b"old launcher", ".gitattributes": b"*.cs -text\r\n",
                     "CONTRIBUTING.md": ("Link https://github.com/riseongamestudio/upm/blob/" + old + "/CONTRIBUTING.md\r\n").encode()})
        with (root / "CONTRIBUTING.md").open("ab") as stream:
            stream.write(("Older https://github.com/riseongamestudio/upm/blob/" + "c" * 40 + "/docs/sandbox.md\r\n").encode())
        for kind in ("lint", "release"):
            write(root, {f".github/workflows/{kind}.yml": (f"# Keep this comment\r\nuses: riseongamestudio/upm/.github/workflows/pack-{kind}.yml@{old}\r\nwith:\r\n  tooling-sha: {old}\r\n# Keep custom jobs\r\n").encode()})
        args = create_parser().parse_args(["update-tooling", "--root", str(root), "--tooling-root", str(root / "upm"), "--tooling-sha", fixture.sha, "--dry-run"])
        return args, fixture.files

    def test_dry_run_apply_idempotency_and_local_verification(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            args, files = self.fixture(root)
            before = checkout_snapshot(root)
            with patch.object(tooling_pin, "read_ref", return_value=files), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(tooling_pin.update(args), 0)
                self.assertEqual(before, checkout_snapshot(root))
                args.apply = True
                self.assertEqual(tooling_pin.update(args), 0)
                output = io.StringIO()
                with contextlib.redirect_stdout(output): tooling_pin.update(args)
                self.assertEqual(json.loads(output.getvalue())["changedPaths"], [])
            with patch.object(tooling_pin, "public_files", return_value=files):
                self.assertTrue(tooling_pin.verify(root)["ok"])
            self.assertIn(b"# Keep custom jobs\r\n", (root / ".github/workflows/lint.yml").read_bytes())
            self.assertIn(b"/tools/riseon.py -text\r\n", (root / ".gitattributes").read_bytes())
            self.assertIn(args.tooling_sha.encode(), (root / "CONTRIBUTING.md").read_bytes())
            self.assertNotIn(("c" * 40).encode(), (root / "CONTRIBUTING.md").read_bytes())

    def test_documented_old_pin_literal_preserves_unrelated_revisions_and_format(self):
        for bom in (b"", b"\xef\xbb\xbf"):
            for eol in ("\n", "\r\n"):
                for final in (False, True):
                    with self.subTest(bom=bool(bom), eol=repr(eol), final=final), tempfile.TemporaryDirectory() as temp:
                        root = Path(temp)
                        args, files = self.fixture(root)
                        old, other = "b" * 40, "d" * 40
                        text = eol.join([
                            "The launcher, lint workflow and release workflow are pinned to `" + old + "`.",
                            "Historical pin `" + old + "` and raw " + old + " remain documented.",
                            "Unrelated revision pinned to `" + other + "` and `" + other + "`.",
                            "Longer literal pinned to `" + old + "0`.",
                            "https://github.com/riseongamestudio/upm/blob/" + "c" * 40 + "/docs/sandbox.md",
                        ]) + (eol if final else "")
                        before = bom + text.encode()
                        (root / "CONTRIBUTING.md").write_bytes(before)
                        expected = bom + text.replace("pinned to `" + old + "`", "pinned to `" + args.tooling_sha + "`").replace("/" + "c" * 40 + "/", "/" + args.tooling_sha + "/").encode()
                        with patch.object(tooling_pin, "read_ref", return_value=files), contextlib.redirect_stdout(io.StringIO()):
                            tooling_pin.update(args)
                            self.assertEqual((root / "CONTRIBUTING.md").read_bytes(), before)
                            args.apply = True
                            tooling_pin.update(args)
                            self.assertEqual((root / "CONTRIBUTING.md").read_bytes(), expected)
                            output = io.StringIO()
                            with contextlib.redirect_stdout(output):
                                tooling_pin.update(args)
                            self.assertEqual(json.loads(output.getvalue())["changedPaths"], [])

    def test_bad_bundle_stops_before_writes(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            args, files = self.fixture(root)
            args.apply = True
            before = (root / "riseon-tooling.json").read_bytes()
            files["tools/riseon.py"] += b"changed"
            with patch.object(tooling_pin, "read_ref", return_value=files), self.assertRaisesRegex(ValueError, "fingerprint"):
                tooling_pin.update(args)
            self.assertEqual(before, (root / "riseon-tooling.json").read_bytes())

    def test_failed_write_restores_the_original_caller(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            args, files = self.fixture(root)
            args.apply = True
            before = checkout_snapshot(root)
            actual = tooling_pin.atomic
            count = 0
            def fail_once(path, content):
                nonlocal count
                count += 1
                if count == 3:
                    raise OSError("fixture write failure")
                actual(path, content)
            with patch.object(tooling_pin, "read_ref", return_value=files), patch.object(tooling_pin, "atomic", side_effect=fail_once), self.assertRaises(OSError):
                tooling_pin.update(args)
            self.assertEqual(before, checkout_snapshot(root))
