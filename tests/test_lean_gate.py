import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from riseon import unity_process, validate
from riseon import git_process


class LeanGateTests(unittest.TestCase):
    def test_tooling_git_calls_disable_interactive_credentials(self):
        with patch("riseon.git_process.subprocess.run") as run:
            git_process.run_git("status", env={"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "credential.helper",
                                                "GIT_CONFIG_VALUE_0": ""})
        environment = run.call_args.kwargs["env"]
        self.assertEqual(environment["GIT_TERMINAL_PROMPT"], "0")
        self.assertEqual(environment["GCM_INTERACTIVE"], "Never")
        self.assertFalse(any(name == "GIT_CONFIG_COUNT" or name.startswith("GIT_CONFIG_KEY_") or
                             name.startswith("GIT_CONFIG_VALUE_") for name in environment))

    def test_lint_report_has_one_section_per_gate_class(self):
        files = {"README.md": b"# fixture\n"}
        report = validate.lint_repository(files, files, repository="owner/repo")
        self.assertEqual(set(report["sections"]),
                         {"raw-ref", "worktree", "workflow-coverage", "analyzer-declarations"})
        self.assertIn("diagnostics", report)

    def test_batch_launcher_writes_one_session_plan_and_receipt(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            log = root / "gate.log"

            def fake_run(*args, **kwargs):
                log.write_text("ok\n", encoding="utf-8")
                Path(str(log) + ".process.json").write_text("{}", encoding="utf-8")
                return 0

            with patch.object(unity_process, "run_unity", side_effect=fake_run):
                self.assertEqual(unity_process.run_batch(Path("Unity"), root / "Project",
                                                         [{"name": "compile", "target": "Editor"}],
                                                         log, 30), 0)
            plan = root / "gate.batch-plan.json"
            self.assertTrue(plan.exists())
            value = json.loads(plan.read_text(encoding="utf-8"))
            self.assertEqual(value["targets"], ["Editor"])
            receipt = json.loads(Path(str(log) + ".process.json").read_text(encoding="utf-8"))
            self.assertEqual(receipt["session"]["steps"][0]["name"], "compile")


if __name__ == "__main__":
    unittest.main()
