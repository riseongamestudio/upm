"""Markdown review 4 regressions exercised through the archive release CLI."""
import hashlib
import urllib.parse
from pathlib import Path
import tempfile
import unittest

from test_tooling import good
from test_review2_regressions import release


def cases():
    for heading, slug, wrong in [('_Hello_', 'hello', '_hello_'),
                                  ('__Hello__', 'hello', '__hello__'),
                                  ('***Hello***', 'hello', 'missing'),
                                  ('[Hello](README.md)', 'hello', 'helloreadmemd'),
                                  ('[**Hello**](README.md "title")', 'hello', 'helloreadmemd-title'),
                                  ('![Hello](preview.png)', 'hello', 'hellopreviewpng'),
                                  ('hello_world', 'hello_world', 'helloworld'),
                                  (r'\_Hello\_', '_hello_', 'hello'),
                                  ('`_Hello_`', '_hello_', 'hello'),
                                  ('A &amp; B', 'a--b', 'a-amp-b'),
                                  ('foo_bar_baz', 'foo_bar_baz', 'foobarbaz'),
                                  ('foo__bar__baz', 'foo__bar__baz', 'foobarbaz'),
                                  ('_Hello_ _world_', 'hello-world', '_hello_-_world_'),
                                  ('__Hello _world___', 'hello-world', '__hello-_world___'),
                                  ('[_Hello_](README.md)', 'hello', '_hello_readmemd'),
                                  ('**[Hello](README.md)**', 'hello', 'helloreadmemd')]:
        prefix = '## ' + heading + '\n'
        yield 'heading-good-' + heading, prefix + f'[ok](#{slug})\n', {'preview.png': b'png'}, []
        yield 'heading-bad-' + heading, prefix + f'[bad](#{wrong})\n', {'preview.png': b'png'}, [('anchor', '#' + wrong, '[bad]')]
    yield 'heading-collision', '## _Hello_\n## [Hello](README.md)\n## Hello-1\n[ok](#hello)\n[ok](#hello-1)\n[ok](#hello-1-1)\n', {}, []
    for syntax, target in [('Guide(one).md', 'Guide(one).md'),
                           ('Guide(one(two)).md', 'Guide(one(two)).md'),
                           (r'Guide\(one\).md', 'Guide(one).md'),
                           ('<Guide space.md>', 'Guide space.md'),
                           ("Guide.md 'title'", 'Guide.md'),
                           ('Guide.md "title"', 'Guide.md'),
                           ('Guide.md (title)', 'Guide.md'),
                           ("Guide.md\n  'title'", "Guide.md")]:
        for exists in [True, False]:
            for image in ['', '!']:
                snippet = image + '[label](' + syntax + ')\n'
                yield f'destination-{syntax}-{exists}-{image}', snippet, {target: b'# Guide\n'} if exists else {}, [] if exists else [('relative', target, image + '[label]')]
    yield 'destination-backtick-code', '[a](Guide`tick.md) `[example](missing.md)`\n', {'Guide`tick.md': b'# Guide\n'}, []
    yield 'destination-backtick-code-real', '[a](Guide`tick.md) `[example](missing.md)`\n[bad](missing-real.md)\n', {'Guide`tick.md': b'# Guide\n'}, [('relative', 'missing-real.md', '[bad]')]
    for image_exists, link_exists in [(True, False), (False, True), (False, False), (True, True)]:
        files = {}
        if image_exists: files['preview.png'] = b'png'
        if link_exists: files['Guide.md'] = b'# Guide\n'
        missing = ([] if link_exists else [('relative', 'Guide.md', '[![')]) + ([] if image_exists else [('relative', 'preview.png', '![')])
        yield f'nested-image-{image_exists}-{link_exists}', '[![preview](preview.png)](Guide.md)\n', files, missing
    for snippet in [r'\[literal](missing.md)', '[literal](missing.md broken title)', '[literal](<missing.md)', '[literal](missing(one.md)', '[literal](missing.md "unterminated)']:
        yield 'literal-' + snippet, snippet + '\n', {}, []
    yield 'escaped-label', r'[label\]text](missing.md)' + '\n', {}, [('relative', 'missing.md', '[label')]
    yield 'balanced-label', '[outer [label]](missing.md)\n', {}, [('relative', 'missing.md', '[outer')]
    for uri, target, content in [('Guide%23part.md', 'Guide#part.md', b'# Guide\n'),
                                  ('Guide.md%23missing', 'Guide.md#missing', b'# Guide\n'),
                                  ('Guide%3Fpart.md', 'Guide?part.md', b'# Guide\n'),
                                  ('Guide%2523part.md', 'Guide%23part.md', b'# Guide\n'),
                                  ('H%C3%A0.md#ti%E1%BA%BFng-vi%E1%BB%87t', 'H\u00e0.md', '# Ti\u1ebfng Vi\u1ec7t\n'.encode()),
                                  ('Guide.md#part%2523one', 'Guide.md', b'# part%23one\n'),
                                  ('Guide.md?query=x#part%23one', 'Guide.md', b'# part#one\n')]:
        # The percent sign/hash are stripped from heading slugs; use explicit anchors.
        if 'part%2523one' in uri: content = b'<a id="part%23one"></a>\n'
        if '#part%23one' in uri: content = b'<a id="part#one"></a>\n'
        yield 'encoded-good-' + uri, f'[ok]({uri})\n', {target: content}, []
        files = {'Guide.md': b'# missing\n'} if uri == 'Guide.md%23missing' else {}
        yield 'encoded-bad-' + uri, f'[bad]({uri})\n', files, [('relative', urllib.parse.unquote(uri), '[bad]')]
    for marker in ['>', '-', '1.', '> -', '- >', '> >']:
        yield 'lazy-' + marker, marker + ' `literal\n[example](missing.md)`\n', {}, []
        yield 'lazy-real-' + marker, marker + ' `literal\n[example](missing.md)`\n\n[bad](missing-real.md)\n', {}, [('relative', 'missing-real.md', '[bad]')]
        yield 'lazy-no-code-' + marker, marker + ' paragraph\n[bad](missing.md)\n', {}, [('relative', 'missing.md', '[bad]')]
        yield 'blank-ends-' + marker, marker + ' `literal\n\n[bad](missing.md)`\n', {}, [('relative', 'missing.md', '[bad]')]
    yield 'heading-ends-lazy', '> `literal\n## [bad](missing.md)`\n', {}, [('relative', 'missing.md', '## [bad]')]
    yield 'fence-ends-with-quote', '> ```\n> [example](missing.md)\n[bad](missing-real.md)\n', {}, [('relative', 'missing-real.md', '[bad]')]


    # Additional migration fixtures exercise the CommonMark token stream.
    # A code span retains Unicode slug coverage without violating prose language rules.
    for heading, slug in [('`Cafe\u0301`', 'cafe\u0301'), ('你好，世界', '你好世界'),
                          ('😄 emoji', '-emoji'), ('<em>Hello</em>', 'hello'),
                          ('~~Hello~~', 'hello')]:
        yield 'heading-library-' + slug, f'## {heading}\n[ok](#{slug})\n', {}, []
        yield 'heading-library-bad-' + slug, f'## {heading}\n[bad](#missing-slug)\n', {}, [('anchor', '#missing-slug', '[bad]')]
    yield 'heading-setext', 'Hello *world*\n---\n[ok](#hello-world)\n', {}, []
    yield 'heading-code-is-not-heading', '```\n## Fake\n```\n[bad](#fake)\n', {}, [('anchor', '#fake', '[bad]')]
    for label in ['[bad][ref]', '[ref][]', '[ref]', '![ref]']:
        for exists in [True, False]:
            snippet = '> paragraph\n> ' + label + "\n\n[ref]: <Guide space.md> 'title'\n"
            yield 'destination-reference-' + label + str(exists), snippet, {'Guide space.md': b'# Guide\n'} if exists else {}, [] if exists else [('relative', 'Guide space.md', label)]
    yield 'destination-autolink', '<https://example.com> <test@example.com>\n[bad](missing.md)\n', {}, [('relative', 'missing.md', '[bad]')]
    yield 'destination-reference-unused', '[ref]: missing.md\n', {}, []
    yield 'destination-multiline-nested', '> [outer\n> ![alt](missing-image.png)](missing.md)\n', {}, [('relative', 'missing.md', '[outer'), ('relative', 'missing-image.png', '![alt]')]
    yield 'destination-table', '| A | B |\n|---|---|\n| [bad](missing.md) | x |\n', {}, [('relative', 'missing.md', '[bad]')]
    yield 'destination-html-comment', '<!--\n[example](missing.md)\n-->\n[bad](missing-real.md)\n', {}, [('relative', 'missing-real.md', '[bad]')]
    yield 'destination-html-anchor', "<a\n name = 'target&amp;one'></a>\n[ok](#target%26one)\n", {}, []
    yield 'destination-fake-html-anchor', '<!-- <a id="fake"></a> -->\n`<a id="fake"></a>`\n[bad](#fake)\n', {}, [('anchor', '#fake', '[bad]')]
    yield 'encoded-entity', '[ok](Guide&amp;part.md)\n', {'Guide&part.md': b'# Guide\n'}, []
    yield 'encoded-percent-entity', '[ok](Guide%2526part.md)\n', {'Guide%26part.md': b'# Guide\n'}, []
    yield 'encoded-reference', '[ok][ref]\n\n[ref]: Guide%23part.md\n', {'Guide#part.md': b'# Guide\n'}, []
    yield 'lazy-reference', '> `literal\n[example][ref]`\n\n[ref]: missing.md\n[bad][ref]\n', {}, [('relative', 'missing.md', '[bad]')]


def fixture(snippet, extra, path='README.md', crlf=False):
    files = good()
    for name, data in extra.items():
        files[name] = data
        files[name + '.meta'] = ('guid: ' + hashlib.md5(name.encode()).hexdigest() + '\n').encode()
    if path != 'README.md':
        files[path] = b''
        files[path + '.meta'] = b'guid: 123456789012345678901234567890ab\n'
    files[path] += ('\n' + snippet).encode()
    if crlf: files[path] = files[path].replace(b'\n', b'\r\n')
    return files


def expected_errors(files, path, missing):
    doc = files[path].decode()
    return sorted((path, doc[:doc.index(marker)].count('\n') + 1,
                   ('Missing Markdown anchor: ' if kind == 'anchor' else 'Missing relative link: ') + target)
                  for kind, target, marker in missing)


class MarkdownReview4(unittest.TestCase):
    def test_r4_01_heading_text(self):
        self.check_cases(('heading-',))

    def test_r4_02_inline_destinations(self):
        self.check_cases(('destination-', 'nested-image-', 'literal-', 'escaped-label', 'balanced-label'))

    def test_r4_03_encoded_components(self):
        self.check_cases(('encoded-',))

    def test_r4_04_lazy_continuations(self):
        self.check_cases(('lazy-', 'lazy-real-', 'lazy-no-code-', 'blank-ends-', 'heading-ends-', 'fence-ends-'))

    def check_cases(self, prefixes):
        for name, snippet, extra, missing in cases():
            if not name.startswith(prefixes):
                continue
            for path, crlf in [('README.md', False), ('More.md', True)]:
                with self.subTest(case=name, path=path), tempfile.TemporaryDirectory() as folder:
                    files = fixture(snippet, extra, path, crlf)
                    status, report, annotations = release(files, Path(folder))
                    self.assertEqual(status, 3 if missing else 0, report['diagnostics'])
                    self.assertEqual(report['ok'], not bool(missing))
                    self.assertTrue(report['networkChecked'])
                    errors = [d for d in report['diagnostics'] if d['severity'] == 'error']
                    self.assertTrue(all(d['code'] == 'E_DOC_LINK' for d in errors), errors)
                    actual = sorted((d['path'], d['line'], d['message']) for d in errors)
                    self.assertEqual(actual, expected_errors(files, path, missing))
                    if missing: self.assertIn('E_DOC_LINK', annotations)
