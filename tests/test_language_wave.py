"""Regression for accent stripping bypassing the English documentation gate."""
import unittest
from test_tooling import good, codes
from riseon import prose_encoding


class LanguageWaveTests(unittest.TestCase):
    def test_stripped_vietnamese_paragraph_fails_the_real_validator(self):
        files = good()
        files['README.md'] += b'\nNguoi dung khong duoc thay doi cau hinh truoc khi cai hoac go pack.\n'
        self.assertIn('E_LANGUAGE', codes(files))

    def test_ordinary_english_readme_passes_with_code_and_urls(self):
        files = good()
        files['README.md'] += b'\nDevelopers configure the package before importing it.\n'
        files['README.md'] += b'\n`khong` and [documentation](https://example.org/nguoi/hoac)\n'
        files['README.md'] += b'\n```text\ncau hinh duoc truoc\n```\n'
        self.assertNotIn('E_LANGUAGE', codes(files))

    def test_word_boundaries_and_cross_line_phrase(self):
        self.assertEqual(list(prose_encoding.vietnamese_lines('The precursor works beforehand.')), [])
        self.assertEqual(list(prose_encoding.vietnamese_lines('thay doi the settings')), [1])
        self.assertEqual(list(prose_encoding.vietnamese_lines('thay \u0111oi the settings')), [1])

    def test_untranslated_link_labels_and_mixed_english_prose_fail(self):
        for prose in ('Xem [CHANGELOG.md](CHANGELOG.md).', 'MIT, xem [LICENSE.md](LICENSE.md).',
                      'Group di moves without another capture.', '## Trong Canvas',
                      'Utilities cho drawer', 'Fade theo delta unscaled'):
            with self.subTest(prose=prose):
                files = good()
                files['README.md'] += ('\n' + prose + '\n').encode()
                self.assertIn('E_LANGUAGE', codes(files))


if __name__ == '__main__':
    unittest.main()
