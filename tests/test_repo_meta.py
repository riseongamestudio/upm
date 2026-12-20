import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace

from riseon import repo_meta
from riseon import init_pack
from riseon import prose_encoding
from riseon import validate

TEMPLATE_ROOT = Path(os.environ.get("RISEON_TEST_PACKAGE_TEMPLATE",
                                  Path(__file__).resolve().parents[2] / "PackageTemplate"))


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
        self.assertEqual(actual["topics"], ["unity", "upm", "openupm", "package", "domain", "runtime"])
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

    def test_source_modes_share_the_portable_path_contract(self):
        invalid = ["../outside", "Core/../../outside", r"..\outside", r"Core\..\outside",
                   "/outside", r"\outside", "C:/outside", r"C:\outside", "C:outside",
                   r"\\server\share\outside", "//server/share/outside", "", None, 12]
        valid = [(".", "package.json"), ("./", "package.json"),
                 ("Core/./Nested//", "Core/Nested/package.json"),
                 (r"Core\Nested", "Core/Nested/package.json")]
        manifest = {"name": "com.riseon.example", "description": "Example.", "keywords": ["domain"]}
        for mode in ("local", "remote"):
            for configured, normalized in [(value, None) for value in invalid] + valid:
                with self.subTest(mode=mode, path=configured):
                    pack = {"description": "Example packages.", "packages": [
                        {"name": manifest["name"], "path": configured}]}
                    files = {"riseon-pack.json": pack, normalized or "package.json": manifest}
                    for path, value in files.items():
                        dest = self.root / path
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        dest.write_text(json.dumps(value), encoding="utf-8")

                    def read(_repo, path, ref=None):
                        if path not in files:
                            raise FileNotFoundError(path)
                        return files[path]

                    with patch.object(repo_meta, "_gh_json", side_effect=read) as remote:
                        if normalized is None:
                            with self.assertRaises(ValueError):
                                repo_meta.expected("Example", self.root if mode == "local" else None,
                                                   openupm_registered=False)
                            if mode == "remote":
                                self.assertEqual(remote.call_count, 1)
                        else:
                            actual = repo_meta.expected("Example", self.root if mode == "local" else None,
                                                        openupm_registered=False)
                            self.assertEqual(actual["topics"], ["unity", "upm", "package", "domain"])
                            if mode == "remote":
                                self.assertEqual(remote.call_args.args[1], normalized)

    def test_local_monorepo_symlink_cannot_escape_checkout(self):
        (self.root / "package.json").unlink()
        with tempfile.TemporaryDirectory() as outside_dir:
            outside = Path(outside_dir)
            (outside / "package.json").write_text(json.dumps({
                "name": "com.riseon.escape", "description": "Outside", "keywords": ["escape"]}),
                encoding="utf-8")
            link = self.root / "Linked"
            try:
                link.symlink_to(outside, target_is_directory=True)
            except (OSError, NotImplementedError):
                if os.name != "nt":
                    raise
                subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(outside)],
                               check=True, capture_output=True, timeout=10)
            (self.root / "riseon-pack.json").write_text(json.dumps({
                "schemaVersion": 1, "description": "Example packages.",
                "packages": [{"name": "com.riseon.escape", "path": "Linked"}],
            }), encoding="utf-8")
            try:
                with self.assertRaisesRegex(ValueError, "outside"):
                    repo_meta.expected("Example", self.root, openupm_registered=False)
            finally:
                if link.is_symlink():
                    link.unlink()
                else:
                    link.rmdir()

    def test_reserved_openupm_keyword_never_implies_registration(self):
        self.root.joinpath("package.json").write_text(json.dumps({
            "name": "com.riseon.example",
            "description": "The exact package description owned by the manifest.",
            "keywords": ["openupm", "unity", "domain"],
        }), encoding="utf-8")
        actual = repo_meta.expected("Example", self.root, openupm_registered=False)
        self.assertEqual(actual["topics"], ["unity", "upm", "package", "domain"])
        self.assertEqual(actual["homepage"], "")

    def test_registered_openupm_projection_is_authoritative(self):
        self.root.joinpath("package.json").write_text(json.dumps({
            "name": "com.riseon.example",
            "description": "The exact package description owned by the manifest.",
            "keywords": ["openupm", "domain"],
        }), encoding="utf-8")
        actual = repo_meta.expected("Example", self.root, openupm_registered=True)
        self.assertEqual(actual["topics"], ["unity", "upm", "openupm", "package", "domain"])
        self.assertEqual(actual["homepage"], "https://openupm.com/packages/com.riseon.example/")

    def test_mixed_monorepo_links_only_to_a_confirmed_package_and_checks_every_lookup(self):
        names = ["com.riseon.first", "com.riseon.registered", "com.riseon.last"]
        packs = []
        for i, name in enumerate(names):
            folder = self.root / str(i)
            folder.mkdir()
            folder.joinpath("package.json").write_text(json.dumps({
                "name": name, "description": "Example.", "keywords": ["openupm", "domain"]}), encoding="utf-8")
            packs.append({"name": name, "path": str(i)})
        self.root.joinpath("riseon-pack.json").write_text(json.dumps({
            "description": "Example packages.", "packages": packs}), encoding="utf-8")
        with patch.object(repo_meta, "_openupm", side_effect=[False, True, False]) as lookup:
            actual = repo_meta.expected("Example", self.root)
        self.assertEqual([call.args[0] for call in lookup.call_args_list], names)
        self.assertEqual(actual["homepage"], "https://openupm.com/packages/com.riseon.registered/")
        with patch.object(repo_meta, "_openupm", side_effect=[False, True, RuntimeError("outage")]):
            with self.assertRaisesRegex(RuntimeError, "outage"):
                repo_meta.expected("Example", self.root)

    def test_source_precedence_and_invalid_sources_are_identical_in_both_modes(self):
        fallback = {"description": "Role metadata.", "topics": ["unity", "upm", "template"]}
        files = {"package.json": json.loads(self.root.joinpath("package.json").read_text()),
                 "repo-meta.json": fallback}

        def read(_repo, path, ref=None):
            if path not in files:
                raise FileNotFoundError(path)
            return files[path]

        for mode in ("local", "remote"):
            for path, value in files.items():
                self.root.joinpath(path).write_text(json.dumps(value), encoding="utf-8")
            with patch.object(repo_meta, "_gh_json", side_effect=read):
                actual = repo_meta.expected("Example", self.root if mode == "local" else None,
                                            openupm_registered=False)
                self.assertEqual(actual["description"], fallback["description"])
                for invalid in (None, [], "invalid"):
                    with self.subTest(mode=mode, value=invalid):
                        files["riseon-pack.json"] = invalid
                        self.root.joinpath("riseon-pack.json").write_text(json.dumps(invalid), encoding="utf-8")
                        with self.assertRaisesRegex(ValueError, "JSON object"):
                            repo_meta.expected("Example", self.root if mode == "local" else None,
                                               openupm_registered=False)
            files.pop("riseon-pack.json", None)
            self.root.joinpath("riseon-pack.json").unlink(missing_ok=True)

    def test_package_cardinality_selects_description_authority_in_both_modes(self):
        manifest = json.loads(self.root.joinpath("package.json").read_text())
        pack = {"description": "Stale repository summary.", "packages": [
            {"name": manifest["name"], "path": "."}]}
        for mode in ("local", "remote"):
            self.root.joinpath("riseon-pack.json").write_text(json.dumps(pack), encoding="utf-8")
            def read(_repo, path, ref=None):
                return pack if path == "riseon-pack.json" else manifest
            with self.subTest(mode=mode), patch.object(repo_meta, "_gh_json", side_effect=read):
                actual = repo_meta.expected("Example", self.root if mode == "local" else None,
                                            openupm_registered=False)
                self.assertEqual(actual["description"], manifest["description"])
                for invalid in ([], None, [None]):
                    broken = dict(pack, packages=invalid)
                    self.root.joinpath("riseon-pack.json").write_text(json.dumps(broken), encoding="utf-8")
                    with patch.object(repo_meta, "_gh_json", return_value=broken):
                        with self.assertRaisesRegex(ValueError, "non-empty array"):
                            repo_meta.expected("Example", self.root if mode == "local" else None,
                                               openupm_registered=False)

    def test_role_metadata_cannot_claim_registration_without_a_package(self):
        self.root.joinpath("package.json").unlink()
        self.root.joinpath("repo-meta.json").write_text(json.dumps({
            "description": "Role metadata.", "topics": ["unity", "upm", "openupm"]}), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "verified registration"):
            repo_meta.expected("MirrorTemplate", self.root)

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

    def test_monorepo_metadata_sync_may_use_github_about_fallback(self):
        pack = {"schemaVersion": 1, "repository": "riseongamestudio/Example",
                "packages": [{"name": "com.riseon.a", "path": "A"},
                             {"name": "com.riseon.b", "path": "B"}]}
        files = {"riseon-pack.json": pack,
                 "A/package.json": {"name": "com.riseon.a", "description": "A.",
                                    "keywords": ["a"]},
                 "B/package.json": {"name": "com.riseon.b", "description": "B.",
                                    "keywords": ["b"]}}

        def read(_repo, path, ref=None):
            if path not in files:
                raise FileNotFoundError(path)
            return files[path]

        with patch.object(repo_meta, "_gh_json", side_effect=read):
            with self.assertRaisesRegex(ValueError, "riseon-pack.json requires"):
                repo_meta.expected("Example", openupm_registered=False, ref="main")
            actual = repo_meta.expected("Example", openupm_registered=False, ref="main",
                                        description_fallback="Example packages from GitHub About.")
        self.assertEqual(actual["description"], "Example packages from GitHub About.")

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
        template = TEMPLATE_ROOT
        if not (template / ".git").exists():
            self.skipTest("PackageTemplate checkout is not available beside UPM")
        import subprocess
        template_sha = subprocess.check_output(["git", "-C", str(template), "rev-parse", "HEAD"], text=True, env=dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="Never", GIT_ASKPASS=""), timeout=30).strip()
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
        roots = [TEMPLATE_ROOT,
                 Path(__file__).resolve().parents[1]]
        paths = [roots[0] / name for name in ("README.md", "CHANGELOG.md", "CONTRIBUTING.md")]
        paths += [roots[1] / name for name in ("README.md", "CONTRIBUTING.md")]
        for path in paths:
            text = path.read_text(encoding="utf-8-sig")
            self.assertIsNone(validate.VIETNAMESE_MARKS.search(text), str(path))
            self.assertEqual(list(prose_encoding.markdown_lines(text)), [], str(path))


if __name__ == "__main__":
    unittest.main()
