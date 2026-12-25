"""Read-only, SHA-bound Actions completion gate for a published package."""
import re
import urllib.parse

from . import workflows


def _check_run(run, ReleaseError):
    if not isinstance(run, dict) or any(key not in run for key in
            ("id", "name", "path", "head_sha", "head_branch", "event", "status", "conclusion", "html_url")):
        raise ReleaseError("E_GITHUB_API", "Malformed workflow run", 5)
    if (not isinstance(run["id"], int) or run["id"] <= 0 or
            any(not isinstance(run[key], str) or not run[key] for key in
                ("name", "path", "head_sha", "head_branch", "event", "status", "html_url"))):
        raise ReleaseError("E_GITHUB_API", "Malformed workflow run", 5)


def _runs_from_checks(repository, commit):
    """Runs named by the commit's own checks. GitHub's filtered run list can lag these by half an hour."""
    from .release import ReleaseError, api
    result = api(repository, f"commits/{commit}/check-runs?filter=all&per_page=100")
    checks = result.get("check_runs")
    if not isinstance(checks, list) or any(not isinstance(check, dict) for check in checks):
        raise ReleaseError("E_GITHUB_API", "Malformed check run inventory", 5)
    ids = {int(match.group(1)) for check in checks
           if (match := re.search(r"/actions/runs/(\d+)/", str(check.get("details_url") or "")))}
    runs = [api(repository, f"actions/runs/{run_id}") for run_id in sorted(ids)]
    for run in runs:
        _check_run(run, ReleaseError)
    return runs


def verify(repository, commit, tag, files, *, branch="main", refs=None, changed=None, excluded=()):
    from .release import ReleaseError, api
    try:
        selected_refs = refs if refs is not None else ((branch, False), (tag, True))
        expected = {(path, ref) for path, workflow in workflows.definitions(files).items()
                    for ref, is_tag in selected_refs
                    if path not in excluded and workflows.push_enabled(workflow, ref, tag=is_tag, changed=changed)}
        ref_names = {ref for ref, _ in selected_refs}
    except workflows.WorkflowError as error:
        raise ReleaseError("E_CI_INVENTORY", str(error), 3) from error

    def counts(run):
        return (run["event"] == "push" and run["head_sha"] == commit and run["head_branch"] in ref_names and
                run["path"].split("@")[0] not in excluded)

    runs, page, total_expected, seen = [], 1, None, set()
    while True:
        query = urllib.parse.urlencode({"event": "push", "head_sha": commit, "per_page": 100, "page": page})
        result = api(repository, "actions/runs?" + query)
        batch, total = result.get("workflow_runs"), result.get("total_count")
        if (not isinstance(batch, list) or not isinstance(total, int) or total < 0 or
                len(batch) > 100 or total >= 1000):
            raise ReleaseError("E_GITHUB_API", "Incomplete or invalid Actions inventory", 5)
        if total_expected is not None and total != total_expected:
            raise ReleaseError("E_GITHUB_API", "Actions inventory changed while paging; retry", 5)
        total_expected = total
        if len(batch) != min(100, max(total - (page - 1) * 100, 0)):
            raise ReleaseError("E_GITHUB_API", "Truncated Actions inventory", 5)
        for run in batch:
            _check_run(run, ReleaseError)
            if run["id"] in seen:
                raise ReleaseError("E_GITHUB_API", "Duplicate workflow run", 5)
            seen.add(run["id"])
            if counts(run):
                runs.append(run)
        if page * 100 >= total:
            break
        if len(batch) != 100:
            raise ReleaseError("E_GITHUB_API", "Truncated Actions inventory", 5)
        page += 1
    actual = {(r["path"].split("@")[0], r["head_branch"]) for r in runs}
    if expected - actual:
        runs += [run for run in _runs_from_checks(repository, commit) if run["id"] not in seen and counts(run)]
        actual = {(r["path"].split("@")[0], r["head_branch"]) for r in runs}
    missing = sorted(expected - actual)
    if not expected and not runs:
        raise ReleaseError("E_CI_INVENTORY", "No push workflow evidence at the release SHA", 3)
    def describe(run):
        return f"{run['name']} [{run['head_branch']}] run {run['id']} {run['status']}/{run['conclusion']}: {run['html_url']}"
    failed = [r for r in runs if r["status"] == "completed" and r["conclusion"] not in ("success", "skipped")]
    pending = [r for r in runs if r["status"] != "completed"]
    if failed:
        raise ReleaseError("E_CI_FAILED", "; ".join(map(describe, failed)), 4)
    if pending or missing:
        details = list(map(describe, pending)) + [f"{path} [{ref}]: run not observed" for path, ref in missing]
        raise ReleaseError("E_CI_PENDING", "; ".join(details) + "; inspect then --resume", 6)
    return {"ciState": "CI_VERIFIED", "ciCommit": commit,
            "ciRuns": [{k: r[k] for k in ("id", "name", "head_branch", "status", "conclusion", "html_url")} for r in runs]}
