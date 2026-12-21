"""Negative compilation requires exact guards, process status and Editor exit evidence."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_tooling import encoded
import test_review_regressions
from riseon import sandbox


class SandboxTerminationTests(unittest.TestCase):
    def test_unity_exit_wording_keeps_all_negative_compile_gates(self):
        with tempfile.TemporaryDirectory() as folder:
            project = Path(folder)
            inventory = test_review_regressions.SandboxRegressions().inventory(project)
            state_path = project / "riseon-sandbox.json"
            state = json.loads(state_path.read_bytes())
            state["profile"] = "no-odin"
            state_path.write_bytes(encoded(state))
            (project / "Assets/Editor").mkdir(parents=True)
            expected = [r for package in inventory for r in package["requirements"]]
            guards = [r["paths"][1] + "(4,8): error CS1029: " + r["namespace"] +
                      " needs Odin Inspector" for r in expected]
            for verb in ("terminate", "exit"):
                message = "Exiting without the bug reporter. Application will " + verb + " with return code 1"
                for prefix in ("", "[ExitDontLaunchBugReporter] "):
                    marker = prefix + message
                    cases = [(1, marker, guards, "", True),
                             (0, marker, guards, "", False),
                             (2, marker, guards, "", False),
                             (-9, marker, guards, "", False),
                             (124, marker, guards, "", False),
                             (126, marker, guards, "", False),
                             (1, "", guards, "", False),
                             (1, marker + "0", guards, "", False),
                             (1, "Documentation: " + marker, guards, "", False),
                             (1, marker + " trailing text", guards, "", False),
                             (1, marker, guards[:-1], "", False),
                             (1, marker, guards, "Assets/Broken.cs(1,2): error CS0246: Missing type", False),
                             (1, marker, guards, "error CS0006: Missing metadata", False),
                             (1, marker, guards, "Failed to import Assets/broken.asset", False)]
                    for status, terminal, lines, extra, accepted in cases:
                        with self.subTest(verb=verb, prefix=prefix, status=status, terminal=terminal, extra=extra):
                            (project / "no-odin.log").write_bytes(
                                ("\r\n".join([*lines, extra, terminal]) + "\r\n").encode())
                            with patch.object(sandbox, "run_unity", return_value=status) as run, contextlib.redirect_stdout(io.StringIO()):
                                result = sandbox.check(SimpleNamespace(project=project, targets="Editor", timeout=10))
                            self.assertEqual(result, 0 if accepted else 7)
                            self.assertEqual(json.loads((project / "checks.json").read_bytes())["ok"], accepted)
                            run.assert_called_once()
