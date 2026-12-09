"""Detect loss of Unicode in prose without treating source syntax as prose."""

import re

from markdown_it import MarkdownIt
from tree_sitter import Language, Parser
from tree_sitter_c_sharp import language as csharp_language

URL = re.compile(r"(?:[a-z][a-z0-9+.-]*://|mailto:|www\.)[^\s<>]+", re.I)
QUESTION = re.compile(r"(?<=[^\W\d_])\?(?=[^\W\d_])")
MARKDOWN = MarkdownIt("commonmark").enable("table").enable("strikethrough")
CSHARP = Language(csharp_language())


def markdown_lines(text):
    """Yield one-based lines containing '?' between letters in prose."""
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
                    if QUESTION.search(URL.sub(" ", span)):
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
