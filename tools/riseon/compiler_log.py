"""Recognize located C# compiler errors without treating Unity service logs as C#."""
import re


ERROR = re.compile(r"^(?P<path>.+)\([1-9]\d*,[1-9]\d*\): error (?P<code>CS\d{4}): (?P<message>.*)$")


def errors(text):
    return [line.strip() for line in text.splitlines() if ERROR.fullmatch(line.strip())]


WARNING = re.compile(r"^(?P<path>.+)\([1-9]\d*,[1-9]\d*\): warning (?P<code>[A-Za-z][A-Za-z0-9_]*): (?P<message>.*)$")
HARNESS_NAMES = {"RiseOnAssetChecks.cs", "RiseOnPackChecks.cs", "ResolveAndCheck.cs"}


def harness_warnings(text):
    """Any analyzer/compiler warning in shipped harness code blocks consumers."""
    result = []
    for line in text.splitlines():
        match = WARNING.fullmatch(line.strip())
        if match and match["path"].replace("\\", "/").rsplit("/", 1)[-1].casefold() in {name.casefold() for name in HARNESS_NAMES}:
            result.append(line.strip())
    return result
