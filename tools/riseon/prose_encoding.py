"""Check prose language and Unicode without treating source syntax as prose."""

import re
import unicodedata

from markdown_it import MarkdownIt
from tree_sitter import Language, Parser
from tree_sitter_c_sharp import language as csharp_language

URL = re.compile(r"(?:[a-z][a-z0-9+.-]*://|mailto:|www\.)[^\s<>]+", re.I)
QUESTION = re.compile(r"(?<=[^\W\d_])\?(?=[^\W\d_])")
# Vietnamese-specific letters and tone-marked vowel forms. Shared accents such
# as the acute in "café" are not language evidence by themselves.
VIETNAMESE_MARKS = re.compile(
    r"[\u00C2\u00C3\u00CA\u00D4\u00E2\u00E3\u00EA\u00F4"
    r"\u0102\u0103\u0110\u0111\u0128\u0129\u0168\u0169\u01A0\u01A1\u01AF\u01B0\u1EA0-\u1EF9]")
MARKDOWN = MarkdownIt("commonmark").enable("table").enable("strikethrough")
CSHARP = Language(csharp_language())
VIETNAMESE_PROSE = re.compile(
    r"\b(?:khong|duoc|nguoi|truoc|hoac|xem|trong)\b|\bcau\s+hinh\b|\bthay\s+[d\u0111]oi\b|\u0111|"
    r"\bcho\s+(?:drawer|renderer|UGUI|Odin|collapsible|field)\b|\btheo\s+delta\b|\bGroup\s+di\s+moves\b", re.I)


def markdown_lines(text, pattern=QUESTION):
    """Yield one-based matching prose lines, excluding code and URL destinations."""
    def walk(tokens, line):
        auto_url = False
        for token in tokens:
            if token.type == "link_open" and token.markup == "autolink":
                auto_url = True
            elif token.type == "link_close" and token.markup == "autolink":
                auto_url = False
            elif token.type in {"softbreak", "hardbreak"}:
                line += 1
            elif token.type == "text" and not auto_url:
                for index, span in enumerate(token.content.split("\n"), line):
                    if pattern.search(unicodedata.normalize("NFC", URL.sub(" ", span))):
                        yield index
            elif token.type == "image":
                yield from walk(token.children or (), line)
    line = 1
    for token in MARKDOWN.parse(text):
        if token.map:
            line = token.map[0] + 1
        if token.type == "inline":
            yield from walk(token.children or (), line)


def _comments(node):
    if node.type == "comment":
        yield node
    else:
        for child in node.named_children:
            yield from _comments(child)


def csharp_lines(data):
    if b"?" not in data:
        return
    tree = Parser(CSHARP).parse(data)
    lines = [[] for _ in range(data.count(b"\n") + 1)]
    for node in _comments(tree.root_node):
        comment = data[node.start_byte:node.end_byte].decode("utf-8", errors="replace")
        if comment.startswith("//"):
            lines[node.start_point.row].append(re.sub(r"^///? ?", "", comment, count=1))
        elif comment.startswith("/*"):
            comment = comment[2:-2] if comment.endswith("*/") else comment[2:]
            for row, line in enumerate(comment.split("\n"), node.start_point.row):
                lines[row].append(re.sub(r"^\s*\*? ?", "", line, count=1))
    yield from markdown_lines("\n".join(" ".join(parts) for parts in lines))


def vietnamese_lines(text):
    """Reject unambiguous Vietnamese words after accent stripping."""
    yield from markdown_lines(text, VIETNAMESE_PROSE)
