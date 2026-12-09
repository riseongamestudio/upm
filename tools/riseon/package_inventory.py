"""Resolve cold Unity package files without compiling or importing them."""

import hashlib
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from .config import UNITY_VERSION


HARNESS = Path(__file__).resolve().parents[2] / "sandbox/Editor/RiseOnPackageInventory.cs"
STAMP = "Library/RiseOnPackageInventory.json"


def builtin_packages(unity):
    resources = (unity.parent / "Data/Resources", unity.parent.parent / "Resources")
    roots = (path / "PackageManager/BuiltInPackages" for path in resources)
    return next((root for root in roots if root.is_dir()), None)


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig")) if path.is_file() else {}


def dependencies(project):
    packages = project / "Packages"
    manifest = read(packages / "manifest.json")
    selectors = {}
    local = {}
    for name, selector in manifest.get("dependencies", {}).items():
        if selector.startswith("file:"):
            path = (packages / selector[5:]).resolve()
            selectors[name] = "file:" + path.as_posix()
            if path.is_dir():
                local[name] = path
        elif "://" in selector or selector.startswith("git@"):
            selectors[name] = selector
        else:
            selectors[name] = name + "@" + selector
    for path in sorted(packages.iterdir()) if packages.is_dir() else ():
        if name := read(path / "package.json").get("name"):
            selectors[name] = "file:" + path.resolve().as_posix()
            local[name] = path
    return manifest, selectors, local


def signature(project):
    manifest, selectors, local = dependencies(project)
    lock = read(project / "Packages/packages-lock.json")
    if not selectors or not lock.get("dependencies"):
        return None
    inputs = (manifest, selectors, [read(path / "package.json") for _, path in sorted(local.items())], lock)
    return hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()


def cached(project):
    current = signature(project)
    if not current or read(project / STAMP).get("sha256") != current:
        return False
    lock = read(project / "Packages/packages-lock.json")["dependencies"]
    cache = project / "Library/PackageCache"
    manifests = [read(path / "package.json") for path in cache.glob("*")]
    return all(any(doc.get("name") == name and (item["source"] != "registry" or doc.get("version") == item["version"])
                   for doc in manifests)
               for name, item in lock.items() if item["source"] in {"registry", "local-tarball", "git"})


def remember(project):
    if current := signature(project):
        (project / STAMP).write_text(json.dumps({"sha256": current}), encoding="utf-8")


def resolve(project, log, launch):
    manifest, selectors, _ = dependencies(project)
    if not selectors or cached(project):
        return None
    with TemporaryDirectory(prefix="r-", dir=project.parent) as directory:
        scratch = Path(directory)
        packages = scratch / "Packages"
        packages.mkdir()
        # Keep scoped registries and project resolution settings. Add the
        # actual selectors only after the resolver project opens.
        seed = dict(manifest, dependencies={})
        seed.pop("testables", None)
        (packages / "manifest.json").write_text(json.dumps(seed), encoding="utf-8")
        settings = scratch / "ProjectSettings"
        settings.mkdir()
        version = project / "ProjectSettings/ProjectVersion.txt"
        if version.is_file():
            shutil.copyfile(version, settings / version.name)
        else:
            (settings / version.name).write_text("m_EditorVersion: " + UNITY_VERSION + "\n", encoding="utf-8")
        editor = scratch / "Assets/Editor"
        editor.mkdir(parents=True)
        shutil.copyfile(HARNESS, editor / HARNESS.name)
        (scratch / "riseon-package-plan.json").write_text(json.dumps({"selectors": list(selectors.values())}), encoding="utf-8")
        code = launch(["-batchmode", "-nographics", "-projectPath", str(scratch), "-job-worker-count", "2",
                       "-executeMethod", "RiseOn.Sandbox.RiseOnPackageInventory.Run"], log)
        receipt = read(scratch / "riseon-package-list.json")
        if code or not isinstance(receipt.get("packages"), list):
            raise ValueError(f"Unity could not materialize the API Updater package inventory (exit {code}); log: {log}")
        roots = {item["name"]: Path(item["path"]) for item in receipt["packages"] if item.get("path")}
        if not set(selectors).issubset(roots) or any(not root.is_dir() for root in roots.values()):
            raise ValueError(f"Unity returned an incomplete API Updater package inventory; log: {log}")
        # Keep only the name list; actual package files are never copied into
        # the consumer project.
        from .assembly_updater import _dlls
        return [(f"Packages/{name}/{dll}", name.startswith("com.riseon."))
                for name, root in roots.items() for dll in _dlls(root)]
