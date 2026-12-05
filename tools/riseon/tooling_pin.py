"""Verify that a caller's immutable tooling pin is public before rollout."""
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import re
import tarfile
import urllib.error
import urllib.request

from .release import ReleaseError

MAX_ARCHIVE = 32 * 1024 * 1024
MAX_CONTENT = 16 * 1024 * 1024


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
        if re.findall(r"TOOLING_DIGEST:\s*([0-9a-f]{64})", text) != [expected]:
            raise ReleaseError("E_TOOLING_DIGEST", "Public reusable workflow fingerprint differs: " + name, 3)
    return {"ok": True, "state": "PUBLIC_TOOLING_VERIFIED", "commit": pin["commit"],
            "sha256": digest, "callers": sorted(set(callers))}


def command(args):
    print(json.dumps(verify(args.root), ensure_ascii=True, indent=2))
    return 0


def add_commands(commands):
    parser = commands.add_parser("check-tooling-pin", help="Read-only public caller pin and bundle verification before push")
    parser.add_argument("--root", type=Path, required=True)
    parser.set_defaults(func=command)
