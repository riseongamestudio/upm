"""Run Git without automatic housekeeping or optional checkout writes."""
import os
import subprocess


def non_interactive_env(base=None, **values):
    """Return a Git/GitHub CLI environment that cannot open credential UI."""
    environment = dict(os.environ)
    environment.update(base or {})
    environment.update(values)
    # Keep indexed Git config, including empty values, in an explicit child environment.
    environment["GIT_TERMINAL_PROMPT"] = "0"
    environment["GCM_INTERACTIVE"] = "Never"
    environment["GIT_ASKPASS"] = ""
    return environment


def run_git(*args, root=None, **kwargs):
    command = ["git", "--no-optional-locks", "-c", "gc.auto=0", "-c", "maintenance.auto=false"]
    if root is not None:
        command += ["-C", str(root)]
    # Every tooling Git call must be safe on a desktop with credential helpers.
    # Merge rather than replace the caller environment so isolated workers keep
    # their PATH, HOME and SDK settings.
    kwargs["env"] = non_interactive_env(kwargs.pop("env", None))
    return subprocess.run([*command, *args], **kwargs)
