"""Inspect raw source bytes without newline conversion or automatic fixes."""
from dataclasses import dataclass


@dataclass(frozen=True)
class ByteIssue:
    offset: int
    message: str


def inspect(data):
    issues = []
    if not data.startswith(b"\xef\xbb\xbf"):
        issues.append(ByteIssue(0, "Expected UTF-8 BOM"))
    extra = data.find(b"\xef\xbb\xbf", 1)
    if extra >= 0:
        issues.append(ByteIssue(extra, "Unexpected second UTF-8 BOM"))
    try:
        data.decode("utf-8", errors="strict")
    except UnicodeDecodeError as error:
        issues.append(ByteIssue(error.start, "Invalid UTF-8"))
    for i, byte in enumerate(data):
        if byte == 10 and (i == 0 or data[i - 1] != 13):
            issues.append(ByteIssue(i, "Bare LF; expected CRLF"))
            break
        if byte == 13 and (i + 1 == len(data) or data[i + 1] != 10):
            issues.append(ByteIssue(i, "Bare CR; expected CRLF"))
            break
    if data.endswith((b"\r", b"\n")):
        issues.append(ByteIssue(len(data) - 1, "Unexpected final newline"))
    return issues


def canonical(data):
    text = data.decode("utf-8", errors="strict").replace("\ufeff", "")
    text = text.replace("\r\n", "\n").replace("\r", "\n").rstrip("\n")
    return b"\xef\xbb\xbf" + text.replace("\n", "\r\n").encode("utf-8")
