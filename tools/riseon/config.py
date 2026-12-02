"""Public repository contract shared by check/init/release/sandbox."""
import json
import re
from pathlib import PurePosixPath

SCHEMA_VERSION = 1
MAX_FILES = 20000
MAX_FILE_BYTES = 32 * 1024 * 1024
MAX_TOTAL_BYTES = 256 * 1024 * 1024
MAX_ARCHIVE_BYTES = 64 * 1024 * 1024
REGISTRIES = {
    "com.riseon": "https://upm.riseongamestudio.com",
    "com.google.firebase": "https://upm.riseongamestudio.com",
    "appsflyer-unity-plugin": "https://upm.riseongamestudio.com",
    "com.google": "https://package.openupm.com",
    "com.cysharp": "https://package.openupm.com",
    "com.annulusgames": "https://package.openupm.com",
    "com.unity": "https://packages.unity.com",
}


def json_object(data):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"Duplicate JSON key: {key}")
            result[key] = value
        return result
    value = json.loads(data.decode("utf-8-sig"), object_pairs_hook=unique)
    if not isinstance(value, dict):
        raise ValueError("Expected JSON object")
    return value


def package_path(value):
    if value == ".":
        return value
    if not isinstance(value, str) or not value or "\\" in value or ":" in value:
        raise ValueError("Package path must be '.' or one folder")
    path = PurePosixPath(value)
    if len(path.parts) != 1 or path.parts[0] in (".", "..") or str(path) != value:
        raise ValueError("Packages must be at root or exactly one level deep")
    return value


def load(data):
    value = json_object(data)
    if value.get("schemaVersion") != SCHEMA_VERSION:
        raise ValueError("Expected riseon-pack.json schemaVersion 1")
    if not isinstance(value.get("repository"), str) or not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", value["repository"]):
        raise ValueError("repository must be owner/repo")
    packs = value.get("packages")
    if not isinstance(packs, list) or not packs:
        raise ValueError("packages must be a nonempty array")
    paths, names = set(), set()
    for pack in packs:
        if not isinstance(pack, dict):
            raise ValueError("Invalid package entry")
        path = package_path(pack.get("path"))
        name, namespace = pack.get("name", ""), pack.get("namespace", "")
        if not isinstance(name, str) or not isinstance(namespace, str) or not re.fullmatch(r"[a-z0-9][a-z0-9._-]*", name) or not re.fullmatch(r"RiseOn(?:\.[A-Za-z_][A-Za-z0-9_]*)+", namespace):
            raise ValueError("Invalid package name or namespace")
        if path in paths or name in names:
            raise ValueError("Duplicate package path/name")
        paths.add(path)
        names.add(name)
    if "." in paths and len(paths) != 1:
        raise ValueError("Cannot mix root package and subpackages")
    registries = value.get("registries", REGISTRIES)
    if not isinstance(registries, dict) or any(not isinstance(k, str) or not isinstance(v, str) or not v.startswith("https://") for k, v in registries.items()):
        raise ValueError("registries must map scopes to HTTPS URLs")
    return value


def registry_for(name, registries=None):
    mapping = REGISTRIES if registries is None else registries
    matches = [scope for scope in mapping if name == scope or name.startswith(scope + ".")]
    if not matches:
        raise ValueError(f"No registry mapping for {name}")
    return mapping[max(matches, key=len)]
