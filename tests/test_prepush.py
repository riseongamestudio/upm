"""Prepush inventory, native OS evidence and push authorization boundaries."""
import copy
import io
import json
import os
import subprocess
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from riseon import cli, prepush, prepush_worker, release, workflows
from riseon.validate import Report
from test_release_init import TemporaryFixture, fixture
from tooling_test_support import guard_user_wide_state

WORKFLOW = b"""name: Fixtures
on: [push, pull_request]
jobs:
  fixtures:
    runs-on: ${{ matrix.os }}
    strategy:
      matrix:
        os: [windows-latest, macos-latest, ubuntu-latest]
    steps:
      - run: python verify.py
"""


class InventoryTests(unittest.TestCase):
    def test_hosted_inventory_does_not_require_an_unused_local_action_emulator(self):
        source = b'''on: [push]
jobs:
  tests:
    runs-on: ubuntu-latest
    container: python:3.11
    steps:
      - uses: vendor/test-action@v1
      - uses: actions/checkout@v4
        with:
          path: .fixtures/PackageTemplate
      - run: dotnet run --project Tests~/Contracts.csproj
'''
        files = {".github/workflows/ci.yml": source, "Tests~/Contracts.csproj": b"<Project />"}
        jobs, _ = prepush.inventory(files, "org/repo", "a" * 40, replay=False)
        self.assertEqual([row["run"] for row in jobs[0]["commands"]],
                         ["dotnet run --project Tests~/Contracts.csproj"])
        report = Report("fixture")
        workflows.static_check(files, report)
        self.assertEqual(report.diagnostics, [])
        for native_source in (source, source.replace(b"ubuntu-latest", b"[self-hosted, Linux]")):
            with self.assertRaises(workflows.WorkflowError):
                prepush.inventory({".github/workflows/ci.yml": native_source}, "org/repo", "a" * 40,
                                  replay=native_source == source)

    def test_reviewed_immutable_setup_actions_keep_the_same_validation_contract(self):
        context = {"runner.os": "Linux", "github.sha": "a" * 40}
        for pinned, versioned in prepush.SETUP_ACTION_PINS.items():
            options = {"dotnet-version": "8.0.408"} if "setup-dotnet" in pinned else {"persist-credentials": False}
            def job(action):
                return {"steps": [{"uses": action, "with": options}, {"run": "python verify.py"}]}
            self.assertEqual(prepush.commands_for({}, job(pinned), context),
                             prepush.commands_for({}, job(versioned), context))
        with self.assertRaisesRegex(workflows.WorkflowError, "exact .NET SDK"):
            prepush.commands_for({}, {"steps": [{"uses": next(p for p in prepush.SETUP_ACTION_PINS if "setup-dotnet" in p),
                "with": {"dotnet-version": "8.0.x"}}, {"run": "python verify.py"}]}, context)
        for action in ("actions/checkout@" + "0" * 40, "other/checkout@11d5960a326750d5838078e36cf38b85af677262",
                       "actions/setup-dotnet@" + "0" * 40):
            with self.assertRaisesRegex(workflows.WorkflowError, "no local equivalent"):
                prepush.commands_for({}, {"steps": [{"uses": action}, {"run": "python verify.py"}]}, context)

    def test_setup_dotnet_checks_installation_independently_of_project_resolution(self):
        job = {"steps": [{"uses": "actions/setup-dotnet@v4", "with": {"dotnet-version": "8.0.408"}}, {"run": "python verify.py"}]}
        command = prepush.commands_for({}, job, {"runner.os": "Linux"})[0]["run"]
        with patch("subprocess.check_output", return_value="8.0.408 [/sdk]\n9.0.321 [/sdk]\n") as check:
            exec(command, {})
            check.assert_called_once_with(['dotnet', '--list-sdks'], text=True)
        with patch("subprocess.check_output", return_value="9.0.321 [/sdk]\n"):
            with self.assertRaises(AssertionError):
                exec(command, {})

    def test_self_hosted_runner_requires_one_explicit_os(self):
        for name in ("Windows", "macOS", "Linux"):
            labels = ["self-hosted", name, "riseon-unity"]
            self.assertEqual(workflows.os_name(labels), name.lower())
            source = WORKFLOW.replace(b"${{ matrix.os }}", json.dumps(labels).encode())
            jobs, _ = prepush.inventory({".github/workflows/unity.yml": source}, "org/repo", "a" * 40)
            self.assertEqual({row["os"] for row in jobs}, {name.lower()})
        for labels in (["self-hosted", "riseon-unity"], ["self-hosted", "Windows", "Linux"], ["Windows"]):
            with self.assertRaises(workflows.WorkflowError):
                workflows.os_name(labels)

    def test_immutable_support_checkout_and_unique_unity_output_are_executable(self):
        source = b"""on: [push]
jobs:
  unity:
    runs-on: [self-hosted, Windows, riseon-unity]
    steps:
      - uses: actions/checkout@v4
      - uses: actions/checkout@v4
        with:
          repository: riseongamestudio/Utils
          ref: aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
          path: .ci-utils
          sparse-checkout: tools
          persist-credentials: false
      - shell: pwsh
        run: python verify.py --output "${{ runner.temp }}/unity-${{ github.run_id }}-${{ github.run_attempt }}"
"""
        files = {".github/workflows/unity.yml": source}
        jobs, _ = prepush.inventory(files, "org/repo", "b" * 40)
        commands = jobs[0]["commands"]
        self.assertEqual(commands[0]["shell"], "python")
        calls = []
        with patch.object(subprocess, "run", side_effect=lambda argv, **kwargs: calls.append(argv)), patch.object(subprocess, "check_output", return_value="a" * 40):
            exec(compile(commands[0]["run"], "<checkout-fixture>", "exec"))
        self.assertEqual(calls[0][-1], ".ci-utils")
        self.assertEqual(calls[1][-1], "a" * 40)
        self.assertIn("prepush-" + "b" * 40 + "-1", commands[1]["run"])
        report = Report("fixture")
        workflows.static_check(files, report)
        self.assertEqual(report.diagnostics, [])
        for before, after in ((b"ref: " + b"a" * 40, b"ref: main"), (b"path: .ci-utils", b"path: ../escape"), (b"persist-credentials: false", b"persist-credentials: true")):
            with self.assertRaises(workflows.WorkflowError):
                prepush.inventory({".github/workflows/unity.yml": source.replace(before, after)}, "org/repo", "b" * 40)

    def test_false_step_has_no_coverage_or_execution(self):
        workflow = WORKFLOW.replace(b"      - run: python verify.py", b"      - if: false\n        run: dotnet run --project Tests~/Contracts.csproj\n      - run: python verify.py")
        files = {".github/workflows/ci.yml": workflow, "Tests~/Contracts.csproj": b"<Project />"}
        report = Report("fixture")
        workflows.static_check(files, report)
        self.assertIn("E_TEST_WORKFLOW", {d.code for d in report.diagnostics})
        with self.assertRaisesRegex(workflows.WorkflowError, "no executed workflow"):
            prepush.inventory(files, "org/repo", "a" * 40)
        jobs, _ = prepush.inventory({".github/workflows/ci.yml": workflow}, "org/repo", "a" * 40)
        self.assertTrue(all([c["run"] for c in job["commands"]] == ["python verify.py"] for job in jobs))

    def test_step_os_matrix_and_ref_guards_match_execution_and_lint(self):
        for guard in ("runner.os == 'Windows'", "matrix.os == 'windows-latest'", "github.ref == 'refs/tags/v1.0.0'"):
            workflow = WORKFLOW.replace(b"      - run: python verify.py", ("      - if: " + guard + "\n        run: dotnet run --project Tests~/Contracts.csproj\n      - run: python verify.py").encode())
            files = {".github/workflows/ci.yml": workflow, "Tests~/Contracts.csproj": b"<Project />"}
            jobs, _ = prepush.inventory(files, "org/repo", "a" * 40, tag="v1.0.0")
            for job in jobs:
                expected = (job["os"] == "windows") if not guard.startswith("github") else job["tag"]
                self.assertEqual(any("dotnet run" in c["run"] for c in job["commands"]), expected)
            report = Report("fixture")
            workflows.static_check(files, report)
            self.assertEqual(report.diagnostics, [])

    def test_unknown_step_conditions_fail_closed_in_direct_and_reusable_workflows(self):
        for guard in ("steps.prepare.outputs.ready == 'yes'", "failure()", "cancelled()"):
            workflow = WORKFLOW.replace(b"      - run:", ("      - if: " + guard + "\n        run:").encode())
            for reusable in (False, True):
                files = {".github/workflows/ci.yml": workflow}
                if reusable:
                    files[".github/workflows/ci.yml"] = ("on: [push]\njobs:\n  call:\n    uses: riseongamestudio/upm/.github/workflows/pack-lint.yml@" + "a" * 40 + "\n").encode()
                with patch.object(prepush, "pinned_files", return_value={".github/workflows/pack-lint.yml": workflow}):
                    loader = lambda *args: {".github/workflows/pack-lint.yml": workflow}
                    with self.assertRaisesRegex(workflows.WorkflowError, "condition"):
                        prepush.inventory(files, "org/repo", "b" * 40, loader=loader)
                    report = Report("fixture")
                    workflows.static_check(files, report)
                    self.assertIn("E_WORKFLOW", {d.code for d in report.diagnostics})

    def test_reusable_false_step_cannot_supply_contract_coverage(self):
        pin = "a" * 40
        caller = ("on: [push]\njobs:\n  call:\n    uses: riseongamestudio/upm/.github/workflows/pack-lint.yml@" + pin + "\n").encode()
        child = WORKFLOW.replace(b"      - run: python verify.py", b"      - if: false\n        run: dotnet run --project Tests~/Contracts.csproj\n      - run: python verify.py")
        files = {".github/workflows/ci.yml": caller, "Tests~/Contracts.csproj": b"<Project />"}
        loader = lambda *args: {".github/workflows/pack-lint.yml": child}
        with self.assertRaisesRegex(workflows.WorkflowError, "no executed workflow"):
            prepush.inventory(files, "org/repo", "b" * 40, loader=loader)
        report = Report("fixture")
        with patch.object(prepush, "pinned_files", side_effect=loader):
            workflows.static_check(files, report)
        self.assertIn("E_TEST_WORKFLOW", {d.code for d in report.diagnostics})

    def test_reusable_step_guard_uses_callers_ref_and_native_os(self):
        caller = ("on: [push]\njobs:\n  call:\n    uses: riseongamestudio/upm/.github/workflows/fixtures.yml@" + "a" * 40 + "\n").encode()
        child = WORKFLOW.replace(b"      - run: python verify.py", b"      - if: runner.os == 'Windows'\n        run: python windows.py\n      - if: github.ref_type == 'tag'\n        run: python tag.py\n      - run: python verify.py")
        files = {".github/workflows/ci.yml": caller}
        loader = lambda *args: {".github/workflows/fixtures.yml": child}
        jobs, _ = prepush.inventory(files, "org/repo", "b" * 40, tag="v1.0.0", loader=loader)
        for job in jobs:
            commands = [command["run"] for command in job["commands"]]
            self.assertEqual("python windows.py" in commands, job["os"] == "windows")
            self.assertEqual("python tag.py" in commands, job["tag"])
        report = Report("fixture")
        with patch.object(prepush, "pinned_files", side_effect=loader):
            workflows.static_check(files, report)
        self.assertEqual(report.diagnostics, [])

    def test_wsl_transport_never_exposes_multiline_source_to_a_shell(self):
        def response(command, **kwargs):
            stream = io.StringIO()
            writer = prepush.prepush_protocol.Writer(stream, command[-2])
            writer.emit("phase", phase="bootstrap")
            writer.emit("result", payloadSha256=command[-1], report={"ok": True})
            return subprocess.CompletedProcess(command, 0, stream.getvalue().encode(), b'')
        with patch.object(prepush.subprocess, "run", side_effect=response) as run:
            self.assertTrue(prepush.run_host(b"payload", {"transport": ["wsl", "-d", "fixture"], "python": "/python3.11"}, "linux")["ok"])
        command = run.call_args.args[0]
        self.assertIn("--exec", command)
        code = command[command.index("-c") + 1]
        self.assertNotIn("\n", code)
        self.assertNotIn("$", code)
        self.assertNotIn("def execute", code)
        self.assertLess(len(code), 8192)
        import zipfile
        with zipfile.ZipFile(io.BytesIO(run.call_args.kwargs["input"])) as payload:
            self.assertIn(b"def execute", payload.read("worker.py"))
            self.assertIn(b"--no-optional-locks", payload.read("git_process.py"))

    def test_invalid_transport_report_preserves_redacted_diagnostics_and_blocks(self):
        for stdout in (b"transport disconnected", b"[]"):
            payload = io.BytesIO()
            import zipfile
            with zipfile.ZipFile(payload, "w"):
                pass
            result = subprocess.CompletedProcess([], 17, stdout, b"native host stopped ghp_fixturecredential")
            with patch.object(prepush.subprocess, "run", return_value=result), self.assertRaises(release.ReleaseError) as raised:
                prepush.run_host(payload.getvalue(), {"transport": ["wsl", "-d", "fixture"]}, "linux")
            self.assertEqual(raised.exception.exit_code, 5)
            message = str(raised.exception)
            self.assertIn('"exitCode": 17', message)
            self.assertIn("native host stopped", message)
            self.assertIn("[REDACTED]", message)
            self.assertNotIn("ghp_fixturecredential", message)

    def test_every_job_matrix_and_reusable_at_exact_pin(self):
        pin = "a" * 40
        caller = ("on: [push]\njobs:\n  call:\n    uses: riseongamestudio/upm/.github/workflows/fixtures.yml@" + pin + "\n").encode()
        loader_calls = []
        def load(repo, sha):
            loader_calls.append((repo, sha))
            return {".github/workflows/fixtures.yml": WORKFLOW}
        jobs, pins = prepush.inventory({".github/workflows/ci.yml": caller}, "org/repo", "b" * 40, loader=load)
        self.assertEqual({j["os"] for j in jobs}, {"windows", "macos", "linux"})
        self.assertEqual(len(jobs), 3)
        self.assertEqual(loader_calls, [("riseongamestudio/upm", pin)])
        self.assertEqual(set(pins), {pin})

    def test_missing_native_equivalent_fails_lint(self):
        bad = WORKFLOW.replace(b"run: python verify.py", b"uses: unknown/action@v1").replace(
            b"${{ matrix.os }}", b"[self-hosted, Windows]")
        report = Report("fixture")
        workflows.static_check({".github/workflows/ci.yml": bad}, report)
        self.assertIn("E_WORKFLOW", {d.code for d in report.diagnostics})
        with self.assertRaisesRegex(workflows.WorkflowError, "no local equivalent"):
            prepush.inventory({".github/workflows/ci.yml": bad}, "org/repo", "b" * 40)

    def test_contract_project_requires_execution_not_restore_comment_or_build(self):
        project = "Tests~/ActionContracts/Checks.csproj"
        files = {".github/workflows/ci.yml": WORKFLOW, project: b"<Project />"}
        for command in ("dotnet restore " + project, "dotnet build " + project, "# dotnet run --project " + project,
                        'echo "dotnet run --project ' + project + '"'):
            files[".github/workflows/ci.yml"] = WORKFLOW.replace(b"python verify.py", json.dumps(command).encode())
            report = Report("fixture")
            workflows.static_check(files, report)
            self.assertIn("E_TEST_WORKFLOW", {d.code for d in report.diagnostics})
        files[".github/workflows/ci.yml"] = WORKFLOW.replace(b"python verify.py", ("dotnet run --project " + project).encode())
        report = Report("fixture")
        workflows.static_check(files, report)
        self.assertEqual(report.diagnostics, [])
        self.assertEqual(len(prepush.inventory(files, "org/repo", "b" * 40)[0]), 3)

    def test_literal_script_execution_covers_project_and_prevents_orphans(self):
        files = {".github/workflows/ci.yml": WORKFLOW.replace(b"python verify.py", b"./tools/contracts.ps1"),
                 "tools/contracts.ps1": b"dotnet run --project Tests~/Contracts.csproj\n",
                 "Tests~/Contracts.csproj": b"<Project />"}
        self.assertEqual(workflows.coverage(files, [{"run": "./tools/contracts.ps1", "shell": "pwsh"}]), [])

    def test_metadata_test_projects_and_working_directory_are_covered(self):
        from test_workflow_execution import VSTEST
        files = {"Checks.csproj": VSTEST,
                 "Tests~/Cases/Runner.csproj": b"<Project />"}
        self.assertEqual(set(workflows.coverage(files, [])), set(files))
        commands = ["dotnet test Checks.csproj", {"run": "dotnet run --project Runner.csproj", "cwd": "Tests~/Cases"}]
        self.assertEqual(workflows.coverage(files, commands), [])

    def test_filters_do_not_omit_tag_jobs_or_matrix_includes(self):
        value = workflows.parse(WORKFLOW)
        value["on"] = {"push": {"branches": ["main"], "tags": ["**"], "paths": ["Runtime/**"]}}
        self.assertTrue(workflows.push_enabled(value, "com.riseon.foo/1.0.0", tag=True, changed=[]))
        self.assertFalse(workflows.push_enabled(value, "main", changed=["README.md"]))
        rows = workflows.matrix({"strategy": {"matrix": {"os": ["windows-latest"], "include": [{"os": "macos-latest"}]}}})
        self.assertEqual(len(rows), 2)
        include_only = workflows.matrix({"strategy": {"matrix": {"include": [{"os": "windows-latest"}, {"os": "macos-latest"}]}}})
        self.assertEqual(len(include_only), 2)

    def test_false_condition_cannot_claim_test_coverage(self):
        workflow = WORKFLOW.replace(b"    runs-on:", b"    if: false\n    runs-on:")
        files = {".github/workflows/ci.yml": workflow, "Tests~/Contracts.csproj": b"<Project />"}
        report = Report("fixture")
        workflows.static_check(files, report)
        self.assertIn("E_TEST_WORKFLOW", {d.code for d in report.diagnostics})

    def test_repository_guard_is_listed_as_a_valid_skip(self):
        workflow = WORKFLOW.replace(b"    runs-on:", b"    if: github.repository != 'org/repo'\n    runs-on:")
        jobs, _ = prepush.inventory({".github/workflows/ci.yml": workflow}, "org/repo", "a" * 40)
        self.assertEqual(len(jobs), 3)
        self.assertTrue(all(j["conditionSkipped"] for j in jobs))


class PrepushFlowTests(TemporaryFixture):
    def setUp(self):
        super().setUp()
        fixture(self.root)
        path = self.root / ".github/workflows/ci.yml"
        path.parent.mkdir(parents=True)
        path.write_bytes(WORKFLOW)
        release.git(self.root, "add", ".github/workflows/ci.yml")
        release.git(self.root, "commit", "-m", "CI")
        self.sha = release.current(self.root)

    def fake_host(self, payload, settings, os_key):
        import zipfile
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            plan = json.loads(archive.read("plan.json"))
        rows = []
        for job_index, job in enumerate(plan["jobs"]):
            identity = {k: job[k] for k in ("workflow", "job", "matrix", "os")}
            identity.update(ref=job["refName"], exitCode=0, jobIndex=job_index)
            rows.extend(dict(identity, command=c["run"], commandIndex=i) for i, c in enumerate(job["commands"]))
            rows.append(dict(identity, state="JOB_VERIFIED"))
        return {"ok": True, "sha": plan["sha"], "os": os_key, "results": rows}

    def test_every_os_green_produces_sha_bound_evidence(self):
        with patch.object(prepush, "hosts", return_value={os: {} for os in ("windows", "macos", "linux")}), patch.object(prepush, "run_host", side_effect=self.fake_host) as run:
            result = prepush.verify(self.root)
        self.assertTrue(result["ok"])
        self.assertEqual(result["sha"], self.sha)
        self.assertEqual(run.call_count, 3)
        self.assertEqual(result["repetitions"], 1)
        self.assertEqual([(r["os"], r["repetition"]) for r in result["results"]],
                         [(os, 1) for os in ("linux", "macos", "windows")])

    def test_cli_execution_modes_reach_inventory_planning_and_native_execution(self):
        hosted = self.root / ".github/workflows/ci.yml"
        hosted.write_bytes(b"on: [push]\njobs:\n  hosted:\n    runs-on: ubuntu-latest\n    steps:\n      - uses: vendor/hosted-only@v1\n      - run: python hosted.py\n")
        native = hosted.with_name("native.yml")
        native.write_bytes(b"on: [push]\njobs:\n  native:\n    runs-on: [self-hosted, windows]\n    steps:\n      - run: python native.py\n")
        release.git(self.root, "add", ".github/workflows")
        release.git(self.root, "commit", "-m", "Separate hosted and native workflows")
        for mode, plan in (("--native", False), ("--native", True), ("--hosted", True)):
            with self.subTest(mode=mode, plan=plan), patch.object(prepush, "hosts", return_value={"windows": {}}), \
                    patch.object(prepush, "run_host", side_effect=self.fake_host) as run, \
                    patch("sys.stdout", new_callable=io.StringIO) as output:
                args = cli.create_parser().parse_args(["prepush", mode, "--root", str(self.root)] +
                                                     (["--plan"] if plan else []))
                self.assertEqual(args.func(args), 0)
                result = json.loads(output.getvalue())
                expected = ["native"] if mode == "--native" else ["hosted", "native"]
                self.assertEqual([job["job"] for job in result["jobs"]], expected)
                self.assertEqual({job["os"] for job in result["jobs"]},
                                 {"windows"} if mode == "--native" else {"linux", "windows"})
                self.assertEqual(run.call_count, 0 if plan else 1)
                if not plan:
                    self.assertEqual(run.call_args.args[2], "windows")
                    self.assertTrue(result["ok"])

    def test_failed_or_missing_native_run_blocks_green_evidence(self):
        for bad in ("failed", "missing", "contradictory"):
            calls = []
            def run(payload, settings, os_key):
                calls.append(os_key)
                report = self.fake_host(payload, settings, os_key)
                if len(calls) == 2:
                    if bad == "failed":
                        report["ok"] = False
                    elif bad == "missing":
                        report["results"] = []
                    else:
                        report["results"].append({"exitCode": 1})
                return report
            with patch.object(prepush, "hosts", return_value={os: {} for os in ("windows", "macos", "linux")}), patch.object(prepush, "run_host", side_effect=run), self.assertRaises(release.ReleaseError):
                prepush.verify(self.root)
            self.assertEqual(len(calls), 2)

    def native_jobs(self, scripts, *, settings=None, step_env=None, transport=False, runner=None):
        guard_user_wide_state(self)
        import zipfile
        os_key = {"win32": "windows", "darwin": "macos", "linux": "linux"}[sys.platform]
        (self.root / "tracked.txt").write_text("original", encoding="utf-8")
        release.git(self.root, "add", "tracked.txt")
        release.git(self.root, "commit", "-m", "Native isolation fixture")
        sha = release.current(self.root)
        bundle = self.root.parent / "native.bundle"
        release.git(self.root, "bundle", "create", str(bundle), "--all")
        jobs = [{"workflow": "ci.yml", "job": str(i), "matrix": {}, "tag": False, "refName": "main",
                 "context": {}, "timeout": 120, "commands": [{"run": s, "shell": "python", "env": dict({"RISEON_ANALYZER_DOTNET": "dotnet"}, **(step_env or {}))} for s in steps]}
                for i, steps in enumerate(scripts)]
        if runner:
            for job in jobs:
                job["runner"] = runner
        payload = io.BytesIO()
        with zipfile.ZipFile(payload, "w") as archive:
            archive.write(bundle, "repo.bundle")
            if not transport:
                archive.write(Path(prepush.__file__).with_name("git_process.py"), "git_process.py")
                archive.writestr("support/__init__.py", b"")
                for name in ("dotnet_process.py", "user_state.py"):
                    archive.write(Path(prepush.__file__).with_name(name), "support/" + name)
            archive.writestr("plan.json", json.dumps({"os": os_key, "sha": sha, "repository": "org/repo", "jobs": jobs}))
        settings = settings or {"env": {"RISEON_ANALYZER_DOTNET": "disabled"}}
        return (prepush.run_host(payload.getvalue(), settings, os_key) if transport else
                prepush_worker.execute(payload.getvalue(), settings))

    def test_licensed_profile_applies_only_to_native_unity_runner(self):
        account = {"USERPROFILE": "account-profile", "LOCALAPPDATA": "account-local", "HOME": "do-not-share", "APPDATA": "do-not-share"}
        unity = {"runner": ["self-hosted", "Windows", "riseon-unity"]}
        self.assertEqual(prepush_worker.licensed_windows_profile(unity, "windows", account),
                         {"USERPROFILE": "account-profile", "LOCALAPPDATA": "account-local"})
        for system, labels in [("linux", unity["runner"]), ("macos", unity["runner"]),
                               ("windows", "windows-latest"), ("windows", ["self-hosted", "Windows"])]:
            self.assertEqual(prepush_worker.licensed_windows_profile({"runner": labels}, system, account), {})

    @unittest.skipUnless(sys.platform == "win32", "Windows licensed runner")
    def test_native_unity_runner_preserves_license_paths_and_sdk_isolation(self):
        expected = {name: os.environ[name] for name in ("USERPROFILE", "LOCALAPPDATA")}
        script = """import json, os, pathlib
expected = EXPECTED
assert {name: os.environ[name] for name in expected} == expected
home = pathlib.Path(os.environ['DOTNET_CLI_HOME'])
assert home.name == 'dotnet-home' and home.parent.name.startswith('job-')
assert pathlib.Path(os.environ['HOME']) == home
assert pathlib.Path(os.environ['APPDATA']).is_relative_to(home)
assert pathlib.Path(os.environ['NUGET_PACKAGES']).is_relative_to(os.environ['RUNNER_TEMP'])
assert os.environ['DOTNET_ADD_GLOBAL_TOOLS_TO_PATH'] == 'false'
assert os.environ['DOTNET_GENERATE_ASPNET_CERTIFICATE'] == 'false'
print('LICENSE_PROFILE_WITH_ISOLATED_SDK')
""".replace("EXPECTED", repr(expected))
        hostile = {"USERPROFILE": str(self.root / "not-the-account"), "LOCALAPPDATA": str(self.root / "empty-license-cache")}
        report = self.native_jobs([[script]], settings={"python": sys.executable, "env": hostile},
                                  step_env=hostile, transport=True, runner=["self-hosted", "Windows", "riseon-unity"])
        self.assertTrue(report["ok"], report)
        self.assertIn("LICENSE_PROFILE_WITH_ISOLATED_SDK", report['results'][0]['log'])

    def test_native_generated_outputs_cannot_cross_job_boundary(self):
        report = self.native_jobs([["from pathlib import Path; Path('shared.txt').write_text('generated')"],
                                   ["from pathlib import Path; Path('shared.txt').read_text()"]])
        self.assertFalse(report["ok"])
        self.assertIn("FileNotFoundError", report["results"][-1]["log"])

    def test_native_tracked_source_mutations_cannot_cross_job_boundary(self):
        report = self.native_jobs([["from pathlib import Path; Path('tracked.txt').write_text('changed')"],
                                   ["from pathlib import Path; assert Path('tracked.txt').read_text() == 'changed'"]])
        self.assertFalse(report["ok"])
        self.assertIn("AssertionError", report["results"][-1]["log"])

    def test_native_steps_share_outputs_but_jobs_have_clean_checkout_venv_and_temp(self):
        prepare = "from pathlib import Path; import site, os; Path('shared.txt').write_text('generated'); Path('tracked.txt').write_text('changed'); Path(site.getsitepackages()[0], 'other_job.py').write_text('value = 42'); Path(os.environ['RUNNER_TEMP'], 'output.txt').write_text('temp'); Path.home().joinpath('output.txt').write_text('home')"
        same_job = "from pathlib import Path; import other_job, os; assert os.environ['RISEON_ANALYZER_DOTNET'] == 'dotnet'; assert other_job.value == 42; assert Path('shared.txt').read_text() == 'generated'; assert Path('tracked.txt').read_text() == 'changed'; assert Path(os.environ['RUNNER_TEMP'], 'output.txt').exists(); assert Path.home().joinpath('output.txt').exists()"
        next_job = "from pathlib import Path; import importlib.util, os; assert importlib.util.find_spec('other_job') is None; assert not Path('shared.txt').exists(); assert Path('tracked.txt').read_text() == 'original'; assert not Path(os.environ['RUNNER_TEMP'], 'output.txt').exists(); assert not Path.home().joinpath('output.txt').exists(); assert Path(os.environ['NUGET_PACKAGES']).is_relative_to(os.environ['RUNNER_TEMP']); assert Path(os.environ['PIP_CACHE_DIR']).is_relative_to(os.environ['RUNNER_TEMP'])"
        report = self.native_jobs([[prepare, same_job], [next_job]])
        self.assertTrue(report["ok"], report)

    @unittest.skipUnless(os.environ.get("RISEON_ANALYZER_DOTNET"), "Set RISEON_ANALYZER_DOTNET for cold SDK worker regression")
    def test_native_sdk_cold_home_is_safe_despite_host_and_workflow_overrides(self):
        sdk = os.environ["RISEON_ANALYZER_DOTNET"]
        hostile = {"DOTNET_ADD_GLOBAL_TOOLS_TO_PATH": "true", "DOTNET_GENERATE_ASPNET_CERTIFICATE": "true",
                   "DOTNET_CLI_HOME": str(self.root / "escape"), "APPDATA": str(Path.home()),
                   "HOME": str(Path.home()), "USERPROFILE": str(Path.home()),
                   "GIT_TERMINAL_PROMPT": "1", "GCM_INTERACTIVE": "Always", "GIT_ASKPASS": "prompt"}
        script = """import json, os, pathlib, subprocess
home = pathlib.Path(os.environ['DOTNET_CLI_HOME'])
assert home.name == 'dotnet-home' and home.parent.name.startswith('job-')
assert not list(home.rglob('*.dotnetFirstUseSentinel')), 'Expected a cold SDK home'
assert os.environ['DOTNET_ADD_GLOBAL_TOOLS_TO_PATH'] == 'false'
assert os.environ['DOTNET_GENERATE_ASPNET_CERTIFICATE'] == 'false'
assert pathlib.Path(os.environ['HOME']) == home
assert pathlib.Path(os.environ['APPDATA']).is_relative_to(home)
assert pathlib.Path(os.environ['USERPROFILE']).parent == home.parent
assert pathlib.Path(os.environ['NUGET_HTTP_CACHE_PATH']).is_relative_to(home)
assert pathlib.Path(os.environ['NUGET_PLUGINS_CACHE_PATH']).is_relative_to(home)
assert os.environ['RISEON_ANALYZER_DOTNET'] == 'dotnet'
assert [os.environ[key] for key in ('GIT_TERMINAL_PROMPT', 'GCM_INTERACTIVE', 'GIT_ASKPASS')] == ['0', 'Never', '']
pathlib.Path('global.json').write_text(json.dumps({'sdk': {'version': '8.0.408', 'rollForward': 'disable'}}))
pathlib.Path('Probe.csproj').write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net8.0</TargetFramework><NuGetAudit>false</NuGetAudit><EnableDefaultCompileItems>false</EnableDefaultCompileItems></PropertyGroup></Project>')
result = subprocess.run([SDK, 'build', 'Probe.csproj', '--disable-build-servers', '-p:UseSharedCompilation=false'], capture_output=True, text=True, timeout=120)
print(result.stdout + result.stderr)
assert result.returncode == 0
assert list(home.rglob('*.dotnetFirstUseSentinel')), 'Build must execute first-run initialization'
print('COLD_SDK_SAFE')
""".replace('SDK,', repr(sdk) + ',')
        # Cover inherited environment, host config and per-step workflow overrides,
        # with two cold jobs through the actual transported support payload.
        inherited = ("DOTNET_ADD_GLOBAL_TOOLS_TO_PATH", "DOTNET_GENERATE_ASPNET_CERTIFICATE",
                     "GIT_TERMINAL_PROMPT", "GCM_INTERACTIVE", "GIT_ASKPASS")
        with patch.dict(os.environ, {key: hostile[key] for key in inherited}):
            report = self.native_jobs([[script], [script]], settings={"python": sys.executable, "env": hostile},
                                      step_env=hostile, transport=True)
        self.assertTrue(report["ok"], report)
        self.assertEqual(sum('COLD_SDK_SAFE' in r.get('log', '') for r in report['results']), 2)

    def test_missing_host_is_failure_before_any_execution(self):
        with patch.object(prepush, "hosts", return_value={"windows": {}}), patch.object(prepush, "run_host") as run, self.assertRaisesRegex(release.ReleaseError, "Missing hosts.*linux.*macos"):
            prepush.verify(self.root)
        run.assert_not_called()

    def test_one_os_red_or_incomplete_never_passes(self):
        for fake in (release.ReleaseError("E_PREPUSH_FAILED", "macos red", 3), {"ok": True, "sha": "wrong", "os": "linux"}, {"ok": True, "sha": None, "os": "linux"}):
            with patch.object(prepush, "hosts", return_value={os: {} for os in ("windows", "macos", "linux")}), patch.object(prepush, "run_host", side_effect=fake if isinstance(fake, Exception) else lambda *a: fake), self.assertRaises(release.ReleaseError):
                prepush.verify(self.root)

    def test_wrong_sha_and_dirty_checkout_fail_before_host(self):
        with self.assertRaisesRegex(release.ReleaseError, "E_PREPUSH_SHA"):
            prepush.verify(self.root, expected_sha="f" * 40)
        (self.root / "uncommitted").write_bytes(b"dirty")
        with self.assertRaisesRegex(release.ReleaseError, "E_PREPUSH_DIRTY"):
            prepush.verify(self.root)

    def test_native_worker_runs_real_committed_commands_in_disposable_checkout(self):
        guard_user_wide_state(self)
        os_key, runner = {"win32": ("windows", "windows-latest"), "darwin": ("macos", "macos-latest"),
                          "linux": ("linux", "ubuntu-latest")}[sys.platform]
        path = self.root / ".github/workflows/ci.yml"
        workflow = ("on: [push]\njobs:\n  native:\n    runs-on: " + runner + "\n    steps:\n      - shell: python\n        run: |\n          import os, pathlib, subprocess\n          assert subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip() == os.environ['GITHUB_SHA']\n          print(pathlib.Path.cwd())\n").encode()
        path.write_bytes(workflow)
        release.git(self.root, "add", ".github/workflows/ci.yml")
        release.git(self.root, "commit", "-m", "Native worker")
        with patch.object(prepush, "hosts", return_value={os_key: {"python": sys.executable}}):
            result = prepush.verify(self.root)
        self.assertTrue(result["ok"])
        checkout = Path(result["results"][0]["results"][0]["log"].strip())
        self.assertNotEqual(checkout, self.root)
        self.assertFalse(checkout.exists())

    @unittest.skipUnless(os.environ.get("RISEON_ANALYZER_DOTNET"), "Set RISEON_ANALYZER_DOTNET for console contract regression")
    def test_console_contract_test_noop_is_rejected_and_run_reaches_failing_main(self):
        guard_user_wide_state(self)
        from riseon.dotnet_process import dotnet_env
        sdk = os.environ["RISEON_ANALYZER_DOTNET"]
        os_key, runner = {"win32": ("windows", "windows-latest"), "darwin": ("macos", "macos-latest"),
                          "linux": ("linux", "ubuntu-latest")}[sys.platform]
        project = "Tests~/ActionContracts/Checks.csproj"
        directory = self.root / "Tests~/ActionContracts"
        directory.mkdir(parents=True)
        (self.root / ".gitignore").write_text("**/bin/\n**/obj/\n", encoding="utf-8")
        (directory / "Checks.csproj").write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType><TargetFramework>net8.0</TargetFramework><NuGetAudit>false</NuGetAudit><UseSharedCompilation>false</UseSharedCompilation></PropertyGroup></Project>', encoding="utf-8")
        (directory / "Program.cs").write_bytes(b'\xef\xbb\xbfusing System;\r\ninternal static class Program\r\n{\r\n    private static int Main()\r\n    {\r\n        try { Console.WriteLine("CONTRACT_EXECUTED"); return 42; }\r\n        catch (Exception error) { Console.Error.WriteLine(error); return 1; }\r\n    }\r\n}')
        path = self.root / ".github/workflows/ci.yml"
        def commit_command(argv):
            source = "import subprocess\nsubprocess.check_call(" + repr(argv) + ")\n"
            workflow = {"on": ["push"], "jobs": {"contracts": {"runs-on": runner, "steps": [{"shell": "python", "run": source}]}}}
            path.write_text(json.dumps(workflow), encoding="utf-8")
            release.git(self.root, "add", ".gitignore", project, "Tests~/ActionContracts/Program.cs", ".github/workflows/ci.yml")
            release.git(self.root, "commit", "-m", "Contract execution")
        commit_command(["dotnet", "test", project])
        from riseon.validate import read_ref
        report = Report("fixture")
        workflows.static_check(read_ref(self.root, "HEAD"), report)
        self.assertIn("E_TEST_WORKFLOW", {d.code for d in report.diagnostics})
        with self.assertRaisesRegex(release.ReleaseError, "E_PREPUSH_LINT"):
            prepush.verify(self.root)
        # Demonstrate why exit zero alone is insufficient, using the actual SDK.
        result = subprocess.run([sdk, "test", project], cwd=self.root,
                                env=dotnet_env(DOTNET_CLI_HOME=str(Path(self.temp.name) / "sdk-home")),
                                capture_output=True, timeout=180)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn(b"CONTRACT_EXECUTED", result.stdout + result.stderr)
        self.assertEqual(release.git(self.root, "status", "--porcelain").stdout, b"")
        commit_command(["dotnet", "run", "--project", project])
        settings = {"schemaVersion": 1, "hosts": {os_key: {"python": sys.executable,
                    "path": [str(Path(sdk).resolve().parent)] if sdk != "dotnet" else [], "timeout": 300}}}
        config = Path(self.temp.name) / "hosts.json"
        config.write_text(json.dumps(settings), encoding="utf-8")
        with self.assertRaisesRegex(release.ReleaseError, "E_PREPUSH_FAILED") as raised:
            prepush.verify(self.root, config_path=config)
        message = str(raised.exception)
        self.assertIn("CONTRACT_EXECUTED", message)
        self.assertIn("exit status 42", message)

    def test_plan_is_never_green_evidence(self):
        self.assertFalse(prepush.verify(self.root, plan_only=True)["ok"])

    def test_hosted_receipt_waits_for_exact_rc_sha_once(self):
        seen = []
        response = {"total_count": 1, "workflow_runs": [{
            "id": 7, "name": "Fixture CI", "path": ".github/workflows/ci.yml",
            "head_sha": self.sha, "head_branch": "rc/1.0.0", "event": "push",
            "status": "completed", "conclusion": "success", "html_url": "https://example/run/7"}]}
        def api(repository, endpoint):
            seen.append((repository, endpoint))
            return response
        with patch.object(prepush, "_hosted_runs") as wait, patch.object(release, "verify_origin"):
            wait.return_value = {"state": "HOSTED_VERIFIED", "sha": self.sha, "branch": "rc/1.0.0", "runs": []}
            result = prepush.verify_hosted(self.root, version="1.0.0", expected_sha=self.sha, push=False,
                                           api_func=api)
        self.assertEqual(result["branch"], "rc/1.0.0")
        self.assertEqual(result["repetitions"], 1)
        wait.assert_called_once()

    def test_hosted_inventory_ignores_other_sha_and_branch_runs(self):
        workflow = {"on": ["push"], "jobs": {"ci": {"runs-on": "ubuntu-latest", "steps": [{"run": "python verify.py"}]}}}
        files = {".github/workflows/ci.yml": json.dumps(workflow).encode()}
        runs = [{"id": 1, "path": ".github/workflows/ci.yml", "head_sha": "b" * 40,
                 "head_branch": "rc/1.0.0", "event": "push", "status": "completed", "conclusion": "success"},
                {"id": 2, "path": ".github/workflows/ci.yml", "head_sha": "a" * 40,
                 "head_branch": "main", "event": "push", "status": "completed", "conclusion": "success"}]
        with self.assertRaisesRegex(release.ReleaseError, "did not complete"):
            prepush._hosted_runs("org/repo", "a" * 40, "rc/1.0.0", files,
                                 timeout=0, poll=0, api_func=lambda *_: {"workflow_runs": runs})
