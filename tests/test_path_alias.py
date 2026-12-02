"""Canonical directory aliases across Windows and Unix."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import test_review_regressions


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
                self.assertTrue(all(Path(item["root"]).is_relative_to(project) for item in inventory))
                for item in inventory:
                    for requirement in item["requirements"]:
                        self.assertTrue(Path(requirement["paths"][0]).is_relative_to(project))
            finally:
                if os.name == "nt":
                    alias.rmdir()
                else:
                    alias.unlink()


