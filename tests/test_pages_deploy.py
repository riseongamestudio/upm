"""Pages must deploy the checked upload ID and require a confirmed success."""
import io
import json
from pathlib import Path
import sys
import subprocess
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import pages_deploy as pages

NAME = "github-pages-123-2"
ARTIFACT = {"name": NAME, "id": 456, "expired": False}


class PagesDeployTests(unittest.TestCase):
    def test_recovery_of_same_snapshot_does_not_reuse_failed_upload_identity(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "snapshot"
            root.mkdir()
            def git(*args):
                return subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True).stdout.decode().strip()
            git("init", "--quiet")
            (root / "package").write_text("unchanged registry snapshot", encoding="utf-8")
            git("add", "--", "package")
            git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qm", "Snapshot")
            deployed = {}
            identities = []
            def deploy(repository, run_id, name, artifact_id, identity, *args, **kwargs):
                # Pages rejects build versions which are not published Git commits.
                git("cat-file", "-e", identity + "^{commit}")
                identities.append(identity)
                # A failed deployment still reserves its identity for the old upload.
                deployed.setdefault(identity, artifact_id)
                self.assertEqual(deployed[identity], artifact_id)
                return {"artifact_id": artifact_id, "page_url": "https://example.com", "status": "succeed"}
            for artifact_id in (456, 457):
                git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "--allow-empty", "-qm", "Prepare Pages artifact " + str(artifact_id))
                argv = ["pages_deploy.py", "--repository", "owner/repo", "--run-id", "123", "--name", NAME,
                        "--artifact-id", str(artifact_id), "--snapshot-root", str(root)]
                with patch.object(sys, "argv", argv), patch.object(pages, "deploy", side_effect=deploy), patch.dict("os.environ", {"GH_TOKEN": "private", "GITHUB_OUTPUT": str(Path(temporary) / "outputs")}):
                    pages.main()
            self.assertNotEqual(*identities)
            self.assertEqual(git("rev-parse", "HEAD"), identities[-1])

    def test_new_registry_snapshot_on_same_workflow_commit_gets_new_deployment(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            def git(*args):
                return subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True).stdout.decode().strip()
            git("init", "--quiet")
            saved = root / "com.riseon.fixture"
            deployed, versions = {}, []
            # Model Pages retaining the first artifact when the deployment identity repeats.
            def request(url, token, method="GET", payload=None):
                if method == "POST":
                    identity = payload["pages_build_version"]
                    deployed.setdefault(identity, payload["artifact_id"])
                    return {"id": identity, "page_url": "https://example.com"}
                return {"status": "succeed"}
            workflow_commit = "a" * 40
            for number, artifact_id in enumerate((456, 457)):
                saved.write_text(json.dumps({"version": number}), encoding="utf-8")
                git("add", "--", saved.name)
                git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qm", "Save snapshot")
                version = pages.snapshot_version(root)
                versions.append(version)
                artifact = dict(ARTIFACT, id=artifact_id)
                result = pages.deploy("owner/repo", 123, NAME, artifact_id, version, "private", lambda: "oidc",
                    request=request, inventory=lambda *args: [artifact])
                self.assertEqual(deployed[result["id"]], artifact_id)
                self.assertNotEqual(version, workflow_commit)
            self.assertNotEqual(*versions)
            self.assertEqual(pages.snapshot_version(root), versions[-1])
            saved.write_text("uncommitted", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "uncommitted changes"):
                pages.snapshot_version(root)

    def test_snapshot_without_commit_is_rejected(self):
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaisesRegex(ValueError, "must have a Git commit"):
                pages.snapshot_version(root)

    def test_workflow_uses_saved_snapshot_and_explicit_redeployment(self):
        import yaml
        workflow = yaml.load((Path(__file__).resolve().parents[1] / ".github/workflows/index.yml").read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
        steps = workflow["jobs"]["index"]["steps"]
        deploy = next(s for s in steps if s.get("id") == "deploy")
        self.assertIn("--snapshot-root site", deploy["run"])
        self.assertNotIn("--build-version", deploy["run"])
        self.assertEqual(workflow["on"]["workflow_dispatch"]["inputs"]["redeploy"]["default"], "false")
        upload = next(s for s in steps if s.get("id") == "pages-upload")
        snapshot = next(s for s in steps if s.get("id") == "pages-snapshot")
        self.assertLess(steps.index(upload), steps.index(snapshot))
        self.assertLess(steps.index(snapshot), steps.index(deploy))
        self.assertIn("commit --allow-empty", snapshot["run"])
        self.assertIn("push origin HEAD:registry", snapshot["run"])
        self.assertEqual(snapshot["env"]["PAGES_ARTIFACT_ID"], "${{ steps.pages-upload.outputs.artifact_id }}")
        configure = next(s for s in steps if s.get("uses", "").startswith("actions/configure-pages@"))
        for step in (deploy, upload, configure, snapshot):
            self.assertEqual(step["if"], "steps.index.outputs.deploy == '1' || inputs.redeploy == true")
        receipt = next(s for s in steps if s.get("name") == "Record successful Pages deployment")
        self.assertEqual(receipt["if"], "steps.deploy.outcome == 'success'")

    def run_deploy(self, statuses, *, artifacts=None, clock=lambda: 0):
        calls = []
        remaining = iter(statuses)

        def request(url, token, method="GET", payload=None):
            calls.append((url, token, method, payload))
            if url.endswith("/cancel"):
                return {}
            if method == "POST":
                return {"id": 789, "page_url": "https://example.com"}
            status = next(remaining)
            if isinstance(status, Exception):
                raise status
            return {"status": status}

        self.calls = calls
        return pages.deploy("owner/repo", 123, NAME, 456, "a" * 40, "private", lambda: "oidc",
                            request=request, inventory=lambda *args: [ARTIFACT] if artifacts is None else artifacts,
                            clock=clock, sleep=lambda _: None, timeout=10)

    def test_deploy_uses_exact_validated_id_and_polls_until_success(self):
        result = self.run_deploy(["deployment_in_progress", "succeed"])
        self.assertEqual(result["artifact_id"], 456)
        self.assertEqual(len(self.calls), 3)
        self.assertEqual(self.calls[0][3], {"artifact_id": 456, "pages_build_version": "a" * 40, "oidc_token": "oidc"})
        self.assertTrue(self.calls[1][0].endswith("/pages/deployments/789"))

    def test_wrong_attempt_or_expired_upload_never_creates_deployment(self):
        for artifact in [dict(ARTIFACT, id=457), dict(ARTIFACT, expired=True)]:
            with self.subTest(artifact=artifact), self.assertRaises(ValueError):
                self.run_deploy([], artifacts=[artifact])
            self.assertEqual(self.calls, [])

    def test_failure_and_api_errors_cancel_and_propagate(self):
        for status in ["deployment_failed", "deployment_content_failed", "deployment_cancelled", OSError("API unavailable"), "unexpected"]:
            with self.subTest(status=status), self.assertRaises((RuntimeError, OSError, ValueError)):
                self.run_deploy([status])
            self.assertTrue(self.calls[-1][0].endswith("/789/cancel"))
            self.assertEqual(self.calls[-1][2], "POST")

    def test_timeout_cancels_and_never_reports_success(self):
        times = iter([0, 0, 10])
        with self.assertRaises(TimeoutError):
            self.run_deploy(["deployment_in_progress"], clock=lambda: next(times))
        self.assertTrue(self.calls[-1][0].endswith("/789/cancel"))

    def test_initial_empty_status_waits_for_confirmed_success(self):
        result = self.run_deploy(["", "deployment_queued", "succeed"])
        self.assertEqual(result["status"], "succeed")
        self.assertEqual(len(self.calls), 4)
        self.assertFalse(any(call[0].endswith("/cancel") for call in self.calls))

    def test_each_official_progress_status_and_full_sequence_reach_success(self):
        progress = ["syncing_files", "finished_file_sync", "updating_pages", "purging_cdn"]
        for statuses in [[s, "succeed"] for s in progress] + [["", "deployment_queued", "deployment_in_progress", *progress, "succeed"]]:
            with self.subTest(statuses=statuses):
                result = self.run_deploy(statuses)
                self.assertEqual(result["status"], "succeed")
                self.assertEqual(len(self.calls), len(statuses) + 1)
                self.assertFalse(any(call[0].endswith("/cancel") for call in self.calls))

    def test_all_progress_states_remain_bounded(self):
        for status in ["syncing_files", "finished_file_sync", "updating_pages", "purging_cdn"]:
            with self.subTest(status=status):
                times = iter([0, 0, 10])
                with self.assertRaises(TimeoutError):
                    self.run_deploy([status], clock=lambda: next(times))
                self.assertTrue(self.calls[-1][0].endswith("/cancel"))

    def test_empty_status_remains_bounded_and_missing_status_is_invalid(self):
        times = iter([0, 0, 10])
        with self.assertRaises(TimeoutError):
            self.run_deploy([""], clock=lambda: next(times))
        self.assertTrue(self.calls[-1][0].endswith("/789/cancel"))
        with self.assertRaisesRegex(ValueError, "Unknown Pages deployment status"):
            self.run_deploy([None])
        self.assertTrue(self.calls[-1][0].endswith("/789/cancel"))

    def test_credentials_are_only_in_authorization_header_and_request_body(self):
        with patch.object(pages.urllib.request, "urlopen", return_value=io.BytesIO(b'{"id":789}')) as call:
            pages.request_json("https://api.github.com/repos/owner/repo/pages/deployments", "private", "POST", {"oidc_token": "oidc"})
        request = call.call_args.args[0]
        self.assertNotIn("private", request.full_url)
        self.assertNotIn("oidc", request.full_url)
        self.assertEqual(request.get_header("Authorization"), "Bearer private")
        self.assertEqual(json.loads(request.data), {"oidc_token": "oidc"})

    def test_empty_cancel_response_is_valid_but_empty_poll_is_not(self):
        with patch.object(pages.urllib.request, "urlopen", return_value=io.BytesIO(b"")):
            self.assertEqual(pages.request_json("https://api.github.com/repos/owner/repo/pages/deployments/789/cancel", "private", "POST", {}), {})
        with patch.object(pages.urllib.request, "urlopen", return_value=io.BytesIO(b"")):
            with self.assertRaisesRegex(ValueError, "GET .*deployments/789 returned invalid JSON"):
                pages.request_json("https://api.github.com/repos/owner/repo/pages/deployments/789", "private")

    def test_invalid_oidc_json_diagnostic_does_not_expose_query_or_response(self):
        with patch.object(pages.urllib.request, "urlopen", return_value=io.BytesIO(b"private-response")):
            with self.assertRaises(ValueError) as raised:
                pages.request_json("https://oidc.example/token?private-query", "private-token")
        self.assertEqual(str(raised.exception), "GET https://oidc.example/token returned invalid JSON")

    def test_cancellation_failure_retains_original_status_error(self):
        def request(url, token, method="GET", payload=None):
            if url.endswith("/cancel"):
                raise ValueError("private cancellation response")
            if method == "POST":
                return {"id": 789, "page_url": "https://example.com"}
            raise OSError("Pages status API unavailable")
        with self.assertRaisesRegex(RuntimeError, "Pages status API unavailable; cancellation also failed: ValueError") as raised:
            pages.deploy("owner/repo", 123, NAME, 456, "a"*40, "private", lambda: "oidc", request=request,
                         inventory=lambda *args: [ARTIFACT])
        self.assertIsInstance(raised.exception.__cause__, OSError)

    def test_nonobject_json_is_rejected(self):
        with patch.object(pages.urllib.request, "urlopen", return_value=io.BytesIO(b"[]")):
            with self.assertRaisesRegex(ValueError, "Expected a JSON object"):
                pages.request_json("https://api.github.com/example", "private")


if __name__ == "__main__":
    unittest.main()
