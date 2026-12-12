"""Validate README structure using the shared CommonMark and GitHub parsers."""
import re
from urllib.parse import unquote

from . import markdown

SECTIONS = {name.casefold() for name in (
    "Contents", "Requirements", "Installation", "Overview", "Quick start",
    "Components", "Change log", "License")}
PACKAGE_ID = re.compile(r"com\.[a-z0-9_-]+(?:\.[a-z0-9_-]+)+")


def _has_package_id(children):
    # Formatting/link delimiters are transparent within a visible word. Keep
    # code provenance so whitespace/punctuation inside expressions cannot turn
    # into prose delimiters around an apparent package identifier.
    visible, code = [], []
    for child in children:
        if child.type in ("text", "code_inline"):
            is_code = child.type == "code_inline"
            visible.extend("\0" if is_code and char.isspace() else char for char in child.content)
            code.extend([is_code] * len(child.content))
        elif child.type in ("softbreak", "hardbreak", "image"):
            visible.append("\n" if child.type != "image" else "\0")
            code.append(False)
    text = "".join(visible)
    for word in re.finditer(r"\S+", text):
        start, end = word.span()
        while start < end and not code[start] and text[start] in "([\"'":
            start += 1
        while start < end and not code[end - 1] and text[end - 1] in ")]\"',;:!?":
            end -= 1
        if start < end and not code[end - 1] and text[end - 1] == ".":
            end -= 1
            while start < end and not code[end - 1] and text[end - 1] in ")]\"'":
                end -= 1
        if PACKAGE_ID.fullmatch(text[start:end]):
            return True
    return False


def errors(text):
    tokens = markdown.tokenize(text)
    slugger = markdown.GithubSlugger()
    headings = []
    for index, token in enumerate(tokens):
        if token.type == "heading_open":
            title = markdown._text(tokens[index + 1].children or [])
            headings.append((index, int(token.tag[1:]), title, slugger.slug(title)))
    positions = {slug: index for index, _, _, slug in headings}
    result = []
    for index, level, title, _ in headings:
        if title.casefold() not in SECTIONS:
            continue
        end = next((other for other, depth, _, _ in headings if other > index and depth <= level), len(tokens))
        body = tokens[index + 3:end]
        substantive = False
        list_depth = table_depth = 0
        for offset, token in enumerate(body, index + 3):
            if token.type in ("bullet_list_open", "ordered_list_open"):
                list_depth += 1
            elif token.type in ("bullet_list_close", "ordered_list_close"):
                list_depth -= 1
            elif token.type == "table_open":
                table_depth += 1
            elif token.type == "table_close":
                table_depth -= 1
            if token.type == "inline" and (list_depth or table_depth) and title.casefold() != "requirements":
                # Code spans in tables/lists are package identifiers too;
                # fenced installation JSON is a code block, not a dependency list.
                if _has_package_id(token.children or []):
                    result.append((token.map[0] + 1, "Package dependency table/list must be under Requirements"))
            if token.type in ("fence", "code_block") and token.content.strip():
                substantive = True
            elif token.type == "inline":
                parent = tokens[offset - 1]
                if parent.type != "heading_open" and (markdown._text(token.children or []).strip() or
                                                      any(child.type == "image" for child in token.children or [])):
                    substantive = True
            elif token.type == "html_block" and re.sub(r"<!--[\s\S]*?-->", "", token.content).strip():
                substantive = True
        if not substantive:
            result.append((tokens[index].map[0] + 1, "Canonical section is empty: " + title))
        if title.casefold() == "contents":
            order = []
            for token in body:
                for child in token.children or []:
                    if child.type != "link_open":
                        continue
                    href = child.attrGet("href") or ""
                    slug = unquote(href[1:]) if href.startswith("#") else None
                    if slug not in positions:
                        result.append((child.meta["riseon_line"], "Contents link must resolve to a heading: " + href))
                    else:
                        order.append(positions[slug])
            if order != sorted(set(order)):
                result.append((tokens[index].map[0] + 1, "Contents links must follow heading order without duplicates"))
    return result
