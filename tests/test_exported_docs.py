"""Documentation links and publisher selection share the actual package boundary."""
import json
import unittest

from riseon import release, validate
from test_tooling import good, encoded


class ExportedDocsTests(unittest.TestCase):
    def test_links_use_package_export_and_git_ignore_semantics(self):
        for folder in (".", "Core"):
            prefix = "" if folder == "." else folder + "/"
            files = good(folder)
            files[prefix + "CONTRIBUTING.md"] = b"# Maintainers\n"
            files[prefix + ".gitattributes"] += b"\n/Generator~ export-ignore\n"
            files[prefix + ".npmignore"] = b"docs/*\n!docs/kept.md\n"
            for path in ("Generator~/README.md", "docs/hidden.md", "docs/kept.md"):
                files[prefix + path] = b"# Details\n"
            files[prefix + "README.md"] += b"\n[contribute](CONTRIBUTING.md)\n[generator](Generator~/README.md)\n[hidden](docs/hidden.md)\n[kept](docs/kept.md#details)\n"
            report = validate.validate_files(files, repository="riseongamestudio/Fixture")
            errors = [item.message for item in report.diagnostics if item.code == "E_DOC_LINK"]
            self.assertEqual(len(errors), 3, errors)
            exported = release.package_files(files, folder)
            self.assertNotIn("Generator~/README.md", exported)
            self.assertNotIn("docs/hidden.md", exported)
            self.assertIn("docs/kept.md", exported)
            files[prefix + "README.md"] = files[prefix + "README.md"].replace(
                b"](CONTRIBUTING.md)", b"](https://github.com/riseongamestudio/Fixture/blob/main/CONTRIBUTING.md)")
            self.assertEqual(len([item for item in validate.validate_files(files, repository="riseongamestudio/Fixture").diagnostics
                                  if item.code == "E_DOC_LINK"]), 2)

    def test_language_exceptions_are_used_complete_lines_and_report_locations(self):
        files = good()
        line = "Original product name: Ti\u1ebfng Vi\u1ec7t"
        files["README.md"] += ("\n" + line + "\nOther Ti\u1ebfng Vi\u1ec7t text\n").encode()
        for entry in ("\u1ebf", "Ti\u1ebfng", "Original product", "Unused complete exception"):
            manifest = json.loads(files["package.json"])
            manifest["languageExceptions"] = [entry]
            files["package.json"] = encoded(manifest)
            report = validate.validate_files(files, repository="riseongamestudio/Fixture")
            self.assertIn("E_LANGUAGE_EXCEPTION", [item.code for item in report.diagnostics])
            self.assertEqual(len([item for item in report.diagnostics if item.code == "E_LANGUAGE"]), 2)
        manifest["languageExceptions"] = [line]
        files["package.json"] = encoded(manifest)
        report = validate.validate_files(files, repository="riseongamestudio/Fixture")
        self.assertNotIn("E_LANGUAGE_EXCEPTION", [item.code for item in report.diagnostics])
        applied = [item for item in report.diagnostics if item.code == "R_LANGUAGE_EXCEPTION"]
        self.assertEqual([(item.path, item.line) for item in applied], [("README.md", files["README.md"].decode().splitlines().index(line) + 1)])
        self.assertEqual(len([item for item in report.diagnostics if item.code == "E_LANGUAGE"]), 1)
