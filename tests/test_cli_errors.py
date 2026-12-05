"""CLI failures keep their JSON exit contract after parser construction was extracted."""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from riseon import cli, release


class CliErrorTests(unittest.TestCase):
    def test_pending_release_reports_exit_six_and_redacts_without_traceback(self):
        output = io.StringIO()
        with patch.dict(os.environ, {"FIXTURE_TOKEN": "fixture-sensitive-value"}), contextlib.redirect_stdout(output):
            with patch.object(release, "release_command", side_effect=release.ReleaseError("E_RELEASE_PENDING", "fixture-sensitive-value", 6)):
                code = cli.main(["release", "com.riseon.fixture", "1.0.1"])
        payload = json.loads(output.getvalue())
        self.assertEqual(code, 6)
        self.assertEqual(payload["exitCode"], 6)
        self.assertFalse(payload["ok"])
        self.assertIn("E_RELEASE_PENDING", payload["error"])
        self.assertNotIn("fixture-sensitive-value", output.getvalue())

    def test_direct_process_invalid_release_input_is_structured(self):
        result = subprocess.run([sys.executable, "-B", str(Path(cli.__file__)), "release", "com.riseon.fixture", "invalid"],
                                capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(json.loads(result.stdout)["exitCode"], 2)
        self.assertNotIn(b"Traceback", result.stderr)
