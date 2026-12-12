"""Entry point: python tools/riseon/cli.py check|sandbox|init|release|release-status|upgrade-game."""
import argparse
import json
import subprocess
import sys
import tarfile
from pathlib import Path

sys.dont_write_bytecode = True

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    __package__ = "riseon"

from . import REVISION
from .validate import Report, lint_repository, read_archive, read_ref, read_worktree, validate_files


def check(args):
    source = str(args.archive or args.ref or "worktree")
    try:
        if args.archive:
            files = read_archive(args.archive)
        elif args.ref:
            files = read_ref(args.root, args.ref)
        else:
            files = read_worktree(args.root)
        report = validate_files(files, source=source, repository=args.repository, release=args.release,
            pack=args.pack, expected_name=args.expected_name, expected_version=args.expected_version,
            package_folder=args.package_folder, profile=args.profile, network=args.network, tag=args.tag,
            source_kind="archive" if args.archive else "ref" if args.ref else "worktree")
        if args.release and not args.archive and not args.ref:
            report.add("E_SOURCE", "", "Release requires --ref for immutable Git bytes or --archive for exact upload bytes")
        if args.release and args.archive and not (args.expected_name and args.expected_version):
            report.add("E_CONFIG", "", "Release archive requires --expected-name and --expected-version")
    except (OSError, EOFError, ValueError, UnicodeError, tarfile.TarError, subprocess.SubprocessError) as error:
        report = Report(source)
        # Do not print child stderr, credentials or network response bodies.
        message = str(error) if isinstance(error, ValueError) else type(error).__name__ + ": source could not be read"
        report.add("E_ARCHIVE" if args.archive else "E_SOURCE", source, message)
    payload = json.dumps(report.to_dict(), ensure_ascii=True, indent=2) + "\n"
    if args.json_output:
        Path(args.json_output).write_bytes(payload.encode("utf-8"))
    if args.annotations:
        Path(args.annotations).write_bytes(report.annotations().encode("utf-8"))
    print(payload, end="")
    if args.github_annotations:
        print(report.annotations())
    return report.exit_code


def lint(args):
    """Run the complete source/workflow/analyzer gate once and emit one report."""
    try:
        raw = read_ref(args.root, args.ref or "HEAD")
        worktree = read_worktree(args.root)
        payload = lint_repository(raw, worktree, repository=args.repository, pack=args.pack,
                                  profile=args.profile, network=args.network, tag=args.tag)
    except (OSError, EOFError, ValueError, UnicodeError, subprocess.SubprocessError, tarfile.TarError) as error:
        payload = {"schemaVersion": 2, "toolingRevision": REVISION, "source": "lint",
                   "ok": False, "exitCode": 3,
                   "diagnostics": [{"code": "E_SOURCE", "path": str(args.root),
                                    "message": str(error), "severity": "error", "line": 1}],
                   "sections": {}}
    text = json.dumps(payload, ensure_ascii=True, indent=2) + "\n"
    if args.json_output:
        Path(args.json_output).write_bytes(text.encode("utf-8"))
    if getattr(args, "annotations", None):
        lines = []
        for diagnostic in payload.get("diagnostics", []):
            level = "error" if diagnostic.get("severity") == "error" else "warning"
            lines.append(f"::{level} file={diagnostic.get('path','')},line={diagnostic.get('line',1)},title={diagnostic.get('code','lint')}::{diagnostic.get('message','')}")
        Path(args.annotations).write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    if getattr(args, "github_annotations", False):
        print("\n".join(f"::{('error' if d.get('severity') == 'error' else 'warning')} file={d.get('path','')},line={d.get('line',1)},title={d.get('code','lint')}::{d.get('message','')}" for d in payload.get("diagnostics", [])))
    print(text, end="")
    return payload["exitCode"]


def create_parser():
    parser = argparse.ArgumentParser(description="RiseOn tooling contract revision 1; Python 3.11+")
    parser.add_argument("--version", action="version", version=f"riseon revision {REVISION}")
    commands = parser.add_subparsers(dest="command", required=True)
    check_parser = commands.add_parser("check", help="Read-only package validation")
    check_parser.add_argument("--root", type=Path, default=Path.cwd())
    sources = check_parser.add_mutually_exclusive_group()
    sources.add_argument("--worktree", action="store_true")
    sources.add_argument("--ref")
    sources.add_argument("--archive", type=Path)
    choice = check_parser.add_mutually_exclusive_group()
    choice.add_argument("--all", action="store_true")
    choice.add_argument("--pack")
    check_parser.add_argument("--repository", help="owner/repository")
    check_parser.add_argument("--tag", help="Expected tag, checked against package name/path/version")
    check_parser.add_argument("--package-folder", help="Original monorepo folder for an exported archive; '.' for single pack")
    check_parser.add_argument("--expected-name")
    check_parser.add_argument("--expected-version")
    check_parser.add_argument("--release", action="store_true", help="Require published changelog and live dependency closure")
    check_parser.add_argument("--network", action="store_true", help="Check exact dependency closure on a development tree")
    check_parser.add_argument("--profile", choices=["riseon", "vendor"], default="riseon")
    check_parser.add_argument("--json-output", type=Path)
    check_parser.add_argument("--annotations", type=Path)
    check_parser.add_argument("--github-annotations", action="store_true")
    check_parser.set_defaults(func=check)
    consolidated = commands.add_parser("lint", help="Run raw-ref, worktree, workflow and analyzer checks once")
    consolidated.add_argument("--root", type=Path, default=Path.cwd())
    consolidated.add_argument("--ref", default="HEAD")
    consolidated.add_argument("--repository")
    consolidated.add_argument("--pack")
    consolidated.add_argument("--tag")
    consolidated.add_argument("--network", action="store_true")
    consolidated.add_argument("--profile", choices=["riseon", "vendor"], default="riseon")
    consolidated.add_argument("--json-output", type=Path)
    consolidated.add_argument("--annotations", type=Path)
    consolidated.add_argument("--github-annotations", action="store_true")
    consolidated.set_defaults(func=lint)
    from . import sandbox, init_pack, release, upgrade_game, tooling_pin, analyzers, consumer, prepush, repo_meta
    sandbox.add_commands(commands)
    init_pack.add_commands(commands)
    release.add_commands(commands)
    upgrade_game.add_commands(commands)
    tooling_pin.add_commands(commands)
    analyzers.add_commands(commands)
    consumer.add_commands(commands)
    prepush.add_commands(commands)
    repo_meta.add_commands(commands)
    return parser


def main(argv=None):
    parser = create_parser()
    args = parser.parse_args(argv)
    if sys.version_info < (3, 11):
        parser.error("Python 3.11+ is required")
    try:
        from .user_state import repair_legacy_path
        repair_legacy_path()
        return args.func(args)
    except (ValueError, OSError, EOFError, tarfile.TarError, subprocess.SubprocessError) as error:
        from .release import redact
        print(json.dumps({"ok": False, "exitCode": getattr(error, "exit_code", 2), "error": redact(error)}, ensure_ascii=True))
        return getattr(error, "exit_code", 2)


if __name__ == "__main__":
    raise SystemExit(main())
