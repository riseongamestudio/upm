"""Unity-generated tooling sidecars follow their source in every reader."""
import hashlib
from pathlib import Path
import subprocess
import tempfile
import unittest

from test_tooling import good, write, tgz
from riseon.validate import _meta, Report, read_worktree, read_ref, read_archive


def sidecar(path):
    return ("fileFormatVersion: 2\nguid: " + hashlib.md5(path.encode()).hexdigest() + "\n").encode()


class ToolingMetaTests(unittest.TestCase):
    def test_paired_and_orphan_sidecars_through_all_readers(self):
        for folder in (".", "Core"):
            prefix = "" if folder == "." else folder + "/"
            for orphan in (None, "CONTRIBUTING.md", "riseon-pack.json", "riseon-tooling.json", "tools", "tools/nested/missing.py", "Runtime/missing.cs"):
                with self.subTest(folder=folder, orphan=orphan), tempfile.TemporaryDirectory() as temp:
                    files = good(folder)
                    tooling = ["CONTRIBUTING.md", "riseon-pack.json", "riseon-tooling.json", "tools/riseon.py", "tools/nested/config.json"]
                    files.update({prefix + p: b"{}" for p in tooling})
                    for p in tooling + ["tools", "tools/nested"]:
                        files[prefix + p + ".meta"] = sidecar(p)
                    if orphan:
                        if orphan == "tools":
                            files = {p: v for p, v in files.items() if not p.startswith(prefix + "tools/")}
                        else:
                            files.pop(prefix + orphan, None)
                            files[prefix + orphan + ".meta"] = sidecar(orphan)
                    root = Path(temp) / "source"
                    write(root, files)
                    subprocess.run(["git", "init", "-q", str(root)], check=True, capture_output=True)
                    subprocess.run(["git", "-C", str(root), "add", "."], check=True, capture_output=True)
                    subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qm", "fixture"], check=True, capture_output=True)
                    archive = Path(temp) / "fixture.tgz"
                    archive.write_bytes(tgz({"package/" + p.removeprefix(prefix): v for p, v in files.items()}))
                    for kind, snapshot, base in (("worktree", read_worktree(root), prefix), ("ref", read_ref(root, "HEAD"), prefix), ("archive", read_archive(archive), "")):
                        report = Report(kind)
                        _meta(snapshot, base, report, kind)
                        errors = [(d.path, d.message) for d in report.diagnostics]
                        self.assertEqual(errors, [(base + orphan + ".meta", "Orphan .meta")] if orphan else [], (kind, errors))

    def test_tooling_without_sidecars_and_real_asset_missing_meta(self):
        for kind in ("ref", "worktree", "archive"):
            report = Report(kind)
            _meta({"CONTRIBUTING.md": b"doc", "tools/riseon.py": b"# tool", "Runtime/real.txt": b"asset"}, "", report, kind)
            self.assertEqual({d.path for d in report.diagnostics}, {"Runtime", "Runtime/real.txt"})
