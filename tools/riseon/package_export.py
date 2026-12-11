"""One exported file selection for documentation and release archives.

Git evaluates attributes and ignore syntax; no second glob parser is maintained.
Only selection metadata is materialized in an isolated temporary repository.
"""
from functools import lru_cache
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory

from .git_process import run_git


@lru_cache(maxsize=16)
def _selected(paths, metadata, folder):
    with TemporaryDirectory(prefix="riseon-export-") as temporary:
        root = Path(temporary)
        def git(*args, **kwargs):
            return run_git("-c", "core.attributesFile=", "-c", "core.excludesFile=",
                           *args, root=root, capture_output=True, timeout=30, **kwargs)
        git("init", "-q", check=True)
        for path in paths:
            (root / path).parent.mkdir(parents=True, exist_ok=True)
        for path, data in metadata:
            target = root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        # An export-ignored directory excludes its descendants too.
        candidates = sorted(set(paths) | {str(parent) for path in paths
                                          for parent in PurePosixPath(path).parents if str(parent) != "."})
        attributes = git("check-attr", "-z", "--stdin", "export-ignore",
                         input="\0".join(candidates).encode() + b"\0", check=True).stdout.split(b"\0")
        excluded = {attributes[i].decode() for i in range(0, len(attributes) - 1, 3)
                    if attributes[i + 2] == b"set"}
        prefix = "" if folder == "." else folder + "/"
        relative = [path[len(prefix):] for path in paths if path.startswith(prefix)]
        # npmignore is package-root relative. Git's ignore engine implements
        # negation, anchoring and directory precedence for this format.
        package = root / folder
        package.mkdir(parents=True, exist_ok=True)
        ignore = dict(metadata).get(prefix + ".npmignore")
        ignored = set()
        if ignore is not None:
            (package / ".gitignore").write_bytes(ignore)
            result = git("check-ignore", "--no-index", "-z", "--stdin",
                         input="\0".join(prefix + path for path in relative).encode() + b"\0")
            if result.returncode not in (0, 1):
                result.check_returncode()
            ignored = set(result.stdout.decode().split("\0")) - {""}
        excluded_roots = {"tools", "tests", "riseon-pack.json", "riseon-tooling.json", "CONTRIBUTING.md"}
        return tuple(path for path in paths if path.startswith(prefix) and
                     not path[len(prefix):].split("/")[0].startswith(".") and
                     path[len(prefix):].split("/")[0] not in excluded_roots and
                     path[len(prefix):].removesuffix(".meta") not in excluded_roots and
                     path not in ignored and not any(parent == path or path.startswith(parent + "/")
                                                     for parent in excluded))


def files(snapshot, folder="."):
    metadata = tuple(sorted((path, data) for path, data in snapshot.items()
                            if PurePosixPath(path).name in {".gitattributes", ".npmignore"}))
    return {path: snapshot[path] for path in _selected(tuple(sorted(snapshot)), metadata, folder)}
