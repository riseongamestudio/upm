"""Recognize located C# compiler errors without treating Unity service logs as C#."""
import re


ERROR = re.compile(r"^(?P<path>.+)\([1-9]\d*,[1-9]\d*\): error (?P<code>CS\d{4}): (?P<message>.*)$")


def errors(text):
    return [line.strip() for line in text.splitlines() if ERROR.fullmatch(line.strip())]
