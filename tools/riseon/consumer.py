"""Import registry consumers or explicitly inspect an existing integration project."""
import base64
import hashlib
import json
from pathlib import Path
import re
import shutil
import sys
import tarfile
import urllib.request

from . import asset_import, compiler_log, config, semver
from .file_identity import file_identity
from .sandbox import HARNESS, batched_gate, no_odin_errors, prepare_batch, required_assemblies, resolved_inventory, run_unity, _write
from .validate import Registry, read_archive

ASSET_HARNESS = HARNESS.with_name("RiseOnAssetChecks.cs")


def batched_consumer_gate(unity, project, steps, log, timeout, **options):
    """Run consumer import, compile and force-load probes in one Editor session."""
    return batched_gate(unity, project, steps, log, timeout, launcher=run_unity, **options)


def primary_assemblies(inventory):
    namespaces = {r["namespace"] for package in inventory for r in package["requirements"]}
    editor = [{"assemblies": [a for a in package["assemblies"] if a["name"] in {n + ".Editor" for n in namespaces}]}
              for package in inventory]
    # Optional integrations follow Unity's versionDefines; primary assemblies must always exist with Odin.
    return sorted(namespaces | set(required_assemblies(editor, "Editor")))


def cached_manifest(actual, root, digest):
    """The manifest Unity cached for the archive with this digest, or None when it came from another archive.
    Older Editors write the digest into the manifest; Unity 6000.7 keeps only its first characters in the folder name."""
    value = config.json_object(actual)
    fingerprint = value.pop("_fingerprint", None)
    if fingerprint is None:
        prefix = root.name.rpartition("@")[2]
        return value if len(prefix) >= 8 and digest.startswith(prefix) else None
    return value if fingerprint == digest else None


def registry_bytes(project, lock, output):
    registry, matched = Registry(), {}
    for name, item in lock.items():
        if not name.startswith("com.riseon."):
            continue
        if item.get("source") != "registry" or item.get("url", "").rstrip("/") != "https://upm.riseongamestudio.com":
            raise ValueError("Consumer must resolve RiseOn from registry: " + name)
        manifest = registry.lookup(name, item["version"])
        if manifest is None:
            raise ValueError("Registry version missing: " + name)
        dist = manifest["dist"]
        with urllib.request.urlopen(dist["tarball"], timeout=90) as response:
            data = response.read(config.MAX_ARCHIVE_BYTES + 1)
        if (len(data) > config.MAX_ARCHIVE_BYTES or hashlib.sha1(data).hexdigest() != dist["shasum"]
                or "sha512-" + base64.b64encode(hashlib.sha512(data).digest()).decode() != dist["integrity"]):
            raise ValueError("Registry distribution integrity mismatch: " + name)
        archive = output / (name + "-" + item["version"] + ".tgz")
        archive.write_bytes(data)
        files = read_archive(archive)
        roots = list((project / "Library/PackageCache").glob(name + "@*"))
        if len(roots) != 1:
            raise ValueError("Expected one consumer cache for " + name)
        for relative, expected in files.items():
            actual = (roots[0] / relative).read_bytes()
            if relative == "package.json":
                if cached_manifest(actual, roots[0], dist["shasum"]) != config.json_object(expected):
                    raise ValueError("Cached manifest mismatch: " + name)
            elif actual != expected:
                raise ValueError("Cached asset bytes mismatch: " + name + "/" + relative)
            if asset_import.inspect(expected):
                raise ValueError("Invalid served YAML EOF: " + name + "/" + relative)
        matched[name] = dict(version=item["version"], files=len(files), sha256=hashlib.sha256(data).hexdigest())
    return matched


def archive_inputs(project, dependencies, existing, allowed):
    """Snapshot declared tarballs before Unity runs; folders remain integration-only."""
    archives = {}
    for name, version in dependencies.items():
        if not name.startswith("com.riseon.") or not isinstance(version, str) or not version.startswith("file:"):
            continue
        if not allowed:
            raise ValueError("Local RiseOn packages require --allow-local-packages")
        path = (project / "Packages" / version[5:]).resolve()
        if path.is_file() and path.suffix == ".tgz":
            try:
                files = read_archive(path)
            except (OSError, EOFError, tarfile.TarError) as error:
                raise ValueError("Invalid consumer archive: " + name) from error
            manifest = config.json_object(files.get("package.json", b"{}"))
            if manifest.get("name") != name:
                raise ValueError("Archive package name differs from requested dependency: " + name)
            semver.parse(manifest.get("version"))
            archives[name] = dict(path=path, files=files, version=manifest["version"],
                                  sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                                  fingerprint=hashlib.md5(path.read_bytes()).hexdigest())
        elif not existing:
            raise ValueError("Fresh consumers allow only file: .tgz archives, not local directories")
    return archives


def archive_bytes(project, lock, inventory, archives):
    matched = {}
    for name, archive in archives.items():
        item = lock.get(name, {})
        if item.get("source") != "local-tarball" or not item.get("version", "").startswith("file:"):
            raise ValueError("Expected local-tarball lock source: " + name)
        requested = (project / "Packages" / item["version"][5:]).resolve()
        if file_identity(requested, project) != file_identity(archive["path"], project):
            raise ValueError("Resolved archive path differs from request: " + name)
        if hashlib.sha256(archive["path"].read_bytes()).hexdigest() != archive["sha256"]:
            raise ValueError("Archive changed during consumer import: " + name)
        root = next((Path(x["root"]) for x in inventory if x["name"] == name), None)
        if root is None:
            raise ValueError("Archive package is absent from resolved inventory: " + name)
        for relative, expected in archive["files"].items():
            actual = (root / relative).read_bytes()
            if relative == "package.json":
                if cached_manifest(actual, root, archive["fingerprint"]) != config.json_object(expected):
                    raise ValueError("Cached archive manifest mismatch: " + name)
            elif actual != expected:
                raise ValueError("Cached archive asset bytes mismatch: " + name + "/" + relative)
            if asset_import.inspect(expected):
                raise ValueError("Invalid archive YAML EOF: " + name + "/" + relative)
        matched[name] = dict(version=archive["version"], files=len(archive["files"]),
                             sha256=archive["sha256"], source="local-tarball")
    return matched


def _check(args):
    project, output = args.project.resolve(), args.output.resolve()
    existing = args.existing_project
    if file_identity(output, project).is_relative_to(file_identity(project, project)):
        raise ValueError("Evidence output must be outside the consumer project")
    if existing:
        if not (project / "Packages/manifest.json").is_file():
            raise ValueError("--existing-project requires an existing Unity project")
    elif project.exists():
        raise ValueError("Consumer project must be new; use --existing-project for integration checks")
    manifest = config.json_object(args.manifest.read_bytes())
    dependencies = manifest.get("dependencies", {})
    if not dependencies or manifest.get("testables"):
        raise ValueError("Consumer requires dependencies and no testables")
    for name, version in dependencies.items():
        if isinstance(version, str) and version.startswith("file:") and name.startswith("com.riseon.") and args.allow_local_packages:
            continue
        semver.parse(version)
    archives = archive_inputs(project, dependencies, existing, args.allow_local_packages)
    if existing and config.json_object((project / "Packages/manifest.json").read_bytes()) != manifest:
        raise ValueError("Existing project manifest differs from --manifest; no files were replaced")
    if not any(name.startswith("com.riseon.") for name in dependencies):
        raise ValueError("Consumer requires a RiseOn package")
    if args.profile == "odin" and not existing and not args.odin_source:
        raise ValueError("Odin consumer requires a licensed --odin-source")
    if existing and args.odin_source:
        raise ValueError("Existing project must already contain its Odin profile; omit --odin-source")
    if args.profile == "no-odin" and args.odin_source:
        raise ValueError("no-odin consumer cannot install Odin")
    output.mkdir(parents=True, exist_ok=True)
    if (output / "consumer.json").exists():
        raise ValueError("Evidence output already contains a consumer report")
    project.parent.mkdir(parents=True, exist_ok=True)
    unity = args.unity.resolve()
    if not existing:
        status = run_unity(unity, ["-createProject", str(project), "-quit"], output / "create.log", args.timeout)
        if status:
            raise ValueError("Consumer creation failed")
    version = (project / "ProjectSettings/ProjectVersion.txt").read_text(encoding="utf-8")
    if "m_EditorVersion: " + config.UNITY_VERSION + "\n" not in version:
        raise ValueError("Consumer Unity version differs from the pinned version")
    if not existing:
        (project / "Packages/manifest.json").write_bytes(args.manifest.read_bytes())
        (project / "Packages/packages-lock.json").unlink(missing_ok=True)
        if args.profile == "odin":
            if not list(args.odin_source.rglob("Sirenix.OdinInspector.Attributes.dll")):
                raise ValueError("Licensed Odin source is incomplete")
            shutil.copytree(args.odin_source, project / "Assets/Plugins/Sirenix")
            settings = project / "ProjectSettings/ProjectSettings.asset"
            data, count = re.subn(rb"  scriptingDefineSymbols:(?: \{\})?\r?\n(?:    [^\r\n]*\r?\n)*",
                                 b"  scriptingDefineSymbols:\n    Standalone: ODIN_INSPECTOR_4_1\n", settings.read_bytes())
            if count != 1:
                raise ValueError("Expected one scriptingDefineSymbols block")
            settings.write_bytes(data)
    if existing and args.profile == "odin":
        if not list((project / "Assets").rglob("Sirenix.OdinInspector.Attributes.dll")) or "ODIN_INSPECTOR_4_1" not in (project / "ProjectSettings/ProjectSettings.asset").read_text(encoding="utf-8-sig"):
            raise ValueError("Existing Odin project requires installed licensed Odin and ODIN_INSPECTOR_4_1")
    if args.profile == "odin":
        for source in (HARNESS, ASSET_HARNESS):
            harness = project / "Assets/Editor" / source.name
            if harness.exists() and harness.read_bytes() != source.read_bytes():
                raise ValueError("Existing gate harness differs; choose a disposable project copy")
            if not harness.exists():
                harness.parent.mkdir(parents=True, exist_ok=True)
                harness.write_bytes(source.read_bytes())
                args._added_harness.append(harness)
    log = output / "import.log"
    state = {"packages": [{"name": name} for name in dependencies if name.startswith("com.riseon.")]}
    if args.profile == "odin":
        prepare_batch(unity, project, output / "packages.log", args.timeout)
        inventory = resolved_inventory(project, state)
        required = primary_assemblies(inventory)
        status = batched_consumer_gate(unity, project, [
            {"name": "import", "kind": "import"},
            {"name": "compile-Editor", "kind": "compile", "target": "Editor", "expectedAssemblies": required},
            {"name": "pack-probe", "kind": "pack-probe"}
        ], log, args.timeout)
    else:
        # Requirements intentionally prevent the harness from compiling without Odin.
        status = run_unity(unity, ["-projectPath", str(project), "-buildTarget", "win64" if sys.platform == "win32" else "osxuniversal" if sys.platform == "darwin" else "linux64", "-job-worker-count", "2", "-quit"], log, args.timeout)
    text = log.read_text(encoding="utf-8", errors="strict")
    failures = asset_import.errors(text)
    inventory = resolved_inventory(project, state)
    expected = [r for package in inventory for r in package["requirements"]]
    compiler = compiler_log.errors(text)
    warnings = compiler_log.harness_warnings(text)
    if args.profile == "no-odin":
        compiled, details = no_odin_errors(text, expected, project)
        compiled = compiled and status == 1 and not list((project / "Assets").rglob("*Sirenix*.dll"))
        compiled = compiled and "ODIN_INSPECTOR_4_1" not in (project / "ProjectSettings/ProjectSettings.asset").read_text(encoding="utf-8-sig")
    else:
        required = primary_assemblies(inventory)
        missing = [name for name in required if not (project / "Library/ScriptAssemblies" / (name + ".dll")).is_file()]
        compiled, details = status == 0 and not compiler and not missing, {"compiler": compiler, "missingAssemblies": missing, "requiredAssemblies": required}
    loaded = {}
    if compiled and not failures and args.profile == "odin":
        batch = json.loads((project / "batch-result.json").read_bytes())
        probe = next((item for item in batch.get("operations", []) if item.get("name") == "pack-probe"), {})
        asset_result = Path(probe.get("resultPath", output / "missing-assets.json"))
        loaded = json.loads(asset_result.read_bytes()) if asset_result.exists() else {}
        compiled = batch.get("ok") is True and probe.get("ok") is True and loaded.get("ok") is True
        _write(output / "assets.json", loaded)
        _write(output / "batch-result.json", batch)
    lock = config.json_object((project / "Packages/packages-lock.json").read_bytes())
    _write(output / "lock.json", lock)
    for name, version in dependencies.items():
        if not name.startswith("com.riseon."):
            continue
        if version.startswith("file:") and args.allow_local_packages:
            if name in archives:
                continue
            requested = project / "Packages" / version[5:]
            actual = next((Path(item["root"]) for item in inventory if item["name"] == name), None)
            if actual is None or file_identity(requested, project) != file_identity(actual, project):
                failures.append("Requested local path differs from consumer lock: " + name)
        elif lock["dependencies"].get(name, {}).get("version") != version:
            failures.append("Requested registry version differs from consumer lock: " + name)
    local = {item["name"]: {"root": item["root"], "source": lock["dependencies"][item["name"]]["source"]} for item in inventory
             if lock["dependencies"][item["name"]].get("source") in ("local", "local-tarball")}
    if local and not args.allow_local_packages:
        failures.append("Local RiseOn packages require --allow-local-packages")
    if not existing and set(local) != set(archives):
        failures.append("Fresh consumer local packages differ from declared archives")
    registry_lock = {name: item for name, item in lock["dependencies"].items() if name not in local or not args.allow_local_packages}
    try:
        matched = registry_bytes(project, registry_lock, output)
        matched.update(archive_bytes(project, lock["dependencies"], inventory, archives))
    except ValueError as error:
        matched = {}
        failures.append(str(error))
    result = dict(ok=compiled and not failures and not warnings, profile=args.profile, freshProject=not existing, registryOnly=not local, localPackages=local, unity=config.UNITY_VERSION,
                  harnessWarnings=warnings,
                  unityExitCode=status, compilerDiagnostics=details, assetImportErrors=failures, assets=loaded,
                  packages=matched, logSha256=hashlib.sha256(log.read_bytes()).hexdigest())
    _write(output / "consumer.json", result)
    print(json.dumps(result, ensure_ascii=True, indent=2))
    return 0 if result["ok"] else 7


def check(args):
    args._added_harness = []
    try:
        return _check(args)
    finally:
        for harness in args._added_harness:
            harness.unlink(missing_ok=True)
            Path(str(harness) + ".meta").unlink(missing_ok=True)


def add_commands(commands):
    parser = commands.add_parser("consumer-check", help="Required clean registry consumer import/compile release gate")
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--existing-project", action="store_true", help="Inspect an existing disposable integration project; not the fresh release gate")
    parser.add_argument("--allow-local-packages", action="store_true", help="Allow file: .tgz in fresh consumers; local directories require --existing-project")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--profile", choices=["odin", "no-odin"], required=True)
    parser.add_argument("--odin-source", type=Path)
    parser.add_argument("--unity", type=Path, required=True)
    parser.add_argument("--timeout", type=int, default=900)
    parser.set_defaults(func=check)
