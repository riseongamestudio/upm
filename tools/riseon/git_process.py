"""Run Git without automatic housekeeping or optional checkout writes."""
import os
import subprocess


def run_git(*args, root=None, **kwargs):
    command = ["git", "--no-optional-locks", "-c", "gc.auto=0", "-c", "maintenance.auto=false"]
    if root is not None:
        command += ["-C", str(root)]
    # On Windows, restoring an empty value through os.environ can remove it
    # from the native environment. Git's indexed config requires empty values.
    if kwargs.get("env") is None:
        kwargs["env"] = dict(os.environ)
    return subprocess.run([*command, *args], **kwargs)
