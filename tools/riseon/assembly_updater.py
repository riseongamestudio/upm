"""Build and audit the per-project API Updater profile used by Unity gates."""

import re
from pathlib import PurePosixPath

from .package_inventory import resolved_roots


FLAG = "-disable-assembly-updater"
IGNORED = re.compile(r"Ignoring assembly \[?(.+?\.dll)\]? as requested by command line parameter", re.I)
UPDATE = re.compile(r'AssemblyUpdater\.dll"? (?:checkupdaterconfigs|update) -a "([^"]+\.dll)"', re.I)


def _dlls(root):
    for path in root.rglob("*"):
        if path.suffix.lower() != ".dll" or not path.is_file():
            continue
        relative = path.relative_to(root)
        if not any(part.startswith(".") or part.endswith("~") for part in relative.parts):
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
