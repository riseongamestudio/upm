"""Launch Unity with invocation evidence and a shared-service-safe lifetime."""
import json
import datetime
import os
from pathlib import Path
import select
import subprocess
import time
import tempfile
import uuid
import sys
import re

from .file_identity import physical_path
from . import assembly_updater, package_inventory


def _write(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")


def search_startup(path, *, disable=False):
    """Read Unity's native SJSON as well as the initial JSON settings seed."""
    path = Path(path)
    text = path.read_text(encoding="utf-8-sig") if path.is_file() else "{}"
    pattern = r'(?m)("?indexOnEditorStartup"?\s*[:=]\s*)(true|false)'
    if disable:
        if text.lstrip().startswith("{"):
            value = json.loads(text)
            value["indexOnEditorStartup"] = False
            _write(path, value)
        else:
            updated, count = re.subn(pattern, lambda match: match[1] + "false", text)
            if count == 0:
                updated += "\nindexOnEditorStartup = false\n"
            path.write_text(updated, encoding="utf-8")
        return False
    match = re.search(pattern, text)
    return match is not None and match[2] == "true"


def search_disabled(text):
    return re.search(r'"?indexOnEditorStartup"?\s*[:=]\s*false', text) is not None


def read_version(unity):
    directory = Path(tempfile.mkdtemp(prefix="riseon-unity-version-"))
    log = directory / "version.log"
    code = run_unity(unity, ["-version"], log, 30)
    return code, log.read_text(encoding="utf-8", errors="replace") if log.exists() else "", log


def run_batch(unity, project, steps, log, timeout, *, method="RiseOn.Sandbox.RiseOnPackChecks.RunBatch", env=None, cwd=None, launcher=None,
              expected_test_packages=None):
    """Run a declared Unity gate plan in one owned Editor lifetime.

    ``steps`` is a JSON-safe list describing import, compile, test and pack
    probes.  The harness owns the plan execution; this launcher owns one PID,
    one HiddenDesk/DNS ledger and one process receipt for the complete session.
    """
    if not isinstance(steps, list) or not steps:
        raise ValueError("A batched Unity gate requires at least one step")
    log = Path(log)
    operations = []
    supported = {"import", "compile", "editmode", "playmode", "pack-probe"}
    for step in steps:
        if not isinstance(step, dict):
            raise ValueError("Every batched Unity operation must be an object")
        if set(step) - {"name", "kind", "target", "expectedAssemblies", "method", "testAssemblies", "testNames", "packageTestAssemblies"}:
            raise ValueError("Unknown batched Unity operation field")
        kind = str(step.get("kind", "")).lower()
        if kind not in supported:
            raise ValueError("Unsupported batched Unity operation: " + kind)
        name = step.get("name")
        if not isinstance(name, str) or not name:
            raise ValueError("Every batched Unity operation needs a name")
        operation = {"name": name, "kind": kind}
        for key in ("testAssemblies", "testNames", "packageTestAssemblies"):
            if key in step and (not isinstance(step[key], list) or not step[key] or
                                any(not isinstance(item, str) or not item for item in step[key])):
                raise ValueError("Test filters must be nonempty string arrays")
        if "method" in step and (not isinstance(step["method"], str) or not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9.]+", step["method"])):
            raise ValueError("Pack probe method must be a qualified static method name")
        if kind == "compile" and (step.get("target") not in {"Editor", "Android", "iOS"} or
                                  not isinstance(step.get("expectedAssemblies"), list) or not step["expectedAssemblies"] or
                                  any(not isinstance(item, str) or not item for item in step["expectedAssemblies"])):
            raise ValueError("Compile requires a supported target and nonempty expectedAssemblies")
        for key in ("target", "expectedAssemblies", "method", "testAssemblies", "testNames", "packageTestAssemblies"):
            if key in step:
                operation[key] = step[key]
        operations.append(operation)
    if len({item["name"] for item in operations}) != len(operations):
        raise ValueError("Batch operation names must be unique")
    plan_id = uuid.uuid4().hex
    session = log.parent / "batch-sessions" / plan_id
    session.mkdir(parents=True)
    plan = session / "plan.json"
    result_path = session / "result.json"
    test_packages = expected_test_packages if expected_test_packages is not None else []
    if not isinstance(test_packages, list) or any(
            not isinstance(item, dict) or not isinstance(item.get("name"), str) or
            not isinstance(item.get("assemblies"), list) or not item["assemblies"] or
            any(not isinstance(name, str) or not name for name in item["assemblies"])
            for item in test_packages):
        raise ValueError("Expected test packages must declare their assembly names")
    declared = {name for package in test_packages for name in package["assemblies"]}
    expected_test_names = declared
    value = {"schemaVersion": 2, "planId": plan_id, "project": str(Path(project)),
             "expectedTestAssemblies": sorted(declared), "expectedTestPackages": test_packages,
             "resultPath": str(result_path), "operations": operations}
    automatic = [item for item in operations if item.get("packageTestAssemblies")]
    if automatic and (not declared or any(set(item["packageTestAssemblies"]) != declared or
                                          "testNames" in item or "testAssemblies" in item for item in automatic)):
        raise ValueError("Package tests require the complete declared package assembly set without name filters")
    _write(plan, value)
    _write(log.parent / (log.stem + ".batch-plan.json"), value)
    published_result = Path(project) / "batch-result.json"
    published_result.unlink(missing_ok=True)
    host_target = {"win32": "win64", "darwin": "osxuniversal", "linux": "linux64"}[sys.platform]
    # A package test assembly is the authority for whether graphics are
    # exercised.  Disabling the graphics device globally makes valid Odin/UI
    # tests fail before their assertions.  Windows still runs on the private
    # HiddenDesk; POSIX batchmode remains non-interactive without a window.
    arguments = ["-batchmode", "-projectPath", str(project), "-buildTarget", host_target,
                 "-standaloneBuildSubtarget", "Player",
                 "-job-worker-count", "2", "-executeMethod", method, "-riseonBatchPlan", str(plan)]
    runner = launcher or run_unity
    options = dict(env=env, cwd=cwd, resolve_packages=False) if launcher is None else {}
    code = runner(unity, arguments, log, timeout, **options)
    if result_path.is_file():
        published_result.write_bytes(result_path.read_bytes())
    receipt = Path(str(log) + ".process.json")
    if receipt.exists():
        value = json.loads(receipt.read_text(encoding="utf-8"))
        value["session"] = {"schemaVersion": 2, "planId": plan_id, "plan": str(plan), "result": str(result_path),
                             "steps": steps, "unityExitCode": code}
        _write(receipt, value)
    if code == 0:
        if not result_path.is_file():
            raise ValueError("Unity batch completed without batch-result.json")
        try:
            result = json.loads(result_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeError) as error:
            raise ValueError("Unity batch wrote an invalid batch-result.json") from error
        rows = result.get("operations", []) if isinstance(result, dict) else []
        results = {item.get("name"): item for item in rows
                   if isinstance(item, dict) and isinstance(item.get("name"), str)}
        missing = [item["name"] for item in operations if item["name"] not in results]
        failed = [name for name, item in results.items() if item.get("ok") is not True]
        identities = all(results.get(item["name"], {}).get("kind") == item["kind"] and
                         (item["kind"] != "compile" or results.get(item["name"], {}).get("target") == item["target"])
                         for item in operations)
        assemblies_complete = all(isinstance(results.get(item["name"], {}).get("assemblies"), list) and
            set(item["expectedAssemblies"]).issubset({Path(name).name.removesuffix(".dll") for name in results[item["name"]]["assemblies"] if isinstance(name, str)})
            for item in operations if item["kind"] == "compile")
        test_rows = [results.get(item["name"], {}) for item in operations
                     if item["kind"] in {"editmode", "playmode"}]
        test_operations = [item for item in operations if item["kind"] in {"editmode", "playmode"}]
        tests_complete = all(
            isinstance(row.get("passed"), int) and row.get("failed") == 0 and
            isinstance(row.get("testAssemblies"), list) and
            isinstance(row.get("compiledTestAssemblies"), list) and
            ((operation.get("packageTestAssemblies") and row.get("empty") is True and row.get("passed") == 0 and not row["testAssemblies"]) or
             (row.get("empty") is not True and row.get("passed") > 0 and bool(row["testAssemblies"])))
            for operation, row in zip(test_operations, test_rows))
        tests_ran = any(row.get("empty") is not True and row.get("passed", 0) > 0 for row in test_rows)
        discovered_tests = {name for item in rows if isinstance(item, dict)
                            and item.get("kind") in {"editmode", "playmode"}
                            for name in item.get("compiledTestAssemblies", []) if isinstance(name, str)}
        executed_tests = {name for row in test_rows if row.get("passed", 0) > 0 and row.get("ok") is True
                          for name in row.get("testAssemblies", []) if isinstance(name, str)}
        expected_tests = expected_test_names
        if (missing or failed or not identities or not assemblies_complete or not tests_complete or
                (expected_test_names and not tests_ran) or
                not expected_tests.issubset(discovered_tests) or
                any(not executed_tests.intersection(package["assemblies"]) for package in test_packages) or
                len(results) != len(rows) or
                len(rows) != len(operations) or result.get("planId") != plan_id or
                result.get("ok") is not True):
            raise ValueError("Unity batch receipt is incomplete or failed: missing=" + repr(missing) + ", failed=" + repr(failed))
    return code


def run_unity(unity, arguments, log, timeout, *, env=None, cwd=None, updater_profile=True, startup_search=False,
              resolve_packages=True):
    """Return the real exit status (124 for timeout); never retry or accept failure.

    The requested log remains a convenience copy for existing report readers.
    Immutable log/evidence paths live in a new directory for every invocation.
    """
    if timeout <= 0:
        raise ValueError("Timeout must be positive")
    unity, log = physical_path(unity, Path.cwd()), physical_path(log, Path.cwd())
    cwd = physical_path(cwd, Path.cwd()) if cwd is not None else None
    arguments = list(map(str, arguments))
    if any(x.lower() in {"-logfile", "-upmlogfile"} for x in arguments):
        raise ValueError("Pass logs through the launcher, not additional Unity arguments")
    if updater_profile and any(x.lower() == assembly_updater.FLAG for x in arguments):
        raise ValueError(f"{assembly_updater.FLAG} is managed by the shared Unity gate profile")
    cwd_path = cwd or Path.cwd()
    project = assembly_updater.project_path(arguments, cwd_path) if updater_profile else None
    target = assembly_updater.project_path(arguments, cwd_path, create=True) if updater_profile else None
    if target and (target / "Temp/UnityLockfile").exists():
        raise ValueError(f"Project is already open: {target}")
    search_settings = None
    if target and not startup_search:
        search_settings = target / "UserSettings/Search.settings"
        search_settings.parent.mkdir(parents=True, exist_ok=True)
        search_startup(search_settings, disable=True)
    prepared = False
    if project:
        resolution_log = log.with_suffix(log.suffix + ".packages.log")
        if resolve_packages:
            prepared = package_inventory.resolve(project, resolution_log, lambda args, path:
                run_unity(unity, args, path, timeout, env=env, updater_profile=False,
                          resolve_packages=False))
        if prepared and search_settings:
            prefix = "[RiseOn package resolve] Search.settings: "
            with resolution_log.open(encoding="utf-8", errors="replace") as lines:
                raw = next((line[len(prefix):] for line in lines if line.startswith(prefix)), "")
                if not raw or not search_disabled(raw):
                    raise ValueError(f"Unity resolver did not confirm the Search startup setting; log: {resolution_log}")
    builtin_root = package_inventory.builtin_packages(unity) if project else None
    profile = assembly_updater.profile(arguments, cwd_path, builtin_root=builtin_root) if updater_profile else None
    if project and not prepared and profile["vendorFiles"]:
        # Warm assets otherwise produce no updater decision in the Editor log.
        for name in ("SourceAssetDB", "ArtifactDB"):
            (project / "Library" / name).unlink(missing_ok=True)
    directory = log.parent / "unity-invocations" / uuid.uuid4().hex
    directory.mkdir(parents=True)
    receipt_path = directory / "process.json"
    receipt = dict(unity=str(unity), arguments=arguments, requestedLog=str(log), timeout=timeout,
                   startedUtc=datetime.datetime.now(datetime.timezone.utc).isoformat())
    if profile is not None:
        receipt["assemblyUpdaterProfile"] = profile
        if prepared:
            profile["packageResolutionLog"] = str(resolution_log)
    if search_settings:
        receipt["startupSettings"] = dict(path=str(search_settings), indexOnEditorStartup=False)
    _write(receipt_path, receipt)
    started = time.monotonic()
    try:
        if os.name == "nt":
            from .win_process import Trace, file_lockers
            script = Path(__file__).resolve().parents[1] / "hiddendesk/hiddendesk.ps1"
            command = ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                       "-File", str(script), "-Exe", str(unity), "-Args",
                       subprocess.list2cmdline([*arguments, "-logFile", str(log)]),
                       "-WorkDir", str(cwd if cwd is not None else unity.parent),
                       "-LogDir", str(directory), "-Desktop", "unity-" + directory.name,
                       "-TimeoutSec", str(int(max(1, timeout))), "-RootOnly"]
            receipt["command"] = command
            _write(receipt_path, receipt)
            with Trace(directory / "processes.jsonl"), (directory / "launcher.stdout.log").open("xb") as output:
                # C# uses STARTUPINFOEX HANDLE_LIST: this file is never inherited by Unity.
                process = subprocess.Popen(command, env=env, stdout=output, stderr=subprocess.STDOUT,
                                           creationflags=subprocess.CREATE_NO_WINDOW, close_fds=True)
                receipt["launcherPid"] = process.pid
                _write(receipt_path, receipt)
                try:
                    code = process.wait(timeout=timeout + 60)
                except subprocess.TimeoutExpired:
                    receipt["termination"] = dict(actorPid=os.getpid(), targetPid=process.pid,
                        api="Popen.kill (launcher only)", reason="launcher exceeded Unity deadline plus 60s")
                    _write(receipt_path, receipt)
                    # Closing the launcher kills only the root Job. Licensing is outside it.
                    process.kill()
                    process.wait(timeout=30)
                    code = 124
            traces = list(directory.glob("run-*.jsonl"))
            for trace in traces:
                entries = [json.loads(line)["data"] for line in trace.read_text(encoding="utf-8").splitlines()]
                receipt["hiddenLog"] = str(trace)
                logs = next((x for x in entries if x["kind"] == "unityLogs"), None)
                if logs:
                    receipt.update(log=logs["log"], upmLog=logs["upmLog"])
                summary = next((x for x in entries if x["kind"] == "summary"), None)
                if summary:
                    receipt.update(unityPid=summary["rootPid"], unityExitCode=summary["rootExitCode"])
                else:
                    root = next((x for x in entries if x["kind"] == "process"), None)
                    exited = next((x for x in entries if x["kind"] == "rootExited"), None)
                    if root:
                        receipt["unityPid"] = root["pid"]
                    if exited:
                        receipt["unityExitCode"] = exited["rootExitCode"]
            if code:
                receipt["fileLockers"] = file_lockers(log)
                receipt["ownerLockers"] = file_lockers(str(log) + ".owner")
        else:
            from .unity_preflight import check_dns
            receipt["dnsPreflight"] = check_dns()
            physical = directory / "unity.log"
            upm = directory / "upm.log"
            command = [str(unity), *arguments, "-logFile", "-", "-upmLogFile", str(upm)]
            receipt.update(command=command, log=str(physical), upmLog=str(upm))
            _write(receipt_path, receipt)
            with physical.open("xb") as output:
                process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                           env=env, cwd=cwd, start_new_session=True, close_fds=True)
                receipt["unityPid"] = process.pid
                _write(receipt_path, receipt)
                descriptor = process.stdout.fileno()
                os.set_blocking(descriptor, False)
                timed_out = False
                try:
                    while True:
                        if process.poll() is None and time.monotonic() - started >= timeout:
                            receipt["termination"] = dict(actorPid=os.getpid(), targetPid=process.pid,
                                api="Popen.kill (root only)", reason="Unity timeout")
                            _write(receipt_path, receipt)
                            process.kill()
                            timed_out = True
                        # Never wait for EOF from shared services that inherited the pipe.
                        ready, _, _ = select.select([descriptor], [], [], 0.02)
                        if ready:
                            data = os.read(descriptor, 65536)
                            if data:
                                output.write(data)
                        if process.poll() is not None:
                            while True:
                                try:
                                    data = os.read(descriptor, 65536)
                                except BlockingIOError:
                                    break
                                if not data:
                                    break
                                output.write(data)
                            break
                    process.wait(timeout=30)
                    receipt["unityExitCode"] = process.returncode
                    code = 124 if timed_out else process.returncode
                finally:
                    process.stdout.close()
                    if process.poll() is None:
                        process.kill()
                        process.wait(timeout=30)
            # Fail on an evidence publication error; the canonical log remains intact.
            log.write_bytes(physical.read_bytes())
        if code == 0:
            with Path(receipt["log"]).open(encoding="utf-8", errors="replace") as output:
                if any("IPCStream (Upm-" in line and "failed to read (Not connected)" in line for line in output):
                    receipt["processHealthFailure"] = "UPM IPC disconnected"
                    code = 126
        if profile is not None and receipt.get("log") and Path(receipt["log"]).is_file():
            profile.update(assembly_updater.audit(Path(receipt["log"]), profile))
            if project and code in (0, 1):
                try:
                    installed = assembly_updater.profile(["-projectPath", str(project)], cwd_path, builtin_root=builtin_root)
                except ValueError as error:
                    profile["resolutionError"] = str(error)
                else:
                    profile["missingVendorFiles"] = sorted(set(installed["vendorFiles"]) - set(profile["vendorFiles"]))
                    profile["unresolvedVendorFiles"] = sorted(set(profile["vendorFiles"]) - set(installed["vendorFiles"]))
            if code in (0, 1) and any(profile.get(key) for key in
                    ("unexpectedIgnored", "vendorUpdaterCommands", "missingVendorFiles", "unresolvedVendorFiles",
                     "missingSkippedFiles", "resolutionError")):
                receipt["processHealthFailure"] = "API Updater did not follow the project profile"
                if profile["missingSkippedFiles"]:
                    print("API Updater missing skip evidence for: " + ", ".join(profile["missingSkippedFiles"]), flush=True)
                code = 126
        if search_settings and receipt.get("log") and Path(receipt["log"]).is_file() and code in (0, 1):
            with Path(receipt["log"]).open(encoding="utf-8", errors="replace") as lines:
                callback_error = any("SearchInit.IndexationOnStartup" in line for line in lines)
            retained = search_disabled(search_settings.read_text(encoding="utf-8-sig"))
            receipt["startupSettings"].update(retained=retained, callbackError=callback_error)
            if not retained or callback_error:
                receipt["processHealthFailure"] = "Unity Search startup suppression was not verified"
                code = 126
        receipt["exitCode"] = code
        return code
    except Exception as error:
        receipt["error"] = f"{type(error).__name__}: {error}"
        if os.name == "nt":
            from .win_process import file_lockers
            receipt["fileLockers"] = file_lockers(log)
        raise
    finally:
        receipt["seconds"] = time.monotonic() - started
        _write(receipt_path, receipt)
        _write(log.with_suffix(log.suffix + ".process.json"), {**receipt, "receipt": str(receipt_path)})
