"""Import and compile exact registry packages in a newly created Unity consumer."""
import base64
import hashlib
import json
from pathlib import Path
import re
import shutil
import sys
import urllib.request

from . import asset_import, config, semver
from .sandbox import HARNESS, no_odin_errors, required_assemblies, resolved_inventory, run_unity, _write
from .validate import Registry, read_archive

ASSET_HARNESS = HARNESS.with_name("RiseOnAssetChecks.cs")


def primary_assemblies(inventory):
    namespaces = {r["namespace"] for package in inventory for r in package["requirements"]}
    editor = [{"assemblies": [a for a in package["assemblies"] if a["name"] in {n + ".Editor" for n in namespaces}]}
              for package in inventory]
    # Optional integrations follow Unity's versionDefines; primary assemblies must always exist with Odin.
    return sorted(namespaces | set(required_assemblies(editor, "Editor")))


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
                value = json.loads(actual)
                if value.pop("_fingerprint", None) != dist["shasum"] or value != json.loads(expected):
                    raise ValueError("Cached manifest mismatch: " + name)
            elif actual != expected:
                raise ValueError("Cached asset bytes mismatch: " + name + "/" + relative)
            if asset_import.inspect(expected):
                raise ValueError("Invalid served YAML EOF: " + name + "/" + relative)
        matched[name] = dict(version=item["version"], files=len(files), sha256=hashlib.sha256(data).hexdigest())
    return matched


def check(args):
    project, output = args.project.resolve(), args.output.resolve()
    if project.exists() or output == project or output.is_relative_to(project):
        raise ValueError("Consumer project must be new; evidence output must be outside it")
    manifest = config.json_object(args.manifest.read_bytes())
    dependencies = manifest.get("dependencies", {})
    if not dependencies or manifest.get("testables"):
        raise ValueError("Consumer requires dependencies and no testables")
    for name, version in dependencies.items():
        semver.parse(version)
    if not any(name.startswith("com.riseon.") for name in dependencies):
        raise ValueError("Consumer requires a RiseOn package")
    if args.profile == "odin" and not args.odin_source:
        raise ValueError("Odin consumer requires a licensed --odin-source")
    if args.profile == "no-odin" and args.odin_source:
        raise ValueError("no-odin consumer cannot install Odin")
    output.mkdir(parents=True, exist_ok=True)
    if (output / "consumer.json").exists():
        raise ValueError("Evidence output already contains a consumer report")
    project.parent.mkdir(parents=True, exist_ok=True)
    unity = args.unity.resolve()
    status = run_unity(unity, ["-createProject", str(project), "-quit"], output / "create.log", args.timeout)
    if status:
        raise ValueError("Consumer creation failed")
    version = (project / "ProjectSettings/ProjectVersion.txt").read_text(encoding="utf-8")
    if "m_EditorVersion: " + config.UNITY_VERSION + "\n" not in version:
        raise ValueError("Consumer Unity version differs from the pinned version")
    (project / "Packages/manifest.json").write_bytes(args.manifest.read_bytes())
    (project / "Packages/packages-lock.json").unlink(missing_ok=True)
    if args.profile == "odin":
        if not list(args.odin_source.rglob("Sirenix.OdinInspector.Attributes.dll")):
            raise ValueError("Licensed Odin source is incomplete")
        shutil.copytree(args.odin_source, project / "Assets/Plugins/Sirenix")
        settings = project / "ProjectSettings/ProjectSettings.asset"
        data, count = re.subn(rb"  scriptingDefineSymbols:(?: \{\})?\r?\n(?:    [^\r\n]*\r?\n)*",
                             b"  scriptingDefineSymbols:\n    Standalone: ODIN_INSPECTOR;ODIN_INSPECTOR_3\n", settings.read_bytes())
        if count != 1:
            raise ValueError("Expected one scriptingDefineSymbols block")
        settings.write_bytes(data)
        editor = project / "Assets/Editor"
        editor.mkdir(parents=True, exist_ok=True)
        (editor / ASSET_HARNESS.name).write_bytes(ASSET_HARNESS.read_bytes())
    log = output / "import.log"
    status = run_unity(unity, ["-projectPath", str(project), "-buildTarget", "win64" if sys.platform == "win32" else "osxuniversal" if sys.platform == "darwin" else "linux64", "-job-worker-count", "2", "-quit"], log, args.timeout)
    text = log.read_text(encoding="utf-8", errors="strict")
    failures = asset_import.errors(text)
    state = {"packages": [{"name": name} for name in dependencies if name.startswith("com.riseon.")]}
    inventory = resolved_inventory(project, state)
    expected = [r for package in inventory for r in package["requirements"]]
    compiler = re.findall(r"^.*error CS\d+:.*$", text, re.M)
    if args.profile == "no-odin":
        compiled, details = no_odin_errors(text, expected)
        compiled = compiled and status == 1 and not list((project / "Assets").rglob("*Sirenix*.dll"))
        compiled = compiled and "ODIN_INSPECTOR" not in (project / "ProjectSettings/ProjectSettings.asset").read_text(encoding="utf-8-sig")
    else:
        required = primary_assemblies(inventory)
        missing = [name for name in required if not (project / "Library/ScriptAssemblies" / (name + ".dll")).is_file()]
        compiled, details = status == 0 and not compiler and not missing, {"compiler": compiler, "missingAssemblies": missing, "requiredAssemblies": required}
    loaded = {}
    if compiled and not failures and args.profile == "odin":
        asset_result = output / "assets.json"
        force_log = output / "force-import.log"
        force_status = run_unity(unity, ["-projectPath", str(project), "-executeMethod", "RiseOn.Sandbox.RiseOnAssetChecks.Run",
                                 "-riseonAssetResult", str(asset_result), "-job-worker-count", "2"], force_log, args.timeout)
        failures += asset_import.errors(force_log.read_text(encoding="utf-8", errors="strict"))
        loaded = json.loads(asset_result.read_bytes()) if asset_result.exists() else {}
        compiled = force_status == 0 and loaded.get("ok") is True
    lock = config.json_object((project / "Packages/packages-lock.json").read_bytes())
    _write(output / "lock.json", lock)
    for name, version in dependencies.items():
        if name.startswith("com.riseon.") and lock["dependencies"].get(name, {}).get("version") != version:
            failures.append("Requested registry version differs from consumer lock: " + name)
    try:
        matched = registry_bytes(project, lock["dependencies"], output)
    except ValueError as error:
        matched = {}
        failures.append(str(error))
    result = dict(ok=compiled and not failures, profile=args.profile, freshProject=True, unity=config.UNITY_VERSION,
                  unityExitCode=status, compilerDiagnostics=details, assetImportErrors=failures, assets=loaded,
                  packages=matched, logSha256=hashlib.sha256(log.read_bytes()).hexdigest())
    _write(output / "consumer.json", result)
    print(json.dumps(result, ensure_ascii=True, indent=2))
    return 0 if result["ok"] else 7


def add_commands(commands):
    parser = commands.add_parser("consumer-check", help="Required clean registry consumer import/compile release gate")
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--profile", choices=["odin", "no-odin"], required=True)
    parser.add_argument("--odin-source", type=Path)
    parser.add_argument("--unity", type=Path, required=True)
    parser.add_argument("--timeout", type=int, default=900)
    parser.set_defaults(func=check)
