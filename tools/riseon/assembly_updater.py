"""Build and audit the per-project API Updater profile used by Unity gates."""

import re
import struct
from pathlib import PurePosixPath

from .package_inventory import resolved_roots


FLAG = "-disable-assembly-updater"
IGNORED = re.compile(r"Ignoring assembly \[?(.+?\.dll)\]? as requested by command line parameter", re.I)
UPDATE = re.compile(r'AssemblyUpdater\.dll"? (?:checkupdaterconfigs|update) -a "([^"]+\.dll)"', re.I)


def _native_dll(path):
    """Recognize native PE DLLs; unknown/truncated files remain audited."""
    with path.open("rb") as stream:
        header = stream.read(64)
        if len(header) != 64 or header[:2] != b"MZ":
            return False
        offset = struct.unpack_from("<I", header, 60)[0]
        if offset < 64 or offset > 1024 * 1024:
            return False
        stream.seek(offset)
        pe = stream.read(24)
        if len(pe) != 24 or pe[:4] != b"PE\0\0" or not struct.unpack_from("<H", pe, 22)[0] & 0x2000:
            return False
        size = struct.unpack_from("<H", pe, 20)[0]
        optional = stream.read(size)
        if len(optional) != size or size < 2:
            return False
        magic = struct.unpack_from("<H", optional)[0]
        directory = 96 if magic == 0x10b else 112 if magic == 0x20b else None
        if directory is None or size < directory:
            return False
        count = struct.unpack_from("<I", optional, directory - 4)[0]
        if count <= 14:
            return True
        if size < directory + 15 * 8:
            return False
        return struct.unpack_from("<II", optional, directory + 14 * 8) == (0, 0)


def _dlls(root):
    for path in root.rglob("*"):
        if path.suffix.lower() != ".dll" or not path.is_file():
            continue
        relative = path.relative_to(root)
        if not any(part.startswith(".") or part.endswith("~") for part in relative.parts) and not _native_dll(path):
            yield relative.as_posix()


def _files(project, builtin_root, require_lock):
    yield from (("Assets/" + name, False) for name in _dlls(project / "Assets"))
    for name, root in resolved_roots(project, builtin_root, require_lock=require_lock):
        yield from ((f"Packages/{name}/{dll}", name.startswith("com.riseon.")) for dll in _dlls(root))


def project_path(arguments, cwd, *, create=False):
    lower = [arg.lower() for arg in arguments]
    for flag in ("-projectpath", "-createproject") if create else ("-projectpath",):
        if flag in lower:
            return (cwd / arguments[lower.index(flag) + 1]).resolve()
    return None


def profile(arguments, cwd, *, builtin_root=None, require_lock=True):
    if any(arg.lower() == FLAG for arg in arguments):
        raise ValueError(f"{FLAG} is managed by the shared Unity gate profile")
    if (project := project_path(arguments, cwd, create=True)) is None:
        return None
    files = sorted(set(_files(project, builtin_root, require_lock)))
    vendor = [path for path, riseon in files if not riseon]
    first_party = [path for path, riseon in files if riseon]
    protected = {PurePosixPath(path).name.casefold() for path in first_party}
    targets = sorted({path if PurePosixPath(path).name.casefold() in protected else PurePosixPath(path).name
                      for path in vendor}, key=str.casefold)
    # No argument is the only safe form for an empty profile: a bare flag skips everything.
    if targets:
        arguments.extend([FLAG, *targets])
    return dict(targets=targets, vendorFiles=vendor, riseOnFiles=first_party)


def audit(log, profile):
    def logical(path):
        path = path.replace("\\", "/").casefold()
        path = re.sub(r"(?:^|.*/)library/packagecache/([^/@]+)(?:@[^/]+)?/", r"packages/\1/", path)
        return path if path.startswith(("assets/", "packages/")) else re.sub(r"^.*?/(assets|packages)/", r"\1/", path)

    def matches(path, target):
        path, target = path.replace("\\", "/").casefold(), target.casefold()
        return path == target or path.endswith("/" + target)

    vendor = {logical(path): path for path in profile["vendorFiles"]}
    ignored = set()
    unexpected = set()
    updated_vendor = set()
    with log.open(encoding="utf-8", errors="replace") as lines:
        for line in lines:
            if match := IGNORED.search(line):
                path = match[1]
                ignored.add(path)
                if (logical(path) not in vendor
                        or not any(matches(logical(path), target) for target in profile["targets"])):
                    unexpected.add(path)
            if match := UPDATE.search(line):
                path = match[1]
                if not logical(path).startswith("packages/com.riseon."):
                    updated_vendor.add(path)
    skipped = {logical(path) for path in ignored - unexpected}
    return dict(ignored=sorted(ignored), unexpectedIgnored=sorted(unexpected), vendorUpdaterCommands=sorted(updated_vendor),
                missingSkippedFiles=sorted(vendor[path] for path in vendor.keys() - skipped))
