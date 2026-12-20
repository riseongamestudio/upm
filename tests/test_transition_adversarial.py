"""Fresh offline cases; prior green cases are intentionally excluded."""
from pathlib import Path
import unittest
from riseon import sandbox

PROJECT = Path.cwd()
PATH = 'Packages/com.riseon.fixture/Editor/Requirements/OdinInspector.cs'
EXPECTED = [{'namespace': 'RiseOn.Fixture', 'paths': [PATH]}]
GOOD = PATH + "(4,8): error CS1029: #error: 'RiseOn.Fixture needs Odin Inspector.'"
PREFIX = '*** Tundra build failed (0.01 seconds), 1 items updated, 1 evaluated'


class AdversarialTests(unittest.TestCase):
    def accepts(self, text):
        return sandbox.no_odin_errors(text, EXPECTED, PROJECT)[0]

    def test_unlocated_metadata_error(self):
        self.assertFalse(self.accepts(GOOD + '\nerror CS0006: Metadata file missing.dll could not be found'))

    def test_csc_driver_error(self):
        self.assertFalse(self.accepts(GOOD + '\nCSC : error CS2001: Source file missing.cs could not be found'))

    def test_hidden_unlocated_after_carriage_return(self):
        self.assertFalse(self.accepts(GOOD + '\rerror CS2012: Cannot open output assembly'))

    def test_unlocated_before_glued_requirement(self):
        self.assertFalse(self.accepts('error CS0006: Missing metadata\n' + PREFIX + GOOD))

    def test_unlocated_appended_to_requirement_message(self):
        self.assertFalse(self.accepts(GOOD + 'error CS0006: Missing metadata'))

    def test_adjacent_diagnostics_both_orders(self):
        bad = 'Assets/Broken.cs(9,2): error CS0246: Missing type'
        for text in (GOOD + bad, bad + GOOD, PREFIX + GOOD + bad, PREFIX + bad + GOOD):
            with self.subTest(text=text):
                self.assertFalse(self.accepts(text))

    def test_prefixed_unexpected_error_separate_line(self):
        for prefix in (PREFIX, 'Total cache size after purge 12, took 00:00:00.123'):
            with self.subTest(prefix=prefix):
                self.assertFalse(self.accepts(GOOD + '\n' + prefix + 'Assets/Broken.cs(2,3): error CS0246: Missing'))

    def test_control_line_separators_retain_unexpected_diagnostic(self):
        for separator in ('\r', '\r\n', '\v', '\f', '\u0085', '\u2028', '\u2029'):
            with self.subTest(separator=repr(separator)):
                self.assertFalse(self.accepts(GOOD + separator + 'Assets/Broken.cs(2,3): error CS0246: Missing'))

    def test_prefix_and_path_controls(self):
        for prefix in ('[Worker0] ', '\x1b[31m', '\x00', '\ufeff', PREFIX + ' ' + PREFIX):
            with self.subTest(prefix=prefix):
                self.assertFalse(self.accepts(GOOD + '\n' + prefix + GOOD))

    def test_null_inside_path_rejected_before_filesystem_lookup(self):
        from unittest.mock import patch
        bad = GOOD.replace('Editor/', 'Editor/\x00')
        with patch.object(sandbox, 'file_identity', wraps=sandbox.file_identity) as identity:
            ok, errors = sandbox.no_odin_errors(GOOD + '\n' + bad, EXPECTED, PROJECT)
        self.assertFalse(ok)
        self.assertEqual(errors, [GOOD, bad])
        self.assertFalse(any('\x00' in str(call.args[0]) for call in identity.call_args_list))

    def test_lexical_path_escape_rejected(self):
        bad = GOOD.replace(PATH, 'Packages/com.riseon.fixture/../other/Editor/Requirements/OdinInspector.cs')
        self.assertFalse(self.accepts(GOOD + '\n' + PREFIX + bad))

    def test_path_alias_and_case_follow_actual_file_identity(self):
        alias = GOOD.replace(PATH, 'Packages/com.riseon.fixture/Editor/./Requirements/OdinInspector.cs')
        self.assertTrue(self.accepts(alias))

    def test_documentation_mention_does_not_become_driver_error(self):
        self.assertTrue(self.accepts(GOOD + '\nDocumentation mentions error CS0246: Missing type'))
