"""Pinned analyzer scaffolding, byte-only validation and isolated binary parity."""
import argparse
import hashlib
import json
import os
import posixpath
from pathlib import Path, PurePosixPath
import re
import subprocess
import tempfile
import uuid
import xml.etree.ElementTree as ET


from . import bytes_format, config
from .dotnet_process import dotnet_env
from .file_identity import file_identity

ASSETS = Path(__file__).resolve().parents[1] / "analyzers"
SDK = "8.0.408"
ROSLYN = "4.3.0"
SDK_PIN = {"sdk": {"version": SDK, "rollForward": "disable", "allowPrerelease": False}}
ENTRY_KEYS = {"project", "testProject", "output", "scope", "inputs", "sourceSha256",
              "helperSha256", "inventory", "diagnostics"}
RULE_KEYS = {"id", "message", "exemptAssemblies", "severity", "enabledByDefault"}


def digest(files):
    result = hashlib.sha256()
    for path, data in sorted(files.items()):
        result.update(path.encode() + b"\0" + data + b"\0")
    return result.hexdigest()


def helper_files():
    return {p.relative_to(ASSETS).as_posix(): p.read_bytes() for p in sorted(ASSETS.rglob("*"))
            if p.is_file() and (p.suffix == ".props" or p.name == "AssemblyInfo.cs" or p.parts[-2] in ("Shared", "Harness"))}


def registry():
    return config.json_object((ASSETS / "diagnostic-ids.json").read_bytes())


def relative(value):
    return (isinstance(value, str) and bool(value) and "\\" not in value and ":" not in value
            and not value.startswith("/") and all(p not in ("", ".", "..") for p in value.split("/"))
            and not re.search(r"[<>|?*\x00-\x1f]", value)
            and all(not p.endswith((" ", ".")) and not re.fullmatch(r"(?i)(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?", p)
                    for p in value.split("/")))


def assembly(value):
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.-]*", value) is not None


def declarations(pack):
    entries = pack.get("analyzers", [])
    if not isinstance(entries, list):
        raise ValueError("analyzers must be an array")
    ids, outputs = set(), set()
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) != ENTRY_KEYS:
            raise ValueError("Analyzer entry requires exactly: " + ", ".join(sorted(ENTRY_KEYS)))
        for key in ("project", "testProject", "output", "scope", "inventory"):
            if not relative(entry[key]):
                raise ValueError("Analyzer paths must be literal package-relative paths: " + key)
        if (not entry["project"].endswith(".csproj") or not entry["testProject"].endswith(".csproj")
                or not entry["output"].endswith(".dll") or not entry["scope"].endswith(".asmdef")):
            raise ValueError("Analyzer project/output/scope extensions differ")
        if entry["project"].split("/")[0] not in ("Generator~", "Generators~"):
            raise ValueError("Analyzer sources must live in Generator~ (or Generators~)")
        if PurePosixPath(entry["testProject"]).parent != PurePosixPath(entry["project"]).parent / "Tests":
            raise ValueError("Analyzer test project must be in the project's Tests/ folder")
        inputs = entry["inputs"]
        if (not isinstance(inputs, list) or not inputs or any(not relative(p) for p in inputs)
                or len(set(inputs)) != len(inputs) or entry["output"] in inputs
                or not {entry["project"], entry["testProject"], entry["inventory"]}.issubset(inputs)):
            raise ValueError("Analyzer inputs must uniquely list projects, locks, sources and inventory")
        for key in ("sourceSha256", "helperSha256"):
            if not isinstance(entry[key], str) or not re.fullmatch(r"[a-f0-9]{64}", entry[key]):
                raise ValueError("Analyzer fingerprints require lowercase SHA-256: " + key)
        if entry["output"] in outputs:
            raise ValueError("Duplicate analyzer output")
        outputs.add(entry["output"])
        rules = entry["diagnostics"]
        if not isinstance(rules, list):
            raise ValueError("Analyzer diagnostics must be an array")
        allocation = registry()["packs"].get(pack["name"])
        for rule in rules:
            if not isinstance(rule, dict) or set(rule) != RULE_KEYS:
                raise ValueError("Invalid analyzer diagnostic declaration")
            code = rule["id"]
            match = re.fullmatch(r"([A-Z]+)([0-9]{4})", code) if isinstance(code, str) else None
            if (not allocation or not match or match[1] != allocation["prefix"]
                    or not allocation["first"] <= int(match[2]) <= allocation["last"] or code in ids):
                raise ValueError("Diagnostic ID is duplicate or outside the pack allocation: " + str(code))
            ids.add(code)
            message = rule["message"]
            if (not isinstance(message, str) or not message.isascii() or "{0}" not in message
                    or "RiseOn." not in message or "#pragma warning disable " + code not in message):
                raise ValueError("Message must name the bypassed symbol ({0}), RiseOn API and local pragma")
            if rule["severity"] != "Warning" or rule["enabledByDefault"] is not True:
                raise ValueError("New diagnostics must be enabled Warning diagnostics")
            exemptions = rule["exemptAssemblies"]
            if (not isinstance(exemptions, list) or not exemptions or any(not assembly(x) for x in exemptions)
                    or len(set(exemptions)) != len(exemptions)):
                raise ValueError("Exemptions must be unique exact assembly names; no wildcards")
    return entries


def _project(files, path, entry, report, test=False):
    try:
        tree = ET.fromstring(files[path])
    except (KeyError, ET.ParseError):
        report.add("E_ANALYZER_PROJECT", path, "Missing or invalid project XML")
        return
    expected = "Harness.props" if test else "Analyzer.props"
    if [x.get("Project") for x in tree.iter("Import")] != ["$(RiseOnAnalyzerTooling)/" + expected]:
        report.add("E_ANALYZER_PROJECT", path, "Import the pinned " + expected + " exactly once")
    # The pinned props own compiler options and source lists. Reject local overrides.
    allowed = {"AssemblyName", "RootNamespace"}
    if any(x.tag not in allowed for group in tree.findall("PropertyGroup") for x in group):
        report.add("E_ANALYZER_PROJECT", path, "Compiler/restore/output options belong to pinned props")
    refs = list(tree.iter("ProjectReference"))
    if (not test and refs) or (test and (len(refs) != 1 or
            refs[0].get("Include") != "../" + PurePosixPath(entry["project"]).name)):
        report.add("E_ANALYZER_PROJECT", path, "Test project must reference only its analyzer project")
    if (tree.get("Sdk") != "Microsoft.NET.Sdk" or list(tree.iter("Target")) or
            list(tree.iter("PackageReference")) or list(tree.iter("Reference")) or
            list(tree.iter("Compile")) or list(tree.iter("UsingTask"))):
        report.add("E_ANALYZER_PROJECT", path, "Use the source-linked analyzer scaffold without custom build inputs")
    name = tree.findtext(".//AssemblyName", "")
    if not assembly(name) or (not test and name + ".dll" != PurePosixPath(entry["output"]).name):
        report.add("E_ANALYZER_PROJECT", path, "AssemblyName must match the declared DLL")
    lock = str(PurePosixPath(path).parent / "packages.lock.json")
    try:
        data = config.json_object(files[lock])
        target = "net8.0" if test else ".NETStandard,Version=v2.0"
        deps = data["dependencies"][target]
        if data["version"] != 1 or deps["Microsoft.CodeAnalysis.CSharp"]["resolved"] != ROSLYN:
            raise ValueError()
    except (KeyError, ValueError, TypeError, UnicodeError):
        report.add("E_ANALYZER_LOCK", lock, "Commit a NuGet lock for the target and Roslyn 4.3.0")


def _importer(data, path, report):
    import yaml
    try:
        meta = yaml.safe_load(data.decode("utf-8-sig"))
        plugin = meta["PluginImporter"]
        if (not re.fullmatch(r"[0-9a-f]{32}", str(meta["guid"])) or
                "RoslynAnalyzer" not in meta.get("labels", []) or plugin["isExplicitlyReferenced"] != 1):
            raise ValueError()
        platforms = plugin["platformData"]
        if (not isinstance(platforms, list) or not platforms or
                not any(p["first"] == {"Any": ""} for p in platforms) or
                not any(p["first"] == {"Editor": "Editor"} for p in platforms) or
                not any("Standalone" in p["first"] for p in platforms) or
                any(p["second"]["enabled"] != 0 for p in platforms)):
            raise ValueError()
    except (ValueError, UnicodeError, KeyError, TypeError, yaml.YAMLError):
        report.add("E_ANALYZER_META", path, "Require a GUID, RoslynAnalyzer label, explicit reference and every platform disabled")


def static_check(files, settings, report, selected=None, source_kind="worktree", require_output=True):
    packs = [p for p in settings["packages"] if not selected or p["name"] == selected]
    has_entries = any(p.get("analyzers") for p in packs)
    if not has_entries:
        return
    try:
        if config.json_object(files["global.json"]) != SDK_PIN:
            raise ValueError()
    except (KeyError, ValueError, UnicodeError):
        report.add("E_ANALYZER_SDK", "global.json", "Pin SDK 8.0.408 with rollForward=disable and allowPrerelease=false")
    for pack in packs:
        prefix = "" if pack["path"] == "." else pack["path"] + "/"
        for entry in declarations(pack):
            paths = {k: prefix + entry[k] for k in ("project", "testProject", "output", "scope", "inventory")}
            required = set(prefix + p for p in entry["inputs"]) | set(paths.values()) | {paths["output"] + ".meta"}
            if not require_output:
                required.discard(paths["output"])
            for path in sorted(required - files.keys()):
                report.add("E_ANALYZER_MISSING", path, "Declared analyzer file is missing")
            actual_inputs = {p: files[prefix + p] for p in entry["inputs"] if prefix + p in files}
            if digest(actual_inputs) != entry["sourceSha256"]:
                report.add("E_ANALYZER_FINGERPRINT", "riseon-pack.json", "Analyzer source/inventory fingerprint differs: " + pack["name"])
            if digest(helper_files()) != entry["helperSha256"]:
                report.add("E_ANALYZER_HELPER", "riseon-pack.json", "Analyzer helper differs from the pinned tooling")
            folders = {str(PurePosixPath(paths[k]).parent) for k in ("project", "testProject")}
            build_inputs = {p for p in files if any(p.startswith(f + "/") for f in folders)
                            and p.endswith((".cs", ".csproj", ".props", ".targets", ".json", ".resx"))}
            if build_inputs - {prefix + p for p in entry["inputs"]}:
                report.add("E_ANALYZER_INPUTS", paths["project"], "Unlisted build inputs: " + ", ".join(sorted(build_inputs - {prefix + p for p in entry["inputs"]})))
            for key in ("project", "testProject"):
                lock = str(PurePosixPath(entry[key]).parent / "packages.lock.json")
                if lock not in entry["inputs"]:
                    report.add("E_ANALYZER_INPUTS", paths[key], "List the project lock in inputs")
                _project(files, paths[key], entry, report, key == "testProject")
            dll = paths["output"]
            if dll in files and not files[dll].startswith(b"MZ"):
                report.add("E_ANALYZER_DLL", dll, "Expected a compiled managed DLL")
            if dll + ".meta" in files:
                _importer(files[dll + ".meta"], dll + ".meta", report)
            ancestors = PurePosixPath(dll).parents
            candidates = [p for p in files if p.endswith(".asmdef") and PurePosixPath(p).parent in ancestors]
            nearest = max(candidates, key=lambda p: len(PurePosixPath(p).parts), default=None)
            if nearest != paths["scope"]:
                report.add("E_ANALYZER_SCOPE", dll, "DLL must be under its declared nearest facade asmdef")
            try:
                scope_name = config.json_object(files[paths["scope"]])["name"]
                if any(scope_name not in r["exemptAssemblies"] for r in entry["diagnostics"]):
                    report.add("E_ANALYZER_EXEMPT", paths["scope"], "Each rule must exempt its owning facade assembly")
                inventory = config.json_object(files[paths["inventory"]])
                if (inventory.get("schemaVersion") != 1 or not isinstance(inventory.get("sdk"), list)
                        or inventory.get("diagnostics") != entry["diagnostics"]):
                    raise ValueError()
            except (KeyError, ValueError, UnicodeError):
                report.add("E_ANALYZER_INVENTORY", paths["inventory"], "Inventory requires schemaVersion 1, sdk array and matching diagnostic declarations")
            parent = str(PurePosixPath(dll).parent) + "/"
            for p in files:
                if p.startswith(parent) and p.endswith(".dll") and p != dll and re.search(r"(?:CodeAnalysis|UnityEngine|RiseOn\.Analyzer\.Shared|System\.Collections\.Immutable)", p):
                    report.add("E_ANALYZER_DEPENDENCY", p, "Do not ship compiler, Unity SDK or helper dependencies")


def run_checks(root, files, settings, *, dotnet="dotnet", selected=None, baseline=None, export_directory=None):
    from .validate import Report
    report = Report("analyzers")
    root_key = file_identity(Path(root).absolute(), root)
    export_key = file_identity(Path(export_directory).absolute(), root) if export_directory is not None else None
    if export_key is not None and export_key.is_relative_to(root_key):
        raise ValueError("Export analyzer artifacts outside checkout")
    static_check(files, settings, report, selected, require_output=export_directory is None)
    if report.exit_code:
        return report.to_dict()
    entries = [(p, a) for p in settings["packages"] if not selected or p["name"] == selected for a in declarations(p)]
    if selected and not any(p["name"] == selected for p in settings["packages"]):
        report.add("E_ANALYZER_CONFIG", "riseon-pack.json", "Selected package not found")
    results = []
    if file_identity(tempfile.gettempdir(), root).is_relative_to(root_key):
        raise ValueError("Analyzer temporary directory must be outside checkout (change TEMP/TMP)")
    with tempfile.TemporaryDirectory(prefix="riseon-analyzers-") as temporary:
        stage = Path(temporary).resolve()
        if file_identity(stage, root).is_relative_to(root_key):
            raise ValueError("Analyzer temporary directory must be outside checkout (change TEMP/TMP)")
        repo, helper = stage / "repo", stage / "tooling"
        repo.mkdir()
        (repo / "global.json").write_bytes(json.dumps(SDK_PIN).encode())
        env = dotnet_env(DOTNET_CLI_HOME=str(stage / "home"), DOTNET_SKIP_FIRST_TIME_EXPERIENCE="1",
                         NUGET_XMLDOC_MODE="skip")
        def run(args):
            return subprocess.run([str(dotnet), *args], cwd=repo, env=env, capture_output=True, timeout=300)
        if entries:
            version = run(["--version"])
            if version.returncode or version.stdout.decode().strip() != SDK:
                report.add("E_ANALYZER_SDK", "global.json", "Selected dotnet must resolve exactly SDK " + SDK)
                return report.to_dict()
        for path, data in helper_files().items():
            dest = helper / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
        # NuGet configuration is isolated from both the pack checkout and developer config.
        (repo / "NuGet.Config").write_bytes(b'<configuration><packageSources><clear/><add key="nuget.org" value="https://api.nuget.org/v3/index.json"/></packageSources></configuration>')
        for pack, entry in entries:
            prefix = "" if pack["path"] == "." else pack["path"] + "/"
            for path in entry["inputs"]:
                dest = repo / (prefix + path)
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(files[prefix + path])
            properties = ["-p:RiseOnAnalyzerTooling=" + helper.as_posix(),
                          "-p:RiseOnAnalyzerRepositoryRoot=" + repo.as_posix()]
            item = {"package": pack["name"], "output": prefix + entry["output"], "steps": []}
            results.append(item)
            failed = False
            for key in ("project", "testProject"):
                project = prefix + entry[key]
                for command in (["restore", project, "--locked-mode", *properties],
                                ["build", project, "-c", "Release", "--no-restore", "--nologo", *properties]):
                    result = run(command)
                    item["steps"].append({"command": command[:2], "exitCode": result.returncode,
                                          "log": (result.stdout + result.stderr).decode("utf-8", errors="replace")})
                    if result.returncode:
                        report.add("E_ANALYZER_BUILD", project, "Isolated locked restore/build failed; see steps")
                        failed = True
                        break
                if failed:
                    break
            if failed:
                continue
            name = PurePosixPath(entry["output"]).name
            built = repo / prefix / PurePosixPath(entry["project"]).parent / "bin/Release/netstandard2.0" / name
            original = (baseline or {}).get(prefix + entry["output"])
            if export_directory is not None:
                item["builtSha256"] = hashlib.sha256(built.read_bytes()).hexdigest()
            elif original is None:
                report.add("E_ANALYZER_PARITY", prefix + entry["output"], "DLL must exist in the committed baseline")
            else:
                item["builtSha256"] = hashlib.sha256(built.read_bytes()).hexdigest()
                item["committedSha256"] = hashlib.sha256(original).hexdigest()
                if item["builtSha256"] != item["committedSha256"]:
                    report.add("E_ANALYZER_PARITY", prefix + entry["output"], "Rebuilt DLL differs from committed bytes")
            test_name = ET.fromstring(files[prefix + entry["testProject"]]).findtext(".//AssemblyName")
            test_dll = repo / prefix / PurePosixPath(entry["testProject"]).parent / "bin/Release/net8.0" / (test_name + ".dll")
            test = run(["exec", str(test_dll)])
            item["steps"].append({"command": ["run", prefix + entry["testProject"]], "exitCode": test.returncode,
                                  "log": (test.stdout + test.stderr).decode("utf-8", errors="replace")})
            if test.returncode:
                report.add("E_ANALYZER_TEST", prefix + entry["testProject"], "Roslyn semantic tests failed; see steps")
            elif export_directory is not None:
                destination = Path(export_directory).resolve() / prefix / entry["output"]
                if not file_identity(destination, root).is_relative_to(export_key):
                    raise ValueError("Artifact destination escapes export directory")
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(built.read_bytes())
                item["artifact"] = str(destination)
    return dict(report.to_dict(), analyzers=results)


def scaffold_files(pack, scope):
    name = pack["namespace"] + ".Analyzers"
    replacements = {"@ASSEMBLY@": name, "@ASSEMBLY_LOWER@": name.lower(), "@NAMESPACE@": pack["namespace"]}
    files = {}
    for path in sorted((ASSETS / "Templates").iterdir()):
        destination = path.name.removesuffix(".template")
        if destination.startswith("Tests."):
            destination = "Tests/" + destination.removeprefix("Tests.")
        destination = destination.replace("Analyzer.csproj", name + ".csproj").replace("Tests.csproj", name + ".Tests.csproj")
        data = path.read_bytes()
        for old, new in replacements.items():
            data = data.replace(old.encode(), new.encode())
        if destination.endswith(".cs"):
            data = bytes_format.canonical(data)
        files["Generator~/" + destination] = data
    rules = []
    files["Generator~/inventory.json"] = (json.dumps({"schemaVersion": 1, "sdk": [], "diagnostics": rules}, indent=2) + "\n").encode()
    entry = {"project": "Generator~/" + name + ".csproj", "testProject": "Generator~/Tests/" + name + ".Tests.csproj",
             "output": str(PurePosixPath(scope).parent / "Analyzer" / (name + ".dll")), "scope": scope,
             "inputs": sorted(files), "sourceSha256": digest(files), "helperSha256": digest(helper_files()),
             "inventory": "Generator~/inventory.json", "diagnostics": rules}
    files[entry["output"] + ".meta"] = (ASSETS / "Analyzer.dll.meta.template").read_bytes().replace(b"@GUID@", uuid.uuid4().hex.encode())
    folder = str(PurePosixPath(entry["output"]).parent)
    files[folder + ".meta"] = ("fileFormatVersion: 2\nguid: " + uuid.uuid4().hex + "\nfolderAsset: yes\nDefaultImporter:\n  externalObjects: {}\n  userData:\n  assetBundleName:\n  assetBundleVariant:\n").encode()
    return entry, files


def command_check(args):
    from .validate import read_ref, read_worktree
    if args.json_output and file_identity(args.json_output.absolute(), args.root).is_relative_to(file_identity(args.root.absolute(), args.root)):
        raise ValueError("Keep analyzer reports outside checkout")
    exporting = args.analyzer_command == "build"
    baseline = {} if exporting and not args.ref else read_ref(args.root, args.ref or "HEAD")
    files = read_worktree(args.root) if args.worktree or (exporting and not args.ref) else baseline
    settings = config.load(files["riseon-pack.json"]) if "riseon-pack.json" in files else {"packages": []}
    result = run_checks(args.root, files, settings, dotnet=args.dotnet, selected=args.pack, baseline=baseline,
                        export_directory=args.output_directory if exporting else None)
    payload = json.dumps(result, ensure_ascii=True, indent=2) + "\n"
    if args.json_output:
        args.json_output.write_bytes(payload.encode())
    print(payload, end="")
    return result["exitCode"]


def command_scaffold(args):
    from .validate import read_worktree
    files = read_worktree(args.root)
    settings = config.load(files["riseon-pack.json"])
    pack = next((p for p in settings["packages"] if p["name"] == args.pack), None)
    if pack is None or pack.get("analyzers"):
        raise ValueError("Select a configured package without an analyzer declaration")
    if not relative(args.scope) or not args.scope.endswith(".asmdef"):
        raise ValueError("Scope must be a package-relative asmdef")
    prefix = "" if pack["path"] == "." else pack["path"] + "/"
    if prefix + args.scope not in files:
        raise ValueError("Selected scope asmdef is missing")
    exemptions = sorted(config.json_object(data)["name"] for p, data in files.items() if p.startswith(prefix) and p.endswith(".asmdef"))
    entry, output = scaffold_files(pack, args.scope)
    for path in list(output):
        if path.endswith(".meta") and not path.endswith(".dll.meta") and prefix + path in files:
            del output[path]
    pack["analyzers"] = [entry]
    output = {prefix + p: data for p, data in output.items()}
    output["global.json"] = (json.dumps(SDK_PIN, indent=2) + "\n").encode()
    if pack["path"] == "." and "global.json.meta" not in files:
        output["global.json.meta"] = ("fileFormatVersion: 2\nguid: " + uuid.uuid4().hex + "\nDefaultImporter:\n  externalObjects: {}\n").encode()
    output["riseon-pack.json"] = (json.dumps(settings, indent=2) + "\n").encode()
    for path in output:
        if path != "riseon-pack.json" and path in files and files[path] != output[path]:
            raise ValueError("Refusing to overwrite " + path)
    if args.apply:
        for path, data in output.items():
            destination = args.root / path
            if not file_identity(destination.absolute(), args.root).is_relative_to(file_identity(args.root.absolute(), args.root)):
                raise ValueError("Scaffold destination escapes root")
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(data)
    print(json.dumps({"ok": True, "state": "SCAFFOLDED" if args.apply else "DRY_RUN", "files": sorted(output),
                      "exemptAssemblyCandidates": exemptions, "analyzer": entry}, indent=2))
    return 0


def command_fingerprint(args):
    from .validate import read_worktree
    files = read_worktree(args.root)
    settings = config.load(files["riseon-pack.json"])
    selected = [p for p in settings["packages"] if p["name"] == args.pack]
    if not selected:
        raise ValueError("Selected package not found")
    updates = []
    for pack in selected:
        prefix = "" if pack["path"] == "." else pack["path"] + "/"
        for entry in declarations(pack):
            entry["sourceSha256"] = digest({p: files[prefix + p] for p in entry["inputs"]})
            entry["helperSha256"] = digest(helper_files())
            updates.append({k: entry[k] for k in ("project", "sourceSha256", "helperSha256")})
    if args.apply:
        (args.root / "riseon-pack.json").write_bytes((json.dumps(settings, indent=2) + "\n").encode())
    print(json.dumps({"ok": True, "state": "UPDATED" if args.apply else "DRY_RUN", "analyzers": updates}, indent=2))
    return 0


def execution_projects(files, argv, cwd="."):
    """Use the command's own parser to identify the tests it will execute."""
    class Parser(argparse.ArgumentParser):
        def error(self, message):
            raise ValueError(message)

        def exit(self, status=0, message=None):
            raise ValueError(message or "Command exits without executing tests")

        def _print_message(self, message, file=None):
            pass

    parser = Parser(add_help=False, allow_abbrev=False)
    add_commands(parser.add_subparsers(required=True))
    try:
        args = parser.parse_args(argv)
    except ValueError:
        return set()
    if args.func is not command_check or args.ref not in (None, "HEAD"):
        return set()
    root = str(args.root) if any(a == "--root" or a.startswith("--root=") for a in argv) else "."
    if posixpath.normpath(cwd + "/" + root.replace("\\", "/")) != ".":
        return set()
    result = set()
    for pack in json.loads(files.get("riseon-pack.json", b'{}')).get("packages", []):
        if args.pack is not None and pack.get("name") != args.pack:
            continue
        prefix = "" if pack["path"] == "." else pack["path"] + "/"
        result.update(prefix + entry["testProject"] for entry in pack.get("analyzers", []))
    return result


def add_commands(commands):
    parser = commands.add_parser("analyzers", help="Pinned per-pack analyzer tooling")
    sub = parser.add_subparsers(dest="analyzer_command", required=True)
    for name in ("check", "build"):
        check = sub.add_parser(name, help="Build/test in external temp; " + ("compare committed DLL" if name == "check" else "export DLL for explicit review/copy"))
        check.add_argument("--root", type=Path, default=Path.cwd())
        check.add_argument("--pack")
        sources = check.add_mutually_exclusive_group()
        sources.add_argument("--ref")
        sources.add_argument("--worktree", action="store_true")
        check.add_argument("--dotnet", default="dotnet")
        check.add_argument("--json-output", type=Path)
        if name == "build":
            check.add_argument("--output-directory", type=Path, required=True)
        check.set_defaults(func=command_check)
    scaffold = sub.add_parser("scaffold", help="Create projects, locks, tests, importer and declaration")
    scaffold.add_argument("--root", type=Path, default=Path.cwd())
    scaffold.add_argument("--pack", required=True)
    scaffold.add_argument("--scope", required=True, help="Package-relative facade asmdef")
    mode = scaffold.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--apply", action="store_true")
    scaffold.set_defaults(func=command_scaffold)
    fingerprint = sub.add_parser("fingerprint", help="Review or explicitly update declared source/helper fingerprints")
    fingerprint.add_argument("--root", type=Path, default=Path.cwd())
    fingerprint.add_argument("--pack", required=True)
    mode = fingerprint.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--apply", action="store_true")
    fingerprint.set_defaults(func=command_fingerprint)
