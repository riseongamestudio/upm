import unittest

from riseon.validate import Report, _readme_dependencies

START, END = "<!-- riseon:self-install -->", "<!-- /riseon:self-install -->"
MANIFEST = {"dependencies": {"com.riseon.core": "8.0.0", "com.cysharp.unitask": "2.5.11",
                             "com.unity.ugui": "2.7.0"}}


def block(*scopes):
    listed = ", ".join('"%s"' % scope for scope in scopes)
    return START + '\n{"scopedRegistries": [{"scopes": [%s]}], "dependencies": {"com.riseon.x": "1.0.0"}}\n' % listed + END + "\n"


def check(text):
    report = Report("memory")
    _readme_dependencies(text, MANIFEST, "README.md", report)
    return [(d.code, d.line) for d in report.diagnostics]


class ReadmeDependencyTests(unittest.TestCase):
    def test_complete_block_and_names_without_versions_pass(self):
        text = block("com.riseon", "com.cysharp") + "| `com.riseon.core` | Automatic |\nUnity 6000.7.0f1, Odin 4.1\n"
        self.assertEqual([], check(text))

    def test_every_non_unity_dependency_needs_a_scope(self):
        self.assertEqual([("E_SELF_INSTALL", 1)], check(block("com.riseon")))
        self.assertEqual([("E_SELF_INSTALL", 1)], check(START + '\n"com.riseon.x": "1.0.0"\n' + END))

    def test_dependency_versions_outside_the_block_fail(self):
        for line in ("| `com.riseon.core` | 8.0.0 |", "[`com.riseon.core`](https://x/README.md) 8.0.13 is used",
                     "`com.unity.ugui` 2.7.0", "Install `com.riseon.debug` in `[5.0.0,6.0.0)`",
                     '{"com.riseon.other": "3.0.4"}', "com.cysharp.unitask@2.5.11", "com.riseon.scene 4.x"):
            with self.subTest(line=line):
                self.assertEqual([("E_DEP_VERSION", 4)], check(block("com.riseon", "com.cysharp") + line))

    def test_local_paths_and_tag_names_are_not_versions(self):
        text = block("com.riseon", "com.cysharp") + '"com.riseon.core": "file:D:/Core"\nTags: `com.riseon.core/1.0.0`\n'
        self.assertEqual([], check(text))


if __name__ == "__main__":
    unittest.main()
