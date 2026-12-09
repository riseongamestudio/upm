"""Build and audit the per-project API Updater profile used by Unity gates."""

import json
import re
from pathlib import Path, PurePosixPath


FLAG = "-disable-assembly-updater"
IGNORED = re.compile(r"Ignoring assembly \[?(.+?\.dll)\]? as requested by command line parameter", re.I)
UPDATE = re.compile(r'AssemblyUpdater\.dll"? (?:checkupdaterconfigs|update) -a "([^"]+\.dll)"', re.I)


def _read(path):
    return json.loads(path.read_text(encoding="utf-8-sig")) if path.is_file() else {}


def _dlls(root):
    for path in root.rglob("*"):
        if path.suffix.lower() != ".dll" or not path.is_file():
            continue
        relative = path.relative_to(root)
        if not any(part.startswith(".") or part.endswith("~") for part in relative.parts):
            yield relative.as_posix()


def _files(project, resolved_project=None, builtin_root=None):
    yield from (("Assets/" + name, False) for name in _dlls(project / "Assets"))
    packages = project / "Packages"
    dependencies = _read(packages / "manifest.json").get("dependencies", {})
    for root in sorted(packages.iterdir()) if packages.is_dir() else ():
        name = _read(root / "package.json").get("name")
        if name:
            yield from (("Packages/" + root.name + "/" + dll, name.startswith("com.riseon.")) for dll in _dlls(root))
    for name, source in dependencies.items():
        if isinstance(source, str) and source.startswith("file:"):
            root = (packages / source[5:]).resolve()
            if root.is_dir():
                name = _read(root / "package.json").get("name", name)
                for dll in _dlls(root):
                    yield f"Packages/{name}/{dll}", name.startswith("com.riseon.")
    for source_project in {project, resolved_project} - {None}:
        lock = _read(source_project / "Packages/packages-lock.json").get("dependencies", {})
        if builtin_root:
            for name, entry in lock.items():
                if entry.get("source") != "builtin":
                    continue
                root = builtin_root / name
                info = _read(root / "package.json")
                if info.get("name") == name and info.get("version") == entry.get("version"):
                    for dll in _dlls(root):
                        yield f"Packages/{name}/{dll}", name.startswith("com.riseon.")
        for root in (source_project / "Library/PackageCache").glob("*"):
            name, _, _ = root.name.partition("@")
            entry = lock.get(name, {})
            if entry.get("source") not in {"registry", "local-tarball", "git"}:
                continue
            manifest = _read(root / "package.json")
            if manifest.get("name") != name:
                continue
            if entry["source"] == "registry" and manifest.get("version") != entry.get("version"):
                continue
            if source_project != project and entry.get("depth") == 0 and dependencies.get(name) != entry.get("version"):
                continue
            for dll in _dlls(root):
                yield f"Packages/{name}/{dll}", name.startswith("com.riseon.")


def project_path(arguments, cwd, *, create=False):
    lower = [arg.lower() for arg in arguments]
    for flag in ("-projectpath", "-createproject") if create else ("-projectpath",):
        if flag in lower:
            return (cwd / arguments[lower.index(flag) + 1]).resolve()
    return None


def profile(arguments, cwd, resolved_project=None, materialized=None, builtin_root=None):
    if any(arg.lower() == FLAG for arg in arguments):
        raise ValueError(f"{FLAG} is managed by the shared Unity gate profile")
    if (project := project_path(arguments, cwd, create=True)) is None:
        return None
    if resolved_project is not None:
        resolved_project = resolved_project.resolve()
        manifest = Path("Packages/manifest.json")
        if _read(project / manifest) != _read(resolved_project / manifest):
            raise ValueError("Assembly updater inventory must have the same project manifest")
        if not (resolved_project / "Packages/packages-lock.json").is_file():
            raise ValueError("Assembly updater inventory must have a resolved package lock")
    if materialized is None:
        files = sorted(set(_files(project, resolved_project, builtin_root)))
    else:
        files = sorted(set([*(("Assets/" + name, False) for name in _dlls(project / "Assets")), *materialized]))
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

    vendor = {logical(path) for path in profile["vendorFiles"]}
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
                if not re.search(r"(?:^|[/\\])com\.riseon\.[^/\\]+[/\\]", path, re.I):
                    updated_vendor.add(path)
    return dict(ignored=sorted(ignored), unexpectedIgnored=sorted(unexpected), vendorUpdaterCommands=sorted(updated_vendor))
