"""Combine reviewed wave branches with current mains without thawing content."""
import json
import re

from . import tooling_pin
from .git_process import run_git


METADATA = {"riseon-tooling.json", "tools/riseon.py", ".gitattributes", "CONTRIBUTING.md"}
CALLER = re.compile(r"uses:\s*riseongamestudio/upm/\.github/workflows/pack-(lint|release)\.yml@([^\s#]+)")
REVIEWED_DOCUMENTATION = {
    "Analytics": ("a686da16a7464e59328d1034239809df120ac1e7", "Core/README.md"),
    "Notifications": ("cb92152f486a227cfaea98f8c8773ad4259de519", "Cloud/README.md"),
}


def git(root, *args):
    result = run_git("-c", "core.autocrlf=false", *args, root=root, capture_output=True, timeout=120)
    result.check_returncode()
    return result.stdout.decode("utf-8").strip()


def metadata_path(path, files):
    return path in METADATA or (
        path.startswith(".github/workflows/") and path.endswith(".yml") and
        CALLER.search(files.get(path, b"").decode("utf-8-sig")) is not None)


def merge_wave(root, wave, *, frozen, message, read_tree):
    """Three-way merge metadata only for frozen owners; reject content deltas."""
    main = git(root, "rev-parse", "HEAD")
    if frozen:
        base = git(root, "merge-base", main, wave)
        files = read_tree(root, wave)
        changed = git(root, "diff", "--name-only", "-z", base, wave).strip("\0").split("\0")
        forbidden = [path for path in changed if path and not metadata_path(path, files)]
        if forbidden:
            raise ValueError("Frozen wave contains package content: " + ", ".join(forbidden))
    if wave != main:
        git(root, "merge", "--no-ff", wave, "-m", message)
    return git(root, "rev-parse", "HEAD")


def merge_reviewed_documentation(root, repository, *, message):
    """Apply only the exact owner-doc inputs approved for this frozen wave."""
    if repository not in REVIEWED_DOCUMENTATION:
        return None
    commit, path = REVIEWED_DOCUMENTATION[repository]
    parents = git(root, "rev-list", "--parents", "-n", "1", commit).split()
    if len(parents) != 2 or parents[0] != commit:
        raise ValueError("Reviewed documentation input must be one exact single-parent commit")
    changed = git(root, "diff", "--name-only", "-z", parents[1], commit).strip("\0").split("\0")
    if changed != [path]:
        raise ValueError("Reviewed documentation input has unexpected paths: " + ", ".join(changed))
    before = git(root, "rev-parse", "HEAD")
    # A normal merge preserves then-current owner content and stops on conflicts.
    git(root, "merge", "--no-ff", commit, "-m", message)
    return dict(repository=repository, commit=commit, path=path, before=before,
                after=git(root, "rev-parse", "HEAD"))


def verify_tooling(files, selected, public):
    """Check every output against one selected public bundle before acceptance."""
    pin = json.loads(files["riseon-tooling.json"])
    if pin != selected or pin.get("schemaVersion") != 1 or pin.get("repository") != "riseongamestudio/upm":
        raise ValueError("Output tooling pin differs from the selected wave pin")
    if not re.fullmatch(r"[0-9a-f]{40}", pin.get("commit", "")):
        raise ValueError("Expected an immutable tooling SHA")
    if pin["sha256"] != tooling_pin.fingerprint(public, True):
        raise ValueError("Selected tooling bundle digest differs from public bytes")
    if files.get("tools/riseon.py") != public["tools/riseon.py"]:
        raise ValueError("Output launcher differs from selected public tooling")
    kinds = set()
    for path, raw in files.items():
        if not path.startswith(".github/workflows/") or not path.endswith(".yml"):
            continue
        text = raw.decode("utf-8-sig")
        refs = CALLER.findall(text)
        if not refs:
            continue
        inputs = re.findall(r"tooling-sha:\s*([^\s#]+)", text)
        if not inputs or any(sha != pin["commit"] for _, sha in refs) or any(sha != pin["commit"] for sha in inputs):
            raise ValueError("Output workflow/input differs from selected tooling: " + path)
        kinds.update(kind for kind, _ in refs)
    if kinds != {"lint", "release"}:
        raise ValueError("Expected selected lint and release callers")
    for kind in kinds:
        text = public[".github/workflows/pack-" + kind + ".yml"].decode("utf-8-sig")
        expected = tooling_pin.fingerprint(public, kind == "release")
        if re.findall(r"TOOLING_DIGEST:\s*([0-9a-f]{64})", text) != [expected]:
            raise ValueError("Selected public reusable workflow digest differs: " + kind)
    links = re.findall(r"https://github.com/riseongamestudio/upm/blob/([^/\s]+)/", files.get("CONTRIBUTING.md", b"").decode("utf-8-sig"))
    if not links or any(sha != pin["commit"] for sha in links):
        raise ValueError("Contribution rule link differs from selected tooling")
    return dict(ok=True, commit=pin["commit"], sha256=pin["sha256"], callers=sorted(kinds))
