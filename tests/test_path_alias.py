"""Canonical directory aliases across Windows and Unix."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import test_review_regressions
from riseon.file_identity import file_identity


class CanonicalPathTests(unittest.TestCase):
    def test_inventory_accepts_directory_alias(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            project, alias = root / "real project", root / "alias"
            project.mkdir()
            if os.name == "nt":
                subprocess.run(["cmd", "/d", "/c", "mklink", "/J", str(alias), str(project)], capture_output=True, check=True)
            else:
                alias.symlink_to(project, target_is_directory=True)
            try:
                inventory = test_review_regressions.SandboxRegressions().inventory(alias)
                self.assertEqual(len(inventory), 3)
                self.assertTrue(all(file_identity(item["root"], project).is_relative_to(file_identity(project, project)) for item in inventory))
                for item in inventory:
                    for requirement in item["requirements"]:
                        self.assertTrue(file_identity(requirement["paths"][0], project).is_relative_to(file_identity(project, project)))
            finally:
                if os.name == "nt":
                    alias.rmdir()
                else:
                    alias.unlink()

