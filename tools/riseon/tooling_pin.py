"""Verify that a caller's immutable tooling pin is public before rollout."""
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import re
import tarfile
import urllib.error
import urllib.request

from .file_identity import file_identity
from .release import ReleaseError, atomic, dump, replace_text
from .validate import read_ref

MAX_ARCHIVE = 32 * 1024 * 1024
MAX_CONTENT = 16 * 1024 * 1024

WORKFLOW_DIGEST_PATTERN = re.compile(r"(?:TOOLING_DIGEST|workflow/tooling content digest):\s*([0-9a-f]{64})")


def public_files(pin):
    url = "https://codeload.github.com/riseongamestudio/upm/tar.gz/" + pin["commit"]
    try:
        with urllib.request.urlopen(url, timeout=60) as response:
            data = response.read(MAX_ARCHIVE + 1)
    except (OSError, ValueError) as error:
        detail = f"HTTP {error.code}" if isinstance(error, urllib.error.HTTPError) else type(error).__name__
        raise ReleaseError("E_TOOLING_PUBLIC", "Pinned tooling is not publicly downloadable: " + detail, 5) from error
    if len(data) > MAX_ARCHIVE:
        raise ReleaseError("E_TOOLING_ARCHIVE", "Tooling download exceeds budget", 3)
    files, roots, total = {}, set(), 0
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
            for member in archive:
                parts = PurePosixPath(member.name).parts
                if len(parts) < 2:
                    continue
                roots.add(parts[0])
                relative = "/".join(parts[1:])
                selected = (re.fullmatch(r"tools/riseon/[A-Za-z_][A-Za-z_0-9]*\.py", relative) or
                            relative.startswith("tools/analyzers/") or relative == "tools/riseon.py" or
                            relative in ("tools/rename/artifacts.py", "tools/rename/build_generators.py", "tools/rename/mapping.json", "tools/rename/rename.py") or
                            relative in ("tools/unity.py", "tools/hiddendesk/UnityLifetime.cs", "tools/hiddendesk/hiddendesk.cs", "tools/hiddendesk/hiddendesk.ps1") or
                            (relative.startswith("sandbox/") and relative.endswith(".cs")) or
                            relative in ("sandbox/sandbox.json", "tools/riseon/requirements.txt", "pack_release.py",
                                         ".github/workflows/pack-lint.yml", ".github/workflows/pack-release.yml"))
                if not selected:
                    continue
                if (PurePosixPath(member.name).is_absolute() or "\\" in relative or
                        any(p in (".", "..") for p in member.name.split("/"))):
                    raise ValueError("invalid selected archive member")
                if member.isdir() and member.size == 0:
                    continue
                if not member.isfile() or relative in files or member.size > 4 * 1024 * 1024:
                    raise ValueError("invalid selected archive member")
                total += member.size
                if total > MAX_CONTENT or len(files) >= 202:
                    raise ValueError("tooling content exceeds budget")
                files[relative] = archive.extractfile(member).read()
        if len(roots) != 1:
            raise ValueError("expected one GitHub archive root")
    except (OSError, EOFError, ValueError, tarfile.TarError) as error:
        raise ReleaseError("E_TOOLING_ARCHIVE", "Invalid public tooling archive", 3) from error
    return files


def fingerprint(files, publisher):
    paths = sorted(p for p in files if re.fullmatch(r"tools/riseon/[A-Za-z_][A-Za-z_0-9]*\.py", p))
    paths += sorted(p for p in files if p.startswith("sandbox/") and p.endswith(".cs"))
    paths += sorted(p for p in files if p.startswith("tools/analyzers/"))
    paths += sorted(p for p in files if p in ("tools/rename/artifacts.py", "tools/rename/build_generators.py", "tools/rename/mapping.json", "tools/rename/rename.py"))
    if "tools/riseon/unity_process.py" in files:
        paths += ["tools/hiddendesk/" + name for name in ("UnityLifetime.cs", "hiddendesk.cs", "hiddendesk.ps1")]
        paths += ["tools/unity.py"]
    paths += ["tools/riseon.py"] if "tools/riseon.py" in files else []
    paths += ["sandbox/sandbox.json", "tools/riseon/requirements.txt"] + (["pack_release.py"] if publisher else [])
    if not paths or "tools/riseon/cli.py" not in paths:
        raise ReleaseError("E_TOOLING_ARCHIVE", "Tooling archive has no CLI", 3)
    digest = hashlib.sha256()
    try:
        for path in paths:
            digest.update(path.encode() + b"\0" + files[path] + b"\0")
    except KeyError as error:
        raise ReleaseError("E_TOOLING_ARCHIVE", "Required tooling file is missing", 3) from error
    return digest.hexdigest()


def verify(root):
    root = Path(root)
    pin = json.loads((root / "riseon-tooling.json").read_bytes())
    if (pin.get("schemaVersion") != 1 or pin.get("repository") != "riseongamestudio/upm" or
            not re.fullmatch(r"[0-9a-f]{40}", pin.get("commit", "")) or
            not re.fullmatch(r"[0-9a-f]{64}", pin.get("sha256", ""))):
        raise ReleaseError("E_TOOLING_PIN", "Expected an immutable RiseOn tooling pin", 3)
    callers = []
    for path in (root / ".github/workflows").glob("*.yml"):
        text = path.read_text(encoding="utf-8-sig")
        refs = re.findall(r"uses:\s*riseongamestudio/upm/\.github/workflows/(pack-(?:lint|release)\.yml)@([^\s#]+)", text)
        if not refs:
            continue
        inputs = re.findall(r"tooling-sha:\s*([^\s#]+)", text)
        if any(sha != pin["commit"] for _, sha in refs) or not inputs or any(sha != pin["commit"] for sha in inputs):
            raise ReleaseError("E_TOOLING_PIN", "Caller workflow/input differs from pin: " + path.name, 3)
        callers.extend(name for name, _ in refs)
    if not callers:
        raise ReleaseError("E_TOOLING_PIN", "No pinned RiseOn caller workflow found", 3)
    files = public_files(pin)
    launcher = files.get("tools/riseon.py")
    if launcher is not None:
        caller = root / "tools/riseon.py"
        if not caller.is_file() or caller.is_symlink() or caller.read_bytes() != launcher:
            raise ReleaseError("E_TOOLING_LAUNCHER", "Caller launcher differs from pinned public tooling; update launcher and bundle digest together", 3)
    digest = fingerprint(files, True)
    if digest != pin["sha256"]:
        raise ReleaseError("E_TOOLING_DIGEST", "Public bundle differs from the caller pin", 3)
    for name in set(callers):
        path = ".github/workflows/" + name
        text = files.get(path, b"").decode("utf-8")
        expected = fingerprint(files, name == "pack-release.yml")
        if WORKFLOW_DIGEST_PATTERN.findall(text) != [expected]:
            raise ReleaseError("E_TOOLING_DIGEST", "Public reusable workflow fingerprint differs: " + name, 3)
    return {"ok": True, "state": "PUBLIC_TOOLING_VERIFIED", "commit": pin["commit"],
            "sha256": digest, "callers": sorted(set(callers))}


def update(args):
    """Plan or apply a caller update from immutable, locally available Git bytes."""
    if not re.fullmatch(r"[0-9a-f]{40}", args.tooling_sha):
        raise ValueError("--tooling-sha must be a full commit SHA")
    files = read_ref(args.tooling_root, args.tooling_sha)
    digest = fingerprint(files, True)
    for kind in ("lint", "release"):
        workflow = files.get(f".github/workflows/pack-{kind}.yml", b"").decode("utf-8-sig")
        if WORKFLOW_DIGEST_PATTERN.findall(workflow) != [fingerprint(files, kind == "release")]:
            raise ValueError("Pinned reusable workflow fingerprint differs: " + kind)
    root = args.root.resolve()
    pin_path = root / "riseon-tooling.json"
    old_pin = json.loads(pin_path.read_bytes())
    if old_pin.get("repository") != "riseongamestudio/upm" or not re.fullmatch(r"[0-9a-f]{40}", old_pin.get("commit", "")):
        raise ValueError("Expected an existing immutable RiseOn tooling pin")
    pin = dict(schemaVersion=1, repository="riseongamestudio/upm", commit=args.tooling_sha, sha256=digest)
    output = {"riseon-tooling.json": dump(pin), "tools/riseon.py": files["tools/riseon.py"]}
    kinds = set()
    for path in sorted((root / ".github/workflows").glob("*.yml")):
        data = path.read_bytes()
        text = data.decode("utf-8-sig")
        pattern = r"(uses:\s*riseongamestudio/upm/\.github/workflows/pack-(lint|release)\.yml@)[^\s#]+"
        refs = re.findall(pattern, text)
        if not refs:
            continue
        kinds.update(kind for _, kind in refs)
        text = re.sub(pattern, lambda match: match[1] + args.tooling_sha, text)
        text, count = re.subn(r"(tooling-sha:\s*)[^\s#]+", lambda match: match[1] + args.tooling_sha, text)
        if not count:
            raise ValueError("Caller workflow lacks tooling-sha: " + path.name)
        output[path.relative_to(root).as_posix()] = replace_text(data, text)
    if kinds != {"lint", "release"}:
        raise ValueError("Expected both RiseOn lint and release callers")
    attributes = root / ".gitattributes"
    data = attributes.read_bytes() if attributes.exists() else b""
    if "/tools/riseon.py -text" not in data.decode("utf-8-sig").splitlines():
        output[".gitattributes"] = replace_text(data + b"\n", data.decode("utf-8-sig").rstrip() + "\n/tools/riseon.py -text\n")
    contributing = root / "CONTRIBUTING.md"
    if contributing.exists():
        data = contributing.read_bytes()
        # A previous partial update can leave rule links older than old_pin.
        # Contribution rules describe the current contract, so update every
        # immutable UPM documentation link rather than only the last pin.
        text = re.sub(r"https://github\.com/riseongamestudio/upm/blob/(?:[0-9a-f]{40}|main)/",
                      "https://github.com/riseongamestudio/upm/blob/" + args.tooling_sha + "/",
                      data.decode("utf-8-sig"))
        # Only rewrite the explicit old-pin literal; preserve unrelated revisions.
        text = text.replace("pinned to `" + old_pin["commit"] + "`",
                            "pinned to `" + args.tooling_sha + "`")
        output["CONTRIBUTING.md"] = replace_text(data, text)
    previous, changes = {}, {}
    for relative, content in output.items():
        path = root / relative
        if (not file_identity(path, root).is_relative_to(file_identity(root, root))
                or any(parent.is_symlink() for parent in [path, *path.parents] if parent != root.parent)):
            raise ValueError("Caller destination must not use symlinks: " + relative)
        previous[relative] = path.read_bytes() if path.exists() else None
        if previous[relative] != content:
            changes[relative] = content
    written = []
    if args.apply:
        try:
            for relative, content in changes.items():
                atomic(root / relative, content)
                written.append(relative)
        except OSError:
            for relative in reversed(written):
                if previous[relative] is None:
                    (root / relative).unlink()
                else:
                    atomic(root / relative, previous[relative])
            raise
    result = dict(ok=True, state="APPLIED" if args.apply else "DRY_RUN", commit=args.tooling_sha,
                  sha256=digest, changedPaths=sorted(changes), publicVerified=False)
    print(json.dumps(result, ensure_ascii=True, indent=2))
    return 0


def command(args):
    print(json.dumps(verify(args.root), ensure_ascii=True, indent=2))
    return 0


def add_commands(commands):
    parser = commands.add_parser("check-tooling-pin", help="Read-only public caller pin and bundle verification before push")
    parser.add_argument("--root", type=Path, required=True)
    parser.set_defaults(func=command)

    updater = commands.add_parser("update-tooling", help="Update caller pin, launcher and workflows from a reviewed local Git revision")
    updater.add_argument("--root", type=Path, required=True)
    updater.add_argument("--tooling-root", type=Path, required=True)
    updater.add_argument("--tooling-sha", required=True)
    mode = updater.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--apply", action="store_true")
    updater.set_defaults(func=update)
