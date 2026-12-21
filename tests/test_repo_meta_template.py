"""Exercise GitHub template discovery and both CLI modes without network I/O."""
import argparse
import base64
import contextlib
import copy
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from riseon import repo_meta


class TemplateTopicTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.item = {"name": "OrdinaryName", "isPrivate": False, "isArchived": False,
                     "isTemplate": True, "defaultBranchRef": {"name": "trunk"},
                     "description": "Owned metadata.", "homepageUrl": "",
                     "repositoryTopics": []}
        self.files = {}
        self.calls = []

    def run_cli(self, mode, *, local=False, registered=False):
        parser = argparse.ArgumentParser()
        repo_meta.add_commands(parser.add_subparsers(dest="command", required=True))
        arguments = ["repo-meta", mode, "--repo", self.item["name"]]
        if local:
            arguments += ["--local", "--root", str(self.root)]
            for name, value in self.files.items():
                target = self.root / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(json.dumps(value), encoding="utf-8")

        def gh(*args, **kwargs):
            self.calls.append((args, kwargs))
            if args[:3] == ("gh", "repo", "list"):
                # Exercise the production discovery function, not a _repo_list stub.
                self.assertIn("isTemplate", args[args.index("--json") + 1].split(","))
                return json.dumps([self.item])
            if args[:3] == ("gh", "repo", "edit"):
                self.item["description"] = args[args.index("--description") + 1]
                self.item["homepageUrl"] = args[args.index("--homepage") + 1]
                return ""
            if args[:4] == ("gh", "api", "--method", "PUT"):
                self.assertEqual(args[4], f"repos/{repo_meta.OWNER}/{self.item['name']}/topics")
                self.item["repositoryTopics"] = [
                    {"name": topic} for topic in json.loads(kwargs["input"])["names"]]
                return "{}"
            if args[:2] == ("gh", "api"):
                self.assertFalse(local, "local mode must not read remote contents")
                prefix = f"repos/{repo_meta.OWNER}/{self.item['name']}/contents/"
                self.assertTrue(args[2].startswith(prefix), args)
                path, ref = args[2][len(prefix):].split("?ref=")
                self.assertEqual(ref, "trunk")
                if path not in self.files:
                    raise FileNotFoundError(path)
                return json.dumps({"encoding": "base64", "content": base64.b64encode(
                    json.dumps(self.files[path]).encode()).decode()})
            self.fail(f"Unexpected gh command: {args}")

        output = io.StringIO()
        with patch.object(repo_meta, "_run", side_effect=gh), \
             patch.object(repo_meta, "_openupm", return_value=registered), \
             contextlib.redirect_stdout(output):
            args = parser.parse_args(arguments)
            code = args.func(args)
        return code, json.loads(output.getvalue())

    def writes(self):
        return [args for args, _ in self.calls if args[:3] == ("gh", "repo", "edit")
                or args[:4] == ("gh", "api", "--method", "PUT")]

    def test_template_check_apply_and_second_apply_cover_all_sources(self):
        manifest = {"name": "com.example.fixture", "description": "Owned metadata.",
                    "keywords": ["domain", "project", "template", "package"]}
        sources = [
            ({"package.json": manifest}, ["unity", "upm", "domain", "template"], ""),
            ({"riseon-pack.json": {"packages": [{"name": manifest["name"], "path": "Core"}]},
              "Core/package.json": manifest}, ["unity", "upm", "domain", "template"], ""),
            ({"repo-meta.json": {"description": "Owned metadata.",
                                  "topics": ["unity", "upm", "mirror", "template", "project", "domain"],
                                  "homepage": "https://example.com/owned"}},
             ["unity", "upm", "template", "domain"], "https://example.com/owned"),
            ({"repo-meta.json": {"description": "Owned metadata.",
                                  "topics": ["unity", "upm", "package", "project", "domain"]}},
             ["unity", "upm", "domain"], ""),
        ]
        for local in (False, True):
            for files, topics, homepage in sources:
                with self.subTest(local=local, files=list(files)):
                    # Reset local files as well as the simulated GitHub state.
                    with tempfile.TemporaryDirectory(dir=self.root) as folder:
                        original = self.root
                        self.root = Path(folder)
                        try:
                            self.files = copy.deepcopy(files)
                            self.calls.clear()
                            self.item.update(description="Owned metadata.", homepageUrl=homepage,
                                             repositoryTopics=[{"name": t} for t in topics + ["package", "project"]])
                            code, report = self.run_cli("--check", local=local)
                            self.assertEqual(code, 3)
                            self.assertFalse(report["ok"])
                            self.assertTrue(report["rows"][0]["drift"])
                            self.assertFalse(self.writes())
                            code, report = self.run_cli("--apply", local=local)
                            self.assertEqual(code, 0)
                            self.assertEqual(report["rows"][0]["topics"], [])
                            self.assertEqual(report["rows"][0]["homepage"], homepage)
                            self.assertEqual(report["rows"][0]["description"], "Owned metadata.")
                            self.assertEqual(len(self.writes()), 2)
                            count = len(self.writes())
                            for mode in ("--check", "--apply"):
                                code, report = self.run_cli(mode, local=local)
                                self.assertEqual(code, 0)
                                self.assertFalse(report["rows"][0]["drift"])
                                self.assertEqual(len(self.writes()), count)
                        finally:
                            self.root = original

    def test_template_keeps_verified_homepage_without_emitting_topics(self):
        self.files = {"package.json": {"name": "com.example.fixture", "description": "Owned metadata.",
                                       "keywords": ["template", "domain", "project"]}}
        code, report = self.run_cli("--apply", registered=True)
        self.assertEqual(code, 0)
        self.assertEqual(report["rows"][0]["topics"], [])
        self.assertEqual(report["rows"][0]["homepage"], "https://openupm.com/packages/com.example.fixture/")

    def test_untagged_template_stays_untagged_without_writes(self):
        self.files = {"repo-meta.json": {"description": "Owned metadata.",
                                         "topics": ["template", "unity", "upm"]}}
        for mode in ("--check", "--apply"):
            code, report = self.run_cli(mode)
            self.assertEqual(code, 0)
            self.assertEqual(report["rows"][0]["topics"], [])
            self.assertFalse(self.writes())

    def test_missing_null_and_non_boolean_status_fail_without_content_reads_or_writes(self):
        for local in (False, True):
            for mode in ("--check", "--apply"):
                for value in (None, "false", "true", 0, 1, "missing"):
                    with self.subTest(local=local, mode=mode, value=value):
                        self.calls.clear()
                        if value == "missing":
                            self.item.pop("isTemplate", None)
                        else:
                            self.item["isTemplate"] = value
                        code, report = self.run_cli(mode, local=local)
                        self.assertEqual(code, 3)
                        self.assertFalse(report["ok"])
                        self.assertEqual(report["rows"], [])
                        self.assertIn("isTemplate must be a boolean", report["errors"][0])
                        self.assertEqual(len(self.calls), 1)

    def test_real_package_and_mirror_are_not_classified_by_name_or_keywords(self):
        self.item.update(name="PackageTemplate", isTemplate=False)
        for files, expected in (
            ({"package.json": {"name": "com.example.template", "description": "Owned metadata.",
                               "keywords": ["template", "domain"]}},
             ["domain", "package", "template", "unity", "upm"]),
            ({"repo-meta.json": {"description": "Owned metadata.",
                                  "topics": ["unity", "upm", "template", "mirror", "domain"]}},
             ["domain", "package", "template", "unity", "upm"]),
        ):
            with self.subTest(files=list(files)):
                self.files = files
                self.calls.clear()
                self.item["repositoryTopics"] = []
                code, report = self.run_cli("--apply")
                self.assertEqual(code, 0)
                self.assertEqual(report["rows"][0]["topics"], expected)
                code, report = self.run_cli("--check")
                self.assertEqual(code, 0)
                self.assertFalse(report["rows"][0]["drift"])

    def test_template_does_not_bypass_owned_metadata_or_registration_guards(self):
        cases = [({}, "missing package.json"),
                 ({"repo-meta.json": {"description": "Owned metadata.",
                                       "topics": ["unity", "upm", "openupm", "package"]}},
                  "verified registration"),
                 ({"repo-meta.json": {"description": "Owned metadata.",
                                       "topics": ["unity", "upm", "Invalid"]}}, "lowercase slug"),
                 ({"package.json": {"name": "com.example.fixture", "description": "Owned metadata.",
                                    "keywords": ["package", "unity", "upm", "openupm"]}}, "keywords are required")]
        for files, error in cases:
            with self.subTest(error=error):
                self.calls.clear()
                self.files = files
                code, report = self.run_cli("--apply")
                self.assertEqual(code, 3)
                self.assertIn(error, report["errors"][0])
                self.assertFalse(self.writes())


if __name__ == "__main__":
    unittest.main()
