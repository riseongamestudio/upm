"""The served gate requires every push run at both release refs, never API absence."""
import copy
import sys
from pathlib import Path
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from riseon import ci, release

SHA = "a" * 40
FILES = {".github/workflows/generator.yml": b"name: Generator source parity\non: [push, pull_request]\njobs:\n  parity:\n    runs-on: windows-latest\n    steps:\n      - run: python parity.py\n"}


def run(ref, id=1, **changes):
    value = dict(id=id, name="Generator source parity", path=".github/workflows/generator.yml", head_sha=SHA,
                 head_branch=ref, event="push", status="completed", conclusion="success",
                 html_url=f"https://github.com/org/pack/actions/runs/{id}")
    return dict(value, **changes)


class ReleaseCITests(unittest.TestCase):
    def verify(self, runs, checked=(), **kwargs):
        def answer(repository, endpoint):
            if endpoint.startswith("actions/runs?event=push&head_sha=" + SHA):
                return {"total_count": len(runs), "workflow_runs": runs}
            if endpoint.startswith(f"commits/{SHA}/check-runs?"):
                return {"check_runs": [{"details_url": r["html_url"] + "/job/9"} for r in checked]}
            return next(r for r in checked if endpoint == f"actions/runs/{r['id']}")
        with patch.object(release, "api", side_effect=answer):
            return ci.verify("org/pack", SHA, "v1.0.0", FILES, **kwargs)

    def test_runs_missing_from_a_late_list_are_read_from_the_commits_checks(self):
        green = [run("main"), run("v1.0.0", 2)]
        self.assertEqual(self.verify([], green)["ciState"], "CI_VERIFIED")
        self.assertEqual(self.verify(green[:1], green)["ciState"], "CI_VERIFIED")
        for checked, code in (([run("main"), run("v1.0.0", 2, conclusion="failure")], "E_CI_FAILED"),
                              ([run("main"), run("v1.0.0", 2, status="queued", conclusion=None)], "E_CI_PENDING"),
                              ([run("main"), run("v1.0.0", 2, head_sha="b" * 40)], "E_CI_PENDING"),
                              ([run("main"), run("v1.0.0", 2, event="pull_request")], "E_CI_PENDING")):
            with self.subTest(code=code), self.assertRaisesRegex(release.ReleaseError, code):
                self.verify([], checked)

    def test_all_green_and_completed_skipped_pass(self):
        for conclusion in ("success", "skipped"):
            self.assertEqual(self.verify([run("main"), run("v1.0.0", 2, conclusion=conclusion)])["ciState"], "CI_VERIFIED")

    def test_one_red_blocks_with_workflow_id_url_even_when_other_sha_green(self):
        for conclusion in ("failure", "cancelled", "timed_out", "neutral", None):
            with self.subTest(conclusion=conclusion), self.assertRaisesRegex(release.ReleaseError, "E_CI_FAILED.*Generator source parity.*run 2.*https://") as raised:
                self.verify([run("main"), run("v1.0.0", 2, conclusion=conclusion), run("main", 3, head_sha="b" * 40)])
            self.assertEqual(raised.exception.exit_code, 4)

    def test_pending_and_missing_are_exit_six(self):
        for runs in ([], [run("main")], [run("main"), run("v1.0.0", 2, status="in_progress", conclusion=None)]):
            with self.subTest(runs=runs), self.assertRaisesRegex(release.ReleaseError, "E_CI_PENDING") as raised:
                self.verify(runs)
            self.assertEqual(raised.exception.exit_code, 6)

    def test_api_errors_and_malformed_response_never_pass(self):
        for response in ({}, {"total_count": 1, "workflow_runs": [{}]}, {"total_count": 1000, "workflow_runs": []},
                         {"total_count": 3, "workflow_runs": [run("main"), run("v1.0.0", 2)]}):
            with patch.object(release, "api", return_value=response), self.assertRaisesRegex(release.ReleaseError, "E_GITHUB_API"):
                ci.verify("org/pack", SHA, "v1.0.0", FILES)
        with patch.object(release, "api", side_effect=release.ReleaseError("E_GITHUB_API", "HTTP 503", 5)), self.assertRaisesRegex(release.ReleaseError, "HTTP 503"):
            ci.verify("org/pack", SHA, "v1.0.0", FILES)

    def test_all_pages_read_and_old_failed_run_cannot_be_hidden(self):
        unrelated = [run("feature", i) for i in range(3, 103)]
        pages = [{"total_count": 102, "workflow_runs": unrelated},
                 {"total_count": 102, "workflow_runs": [run("main"), run("v1.0.0", 2, conclusion="failure")]}]
        with patch.object(release, "api", side_effect=pages) as api, self.assertRaisesRegex(release.ReleaseError, "run 2"):
            ci.verify("org/pack", SHA, "v1.0.0", FILES)
        self.assertEqual(api.call_count, 2)

    def test_new_main_commit_does_not_erase_failed_tag_commit_evidence(self):
        with self.assertRaisesRegex(release.ReleaseError, "run 2"):
            self.verify([run("main"), run("v1.0.0", 2, conclusion="failure"), run("main", 3, head_sha="b" * 40)])

    def test_queued_duplicate_run_blocks_even_with_green_run(self):
        with self.assertRaisesRegex(release.ReleaseError, "run 3"):
            self.verify([run("main"), run("v1.0.0", 2), run("main", 3, status="queued", conclusion=None)])

    def test_hotfix_requires_its_own_branch_and_tag_on_the_exact_sha(self):
        branch = "hotfix/1.0.0"
        result = self.verify([run(branch), run("v1.0.0", 2)], branch=branch)
        self.assertEqual(result["ciState"], "CI_VERIFIED")
        for rows, code in (([run("main"), run("v1.0.0", 2)], "E_CI_PENDING"),
                           ([run(branch, head_sha="b" * 40), run("v1.0.0", 2)], "E_CI_PENDING"),
                           ([run(branch, conclusion="failure"), run("v1.0.0", 2)], "E_CI_FAILED")):
            with self.subTest(rows=rows), self.assertRaisesRegex(release.ReleaseError, code):
                self.verify(rows, branch=branch)
