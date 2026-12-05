"""Pages receipts require actual public bytes; failures remain visible."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
import urllib.error

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import pages_verify as pages


class PagesVerificationTests(unittest.TestCase):
    def test_failed_deploy_reuses_the_successful_build_output(self):
        workflow = yaml.load((Path(__file__).resolve().parents[1] / ".github/workflows/index.yml").read_text(),
                             Loader=yaml.BaseLoader)
        build, deploy = (workflow["jobs"][name] for name in ("build", "deploy"))
        self.assertEqual(deploy["needs"], "build")
        self.assertEqual(workflow["concurrency"], {"group": "pages", "cancel-in-progress": "false"})
        upload = next(s for s in build["steps"] if s.get("id") == "pages-upload")
        self.assertEqual(upload["with"]["name"], "${{ steps.artifact.outputs.name }}")
        action = next(s for s in deploy["steps"] if s.get("id") == "deployment")
        self.assertEqual(action["with"]["artifact_name"], "${{ needs.build.outputs.artifact }}")
        self.assertNotIn("run_attempt", str(deploy))
        self.assertFalse(any("upload" in s.get("uses", "") for s in deploy["steps"]))
        self.assertFalse(any(s.get("continue-on-error") for s in deploy["steps"]))
        names = [s.get("name") for s in deploy["steps"]]
        self.assertLess(names.index("Verify the served registry"), names.index("Record successful Pages deployment"))
        report = workflow["jobs"]["report"]
        self.assertEqual(report["needs"], ["build", "deploy"])
        self.assertIn("always()", report["if"])
        self.assertIn("exit 8", report["steps"][0]["run"])

    def test_saved_snapshot_must_match_before_any_deployment(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "-").mkdir()
            (root / "com.fixture").write_bytes(b"packument")
            (root / "vendor-sdk").write_bytes(b"vendor packument")
            revision = pages.index.revision(pages.index.snapshot_files(root))
            (root / "-/revision.json").write_text(json.dumps({"revision": revision}))
            (root / "-/deployed.json").write_bytes(b"old receipt")
            files = pages.expected_files(root, revision)
            self.assertEqual(set(files), {"com.fixture", "vendor-sdk", "-/revision.json"})
            (root / "com.fixture").write_bytes(b"superseded")
            with self.assertRaisesRegex(ValueError, "dispatch a new Index"):
                pages.expected_files(root, revision)

    def test_waits_for_exact_bytes_and_temporary_http_failures(self):
        results = iter([b"stale", urllib.error.HTTPError("url", 404, "pending", {}, None), b"expected"])
        calls = []
        def request(url, timeout):
            calls.append(url)
            value = next(results)
            if isinstance(value, Exception):
                raise value
            return value
        self.assertEqual(pages.verify({"com.fixture": b"expected"}, "https://example.test", request=request,
                                     clock=lambda: 0, sleep=lambda _: None), 1)
        self.assertEqual(len(set(calls)), 3)

    def test_stale_content_times_out_and_permission_failure_is_fatal(self):
        ticks = iter([0, 0, 2, 2])
        with self.assertRaises(TimeoutError):
            pages.verify({"com.fixture": b"expected"}, "https://example.test", timeout=1,
                         request=lambda *_: b"stale", clock=lambda: next(ticks), sleep=lambda _: None)
        def forbidden(*_):
            raise urllib.error.HTTPError("url", 403, "forbidden", {}, None)
        with self.assertRaises(urllib.error.HTTPError):
            pages.verify({"com.fixture": b"expected"}, "https://example.test", request=forbidden)
