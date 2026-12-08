"""Recognize located C# compiler errors without treating Unity service logs as C#."""
import re


ERROR = re.compile(r"^(?P<path>.+)\([1-9]\d*,[1-9]\d*\): error (?P<code>CS\d{4}): (?P<message>.*)$")
# Unity's cache-purge writer can omit a newline before a compiler writer.
# Remove only this measured status prefix immediately followed by a source path.
CACHE_PURGE_PREFIX = re.compile(
    r"^Total cache size after purge [0-9]+, took [0-9]+:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?[ \t]*"
    r"(?=(?:[A-Za-z]:[\\/]|/|(?:Assets|Library|Packages|LocalPackages)[\\/]))"
)


def diagnostic_lines(text):
    for raw in text.splitlines():
        yield CACHE_PURGE_PREFIX.sub("", raw.strip(), count=1)


def errors(text):
    return [line for line in diagnostic_lines(text) if ERROR.fullmatch(line)]


WARNING = re.compile(r"^(?P<path>.+)\([1-9]\d*,[1-9]\d*\): warning (?P<code>[A-Za-z][A-Za-z0-9_]*): (?P<message>.*)$")
HARNESS_NAMES = {"RiseOnAssetChecks.cs", "RiseOnPackChecks.cs", "ResolveAndCheck.cs"}


def harness_warnings(text):
    """Any analyzer/compiler warning in shipped harness code blocks consumers."""
    result = []
    for line in diagnostic_lines(text):
        match = WARNING.fullmatch(line)
        if match and match["path"].replace("\\", "/").rsplit("/", 1)[-1].casefold() in {name.casefold() for name in HARNESS_NAMES}:
            result.append(line)
    return result
