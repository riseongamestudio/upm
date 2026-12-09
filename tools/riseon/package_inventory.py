"""Resolve and inventory the packages of the actual Unity gate project."""

from contextlib import ExitStack
import json
from pathlib import Path
import shutil
from tempfile import mkdtemp

from .config import UNITY_VERSION

HARNESS = Path(__file__).resolve().parents[2] / "sandbox/Editor/RiseOnPackageInventory.cs"
LOCK = "Packages/packages-lock.json"
PLAN = "riseon-package-plan.json"


def builtin_packages(unity):
    resources = (unity.parent / "Data/Resources", unity.parent.parent / "Resources")
    roots = (path / "PackageManager/BuiltInPackages" for path in resources)
    return next((root for root in roots if root.is_dir()), None)


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig")) if path.is_file() else {}


def _dependencies(project):
    packages = project / "Packages"
    manifest = read(packages / "manifest.json")
    embedded = {doc["name"]: root for root in sorted(packages.iterdir()) if (doc := read(root / "package.json")).get("name")} if packages.is_dir() else {}
    return manifest, embedded


def resolved_roots(project, builtin_root=None, *, require_lock=True):
    packages = project / "Packages"
    manifest, embedded = _dependencies(project)
    lock = read(project / LOCK).get("dependencies", {})
    missing = (set(manifest.get("dependencies", {})) | embedded.keys()) - lock.keys()
    if require_lock and missing:
        raise ValueError("Project package lock is missing " + ", ".join(sorted(missing)))
    if not require_lock:
        # Standalone inventory fixtures and projects without registry input.
        for name, root in embedded.items():
            if name not in lock:
                yield name, root
    cache = {}
    for root in (project / "Library/PackageCache").iterdir() if (project / "Library/PackageCache").is_dir() else ():
        if root.is_symlink():
            continue
        info = read(root / "package.json")
        if info.get("name"):
            cache.setdefault(info["name"], []).append((root, info.get("version")))
    for name, entry in sorted(lock.items()):
        source, version = entry["source"], entry["version"]
        if name in embedded:
            # During preparation UPM treats hidden embedded packages as local
            # packages. They are restored to their proper paths before import.
            candidates = [embedded[name]]
        elif source == "builtin":
            candidates = [builtin_root / name] if builtin_root else []
        elif source == "local" and version.startswith("file:"):
            candidates = [(packages / version[5:]).resolve()]
        elif source in {"registry", "local-tarball", "git"}:
            candidates = [root for root, installed_version in cache.get(name, ())
                          if (source != "registry" or installed_version == version)]
            if source == "git" and len(candidates) > 1 and entry.get("hash"):
                candidates = [root for root in candidates if root.name.partition("@")[2]
                              and entry["hash"].startswith(root.name.partition("@")[2])]
        else:
            candidates = []
        if len(candidates) != 1 or read(candidates[0] / "package.json").get("name") != name:
            raise ValueError(f"Expected one resolved package directory for {name}@{version} in {project}, found {candidates}")
        if source in {"builtin", "registry"} and read(candidates[0] / "package.json").get("version") != version:
            raise ValueError(f"Resolved version of {name} does not match {version} in {project}")
        yield name, candidates[0]


def resolve(project, log, launch):
    manifest, embedded = _dependencies(project)
    dependencies = manifest.get("dependencies", {})
    if not dependencies and not embedded:
        return False
    if not manifest.get("enableLockFile", True):
        raise ValueError("The API Updater profile requires a package lock")
    if (project / "Temp/UnityLockfile").exists():
        raise ValueError(f"Project is already open: {project}")
    if (project / PLAN).exists():
        raise ValueError(f"Unexpected existing package plan: {project / PLAN}")
    # Use the project path and its own fresh Library. The seed Editor sees only
    # our resolver source and an empty manifest until asset importing is paused.
    # User assets and project settings are restored as-is before the real launch.
    staging = Path(mkdtemp(prefix="r-", dir=project.parent))
    old_lock = staging / "packages-lock.json"
    path = project / "Packages/manifest.json"
    lock = project / LOCK
    plan = project / PLAN
    library = project / "Library"
    prior_library = staging / "Library"
    success = False
    lock_staged = False
    try:
        with ExitStack() as restore:
            def park(original, saved):
                existed = original.exists()
                if existed:
                    original.rename(saved)

                @restore.callback
                def replace():
                    if original.is_dir():
                        shutil.rmtree(original)
                    elif original.exists():
                        original.unlink()
                    if existed:
                        saved.rename(original)

            if library.exists():
                library.rename(prior_library)
            if lock.exists():
                lock.rename(old_lock)
            lock_staged = True
            park(project / "Assets", staging / "Assets")
            park(project / "ProjectSettings", staging / "ProjectSettings")
            park(path, staging / "manifest.json")
            for name, original in embedded.items():
                park(original, staging / name)
            selectors = []
            for name, source in dependencies.items():
                if name in embedded:
                    continue
                if source.startswith("file:"):
                    selectors.append("file:" + (project / "Packages" / source[5:]).resolve().as_posix())
                elif "://" in source or source.startswith(("git@", "git+")):
                    selectors.append(source)
                else:
                    selectors.append(f"{name}@{source}")
            selectors.extend("file:" + (staging / name).as_posix() for name in embedded)
            seed = dict(manifest, dependencies={})
            seed.pop("testables", None)
            path.write_text(json.dumps(seed), encoding="utf-8")
            settings = project / "ProjectSettings"
            settings.mkdir()
            version = staging / "ProjectSettings/ProjectVersion.txt"
            (settings / version.name).write_bytes(version.read_bytes() if version.is_file() else
                                                   ("m_EditorVersion: " + UNITY_VERSION + "\n").encode())
            editor = project / "Assets/Editor"
            editor.mkdir(parents=True)
            shutil.copyfile(HARNESS, editor / HARNESS.name)
            plan.write_text(json.dumps({"selectors": selectors}), encoding="utf-8")
            code = launch(["-batchmode", "-nographics", "-projectPath", str(project), "-job-worker-count", "2",
                           "-executeMethod", "RiseOn.Sandbox.RiseOnPackageInventory.Run"], log)
            if code or not read(lock).get("dependencies"):
                raise ValueError(f"Unity could not resolve packages before import (exit {code}); log: {log}")
        success = True
    finally:
        plan.unlink(missing_ok=True)
        if not success:
            # Preserve the initial project if resolution failed. Evidence logs
            # are outside Library and are never removed by this rollback.
            if prior_library.exists():
                if library.exists():
                    shutil.rmtree(library)
                prior_library.rename(library)
            if lock_staged:
                lock.unlink(missing_ok=True)
                if old_lock.is_file():
                    old_lock.rename(lock)
        # Never delete a displaced source directory if a restoration failed.
        if not any((staging / name).exists() for name in ("Assets", "ProjectSettings", "manifest.json", *embedded)):
            shutil.rmtree(staging)
    return True
