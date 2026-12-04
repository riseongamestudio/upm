"""Pages artifact discovery must tolerate visibility lag, never another upload."""
import importlib.util
import io
import json
from pathlib import Path
import re
import unittest
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location("pages_artifact", Path(__file__).resolve().parents[1] / "tools/pages_artifact.py")
pages = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(pages)
NAME = "github-pages-123-2"
ARTIFACT = {"name": NAME, "id": 456, "expired": False}


class PagesArtifactTests(unittest.TestCase):
    def test_visibility_lag_ignores_previous_attempt_and_finds_exact_upload(self):
        responses = iter([[], [{"name": "github-pages-123-1", "id": 111}], [ARTIFACT]])
        slept = []
        result = pages.wait_for_artifact(lambda: next(responses), NAME, 456, clock=lambda: 0, sleep=slept.append)
        self.assertEqual(result, ARTIFACT)
        self.assertEqual(slept, [2, 2])

    def test_duplicates_wrong_id_and_expired_artifacts_fail(self):
        for entries in ([ARTIFACT, ARTIFACT], [dict(ARTIFACT, id=457)], [dict(ARTIFACT, expired=True)]):
            with self.subTest(entries=entries), self.assertRaises(ValueError):
                pages.wait_for_artifact(lambda: entries, NAME, 456)

    def test_visibility_timeout_never_reports_success(self):
        times = iter([0, 0, 90])
        slept = []
        with self.assertRaises(TimeoutError):
            pages.wait_for_artifact(lambda: [], NAME, 456, clock=lambda: next(times), sleep=slept.append)
        self.assertEqual(slept, [2])

    def test_api_failure_is_not_converted_to_an_empty_inventory(self):
        def fail():
            raise OSError("API unavailable")
        with self.assertRaisesRegex(OSError, "API unavailable"):
            pages.wait_for_artifact(fail, NAME, 456)

    def test_inventory_is_paginated_and_authorization_is_only_in_header(self):
        first = {"total_count": 101, "artifacts": [{"id": i} for i in range(100)]}
        second = {"total_count": 101, "artifacts": [ARTIFACT]}
        with patch.object(pages.urllib.request, "urlopen", side_effect=[io.BytesIO(json.dumps(x).encode()) for x in [first, second]]) as request:
            result = pages.list_artifacts("owner/repo", 123, "private")
        self.assertEqual(result[-1], ARTIFACT)
        self.assertTrue(request.call_args_list[1].args[0].full_url.endswith("page=2"))
        self.assertNotIn("private", request.call_args.args[0].full_url)
        self.assertEqual(request.call_args.args[0].get_header("Authorization"), "Bearer private")

    def test_workflow_upload_wait_and_deploy_share_attempt_identity(self):
        workflow = (Path(__file__).resolve().parents[1] / ".github/workflows/index.yml").read_text(encoding="utf-8")
        self.assertIn("PAGES_ARTIFACT_NAME: github-pages-${{ github.run_id }}-${{ github.run_attempt }}", workflow)
        steps = re.split(r"(?m)^      - ", workflow)[1:]
        upload = next(s for s in steps if s.startswith("id: pages-upload\n"))
        wait = next(s for s in steps if s.startswith("name: Wait for the uploaded Pages artifact\n"))
        deploy = next(s for s in steps if s.startswith("id: deploy\n"))
        self.assertIn("name: ${{ env.PAGES_ARTIFACT_NAME }}", upload)
        self.assertIn("artifact_name: ${{ env.PAGES_ARTIFACT_NAME }}", deploy)
        self.assertIn('--name "$PAGES_ARTIFACT_NAME" --artifact-id "$PAGES_ARTIFACT_ID"', wait)
        self.assertIn("PAGES_ARTIFACT_ID: ${{ steps.pages-upload.outputs.artifact_id }}", wait)
        self.assertLess(steps.index(upload), steps.index(wait))
        self.assertLess(steps.index(wait), steps.index(deploy))


if __name__ == "__main__":
    unittest.main()
