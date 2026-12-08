"""Unity asset byte checks and failure classification shared by release consumers."""
import re


def is_yaml(data):
    return data.startswith((b"%YAML", b"\xef\xbb\xbf%YAML"))


def inspect(data):
    # Unity's YAML reader rejects an unterminated empty mapping value at EOF.
    if is_yaml(data) and not data.endswith(b"\n"):
        return [(len(data), "Unity YAML must end with LF (LF or CRLF); C# EOF rules do not apply")]
    return []


def errors(text):
    patterns = (
        r"Unable to parse file", r"Parser Failure", r"Failed to import", r"Error importing",
        r"Asset import failed", r"Importer.*(?:failed|error)", r"Import(?:er)?\s+Error",
        r"Error\(s\).*import", r"Error while importing", r"Failed to load.*(?:asset|prefab)",
        r"(?:UXML|USS).*\b(?:error|exception)\b", r"\b(?:error|exception)\b.*(?:UXML|USS)",
        r"Unable to update following assemblies:", r"\[API Updater\].*\b(?:error|failed)\b",
    )
    # A refresh trace ends with `(SomeImporter)`. Unity can concatenate a Curl
    # message there; match each message separately while preserving raw evidence.
    return [line for line in text.splitlines()
            if any(re.search(p, message, re.I)
                   for message in re.split(r"(?<=Importer\))(?=\s*Curl error \d+:)", line, flags=re.I)
                   for p in patterns)]


def require_clean(text):
    failures = errors(text)
    if failures:
        raise ValueError("Unity asset import errors: " + "\n".join(failures))
