"""Pages receipts require actual public bytes; failures remain visible."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
import urllib.error
from unittest.mock import patch

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import pages_verify as pages


class PagesVerificationTests(unittest.TestCase):
    def test_failed_deploy_reuses_the_successful_build_output(self):
        workflow = yaml.load((Path(__file__).resolve().parents[1] / ".github/workflows/index.yml").read_text(encoding="utf-8"),
                             Loader=yaml.BaseLoader)
        build, deploy = (workflow["jobs"][name] for name in ("build", "deploy"))
        self.assertEqual(deploy["needs"], "build")
        self.assertEqual(deploy["timeout-minutes"], "25")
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
            (root / "-/revision.json").write_text(json.dumps({"revision": revision}), encoding="utf-8")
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
        self.assertEqual(calls, ["https://example.test/com.fixture"] * 3)

    def test_waits_through_a_pages_cache_lifetime_on_the_client_url(self):
        now = 0
        calls = []
        def sleep(seconds):
            nonlocal now
            now += seconds
        def request(url, timeout):
            calls.append((url, timeout))
            return b"stale" if now <= 600 else b"expected"
        self.assertEqual(pages.DEFAULT_TIMEOUT, 660)
        self.assertEqual(pages.verify({"-/search.json": b"expected"}, "https://example.test/",
                                     request=request, clock=lambda: now, sleep=sleep), 1)
        self.assertEqual(now, 605)
        self.assertEqual({url for url, _ in calls}, {"https://example.test/-/search.json"})
        self.assertTrue(all(0 < timeout <= 15 for _, timeout in calls))

    def test_default_deadline_still_rejects_permanently_stale_content(self):
        now = 0
        def sleep(seconds):
            nonlocal now
            now += seconds
        with self.assertRaisesRegex(TimeoutError, "com.fixture"):
            pages.verify({"com.fixture": b"expected"}, "https://example.test",
                         request=lambda *_: b"stale", clock=lambda: now, sleep=sleep)
        self.assertEqual(now, pages.DEFAULT_TIMEOUT)

    def test_cli_uses_the_same_cache_window(self):
        with patch.object(sys, "argv", ["pages_verify.py", "site", "--revision", "fixture"]), \
                patch.object(pages, "expected_files", return_value={}), patch.object(pages, "verify") as verify:
            pages.main()
        self.assertEqual(verify.call_args.kwargs["timeout"], pages.DEFAULT_TIMEOUT)

    def test_fetch_does_not_override_client_cache_behavior(self):
        with patch.object(pages.urllib.request, "urlopen") as urlopen:
            pages.fetch("https://example.test/com.fixture", 15)
        request = urlopen.call_args.args[0]
        self.assertEqual(request.full_url, "https://example.test/com.fixture")
        self.assertFalse(request.has_header("Cache-control"))

    def test_stale_content_times_out_and_permission_failure_is_fatal(self):
        ticks = iter([0, 0, 2, 2, 2])
        with self.assertRaises(TimeoutError):
            pages.verify({"com.fixture": b"expected"}, "https://example.test", timeout=1,
                         request=lambda *_: b"stale", clock=lambda: next(ticks), sleep=lambda _: None)
        def forbidden(*_):
            raise urllib.error.HTTPError("url", 403, "forbidden", {}, None)
        with self.assertRaises(urllib.error.HTTPError):
            pages.verify({"com.fixture": b"expected"}, "https://example.test", request=forbidden)
