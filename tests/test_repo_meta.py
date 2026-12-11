import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace

from riseon import repo_meta
from riseon import init_pack
from riseon import prose_encoding
from riseon import validate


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

    def test_local_monorepo_missing_manifest_is_propagated(self):
        (self.root / "package.json").unlink()
        (self.root / "riseon-pack.json").write_text(json.dumps({
            "schemaVersion": 1,
            "repository": "riseongamestudio/Example",
            "description": "Example packages.",
            "packages": [{"name": "com.riseon.missing", "path": "Missing", "namespace": "RiseOn.Missing"}],
        }), encoding="utf-8")
        with self.assertRaises(FileNotFoundError):
            repo_meta.expected("Example", self.root, openupm_registered=False)

    def test_local_monorepo_manifest_name_must_match_config(self):
        (self.root / "package.json").unlink()
        (self.root / "Missing").mkdir()
        (self.root / "Missing" / "package.json").write_text(json.dumps({
            "name": "com.riseon.other", "description": "Other", "keywords": ["other"]}), encoding="utf-8")
        (self.root / "riseon-pack.json").write_text(json.dumps({
            "schemaVersion": 1,
            "repository": "riseongamestudio/Example",
            "description": "Example packages.",
            "packages": [{"name": "com.riseon.missing", "path": "Missing", "namespace": "RiseOn.Missing"}],
        }), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "does not match"):
            repo_meta.expected("Example", self.root, openupm_registered=False)

    def test_remote_monorepo_missing_manifest_is_propagated(self):
        pack = {"schemaVersion": 1, "description": "Example packages.",
                "packages": [{"name": "com.riseon.missing", "path": "Missing", "namespace": "RiseOn.Missing"}]}

        def read(_repo, path=None, ref=None):
            if path == "riseon-pack.json":
                return pack
            raise FileNotFoundError(path)

        with patch.object(repo_meta, "_gh_json", side_effect=read):
            with self.assertRaises(FileNotFoundError):
                repo_meta.expected("Example", openupm_registered=False, ref="main")

    def test_remote_monorepo_manifest_name_must_match_config(self):
        pack = {"schemaVersion": 1, "description": "Example packages.",
                "packages": [{"name": "com.riseon.missing", "path": "Missing", "namespace": "RiseOn.Missing"}]}

        def read(_repo, path=None, ref=None):
            if path == "riseon-pack.json":
                return pack
            if path == "Missing/package.json":
                return {"name": "com.riseon.other", "description": "Other", "keywords": ["other"]}
            raise FileNotFoundError(path)

        with patch.object(repo_meta, "_gh_json", side_effect=read):
            with self.assertRaisesRegex(ValueError, "does not match"):
                repo_meta.expected("Example", openupm_registered=False, ref="main")

    def test_remote_monorepo_path_cannot_escape_checkout(self):
        pack = {"schemaVersion": 1, "description": "Example packages.",
                "packages": [{"name": "com.riseon.escape", "path": "../Outside", "namespace": "RiseOn.Escape"}]}
        with patch.object(repo_meta, "_gh_json", return_value=pack) as read:
            with self.assertRaisesRegex(ValueError, "outside"):
                repo_meta.expected("Example", openupm_registered=False, ref="main")
        read.assert_called_once_with("Example", "riseon-pack.json", ref="main")

    def test_special_repository_requires_repo_owned_metadata(self):
        with patch.object(repo_meta, "_gh_json", side_effect=FileNotFoundError("missing")):
            with self.assertRaises(FileNotFoundError):
                repo_meta.expected("MirrorTemplate", openupm_registered=False)

    def test_repo_owned_metadata_is_validated_and_used(self):
        (self.root / "package.json").unlink()
        (self.root / "repo-meta.json").write_text(json.dumps({
            "description": "A repository-owned description.",
            "topics": ["unity", "upm", "template"],
            "homepage": "",
        }), encoding="utf-8")
        self.assertEqual(repo_meta.expected("MirrorTemplate", self.root, openupm_registered=False), {
            "description": "A repository-owned description.",
            "topics": ["unity", "upm", "template"],
            "homepage": "",
        })

    def test_real_package_template_local_install_path_is_rewritten(self):
        template = Path(__file__).resolve().parents[2] / "PackageTemplate"
        if not (template / ".git").exists():
            self.skipTest("PackageTemplate checkout is not available beside UPM")
        import subprocess
        template_sha = subprocess.check_output(["git", "-C", str(template), "rev-parse", "HEAD"], text=True).strip()
        args = SimpleNamespace(
            root=self.root, repo="riseongamestudio/GeneratedPack", package="com.riseon.generated",
            namespace="RiseOn.Generated", path=".", version="1.0.0", description="Generated package for testing",
            display_name=None, template_root=template, template_sha=template_sha,
            tooling_sha="0" * 40, normalize_template=False, add_package=False,
        )
        _, output, _ = init_pack.build(args)
        readme = output["README.md"].decode("utf-8")
        self.assertIn('"com.riseon.generated": "file:D:/clones/GeneratedPack"', readme)
        self.assertNotIn("PackageTemplate", readme)
        self.assertNotIn("PackageName", readme)

        args.path = "Core"
        _, output, _ = init_pack.build(args)
        readme = output["Core/README.md"].decode("utf-8")
        self.assertIn('"com.riseon.generated": "file:D:/clones/GeneratedPack/Core"', readme)
        self.assertNotIn("PackageTemplate", readme)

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

    def test_actual_template_and_tooling_reader_docs_are_english_and_lossless(self):
        roots = [Path(__file__).resolve().parents[2] / "PackageTemplate",
                 Path(__file__).resolve().parents[1]]
        paths = [roots[0] / name for name in ("README.md", "CHANGELOG.md", "CONTRIBUTING.md")]
        paths += [roots[1] / name for name in ("README.md", "CONTRIBUTING.md")]
        for path in paths:
            text = path.read_text(encoding="utf-8-sig")
            self.assertIsNone(validate.VIETNAMESE_MARKS.search(text), str(path))
            self.assertEqual(list(prose_encoding.markdown_lines(text)), [], str(path))


if __name__ == "__main__":
    unittest.main()
