import contextlib
import io
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from riseon import repo_meta as m


class PolicyTests(unittest.TestCase):
    def explicit(self, topics, *, template=False):
        files = {"repo-meta.json": {"description": "Owned mirror.", "topics": topics}}
        def read(repo, path, ref=None):
            if path not in files:
                raise FileNotFoundError(path)
            return files[path]
        with patch.object(m, "_gh_json", side_effect=read), patch.object(m, "_openupm", side_effect=AssertionError("network")):
            return m.expected("OrdinaryName", is_template=template)["topics"]

    def test_legacy_mirror_converts_without_emitting_mirror(self):
        self.assertEqual(self.explicit(["unity", "upm", "mirror", "firebase"]),
                         ["unity", "upm", "firebase", "package"])

    def test_current_real_mirror_preserves_other_topics(self):
        self.assertEqual(self.explicit(["firebase", "mirror", "package", "unity", "upm"]),
                         ["firebase", "package", "unity", "upm"])

    def test_apple_package_only_is_valid_and_stays_package_only(self):
        self.assertEqual(self.explicit(["package"]), ["package"])

    def test_templates_never_emit_package_project_or_mirror(self):
        self.assertEqual(self.explicit(["unity", "upm", "package", "project", "mirror", "template"], template=True),
                         ["unity", "upm", "template"])

    def test_generic_registry_keeps_its_topics(self):
        self.assertEqual(self.explicit(["unity", "upm", "registry"]), ["unity", "upm", "registry"])

    def test_manifest_mirror_keyword_does_not_emit_topic_or_consume_domain_budget(self):
        manifest = {"name": "com.example.a", "description": "Package.",
                    "keywords": ["mirror", "one", "two", "three", "four", "five", "six"]}
        with patch.object(m, "_local_manifest", return_value=(None, [manifest])):
            self.assertEqual(m.expected("Example", openupm_registered=False)["topics"],
                             ["unity", "upm", "package", "one", "two", "three", "four", "five", "six"])

    def test_metadata_validation_stays_strict(self):
        for topics in (["Mirror"], ["domain"], ["package", "openupm"]):
            with self.subTest(topics=topics), self.assertRaises(ValueError):
                self.explicit(topics)

    def test_unknown_template_status_is_not_silently_classified(self):
        with self.assertRaisesRegex(ValueError, "isTemplate must be a boolean"):
            m.expected("Example", is_template=None)

    def test_actual_cli_check_apply_and_second_apply(self):
        item = {"name": "Example", "isPrivate": False, "isArchived": False,
                "isTemplate": False, "description": "Owned mirror.", "homepageUrl": "",
                "repositoryTopics": ["firebase", "mirror", "package", "unity", "upm"]}
        files = {"repo-meta.json": {"description": "Owned mirror.",
                                    "topics": ["firebase", "mirror", "package", "unity", "upm"]}}
        writes = []
        def read(repo, path, ref=None):
            if path not in files:
                raise FileNotFoundError(path)
            return files[path]
        def write(repo, meta):
            writes.append(meta)
            item.update(description=meta["description"], homepageUrl=meta["homepage"], repositoryTopics=meta["topics"])
        args = SimpleNamespace(mode="check", repo=None, local=False)
        with patch.object(m, "_repo_list", return_value=[item]), patch.object(m, "_gh_json", side_effect=read), \
             patch.object(m, "_set", side_effect=write), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(m.execute(args), 3)
            self.assertFalse(writes)
            args.mode = "apply"
            self.assertEqual(m.execute(args), 0)
            self.assertEqual(len(writes), 1)
            self.assertNotIn("mirror", item["repositoryTopics"])
            self.assertIn("package", item["repositoryTopics"])
            self.assertEqual(m.execute(args), 0)
            self.assertEqual(len(writes), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
