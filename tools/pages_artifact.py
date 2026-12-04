"""Wait for the exact Pages upload to be discoverable by deploy-pages."""
import argparse
import json
import os
import re
import sys
import time
import urllib.request


def list_artifacts(repository, run_id, token):
    artifacts = []
    for page in range(1, 21):
        url = f"https://api.github.com/repos/{repository}/actions/runs/{run_id}/artifacts?per_page=100&page={page}"
        request = urllib.request.Request(url, headers={
            "Authorization": "Bearer " + token,
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        })
        with urllib.request.urlopen(request, timeout=30) as response:
            document = json.load(response)
        entries = document.get("artifacts")
        total = document.get("total_count")
        if not isinstance(entries, list) or type(total) is not int or total < 0:
            raise ValueError("Invalid workflow artifacts response")
        artifacts.extend(entries)
        if len(artifacts) >= total or len(entries) < 100:
            return artifacts
    raise ValueError("Workflow artifact inventory exceeds 2000 entries")


def wait_for_artifact(fetch, name, artifact_id, timeout=90, interval=2, *, clock=time.monotonic, sleep=time.sleep):
    if timeout <= 0 or interval <= 0:
        raise ValueError("Timeout and interval must be positive")
    deadline = clock() + timeout
    while True:
        artifacts = fetch()
        if any(not isinstance(item, dict) for item in artifacts):
            raise ValueError("Invalid workflow artifact entry")
        matches = [item for item in artifacts if item.get("name") == name]
        if len(matches) > 1:
            raise ValueError("Multiple Pages artifacts have the current attempt name")
        if matches:
            item = matches[0]
            if item.get("id") != artifact_id or item.get("expired") is not False:
                raise ValueError("Pages artifact identity or expiry differs from the upload")
            return item
        remaining = deadline - clock()
        if remaining <= 0:
            raise TimeoutError("Pages upload is not visible to the workflow artifacts API")
        sleep(min(interval, remaining))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--run-id", required=True, type=int)
    parser.add_argument("--name", required=True)
    parser.add_argument("--artifact-id", required=True, type=int)
    parser.add_argument("--timeout", type=float, default=90)
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", args.repository):
        raise ValueError("Expected owner/repository")
    if args.run_id <= 0 or args.artifact_id <= 0:
        raise ValueError("Run and artifact IDs must be positive")
    token = os.environ["GH_TOKEN"]
    artifact = wait_for_artifact(
        lambda: list_artifacts(args.repository, args.run_id, token),
        args.name, args.artifact_id, timeout=args.timeout)
    print(f"Pages artifact {artifact['id']} is visible for this attempt")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(str(error), file=sys.stderr)
        raise SystemExit(1)
