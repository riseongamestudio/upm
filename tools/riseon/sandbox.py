"""Create isolated Unity projects from explicit sources; run only owned processes."""
import json
import os
import re
import shutil
import signal
import subprocess
from pathlib import Path

from . import config, semver
from .validate import read_worktree, secret_path

UNITY_VERSION = "6000.3.19f1"
HARNESS = Path(__file__).resolve().parents[2] / "sandbox/Editor/RiseOnPackChecks.cs"


def run_unity(unity, arguments, log, timeout):
    if timeout <= 0:
        raise ValueError("Timeout must be positive")
    kwargs = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
    log = Path(log)
    with log.with_suffix(".stdout.log").open("wb") as output:
        process = subprocess.Popen([str(unity), "-batchmode", "-nographics", *arguments, "-logFile", str(log)],
                                   stdout=output, stderr=subprocess.STDOUT, **kwargs)
        try:
            return process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], capture_output=True, timeout=30)
            else:
                os.killpg(process.pid, signal.SIGKILL)
            process.wait(timeout=30)
            raise ValueError(f"Unity timed out after {timeout}s; log: {log}")


def _write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes((json.dumps(value, ensure_ascii=True, indent=2) + "\n").encode())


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
        for item in recipe.get("packages", []):
            sources.append(args.local_root / item["source"])
    if not sources:
        raise ValueError("Provide --source paths or explicit --recipe/--local-root mappings")
    packages = []
    names = set()
    for source in sources:
        source = Path(source).resolve()
        if output == source or output.is_relative_to(source):
            raise ValueError("Sandbox must be outside every source package")
        repo = subprocess.run(["git", "-C", str(source), "rev-parse", "--show-toplevel"], capture_output=True, timeout=30)
        if repo.returncode == 0 and output.is_relative_to(Path(os.fsdecode(repo.stdout).strip()).resolve()):
            raise ValueError("Sandbox must be outside the source Git repository")
        snapshot = read_worktree(source)
        if "package.json" not in snapshot:
            raise ValueError(f"Source is not a package: {source}")
        manifest = config.json_object(snapshot["package.json"])
        name = manifest.get("name", "")
        if not re.fullmatch(r"[a-z0-9][a-z0-9._-]*", name) or name in names:
            raise ValueError("Invalid or duplicate local package name")
        names.add(name)
        packages.append((source, name, snapshot, manifest))
    odin = None
    if args.odin_source:
        if args.profile != "odin":
            raise ValueError("no-odin profile cannot install Odin")
        odin_source = args.odin_source.resolve()
        if output == odin_source or output.is_relative_to(odin_source):
            raise ValueError("Sandbox must be outside licensed Odin source")
        odin = read_worktree(odin_source)
        if not any(p.endswith("Sirenix.OdinInspector.Attributes.dll") for p in odin) or not any(p.endswith("Sirenix.OdinInspector.Editor.dll") for p in odin):
            raise ValueError("Licensed Odin source is incomplete (Attributes/Editor DLL required)")
    # All validation precedes creation; partial project remains available on Unity failure.
    output.mkdir(parents=True)
    status = run_unity(unity, ["-createProject", str(output), "-quit"], output / "create.log", args.timeout)
    if status:
        print(json.dumps({"ok": False, "exitCode": 7, "stage": "create", "unityExitCode": status, "log": str(output / "create.log")}))
        return 7
    version_file = output / "ProjectSettings/ProjectVersion.txt"
    if not version_file.is_file() or f"m_EditorVersion: {UNITY_VERSION}" not in version_file.read_text(encoding="utf-8"):
        raise ValueError(f"Recipe requires Unity {UNITY_VERSION}")
    manifest_path = output / "Packages/manifest.json"
    manifest = config.json_object(manifest_path.read_bytes())
    deps = manifest.setdefault("dependencies", {})
    deps.update(dependencies)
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
        {"name": "RiseOn", "url": "https://upm.riseongamestudio.com", "scopes": ["com.riseon", "com.google.firebase", "appsflyer-unity-plugin"]},
        {"name": "OpenUPM", "url": "https://package.openupm.com", "scopes": ["com.google", "com.cysharp", "com.annulusgames"]},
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
    deps.update(local_dependencies)
    _write(manifest_path, manifest)
    _write(output / "riseon-sandbox.json", {"schemaVersion": 1, "unity": str(unity), "unityVersion": UNITY_VERSION,
        "profile": args.profile, "packages": [{"name": name, "source": str(source)} for source, name, _, _ in packages]})
    print(json.dumps({"ok": True, "project": str(output), "profile": args.profile, "next": "sandbox check"}))
    return 0


def no_odin_errors(text, expected_names):
    errors = [line.strip() for line in text.splitlines() if re.search(r"\berror CS[0-9]+:", line)]
    pattern = re.compile(r"(?:^|[/\\])Editor[/\\]Requirements[/\\]OdinInspector\.cs\(\d+,\d+\): error CS1029:.*?['\"]?(RiseOn\.[A-Za-z0-9_.]+) needs Odin Inspector")
    found = set()
    for line in errors:
        match = pattern.search(line)
        if not match or match[1] not in expected_names:
            return False, errors
        found.add(match[1])
    return bool(errors) and found == set(expected_names), errors


def check(args):
    project = args.project.resolve()
    state = config.json_object((project / "riseon-sandbox.json").read_bytes())
    unity = Path(state["unity"])
    targets = args.targets.split(",")
    if any(t not in ("Android", "iOS", "Editor") for t in targets):
        raise ValueError("Supported targets: Editor,Android,iOS")
    results = []
    if state["profile"] == "no-odin":
        log = project / "no-odin.log"
        status = run_unity(unity, ["-projectPath", str(project), "-quit"], log, args.timeout)
        expected = []
        for item in state["packages"]:
            for asm in (project / "LocalPackages" / item["name"] / "Editor/Requirements").glob("*.Requirements.asmdef"):
                expected.append(config.json_object(asm.read_bytes())["name"].removesuffix(".Requirements"))
        text = log.read_bytes().decode("utf-8", errors="replace")
        ok, errors = no_odin_errors(text, expected)
        ok = ok and status != 0 and bool(expected)
        results.append({"target": "no-odin", "ok": ok, "unityExitCode": status, "compilerErrors": errors, "log": str(log)})
    else:
        for target in targets:
            log = project / (target + ".log")
            result_path = project / ("compile-" + target + ".json")
            if result_path.exists():
                result_path.unlink()
            arguments = ["-projectPath", str(project), "-executeMethod", "RiseOn.Sandbox.RiseOnPackChecks.Run", "-riseonTarget", target,
                         "-riseonResult", str(result_path)]
            if target != "Editor":
                arguments += ["-buildTarget", target]
            status = run_unity(unity, arguments, log, args.timeout)
            detail = config.json_object(result_path.read_bytes()) if result_path.exists() else {}
            results.append({"target": target, "ok": status == 0 and detail.get("ok") is True,
                            "unityExitCode": status, "detail": detail, "log": str(log)})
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
    verify.add_argument("--timeout", type=int, default=900)
    verify.set_defaults(func=check)
