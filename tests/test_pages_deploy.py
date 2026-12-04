"""Pages must deploy the checked upload ID and require a confirmed success."""
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import pages_deploy as pages

NAME = "github-pages-123-2"
ARTIFACT = {"name": NAME, "id": 456, "expired": False}


class PagesDeployTests(unittest.TestCase):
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

    def test_credentials_are_only_in_authorization_header_and_request_body(self):
        with patch.object(pages.urllib.request, "urlopen", return_value=io.BytesIO(b'{"id":789}')) as call:
            pages.request_json("https://api.github.com/repos/owner/repo/pages/deployments", "private", "POST", {"oidc_token": "oidc"})
        request = call.call_args.args[0]
        self.assertNotIn("private", request.full_url)
        self.assertNotIn("oidc", request.full_url)
        self.assertEqual(request.get_header("Authorization"), "Bearer private")
        self.assertEqual(json.loads(request.data), {"oidc_token": "oidc"})


if __name__ == "__main__":
    unittest.main()
