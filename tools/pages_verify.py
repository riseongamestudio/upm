"""Require the public registry to serve the saved revision and exact registry bytes."""
import argparse
import json
from pathlib import Path
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import index


def expected_files(site, revision):
    files = index.snapshot_files(Path(site))
    if (not re.fullmatch(r"[0-9a-f]{64}", revision)
            or index.revision(files) != revision
            or json.loads(files["-/revision.json"]).get("revision") != revision):
        raise ValueError("Saved snapshot has changed; dispatch a new Index run")
    # Pages control files and the post-deployment receipt are not public registry data.
    return {p: data for p, data in files.items()
            if p not in {"README.md", "CNAME", "-/deployed.json"} and not p.startswith(".")}


def fetch(url, timeout):
    request = urllib.request.Request(url, headers={"Cache-Control": "no-cache", "User-Agent": "RiseOn-Pages-verify"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read(index.config.MAX_FILE_BYTES + 1)


def verify(files, base_url, *, timeout=120, request=fetch, clock=time.monotonic, sleep=time.sleep):
    if timeout <= 0:
        raise ValueError("Verification timeout must be positive")
    deadline = clock() + timeout
    pending = dict(files)
    attempt = 0
    while pending:
        attempt += 1
        for path in list(pending):
            remaining = deadline - clock()
            if remaining <= 0:
                raise TimeoutError("Pages does not serve the saved snapshot: " + ", ".join(sorted(pending)))
            url = base_url.rstrip("/") + "/" + urllib.parse.quote(path) + f"?riseon-verify={time.time_ns()}-{attempt}"
            try:
                data = request(url, min(15, remaining))
            except urllib.error.HTTPError as error:
                if error.code != 404 and error.code < 500:
                    raise
                continue
            except (urllib.error.URLError, TimeoutError):
                continue
            if data == pending[path]:
                del pending[path]
        if pending:
            sleep(min(5, max(0, deadline - clock())))
    return len(files)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("site", type=Path)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--url", default="https://upm.riseongamestudio.com")
    parser.add_argument("--timeout", type=float, default=120)
    parser.add_argument("--local-only", action="store_true")
    args = parser.parse_args()
    files = expected_files(args.site, args.revision)
    if not args.local_only:
        verify(files, args.url, timeout=args.timeout)
    print(f"Verified {'saved' if args.local_only else 'served'} revision {args.revision}: {len(files)} registry files")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, KeyError) as error:
        print(str(error), file=sys.stderr)
        raise SystemExit(1)
