"""Direct publisher entry point; always validates tagged Git bytes and the final archive."""
import sys

sys.dont_write_bytecode = True

import argparse
import json
import os
from pathlib import Path
import subprocess
import tarfile

sys.path.insert(0, str(Path(__file__).resolve().parent / "tools"))
from riseon.release import ReleaseError, create_release_plan, publish, redact, sign_release_plan


def main(argv=None):
    parser = argparse.ArgumentParser(description="Publish one validated immutable RiseOn package asset")
    parser.add_argument("tag")
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--repository", default=os.environ.get("GITHUB_REPOSITORY"))
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--receipt", type=Path)
    parser.add_argument("--plan-receipt", type=Path, help="Consume an immutable raw/archive release-plan receipt")
    parser.add_argument("--request-index", action="store_true")
    parser.add_argument("--create-plan", action="store_true", help="Write one immutable raw/archive release-plan receipt")
    parser.add_argument("--sign-with", type=Path, metavar="UPM_CLI", help="Sign the archive of --plan-receipt with Unity's UPM CLI")
    parser.add_argument("--organization", help="Unity organization ID the package is signed for")
    args = parser.parse_args(argv)
    if not args.repository:
        parser.error("--repository or GITHUB_REPOSITORY is required")
    try:
        if args.create_plan:
            result = create_release_plan(args.root, args.repository, args.tag, args.receipt or Path("release-plan.json"))
            print(json.dumps(result, ensure_ascii=True, indent=2))
            return 0
        if args.sign_with:
            if not args.plan_receipt or not args.organization:
                parser.error("--sign-with needs --plan-receipt and --organization")
            print(json.dumps(sign_release_plan(args.plan_receipt, args.sign_with, args.organization), ensure_ascii=True, indent=2))
            return 0
        plan = None
        if args.plan_receipt:
            plan = args.plan_receipt
        result = publish(args.root, args.repository, args.tag, dry_run=args.dry_run,
                         receipt=args.receipt, request_index=args.request_index, plan=plan)
        print(json.dumps(result, ensure_ascii=True, indent=2))
        return 0
    except (ValueError, OSError, EOFError, tarfile.TarError, subprocess.SubprocessError) as error:
        print(json.dumps({"ok": False, "error": redact(error), "exitCode": getattr(error, "exit_code", 3)}))
        return getattr(error, "exit_code", 3)


if __name__ == "__main__":
    raise SystemExit(main())
