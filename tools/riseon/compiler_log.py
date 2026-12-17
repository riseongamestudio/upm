"""Recognize located C# compiler errors without treating Unity service logs as C#."""
import re


ERROR = re.compile(r"^(?P<path>.+)\([1-9]\d*,[1-9]\d*\): error (?P<code>CS\d{4}): (?P<message>.*)$")
# Unity's cache-purge writer can omit a newline before a compiler writer.
# Remove only this status prefix followed by a source path or C# driver error.
CACHE_PURGE_PREFIX = re.compile(
    r"^Total cache size after purge [0-9]+, took [0-9]+:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?[ \t]*"
    r"(?=(?:[A-Za-z]:[\\/]|/|(?:Assets|Library|Packages|LocalPackages)[\\/]"
    r"|(?:(?i:csc(?:\.exe)?)[ \t]*:[ \t]*)?error CS\d{4}:))"
)
# Tundra's summary writer can likewise run into the next compiler diagnostic.
# Strip only the measured summary grammar at the start of a physical line;
# the source identity and diagnostic code are still validated by the caller.
TUNDRA_FAILURE_PREFIX = re.compile(
    r"^\*\*\* Tundra build failed \([0-9]+(?:\.[0-9]+)? seconds\), "
    r"[0-9]+ items updated, [0-9]+ evaluated[ \t]*"
    r"(?=(?:[A-Za-z]:[\\/]|/|(?:Assets|Library|Packages|LocalPackages)[\\/]"
    r"|(?:(?i:csc(?:\.exe)?)[ \t]*:[ \t]*)?error CS\d{4}:))"
)


def diagnostic_lines(text):
    for raw in text.splitlines():
        line = raw.strip()
        if TUNDRA_FAILURE_PREFIX.match(line):
            yield TUNDRA_FAILURE_PREFIX.sub("", line, count=1)
        else:
            yield CACHE_PURGE_PREFIX.sub("", line, count=1)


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
