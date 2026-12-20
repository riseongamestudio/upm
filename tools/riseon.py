"""Fetch and verify the pinned RiseOn bundle before delegating to its CLI."""
import sys

sys.dont_write_bytecode = True

import argparse
from contextlib import ExitStack
import hashlib
import importlib.metadata
import importlib.util
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import tarfile
import tempfile
import urllib.request


def bundle_files(root):
    def canonical(path):
        return path.relative_to(root).as_posix()
    return (sorted((root / "tools/riseon").glob("*.py"), key=canonical) +
            sorted((root / "sandbox").rglob("*.cs"), key=canonical) +
            sorted((p for p in (root / "tools/analyzers").rglob("*") if p.is_file()), key=canonical) +
            [root / "tools/rename" / name for name in ("artifacts.py", "build_generators.py", "mapping.json", "rename.py")] +
            [root / "tools/hiddendesk" / name for name in ("UnityLifetime.cs", "hiddendesk.cs", "hiddendesk.ps1")] +
            [root / "tools/unity.py"] +
            [root / "tools/riseon.py"] +
            [root / "sandbox/sandbox.json", root / "tools/riseon/requirements.txt", root / "pack_release.py"])


def verify(root, pin):
    digest = hashlib.sha256()
    for path in bundle_files(root):
        if path.is_symlink() or not path.is_file():
            raise ValueError("Pinned bundle file is missing or a symlink: " + str(path))
        digest.update(path.relative_to(root).as_posix().encode() + b"\0" + path.read_bytes() + b"\0")
    if digest.hexdigest() != pin["sha256"]:
        raise ValueError("Tooling digest differs from riseon-tooling.json; inspect the source/cache")


def download(cache, pin):
    url = "https://codeload.github.com/" + pin["repository"] + "/tar.gz/" + pin["commit"]
    with urllib.request.urlopen(url, timeout=60) as response:
        data = response.read(32 * 1024 * 1024 + 1)
    if len(data) > 32 * 1024 * 1024:
        raise ValueError("Tooling archive exceeds 32 MiB")
    cache.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="riseon-", dir=cache.parent) as temporary:
        staging = Path(temporary) / "bundle"
        staging.mkdir()
        seen, total = set(), 0
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
            for member in archive:
                parts = PurePosixPath(member.name).parts
                if len(parts) < 2:
                    continue
                relative = "/".join(parts[1:])
                selected = (re.fullmatch(r"tools/riseon/[A-Za-z_][A-Za-z_0-9]*\.py", relative) or
                            relative.startswith("tools/analyzers/") or relative == "tools/riseon.py" or
                            relative in ("tools/rename/artifacts.py", "tools/rename/build_generators.py", "tools/rename/mapping.json", "tools/rename/rename.py") or
                            relative in ("tools/unity.py", "tools/hiddendesk/UnityLifetime.cs", "tools/hiddendesk/hiddendesk.cs", "tools/hiddendesk/hiddendesk.ps1") or
                            (relative.startswith("sandbox/") and relative.endswith(".cs")) or
                            relative in ("sandbox/sandbox.json", "tools/riseon/requirements.txt", "pack_release.py"))
                if not selected:
                    continue
                if (PurePosixPath(member.name).is_absolute() or "\\" in relative or
                    any(part in (".", "..") for part in member.name.split("/"))):
                    raise ValueError("Invalid tooling archive member")
                if member.isdir() and member.size == 0:
                    continue
                if not member.isfile() or relative in seen or member.size > 4 * 1024 * 1024:
                    raise ValueError("Invalid tooling archive member")
                total += member.size
                if total > 16 * 1024 * 1024 or len(seen) >= 200:
                    raise ValueError("Tooling content exceeds budget")
                seen.add(relative)
                target = staging / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(archive.extractfile(member).read())
        verify(staging, pin)
        if cache.exists():
            raise ValueError("Tooling cache appeared during download; inspect and retry")
        staging.rename(cache)


def main(argv=None):
    with ExitStack() as resources:
        return delegate(argv, resources)


def delegate(argv, resources):
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--tooling-root", type=Path)
    options, arguments = parser.parse_known_args(argv)
    root = Path(__file__).resolve().parents[1]
    pin = json.loads((root / "riseon-tooling.json").read_bytes())
    if (pin.get("schemaVersion") != 1 or pin.get("repository") != "riseongamestudio/upm" or
        not re.fullmatch(r"[0-9a-f]{40}", pin.get("commit", "")) or
        not re.fullmatch(r"[0-9a-f]{64}", pin.get("sha256", ""))):
        raise ValueError("Invalid riseon-tooling.json pin")
    if sys.version_info < (3, 11):
        raise ValueError("Python 3.11+ is required")
    tooling = options.tooling_root
    if tooling is not None:
        tooling = tooling.resolve()
    else:
        tooling = root / ".riseon-cache" / pin["commit"]
        if not tooling.exists():
            if arguments[:1] == ["check"] or arguments[:2] == ["analyzers", "check"]:
                tooling = Path(resources.enter_context(tempfile.TemporaryDirectory(prefix="riseon-readonly-tooling-"))) / "bundle"
            download(tooling, pin)
    verify(tooling, pin)
    if options.tooling_root is not None:
        # Load the shared Git runner only from the verified bundle.
        spec = importlib.util.spec_from_file_location("riseon_verified_git", tooling / "tools/riseon/git_process.py")
        git_process = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(git_process)
        actual = git_process.run_git("rev-parse", "HEAD", root=tooling, check=True,
                                     capture_output=True, timeout=30).stdout.decode("utf-8").strip()
        if actual != pin["commit"]:
            raise ValueError("Local tooling HEAD differs from pinned commit")
    if arguments == ["bootstrap"]:
        print(json.dumps({"root": str(tooling), "commit": pin["commit"],
                          "requirements": str(tooling / "tools/riseon/requirements.txt")}))
        return 0
    for line in (tooling / "tools/riseon/requirements.txt").read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        package, version = line.strip().split("==", 1)
        try:
            installed = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError:
            installed = None
        if installed != version:
            raise ValueError("Install the pinned requirements reported by: python tools/riseon.py bootstrap")
    with tempfile.TemporaryDirectory(prefix="riseon-bytecode-") as bytecode:
        environment = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONPYCACHEPREFIX=bytecode)
        return subprocess.call([sys.executable, "-B", str(tooling / "tools/riseon/cli.py"), *arguments], env=environment)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:
        print("RiseOn launcher: " + str(error), file=sys.stderr)
        raise SystemExit(2)
