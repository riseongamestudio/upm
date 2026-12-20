"""Portable regression using exact retained native compiler excerpts."""
from pathlib import Path
import unittest

from riseon import compiler_log, sandbox

PROJECT = Path.cwd()
RUN = Path(__file__).parent / 'fixtures'
PREFIX = '*** Tundra build failed (12.83 seconds), 522 items updated, 535 evaluated'


class TundraTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.expected = [{'namespace': namespace, 'paths': ['Library/PackageCache/' + package + '/Editor/Requirements/OdinInspector.cs']} for namespace, package in [('RiseOn.Transition', 'com.riseon.transition@a6ed25375d84'), ('RiseOn.Core.LitMotion', 'com.riseon.core.litmotion@929b5bb856fb'), ('RiseOn.Serialization', 'com.riseon.serialization@edd4c17ea113'), ('RiseOn.Core', 'com.riseon.core@b14048f2670a')]]
        cls.stdout = (RUN / 'unity-tundra-stdout.txt').read_text(encoding='utf-8')
        cls.aggregate = (RUN / 'unity-tundra-compiler.txt').read_text(encoding='utf-8')
        cls.lines = compiler_log.errors(cls.stdout)
        cls.line = cls.lines[0]

    def accepts(self, text, expected=None):
        return sandbox.no_odin_errors(text, self.expected if expected is None else expected, PROJECT)[0]

    def test_actual_aggregate_log(self):
        self.assertTrue(self.accepts(self.aggregate))
        self.assertEqual(len(compiler_log.errors(self.aggregate)), 4)

    def test_original_compiler_stdout_stays_green(self):
        self.assertTrue(self.accepts(self.stdout))
        self.assertEqual(len(self.lines), 4)

    def test_recorded_glued_diagnostic_is_normalized_exactly(self):
        raw = next(line for line in self.aggregate.splitlines() if line.startswith(PREFIX))
        self.assertEqual(compiler_log.errors(raw), [self.line])

    def test_summary_and_diagnostic_separated_by_newline(self):
        self.assertEqual(compiler_log.errors(PREFIX + '\n' + self.line), [self.line])

    def test_supported_path_spellings(self):
        for path in ['Library/PackageCache/p/Editor/Requirements/OdinInspector.cs',
                     'Packages/com.riseon.fixture/Editor/Requirements/OdinInspector.cs',
                     'LocalPackages/p/Editor/Requirements/OdinInspector.cs',
                     'Assets/Editor/Requirements/OdinInspector.cs',
                     'D:/project with spaces/Editor/Requirements/OdinInspector.cs',
                     '/project with spaces/Editor/Requirements/OdinInspector.cs',
                     r'Library\PackageCache\p\Editor\Requirements\OdinInspector.cs']:
            with self.subTest(path=path):
                diagnostic = path + '(4,8): error CS1029: RiseOn.Fixture needs Odin Inspector'
                expected = [{'namespace': 'RiseOn.Fixture', 'paths': [path]}]
                self.assertTrue(self.accepts(PREFIX + diagnostic, expected))
                self.assertEqual(compiler_log.errors(PREFIX + diagnostic), [diagnostic])

    def test_other_codes_remain_visible_and_rejected(self):
        for code in ['CS0246', 'CS1002', 'CS0006']:
            with self.subTest(code=code):
                extra = self.line.replace('CS1029', code)
                self.assertIn(extra, compiler_log.errors(PREFIX + extra))
                self.assertFalse(self.accepts(self.stdout + '\n' + PREFIX + extra))

    def test_unrelated_and_unknown_sources_rejected(self):
        for path in ['Assets/Broken.cs', 'Unknown/OdinInspector.cs',
                     'Library/PackageCache/unexpected/Editor/Requirements/OdinInspector.cs',
                     'Packages/com.riseon.unknown/Editor/Requirements/OdinInspector.cs']:
            with self.subTest(path=path):
                extra = path + self.line[self.line.index('(4,8)'):]
                self.assertFalse(self.accepts(self.stdout + '\n' + PREFIX + extra))

    def test_namespace_and_message_mutations_rejected(self):
        for extra in [self.line.replace('RiseOn.Transition', 'RiseOn.Other'),
                      self.line.replace('needs Odin Inspector', 'unexpected compile failure'),
                      self.line.replace('CS1029', 'CS0246')]:
            with self.subTest(extra=extra):
                self.assertFalse(self.accepts(self.stdout + '\n' + PREFIX + extra))

    def test_missing_expected_requirement_rejected(self):
        self.assertFalse(self.accepts('\n'.join(self.lines[1:])))
        self.assertFalse(self.accepts(PREFIX + self.line))
        self.assertFalse(self.accepts(self.stdout, self.expected + [{'namespace': 'RiseOn.Missing', 'paths': []}]))

    def test_unknown_or_malicious_prefixes_are_not_stripped(self):
        for prefix in ['Untrusted: ' + PREFIX, PREFIX + 'injected ',
                       PREFIX.replace('failed', 'succeeded'),
                       PREFIX.replace('12.83', 'NaN'),
                       PREFIX.replace('522', '-1'),
                       PREFIX.replace('535', 'unknown'),
                       PREFIX.replace('seconds', 'seconds; execute payload'),
                       PREFIX.replace('*** ', ''),
                       PREFIX + PREFIX]:
            with self.subTest(prefix=prefix):
                self.assertFalse(self.accepts(self.stdout + '\n' + prefix + self.line))

    def test_error_text_in_summary_is_not_erased(self):
        prefix = PREFIX.replace('12.83', 'Assets/evil.cs(1,1): error CS0246: payload')
        self.assertFalse(self.accepts(self.stdout + '\n' + prefix + self.line))

    def test_summary_alone_is_not_a_diagnostic(self):
        self.assertEqual(compiler_log.errors(PREFIX), [])
        self.assertFalse(self.accepts(PREFIX))
        self.assertFalse(self.accepts(''))
        self.assertFalse(self.accepts(self.stdout, []))

    def test_normalization_does_not_rewrite_diagnostic_message(self):
        line = self.line + ' ' + PREFIX
        self.assertEqual(compiler_log.errors(PREFIX + line), [line])

    def test_standalone_unexpected_error_after_summary_rejected(self):
        extra = 'Assets/Broken.cs(1,1): error CS0246: Missing type'
        self.assertFalse(self.accepts(self.stdout + '\n' + PREFIX + '\n' + extra))


if __name__ == '__main__':
    unittest.main()
