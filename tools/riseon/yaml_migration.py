"""Conservative Unity YAML key migration with reviewed GUIDs and exact counts."""
import re

from .upgrade_game import fail, project_path

HEADER = re.compile(r"(?m)^--- !u!(\d+) &(-?\d+)(?: stripped)?\r?$")
REFERENCE = re.compile(r"\{fileID: (-?\d+)(?:, guid: ([0-9a-f]{32}), type: \d+)?\}")
FIELD = re.compile(r"^( *)([A-Za-z_][A-Za-z0-9_]*):(?: (.*))?$")
PATH = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:(?:\.[A-Za-z_][A-Za-z0-9_]*)|(?:\[\]))*")


def path_pattern(path):
    return re.escape(path).replace(r"\[\]", r"\[\d+\]")


def renamed(path, old, new):
    match = re.match("^" + path_pattern(old) + r"(?=\.|$)", path)
    if not match:
        return None
    # The parent path is identical, so preserve every actual array index.
    parent, _, leaf = new.rpartition(".")
    original_parent, _, _ = path[:match.end()].rpartition(".")
    return (original_parent + "." if parent else "") + leaf + path[match.end():]


def field_paths(body):
    """Yield physical key spans and Unity paths for block mappings/sequences."""
    stack, arrays = [], {}
    offset = 0
    for number, line in enumerate(body.splitlines(keepends=True)):
        content = line.rstrip("\r\n")
        indent = len(content) - len(content.lstrip(" "))
        value = content[indent:]
        if not value:
            offset += len(line)
            continue
        while stack and (stack[-1][0] > indent or (stack[-1][0] == indent and not value.startswith("- "))):
            stack.pop()
        if value.startswith("- "):
            # Unity emits list items at the same indent as the owning field.
            while stack and stack[-1][0] >= indent and stack[-1][2]:
                stack.pop()
            parent = stack[-1][1] if stack else ""
            counter = (indent, parent)
            arrays[counter] = arrays.get(counter, -1) + 1
            parent += ".Array.data[" + str(arrays[counter]) + "]"
            stack.append((indent, parent, True))
            value = value[2:]
            indent += 2
        match = FIELD.fullmatch(" " * indent + value)
        if match:
            key, scalar = match[2], match[3]
            if number == 0:  # MonoBehaviour:/PrefabInstance: is the document root.
                offset += len(line)
                continue
            parent = stack[-1][1] if stack else ""
            full = (parent + "." if parent else "") + key
            start = offset + len(content) - len(value)
            yield full, start, start + len(key)
            if scalar in (None, ""):
                stack.append((indent, full, False))
        elif value and not value.startswith(("#", "%")):
            # Complex mapping keys/block scalars are not safe for this parser.
            fail("E_MIGRATION_PRECONDITION", "Unsupported YAML structure; provide an explicit reviewed migration", 7)
        offset += len(line)


def migrate(root, rules):
    if not rules:
        return {}, []
    seen = set()
    for rule in rules:
        required = {"type", "scriptGuid", "old", "new", "expectedKeys", "expectedOverrides"}
        if not isinstance(rule, dict) or set(rule) != required:
            fail("E_MIGRATION_PRECONDITION", "Migration rule schema is invalid", 7)
        old, new = rule["old"], rule["new"]
        if (not isinstance(rule["type"], str) or not re.fullmatch(r"[A-Za-z_][\w.]+", rule["type"])
                or not isinstance(rule["scriptGuid"], str) or not re.fullmatch(r"[0-9a-f]{32}", rule["scriptGuid"])
                or not isinstance(old, str) or not isinstance(new, str)
                or not PATH.fullmatch(old) or not PATH.fullmatch(new) or old == new
                or old.rpartition(".")[0] != new.rpartition(".")[0]
                or new.endswith("[]") or old.endswith("[]")
                or any(type(rule[k]) is not int or rule[k] < 0 for k in ("expectedKeys", "expectedOverrides"))):
            fail("E_MIGRATION_PRECONDITION", "Use same-parent field renames with explicit counts and type/GUID", 7)
        key = rule["scriptGuid"], old
        if key in seen:
            fail("E_MIGRATION_PRECONDITION", "Duplicate field migration", 7)
        seen.add(key)
    documents = {}
    files = {}
    for path in sorted((root / "Assets").rglob("*")):
        if not path.is_file() or path.suffix not in (".prefab", ".unity", ".asset"):
            continue
        relative = path.relative_to(root).as_posix()
        path = project_path(root, relative)
        raw = path.read_bytes()
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeError:
            fail("E_MIGRATION_PRECONDITION", "Binary serialized asset requires an explicit migration: " + relative, 7)
        if not text.startswith("%YAML") or "\x00" in text:
            fail("E_MIGRATION_PRECONDITION", "Binary/non-YAML serialized asset requires an explicit migration: " + relative, 7)
        if re.search(r"(?m)^\s*(?:references:|managedReference\w*:)", text):
            fail("E_MIGRATION_PRECONDITION", "SerializeReference requires an explicit migration: " + relative, 7)
        meta = project_path(root, relative + ".meta")
        if not meta.is_file():
            fail("E_MIGRATION_PRECONDITION", "Serialized asset has no GUID: " + relative, 7)
        guid_match = re.search(rb"(?m)^guid: ([0-9a-f]{32})\r?$", meta.read_bytes())
        if not guid_match:
            fail("E_MIGRATION_PRECONDITION", "Invalid asset GUID", 7)
        guid = guid_match[1].decode()
        headers = list(HEADER.finditer(text))
        if not headers:
            fail("E_MIGRATION_PRECONDITION", "Unrecognized YAML document", 7)
        files[relative] = raw, text
        for i, header in enumerate(headers):
            end = headers[i + 1].start() if i + 1 < len(headers) else len(text)
            body_start = text.find("\n", header.end()) + 1
            body = text[body_start:end]
            key = guid, header[2]
            if key in documents:
                fail("E_MIGRATION_PRECONDITION", "Duplicate YAML object identity", 7)
            documents[key] = (relative, header[1], body_start, body)
    def script(key, visiting=None):
        visiting = set() if visiting is None else visiting
        if key in visiting or key not in documents:
            return None
        visiting.add(key)
        body = documents[key][3]
        match = re.search(r"(?m)^  m_Script: (.*)$", body)
        ref = REFERENCE.fullmatch(match[1].rstrip("\r")) if match else None
        if ref and ref[2]:
            return ref[2]
        match = re.search(r"(?m)^  m_CorrespondingSourceObject: (.*)$", body)
        ref = REFERENCE.fullmatch(match[1].rstrip("\r")) if match else None
        return script((ref[2] or key[0], ref[1]), visiting) if ref and ref[1] != "0" else None
    edits, counts = {}, [{"keys": 0, "overrides": 0} for _ in rules]
    already = [{"keys": 0, "overrides": 0} for _ in rules]
    def edit(relative, start, end, replacement):
        entries = edits.setdefault(relative, {})
        if (start, end) in entries:
            fail("E_MIGRATION_PRECONDITION", "Overlapping migration rules", 7)
        entries[start, end] = replacement
    for key, (relative, class_id, body_start, body) in documents.items():
        guid = script(key)
        applicable = [(i, r) for i, r in enumerate(rules) if r["scriptGuid"] == guid]
        if applicable:
            fields = list(field_paths(body))
            for i, rule in applicable:
                old = [(p, s, e) for p, s, e in fields if re.fullmatch(path_pattern(rule["old"]), p)]
                new = [(p, s, e) for p, s, e in fields if re.fullmatch(path_pattern(rule["new"]), p)]
                if old and new:
                    fail("E_MIGRATION_PRECONDITION", "Both old and new field keys exist", 7)
                already[i]["keys"] += len(new)
                for path, start, end in old:
                    edit(relative, body_start + start, body_start + end, rule["new"].rsplit(".", 1)[-1])
                    counts[i]["keys"] += 1
        if class_id != "1001":
            continue
        target = None
        body_offset = 0
        for line in body.splitlines(keepends=True):
            match = re.fullmatch(r"\s*- target: (.*)\r?\n?", line)
            if match:
                target = REFERENCE.fullmatch(match[1].rstrip("\r\n"))
            path_match = re.fullmatch(r"(\s*propertyPath: )([^\r\n]+)(\r?\n)?", line)
            if path_match:
                property_path = path_match[2]
                for i, rule in enumerate(rules):
                    replacement = renamed(property_path, rule["old"], rule["new"])
                    is_new = renamed(property_path, rule["new"], rule["old"]) is not None
                    if replacement is None and not is_new:
                        continue
                    target_guid = script((target[2] or key[0], target[1])) if target else None
                    if target_guid is None:
                        fail("E_MIGRATION_PRECONDITION", "Prefab override target cannot be resolved to a script GUID", 7)
                    if target_guid == rule["scriptGuid"]:
                        if is_new:
                            already[i]["overrides"] += 1
                            continue
                        start = body_start + body_offset + len(path_match[1])
                        edit(relative, start, start + len(property_path), replacement)
                        counts[i]["overrides"] += 1
            body_offset += len(line)
    for rule, actual, existing in zip(rules, counts, already):
        expected = {"keys": rule["expectedKeys"], "overrides": rule["expectedOverrides"]}
        if existing == expected and actual == {"keys": 0, "overrides": 0}:
            continue
        if any(existing.values()) or actual != {"keys": rule["expectedKeys"], "overrides": rule["expectedOverrides"]}:
            fail("E_MIGRATION_PRECONDITION", "Migration count mismatch for " + rule["type"] + ": " + str(actual), 7)
    changed = {}
    for relative, replacements in edits.items():
        raw, text = files[relative]
        previous_end = len(text) + 1
        for (start, end), value in sorted(replacements.items(), reverse=True):
            if end > previous_end:
                fail("E_MIGRATION_PRECONDITION", "Overlapping migration edits", 7)
            text = text[:start] + value + text[end:]
            previous_end = start
        bom = b"\xef\xbb\xbf" if raw.startswith(b"\xef\xbb\xbf") else b""
        changed[relative] = bom + text.encode("utf-8")
    return changed, counts
