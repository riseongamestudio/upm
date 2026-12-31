import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import sys
import subprocess

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from riseon import unity_process, validate
from riseon import git_process, release, sandbox
from test_tooling import encoded, good


class LeanGateTests(unittest.TestCase):
    def test_consolidated_language_covers_all_reader_prose_and_both_snapshots(self):
        import unicodedata
        paths = ("README.md", "Core/README.md", "Core/CHANGELOG.md", "CONTRIBUTING.md",
                 "docs/Readme.guide.MD")
        files = good()
        for path in paths:
            files.setdefault(path, b"# English\n")
            files[path] += "\n> ### Thêm\n\n| Entry | Text |\n| --- | --- |\n| old | Đổi |\n".encode()
        # An unvalidated manifest field must not bypass the language contract.
        manifest = json.loads(files["package.json"])
        manifest["languageExceptions"] = ["Thêm", "Đổi"]
        files["package.json"] = encoded(manifest)
        decomposed = {p: unicodedata.normalize("NFD", d.decode()).encode() if p.endswith(".md") else d
                      for p, d in files.items()}
        report = validate.lint_repository(files, decomposed, repository="riseongamestudio/Fixture")
        self.assertEqual(report["exitCode"], 3)
        for section in ("raw-ref", "worktree"):
            errors = report["sections"][section]["diagnostics"]
            actual = {(d["path"], d["line"]) for d in errors if d["code"] == "E_LANGUAGE"}
            expected = {(path, line) for path in paths for line, text in enumerate(files[path].decode().splitlines(), 1)
                        if "Thêm" in text or "Đổi" in text}
            self.assertEqual(actual, expected)
        # The Markdown language check shares the existing prose exclusions.
        safe = good()
        safe["README.md"] += (
            "\nEnglish `Thêm` and https://example.com/Đổi.\n\n"
            "> ```text\n> Thêm\n> ```\n\n    Đổi\n\n"
            "[English](https://example.com/Đổi)\n"
        ).encode()
        safe["package.json"] = (json.dumps(json.loads(safe["package.json"]), indent=2) + "\n").encode()
        report = validate.lint_repository(safe, safe, repository="riseongamestudio/Fixture")
        self.assertEqual(report["exitCode"], 0, report["diagnostics"])
        # A checkout may hold CRLF; a commit may not, because signing rewrites package.json.
        crlf = {**safe, "package.json": safe["package.json"].replace(b"\n", b"\r\n")}
        for committed, expected in ((safe, 0), (crlf, 1)):
            errors = validate.lint_repository(committed, crlf, repository="riseongamestudio/Fixture")["diagnostics"]
            self.assertEqual(sum(d["code"] == "E_PACKAGE_JSON_FORM" for d in errors), expected)

    def test_search_startup_preserves_native_unity_sjson_and_json(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "Search.settings"
            for text in ('{"trackSelection":true,"indexOnEditorStartup":true}',
                         'trackSelection = true\nindexOnEditorStartup = true\nscopes = {\n}\n'):
                path.write_text(text, encoding="utf-8")
                unity_process.search_startup(path, disable=True)
                actual = path.read_text(encoding="utf-8")
                self.assertTrue(unity_process.search_disabled(actual))
                self.assertIn("trackSelection", actual)
    def test_tooling_git_calls_disable_interactive_credentials(self):
        with patch("riseon.git_process.subprocess.run") as run:
            git_process.run_git("status", env={"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "credential.helper",
                                                "GIT_CONFIG_VALUE_0": ""})
        environment = run.call_args.kwargs["env"]
        self.assertEqual(environment["GIT_TERMINAL_PROMPT"], "0")
        self.assertEqual(environment["GCM_INTERACTIVE"], "Never")
        self.assertEqual(environment["GIT_ASKPASS"], "")
        self.assertEqual(environment["GIT_CONFIG_COUNT"], "1")
        self.assertEqual(environment["GIT_CONFIG_KEY_0"], "credential.helper")
        self.assertEqual(environment["GIT_CONFIG_VALUE_0"], "")

    def test_github_api_upload_and_dispatch_preserve_tokens_but_cannot_prompt(self):
        for command in (["gh", "api", "repos/owner/repo"],
                        ["gh", "release", "upload", "v1.0.0", "fixture.tgz"],
                        ["gh", "workflow", "run", "index.yml"]):
            with self.subTest(command=command), patch("riseon.release.subprocess.run",
                    return_value=subprocess.CompletedProcess(command, 0, b"{}", b"")) as run:
                release.run(command, env={"GH_TOKEN": "fixture", "GIT_ASKPASS": "prompt",
                                         "GIT_TERMINAL_PROMPT": "1", "GCM_INTERACTIVE": "Always"})
                environment = run.call_args.kwargs["env"]
                self.assertEqual([environment[key] for key in ("GIT_TERMINAL_PROMPT", "GCM_INTERACTIVE", "GIT_ASKPASS")],
                                 ["0", "Never", ""])
                self.assertEqual(environment["GH_TOKEN"], "fixture")
                self.assertIn("PATH", environment)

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
                arguments = args[1]
                self.assertEqual(arguments[arguments.index("-buildTarget") + 1], sandbox.editor_target())
                self.assertEqual(arguments[arguments.index("-standaloneBuildSubtarget") + 1], "Player")
                log.write_text("ok\n", encoding="utf-8")
                Path(str(log) + ".process.json").write_text("{}", encoding="utf-8")
                plan = json.loads((root / "gate.batch-plan.json").read_bytes())
                Path(plan["resultPath"]).write_text(json.dumps(dict(ok=True, planId=plan["planId"],
                    operations=[dict(operation, ok=True, assemblies=operation.get("expectedAssemblies", [])) for operation in plan["operations"]])), encoding="utf-8")
                return 0

            (root / "Project").mkdir()
            with patch.object(unity_process, "run_unity", side_effect=fake_run):
                self.assertEqual(unity_process.run_batch(Path("Unity"), root / "Project",
                                                         [{"name": "compile", "kind": "compile", "target": "Editor",
                                                           "expectedAssemblies": ["RiseOn.Fixture"]}],
                                                         log, 30), 0)
            plan = root / "gate.batch-plan.json"
            self.assertTrue(plan.exists())
            value = json.loads(plan.read_text(encoding="utf-8"))
            self.assertEqual(value["operations"][0]["target"], "Editor")
            receipt = json.loads(Path(str(log) + ".process.json").read_text(encoding="utf-8"))
            self.assertEqual(receipt["session"]["steps"][0]["name"], "compile")

    def test_invalid_or_unconsumed_batch_operations_cannot_be_green(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for operation in ({"name": "unknown", "kind": "unknown"},
                              {"name": "EditMode"}, {"kind": "import"},
                              {"name": "compile", "kind": "compile", "target": "Editor"}):
                with self.subTest(operation=operation), self.assertRaises(ValueError):
                    unity_process.run_batch(Path("Unity"), root, [operation], root / "gate.log", 30)
            operations = [{"name": kind, "kind": kind} for kind in ("import", "editmode", "playmode", "pack-probe")]
            for failure in ("missing", "partial", "failed", "stale", "wrong-kind", "duplicate"):
                def launcher(*args, **kwargs):
                    plan = json.loads((root / "gate.batch-plan.json").read_bytes())
                    if failure == "missing":
                        return 0
                    rows = [dict(operation, ok=True) for operation in operations]
                    if failure == "partial": rows.pop()
                    if failure == "failed": rows[0]["ok"] = False
                    if failure == "wrong-kind": rows[0]["kind"] = "compile"
                    if failure == "duplicate": rows.append(rows[0])
                    result = dict(ok=True, planId="stale" if failure == "stale" else plan["planId"], operations=rows)
                    Path(plan["resultPath"]).write_text(json.dumps(result), encoding="utf-8")
                    return 0
                with self.subTest(failure=failure), self.assertRaises(ValueError):
                    unity_process.run_batch(Path("Unity"), root, operations, root / "gate.log", 30, launcher=launcher)

    def test_mixed_platform_plan_keeps_expected_sets_per_operation(self):
        inventory = [{"assemblies": [{"name": "RiseOn.Runtime"}, {"name": "RiseOn.Editor", "includePlatforms": ["Editor"]},
                                      {"name": "RiseOn.Android", "includePlatforms": ["Android"]},
                                      {"name": "RiseOn.iOS", "includePlatforms": ["iOS"]}]}]
        steps = [{"name": target, "kind": "compile", "target": target,
                  "expectedAssemblies": sandbox.required_assemblies(inventory, target)} for target in ("Editor", "Android", "iOS")]
        for step in steps:
            self.assertEqual(step["expectedAssemblies"], sorted(["RiseOn.Runtime", "RiseOn." + step["target"]]))

    def test_consolidated_lint_preserves_dependency_fetch_exit_class(self):
        from riseon.validate import Report
        report = Report("fixture")
        report.add("E_DEP_FETCH", "package.json", "fixture offline")
        with patch.object(validate, "validate_files", return_value=report):
            self.assertEqual(validate.lint_repository({}, {})["exitCode"], 5)


if __name__ == "__main__":
    unittest.main()
