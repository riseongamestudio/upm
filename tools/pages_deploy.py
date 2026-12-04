"""Deploy the verified Pages upload by ID without a second artifact discovery API."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import urllib.request
import urllib.parse

from pages_artifact import list_artifacts, wait_for_artifact


def snapshot_version(root):
    """Identify the saved registry content rather than the workflow's source commit."""
    result = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True, timeout=30)
    version = result.stdout.decode("ascii", errors="replace").strip()
    if result.returncode or not re.fullmatch(r"[0-9a-f]{40}", version):
        raise ValueError("Saved registry snapshot must have a Git commit")
    status = subprocess.run(["git", "-C", str(root), "status", "--porcelain"], capture_output=True, timeout=30)
    if status.returncode or status.stdout.strip():
        raise ValueError("Saved registry snapshot has uncommitted changes")
    return version


def request_json(url, token, method="GET", payload=None):
    request = urllib.request.Request(url, method=method, headers={
        "Authorization": "Bearer " + token,
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "Content-Type": "application/json",
    }, data=None if payload is None else json.dumps(payload).encode())
    with urllib.request.urlopen(request, timeout=30) as response:
        raw = response.read()
    # Cancellation may return a successful empty response. Other operations need JSON.
    if not raw.strip() and method == "POST" and urllib.parse.urlsplit(url).path.endswith("/cancel"):
        return {}
    try:
        document = json.loads(raw)
    except (ValueError, UnicodeError) as error:
        # Never print an OIDC query, credential or response body in diagnostics.
        endpoint = urllib.parse.urlsplit(url)
        raise ValueError(f"{method} {endpoint.scheme}://{endpoint.netloc}{endpoint.path} returned invalid JSON") from error
    if not isinstance(document, dict):
        raise ValueError("Expected a JSON object from the Pages/OIDC API")
    return document


def deploy(repository, run_id, name, artifact_id, build_version, token, get_id_token,
           *, request=request_json, inventory=list_artifacts, timeout=600,
           clock=time.monotonic, sleep=time.sleep):
    if timeout <= 0:
        raise ValueError("Deployment timeout must be positive")
    wait_for_artifact(lambda: inventory(repository, run_id, token), name, artifact_id,
                      clock=clock, sleep=sleep)
    endpoint = f"https://api.github.com/repos/{repository}/pages/deployments"
    # Use the exact upload ID already checked against the current run and attempt.
    created = request(endpoint, token, "POST", {
        "artifact_id": artifact_id,
        "pages_build_version": build_version,
        "oidc_token": get_id_token(),
    })
    deployment_id = str(created.get("id", ""))
    page_url = created.get("page_url")
    if not re.fullmatch(r"[A-Za-z0-9_-]+", deployment_id) or not isinstance(page_url, str) or not page_url.startswith("https://"):
        raise ValueError("Pages did not return a deployment ID and HTTPS page URL")
    status_url = endpoint + "/" + deployment_id
    deadline = clock() + timeout
    try:
        while True:
            status = request(status_url, token).get("status")
            if status == "succeed":
                return {"id": deployment_id, "page_url": page_url, "status": status, "artifact_id": artifact_id}
            if status in {"deployment_failed", "deployment_perms_error", "deployment_content_failed",
                          "deployment_cancelled", "deployment_lost"}:
                raise RuntimeError("Pages deployment failed: " + status)
            if status not in {"", "queued", "deployment_queued", "deployment_in_progress", "updating_pages", "purging_cdn", "unknown_status",
                              "not_found", "deployment_attempt_error"}:
                raise ValueError("Unknown Pages deployment status")
            remaining = deadline - clock()
            if remaining <= 0:
                raise TimeoutError("Pages deployment did not report success before timeout")
            sleep(min(5, remaining))
    except Exception as error:
        try:
            request(status_url + "/cancel", token, "POST", {})
        except Exception as cancellation_error:
            raise RuntimeError(f"{error}; cancellation also failed: {type(cancellation_error).__name__}") from error
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--run-id", required=True, type=int)
    parser.add_argument("--name", required=True)
    parser.add_argument("--artifact-id", required=True, type=int)
    parser.add_argument("--snapshot-root", required=True, type=Path)
    parser.add_argument("--timeout", type=float, default=600)
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", args.repository):
        raise ValueError("Expected owner/repository")
    if args.run_id <= 0 or args.artifact_id <= 0:
        raise ValueError("Expected positive run/upload IDs")
    snapshot = snapshot_version(args.snapshot_root)
    # A recovery upload must not reuse the identity of an earlier failed deployment.
    build_version = hashlib.sha1(f"{snapshot}:{args.artifact_id}".encode("ascii")).hexdigest()

    def get_id_token():
        result = request_json(os.environ["ACTIONS_ID_TOKEN_REQUEST_URL"],
                              os.environ["ACTIONS_ID_TOKEN_REQUEST_TOKEN"])
        value = result.get("value")
        if not isinstance(value, str) or not value:
            raise ValueError("GitHub did not return an OIDC token")
        return value

    result = deploy(args.repository, args.run_id, args.name, args.artifact_id,
                    build_version, os.environ["GH_TOKEN"], get_id_token, timeout=args.timeout)
    with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as output:
        # Outputs cannot introduce another workflow output line.
        if any("\n" in str(v) or "\r" in str(v) for v in result.values()):
            raise ValueError("Invalid deployment output")
        output.write("page_url=" + result["page_url"] + "\nstatus=succeed\n")
    print(f"Pages deployed artifact {result['artifact_id']} successfully")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(str(error), file=sys.stderr)
        raise SystemExit(1)
