"""Create isolated Unity projects from explicit sources; run only owned processes."""
import json
import os
import re
import shutil
import sys
from pathlib import Path

from . import asset_import, compiler_log, config, package_inventory, semver
from .file_identity import file_identity
from .git_process import run_git
from .unity_process import run_unity as launch_unity, run_batch as launch_batch, search_startup
from .validate import read_directory, read_worktree

UNITY_VERSION = config.UNITY_VERSION
HARNESS = Path(__file__).resolve().parents[2] / "sandbox/Editor/RiseOnPackChecks.cs"


def run_unity(unity, arguments, log, timeout, **options):
    if timeout <= 0:
        raise ValueError("Timeout must be positive")
    if "-riseonBatchPlan" in arguments:
        options["resolve_packages"] = False
    status = launch_unity(unity, ["-batchmode", "-nographics", *arguments], log, timeout, **options)
    if status == 124:
        raise ValueError(f"Unity timed out after {timeout}s; log: {log}")
    return status


def batched_gate(unity, project, steps, log, timeout, *, expected_test_packages=None, **options):
    """Execute import/compile/test/probe steps in one owned Editor session."""
    if not isinstance(steps, list) or not steps:
        raise ValueError("Batched gate steps must be a non-empty list")
    return launch_batch(unity, project, steps, log, timeout,
                        expected_test_packages=expected_test_packages, **options)


def _write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes((json.dumps(value, ensure_ascii=True, indent=2) + "\n").encode())


def _require_version(project):
    version_file = project / "ProjectSettings/ProjectVersion.txt"
    text = version_file.read_text(encoding="utf-8-sig") if version_file.is_file() else ""
    versions = re.findall(r"(?m)^m_EditorVersion: (\S+)\r?$", text)
    if versions != [UNITY_VERSION]:
        raise ValueError(f"Sandbox requires Unity {UNITY_VERSION}")


def prepare_batch(unity, project, log, timeout, *, launcher=None):
    """Resolve a cold dependency graph before calculating the immutable DLL profile.

    The resolver parks user Assets; it does not import or compile the pack.
    Warm projects already have the graph needed for a single batched session.
    """
    settings = project / "UserSettings/Search.settings"
    settings.parent.mkdir(parents=True, exist_ok=True)
    search_startup(settings, disable=True)
    try:
        list(package_inventory.resolved_roots(project, package_inventory.builtin_packages(unity)))
    except (ValueError, KeyError, OSError):
        invoke = launcher or run_unity
        package_inventory.resolve(project, log, lambda arguments, path:
            invoke(unity, arguments, path, timeout, **({} if launcher else {"updater_profile": False})))


TEST_FIXTURES = "Tests/Fixtures~/"


def create(args):
    output = args.output.resolve()
    unity = args.unity.resolve()
    if output.exists():
        raise ValueError("Output must be a new directory")
    if not unity.is_file():
        raise ValueError("Unity executable does not exist")
    if args.profile == "odin" and not args.odin_source:
        raise ValueError("Odin profile requires --odin-source with a licensed Sirenix folder")
    dependencies = {}
    for item in args.dependency or []:
        name, separator, version = item.partition("=")
        if not separator or not re.fullmatch(r"[a-z0-9][a-z0-9._-]*", name):
            raise ValueError("--dependency must be package-id=exact-version")
        semver.parse(version)
        dependencies[name] = version
    sources = list(args.source or [])
    if args.local_root:
        if not args.recipe:
            raise ValueError("--local-root requires --recipe with explicit package mappings")
        recipe = config.json_object(args.recipe.read_bytes())
        if recipe.get("schemaVersion") != 1 or recipe.get("unity") != UNITY_VERSION:
            raise ValueError(f"Recipe requires Unity {UNITY_VERSION}")
        entries = recipe.get("packages")
        if not isinstance(entries, list) or any(not isinstance(x, dict) or not isinstance(x.get("source"), str) for x in entries):
            raise ValueError("Recipe packages must be objects with string source paths")
        for item in entries:
            sources.append(args.local_root / item["source"])
    if not sources:
        raise ValueError("Provide --source paths or explicit --recipe/--local-root mappings")
    packages = []
    names = set()
    for source in sources:
        source = Path(source).resolve()
        if file_identity(output, output).is_relative_to(file_identity(source, output)):
            raise ValueError("Sandbox must be outside every source package")
        repo = run_git("rev-parse", "--show-toplevel", root=source, capture_output=True, timeout=30)
        if repo.returncode == 0 and file_identity(output, output).is_relative_to(file_identity(os.fsdecode(repo.stdout).strip(), source)):
            raise ValueError("Sandbox must be outside the source Git repository")
        snapshot = read_worktree(source)
        if "package.json" not in snapshot:
            raise ValueError(f"Source is not a package: {source}")
        manifest = config.json_object(snapshot["package.json"])
        name = manifest.get("name", "")
        if not isinstance(name, str) or not re.fullmatch(r"[a-z0-9][a-z0-9._-]*", name) or name in names:
            raise ValueError("Invalid or duplicate local package name")
        names.add(name)
        packages.append((source, name, snapshot, manifest))
    odin = None
    if args.odin_source:
        if args.profile != "odin":
            raise ValueError("no-odin profile cannot install Odin")
        odin_source = args.odin_source.resolve()
        if file_identity(output, output).is_relative_to(file_identity(odin_source, output)):
            raise ValueError("Sandbox must be outside licensed Odin source")
        odin = read_directory(odin_source)
        if not any(p.endswith("Sirenix.OdinInspector.Attributes.dll") for p in odin) or not any(p.endswith("Sirenix.OdinInspector.Editor.dll") for p in odin):
            raise ValueError("Licensed Odin source is incomplete (Attributes/Editor DLL required)")
    # All validation precedes creation; partial project remains available on Unity failure.
    output.mkdir(parents=True)
    status = run_unity(unity, ["-createProject", str(output), "-quit"], output / "create.log", args.timeout)
    if status:
        print(json.dumps({"ok": False, "exitCode": 7, "stage": "create", "unityExitCode": status, "log": str(output / "create.log")}))
        return 7
    _require_version(output)
    manifest_path = output / "Packages/manifest.json"
    manifest = config.json_object(manifest_path.read_bytes())
    deps = manifest.setdefault("dependencies", {})
    # RiseOn Requirements intentionally reject an import before Odin defines
    # exist. Registry minima need the same bootstrap ordering as local packs.
    deps.update({name: version for name, version in dependencies.items() if not name.startswith("com.riseon.")})
    local_dependencies = {}
    for source, name, snapshot, pack_manifest in packages:
        dest = output / "LocalPackages" / name
        for rel, data in snapshot.items():
            if any(part.startswith(".") for part in Path(rel).parts) or rel.startswith("tools/"):
                continue
            path = dest / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        local_dependencies[name] = "file:../LocalPackages/" + name
    manifest["scopedRegistries"] = [
        {"name": "RiseOn", "url": "https://upm.riseongamestudio.com", "scopes": ["com.riseon", "com.google.firebase", "appsflyer-unity-plugin", "com.apple.unityplugin"]},
        {"name": "OpenUPM", "url": "https://package.openupm.com", "scopes": ["com.adjust", "com.google", "com.cysharp", "com.annulusgames"]},
        {"name": "AppLovin MAX", "url": "https://unity.packages.applovin.com", "scopes": ["com.applovin"]},
    ]
    _write(manifest_path, manifest)
    editor = output / "Assets/Editor"
    editor.mkdir(parents=True, exist_ok=True)
    (editor / HARNESS.name).write_bytes(HARNESS.read_bytes())
    if odin:
        for rel, data in odin.items():
            dest = output / "Assets/Plugins/Sirenix" / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
    if odin:
        bootstrap_log = output / "odin-setup.log"
        status = run_unity(unity, ["-projectPath", str(output), "-executeMethod", "RiseOn.Sandbox.RiseOnPackChecks.InstallOdinDefines"], bootstrap_log, args.timeout)
        if status:
            print(json.dumps({"ok": False, "exitCode": 7, "stage": "odin-setup", "unityExitCode": status, "log": str(bootstrap_log)}))
            return 7
    deps.update(dependencies)
    deps.update(local_dependencies)
    if args.profile == "odin":
        # Unity skips folders whose name ends with "~". A pack keeps the test
        # types that must live under Assets there, so its tests need the copy.
        for _, name, snapshot, _ in packages:
            for rel, data in snapshot.items():
                if rel.startswith(TEST_FIXTURES):
                    dest = output / "Assets/TestFixtures" / name / rel[len(TEST_FIXTURES):]
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(data)
        deps.setdefault("com.unity.test-framework", config.UNITY_BUILTIN_PACKAGES["com.unity.test-framework"]["version"])
        manifest["testables"] = sorted(set(manifest.get("testables", [])) | set(local_dependencies))
    _write(manifest_path, manifest)
    _write(output / "riseon-sandbox.json", {"schemaVersion": 1, "unity": str(unity), "unityVersion": UNITY_VERSION,
        "profile": args.profile, "packages": [{"name": name, "source": str(source)} for source, name, _, _ in packages]})
    print(json.dumps({"ok": True, "project": str(output), "profile": args.profile, "next": "sandbox check"}))
    return 0


def resolved_inventory(project, state):
    """Read the actual lock/cache, including transitive registry packages."""
    project = Path(project).resolve()
    lock = config.json_object((project / "Packages/packages-lock.json").read_bytes()).get("dependencies")
    if not isinstance(lock, dict):
        raise ValueError("Resolved dependency lock must contain an object")
    packages = state.get("packages")
    if not isinstance(packages, list) or not packages or any(not isinstance(x, dict) or not isinstance(x.get("name"), str) for x in packages):
        raise ValueError("Sandbox packages must contain package names")
    if any(x["name"] not in lock for x in packages):
        raise ValueError("Local package is absent from Unity's resolved lock")
    inventory = []
    for name, item in lock.items():
        if not name.startswith("com.riseon."):
            continue
        if not isinstance(item, dict) or not isinstance(item.get("version"), str):
            raise ValueError("Invalid resolved RiseOn package entry")
        version = item["version"]
        if item.get("source") == "local" and version.startswith("file:"):
            roots = [(project / "Packages" / version[5:]).resolve()]
        elif item.get("source") in ("registry", "local-tarball"):
            roots = list((project / "Library/PackageCache").glob(name + "@*"))
        else:
            raise ValueError(f"Unsupported resolved RiseOn package source: {name}")
        matches = []
        for root in roots:
            manifest_path = root / "package.json"
            if manifest_path.is_file():
                manifest = config.json_object(manifest_path.read_bytes())
                if manifest.get("name") == name and (item.get("source") in ("local", "local-tarball") or manifest.get("version") == version):
                    matches.append(root)
        if len(matches) != 1:
            raise ValueError(f"Expected one resolved package directory: {name}@{version}")
        root = matches[0]
        if not isinstance(item.get("dependencies", {}), dict):
            raise ValueError(f"Invalid resolved dependency map: {name}")
        for dep in item.get("dependencies", {}):
            if dep.startswith("com.riseon.") and dep not in lock:
                raise ValueError(f"Unresolved RiseOn dependency: {dep}")
        assemblies = []
        test_assemblies = []
        requirements = []
        for path in sorted(root.rglob("*.asmdef")):
            if any(x.startswith((".", "~")) or x.endswith("~") for x in path.relative_to(root).parts):
                continue
            asm = config.json_object(path.read_bytes())
            assembly = asm.get("name")
            if not isinstance(assembly, str) or not assembly.startswith("RiseOn."):
                raise ValueError(f"Invalid RiseOn assembly name: {path}")
            for key in ("includePlatforms", "excludePlatforms", "defineConstraints"):
                if not isinstance(asm.get(key, []), list) or any(not isinstance(x, str) for x in asm.get(key, [])):
                    raise ValueError(f"Invalid {key}: {path}")
            relative_parts = {part.casefold() for part in path.relative_to(root).parts}
            is_test_assembly = built_only_for_tests(asm) or "tests" in relative_parts
            if assembly.endswith(".Requirements"):
                namespace = assembly.removesuffix(".Requirements")
                source = path.parent / "OdinInspector.cs"
                code = source.read_text(encoding="utf-8-sig")
                if not re.search(r"(?m)^#error " + re.escape(namespace) + r" needs Odin Inspector", code):
                    raise ValueError(f"Invalid resolved Requirements source: {source}")
                source_key, project_key = file_identity(source, project), file_identity(project, project)
                aliases = [source.resolve().as_posix(), "Packages/" + name + "/" + source.relative_to(root).as_posix(),
                           source_key.relative_to(project_key).as_posix() if source_key.is_relative_to(project_key)
                           else source.resolve().as_posix()]
                requirements.append({"namespace": namespace, "paths": aliases})
            else:
                assemblies.append(asm)
                if is_test_assembly:
                    test_assemblies.append(assembly)
        if not requirements or not assemblies:
            raise ValueError(f"Missing resolved Requirements or pack assemblies: {name}")
        inventory.append({"name": name, "root": str(root), "requirements": requirements,
                          "assemblies": assemblies,
                          "testAssemblies": sorted(set(test_assemblies))})
    return inventory


def test_packages(inventory, names):
    """Describe assembly ownership; Unity alone decides which contain tests."""
    return [{"name": package["name"], "assemblies": package["testAssemblies"],
             "candidateAssemblies": sorted(asm["name"] for asm in package["assemblies"])}
            for package in inventory if package["name"] in names]


def built_only_for_tests(asm):
    # Unity builds these only for packages in the project's testables.
    return ("TestAssemblies" in asm.get("optionalUnityReferences", []) or
            "UNITY_INCLUDE_TESTS" in asm.get("defineConstraints", []))


def editor_target():
    return {"win32": "win64", "darwin": "osxuniversal", "linux": "linux64"}[sys.platform]


def required_assemblies(inventory, target):
    # Editor checks explicitly select the host Standalone target, independent of prior runs.
    host = {"win32": "WIN", "darwin": "OSX", "linux": "LINUX"}[sys.platform]
    platform_symbols = {"UNITY_EDITOR", "UNITY_EDITOR_WIN", "UNITY_EDITOR_OSX", "UNITY_EDITOR_LINUX",
                        "UNITY_ANDROID", "UNITY_IOS", "UNITY_IPHONE", "UNITY_STANDALONE",
                        "UNITY_STANDALONE_WIN", "UNITY_STANDALONE_OSX", "UNITY_STANDALONE_LINUX",
                        "UNITY_WEBGL", "UNITY_WSA", "UNITY_TVOS", "UNITY_VISIONOS"}
    enabled = {"UNITY_EDITOR", "UNITY_EDITOR_" + host, "UNITY_STANDALONE", "UNITY_STANDALONE_" + host} if target == "Editor" else (
        {"UNITY_ANDROID"} if target == "Android" else {"UNITY_IOS", "UNITY_IPHONE"})

    def possible(clause):
        terms = clause.split("||")
        if any(not re.fullmatch(r"!?[A-Za-z_][A-Za-z0-9_]*", term.strip()) for term in terms):
            raise ValueError("Invalid resolved defineConstraints expression")
        for term in terms:
            term = term.strip()
            symbol = term.removeprefix("!")
            # Unknown feature symbols must be supplied by the profile, never silently skipped.
            if symbol not in platform_symbols or ((symbol in enabled) != term.startswith("!")):
                return True
        return False

    return sorted({asm["name"] for package in inventory for asm in package["assemblies"]
                   if not built_only_for_tests(asm)
                   and (not asm.get("includePlatforms") or target in asm["includePlatforms"])
                   and target not in asm.get("excludePlatforms", [])
                   and all(possible(clause) for clause in asm.get("defineConstraints", []))})


def no_odin_errors(text, expected, project):
    errors, found = compiler_log.errors(text), set()
    # C# driver failures have no source location and cannot be Odin requirements.
    errors += [line for line in compiler_log.diagnostic_lines(text)
               if re.match(r"^(?:(?i:csc(?:\.exe)?)[ \t]*:[ \t]*)?error CS\d{4}:", line)]
    if not errors:
        return False, errors
    identities = {(x["namespace"], file_identity(path, project)) for x in expected for path in x["paths"]}
    for line in errors:
        match = compiler_log.ERROR.fullmatch(line)
        if not match or "\x00" in match["path"] or re.search(r"\berror CS\d{4}:", match["message"]):
            return False, errors
        requirement = re.search(r"\b(RiseOn\.[A-Za-z0-9_.]+) needs Odin Inspector\b", match["message"])
        if match["code"] != "CS1029" or not requirement:
            return False, errors
        path, namespace = file_identity(match["path"], project), requirement[1]
        if (namespace, path) not in identities:
            return False, errors
        found.add(namespace)
    return bool(errors) and found == {x["namespace"] for x in expected}, errors


def check(args):
    project = args.project.resolve()
    state = config.json_object((project / "riseon-sandbox.json").read_bytes())
    if state.get("schemaVersion") != 1 or state.get("profile") not in ("odin", "no-odin") or not isinstance(state.get("unity"), str):
        raise ValueError("Invalid sandbox state")
    if state.get("unityVersion") != UNITY_VERSION:
        raise ValueError(f"Sandbox requires Unity {UNITY_VERSION}; create a new sandbox")
    _require_version(project)
    unity = Path(state["unity"])
    (project / "Assets/Editor" / HARNESS.name).write_bytes(HARNESS.read_bytes())
    targets = args.targets.split(",")
    if any(t not in ("Android", "iOS", "Editor") for t in targets):
        raise ValueError("Supported targets: Editor,Android,iOS")
    results = []
    if state["profile"] == "no-odin":
        log = project / "no-odin.log"
        status = run_unity(unity, ["-projectPath", str(project), "-quit"], log, args.timeout)
        inventory = resolved_inventory(project, state)
        expected = [r for package in inventory for r in package["requirements"]]
        text = log.read_bytes().decode("utf-8", errors="strict")
        ok, errors = no_odin_errors(text, expected, project)
        failures = asset_import.errors(text)
        # Unity 6000.7 says "exit"; earlier Editors say "terminate". Keep
        # this an exact terminal diagnostic, independent of the owned process status.
        termination = re.search(
            r"^(?:\[ExitDontLaunchBugReporter\] )?Exiting without the bug reporter\. "
            r"Application will (?:terminate|exit) with return code 1\r?$", text, re.MULTILINE)
        ok = ok and status == 1 and bool(termination) and bool(expected) and not failures
        results.append({"target": "no-odin", "ok": ok, "unityExitCode": status, "compilerErrors": errors,
                        "assetImportErrors": failures, "inventory": inventory, "log": str(log)})
    else:
        # Test assemblies are package assets, not harness fixtures.  Unity only
        # imports them when the package is listed in the project's testables;
        # establish that package contract before the cold resolver runs.
        manifest_path = project / "Packages/manifest.json"
        if manifest_path.is_file():
            manifest = config.json_object(manifest_path.read_bytes())
            testables = manifest.get("testables", [])
            if not isinstance(testables, list) or any(not isinstance(name, str) for name in testables):
                raise ValueError("Project testables must be a string array")
            local_names = [item.get("name") for item in state.get("packages", [])
                           if isinstance(item, dict) and isinstance(item.get("name"), str)]
            missing_testables = sorted(set(local_names) - set(testables))
            if missing_testables:
                manifest["testables"] = sorted(set(testables) | set(missing_testables))
                _write(manifest_path, manifest)
        prepare_batch(unity, project, project / "packages.log", args.timeout)
        test_modes = [mode for mode in getattr(args, "tests", "EditMode,PlayMode").split(",") if mode]
        if any(mode not in ("EditMode", "PlayMode") for mode in test_modes):
            raise ValueError("Supported tests: EditMode,PlayMode")
        harnesses = ["RiseOnAssetChecks.cs"] + (["RiseOnBatchTests.cs"] if test_modes else [])
        for name in harnesses:
            (project / "Assets/Editor" / name).write_bytes(HARNESS.with_name(name).read_bytes())
        inventory = resolved_inventory(project, state)
        local_names = {item.get("name") for item in state.get("packages", []) if isinstance(item, dict)}
        package_tests = test_packages(inventory, local_names)
        # Paths can declare a minimum test expectation, but cannot determine
        # where NUnit tests live. Let Unity discover tests in every owned assembly.
        expected_tests = sorted({name for package in package_tests for name in package["candidateAssemblies"]})
        expected_by_target = {}
        for target in targets:
            for package in inventory:
                if package["name"] in {x["name"] for x in state["packages"]} and not required_assemblies([package], target):
                    raise ValueError(f"Local pack has no required assemblies for {target}: {package['name']}")
            expected = required_assemblies(inventory, target)
            if not expected:
                raise ValueError(f"No required pack assemblies for target {target}")
            expected_by_target[target] = expected
        _write(project / "required-assemblies.json", {"byTarget": expected_by_target})
        operations = [{"name": "import", "kind": "import"}]
        operations += [{"name": "compile-" + target, "kind": "compile", "target": target,
                        "expectedAssemblies": expected_by_target[target]} for target in targets]
        # Do not select tests by path or assembly naming convention.  The Unity
        # adapter asks TestRunnerApi for the semantic tree for each mode and
        # runs every package test assembly it discovers.
        operations += [{"name": mode, "kind": mode.lower(),
                        "packageTestAssemblies": expected_tests} for mode in test_modes if expected_tests]
        operations += [{"name": "pack-probe", "kind": "pack-probe"}]
        log = project / "batched-gate.log"
        status = batched_gate(unity, project, operations, log, args.timeout,
                              expected_test_packages=package_tests if test_modes else [])
        batch_path = project / "batch-result.json"
        if not batch_path.exists():
            raise ValueError("Batched Unity gate did not write batch-result.json")
        batch = config.json_object(batch_path.read_bytes())
        details = {row.get("target"): row for row in batch.get("targets", []) if isinstance(row, dict)}
        if not log.exists():
            raise ValueError("Batched Unity gate did not write its session log")
        asset_import.require_clean(log.read_text(encoding="utf-8", errors="strict"))
        for target in targets:
            detail = details.get(target, {})
            actual = detail.get("assemblies")
            expected = expected_by_target[target]
            complete = isinstance(actual, list) and all(isinstance(x, str) for x in actual) and set(expected).issubset({Path(x).name.removesuffix(".dll") for x in actual})
            results.append({"target": target, "ok": status == 0 and detail.get("ok") is True and complete,
                            "requiredAssemblies": expected, "unityExitCode": status,
                            "detail": detail, "log": str(log)})
    payload = {"ok": all(x["ok"] for x in results), "profile": state["profile"], "results": results}
    _write(project / "checks.json", payload)
    print(json.dumps(payload, ensure_ascii=True, indent=2))
    return 0 if payload["ok"] else 7


def add_commands(commands):
    parser = commands.add_parser("sandbox", help="Create/check a fresh Unity sandbox")
    commands = parser.add_subparsers(dest="sandbox_command", required=True)
    make = commands.add_parser("create")
    make.add_argument("--output", type=Path, required=True)
    make.add_argument("--source", type=Path, action="append")
    make.add_argument("--dependency", action="append", help="Explicit extra UPM dependency: package-id=exact-version")
    make.add_argument("--local-root", type=Path)
    make.add_argument("--recipe", type=Path)
    make.add_argument("--profile", choices=["no-odin", "odin"], required=True)
    make.add_argument("--odin-source", type=Path)
    make.add_argument("--unity", type=Path, required=True)
    make.add_argument("--timeout", type=int, default=900)
    make.set_defaults(func=create)
    verify = commands.add_parser("check")
    verify.add_argument("--project", type=Path, required=True)
    verify.add_argument("--targets", default="Editor,Android,iOS")
    verify.add_argument("--tests", default="EditMode,PlayMode", help="Requested test modes; an empty value selects compile/probes only for an untouched test path")
    verify.add_argument("--timeout", type=int, default=900)
    verify.set_defaults(func=check)
