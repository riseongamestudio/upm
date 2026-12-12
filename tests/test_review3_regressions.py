"""Markdown regressions from G01 review round 3, using tgz and release CLI."""
from pathlib import Path
import tempfile
import unittest

from test_tooling import good
from test_review2_regressions import release


class MarkdownReleaseRegressions(unittest.TestCase):
    def test_rejects_vietnamese_heading_in_old_changelog_section(self):
        files = good()
        files["CHANGELOG.md"] += "\n## [0.9.0] - 2025-01-01\n\n### Thêm\n\n- Legacy entry.\n".encode()
        with tempfile.TemporaryDirectory() as folder:
            status, report, _ = release(files, Path(folder))
        self.assertEqual(status, 3)
        errors = [d for d in report["diagnostics"] if d["code"] == "E_LANGUAGE"]
        self.assertEqual([(d["path"], d["line"]) for d in errors],
                         [("CHANGELOG.md", files["CHANGELOG.md"].decode().splitlines().index("### Thêm") + 1)])

    def test_rejects_lossy_prose_and_csharp_comments(self):
        files = good()
        files["README.md"] += (
            "\nN\u1ed9i dung b? h\u1ecfng: ti?ng Vi\u1ec7t.\n\n"
            "URL https://example.com/a?b=c and `x?y`.\n\n"
            "> ```text\n> a?b\n> ```\n"
        ).encode("utf-8")
        source = next(path for path in files if path.endswith(".cs"))
        files[source] += (
            "\r\n// V\u0103n b\u1ea3n h?ng.\r\n"
            "// ```csharp\r\n// a?b\r\n// ```\r\n"
            "// `a?b` https://example.com/a?b=c\r\n"
            'class QuestionText { string value = @"// x?y"; }'
        ).encode("utf-8")
        with tempfile.TemporaryDirectory() as folder:
            status, report, _ = release(files, Path(folder))
        self.assertEqual(status, 3)
        errors = [d for d in report["diagnostics"] if d["code"] == "E_LOSSY_TEXT"]
        self.assertEqual({(d["path"], d["line"]) for d in errors}, {
            ("README.md", files["README.md"].decode().splitlines().index("N\u1ed9i dung b? h\u1ecfng: ti?ng Vi\u1ec7t.") + 1),
            (source, files[source].decode().splitlines().index("// V\u0103n b\u1ea3n h?ng.") + 1),
        })

    def check_doc(self, snippet, missing=(), path='README.md', crlf=False):
        files = good()
        if path != 'README.md':
            files[path] = b''
            files[path + '.meta'] = b'guid: 123456789012345678901234567890ab\n'
        files[path] += ('\n' + snippet).encode()
        if crlf:
            files[path] = files[path].replace(b'\n', b'\r\n')
        with tempfile.TemporaryDirectory() as folder:
            status, report, annotations = release(files, Path(folder))
        self.assertEqual(status, 3 if missing else 0, report['diagnostics'])
        self.assertEqual(report['ok'], not bool(missing))
        errors = [d for d in report['diagnostics'] if d['code'] == 'E_DOC_LINK']
        self.assertEqual(len(errors), len(missing), errors)
        lines = files[path].decode().splitlines()
        for error, literal in zip(errors, missing):
            self.assertEqual(error['path'], path)
            self.assertEqual(error['line'], lines.index(literal) + 1)
            self.assertIn('E_DOC_LINK', annotations)

    def test_r3_01_inline_code_heading_text(self):
        cases = [('foo`bar`', 'foobar', 'foo-bar'),
                 ('foo``bar``baz', 'foobarbaz', 'foo-bar-baz'),
                 ('foo` bar `baz', 'foobarbaz', 'foo-bar-baz'),
                 ('foo`  bar  `baz', 'foo-bar-baz', 'foo---bar---baz'),
                 ('foo` `bar', 'foo-bar', 'foobar'),
                 ('foo`   `bar', 'foo---bar', 'foo-bar')]
        for heading, correct, incorrect in cases:
            with self.subTest(heading=heading):
                snippet = f'## {heading}\n[ok](#{correct})\n'
                self.check_doc(snippet)
                bad = f'[bad](#{incorrect})'
                self.check_doc(snippet + bad + '\n', [bad])

    def test_r3_01_colliding_slugs(self):
        snippet = ''.join('## ' + heading + '\n' for heading in ['foo', 'foo', 'foo-1', 'foo', 'foo-1', 'foo-1-1'])
        snippet += ''.join('[ok](#' + slug + ')\n' for slug in ['foo', 'foo-1', 'foo-1-1', 'foo-2', 'foo-1-2', 'foo-1-1-1'])
        self.check_doc(snippet)
        self.check_doc(snippet + '[bad](#foo-3)\n', ['[bad](#foo-3)'])
        self.check_doc('## foo-1\n## foo\n## foo\n[ok](#foo-2)\n')

    def test_r3_02_code_blocks_and_real_links(self):
        snippets = ['> ```markdown\n> [example](missing.md)\n> ## Fake\n> ```\n',
                    '> ~~~markdown\n> [example](missing.md)\n> ## Fake\n> ~~~\n',
                    '> > ```\n> > [example](missing.md)\n> > ```\n',
                    '```\n- [example](missing.md)\n```\n',
                    '> ~~~\n> - [example](missing.md)\n> ~~~\n',
                    '- ```\n  - [example](missing.md)\n  ```\n',
                    '-     [example](missing.md)\n',
                    '- > ~~~\n  > [example](missing.md)\n  > ~~~\n',
                    '> - > ```\n>   > [example](missing.md)\n>   > ```\n',
                    '- >\n  >     [example](missing.md)\n',
                    '- - item\n\n        [example](missing.md)\n',
                    '    [example](missing.md)\n    ## Fake\n',
                    '\t[example](missing.md)\n\t## Fake\n',
                    '>\n>     [example](missing.md)\n>     ## Fake\n',
                    '- item\n\n      [example](missing.md)\n      ## Fake\n',
                    '- ```\n  [example](missing.md)\n  ## Fake\n  ```\n',
                    '1. item\n\n   ~~~\n   [example](missing.md)\n   ~~~\n']
        for snippet in snippets:
            for path, crlf in [('README.md', False), ('Guide.md', True)]:
                with self.subTest(snippet=snippet, path=path):
                    self.check_doc(snippet, path=path, crlf=crlf)
                    real = '[bad](missing-real.md)'
                    fake = '[bad-anchor](#fake)'
                    self.check_doc(snippet + '\n' + real + '\n' + fake + '\n', [real, fake], path, crlf)

    def test_r3_02_containers_and_indented_paragraphs_stay_visible(self):
        for literal in ['> [bad](missing.md)', '  [bad](missing.md)', '- [bad](missing.md)',
                        '1. [bad](missing.md)', '    [bad](missing.md)', '>     [bad](missing.md)',
                        '   [bad](missing.md)', '  > [bad](missing.md)']:
            prefix = 'paragraph\n' if literal.startswith('    ') else ''
            if literal.startswith('>     '):
                prefix = '> paragraph\n'
            if literal.startswith('  ') and not literal.startswith('    '):
                prefix = '- item\n' if literal.startswith('  [') else '1. item\n'
            with self.subTest(literal=literal):
                self.check_doc(prefix + literal + '\n', [literal])
        # A container ending also ends its fence, even without a closing marker.
        self.check_doc('> ```\n> [example](missing.md)\n\n[bad](missing-real.md)\n', ['[bad](missing-real.md)'])
        self.check_doc('    [example](missing.md)\n\n[bad](missing-real.md)\n', ['[bad](missing-real.md)'])

    def test_r3_03_link_escape_parity(self):
        for count in range(1, 7):
            for image in ['', '!']:
                literal = image + '\\' * count + '[literal](missing.md)'
                real = '[real](missing-real.md)'
                with self.subTest(count=count, image=image):
                    self.check_doc(literal + '\n' + real + '\n', [literal, real] if count % 2 == 0 else [real])
        self.check_doc(r'\![bad](missing.md)' + '\n', [r'\![bad](missing.md)'])
