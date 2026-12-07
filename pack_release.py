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
from riseon.release import ReleaseError, publish, redact


def main(argv=None):
    parser = argparse.ArgumentParser(description="Publish one validated immutable RiseOn package asset")
    parser.add_argument("tag")
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--repository", default=os.environ.get("GITHUB_REPOSITORY"))
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--receipt", type=Path)
    parser.add_argument("--request-index", action="store_true")
    args = parser.parse_args(argv)
    if not args.repository:
        parser.error("--repository or GITHUB_REPOSITORY is required")
    try:
        result = publish(args.root, args.repository, args.tag, dry_run=args.dry_run,
                         receipt=args.receipt, request_index=args.request_index)
        print(json.dumps(result, ensure_ascii=True, indent=2))
        return 0
    except (ValueError, OSError, EOFError, tarfile.TarError, subprocess.SubprocessError) as error:
        print(json.dumps({"ok": False, "error": redact(error), "exitCode": getattr(error, "exit_code", 3)}))
        return getattr(error, "exit_code", 3)


if __name__ == "__main__":
    raise SystemExit(main())
