"""Execute reusable workflow pins against Git-normalized, Linux-checkout bytes."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from riseon.git_process import run_git
from riseon import tooling_pin
from riseon.validate import read_ref


def git(root, *args):
    return run_git(*args, root=root, check=True, capture_output=True, timeout=60).stdout


class WorkflowFingerprintTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix="riseon-workflow-pins-")
        cls.addClassCleanup(cls.temp.cleanup)
        cls.root = Path(cls.temp.name)
        cls.tooling = cls.root / ".upm"
        cls.tooling.mkdir()
        subject = Path(__file__).resolve().parents[1]
        # Include current tracked edits, then let Git apply the repository's
        # attributes. Hash Git blobs, never Windows checkout CRLF conversions.
        paths = git(subject, "ls-files", "--cached", "-z").decode().split("\0")
        for relative in filter(None, paths):
            source = subject / relative
            if source.is_file():
                destination = cls.tooling / relative
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(source.read_bytes())
        git(cls.tooling, "init", "-q")
        git(cls.tooling, "-c", "core.autocrlf=false", "add", ".")
        git(cls.tooling, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
            "commit", "-qm", "workflow fingerprint fixture")
        cls.sha = git(cls.tooling, "rev-parse", "HEAD").decode().strip()
        cls.files = read_ref(cls.tooling, "HEAD")
        # Materialize exactly what an ubuntu-latest checkout reads, including
        # intentional -text CRLF files. No line-ending normalization in hashes.
        for relative, content in cls.files.items():
            (cls.tooling / relative).write_bytes(content)
        cls.steps = {}
        for kind in ("lint", "release"):
            workflow = yaml.safe_load(cls.files[f".github/workflows/pack-{kind}.yml"])
            steps = workflow["jobs"][kind]["steps"]
            cls.steps[kind] = next(step for step in steps
                                   if step.get("name") == "Verify pinned workflow and tooling")

    def verify(self, kind, **overrides):
        step = self.steps[kind]
        script = step["run"].split("python - <<'PY'\n", 1)[1].rsplit("\nPY", 1)[0]
        env = dict(os.environ, **step["env"])
        env["TOOLING_SHA"] = self.sha
        env.update(overrides)
        return subprocess.run([sys.executable, "-B", "-c", script], cwd=self.root,
                              env=env, capture_output=True, timeout=60)

    def assert_verified(self, result, expected):
        self.assertEqual(result.returncode, 0, (result.stdout + result.stderr).decode(errors="replace"))
        self.assertEqual(result.stdout.decode().strip(), "workflow/tooling content digest: " + expected)

    def test_actual_workflows_match_raw_git_fingerprints_and_execute(self):
        for kind in self.steps:
            with self.subTest(kind=kind):
                expected = tooling_pin.fingerprint(self.files, kind == "release")
                text = self.files[f".github/workflows/pack-{kind}.yml"].decode()
                self.assertEqual(tooling_pin.WORKFLOW_DIGEST_PATTERN.findall(text), [expected])
                self.assertEqual(self.steps[kind]["env"]["TOOLING_CONTENT_SHA"], expected)
                self.assertEqual(self.steps[kind]["env"]["TOOLING_SHA"], "${{ inputs.tooling-sha }}")
                self.assert_verified(self.verify(kind), expected)

    def test_both_verifiers_reject_stale_digests_and_invalid_checkout_pins(self):
        for kind in self.steps:
            for overrides, error in (({"TOOLING_CONTENT_SHA": "0" * 64}, "content revision mismatch"),
                                     ({"TOOLING_SHA": "main"}, "must be a full SHA"),
                                     ({"TOOLING_SHA": "0" * 40}, "checkout differs from pin")):
                with self.subTest(kind=kind, overrides=overrides):
                    result = self.verify(kind, **overrides)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(error, result.stderr.decode())

    def test_repo_meta_changes_and_new_tooling_sources_invalidate_both_workflows(self):
        for relative in ("tools/riseon/repo_meta.py", "tools/riseon/future_pin_fixture.py"):
            path = self.tooling / relative
            original = path.read_bytes() if path.exists() else None
            try:
                path.write_bytes((original or b"") + b"\n# changed tooling input\n")
                for kind in self.steps:
                    with self.subTest(kind=kind, path=relative):
                        result = self.verify(kind)
                        self.assertNotEqual(result.returncode, 0)
                        self.assertIn("content revision mismatch", result.stderr.decode())
            finally:
                if original is None:
                    path.unlink()
                else:
                    path.write_bytes(original)

    def test_publisher_is_required_in_release_fingerprint_only(self):
        self.assertNotEqual(tooling_pin.fingerprint(self.files, False),
                            tooling_pin.fingerprint(self.files, True))
        publisher = self.tooling / "pack_release.py"
        original = publisher.read_bytes()
        try:
            publisher.write_bytes(original + b"\n# changed publisher\n")
            self.assert_verified(self.verify("lint"), tooling_pin.fingerprint(self.files, False))
            result = self.verify("release")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("content revision mismatch", result.stderr.decode())
        finally:
            publisher.write_bytes(original)


if __name__ == "__main__":
    unittest.main()
