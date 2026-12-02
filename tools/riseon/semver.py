"""One strict UPM SemVer subset. Build metadata is deliberately unsupported."""
import re
from dataclasses import dataclass
from functools import total_ordering

_PATTERN = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?", re.ASCII)


@total_ordering
@dataclass(frozen=True)
class Version:
    major: int
    minor: int
    patch: int
    prerelease: tuple[str, ...] = ()

    @classmethod
    def parse(cls, value):
        match = _PATTERN.fullmatch(value) if isinstance(value, str) else None
        if not match:
            raise ValueError(f"Invalid UPM version: {value!r}")
        suffix = tuple(match[4].split(".")) if match[4] else ()
        if any(x.isascii() and x.isdigit() and len(x) > 1 and x[0] == "0" for x in suffix):
            raise ValueError(f"Leading zero in prerelease: {value!r}")
        return cls(int(match[1]), int(match[2]), int(match[3]), suffix)

    def __lt__(self, other):
        if not isinstance(other, Version):
            return NotImplemented
        left, right = (self.major, self.minor, self.patch), (other.major, other.minor, other.patch)
        if left != right:
            return left < right
        if not self.prerelease or not other.prerelease:
            return bool(self.prerelease) and not other.prerelease
        for a, b in zip(self.prerelease, other.prerelease):
            if a == b:
                continue
            if a.isdigit() and b.isdigit():
                return int(a) < int(b)
            if a.isdigit() != b.isdigit():
                return a.isdigit()
            return a < b
        return len(self.prerelease) < len(other.prerelease)


def parse(value):
    return Version.parse(value)


def version_order(value):
    return parse(value)


def asset_identity(filename):
    if not isinstance(filename, str) or not filename.endswith(".tgz"):
        raise ValueError(f"Invalid package asset: {filename!r}")
    stem = filename[:-4]
    for index, char in enumerate(stem):
        if char != "-":
            continue
        name, version = stem[:index], stem[index + 1:]
        if not re.fullmatch(r"[a-z0-9][a-z0-9._-]*", name, re.ASCII):
            continue
        try:
            parse(version)
        except ValueError:
            continue
        return name, version
    raise ValueError(f"Invalid package asset: {filename!r}")
