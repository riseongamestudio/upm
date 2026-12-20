import unittest
from tools.riseon import markdown_structure


class MarkdownStructureTests(unittest.TestCase):
    def test_canonical_sections_require_content_beyond_subheadings(self):
        for body in ("  \n", "### Nested\n\n<!-- comment -->\n"):
            with self.subTest(body=body):
                self.assertTrue(markdown_structure.errors("## Requirements\n" + body + "## Overview\nText."))
        self.assertEqual(markdown_structure.errors("## Requirements\n### Nested\nText.\n"), [])

    def test_toc_uses_commonmark_links_and_github_heading_order(self):
        good = "## Contents\n- [Overview][o]\n- [Requirements](#requirements)\n\n[o]: #overview\n\n## Overview\nText.\n## Requirements\nText.\n"
        self.assertEqual(markdown_structure.errors(good), [])
        for bad in (good.replace("#overview\n", "#absent\n"),
                    good.replace("- [Overview][o]\n- [Requirements](#requirements)", "- [Requirements](#requirements)\n- [Overview][o]")):
            self.assertTrue(markdown_structure.errors(bad))

    def test_dependency_tables_and_lists_belong_to_requirements(self):
        for body in ("- `com.riseon.utils` 6.0\n", "| Package | Version |\n|---|---|\n| `com.riseon.utils` | 6.0 |\n"):
            self.assertEqual(markdown_structure.errors("## Requirements\n" + body), [])
            for section in ("Components", "Installation"):
                self.assertTrue(markdown_structure.errors("## " + section + "\n" + body))
        self.assertEqual(markdown_structure.errors('## Installation\n```json\n{"com.riseon.utils": "6.0"}\n```\n'), [])

    def test_launcher_type_in_numbered_quick_start_is_not_a_dependency(self):
        self.assertEqual(markdown_structure.errors(
            "## Quick start\n1. The default Android launcher is "
            "`com.google.firebase.MessagingUnityPlayerActivity`.\n"), [])

    def test_complete_package_identifiers_in_inline_content_are_dependencies(self):
        for value in ("com.riseon.utils", "com.vendor.my-package", "com.vendor.my_package",
                      "`com.vendor.my-package`", "**com.vendor.my-package**",
                      "[com.vendor.my-package](https://example.org)",
                      "[`com.vendor.my-package`][package]",
                      "Install (com.vendor.my-package)."):
            for body in ("- " + value, "| Package |\n|---|\n| " + value + " |"):
                with self.subTest(body=body):
                    document = body + "\n\n[package]: https://example.org\n"
                    errors = markdown_structure.errors("## Installation\n" + document)
                    self.assertTrue(any("Package dependency" in message for _, message in errors))
                    self.assertEqual(markdown_structure.errors("## Requirements\n" + document), [])

    def test_package_prefixes_in_types_urls_and_code_are_not_dependencies(self):
        for value in ("com.google.firebase.MessagingUnityPlayerActivity",
                      "`com.google.firebase.MessagingUnityPlayerActivity`",
                      "https://com.vendor.package/path", "<https://com.vendor.package>",
                      "`https://com.vendor.package`", "[documentation](https://com.vendor.package)",
                      "`Load(com.vendor.package)`", '`{"com.vendor.package": "1.0"}`',
                      "`com.vendor.package()`", "com.vendor.package()",
                      "xcom.vendor.package", "com.vendor.packageSuffix", "com.vendor.package..broken",
                      ".com.vendor.package", "com.vendor.package/Runtime", "com.vendor.package+suffix",
                      "com.vendor.package@1.0", "com.vendor.package:member",
                      "The launcher type is com.google.firebase.MessagingUnityPlayerActivity."):
            with self.subTest(value=value):
                self.assertEqual(markdown_structure.errors("## Quick start\n- " + value + "\n"), [])


class MarkdownPackageBoundaryTests(unittest.TestCase):
    def test_visible_identifiers_cross_formatting_and_link_boundaries(self):
        for value in ("com.**vendor**.package", "com.vendor.**package**",
                      "com.[vendor](https://example.org).package",
                      "`com.vendor`.package", "`com.`**vendor**.package"):
            for body in ("- " + value, "| Package |\n|---|\n| " + value + " |"):
                with self.subTest(body=body):
                    errors = markdown_structure.errors("## Quick start\n" + body + "\n")
                    self.assertTrue(any("Package dependency" in message for _, message in errors))
                    self.assertEqual(markdown_structure.errors("## Requirements\n" + body + "\n"), [])

    def test_visible_type_and_expression_boundaries_prevent_prefix_matches(self):
        for value in ("**com.vendor.package**Suffix",
                      "com.google.firebase.**MessagingUnityPlayerActivity**",
                      "`com.google.firebase`.MessagingUnityPlayerActivity",
                      "[com.google.firebase](https://example.org).MessagingUnityPlayerActivity",
                      "https://**com.vendor.package**/docs",
                      "`Load( com.vendor.package )`", '`"com.vendor.package"`',
                      "`com.vendor.package.`", "[docs](https://com.vendor.package)"):
            for body in ("- " + value, "| Setup |\n|---|\n| " + value + " |"):
                with self.subTest(body=body):
                    self.assertEqual(markdown_structure.errors("## Quick start\n" + body + "\n"), [])
