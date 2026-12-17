"""Package-topic projection must be deterministic and preserve source guards."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from riseon import repo_meta


class PackageTopicTests(unittest.TestCase):
    def project(self, files, *, repo="Example", local=False, registered=False):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name, value in files.items():
                target = root / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(json.dumps(value), encoding="utf-8")

            def read(_repo, path, ref=None):
                if path not in files:
                    raise FileNotFoundError(path)
                return files[path]

            with patch.object(repo_meta, "_gh_json", side_effect=read):
                return repo_meta.expected(repo, root if local else None,
                                          openupm_registered=registered, ref="frozen-sha")

    def test_package_is_mandatory_and_does_not_consume_domain_budget(self):
        for local in (False, True):
            for position in (None, 0, 3, 7):
                domains = ["alpha", "beta", "gamma", "delta", "epsilon", "zeta", "seventh"]
                keywords = domains.copy()
                if position is not None:
                    keywords.insert(position, "package")
                    keywords.append("package")
                manifest = {"name": "com.example.fixture", "description": "A package.",
                            "keywords": keywords}
                with self.subTest(local=local, position=position):
                    result = self.project({"package.json": manifest}, local=local)
                    self.assertEqual(result["topics"], ["unity", "upm", "package", *domains[:6]])
                    result = self.project({"package.json": manifest}, local=local, registered=True)
                    self.assertEqual(result["topics"], ["unity", "upm", "openupm", "package", *domains[:6]])

    def test_monorepo_preserves_domain_order_deduplicates_existing_package(self):
        files = {"riseon-pack.json": {"description": "Several packages.", "packages": [
                    {"name": "com.example.a", "path": "A"},
                    {"name": "com.example.b", "path": "B"}]},
                 "A/package.json": {"name": "com.example.a", "description": "A.",
                                    "keywords": ["package", "alpha", "beta"]},
                 "B/package.json": {"name": "com.example.b", "description": "B.",
                                    "keywords": ["beta", "package", "gamma"]}}
        for local in (False, True):
            self.assertEqual(self.project(files, local=local)["topics"],
                             ["unity", "upm", "package", "alpha", "beta", "gamma"])

    def test_explicit_fallback_preserves_mirror_template_registry_and_tool_choices(self):
        cases = [(["package"], ["package"]),
                 (["unity", "upm", "mirror", "firebase"],
                  ["unity", "upm", "firebase", "package"]),
                 (["unity", "upm", "package", "mirror", "template"],
                  ["unity", "upm", "package", "template"]),
                 (["unity", "upm", "package", "template"],
                  ["unity", "upm", "package", "template"]),
                 (["unity", "upm", "template"], ["unity", "upm", "template"]),
                 (["unity", "upm", "upm-registry", "registry"],
                  ["unity", "upm", "upm-registry", "registry"]),
                 (["unity", "upm", "editor-tools"], ["unity", "upm", "editor-tools"])]
        for local in (False, True):
            for topics, expected in cases:
                with self.subTest(local=local, topics=topics):
                    meta = {"description": "Owned metadata.", "topics": topics,
                            "homepage": "https://example.com/owned"}
                    with patch.object(repo_meta, "_openupm", side_effect=AssertionError("lookup")):
                        result = self.project({"repo-meta.json": meta}, local=local)
                    self.assertEqual(result, {**meta, "topics": expected})

    def test_package_keyword_alone_does_not_bypass_domain_keyword_requirement(self):
        for local in (False, True):
            with self.subTest(local=local), self.assertRaisesRegex(ValueError, "keywords are required"):
                self.project({"package.json": {"name": "com.example.fixture", "description": "A.",
                                               "keywords": ["package", "unity", "upm", "openupm"]}},
                             local=local)

    def test_invalid_explicit_metadata_is_not_bypassed_by_valid_package(self):
        for local in (False, True):
            with self.subTest(local=local), self.assertRaisesRegex(ValueError, "lowercase slug"):
                self.project({"repo-meta.json": {"description": "Owned.", "topics": ["unity", "upm", "Mirror"]},
                              "package.json": {"name": "com.example.fixture", "description": "A.",
                                               "keywords": ["domain"]}}, local=local)

    def test_known_mirror_layout_alone_has_no_owned_projection_source(self):
        # Verified read-only upstream layout: all four have mirror.py and
        # tooling-pin.json, but no repo-meta.json or root package manifest.
        for repo in ("FirebaseMirror", "AppsFlyerMirror", "GooglePlayGamesMirror", "MirrorTemplate"):
            for local in (False, True):
                with self.subTest(repo=repo, local=local), self.assertRaises(FileNotFoundError):
                    self.project({"tooling-pin.json": {"revision": 1, "repository": "riseongamestudio/upm"},
                                  "mirror.py": "not executed"}, repo=repo, local=local)


if __name__ == "__main__":
    unittest.main()
