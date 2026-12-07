"""Run Git without automatic housekeeping or optional checkout writes."""
import subprocess


def run_git(*args, root=None, **kwargs):
    command = ["git", "--no-optional-locks", "-c", "gc.auto=0", "-c", "maintenance.auto=false"]
    if root is not None:
        command += ["-C", str(root)]
    return subprocess.run([*command, *args], **kwargs)
