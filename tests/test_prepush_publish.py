"""Offline native publisher translation and real immutable-plan validation."""
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import shlex
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from riseon import prepush, prepush_worker, release, workflows
from test_release_init import NAME, REPO, TemporaryFixture, fixture
from test_tooling import good, write

ROOT = Path(__file__).resolve().parents[1]
PUBLISH = ('python .upm/pack_release.py "$GITHUB_REF_NAME" '
           '--plan-receipt "$RUNNER_TEMP/release-plan.json" --request-index '
           '--receipt "$RUNNER_TEMP/release-receipt.json"')
LEGACY = ('python .upm/pack_release.py "$GITHUB_REF_NAME" --request-index '
          '--receipt "$RUNNER_TEMP/release-receipt.json"')
PLAN = ('python .upm/pack_release.py "$GITHUB_REF_NAME" --create-plan '
        '--receipt "$RUNNER_TEMP/release-plan.json"')


class PublisherTranslationTests(unittest.TestCase):
    def commands(self, runs, native=True):
        return prepush.commands_for({}, {"steps": [{"run": run} for run in runs]},
                                    {"runner.os": "Linux"}, native=native)

    def test_current_pinned_reusable_keeps_all_validation_and_consumes_plan(self):
        pin = "a" * 40
        path = ".github/workflows/pack-release.yml"
        reusable = (ROOT / path).read_bytes()
        caller = ("on:\n  push:\n    tags: ['**']\njobs:\n  release:\n    uses: "
                  "riseongamestudio/upm/" + path + "@" + pin +
                  "\n    with:\n      tooling-sha: " + pin + "\n").encode()
        jobs, _ = prepush.inventory({".github/workflows/release.yml": caller}, REPO, "b" * 40,
                                   tag="v1.0.0", loader=lambda *args: {path: reusable})
        self.assertEqual(len(jobs), 1)
        commands = jobs[0]["commands"]
        self.assertEqual(len(commands), 5)
        self.assertIn("sys.version_info", commands[0]["run"])
        self.assertIn("digest.hexdigest()", commands[1]["run"])
        self.assertEqual(commands[2]["run"], "python -m pip install -r .upm/tools/riseon/requirements.txt")
        self.assertEqual(commands[3]["run"], PLAN)
        self.assertEqual(commands[4]["run"], PUBLISH.replace(
            '--request-index --receipt "$RUNNER_TEMP/release-receipt.json"', '--dry-run'))
        self.assertFalse(any("--request-index" in c["run"] for c in commands))
        self.assertFalse({"GH_TOKEN", "GITHUB_TOKEN", "UPM_INDEX_TOKEN"} & set(commands[4]["env"]))

    def test_legacy_publisher_still_has_checked_dry_run(self):
        self.assertEqual(self.commands([LEGACY])[0]["run"],
                         'python .upm/pack_release.py "$GITHUB_REF_NAME" --dry-run')

    def test_hosted_inventory_preserves_real_publisher(self):
        self.assertEqual(self.commands([PLAN, PUBLISH], native=False)[1]["run"], PUBLISH)

    def test_unrecognized_publisher_forms_fail_closed(self):
        for command in (PUBLISH.replace(' --request-index', ''),
                        'python .upm/pack_release.py "$GITHUB_REF_NAME"'):
            with self.subTest(command=command), self.assertRaisesRegex(
                    workflows.WorkflowError, "read-only local equivalent"):
                self.commands([command])

    def test_expansion_is_checked_before_native_execution(self):
        for command, context in (
                ('python other.py ${{ inputs.mode }}', {'inputs.mode': '--request-index'}),
                ('git ${{ inputs.operation }} origin main', {'inputs.operation': 'push'})):
            with self.subTest(command=command), self.assertRaisesRegex(
                    workflows.WorkflowError, "read-only local equivalent"):
                prepush.commands_for({}, {"steps": [{"run": command}]},
                                     {"runner.os": "Linux", **context})
        commands = prepush.commands_for({}, {"steps": [{"run": '${{ inputs.publisher }}'}]},
                                       {"runner.os": "Linux", "inputs.publisher": PUBLISH})
        self.assertEqual(commands[0]["run"], PUBLISH.replace(
            '--request-index --receipt "$RUNNER_TEMP/release-receipt.json"', '--dry-run'))

    def test_unknown_index_requests_and_remote_writes_fail_closed(self):
        for command in ('--request-index', '  --request-index', 'python other.py --request-index',
                        'python other.py "--request-index"', 'python other.py --request-index=true',
                        PUBLISH + ' --unknown', PUBLISH + '\necho done',
                        'git push origin main', 'gh release create v1.0.0', 'gh workflow run index.yml'):
            with self.subTest(command=command), self.assertRaisesRegex(
                    workflows.WorkflowError, "read-only local equivalent"):
                self.commands([command])


    def test_nested_input_expressions_cannot_create_commands_after_guard(self):
        for value in ('git push origin main', 'python .upm/pack_release.py "$GITHUB_REF_NAME"',
                      PUBLISH, 'gh release create v1.0.0'):
            context = {"runner.os": "Linux", "inputs.first": "${{ inputs.second }}",
                       "inputs.second": value}
            with self.subTest(value=value), self.assertRaisesRegex(
                    workflows.WorkflowError, "Nested Actions expressions"):
                prepush.commands_for({}, {"steps": [{"run": "${{ inputs.first }}"}]}, context)

    def test_runner_paths_and_supported_environment_remain_deferred(self):
        context = {"runner.os": "Linux", "inputs.value": "supported-value"}
        job = {"steps": [{"run": 'python validate.py "${{runner.temp}}" "${{ github.workspace }}"',
                          "working-directory": "${{ github.workspace }}/checks",
                          "env": {"VALUE": "${{ inputs.value }}", "OUTPUT": "${{ runner.temp }}/result"}}]}
        command = prepush.commands_for({}, job, context)[0]
        self.assertEqual(command["run"], 'python validate.py "${{ runner.temp }}" "${{ github.workspace }}"')
        self.assertEqual(command["cwd"], "${{ github.workspace }}/checks")
        self.assertEqual(command["env"], {"VALUE": "supported-value", "OUTPUT": "${{ runner.temp }}/result"})
        bound = {"runner.temp": "/isolated/runner", "github.workspace": "/isolated/workspace"}
        self.assertEqual(prepush_worker.bind_runner_paths(command["run"], bound),
                         'python validate.py "/isolated/runner" "/isolated/workspace"')
        self.assertEqual(prepush_worker.bind_runner_paths(command["cwd"], bound), "/isolated/workspace/checks")
        self.assertEqual(prepush_worker.bind_runner_paths(command["env"]["VALUE"], bound), "supported-value")
        self.assertEqual(prepush_worker.bind_runner_paths(command["env"]["OUTPUT"], bound), "/isolated/runner/result")

    def test_worker_never_reinterprets_inputs_even_if_present_in_context(self):
        for value in ('git push origin main', 'python .upm/pack_release.py "$GITHUB_REF_NAME"'):
            context = {"runner.temp": "/runner", "github.workspace": "/workspace", "inputs.second": value}
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "Unresolved worker expression"):
                prepush_worker.bind_runner_paths("${{ inputs.second }}", context)


class ImmutablePlanValidationTests(TemporaryFixture):
    def setUp(self):
        super().setUp()
        fixture(self.root)
        write(self.root, {"CHANGELOG.md": good()["CHANGELOG.md"]})
        release.git(self.root, "add", "CHANGELOG.md")
        release.git(self.root, "commit", "-m", "Ready offline fixture")
        release.git(self.root, "tag", "v1.0.0")
        self.commit = release.current(self.root)
        self.runner = Path(self.temp.name) / "runner with spaces"
        self.runner.mkdir()
        self.plan = self.runner / "release-plan.json"
        spec = importlib.util.spec_from_file_location("offline_pack_release", ROOT / "pack_release.py")
        self.publisher = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.publisher)
        # These are tripwires, not successful API/validator doubles. All Git,
        # source validation, archive creation and plan checks remain real.
        for target in ("socket.socket.connect", "urllib.request.urlopen", "riseon.release.api",
                       "riseon.release.remote_commit"):
            guard = patch(target, side_effect=AssertionError("Offline validation attempted remote access"))
            guard.start()
            self.addCleanup(guard.stop)

    def invoke(self, command):
        argv = shlex.split(command)
        self.assertEqual(argv[:2], ["python", ".upm/pack_release.py"])
        self.assertTrue("--create-plan" in argv or "--dry-run" in argv)
        self.assertNotIn("--request-index", argv)
        argv = [arg.replace("$GITHUB_REF_NAME", "v1.0.0").replace("$RUNNER_TEMP", str(self.runner))
                for arg in argv[2:]]
        stream = io.StringIO()
        with contextlib.redirect_stdout(stream):
            code = self.publisher.main(argv + ["--root", str(self.root), "--repository", REPO])
        return code, json.loads(stream.getvalue())

    def translated(self):
        return prepush.commands_for({}, {"steps": [{"run": PLAN}, {"run": PUBLISH}]},
                                    {"runner.os": "Linux"})

    def create_plan(self):
        commands = self.translated()
        with patch.object(release, "validate", wraps=release.validate) as validate:
            code, result = self.invoke(commands[0]["run"])
        self.assertEqual(code, 0, result)
        self.assertEqual(result["state"], "PLAN_VERIFIED")
        self.assertEqual(validate.call_count, 2)
        self.assertFalse(validate.call_args_list[0].kwargs.get("archive", False))
        self.assertTrue(validate.call_args_list[1].kwargs["archive"])
        return commands

    def test_real_plan_and_translated_dry_run_validate_without_remote_or_receipt_write(self):
        commands = self.create_plan()
        archive = self.plan.with_suffix(".json.tgz")
        before = (self.plan.read_bytes(), archive.read_bytes(),
                  (self.root / ".git/index").read_bytes())
        code, result = self.invoke(commands[1]["run"])
        self.assertEqual(code, 0, result)
        self.assertEqual((result["state"], result["dryRun"], result["indexState"]),
                         ("VALIDATED", True, "INDEX_NOT_REQUESTED"))
        self.assertEqual(result["commit"], self.commit)
        self.assertEqual(result["package"], NAME)
        self.assertEqual(result["sha256"], release.sha(archive.read_bytes()))
        self.assertEqual(before, (self.plan.read_bytes(), archive.read_bytes(),
                                  (self.root / ".git/index").read_bytes()))
        self.assertFalse((self.runner / "release-receipt.json").exists())

    def test_corrupt_archive_is_rejected_by_real_dry_run(self):
        commands = self.create_plan()
        self.plan.with_suffix(".json.tgz").write_bytes(b"corrupt archive")
        code, result = self.invoke(commands[1]["run"])
        self.assertEqual(code, 4, result)
        self.assertIn("E_PLAN: Release archive differs", result["error"])

    def test_wrong_plan_identity_is_rejected_by_real_dry_run(self):
        commands = self.create_plan()
        value = json.loads(self.plan.read_bytes())
        value["repository"] = "wrong/repository"
        self.plan.write_bytes(release.dump(value))
        code, result = self.invoke(commands[1]["run"])
        self.assertEqual(code, 4, result)
        self.assertIn("E_PLAN: Release plan identity/state differs", result["error"])

    def test_missing_plan_is_rejected_by_real_dry_run(self):
        code, result = self.invoke(self.translated()[1]["run"])
        self.assertEqual(code, 3, result)
        self.assertIn("E_PLAN: Release plan could not be read", result["error"])

    def test_moved_tag_is_rejected_by_real_dry_run(self):
        commands = self.create_plan()
        release.git(self.root, "commit", "--allow-empty", "-m", "Move offline fixture tag")
        release.git(self.root, "tag", "-f", "v1.0.0")
        code, result = self.invoke(commands[1]["run"])
        self.assertEqual(code, 4, result)
        self.assertIn("E_PLAN: Tag no longer resolves", result["error"])

    def test_invalid_export_stops_real_archive_validation(self):
        export = release.export_package
        def without_meta(*args, **kwargs):
            files = dict(export(*args, **kwargs))
            del files["Runtime/Fixture.cs.meta"]
            return files
        with patch.object(release, "export_package", side_effect=without_meta):
            code, result = self.invoke(self.translated()[0]["run"])
        self.assertNotEqual(code, 0, result)
        self.assertIn("E_META", result["error"])
        self.assertFalse(self.plan.exists())

    def test_invalid_tagged_source_stops_real_plan_creation(self):
        path = self.root / "Runtime/Fixture.cs"
        path.write_bytes(b"invalid LF\n")
        release.git(self.root, "add", "Runtime/Fixture.cs")
        release.git(self.root, "commit", "-m", "Invalid offline source")
        release.git(self.root, "tag", "-f", "v1.0.0")
        code, result = self.invoke(self.translated()[0]["run"])
        self.assertNotEqual(code, 0, result)
        self.assertIn("E_CS_FORMAT", result["error"])
        self.assertFalse(self.plan.exists())


if __name__ == "__main__":
    unittest.main()
