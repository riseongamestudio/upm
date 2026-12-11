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
