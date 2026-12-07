"""Compare checkout semantics without observing Git's private storage layout."""
import os
from pathlib import Path

from riseon.git_process import run_git


def checkout_snapshot(root):
    root = Path(root)
    files = {}
    for folder, directories, leaves in os.walk(root, followlinks=False):
        directories[:] = sorted(name for name in directories if name != ".git")
        for name in sorted(directories + leaves):
            if name == ".git":
                continue
            path = Path(folder) / name
            relative = path.relative_to(root).as_posix()
            if path.is_symlink():
                files[relative] = ("symlink", os.readlink(path))
            elif path.is_file():
                files[relative] = ("file", path.read_bytes(), bool(path.stat().st_mode & 0o111))
            else:
                files[relative] = ("directory",)
    state = {}
    if (root / ".git").exists():
        for key, args in {
            "head": ("rev-parse", "--verify", "HEAD"),
            "head_ref": ("symbolic-ref", "-q", "HEAD"),
            "refs": ("for-each-ref", "--format=%(refname) %(objectname) %(symref)"),
            "index": ("ls-files", "--stage", "-v", "-z"),
            "status": ("status", "--porcelain=v1", "--ignored", "--untracked-files=all", "-z"),
        }.items():
            result = run_git(*args, root=root, capture_output=True, timeout=30)
            if key not in {"head", "head_ref"}:
                result.check_returncode()
            state[key] = (result.returncode, result.stdout)
    return {"git": state, "files": files}
