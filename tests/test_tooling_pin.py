import io
import gzip
import json
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest
import urllib.error
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from riseon import tooling_pin as pin
from riseon.release import ReleaseError


class ToolingPinTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.sha = "a" * 40
        self.files = {"tools/riseon/cli.py": b"cli", "sandbox/check.cs": b"source",
                      "sandbox/sandbox.json": b"{}", "tools/riseon/requirements.txt": b"deps", "pack_release.py": b"publisher",
                      "tools/riseon.py": b"launcher", "tools/analyzers/Shared/Helper.cs": b"helper",
                      "tools/analyzers/Templates/Analyzer.csproj.template": b"template"}
        for kind in ("lint", "release"):
            self.files[f".github/workflows/pack-{kind}.yml"] = ("TOOLING_DIGEST: " + pin.fingerprint(self.files, kind == "release")).encode()
        self.manifest = {"schemaVersion": 1, "repository": "riseongamestudio/upm", "commit": self.sha, "sha256": pin.fingerprint(self.files, True)}
        self.write_pin()
        (self.root / "tools").mkdir()
        (self.root / "tools/riseon.py").write_bytes(self.files["tools/riseon.py"])
        folder = self.root / ".github/workflows"
        folder.mkdir(parents=True)
        self.caller = folder / "lint.yml"
        self.caller.write_text(f"uses: riseongamestudio/upm/.github/workflows/pack-lint.yml@{self.sha}\nwith:\n  tooling-sha: {self.sha}\n", encoding="utf-8")

    def write_pin(self):
        (self.root / "riseon-tooling.json").write_text(json.dumps(self.manifest), encoding="utf-8")

    def verify(self):
        with patch.object(pin, "public_files", return_value=self.files):
            return pin.verify(self.root)

    def test_public_bundle_and_callers_match(self):
        self.assertEqual(self.verify()["state"], "PUBLIC_TOOLING_VERIFIED")

    def test_unpublished_review_commit_stops_before_rollout(self):
        error = urllib.error.HTTPError("private response omitted", 404, "Not found", {}, None)
        with patch.object(pin.urllib.request, "urlopen", side_effect=error), self.assertRaisesRegex(ReleaseError, "E_TOOLING_PUBLIC.*HTTP 404"):
            pin.verify(self.root)

    def test_caller_or_input_pin_mismatch_is_rejected_before_http(self):
        original = self.caller.read_text(encoding="utf-8")
        for text in (original.replace("@" + self.sha, "@" + "b" * 40), original.replace("tooling-sha: " + self.sha, "tooling-sha: " + "b" * 40)):
            self.caller.write_text(text, encoding="utf-8")
            with patch.object(pin, "public_files") as network, self.assertRaisesRegex(ReleaseError, "E_TOOLING_PIN"):
                pin.verify(self.root)
            network.assert_not_called()

    def test_stale_or_missing_caller_launcher_is_rejected_even_with_correct_digest(self):
        caller = self.root / "tools/riseon.py"
        caller.write_bytes(b"old launcher without analyzer bundle")
        with self.assertRaisesRegex(ReleaseError, "E_TOOLING_LAUNCHER"):
            self.verify()
        caller.unlink()
        with self.assertRaisesRegex(ReleaseError, "E_TOOLING_LAUNCHER"):
            self.verify()

    def test_legacy_bundle_without_published_launcher_keeps_its_contract(self):
        del self.files["tools/riseon.py"]
        self.manifest["sha256"] = pin.fingerprint(self.files, True)
        self.write_pin()
        for kind in ("lint", "release"):
            self.files[f".github/workflows/pack-{kind}.yml"] = ("TOOLING_DIGEST: " + pin.fingerprint(self.files, kind == "release")).encode()
        self.assertEqual(self.verify()["state"], "PUBLIC_TOOLING_VERIFIED")

    def test_wrong_public_bundle_digest_stops(self):
        self.files["pack_release.py"] += b"changed"
        with self.assertRaisesRegex(ReleaseError, "E_TOOLING_DIGEST"):
            self.verify()

    def test_wrong_public_workflow_fingerprint_stops(self):
        self.files[".github/workflows/pack-lint.yml"] = b"TOOLING_DIGEST: " + b"0" * 64
        with self.assertRaisesRegex(ReleaseError, "E_TOOLING_DIGEST"):
            self.verify()

    def test_missing_public_reusable_workflow_stops(self):
        del self.files[".github/workflows/pack-lint.yml"]
        with self.assertRaisesRegex(ReleaseError, "E_TOOLING_DIGEST"):
            self.verify()

    def test_invalid_pin_and_no_callers_stop(self):
        self.manifest["commit"] = "main"
        self.write_pin()
        with self.assertRaisesRegex(ReleaseError, "E_TOOLING_PIN"):
            self.verify()
        self.manifest["commit"] = self.sha
        self.write_pin()
        self.caller.unlink()
        with self.assertRaisesRegex(ReleaseError, "No pinned"):
            self.verify()

    def test_public_archive_read_and_duplicate_rejection(self):
        for duplicate in (False, True):
            output = io.BytesIO()
            with tarfile.open(fileobj=output, mode="w") as archive:
                directories = {"upm-sha"}
                for name in self.files:
                    directories.update(parent.as_posix() for parent in Path("upm-sha", name).parents if parent.as_posix() != ".")
                for name in sorted(directories):
                    item = tarfile.TarInfo(name + "/")
                    item.type = tarfile.DIRTYPE
                    archive.addfile(item)
                for name, value in sorted(self.files.items()) + ([("pack_release.py", b"duplicate")] if duplicate else []):
                    item = tarfile.TarInfo("upm-sha/" + name)
                    item.size = len(value)
                    archive.addfile(item, io.BytesIO(value))
            with patch.object(pin.urllib.request, "urlopen", return_value=io.BytesIO(gzip.compress(output.getvalue(), mtime=0))):
                if duplicate:
                    with self.assertRaisesRegex(ReleaseError, "E_TOOLING_ARCHIVE"):
                        pin.public_files(self.manifest)
                else:
                    self.assertEqual(pin.public_files(self.manifest), self.files)
                    with patch.object(pin.urllib.request, "urlopen", return_value=io.BytesIO(gzip.compress(output.getvalue(), mtime=0))):
                        self.assertEqual(pin.verify(self.root)["state"], "PUBLIC_TOOLING_VERIFIED")

    def test_network_failure_is_not_verified(self):
        with patch.object(pin.urllib.request, "urlopen", side_effect=TimeoutError("private endpoint")), self.assertRaisesRegex(ReleaseError, "E_TOOLING_PUBLIC") as caught:
            pin.verify(self.root)
        self.assertNotIn("private endpoint", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
