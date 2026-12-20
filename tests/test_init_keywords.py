"""Init must project an actual package domain instead of skeleton labels."""
import argparse
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from riseon import init_pack, repo_meta
from test_tooling import good


class InitKeywordTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "GeneratedPack"
        self.skeleton = {}
        for path, data in good().items():
            target = path.replace("RiseOn.Fixture", "RiseOn.PackageName")
            if target in init_pack.FILES:
                self.skeleton[target] = data.replace(b"com.riseon.fixture", b"com.riseon.packagename").replace(b"Fixture", b"PackageName")
        self.skeleton[".gitignore"] = b".riseon-state/\n.riseon-cache/\n"
        self.manifest = json.loads(self.skeleton["package.json"])
        self.manifest.update(keywords=["template", "package"], author={"name": "Original author"},
                             dependencies={"com.vendor.module": "1.2.3"}, custom={"keep": True})

    def args(self, **changes):
        values = dict(root=self.root, repo="riseongamestudio/GeneratedPack", package="com.riseon.widget",
                      namespace="RiseOn.Widget", path=".", version="1.0.0", description="Widget tools for developers",
                      display_name=None, template_root=Path("template"), template_sha="a" * 40,
                      tooling_sha="b" * 40, normalize_template=False, add_package=False, dry_run=False)
        values.update(changes)
        return argparse.Namespace(**values)

    def build(self, **changes):
        self.skeleton["package.json"] = json.dumps(self.manifest).encode()
        with patch.object(init_pack, "read_ref", return_value=self.skeleton):
            _, output, _ = init_pack.build(self.args(**changes))
        return json.loads(output["package.json"])

    def test_nested_and_reserved_names_always_supply_a_usable_domain(self):
        cases = [("RiseOn.Widget.Network", "com.riseon.widget.network", "widget-network"),
                 ("RiseOn._Widget.__Network_", "com.riseon.widget", "widget-network"),
                 ("RiseOn.Package", "com.riseon.widget.network", "widget-network"),
                 ("RiseOn.Upm", "com.riseon.widget", "widget"),
                 ("RiseOn.Unity", "com.riseon.widget", "widget"),
                 ("RiseOn.Openupm", "com.riseon.widget", "widget"),
                 ("RiseOn.Template", "com.riseon.widget", "widget"),
                 ("RiseOn.PackageName", "com.riseon.widget", "widget"),
                 ("RiseOn._", "com.riseon.widget", "widget"),
                 ("RiseOn.Package", "com.riseon.package", "riseon-package")]
        for namespace, package, domain in cases:
            with self.subTest(namespace=namespace, package=package):
                manifest = self.build(namespace=namespace, package=package)
                self.assertEqual(manifest["keywords"], ["package", domain])
                self.assertEqual(repo_meta._keywords([manifest], "GeneratedPack"), [domain])

    def test_preserves_owned_domain_keywords_and_other_metadata(self):
        self.manifest["keywords"] = ["unity", "network", "runtime", "package", "template", "packagename"]
        manifest = self.build()
        self.assertEqual(manifest["keywords"], ["unity", "network", "runtime", "package"])
        for key in ("author", "dependencies", "custom", "unity"):
            self.assertEqual(manifest[key], self.manifest[key])

    def test_missing_empty_reserved_or_junk_keywords_get_a_domain(self):
        for keywords in (None, [], ["unity", "upm", "openupm", "package"],
                         ["template", "packagename", "owner/repo", "RiseOn.Widget", 7]):
            with self.subTest(keywords=keywords):
                self.manifest.pop("keywords", None)
                if keywords is not None:
                    self.manifest["keywords"] = keywords
                manifest = self.build(namespace="RiseOn.Widget.Network")
                self.assertEqual(repo_meta._keywords([manifest], "GeneratedPack"), ["widget-network"])
                self.assertTrue(all("/" not in key and "." not in key and key not in
                                    ("template", "packagename") for key in manifest["keywords"]))

    def test_init_and_idempotent_apply_project_the_same_actual_package(self):
        self.skeleton["package.json"] = json.dumps(self.manifest).encode()
        args = self.args(namespace="RiseOn.Widget.Network", apply=True)
        with patch.object(init_pack, "read_ref", return_value=self.skeleton), \
             patch.object(repo_meta, "_openupm", return_value=False), \
             patch.object(repo_meta, "_run", return_value=json.dumps({"full_name": args.repo, "is_template": False})), \
             patch.object(repo_meta, "_set") as setter:
            first = init_pack.initialize(args)
            before = {path.relative_to(self.root).as_posix(): path.read_bytes()
                      for path in self.root.rglob("*") if path.is_file()}
            second = init_pack.initialize(args)
            after = {path.relative_to(self.root).as_posix(): path.read_bytes()
                     for path in self.root.rglob("*") if path.is_file()}
        self.assertEqual(first["state"], "COMPLETE")
        self.assertEqual(second["state"], "ALREADY_INITIALIZED")
        self.assertEqual(before, after)
        self.assertEqual(first["repoMeta"], second["repoMeta"])
        self.assertEqual(first["repoMeta"]["topics"], ["unity", "upm", "package", "widget-network"])
        self.assertEqual(setter.call_count, 2)
        self.assertEqual(setter.call_args_list[0], setter.call_args_list[1])

    def test_apply_never_writes_template_or_unverified_target_even_on_retry(self):
        self.skeleton["package.json"] = json.dumps(self.manifest).encode()
        args = self.args(apply=True)
        for data in ({"is_template": True}, {}, {"is_template": None}, {"is_template": 0},
                     {"full_name": "riseongamestudio/Other", "is_template": False}):
            response = json.dumps({"full_name": args.repo, **data})
            with self.subTest(data=data), patch.object(init_pack, "read_ref", return_value=self.skeleton), \
                 patch.object(repo_meta, "_run", return_value=response) as read, \
                 patch.object(repo_meta, "_set") as setter:
                with self.assertRaisesRegex(init_pack.ReleaseError, "E_INIT_REPO_META"):
                    init_pack.initialize(args)
                read.assert_called_once_with("gh", "api", "repos/" + args.repo)
                setter.assert_not_called()



if __name__ == "__main__":
    unittest.main()
