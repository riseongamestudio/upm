"""Native OS prepush validation of every push job, including pinned reusables."""
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import time
import urllib.parse
import uuid
import zipfile

from . import ci, prepush_protocol, semver, workflows
from .git_process import run_git
from .release import ReleaseError, atomic, dump, git, redact
from .validate import read_ref

TOOLING = Path(__file__).resolve().parents[2]
SETUP_ACTIONS = {"actions/checkout@v4", "actions/setup-python@v5", "actions/setup-dotnet@v4",
                 "actions/cache@v4", "actions/upload-artifact@v4"}
SETUP_ACTION_PINS = {
    "actions/checkout@11d5960a326750d5838078e36cf38b85af677262": "actions/checkout@v4",
    "actions/setup-dotnet@67a3573c9a986a3f9c594539f4ab511d57bb3ce9": "actions/setup-dotnet@v4",
}


def pinned_files(repository, sha, local=TOOLING):
    if repository != "riseongamestudio/upm" or not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise workflows.WorkflowError("Reusable workflows must pin riseongamestudio/upm at a full SHA")
    # The API is read-only. A local object is equivalent and supports offline planning.
    if git(local, "cat-file", "-e", sha + "^{commit}", check=False).returncode == 0:
        return read_ref(local, sha)
    from .tooling_pin import public_files
    return public_files({"commit": sha})


def supporting_checkout_path(value):
    """A portable workspace-relative path, without aliases or reserved roots."""
    if not isinstance(value, str):
        return False
    parts = value.split("/")
    reserved = {".git", ".upm", "con", "prn", "aux", "nul"}
    reserved.update("com" + str(n) for n in range(1, 10))
    reserved.update("lpt" + str(n) for n in range(1, 10))
    return all(re.fullmatch(r"[.]?[A-Za-z0-9_-]+", part) and part.casefold() not in reserved
               for part in parts)


def commands_for(workflow, job, context, *, native=True):
    commands = []
    supporting_paths = []
    defaults = dict(workflow.get("defaults", {}).get("run", {}), **job.get("defaults", {}).get("run", {}))
    env = dict(workflow.get("env", {}), **job.get("env", {}))
    for step in job.get("steps", []):
        if not workflows.condition(step.get("if"), context):
            continue
        if "uses" in step:
            if not native:
                # GitHub executes hosted actions. Inventory their run steps
                # for coverage without compiling an unused local emulator.
                continue
            action = SETUP_ACTION_PINS.get(step["uses"], step["uses"])
            if action not in SETUP_ACTIONS:
                raise workflows.WorkflowError("Job has no local equivalent for action: " + action)
            if action == "actions/setup-python@v5":
                version = step.get("with", {}).get("python-version")
                if str(version) != "3.11":
                    raise workflows.WorkflowError("Local equivalent supports Python 3.11 only")
                commands.append({"run": 'import sys; assert sys.version_info[:2] == (3, 11)', "shell": "python", "env": {}})
            if action == "actions/setup-dotnet@v4":
                version = workflows.expand(str(step.get("with", {}).get("dotnet-version", "")), context)
                if not re.fullmatch(r"\d+\.\d+\.\d+", version):
                    raise workflows.WorkflowError("Local equivalent requires an exact .NET SDK")
                # setup-dotnet installs the requested SDK independently of the
                # caller's global.json. Resolution is checked by build commands.
                commands.append({"run": "import subprocess; assert " + repr(version) + " in [line.split()[0] for line in subprocess.check_output(['dotnet', '--list-sdks'], text=True).splitlines() if line.split()]", "shell": "python", "env": {}})
            # Checkout is implemented by the worker, caches and report upload are
            # operational steps; neither can replace a validation command.
            if action == "actions/checkout@v4":
                options = step.get("with", {})
                if (options.get("repository") and options["repository"] != "riseongamestudio/upm"
                        and re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", options["repository"])
                        and re.fullmatch(r"[0-9a-f]{40}", str(options.get("ref", "")))
                        and options.get("persist-credentials") in (False, "false")
                        and supporting_checkout_path(options.get("path", ""))
                        and not set(options) - {"repository", "ref", "path", "sparse-checkout", "persist-credentials"}):
                    # Fetch a public immutable supporting checkout. A full clone
                    # includes sparse inputs without excluding validation bytes.
                    repo, ref, path = options["repository"], options["ref"], options["path"]
                    folded = path.casefold().split("/")
                    if any(folded[:len(previous)] == previous or previous[:len(folded)] == folded
                           for previous in supporting_paths):
                        raise workflows.WorkflowError("Supporting checkout paths overlap")
                    supporting_paths.append(folded)
                    source = ("import os, stat, subprocess\n"
                              "git_env = dict(os.environ, GIT_TERMINAL_PROMPT='0', GCM_INTERACTIVE='Never', GIT_ASKPASS='')\n"
                              "for git_key in list(git_env):\n"
                              "    if git_key == 'GIT_CONFIG_COUNT' or git_key.startswith('GIT_CONFIG_KEY_') or git_key.startswith('GIT_CONFIG_VALUE_'):\n"
                              "        git_env.pop(git_key, None)\n"
                              # Check every existing component without following links,
                              # including Windows junctions and other reparse points.
                              # The worker owns this isolated workspace; no existing
                              # destination (even an empty directory) may be reused.
                              f"checkout_parts = {path!r}.split('/')\n"
                              "checkout_parent = os.path.realpath(os.getcwd())\n"
                              "for checkout_index, checkout_part in enumerate(checkout_parts):\n"
                              "    checkout_target = os.path.join(checkout_parent, checkout_part)\n"
                              "    try:\n"
                              "        checkout_info = os.lstat(checkout_target)\n"
                              "    except FileNotFoundError:\n"
                              "        if checkout_index == len(checkout_parts) - 1:\n"
                              "            break\n"
                              "        os.mkdir(checkout_target)\n"
                              "        checkout_info = os.lstat(checkout_target)\n"
                              "    if (stat.S_ISLNK(checkout_info.st_mode) or\n"
                              "            getattr(checkout_info, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400)):\n"
                              "        raise ValueError('Supporting checkout path uses a link or reparse point')\n"
                              "    if checkout_index == len(checkout_parts) - 1:\n"
                              "        raise ValueError('Supporting checkout destination already exists')\n"
                              "    if not stat.S_ISDIR(checkout_info.st_mode):\n"
                              "        raise ValueError('Supporting checkout parent is not a directory')\n"
                              "    checkout_parent = checkout_target\n"
                              f"subprocess.run(['git', 'clone', '--no-checkout', 'git@github-riseon:{repo}.git', {path!r}], check=True, env=git_env)\n"
                              f"subprocess.run(['git', '-C', {path!r}, 'checkout', '--detach', {ref!r}], check=True, env=git_env)\n"
                              f"assert subprocess.check_output(['git', '-C', {path!r}, 'rev-parse', 'HEAD'], text=True, env=git_env).strip() == {ref!r}\n")
                    commands.append({"run": source, "shell": "python", "env": {}})
                    continue
                if options.get("repository") and (options["repository"] != "riseongamestudio/upm" or options.get("path") != ".upm"):
                    raise workflows.WorkflowError("Checkout has no local equivalent")
                expected_ref = context.get("inputs.tooling-sha") if options.get("repository") else context.get("github.sha")
                if options.get("ref") and workflows.expand(str(options["ref"]), context) != expected_ref:
                    raise workflows.WorkflowError("Checkout ref differs from the SHA under test")
                if any(key in options for key in ("submodules", "lfs", "sparse-checkout")):
                    raise workflows.WorkflowError("Checkout extensions have no local equivalent")
            continue
        if "run" not in step or not isinstance(step["run"], str):
            raise workflows.WorkflowError("Every job step requires a local command or recognized action")
        deferred = dict(context, **{"runner.temp": "${{ runner.temp }}", "github.workspace": "${{ github.workspace }}"})
        run = workflows.expand(step["run"], deferred)
        # Actions input values are data, not recursively evaluated expressions.
        # Only these host-owned paths may remain for the worker to bind later.
        if native and "${{" in run.replace("${{ runner.temp }}", "").replace("${{ github.workspace }}", ""):
            raise workflows.WorkflowError("Nested Actions expressions have no local equivalent")
        # Signing needs the organization's credentials, which only the hosted release has.
        if native and "--sign-with" in run:
            continue
        # The publisher's checked dry-run is its local validation contract. It
        # validates immutable Git and archive bytes without release/API writes.
        if native and run == 'python .upm/pack_release.py "$GITHUB_REF_NAME" --plan-receipt "$RUNNER_TEMP/release-plan.json" --request-index --receipt "$RUNNER_TEMP/release-receipt.json"':
            run = 'python .upm/pack_release.py "$GITHUB_REF_NAME" --plan-receipt "$RUNNER_TEMP/release-plan.json" --dry-run'
        elif native and run == 'python .upm/pack_release.py "$GITHUB_REF_NAME" --request-index --receipt "$RUNNER_TEMP/release-receipt.json"':
            run = 'python .upm/pack_release.py "$GITHUB_REF_NAME" --dry-run'
        elif native and re.search(r"(?:^|[;&|\n])\s*python(?:3(?:[.]\d+)?)?\s+[^\n]*pack_release[.]py\b", run) and run not in (
                'python .upm/pack_release.py "$GITHUB_REF_NAME" --create-plan --receipt "$RUNNER_TEMP/release-plan.json"',
                'python .upm/pack_release.py "$GITHUB_REF_NAME" --plan-receipt "$RUNNER_TEMP/release-plan.json" --dry-run',
                'python .upm/pack_release.py "$GITHUB_REF_NAME" --dry-run'):
            raise workflows.WorkflowError("Publishing step requires a read-only local equivalent")
        elif native and re.search(r"\b(?:git\s+push|gh\s+(?:release|workflow))\b|(?<![\w-])--request-index\b", run):
            raise workflows.WorkflowError("Publishing step requires a read-only local equivalent")
        step_env = dict(env, **step.get("env", {}))
        # Local validation never injects GitHub credentials into commands.
        step_env = {k: v for k, v in step_env.items() if k not in ("GH_TOKEN", "GITHUB_TOKEN", "UPM_INDEX_TOKEN",
                                                              "UPM_SERVICE_ACCOUNT_KEY_ID", "UPM_SERVICE_ACCOUNT_KEY_SECRET")}
        shell = step.get("shell", defaults.get("shell", "pwsh" if context["runner.os"] == "Windows" else "bash"))
        if native and shell not in ("pwsh", "bash", "python"):
            raise workflows.WorkflowError("No local equivalent for shell: " + shell)
        # runner paths are bound on the actual host, all other expressions now.
        deferred = dict(context, **{"runner.temp": "${{ runner.temp }}", "github.workspace": "${{ github.workspace }}"})
        commands.append({"run": run, "shell": shell,
                         "cwd": workflows.expand(step.get("working-directory", defaults.get("working-directory", ".")), deferred),
                         "env": workflows.expand(step_env, deferred)})
    if native and not any("run" in step for step in job.get("steps", [])):
        raise workflows.WorkflowError("Job has no declared local validation command")
    return commands


def inventory(files, repository, sha, branch="main", tag=None, loader=None, check_coverage=True, changed=None,
              replay=True):
    loader = loader or pinned_files
    jobs, pins = [], {}
    commands = []
    def walk(workflow, path, chain, ref_name, is_tag, source_files, inputs=None, tooling=None, depth=0, skipped=False):
        if depth > 8:
            raise workflows.WorkflowError("Reusable workflow recursion exceeds budget")
        for job_id, job in workflow["jobs"].items():
            if not isinstance(job, dict):
                raise workflows.WorkflowError("Job must be an object")
            for row in workflows.matrix(job):
                context = {"matrix." + k: v for k, v in row.items()}
                context.update({"inputs." + k: v for k, v in (inputs or {}).items()})
                context.update({"github.repository": repository, "github.sha": sha, "github.ref_name": ref_name,
                                "github.run_id": "prepush-" + sha, "github.run_attempt": "1",
                                "github.ref_type": "tag" if is_tag else "branch",
                                "github.ref": ("refs/tags/" if is_tag else "refs/heads/") + ref_name})
                job_skipped = skipped or not workflows.condition(job.get("if"), context)
                if "uses" in job:
                    uses = workflows.expand(job["uses"], context)
                    match = re.fullmatch(r"([^/]+/[^/]+)/([.]github/workflows/[^@]+)@([0-9a-f]{40})", uses)
                    if not match:
                        raise workflows.WorkflowError("Reusable workflow needs a supported immutable pin: " + uses)
                    repo, leaf_path, pin = match.groups()
                    pinned = loader(repo, pin)
                    pins[pin] = pinned
                    if leaf_path not in pinned:
                        raise workflows.WorkflowError("Pinned reusable workflow is missing: " + uses)
                    walk(workflows.parse(pinned[leaf_path]), leaf_path, chain + "/" + job_id, ref_name, is_tag,
                         pinned, workflows.expand(job.get("with", {}), context), pin, depth + 1, job_skipped)
                    continue
                label = workflows.expand(job.get("runs-on"), context)
                os_key = workflows.os_name(label)
                context["runner.os"] = {"windows": "Windows", "macos": "macOS", "linux": "Linux"}[os_key]
                translate = replay or (isinstance(label, list) and "self-hosted" in label)
                if translate and any(key in job for key in ("container", "services")):
                    raise workflows.WorkflowError("Job container/services have no native local equivalent")
                local = commands_for(workflow, job, context, native=translate) if not job_skipped else []
                if not job_skipped:
                    commands.extend(local)
                jobs.append({"workflow": chain, "definition": path, "job": job_id, "os": os_key, "runner": label,
                             "matrix": row, "context": context, "refName": ref_name, "tag": is_tag,
                             "conditionSkipped": job_skipped,
                             "tooling": ("upm-" + tooling) if tooling else None, "commands": local,
                             "timeout": int(job.get("timeout-minutes", 30)) * 60,
                             "workflowSha256": hashlib.sha256(source_files[path]).hexdigest()})
    for path, workflow in workflows.definitions(files).items():
        for ref_name, is_tag in [(branch, False)] + ([(tag, True)] if tag else []):
            if workflows.push_enabled(workflow, ref_name, tag=is_tag, changed=changed):
                walk(workflow, path, path, ref_name, is_tag, files)
    if not jobs:
        raise workflows.WorkflowError("No executable push jobs found")
    missing = workflows.coverage(files, commands)
    if missing and check_coverage:
        raise workflows.WorkflowError("Test/contract projects have no executed workflow: " + ", ".join(missing))
    return jobs, pins


def hosts(path=None):
    path = Path(path or os.environ.get("RISEON_PREPUSH_CONFIG", Path.home() / ".riseon/prepush.json")).expanduser()
    if not path.is_file():
        return {"windows": {"python": sys.executable}} if sys.platform == "win32" else {}
    value = json.loads(path.read_bytes())
    if value.get("schemaVersion") != 1 or not isinstance(value.get("hosts"), dict):
        raise ReleaseError("E_PREPUSH_CONFIG", "Expected schemaVersion 1 and hosts map", 3)
    return value["hosts"]


def run_host(payload, settings, os_key):
    worker = Path(__file__).with_name("prepush_worker.py").read_text(encoding="utf-8")
    # Source travels in stdin, not argv: Windows SSH implementations can truncate
    # long command lines, while WSL may otherwise parse Python as shell source.
    package = io.BytesIO(payload)
    with zipfile.ZipFile(package, "a", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("worker.py", worker)
        archive.writestr("protocol.py", Path(__file__).with_name("prepush_protocol.py").read_bytes())
        archive.writestr("git_process.py", Path(__file__).with_name("git_process.py").read_bytes())
        archive.writestr("support/__init__.py", b"")
        for name in ("dotnet_process.py", "user_state.py"):
            archive.writestr("support/" + name, Path(__file__).with_name(name).read_bytes())
    payload = package.getvalue()
    request = uuid.uuid4().hex
    digest = hashlib.sha256(payload).hexdigest()
    entry = """import base64, contextlib, hashlib, io, json, sys, traceback, zipfile
request, digest = sys.argv[2:4]
print(json.dumps(dict(version=1, request=request, sequence=0, event='phase', phase='bootstrap')), flush=True)
writer = None
try:
    data = sys.stdin.buffer.read()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError('Prepush payload checksum differs')
    archive = zipfile.ZipFile(io.BytesIO(data))
    protocol = {}
    exec(compile(archive.read('protocol.py'), '<riseon-prepush-protocol>', 'exec'), protocol)
    writer = protocol['Writer'](sys.stdout, request)
    writer.sequence = 1
    writer.emit('phase', phase='payload_verified')
    with contextlib.redirect_stdout(sys.stderr):
        worker = {'__name__': 'riseon_prepush_worker'}
        exec(compile(archive.read('worker.py'), '<riseon-prepush-worker>', 'exec'), worker)
        report = worker['execute'](data, json.loads(base64.b64decode(sys.argv[1])),
                                   lambda phase, **values: writer.emit('phase', phase=phase, **values))
    writer.emit('result', payloadSha256=digest, report=report)
    raise SystemExit(0 if report.get('ok') is True else 3)
except Exception as error:
    traceback.print_exc(file=sys.stderr)
    if writer:
        writer.emit('result', payloadSha256=digest, report=dict(ok=False, error=type(error).__name__ + ': ' + str(error)))
    raise SystemExit(3)
"""
    source = base64.b64encode(entry.encode("utf-8")).decode("ascii")
    bootstrap = "import base64;exec(compile(base64.b64decode('" + source + "'),'<riseon-prepush-worker>','exec'))"
    config = base64.b64encode(dump(settings)).decode()
    python = settings.get("python", "python3")
    transport = settings.get("transport", [])
    if not isinstance(transport, list) or not all(isinstance(s, str) for s in transport):
        raise ReleaseError("E_PREPUSH_CONFIG", "transport must be an argv array", 3)
    if os_key == "windows" and transport:
        raise ReleaseError("E_PREPUSH_HOST", "Windows jobs must run on the local Windows host", 3)
    if not transport:
        actual = {"win32": "windows", "darwin": "macos", "linux": "linux"}.get(sys.platform)
        if actual != os_key:
            raise ReleaseError("E_PREPUSH_HOST", "Missing native host for " + os_key, 3)
        command = [python, "-c", bootstrap, config, request, digest]
    elif Path(transport[0]).stem.lower() == "ssh":
        command = transport + [" ".join(map(shlex.quote, [python, "-c", bootstrap, config, request, digest]))]
    elif Path(transport[0]).stem.lower() == "wsl":
        command = transport + ["--exec", python, "-c", bootstrap, config, request, digest]
    else:
        raise ReleaseError("E_PREPUSH_CONFIG", "Supported host transports are ssh and wsl", 3)
    directory = Path(tempfile.mkdtemp(prefix="riseon-prepush-evidence-"))
    started = time.monotonic()
    failure = None
    try:
        result = subprocess.run(command, input=payload, capture_output=True, timeout=settings.get("timeout", 3600))
    except (OSError, subprocess.TimeoutExpired) as error:
        failure = error
        result = subprocess.CompletedProcess(command, None, getattr(error, "stdout", None) or b"", getattr(error, "stderr", None) or b"")
    detail = dict(request=request, os=os_key, payloadSha256=digest, payloadBytes=len(payload),
                  exitCode=result.returncode, seconds=round(time.monotonic() - started, 3),
                  error=type(failure).__name__ if failure else None,
                  errorMessage=str(failure) if failure else None, errno=getattr(failure, "errno", None),
                  stdoutBytes=len(result.stdout), stderrBytes=len(result.stderr),
                  stdout=result.stdout.decode("utf-8", "replace"), stderr=result.stderr.decode("utf-8", "replace"))
    # Keep complete diagnostics for every attempt, including timeouts and invalid
    # reports. Redact before persistence as workflow output may contain secrets.
    evidence = directory / "transport.json"
    atomic(evidence, redact(json.dumps(detail, ensure_ascii=True, indent=2)).encode("utf-8"))
    if failure:
        raise ReleaseError("E_PREPUSH_HOST", os_key + ": " + type(failure).__name__ + "; evidence: " + str(evidence), 5) from failure
    try:
        report, events = prepush_protocol.report(result.stdout, request, digest)
    except (ValueError, UnicodeError) as error:
        excerpt = dict(exitCode=result.returncode, stdout=detail["stdout"][-6000:], stderr=detail["stderr"][-6000:])
        raise ReleaseError("E_PREPUSH_HOST", os_key + ": invalid worker session: " + redact(json.dumps(excerpt)) + "; evidence: " + str(evidence), 5) from error
    if result.returncode or report.get("ok") is not True:
        raise ReleaseError("E_PREPUSH_FAILED", os_key + ": " + redact(json.dumps(report)) + "; evidence: " + str(evidence), 3)
    return dict(report, transport=dict(evidence=str(evidence), request=request, payloadSha256=digest, events=events[:-1]))


def require_results(report, jobs):
    """Match complete command execution, in order, rather than a success label."""
    rows = iter(report.get("results", []))
    for job_index, job in enumerate(jobs):
        for command_index, command in enumerate([*job["commands"], None]):
            row = next(rows, {})
            if (not isinstance(row, dict) or row.get("exitCode") != 0 or
                    any(row.get(k) != job[k] for k in ("workflow", "job", "matrix")) or
                    row.get("jobIndex") != job_index or row.get("ref") != job["refName"] or row.get("os") != job["os"] or
                    (command is not None and (row.get("commandIndex") != command_index or row.get("command") != command["run"] or "state" in row)) or
                    (command is None and (row.get("state") != "JOB_VERIFIED" or "command" in row or "commandIndex" in row))):
                raise ReleaseError("E_PREPUSH_INCOMPLETE", "Incomplete or failed command/job evidence for " + job["os"], 3)
    sentinel = object()
    if next(rows, sentinel) is not sentinel:
        raise ReleaseError("E_PREPUSH_INCOMPLETE", "Unexpected command/job evidence", 3)


def _candidate_version(files, explicit=None):
    if explicit:
        semver.parse(explicit)
        return explicit
    manifests = []
    for path, data in files.items():
        if path == "package.json" or (path.count("/") == 1 and path.endswith("/package.json")):
            try:
                value = json.loads(data.decode("utf-8-sig"))
            except (ValueError, UnicodeError):
                continue
            if isinstance(value, dict) and isinstance(value.get("version"), str):
                manifests.append(value["version"])
    versions = sorted(set(manifests))
    if len(versions) != 1:
        raise ReleaseError("E_VERSION", "Hosted prepush needs --version for a multi-version tree", 2)
    semver.parse(versions[0])
    return versions[0]


def _hosted_runs(repository, sha, branch, files, *, timeout=1200, poll=10, changed=None, excluded=(), api_func=None):
    """Wait for every push workflow enabled on the candidate rc branch.

    The API is deliberately filtered by the exact commit SHA.  A run from main,
    a tag, or a previous attempt cannot satisfy this receipt.
    """
    started = time.monotonic()
    if api_func is not None:
        expected = {path for path, workflow in workflows.definitions(files).items()
                    if path not in excluded and workflows.push_enabled(workflow, branch, changed=changed)}
        while True:
            response = api_func(repository, "actions/runs?" + urllib.parse.urlencode({"event": "push", "head_sha": sha, "per_page": 100}))
            runs = response.get("workflow_runs") if isinstance(response, dict) else None
            if not isinstance(runs, list):
                raise ReleaseError("E_HOSTED_API", "Hosted Actions inventory is malformed", 5)
            matching = [run for run in runs if isinstance(run, dict) and run.get("head_sha") == sha and run.get("event") == "push" and run.get("head_branch") == branch]
            by_path = {str(run.get("path", "")).split("@", 1)[0]: run for run in matching}
            failed = [run for run in matching if run.get("status") == "completed" and run.get("conclusion") not in ("success", "skipped")]
            missing = sorted(expected - set(by_path))
            pending = [run for run in matching if run.get("status") != "completed"]
            if failed:
                raise ReleaseError("E_HOSTED_FAILED", "; ".join(str(run.get("html_url", run.get("name", "workflow failed"))) for run in failed), 4)
            if not missing and not pending:
                return {"state": "HOSTED_VERIFIED", "sha": sha, "branch": branch,
                        "runs": [{k: run.get(k) for k in ("id", "name", "path", "status", "conclusion", "html_url")} for run in matching]}
            if time.monotonic() - started >= timeout:
                raise ReleaseError("E_HOSTED_PENDING", "Hosted workflows did not complete: " + ", ".join(missing), 6)
            time.sleep(max(0, poll))
    while True:
        try:
            result = ci.verify(repository, sha, None, files, refs=((branch, False),),
                               changed=changed, excluded=excluded)
            return {"state": "HOSTED_VERIFIED", "sha": sha, "branch": branch,
                    "runs": result["ciRuns"]}
        except ReleaseError as error:
            if (error.code != "E_CI_PENDING" and "Truncated Actions" not in str(error)) or time.monotonic() - started >= timeout:
                raise
            print(str(error), file=sys.stderr, flush=True)
        time.sleep(min(30, max(0, poll)))


def verify_hosted(root, *, version=None, expected_sha=None, config_path=None, output=None,
                  timeout=1200, poll=10, branch=None, push=True, api_func=None):
    """Push an immutable candidate ref and return one exact-SHA hosted receipt.

    Only jobs explicitly declaring a self-hosted runner are replayed natively.
    Hosted jobs are never replayed locally, including on resume.
    """
    root = Path(root).resolve()
    sha = git(root, "rev-parse", "HEAD").stdout.decode().strip()
    if git(root, "status", "--porcelain", "--untracked-files=all").stdout:
        raise ReleaseError("E_PREPUSH_DIRTY", "Commit reviewed changes before hosted prepush", 4)
    if expected_sha and expected_sha != sha:
        raise ReleaseError("E_PREPUSH_SHA", "Prepush HEAD differs from SHA to push", 4)
    files = read_ref(root, sha)
    version = _candidate_version(files, version)
    branch = branch or "rc/" + version
    if not branch.startswith("rc/") and branch != "gatecut":
        raise ReleaseError("E_PREPUSH_REF", "Candidate must use rc/<version> (or gatecut for tooling)", 2)
    settings = json.loads(files.get("riseon-pack.json", b"{}"))
    repository = settings.get("repository", "riseongamestudio/upm")
    from .release import verify_origin
    verify_origin(root, repository)
    remote = (git(root, "ls-remote", "origin", "refs/heads/" + branch).stdout.decode().split()
              if push else [])
    base = remote[0] if remote else None
    # A new rc branch uses the source branch's complete diff from main. Include
    # all paths when that ancestor is unavailable rather than guessing coverage.
    if base is None:
        ancestor = git(root, "merge-base", "origin/main", sha, check=False)
        base = ancestor.stdout.decode().strip() if ancestor.returncode == 0 else None
    changed = (git(root, "diff", "--name-only", base, sha).stdout.decode().splitlines()
               if base and base != sha else None)
    jobs, _ = inventory(files, repository, sha, branch, check_coverage=True, changed=changed, replay=False)
    native = [j for j in jobs if isinstance(j["runner"], list) and "self-hosted" in j["runner"] and not j["conditionSkipped"]]
    def workflow_path(job):
        return re.match(r"(.github/workflows/[^/]+\.ya?ml)", job["workflow"])[1]
    native_paths = {workflow_path(j) for j in native}
    hosted_paths = {workflow_path(j) for j in jobs if j not in native}
    if native_paths & hosted_paths:
        raise ReleaseError("E_PREPUSH_RUNNER", "Split mixed hosted/self-hosted workflows before local fallback", 3)
    result = {"schemaVersion": 2, "ok": False, "state": "PREPUSH_PENDING", "sha": sha,
              "repository": repository, "version": version, "branch": branch,
              "jobs": jobs, "native": [], "repetitions": 1}
    destination = output or Path(git(root, "rev-parse", "--path-format=absolute", "--git-path", "riseon/prepush/" + sha + ".json").stdout.decode().strip())
    started = time.monotonic()
    atomic(destination, dump(result))
    try:
        if push:
            git(root, "push", "origin", f"{sha}:refs/heads/{branch}")
        if hosted_paths:
            result["hosted"] = _hosted_runs(repository, sha, branch, files, timeout=timeout,
                                              poll=poll, changed=changed, excluded=native_paths, api_func=api_func)
        if native:
            result["native"] = verify(root, expected_sha=sha, config_path=config_path,
                                       hosted=False, only_native=True)["results"]
        if git(root, "rev-parse", "HEAD").stdout.decode().strip() != sha or git(root, "status", "--porcelain").stdout:
            raise ReleaseError("E_PREPUSH_SHA", "Source changed during hosted prepush", 4)
        result.update(ok=True, state="PREPUSH_VERIFIED")
    except Exception as error:
        result.update(state="PREPUSH_FAILED", error=redact(error))
        raise
    finally:
        result["seconds"] = round(time.monotonic() - started, 3)
        atomic(destination, dump(result))
    return result


def verify(root, *, tag=None, expected_sha=None, config_path=None, output=None, plan_only=False,
           hosted=False, version=None, only_native=False, branch=None, timeout=1200):
    if hosted and not plan_only:
        version = version or (tag.rsplit("/", 1)[-1].removeprefix("v") if tag else None)
        return verify_hosted(root, version=version, expected_sha=expected_sha, branch=branch, timeout=timeout,
                             config_path=config_path, output=output)
    root = Path(root).resolve()
    sha = git(root, "rev-parse", "HEAD").stdout.decode().strip()
    if expected_sha and expected_sha != sha:
        raise ReleaseError("E_PREPUSH_SHA", "Prepush HEAD differs from SHA to push", 4)
    if git(root, "status", "--porcelain", "--untracked-files=all").stdout:
        raise ReleaseError("E_PREPUSH_DIRTY", "Commit reviewed changes before prepush", 4)
    files = read_ref(root, sha)
    settings = json.loads(files.get("riseon-pack.json", b'{}'))
    repository = settings.get("repository", "riseongamestudio/upm")
    branch = git(root, "symbolic-ref", "--short", "HEAD", check=False).stdout.decode().strip() or "main"
    try:
        jobs, pins = inventory(files, repository, sha, branch, tag, replay=not (only_native or hosted))
    except workflows.WorkflowError as error:
        raise ReleaseError("E_PREPUSH_LINT", str(error), 3) from error
    if only_native:
        jobs = [j for j in jobs if isinstance(j["runner"], list) and "self-hosted" in j["runner"]]
    plan = {"schemaVersion": 1, "sha": sha, "repository": repository, "jobs": jobs}
    if plan_only:
        return dict(plan, state="PREPUSH_PLANNED", ok=False)
    selected_config = Path(config_path or os.environ.get("RISEON_PREPUSH_CONFIG", Path.home() / ".riseon/prepush.json")).expanduser().resolve()
    if selected_config.is_relative_to(root):
        raise ReleaseError("E_PREPUSH_CONFIG", "Host config must be outside the repository", 3)
    configured = hosts(config_path)
    required = sorted({job["os"] for job in jobs if not job["conditionSkipped"]})
    missing = set(required) - configured.keys()
    if missing:
        raise ReleaseError("E_PREPUSH_HOST", "Missing hosts: " + ", ".join(sorted(missing)), 3)
    # Reject a tracked machine configuration; addresses stay outside public repos.
    results = []
    with tempfile.TemporaryDirectory(prefix="riseon-prepush-payload-") as temporary:
        bundle = Path(temporary) / "repo.bundle"
        run_git("bundle", "create", str(bundle), "--all", root=root, capture_output=True, check=True, timeout=120)
        for os_key in required:
            payload = io.BytesIO()
            with zipfile.ZipFile(payload, "w", zipfile.ZIP_DEFLATED) as archive:
                archive.write(bundle, "repo.bundle")
                tooling = {}
                for pin in pins:
                    # Immutable commits are copied with full history for parity checks.
                    pin_bundle = Path(temporary) / (pin + ".bundle")
                    if not pin_bundle.exists():
                        if git(TOOLING, "cat-file", "-e", pin + "^{commit}", check=False).returncode:
                            raise ReleaseError("E_PREPUSH_PIN", "Fetch the public pinned UPM commit into the tooling clone before execution", 5)
                        run_git("bundle", "create", str(pin_bundle), "--all", root=TOOLING, capture_output=True, check=True, timeout=120)
                    name = "upm-" + pin
                    tooling[name] = pin
                    archive.write(pin_bundle, name + ".bundle")
                archive.writestr("plan.json", dump(dict(plan, os=os_key, jobs=[j for j in jobs if j["os"] == os_key and not j["conditionSkipped"]], tooling=tooling)))
            start = time.monotonic()
            print(f"Prepush {os_key}: one native run", file=sys.stderr, flush=True)
            result = run_host(payload.getvalue(), configured[os_key], os_key)
            if result.get("ok") is not True or result.get("sha") != sha or result.get("os") != os_key:
                raise ReleaseError("E_PREPUSH_SHA", "Worker evidence differs from required SHA/OS", 4)
            require_results(result, [j for j in jobs if j["os"] == os_key and not j["conditionSkipped"]])
            results.append(dict(result, repetition=1, seconds=round(time.monotonic() - start, 3)))
    if git(root, "rev-parse", "HEAD").stdout.decode().strip() != sha or git(root, "status", "--porcelain").stdout:
        raise ReleaseError("E_PREPUSH_SHA", "Source changed during prepush", 4)
    evidence = dict(plan, ok=True, state="PREPUSH_VERIFIED", repetitions=1, results=results)
    destination = output or Path(git(root, "rev-parse", "--path-format=absolute", "--git-path", "riseon/prepush/" + sha + ".json").stdout.decode().strip())
    atomic(destination, dump(evidence))
    return evidence


def command(args):
    result = verify(args.root, tag=args.tag, config_path=args.config, output=args.json_output,
                    plan_only=args.plan, hosted=args.hosted, only_native=args.native, version=args.version,
                    branch=args.branch, timeout=args.timeout)
    print(json.dumps(result, ensure_ascii=True, indent=2))
    return 0


def add_commands(commands):
    parser = commands.add_parser("prepush", help="Run every push job natively on every required OS before push")
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--tag", help="Also validate the intended push tag")
    parser.add_argument("--config", type=Path, help="Private host config outside the repository")
    parser.add_argument("--json-output", type=Path)
    parser.add_argument("--plan", action="store_true", help="Read-only inventory; never green evidence")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--hosted", action="store_true", help="Push rc/<version> and wait for exact-SHA hosted workflows")
    mode.add_argument("--native", action="store_true", help="Replay only jobs declaring a self-hosted runner")
    parser.add_argument("--branch", help="Tooling release branch override: gatecut")
    parser.add_argument("--timeout", type=int, default=1200)
    parser.add_argument("--version", help="Candidate SemVer used for the hosted rc ref")
    parser.set_defaults(func=command)
