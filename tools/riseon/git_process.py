"""Run Git without automatic housekeeping or optional checkout writes."""
import os
import subprocess


def run_git(*args, root=None, **kwargs):
    command = ["git", "--no-optional-locks", "-c", "gc.auto=0", "-c", "maintenance.auto=false"]
    if root is not None:
        command += ["-C", str(root)]
    # Every tooling Git call must be safe on a desktop with credential helpers.
    # Merge rather than replace the caller environment so isolated workers keep
    # their PATH, HOME and SDK settings.
    environment = dict(os.environ)
    environment.update(kwargs.pop("env", None) or {})
    # Do not inherit an incomplete numbered Git config from a parent process
    # (desktop credential helpers sometimes leave GIT_CONFIG_VALUE_N empty).
    # Tooling does not need numbered config injection; removing the triplet
    # also guarantees that Git cannot open an interactive credential flow.
    for key in tuple(environment):
        if key == "GIT_CONFIG_COUNT" or key.startswith("GIT_CONFIG_KEY_") or key.startswith("GIT_CONFIG_VALUE_"):
            environment.pop(key, None)
    environment["GIT_TERMINAL_PROMPT"] = "0"
    environment["GCM_INTERACTIVE"] = "Never"
    kwargs["env"] = environment
    return subprocess.run([*command, *args], **kwargs)
