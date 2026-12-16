"""Standard-library worker: isolated checkout and native commands on one OS."""
import io
import importlib.util
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile


def bind_runner_paths(text, context):
    """Bind only the host paths deliberately deferred by inventory."""
    for key in ("runner.temp", "github.workspace"):
        text = text.replace("${{ " + key + " }}", str(context[key]))
    if "${{" in text:
        raise ValueError("Unresolved worker expression")
    return text


def licensed_windows_profile(job, system, environment):
    """Self-hosted Unity needs the account's existing licensing cache."""
    labels = job.get("runner", [])
    if system != "windows" or not isinstance(labels, list) or "self-hosted" not in labels or "riseon-unity" not in labels:
        return {}
    return {name: environment[name] for name in ("USERPROFILE", "LOCALAPPDATA") if environment.get(name)}


def execute(payload, settings, progress=lambda phase, **values: None):
    results = []
    with tempfile.TemporaryDirectory(prefix="riseon-prepush-") as temporary:
        base = Path(temporary)
        progress("extract")
        archive = zipfile.ZipFile(io.BytesIO(payload))
        for name in archive.namelist():
            if name.startswith("/") or ".." in Path(name).parts or "\\" in name:
                raise ValueError("Unsafe prepush payload")
        archive.extractall(base)
        spec = importlib.util.spec_from_file_location("riseon_worker_git", base / "git_process.py")
        git_process = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(git_process)
        # Load the shipped helpers independently of the repository under test.
        spec = importlib.util.spec_from_file_location("riseon_worker_support", base / "support/__init__.py",
                                                      submodule_search_locations=[str(base / "support")])
        support = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = support
        spec.loader.exec_module(support)
        dotnet = importlib.import_module(".dotnet_process", spec.name)
        plan = json.loads((base / "plan.json").read_bytes())
        actual_os = {"Windows": "windows", "Darwin": "macos", "Linux": "linux"}.get(platform.system())
        if actual_os != plan["os"]:
            raise ValueError("Configured host OS differs from required runner OS")
        progress("plan_verified", sha=plan["sha"], os=actual_os)
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8",
                   DOTNET_CLI_TELEMETRY_OPTOUT="1")
        # A desktop credential helper can inject an incomplete numbered Git
        # config into the parent environment.  Native workflow commands may
        # invoke Git directly, so sanitize it at the worker boundary too.
        for git_key in tuple(env):
            if git_key == "GIT_CONFIG_COUNT" or git_key.startswith("GIT_CONFIG_KEY_") or git_key.startswith("GIT_CONFIG_VALUE_"):
                env.pop(git_key, None)
        env.update(DOTNET_CLI_USE_MSBUILD_SERVER="0", MSBUILDDISABLENODEREUSE="1", UseSharedCompilation="false")
        env.update(settings.get("env", {}))
        env = git_process.non_interactive_env(env)
        if settings.get("path"):
            env["PATH"] = os.pathsep.join(str(Path(p).expanduser()) for p in settings["path"]) + os.pathsep + env["PATH"]
        def run(command, cwd=base, timeout=1800):
            if command[0] == "git":
                return git_process.run_git(*command[1:], root=cwd, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout)
            executable = shutil.which(command[0], path=env["PATH"])
            if executable is None:
                raise FileNotFoundError("Native tool unavailable on configured PATH: " + command[0])
            command = [executable, *command[1:]]
            return subprocess.run(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout)
        def require(command, cwd=base):
            result = run(command, cwd)
            if result.returncode:
                raise ValueError("Worker setup failed: " + (result.stdout + result.stderr).decode("utf-8", "replace")[-6000:])
        host_env = dict(env)
        for job_index, job in enumerate(plan["jobs"]):
            progress("job_setup", jobIndex=job_index)
            job_start = time.monotonic()
            job_base = base / ("job-" + str(job_index))
            job_base.mkdir()
            env = dict(host_env)
            unity_profile = licensed_windows_profile(job, actual_os, os.environ)
            env["DOTNET_CLI_HOME"] = str(job_base / "dotnet-home")
            Path(env["DOTNET_CLI_HOME"]).mkdir()
            runner = job_base / "runner"
            runner.mkdir()
            home = job_base / "home"
            home.mkdir()
            env.update(TMP=str(runner), TEMP=str(runner), TMPDIR=str(runner), PYTHONNOUSERSITE="1",
                       HOME=str(home), USERPROFILE=str(home), PIP_CACHE_DIR=str(runner / "pip-cache"),
                       NUGET_PACKAGES=str(runner / "nuget/packages"))
            if actual_os == "windows":
                local = home / "AppData/Local"
                local.mkdir(parents=True)
                env["LOCALAPPDATA"] = str(local)
            if settings.get("nugetCache"):
                destination = runner / "nuget/packages"
                shutil.copytree(Path(settings["nugetCache"]).expanduser(), destination)
                env["NUGET_PACKAGES"] = str(destination)
            env = dotnet.dotnet_env(env, DOTNET_CLI_HOME=str(job_base / "dotnet-home"))
            root = job_base / "repo"
            require(["git", "clone", "--quiet", str(base / "repo.bundle"), str(root)])
            selected = run(["git", "rev-parse", "HEAD"], root)
            if selected.returncode or selected.stdout.decode().strip() != plan["sha"]:
                raise ValueError("Cloned checkout differs from prepush SHA")
            for name, sha in plan.get("tooling", {}).items():
                target = job_base / name
                require(["git", "clone", "--quiet", str(base / (name + ".bundle")), str(target)])
                require(["git", "switch", "--quiet", "--detach", sha], target)
            venv = job_base / "venv"
            require([sys.executable, "-m", "venv", str(venv)])
            python = venv / ("Scripts/python.exe" if actual_os == "windows" else "bin/python")
            env["PATH"] = str(python.parent) + os.pathsep + env["PATH"]
            # Dependencies are local inputs on offline hosts; pip must not retry network.
            env["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
            if settings.get("pipArgs"):
                pip_args = settings["pipArgs"]
                if "--no-index" in pip_args:
                    env["PIP_NO_INDEX"] = "1"
                if "--find-links" in pip_args:
                    env["PIP_FIND_LINKS"] = pip_args[pip_args.index("--find-links") + 1]
            if job["tag"]:
                ref = "refs/tags/" + job["refName"]
                tagged = run(["git", "rev-parse", "--verify", "--end-of-options", ref + "^{commit}"], root)
                if tagged.returncode:
                    require(["git", "tag", job["refName"], plan["sha"]], root)
                elif tagged.stdout.decode().strip() != plan["sha"]:
                    raise ValueError("Intended tag already identifies another commit")
            # Each reusable invocation gets the exact pinned checkout at .upm.
            upm = root / ".upm"
            if upm.exists():
                shutil.rmtree(upm)
            if job.get("tooling"):
                shutil.copytree(job_base / job["tooling"], upm)
            context = dict(job["context"], **{"runner.temp": str(job_base / "runner"), "github.workspace": str(root)})
            (job_base / "runner").mkdir(exist_ok=True)
            def expand(text):
                return bind_runner_paths(text, context)
            env["GITHUB_SHA"] = plan["sha"]
            env["GITHUB_REPOSITORY"] = plan["repository"]
            env["GITHUB_REF_NAME"] = job["refName"]
            env["GITHUB_REF"] = ("refs/tags/" if job["tag"] else "refs/heads/") + job["refName"]
            env["GITHUB_EVENT_NAME"] = "push"
            env["RUNNER_TEMP"] = str(job_base / "runner")
            for step_index, step in enumerate(job["commands"]):
                before = dict(env)
                env.update({k: expand(str(v)) for k, v in step.get("env", {}).items()})
                # Workflow and host settings cannot reenable first-run writes or
                # redirect the SDK home outside this job. Other CI values survive.
                env = dotnet.dotnet_env(env, DOTNET_CLI_HOME=str(job_base / "dotnet-home"),
                                        USERPROFILE=str(home))
                if actual_os == "windows":
                    local = home / "AppData/Local"
                    local.mkdir(parents=True, exist_ok=True)
                    env["LOCALAPPDATA"] = str(local)
                # A cold shared Licensing Client inherits these account paths
                # from Unity. SDK home, NuGet, APPDATA and HOME remain isolated.
                env.update(unity_profile)
                env = git_process.non_interactive_env(env)
                script = expand(step["run"])
                shell = step["shell"]
                if shell == "pwsh":
                    script = "$ErrorActionPreference = 'Stop'\n" + script + "\nif ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }\n"
                    command = ["pwsh", "-NoLogo", "-NoProfile", "-NonInteractive", "-File"]
                    suffix = ".ps1"
                elif shell == "bash":
                    command, suffix = ["bash", "--noprofile", "--norc", "-eo", "pipefail"], ".sh"
                elif shell == "python":
                    command, suffix = [str(python)], ".py"
                else:
                    raise ValueError("Unsupported native shell: " + shell)
                path = job_base / ("step" + suffix)
                path.write_text(script, encoding="utf-8", newline="\n")
                start = time.monotonic()
                remaining = job["timeout"] - (time.monotonic() - job_start)
                if remaining <= 0:
                    raise ValueError("Native job exceeded its CI timeout")
                progress("command_started", jobIndex=job_index, commandIndex=step_index)
                result = run(command + [str(path)], root / expand(step.get("cwd", ".")), remaining)
                results.append({"workflow": job["workflow"], "job": job["job"], "matrix": job["matrix"],
                                "jobIndex": job_index, "commandIndex": step_index,
                                "os": actual_os, "ref": job["refName"], "command": step["run"],
                                "exitCode": result.returncode, "seconds": round(time.monotonic() - start, 3),
                                "log": (result.stdout + result.stderr).decode("utf-8", "replace")})
                progress("command_finished", jobIndex=job_index, commandIndex=step_index, exitCode=result.returncode)
                env = before
                if result.returncode:
                    break
            if results and results[-1]["exitCode"]:
                break
            results.append({"workflow": job["workflow"], "job": job["job"], "matrix": job["matrix"],
                            "jobIndex": job_index,
                            "os": actual_os, "ref": job["refName"], "exitCode": 0,
                            "seconds": round(time.monotonic() - job_start, 3), "state": "JOB_VERIFIED"})
        progress("cleanup")
        report = {"ok": bool(results) and all(r["exitCode"] == 0 for r in results), "os": actual_os,
                  "sha": plan["sha"], "results": results}
    progress("cleanup_finished")
    return report


if __name__ == "__main__":
    try:
        import base64
        settings = json.loads(base64.b64decode(sys.argv[1]))
        print(json.dumps(execute(sys.stdin.buffer.read(), settings), ensure_ascii=True))
    except Exception as error:
        print(json.dumps({"ok": False, "error": type(error).__name__ + ": " + str(error)}, ensure_ascii=True))
        raise SystemExit(3)
