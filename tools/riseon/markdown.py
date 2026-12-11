"""CommonMark tokens and GitHub heading slugs for documentation validation."""
from dataclasses import dataclass, field
from html.parser import HTMLParser

from github_slugger import GithubSlugger
from markdown_it import MarkdownIt
from markdown_it.rules_inline import autolink, image, link


class _HtmlAnchors(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.anchors = set()

    def handle_starttag(self, tag, attrs):
        for name, value in attrs:
            if value is not None and (name == "id" or (tag == "a" and name == "name")):
                self.anchors.add(value)


def _located(rule, token_type):
    """Annotate library tokens; the library alone recognizes Markdown syntax."""
    def parse(state, silent):
        start, first = state.pos, len(state.tokens)
        base = state.env["riseon_line"]
        line = base + state.src.count("\n", 0, start)
        # Image alt text is parsed in a separate inline state on the same line.
        if token_type == "image":
            state.env["riseon_line"] = line
        try:
            matched = rule(state, silent)
        finally:
            state.env["riseon_line"] = base
        if matched and not silent:
            token = next(t for t in state.tokens[first:] if t.type == token_type)
            token.meta["riseon_line"] = line
        return matched
    return parse


def _inline(state):
    for token in state.tokens:
        if token.type == "inline":
            state.env["riseon_line"] = token.map[0] + 1
            state.md.inline.parse(token.content, state.md, state.env, token.children)
    state.env.pop("riseon_line", None)


def _text(tokens):
    result = []
    for token in tokens:
        if token.type in ("text", "code_inline"):
            result.append(token.content)
        elif token.type in ("softbreak", "hardbreak"):
            result.append("\n")
        elif token.type == "image":
            result.append(_text(token.children or []))
    return "".join(result)


@dataclass
class Document:
    links: list[tuple[int, str]] = field(default_factory=list)
    headings: list[str] = field(default_factory=list)
    anchors: set[str] = field(default_factory=set)


def tokenize(text):
    """Return CommonMark tokens with source locations on links and images."""
    parser = MarkdownIt("commonmark").enable("table").enable("strikethrough")
    parser.core.ruler.at("inline", _inline)
    parser.inline.ruler.at("link", _located(link, "link_open"))
    parser.inline.ruler.at("image", _located(image, "image"))
    parser.inline.ruler.at("autolink", _located(autolink, "link_open"))
    return parser.parse(text)


def parse(text):
    """Read links, heading text and anchors without interpreting Markdown ourselves."""
    tokens = tokenize(text)
    document, slugger, html = Document(), GithubSlugger(), _HtmlAnchors()
    # github-slugger is the Python port of Flet/github-slugger (ISC).
    # Sources and GitHub's section-link rules: docs/standards/documentation.md.
    for index, token in enumerate(tokens):
        if token.type == "heading_open":
            heading = _text(tokens[index + 1].children or [])
            document.headings.append(heading)
            document.anchors.add(slugger.slug(heading))
        if token.type in ("html_block", "html_inline"):
            html.feed(token.content)
        for child in token.children or []:
            if child.type in ("link_open", "image"):
                target = child.attrGet("href" if child.type == "link_open" else "src")
                document.links.append((child.meta["riseon_line"], target))
            elif child.type == "html_inline":
                html.feed(child.content)
    html.close()
    document.anchors.update(html.anchors)
    return document
