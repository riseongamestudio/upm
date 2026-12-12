"""Git retains empty indexed config after test environment restoration."""
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from riseon.git_process import run_git


class GitEnvironmentTests(unittest.TestCase):
    def test_empty_indexed_value_survives_environment_restore(self):
        with patch.dict(os.environ, {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "core.askPass",
                                     "GIT_CONFIG_VALUE_0": ""}):
            with patch.dict(os.environ, {"RISEON_TEST_ENV_RESTORE": "fixture"}):
                pass
            result = run_git("config", "--get", "core.askPass", capture_output=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), b"")
