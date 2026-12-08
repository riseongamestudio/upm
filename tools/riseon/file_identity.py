"""Compare filesystem paths using one project-relative, physical identity."""
import os
from pathlib import Path


def physical_path(path, project):
    """Resolve existing aliases (including Windows 8.3 names) and missing tails."""
    path = Path(os.fspath(path).replace("\\", "/"))
    if not path.is_absolute():
        path = Path(project) / path
    return Path(os.path.realpath(path))


def file_identity(path, project):
    """Return a comparison key, without requiring the file to exist.

    realpath resolves symlinks and junctions; on Windows it also expands existing
    8.3 names through GetFinalPathNameByHandle. Missing tails normalize lexically.
    Keep original paths for display, serialization, and filesystem operations.
    """
    return Path(os.path.normcase(physical_path(path, project)))
