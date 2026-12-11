import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from riseon import repo_meta


class RepoMetaTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / "package.json").write_text(json.dumps({
            "name": "com.riseon.example",
            "description": "The exact package description owned by the manifest.",
            "keywords": ["domain", "runtime"],
        }), encoding="utf-8")

    def tearDown(self):
        self.temp.cleanup()

    def test_manifest_is_source_of_truth_and_openupm_projection_is_connected(self):
        with patch.object(repo_meta, "_openupm", return_value=True) as lookup:
            actual = repo_meta.expected("Example", self.root)
        lookup.assert_called_once_with("com.riseon.example")
        self.assertEqual(actual["description"], "The exact package description owned by the manifest.")
        self.assertEqual(actual["topics"], ["unity", "upm", "openupm", "domain", "runtime"])
        self.assertEqual(actual["homepage"], "https://openupm.com/packages/com.riseon.example/")

    def test_openupm_transport_error_is_not_treated_as_unregistered(self):
        with patch.object(repo_meta, "_openupm", side_effect=RuntimeError("network outage")):
            with self.assertRaisesRegex(RuntimeError, "network outage"):
                repo_meta.expected("Example", self.root)

    def test_local_read_error_is_propagated(self):
        (self.root / "package.json").write_bytes(b"not-json")
        with self.assertRaises(json.JSONDecodeError):
            repo_meta.expected("Example", self.root)

    def test_default_projection_does_not_select_a_windows_checkout(self):
        item = {"name": "Example", "isPrivate": False, "isArchived": False,
                "defaultBranchRef": {"name": "trunk"}, "description": "",
                "repositoryTopics": [], "homepageUrl": ""}
        args = type("Args", (), {"repo": ["Example"], "root": Path("D:/Unity/Projects/Example"),
                                  "local": False, "mode": "check"})()
        with patch.object(repo_meta, "_repo_list", return_value=[item]), \
             patch.object(repo_meta, "expected", return_value={"description": "x", "topics": [], "homepage": ""}) as expected, \
             patch.object(repo_meta, "_current", return_value={"description": "x", "topics": [], "homepage": ""}):
            self.assertEqual(repo_meta.execute(args), 3)
        expected.assert_not_called()


if __name__ == "__main__":
    unittest.main()
