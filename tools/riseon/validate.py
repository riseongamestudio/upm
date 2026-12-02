"""Read-only validation of worktrees, raw Git trees and bounded npm archives."""
import datetime
import gzip
import html
import io
import json
import os
import re
import subprocess
import string
import tarfile
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import zlib
from dataclasses import asdict, dataclass, field
from pathlib import Path, PurePosixPath

from . import REVISION, bytes_format, config, semver


@dataclass
class Diagnostic:
    code: str
    path: str
    message: str
    severity: str = "error"
    line: int = 1
    byte_offset: int | None = None


@dataclass
class Report:
    source: str
    diagnostics: list[Diagnostic] = field(default_factory=list)
    packages: list[dict] = field(default_factory=list)
    network_checked: bool = False

    def add(self, code, path, message, severity="error", line=1, byte_offset=None):
        self.diagnostics.append(Diagnostic(code, path, message, severity, line, byte_offset))

    @property
    def exit_code(self):
        errors = [x for x in self.diagnostics if x.severity == "error"]
        if any(x.code == "E_DEP_FETCH" for x in errors):
            return 5
        return 3 if errors else 0

    def to_dict(self):
        return {"schemaVersion": 1, "toolingRevision": REVISION, "source": self.source,
                "ok": self.exit_code == 0, "exitCode": self.exit_code,
                "networkChecked": self.network_checked, "packages": self.packages,
                "diagnostics": [asdict(x) for x in self.diagnostics]}

    def annotations(self):
        def escape(value, prop=False):
            value = str(value).replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
            return value.replace(":", "%3A").replace(",", "%2C") if prop else value
        return "\n".join(f"::{('error' if d.severity == 'error' else 'warning')} file={escape(d.path, True)},line={d.line},title={escape(d.code, True)}::{escape(d.message)}" for d in self.diagnostics)


def secret_path(name):
    leaf = PurePosixPath(name).name.lower()
    return (leaf.endswith((".pass", ".p8", ".keystore", ".jks")) or leaf in
            {".kc_pw", "riseon-play-api.json", ".env", ".npmrc"} or leaf in {"token", "token.json", "tokens.json", "access_token.txt", "access-token.txt"} or leaf.endswith(".token") or "keystore" in leaf)


def safe_path(name):
    path = PurePosixPath(name)
    return (bool(name) and "\\" not in name and ":" not in name and not path.is_absolute()
            and all(p not in ("", ".", "..") for p in name.split("/")))


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, check=True, timeout=120).stdout


def read_worktree(root):
    root = Path(root).resolve()
    files, total = {}, 0
    ignored = {".git", ".upm", ".riseon-cache", "Library", "Temp", "Logs", "obj", "node_modules", "__pycache__"}
    for folder, dirs, leaves in os.walk(root, followlinks=False):
        for name in dirs + leaves:
            if (Path(folder) / name).is_symlink():
                raise ValueError(f"Symlink is not allowed: {(Path(folder) / name).relative_to(root)}")
        dirs[:] = [x for x in dirs if x not in ignored]
        for name in leaves:
            path = Path(folder) / name
            rel = path.relative_to(root).as_posix()
            if secret_path(rel):
                raise ValueError(f"Credential-like file is not allowed: {rel}")
            if not safe_path(rel):
                raise ValueError(f"Invalid source path: {rel}")
            size = path.stat().st_size
            total += size
            if size > config.MAX_FILE_BYTES or total > config.MAX_TOTAL_BYTES or len(files) >= config.MAX_FILES:
                raise ValueError("Source budget exceeded")
            files[rel] = path.read_bytes()
    return files


def read_ref(root, ref):
    sha = _git(root, "rev-parse", "--verify", "--end-of-options", ref + "^{commit}").decode().strip()
    entries = _git(root, "ls-tree", "-r", "-z", "--full-tree", sha).split(b"\0")
    paths, objects = [], []
    for entry in entries:
        if not entry:
            continue
        header, raw_path = entry.split(b"\t", 1)
        mode, kind, oid = header.split()
        path = raw_path.decode("utf-8", errors="strict")
        if mode not in (b"100644", b"100755") or kind != b"blob":
            raise ValueError(f"Non-regular Git object: {path}")
        if not safe_path(path) or secret_path(path):
            raise ValueError(f"Unsafe Git path: {path}")
        paths.append(path)
        objects.append(oid)
    if len(paths) > config.MAX_FILES:
        raise ValueError("Source file count exceeded")
    # Check sizes before asking Git to materialize any blob.
    if not objects:
        return {}
    sizes = subprocess.run(
        ["git", "-C", str(root), "cat-file", "--batch-check=%(objectsize)"],
        input=b"\n".join(objects) + b"\n", capture_output=True, check=True, timeout=120).stdout
    values = [int(x) for x in sizes.splitlines()]
    if any(x > config.MAX_FILE_BYTES for x in values) or sum(values) > config.MAX_TOTAL_BYTES:
        raise ValueError("Git blob budget exceeded")
    if not objects:
        return {}
    data = subprocess.run(["git", "-C", str(root), "cat-file", "--batch"],
        input=b"\n".join(objects) + b"\n", capture_output=True, check=True, timeout=120).stdout
    files, offset = {}, 0
    for path in paths:
        end = data.index(b"\n", offset)
        size = int(data[offset:end].split()[-1])
        files[path] = data[end + 1:end + 1 + size]
        offset = end + 2 + size
    return files


def read_archive(path):
    path = Path(path)
    if path.stat().st_size > config.MAX_ARCHIVE_BYTES:
        raise ValueError("Compressed archive budget exceeded")
    files, seen, total = {}, set(), 0
    try:
        with gzip.open(path, "rb") as compressed:
            uncompressed = compressed.read(config.MAX_TOTAL_BYTES + 1)
    except zlib.error as error:
        raise ValueError("Invalid archive DEFLATE payload") from error
    if len(uncompressed) > config.MAX_TOTAL_BYTES:
        raise ValueError("Archive total decompression budget exceeded")
    with tarfile.open(fileobj=io.BytesIO(uncompressed), mode="r:") as archive:
        for count, member in enumerate(archive, 1):
            if count > config.MAX_FILES:
                raise ValueError("Archive member count exceeded")
            name = member.name.rstrip("/") if member.isdir() else member.name
            if not safe_path(name) or name in seen:
                raise ValueError(f"Unsafe or duplicate archive member: {name}")
            seen.add(name)
            if name != "package" and not name.startswith("package/"):
                raise ValueError(f"Expected package/ root: {name}")
            if member.isdir():
                continue
            if not member.isfile() or member.issparse() or name == "package":
                raise ValueError(f"Only regular files/directories are allowed: {name}")
            total += member.size
            if member.size < 0 or member.size > config.MAX_FILE_BYTES or total > config.MAX_TOTAL_BYTES:
                raise ValueError("Archive decompression budget exceeded")
            rel = name[len("package/"):]
            if secret_path(rel):
                raise ValueError(f"Credential-like archive member: {rel}")
            content = archive.extractfile(member).read(config.MAX_FILE_BYTES + 1)
            if len(content) != member.size:
                raise ValueError(f"Truncated archive member: {name}")
            files[rel] = content
    if "package.json" not in files:
        raise ValueError("Missing package/package.json")
    for name in files:
        if any(str(parent) in files for parent in PurePosixPath(name).parents if str(parent) != "."):
            raise ValueError(f"File/directory collision: {name}")
    return files


def _json(files, path, report):
    try:
        return config.json_object(files[path])
    except (ValueError, UnicodeError, KeyError) as error:
        report.add("E_JSON", path, str(error))
        return None


def _text(files, path, report):
    try:
        return files[path].decode("utf-8-sig", errors="strict").replace("\r\n", "\n").replace("\r", "\n")
    except (KeyError, UnicodeError):
        report.add("E_DOCS", path, "Missing file or invalid UTF-8")
        return ""


def _line(files, path, needle):
    data = files.get(path, b"")
    offset = data.find(needle.encode("utf-8"))
    return data[:max(0, offset)].count(b"\n") + 1


def _gate(files, prefix, namespace, report):
    asmdefs = {p: _json(files, p, report) for p in files if p.startswith(prefix) and p.endswith(".asmdef")}
    names = {}
    expected = prefix + "Editor/Requirements/" + namespace + ".Requirements.asmdef"
    if expected not in asmdefs:
        report.add("E_REQUIREMENTS", expected, "Missing canonical Requirements assembly")
    for path, asm in asmdefs.items():
        if asm is None:
            continue
        name = asm.get("name")
        if not isinstance(name, str) or (name != namespace and not name.startswith(namespace + ".")) or PurePosixPath(path).stem != name:
            report.add("E_ASMDEF", path, "Assembly name/file must be within configured namespace")
        if asm.get("rootNamespace") != name:
            report.add("E_ASMDEF", path, "rootNamespace must match assembly name")
        if isinstance(name, str) and name in names:
            report.add("E_ASMDEF", path, f"Duplicate assembly name (also {names[name]})")
        if isinstance(name, str):
            names[name] = path
        constraints = asm.get("defineConstraints", [])
        references = asm.get("references", [])
        if isinstance(constraints, list) and all(isinstance(x, str) for x in constraints):
            if any(not clause.strip() or any(not re.fullmatch(r"!?[A-Za-z_][A-Za-z0-9_]*", term.strip()) for term in clause.split("||")) for clause in constraints):
                report.add("E_ASMDEF", path, "Invalid defineConstraints expression")
        if not isinstance(constraints, list) or any(not isinstance(x, str) for x in constraints):
            report.add("E_ODIN_GATE", path, "defineConstraints must be an array of strings")
            constraints = []
        if not isinstance(references, list) or any(not isinstance(x, str) for x in references):
            report.add("E_ASMDEF", path, "references must be an array of strings")
        if path == expected:
            valid = (asm.get("includePlatforms") == ["Editor"] and not asm.get("excludePlatforms", [])
                     and asm.get("noEngineReferences") is True and references == [] and constraints == []
                     and not asm.get("precompiledReferences", []) and not asm.get("versionDefines", [])
                     and not asm.get("overrideReferences", False) and asm.get("autoReferenced") is False)
            if not valid:
                report.add("E_REQUIREMENTS", path, "Requirements must be Editor only, no engine/assembly/DLL refs or constraints/versionDefines, autoReferenced false")
            folder = prefix + "Editor/Requirements/"
            source_path = folder + "OdinInspector.cs"
            # A deliberately small accepted grammar prevents hidden nested conditions and fake comments.
            source = _text(files, source_path, report)
            code = re.sub(r"/\*.*?\*/|//[^\r\n]*", "", source, flags=re.S)
            code_lines = [x.strip() for x in code.splitlines() if x.strip()]
            if (len(code_lines) != 3 or code_lines[0] != "#if !ODIN_INSPECTOR" or
                    not code_lines[1].startswith("#error " + namespace + " needs Odin Inspector") or code_lines[2] != "#endif"):
                report.add("E_REQUIREMENTS", source_path, "Expected only #if !ODIN_INSPECTOR / #error <namespace> needs Odin Inspector / #endif")
            if any(p != source_path and p.startswith(folder) and p.endswith((".cs", ".asmref", ".dll")) for p in files):
                report.add("E_REQUIREMENTS", folder, "Requirements may contain only OdinInspector.cs")
        else:
            positive = any(x.strip() == "ODIN_INSPECTOR" for x in constraints)
            negative = any(term.strip() == "!ODIN_INSPECTOR" for clause in constraints for term in clause.split("||"))
            if not positive or negative:
                report.add("E_ODIN_GATE", path, "Require an AND-positive ODIN_INSPECTOR clause; OR-only and negative gates are invalid",
                           line=_line(files, path, "defineConstraints"))
        for key in ("includePlatforms", "excludePlatforms", "precompiledReferences"):
            values = asm.get(key, [])
            if not isinstance(values, list) or any(not isinstance(value, str) for value in values):
                report.add("E_ASMDEF", path, f"{key} must be an array of strings")
        for key in ("allowUnsafeCode", "overrideReferences", "autoReferenced", "noEngineReferences"):
            if key in asm and not isinstance(asm[key], bool):
                report.add("E_ASMDEF", path, f"{key} must be a boolean")
        version_defines = asm.get("versionDefines", [])
        if not isinstance(version_defines, list):
            report.add("E_ASMDEF", path, "versionDefines must be an array")
        else:
            for define in version_defines:
                symbol = define.get("define") if isinstance(define, dict) else None
                if not isinstance(define, dict) or any(not isinstance(define.get(key), str) for key in ("name", "expression", "define")):
                    report.add("E_ASMDEF", path, "versionDefines entries must contain string name, expression and define")
                elif not re.fullmatch(r"[A-Z][A-Z0-9_]*_SUPPORT_[A-Z0-9_]+", symbol):
                    report.add("R_DEFINE", path, f"Review pack-owned define naming: {symbol!r}", "review")
    if not asmdefs:
        report.add("E_ASMDEF", prefix + "Runtime", "No assemblies found")


def _meta(files, prefix, report, source_kind):
    relevant = {p for p in files if p.startswith(prefix) and (source_kind == "archive" or (p[len(prefix):] not in ("riseon-pack.json", "riseon-tooling.json", "CONTRIBUTING.md") and not p[len(prefix):].startswith("tools/"))) and not any(x.startswith((".", "~")) or x.endswith("~") for x in p[len(prefix):].split("/"))}
    guids = {}
    dirs = set()
    for path in relevant:
        rel = path[len(prefix):]
        dirs.update(prefix + str(x) for x in PurePosixPath(rel).parents if str(x) != ".")
    for path in sorted(relevant | dirs):
        if path.endswith(".meta"):
            base = path[:-5]
            if base not in relevant and base not in dirs:
                report.add("E_META", path, "Orphan .meta")
            try:
                text = files[path].decode("utf-8-sig")
            except UnicodeError:
                text = ""
            matches = re.findall(r"^guid: ([0-9a-f]{32})\s*$", text, re.M)
            if len(matches) != 1:
                report.add("E_META", path, "Expected one lowercase 32-hex GUID")
            elif matches[0] in guids:
                report.add("E_META", path, f"Duplicate GUID (also {guids[matches[0]]})")
            else:
                guids[matches[0]] = path
        elif path + ".meta" not in files:
            report.add("E_META", path, "Missing .meta; generate in a sandbox and commit it")


def _changelog(files, path, version, release, report):
    text = _text(files, path, report)
    headings = list(re.finditer(r"^##[ \t]+\[([^\]]+)\](?:[ \t]+-[ \t]+([^\r\n]+))?[ \t]*$", text, re.M))
    if not headings:
        report.add("E_CHANGELOG", path, "Missing version headings")
        return
    pending = []
    released = []
    for i, match in enumerate(headings):
        label, date = match[1], match[2]
        body = text[match.end():headings[i + 1].start() if i + 1 < len(headings) else len(text)]
        if label == "Unreleased" or date == "Chưa phát hành":
            pending.append((label, body))
            if label != "Unreleased":
                try:
                    semver.parse(label)
                except ValueError as error:
                    report.add("E_CHANGELOG", path, str(error))
            pending_content = re.sub(r"(?m)^\s*(?:#{1,6}[^\n]*|<!--[^\n]*-->|\[[^\]]+\]:[^\n]*)$", "", body).strip()
            if release and (label != "Unreleased" or pending_content):
                report.add("E_CHANGELOG", path, "Release contains pending changes")
        else:
            released.append((label, date))
            try:
                semver.parse(label)
                datetime.date.fromisoformat(date or "")
                if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", date or ""):
                    raise ValueError("Expected ISO date")
            except ValueError:
                report.add("E_CHANGELOG", path, f"Invalid version/date: {label} / {date}")
    if len(pending) > 1 or (pending and headings[0][1] not in ("Unreleased", pending[0][0])):
        report.add("E_CHANGELOG", path, "One pending section is allowed, before released entries")
    if release:
        if not released or released[0][0] != version:
            report.add("E_CHANGELOG", path, f"First released entry must be {version}")
    elif not pending and (not released or released[0][0] != version):
        report.add("E_CHANGELOG", path, "Version must match first release or have a pending section")


def _markdown_escaped(text, position):
    return (position - len(text[:position].rstrip("\\"))) % 2 == 1


def _markdown_blank(value):
    return "".join("\n" if char == "\n" else " " for char in value)


def _markdown_containers(content, containers, fenced):
    kept = []
    for kind, width in containers:
        if kind == "quote":
            marker = re.match(r"^ {0,3}>[ \t]?", content)
            if not marker:
                break
            content = content[marker.end():]
        elif content.strip():
            whitespace = re.match(r"[ \t]*", content)[0]
            columns, length = 0, 0
            while columns < width and length < len(whitespace):
                columns += 4 - columns % 4 if whitespace[length] == "\t" else 1
                length += 1
            if columns < width:
                break
            # A tab can straddle the container/code boundary.
            content = " " * (columns - width) + content[length:]
        kept.append((kind, width))
    opened = False
    if not fenced or kept != containers:
        while True:
            quote = re.match(r"^ {0,3}>[ \t]?", content)
            item = re.match(r"^( {0,3}(?:[-+*]|[0-9]{1,9}[.)]))([ \t]+)(?=\S)", content)
            if quote:
                content = content[quote.end():]
                kept.append(("quote", 0))
            elif item:
                width = len(item[0].expandtabs(4))
                padding = width - len(item[1])
                content = content[item.end():]
                if padding > 4:
                    width -= padding - 1
                    content = " " * (padding - 1) + content
                kept.append(("list", width))
            else:
                break
            opened = True
    return content, kept, opened


def _markdown_blocks(text):
    """Classify code after quote/list containers, preserving source offsets."""
    lines, boundaries, headings = [], {len(text)}, []
    offset, containers = 0, []
    fence, paragraph, indented = None, False, False
    for line in text.splitlines(keepends=True):
        content, current, opened = _markdown_containers(line.rstrip("\r\n"), containers, bool(fence))
        # A missing container prefix can continue an existing paragraph.
        interrupt = re.match(r"^ {0,3}(?:#{1,6}(?:[ \t]+|$)|`{3,}|~{3,}|>|"
                             r"(?:[-+*]|1[.)])[ \t]+\S|(?:[-*_][ \t]*){3,}$)", content)
        lazy = (paragraph and not fence and not opened and current != containers
                and content.strip() and not interrupt)
        if lazy:
            current = containers
        elif current != containers or opened:
            fence, paragraph, indented = None, False, False
            boundaries.add(offset)
        containers = current
        marker = re.match(r"^ {0,3}(`{3,}|~{3,})(.*)$", content)
        heading = re.match(r"^ {0,3}#{1,6}(?:[ \t]+|$)", content)
        indentation = len(re.match(r"[ \t]*", content)[0].expandtabs(4))
        code = bool(fence) or (indentation >= 4 and (indented or not paragraph))
        if fence:
            if marker and marker[1][0] == fence[0] and len(marker[1]) >= len(fence) and not marker[2].strip():
                fence = None
        elif not code and marker and (marker[1][0] != "`" or "`" not in marker[2]):
            fence, code = marker[1], True
        if code:
            lines.append(_markdown_blank(line))
            boundaries.update([offset, offset + len(line)])
            indented = indentation >= 4 and not marker and not fence
            paragraph = False
        else:
            lines.append(line)
            if heading:
                value = content[heading.end():]
                headings.append(re.sub(r"[ \t]+#+[ \t]*$", "", value))
            if not content.strip() or heading:
                boundaries.update([offset, offset + len(line)])
                paragraph = False
            else:
                paragraph = True
            indented = False
        offset += len(line)
    return "".join(lines), sorted(boundaries), headings


def _markdown_code_spans(text, boundaries):
    """Index candidates; only spans reached by the inline parser are consumed."""
    spans = list(re.finditer(r"`+", text))
    result, index = {}, 0
    for limit in boundaries:
        while index < len(spans) and spans[index].start() < limit:
            opening = spans[index]
            if _markdown_escaped(text, opening.start()):
                index += 1
                continue
            closing = next((j for j in range(index + 1, len(spans))
                            if spans[j].start() < limit and spans[j][0] == opening[0]), None)
            if closing is None:
                index += 1
                continue
            end = spans[closing]
            code = text[opening.end():end.start()].replace("\r\n", " ").replace("\r", " ").replace("\n", " ")
            if code.startswith(" ") and code.endswith(" ") and code.strip(" "):
                code = code[1:-1]
            result[opening.start()] = (end.end(), code)
            index += 1
    return result


def _markdown_inline(text, boundaries):
    result, offset = [], 0
    for start, (end, _) in _markdown_code_spans(text, boundaries).items():
        if start < offset:
            continue
        result.extend([text[offset:start], _markdown_blank(text[start:end])])
        offset = end
    result.append(text[offset:])
    return "".join(result)


def _markdown_unescape(value):
    return html.unescape(re.sub(r"\\([" + re.escape(string.punctuation) + r"])", r"\1", value))


def _markdown_destination(text, position):
    """Read an inline destination/title after its opening parenthesis."""
    position += 1
    while position < len(text) and text[position].isspace():
        position += 1
    start, depth = position, 0
    if position < len(text) and text[position] == "<":
        position += 1
        start = position
        while position < len(text):
            char = text[position]
            if char == "\\" and position + 1 < len(text) and text[position + 1] in string.punctuation:
                position += 2
                continue
            if char in "<\r\n":
                return None
            if char == ">":
                break
            position += 1
        if position == len(text):
            return None
        destination = text[start:position]
        position += 1
    else:
        while position < len(text):
            char = text[position]
            if char == "\\" and position + 1 < len(text) and text[position + 1] in string.punctuation:
                position += 2
                continue
            if char.isspace() or ord(char) < 32 or (char == ")" and depth == 0):
                break
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
            position += 1
        if depth:
            return None
        destination = text[start:position]
    end = position
    while position < len(text) and text[position].isspace():
        position += 1
    if position < len(text) and text[position] == ")":
        return position + 1, _markdown_unescape(destination)
    if position == end or position == len(text) or text[position] not in "\"'(":
        return None
    closing = ")" if text[position] == "(" else text[position]
    position += 1
    while position < len(text):
        char = text[position]
        if char == "\\" and position + 1 < len(text) and text[position + 1] in string.punctuation:
            position += 2
            continue
        if char == closing:
            break
        if closing == ")" and char == "(":
            return None
        position += 1
    if position == len(text):
        return None
    position += 1
    while position < len(text) and text[position].isspace():
        position += 1
    if position < len(text) and text[position] == ")":
        return position + 1, _markdown_unescape(destination)
    return None


def _markdown_flanking(text, start, end, marker):
    before, after = text[start - 1:start], text[end:end + 1]
    before_space, after_space = not before or before.isspace(), not after or after.isspace()
    before_punct = bool(before) and (before in string.punctuation or unicodedata.category(before)[0] in "PS")
    after_punct = bool(after) and (after in string.punctuation or unicodedata.category(after)[0] in "PS")
    left = not after_space and (not after_punct or before_space or before_punct)
    right = not before_space and (not before_punct or after_space or after_punct)
    if marker == "_":
        return left and (not right or before_punct), right and (not left or after_punct)
    return left, right


def _markdown_emphasis(tokens):
    stack = []
    for index, token in enumerate(tokens):
        if token[0] != "delimiter":
            continue
        _, marker, _, can_open, can_close = token
        if can_close:
            while token[2]:
                found = next((i for i in range(len(stack) - 1, -1, -1)
                              if tokens[stack[i]][1] == marker
                              and not ((can_open or tokens[stack[i]][4])
                                       and (tokens[stack[i]][2] + token[2]) % 3 == 0
                                       and (tokens[stack[i]][2] % 3 or token[2] % 3))), None)
                if found is None:
                    break
                opener = tokens[stack[found]]
                used = 2 if min(opener[2], token[2]) >= 2 else 1
                opener[2] -= used
                token[2] -= used
                del stack[found + int(bool(opener[2])):]
        if can_open and token[2]:
            stack.append(index)
    return "".join(token[1] * token[2] if token[0] == "delimiter" else token[1] for token in tokens)


def _markdown_parse(text, boundaries):
    """Return rendered inline text and link destinations with source offsets."""
    code = _markdown_code_spans(text, boundaries)
    tokens, brackets, links, rendered = [], [], [], []
    position, block_start = 0, 0
    for limit in boundaries:
        while position < limit:
            char = text[position]
            if position in code:
                end, value = code[position]
                tokens.append(["text", value])
                position = end
                continue
            if char == "\\" and position + 1 < limit and text[position + 1] in string.punctuation:
                tokens.append(["text", text[position + 1]])
                position += 2
                continue
            if char == "&":
                entity = re.match(r"&(?:#[xX][0-9a-fA-F]{1,6}|#[0-9]{1,7}|[A-Za-z][A-Za-z0-9]{1,31});", text[position:limit])
                if entity:
                    tokens.append(["text", html.unescape(entity[0])])
                    position += len(entity[0])
                    continue
            if char in "*_":
                end = position + 1
                while end < limit and text[end] == char:
                    end += 1
                can_open, can_close = _markdown_flanking(text[block_start:limit], position - block_start, end - block_start, char)
                tokens.append(["delimiter", char, end - position, can_open, can_close])
                position = end
                continue
            image = char == "!" and text[position + 1:position + 2] == "["
            if char == "[" or image:
                brackets.append((len(tokens), position, image, True))
                tokens.append(["text", "![" if image else "["])
                position += 2 if image else 1
                continue
            if char == "]" and brackets:
                token_index, start, image, active = brackets.pop()
                destination = (_markdown_destination(text[:limit], position + 1)
                               if active and text[position + 1:position + 2] == "(" else None)
                if destination:
                    end, target = destination
                    # Emphasis inside a label cannot pair with delimiters outside it.
                    label = _markdown_emphasis(tokens[token_index + 1:])
                    tokens[token_index:] = [["text", label]]
                    links.append((start, target))
                    if not image:
                        brackets = [(i, s, img, enabled and img) for i, s, img, enabled in brackets]
                    position = end
                    continue
            tokens.append(["text", char])
            position += 1
        rendered.append(_markdown_emphasis(tokens))
        tokens, brackets = [], []
        block_start = limit
    return "".join(rendered), sorted(links)


def _markdown_visible(text):
    """Mask code regions; retain newlines/offsets for link diagnostics."""
    visible, boundaries, _ = _markdown_blocks(text)
    return _markdown_inline(visible, boundaries)


def _markdown_anchors(text):
    _, _, headings = _markdown_blocks(text)
    counts = {}
    for heading in headings:
        content = _markdown_parse(heading, [len(heading)])[0]
        base = re.sub(r"[^\w\- ]", "", content.strip().lower()).replace(" ", "-")
        slug = base
        while slug in counts:
            counts[base] += 1
            slug = f"{base}-{counts[base]}"
        counts[slug] = 0
    return counts


def _docs(files, prefix, manifest, repository, folder, report):
    path = prefix + "README.md"
    text = _text(files, path, report)
    sections = ["Mục lục", "Yêu cầu", "Cài đặt", "Tổng quan", "Hướng dẫn nhanh", "Thành phần", "Lịch sử thay đổi", "Giấy phép"]
    for section in sections:
        if not re.search(r"(?mi)^#{1,6}\s+" + re.escape(section) + r"\s*$", text):
            report.add("E_DOCS", path, f"Missing section: {section}")
    if "Odin" not in text:
        report.add("E_DOCS", path, "Requirements must describe licensed Odin installation")
    start, end = "<!-- riseon:self-install -->", "<!-- /riseon:self-install -->"
    if text.count(start) != 1 or text.count(end) != 1 or text.find(start) > text.find(end):
        report.add("E_SELF_INSTALL", path, "Expected one paired riseon:self-install marker")
    else:
        block = text.split(start, 1)[1].split(end, 1)[0]
        entries = re.findall(r'"(' + re.escape(manifest.get("name", "")) + r')"\s*:\s*"([^"\r\n]+)"', block)
        if len(entries) != 1 or entries[0][1] != manifest.get("version"):
            report.add("E_SELF_INSTALL", path, "Self-install ID/version must match package.json")
    for name, version in manifest.get("dependencies", {}).items():
        if name not in text:
            report.add("R_DEP_DOCS", path, f"Review dependency table/install instructions for {name}", "review")
    if repository:
        base = f"https://github.com/{repository}"
        tag = f"v{manifest.get('version')}" if folder == "." else f"{manifest.get('name')}/{manifest.get('version')}"
        expected = f"{base}/blob/{tag}/" + ("" if folder == "." else urllib.parse.quote(folder) + "/") + "README.md"
        if manifest.get("documentationUrl") != expected:
            report.add("E_DOC_URL", prefix + "package.json", f"Expected documentationUrl {expected}")
        repo_meta = manifest.get("repository")
        expected_meta = {"type": "git", "url": base + ".git"}
        if folder != ".":
            expected_meta["directory"] = folder
        if repo_meta != expected_meta:
            report.add("E_REPOSITORY", prefix + "package.json", f"Expected repository {expected_meta}")
        git_url = base + ".git" + ("" if folder == "." else "?path=/" + urllib.parse.quote(folder))
        if git_url not in text or "file:" not in text:
            report.add("E_DOCS", path, "Document Git and local installation with the package folder")
    for match in re.finditer(r'https://[^\s<>`"\)]+\.git(?:\?[^\s<>`"\)#]*)?#([^\s<>`"\)]+)', text):
        ref = match[1]
        candidate = ref[1:] if ref.startswith("v") else ref.rsplit("/", 1)[-1]
        try:
            semver.parse(candidate)
        except ValueError:
            continue
        report.add("E_GIT_URL", path, "Installation Git URL must not pin a version tag", line=text[:match.start()].count("\n") + 1)
    license_text = _text(files, prefix + "LICENSE.md", report)
    if "MIT" not in license_text or "RiseOn Game Studio" not in license_text:
        report.add("E_LICENSE", prefix + "LICENSE.md", "Expected MIT license for RiseOn Game Studio")
    directories = {str(parent) for name in files for parent in PurePosixPath(name).parents}
    for doc_path, data in files.items():
        if not doc_path.startswith(prefix) or not doc_path.endswith(".md"):
            continue
        try:
            doc = data.decode("utf-8-sig")
        except UnicodeError:
            report.add("E_DOCS", doc_path, "Invalid UTF-8")
            continue
        visible, boundaries, _ = _markdown_blocks(doc)
        _, links = _markdown_parse(visible, boundaries)
        for offset, target in links:
            parts = urllib.parse.urlsplit(target)
            if parts.scheme or parts.netloc or target.startswith("//"):
                continue
            relative, fragment = urllib.parse.unquote(parts.path), urllib.parse.unquote(parts.fragment)
            display = urllib.parse.unquote(target)
            dest = str(PurePosixPath(doc_path).parent / relative) if relative else doc_path
            dest = os.path.normpath(dest).replace("\\", "/")
            if dest not in files and dest not in directories:
                report.add("E_DOC_LINK", doc_path, f"Missing relative link: {display}", line=doc[:offset].count("\n") + 1)
            elif fragment and dest in files and dest.endswith(".md"):
                destination = files[dest].decode("utf-8-sig", errors="replace")
                if fragment not in _markdown_anchors(destination) and not re.search(r'(?:id|name)=["\x27]' + re.escape(fragment) + r'["\x27]', _markdown_visible(destination)):
                    report.add("E_DOC_LINK", doc_path, f"Missing Markdown anchor: {display}", line=doc[:offset].count("\n") + 1)


class Registry:
    """Exact-version dependency closure. Fetch is injectable for offline fixtures."""
    def __init__(self, registries=None, fetch=None):
        self.registries = config.REGISTRIES if registries is None else registries
        self.fetch = fetch or self._fetch
        self.cache = {}

    @staticmethod
    def _fetch(url):
        request = urllib.request.Request(url, headers={"User-Agent": "riseon-check/1"})
        with urllib.request.urlopen(request, timeout=30) as response:
            raw = response.read(8 * 1024 * 1024 + 1)
        if len(raw) > 8 * 1024 * 1024:
            raise ValueError("Packument budget exceeded")
        return config.json_object(raw)

    def check(self, dependencies, report, path, seen=None):
        seen = set() if seen is None else seen
        for name, version in dependencies.items():
            if (name, version) in seen:
                continue
            seen.add((name, version))
            if len(seen) > 512:
                report.add("E_DEP_FETCH", path, "Dependency graph budget exceeded")
                return
            if name.startswith("com.unity.modules."):
                if name not in config.UNITY_MODULES or version != "1.0.0":
                    report.add("E_DEP_MISSING", path, f"Unknown Unity {config.UNITY_VERSION} module/version: {name}@{version}")
                continue
            try:
                base = config.registry_for(name, self.registries)
                key = base, name
                if key not in self.cache:
                    self.cache[key] = self.fetch(base.rstrip("/") + "/" + urllib.parse.quote(name, safe=""))
                doc = self.cache[key]
                if not isinstance(doc, dict) or doc.get("name") != name or not isinstance(doc.get("versions"), dict):
                    raise ValueError("Malformed packument")
                item = doc["versions"].get(version)
                if item is None:
                    report.add("E_DEP_MISSING", path, f"Registry has no {name}@{version}")
                    continue
                if not isinstance(item, dict) or item.get("name") != name or item.get("version") != version:
                    raise ValueError("Dependency manifest identity mismatch")
                nested = item.get("dependencies", {})
                if not valid_dependencies(nested):
                    raise ValueError("Dependency manifest has invalid exact-version dependencies")
                self.check(nested, report, path, seen)
            except urllib.error.HTTPError as error:
                report.add("E_DEP_MISSING" if error.code == 404 else "E_DEP_FETCH", path, f"{name}@{version}: HTTP {error.code}")
            except (OSError, ValueError, TypeError, KeyError, RecursionError):
                report.add("E_DEP_FETCH", path, f"{name}@{version}: network/schema/mapping failure; dependency was not verified")


def valid_dependencies(deps):
    if not isinstance(deps, dict):
        return False
    try:
        for name, version in deps.items():
            if not isinstance(name, str) or not re.fullmatch(r"[a-z0-9][a-z0-9._-]*", name):
                return False
            semver.parse(version)
    except ValueError:
        return False
    return True


def validate_files(files, *, source="memory", repository=None, release=False, pack=None,
                   expected_name=None, expected_version=None, package_folder=None,
                   profile="riseon", network=False, registry=None, tag=None, source_kind="worktree"):
    if source_kind not in ("worktree", "ref", "archive"):
        raise ValueError("Unknown source kind")
    report = Report(source)
    if repository and (not isinstance(repository, str) or not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository)):
        report.add("E_CONFIG", "riseon-pack.json", "Invalid repository owner/repo")
        repository = None
    if package_folder:
        try:
            config.package_path(package_folder)
        except ValueError as error:
            report.add("E_CONFIG", "package.json", str(error))
    settings = None
    if "riseon-pack.json" in files:
        try:
            settings = config.load(files["riseon-pack.json"])
        except (ValueError, UnicodeError) as error:
            report.add("E_CONFIG", "riseon-pack.json", str(error))
        if settings:
            if repository and repository != settings["repository"]:
                report.add("E_CONFIG", "riseon-pack.json", "Repository argument differs from config")
            repository = repository or settings["repository"]
    paths = [p for p in files if PurePosixPath(p).name == "package.json"]
    manifests = {p: _json(files, p, report) for p in paths}
    discovered = []
    for path, manifest in manifests.items():
        depth = path.count("/")
        if depth > 1:
            report.add("E_PACKAGE_LAYOUT", path, "Package must be at root or one level deep")
        else:
            discovered.append((path, manifest))
    if not discovered:
        report.add("E_PACKAGE_LAYOUT", "package.json", "No packages found")
    if "package.json" in manifests and len(discovered) > 1:
        report.add("E_PACKAGE_LAYOUT", "package.json", "Cannot mix root and subpackages")
    if settings:
        actual = {(str(PurePosixPath(p).parent), m.get("name")) for p, m in discovered if m and isinstance(m.get("name"), str)}
        configured = {(x["path"], x["name"]) for x in settings["packages"]}
        if actual != configured:
            report.add("E_CONFIG", "riseon-pack.json", "Configured package paths/names differ from tree")
    names = set()
    selected = 0
    registry = registry or Registry(settings.get("registries") if settings else None)
    for manifest_path, manifest in discovered:
        if manifest is None:
            continue
        name, version = manifest.get("name"), manifest.get("version")
        if isinstance(name, str) and name in names:
            report.add("E_PACKAGE_LAYOUT", manifest_path, "Duplicate package name")
        if isinstance(name, str):
            names.add(name)
        if pack and name != pack:
            continue
        selected += 1
        prefix = manifest_path[:-len("package.json")]
        folder = package_folder or str(PurePosixPath(manifest_path).parent)
        report.packages.append({"name": name, "version": version, "path": folder})
        if not isinstance(name, str) or not re.fullmatch(r"[a-z0-9][a-z0-9._-]*", name):
            report.add("E_METADATA", manifest_path, "Invalid lowercase package ID")
            name = ""
        if profile == "vendor" and name.startswith("com.riseon."):
            report.add("E_CONFIG", manifest_path, "Vendor profile cannot exempt RiseOn source")
        try:
            semver.parse(version)
        except ValueError as error:
            report.add("E_VERSION", manifest_path, str(error))
        if expected_name and name != expected_name:
            report.add("E_METADATA", manifest_path, f"Expected package {expected_name}")
        if expected_version and version != expected_version:
            report.add("E_VERSION", manifest_path, f"Expected version {expected_version}")
        if tag:
            expected_tag = f"v{version}" if folder == "." else f"{name}/{version}"
            if tag != expected_tag:
                report.add("E_TAG", manifest_path, f"Expected tag {expected_tag}")
        deps = manifest.get("dependencies", {})
        deps_valid = valid_dependencies(deps)
        if not deps_valid:
            report.add("E_DEP_VERSION", manifest_path, "Dependencies must map package IDs to exact UPM versions")
            deps = {}
        if profile == "riseon":
            if not name.startswith("com.riseon."):
                report.add("E_METADATA", manifest_path, "Expected com.riseon.* package")
            raw = json.dumps(manifest)
            if re.search(r"PackageName|packagename|YOUR_|TODO|<[^>]+>|YYYY-MM-DD", raw):
                report.add("E_METADATA", manifest_path, "Unfilled metadata placeholder")
            for key in ("displayName", "description", "unity"):
                if not isinstance(manifest.get(key), str) or not manifest[key].strip():
                    report.add("E_METADATA", manifest_path, f"Missing {key}")
            namespace = None
            if settings:
                namespace = next((x["namespace"] for x in settings["packages"] if x["name"] == name), None)
            if not namespace:
                candidates = [(p, _json(files, p, report)) for p in files
                              if p.startswith(prefix + "Editor/Requirements/") and p.endswith(".Requirements.asmdef")]
                candidates = [(p, m.get("name")) for p, m in candidates if m is not None]
                if len(candidates) == 1:
                    path, candidate = candidates[0]
                    if isinstance(candidate, str) and re.fullmatch(r"RiseOn(?:\.[A-Za-z_][A-Za-z0-9_]*)+\.Requirements", candidate):
                        namespace = candidate.removesuffix(".Requirements")
                    else:
                        report.add("E_ASMDEF", path, "Requirements name must be a canonical RiseOn namespace string")
            if not namespace:
                report.add("E_CONFIG", "riseon-pack.json", "Specify package namespace (or supply canonical Requirements)")
            else:
                _gate(files, prefix, namespace, report)
            if not repository:
                report.add("E_CONFIG", "riseon-pack.json", "Specify repository owner/repo using config or --repository")
            for path, data in files.items():
                if not path.startswith(prefix) or not path.endswith(".cs"):
                    continue
                for issue in bytes_format.inspect(data):
                    report.add("E_CS_FORMAT", path, issue.message, line=data[:issue.offset].count(b"\n") + 1, byte_offset=issue.offset)
                text = data.decode("utf-8-sig", errors="replace")
                # Syntax-like matches stay review evidence: comments/strings/semantic API need a compiler.
                for pattern, code, message in [
                    (r"(?m)^\s*#else\b", "R_PREPROCESSOR", "Review #else; compile all supported branches in Editor"),
                    (r"\b(?:Obsolete|FormerlySerializedAs|MovedFrom)(?:Attribute)?\s*\(", "R_COMPAT", "Review forbidden compatibility attribute"),
                    (r"\bpublic\s+(?:static\s+)?(?:class|struct|interface|enum)\b", "R_PUBLIC_API", "Record consumers or intended extension contract for public types"),
                    (r"\bcatch\s*\(|\b(?:Task|UniTask)\.Delay\s*\(", "R_FAILURE", "Review error handling/timeouts and failure table"),
                ]:
                    match = re.search(pattern, text)
                    if match:
                        report.add(code, path, message, "review", text[:match.start()].count("\n") + 1)
            _meta(files, prefix, report, source_kind)
            _changelog(files, prefix + "CHANGELOG.md", version, release, report)
            safe_manifest = dict(manifest, name=name, dependencies=deps)
            _docs(files, prefix, safe_manifest, repository, folder, report)
        if release or network:
            report.network_checked = True
            registry.check(deps, report, manifest_path)
        else:
            report.add("R_DEP_OFFLINE", manifest_path, "Registry dependency closure was not checked; release requires online verification", "review")
    if pack and selected == 0:
        report.add("E_PACKAGE_LAYOUT", "package.json", f"Selected package not found: {pack}")
    # GUID uniqueness and assembly names must also hold across sibling packages.
    guid_paths, assembly_paths = {}, {}
    for path, data in files.items():
        if path.endswith(".meta"):
            match = re.search(rb"(?m)^guid: ([0-9a-f]{32})\s*$", data)
            if match:
                if match[1] in guid_paths:
                    report.add("E_META", path, f"Cross-tree duplicate GUID (also {guid_paths[match[1]]})")
                guid_paths[match[1]] = path
        elif path.endswith(".asmdef"):
            asm = _json(files, path, report)
            if asm and isinstance(asm.get("name"), str):
                name = asm["name"]
                if name in assembly_paths:
                    report.add("E_ASMDEF", path, f"Cross-tree duplicate assembly name (also {assembly_paths[name]})")
                assembly_paths[name] = path
    return report
