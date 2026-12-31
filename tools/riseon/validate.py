"""Read-only validation of worktrees, raw Git trees and bounded npm archives."""
import datetime
import gzip
import io
import json
import os
import re
import tarfile
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import unicodedata
import zlib
from dataclasses import asdict, dataclass, field
from pathlib import Path, PurePosixPath

from .git_process import run_git
from . import REVISION, asset_import, bytes_format, config, dotnet_sdk, markdown, prose_encoding, semver
if __package__ == "tools.riseon":
    from ..rename.rename import MAPPING as RENAME_MAPPING, namespace_name, sdk_name, sdk_classes
else:
    from rename.rename import MAPPING as RENAME_MAPPING, namespace_name, sdk_name, sdk_classes
from . import markdown_structure, package_export

VIETNAMESE_MARKS = prose_encoding.VIETNAMESE_MARKS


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
    return run_git(*args, root=repo, capture_output=True, check=True, timeout=120).stdout


def read_worktree(root):
    """Read current bytes of Git index members, or full source outside Git."""
    root = Path(root).resolve()
    if any((parent / ".git").exists() for parent in (root, *root.parents)):
        # The index defines ownership; workspace checkouts/caches are not sources.
        # Staged additions and ignored tracked files still use their current bytes.
        paths = set(_git(root, "ls-files", "--cached", "-z", "--", ".").decode("utf-8", errors="strict").split("\0")) - {""}
        return _read_source_paths(root, paths)
    return read_directory(root)


def read_directory(root):
    """Read an explicitly selected physical source without applying Git ignores."""
    root = Path(root).resolve()
    paths = set()
    for folder, dirs, leaves in os.walk(root, followlinks=False):
        for name in dirs + leaves:
            path = Path(folder) / name
            if path.is_symlink():
                raise ValueError(f"Symlink is not allowed: {path.relative_to(root)}")
        paths.update((Path(folder) / name).relative_to(root).as_posix() for name in leaves)
    return _read_source_paths(root, paths)


def _read_source_paths(root, paths):
    files, total = {}, 0
    for rel in sorted(paths):
        if not safe_path(rel):
            raise ValueError(f"Invalid source path: {rel}")
        path = root / rel
        if any(p.is_symlink() for p in (path, *path.parents) if p != root.parent):
            raise ValueError(f"Symlink is not allowed: {rel}")
        if not path.exists():
            continue  # A tracked deletion is absent from the proposed snapshot.
        if not path.is_file():
            raise ValueError(f"Non-regular source path: {rel}")
        if secret_path(rel):
            raise ValueError(f"Credential-like file is not allowed: {rel}")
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
    sizes = run_git("cat-file", "--batch-check=%(objectsize)", root=root,
        input=b"\n".join(objects) + b"\n", capture_output=True, check=True, timeout=120).stdout
    values = [int(x) for x in sizes.splitlines()]
    if any(x > config.MAX_FILE_BYTES for x in values) or sum(values) > config.MAX_TOTAL_BYTES:
        raise ValueError("Git blob budget exceeded")
    if not objects:
        return {}
    data = run_git("cat-file", "--batch", root=root,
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
    # Small package archives stay in memory; large inputs still spill to disk.
    with tempfile.SpooledTemporaryFile(max_size=1024 * 1024) as uncompressed:
        try:
            with gzip.open(path, "rb") as compressed:
                expanded = 0
                while chunk := compressed.read(1024 * 1024):
                    expanded += len(chunk)
                    if expanded > config.MAX_ARCHIVE_TOTAL_BYTES:
                        raise ValueError("Archive total decompression budget exceeded")
                    uncompressed.write(chunk)
        except zlib.error as error:
            raise ValueError("Invalid archive DEFLATE payload") from error
        if expanded % tarfile.BLOCKSIZE:
            raise ValueError("Truncated tar block")
        uncompressed.seek(0)
        with tarfile.open(fileobj=uncompressed, mode="r:") as archive:
            for count, member in enumerate(archive, 1):
                if count > config.MAX_FILES:
                    raise ValueError("Archive member count exceeded")
                name = member.name.rstrip("/") if member.isdir() else member.name
                while name.startswith("./"):
                    name = name[2:]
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
                if member.size < 0 or member.size > config.MAX_ARCHIVE_FILE_BYTES or total > config.MAX_ARCHIVE_TOTAL_BYTES:
                    raise ValueError("Archive decompression budget exceeded")
                rel = name[len("package/"):]
                if secret_path(rel):
                    raise ValueError(f"Credential-like archive member: {rel}")
                # The header size was bounded above. Reading with the global 1 GiB
                # limit makes BufferedReader reserve that much for every tiny file.
                content = archive.extractfile(member).read(member.size + 1)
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
            if (len(code_lines) != 3 or code_lines[0] != "#if !ODIN_INSPECTOR_4_1" or
                    not code_lines[1].startswith("#error " + namespace + " needs Odin Inspector") or code_lines[2] != "#endif"):
                report.add("E_REQUIREMENTS", source_path, "Expected only #if !ODIN_INSPECTOR_4_1 / #error <namespace> needs Odin Inspector / #endif")
            if any(p != source_path and p.startswith(folder) and p.endswith((".cs", ".asmref", ".dll")) for p in files):
                report.add("E_REQUIREMENTS", folder, "Requirements may contain only OdinInspector.cs")
        else:
            positive = any(x.strip() == "ODIN_INSPECTOR_4_1" for x in constraints)
            negative = any(term.strip() == "!ODIN_INSPECTOR_4_1" for clause in constraints for term in clause.split("||"))
            if not positive or negative:
                report.add("E_ODIN_GATE", path, "Require an AND-positive ODIN_INSPECTOR_4_1 clause; OR-only and negative gates are invalid",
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
                if (isinstance(define, dict) and isinstance(define.get("name"), str)
                        and define["name"].startswith("com.riseon.") and symbol in constraints):
                    manifest = _json(files, prefix + "package.json", report) or {}
                    if isinstance(manifest.get("dependencies"), dict) and define["name"] in manifest["dependencies"]:
                        report.add("E_OPTIONAL_DEPENDENCY", path,
                                   "Optional module uses versionDefines/defineConstraints; remove " + define["name"] + " from package dependencies")
    if not asmdefs:
        report.add("E_ASMDEF", prefix + "Runtime", "No assemblies found")
    _module_ranges(files, prefix, asmdefs, report)
    _undeclared_packages(files, prefix, asmdefs, report)


def _module_ranges(files, prefix, asmdefs, report):
    """The optional-pack range written in editor code must be the one that switches the module's assembly on."""
    gates = {}
    for path in asmdefs:
        asm = _json(files, path, report) or {}
        for define in asm.get("versionDefines") or [] if isinstance(asm.get("versionDefines"), list) else []:
            if isinstance(define, dict) and define.get("define") in (asm.get("defineConstraints") or []):
                match = re.fullmatch(r"\[([0-9.]+),([0-9.]+)\)", str(define.get("expression")).replace(" ", ""))
                if match:
                    gates.setdefault(define.get("name"), match.groups())
    for path in sorted(files):
        if not path.startswith(prefix) or not path.endswith(".cs") or "/Tests/" in "/" + path:
            continue
        text = files[path].decode("utf-8-sig", "replace")
        named = {name for name in re.findall(r'"(com\.riseon\.[a-z0-9.]+)"', text) if name in gates}
        if len(named) != 1:
            continue
        name = named.pop()
        low, high = gates[name]
        wrong = [f">={a} <{b}" for a, b in re.findall(r">=\s*([0-9]+\.[0-9.]+)\s*<\s*([0-9]+\.[0-9.]+[0-9])", text) if (a, b) != (low, high)]
        wrong += [major + ".x" for major in re.findall(r"(?:\^|\\A)\(?([0-9]+)\)?\\\.", text) if major != low.split(".")[0]]
        if wrong:
            report.add("E_MODULE_RANGE", path, f"{name} is accepted as {', '.join(wrong)} here, but the module's asmdef needs >={low} <{high}")


# Unity's templates install these packages, so a missing declaration only shows up in a project that does not have them.
DIRECT_REFERENCES = {
    "UnityEngine.UI": "com.unity.ugui", "GUID:2bafac87e7f4b9b418d9448d219b01ab": "com.unity.ugui",
    "Unity.TextMeshPro": "com.unity.ugui", "GUID:6055be8ebefd69e48b49212b09b47b2f": "com.unity.ugui",
}


def _undeclared_packages(files, prefix, asmdefs, report):
    """Every package that non-test code compiles against is a dependency, unless versionDefines makes it optional."""
    manifest = _json(files, prefix + "package.json", report) or {}
    declared = manifest.get("dependencies") if isinstance(manifest.get("dependencies"), dict) else {}
    assemblies = {str(PurePosixPath(path).parent): (path, _json(files, path, report) or {}) for path in asmdefs}

    def needed(path, asm, package, reason):
        optional = asm.get("versionDefines") if isinstance(asm.get("versionDefines"), list) else []
        if package not in declared and not any(isinstance(x, dict) and x.get("name") == package for x in optional):
            report.add("E_DEP_UNDECLARED", path, f"{reason} needs {package} in package.json dependencies")

    for path, asm in assemblies.values():
        if "/Tests/" in "/" + path:
            continue
        references = asm.get("references") if isinstance(asm.get("references"), list) else []
        for package in sorted({DIRECT_REFERENCES[x] for x in references if isinstance(x, str) and x in DIRECT_REFERENCES}):
            needed(path, asm, package, "This assembly's reference")
    json_users = {}
    for path in sorted(files):
        if not path.startswith(prefix) or not path.endswith(".cs") or "/Tests/" in "/" + path or "~/" in path:
            continue
        if re.search(rb"^\s*using\s+(?:static\s+|\w+\s*=\s*)?(?:global::)?Newtonsoft\.Json\b", files[path], re.M):
            owner = next((str(x) for x in PurePosixPath(path).parents if str(x) in assemblies), None)
            if owner is not None:
                json_users.setdefault(owner, path)
    for owner, path in json_users.items():
        needed(path, assemblies[owner][1], "com.unity.nuget.newtonsoft-json", "using Newtonsoft.Json")


def _androidlib_content(path):
    return any(parent.name.endswith(".androidlib") for parent in PurePosixPath(path).parents)


def _gradle(files, prefix, report):
    for path in sorted(files):
        if not path.startswith(prefix) or not _androidlib_content(path) or not path.endswith((".gradle", ".gradle.kts")):
            continue
        text = files[path].decode("utf-8-sig", "replace")
        if re.search(r"^\s*compileSdk(?:Version)?[\s=(]+[\"']?(?:android-)?\d", text, re.M):
            report.add("E_COMPILE_SDK", path, "Hard-coded compileSdkVersion fails when Unity's SDK lacks that platform; "
                       "use rootProject.project(':unityLibrary').android.compileSdkVersion")


def _tooling_path(path):
    return path in ("riseon-pack.json", "riseon-tooling.json", "CONTRIBUTING.md", "tools") or path.startswith("tools/")


def _meta(files, prefix, report, source_kind):
    # The same import policy applies to Git, filesystem and archive bytes.
    paths = {p for p in files if p.startswith(prefix)}
    present = paths | {prefix + str(parent) for p in paths
                       for parent in PurePosixPath(p[len(prefix):]).parents if str(parent) != "."}
    relevant = set()
    for path in paths:
        rel = path[len(prefix):]
        if any(x.startswith((".", "~")) or x.endswith("~") for x in rel.split("/")):
            continue
        base = path[:-5] if path.endswith(".meta") else path
        if _tooling_path(base[len(prefix):]) and (not path.endswith(".meta") or base in present):
            continue
        relevant.add(path)
    guids = {}
    dirs = set()
    for path in relevant:
        rel = path[len(prefix):]
        dirs.update(prefix + str(x) for x in PurePosixPath(rel).parents if str(x) != ".")
    for path in sorted(relevant | dirs):
        if _tooling_path(path[len(prefix):]) and not path.endswith(".meta"):
            continue
        # Unity imports an Android library folder as one plugin asset.
        if _androidlib_content(path):
            continue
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


def _readme_dependencies(text, manifest, path, report):
    """package.json owns dependency versions; the install block owns the registries a game needs for them."""
    start, end = "<!-- riseon:self-install -->", "<!-- /riseon:self-install -->"
    dependencies = manifest.get("dependencies", {})
    if not isinstance(dependencies, dict):
        return
    blocks = re.findall(re.escape(start) + "(.*?)" + re.escape(end), text, re.S)
    scopes = [scope for block in blocks for array in re.findall(r'"scopes"\s*:\s*\[([^\]]*)\]', block)
              for scope in re.findall(r'"([^"]+)"', array)]
    missing = [name for name in dependencies if not name.startswith("com.unity.")
               and not any(name == scope or name.startswith(scope + ".") for scope in scopes)]
    if missing:
        report.add("E_SELF_INSTALL", path, "Self-install block needs scopedRegistries covering " + ", ".join(sorted(missing)))
    names = "|".join([re.escape(name) for name in sorted(dependencies, key=len, reverse=True)] + [r"com\.riseon(?:\.[a-z0-9]+)+"])
    versioned = re.compile(r"(?<![\w.-])(" + names + r")(?![\w-]|\.\w)(?:`?\]\([^)\s]*\))?"
                           r"(?:[\s`'\"\[\]|:,@=<>~^()*-]|\b(?:versions?|in|at|from)\b)*v?\d+\.(?:\d+|x\b)")
    outside = re.sub(re.escape(start) + ".*?" + re.escape(end), lambda match: "\n" * match[0].count("\n"), text, flags=re.S)
    for number, line in enumerate(outside.split("\n"), 1):
        for match in versioned.finditer(line):
            report.add("E_DEP_VERSION", path, f"README must not state the version of {match[1]}; package.json has it", line=number)


def _docs(files, prefix, manifest, repository, folder, report):
    path = prefix + "README.md"
    text = _text(files, path, report)
    readme = markdown.parse(text)
    for line, message in markdown_structure.errors(text):
        report.add("E_DOC_STRUCTURE", path, message, line=line)
    sections = ["Contents", "Requirements", "Installation", "Overview", "Quick start", "Components", "Change log", "License"]
    for section in sections:
        if section.casefold() not in {heading.casefold() for heading in readme.headings}:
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
    _readme_dependencies(text, manifest, path, report)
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
    documents = {path: readme}
    exported = package_export.files(files, str(PurePosixPath(prefix.rstrip("/"))) if prefix else ".")
    directories = {str(parent) for name in exported for parent in PurePosixPath(name).parents}
    for doc_path, data in files.items():
        if doc_path not in exported or not doc_path.endswith(".md"):
            continue
        try:
            doc = data.decode("utf-8-sig")
        except UnicodeError:
            report.add("E_DOCS", doc_path, "Invalid UTF-8")
            continue
        if doc_path not in documents:
            documents[doc_path] = markdown.parse(doc)
        document = documents[doc_path]
        for line, target in document.links:
            parts = urllib.parse.urlsplit(target)
            if parts.scheme or parts.netloc or target.startswith("//"):
                continue
            relative, fragment = urllib.parse.unquote(parts.path), urllib.parse.unquote(parts.fragment)
            display = urllib.parse.unquote(target)
            dest = str(PurePosixPath(doc_path).parent / relative) if relative else doc_path
            dest = os.path.normpath(dest).replace("\\", "/")
            if dest not in exported and dest not in directories:
                report.add("E_DOC_LINK", doc_path, f"Missing relative link: {display}", line=line)
            elif fragment and dest in exported and dest.endswith(".md"):
                destination = exported[dest].decode("utf-8-sig", errors="replace")
                if dest not in documents:
                    documents[dest] = markdown.parse(destination)
                if fragment not in documents[dest].anchors:
                    report.add("E_DOC_LINK", doc_path, f"Missing Markdown anchor: {display}", line=line)


class Registry:
    """Exact-version dependency closure. Fetch is injectable for offline fixtures."""
    def __init__(self, registries=None, fetch=None, sleep=None):
        self.registries = config.REGISTRIES if registries is None else registries
        self.fetch = fetch or self._fetch
        self.sleep = sleep or time.sleep
        self.cache = {}

    @staticmethod
    def _fetch(url):
        request = urllib.request.Request(url, headers={"User-Agent": "riseon-check/1", "Cache-Control": "no-cache"})
        with urllib.request.urlopen(request, timeout=30) as response:
            raw = response.read(8 * 1024 * 1024 + 1)
        if len(raw) > 8 * 1024 * 1024:
            raise ValueError("Packument budget exceeded")
        return config.json_object(raw)

    def lookup(self, name, version):
        """Read an exact version; retry only bounded stale Pages misses."""
        base = config.registry_for(name, self.registries).rstrip("/")
        key = base, name
        url = base + "/" + urllib.parse.quote(name, safe="")
        owned = base == "https://upm.riseongamestudio.com"
        if key not in self.cache:
            try:
                self.cache[key] = self.fetch(url)
            except urllib.error.HTTPError as error:
                if not owned or error.code != 404:
                    raise
                self.cache[key] = None
        doc = self.cache[key]
        def validate(value):
            if not isinstance(value, dict) or value.get("name") != name or not isinstance(value.get("versions"), dict):
                raise ValueError("Malformed packument")
            item = value["versions"].get(version)
            if item is not None and (not isinstance(item, dict) or item.get("name") != name or item.get("version") != version):
                raise ValueError("Dependency manifest identity mismatch")
            return item
        item = validate(doc) if doc is not None else None
        if item is None and owned:
            # Different Pages edges can briefly disagree even after a fresh hit.
            # Retry only absence; permission, network and schema failures stay fatal.
            for delay in (0, 2, 4):
                if delay:
                    self.sleep(delay)
                try:
                    doc = self.fetch(url + "?riseon-refresh=" + uuid.uuid4().hex)
                except urllib.error.HTTPError as error:
                    if error.code == 404:
                        continue
                    raise
                item = validate(doc)
                self.cache[key] = doc
                if item is not None:
                    break
        return item

    def check(self, dependencies, report, path, seen=None, *, builtin_minimum=False):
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
            builtin = config.UNITY_BUILTIN_PACKAGES.get(name)
            if builtin and (version == builtin["version"] or
                            (builtin_minimum and semver.parse(version) <= semver.parse(builtin["version"]))):
                # Engine-shipped packages resolve their minimum dependencies to
                # the engine's builtin version (for example URP config -> Core).
                self.check(builtin["dependencies"], report, path, seen, builtin_minimum=True)
                continue
            try:
                item = self.lookup(name, version)
                if item is None:
                    report.add("E_DEP_MISSING", path, f"Registry has no {name}@{version}")
                    continue
                nested = item.get("dependencies", {})
                if not valid_dependencies(nested):
                    raise ValueError("Dependency manifest has invalid exact-version dependencies")
                self.check(nested, report, path, seen, builtin_minimum=True)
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
                   profile="riseon", network=False, registry=None, tag=None, source_kind="worktree",
                   include_workflow=True, include_analyzers=True):
    if source_kind not in ("worktree", "ref", "archive"):
        raise ValueError("Unknown source kind")
    report = Report(source)
    if source_kind != "archive" and profile == "riseon" and not release and include_workflow:
        dotnet_sdk.check(files, report)
    if source_kind != "archive" and profile == "riseon" and not release and include_workflow:
        from . import workflows
        workflows.static_check(files, report)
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
        if profile == "riseon" and source_kind != "archive" and include_analyzers:
            from .analyzers import static_check
            static_check(files, settings, report, pack, source_kind)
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
            if source_kind != "archive" and not config.unity_minimum_supported(manifest.get("unity"), manifest.get("unityRelease")):
                report.add("E_UNITY_MINIMUM", manifest_path,
                           f"New RiseOn source requires Unity {config.UNITY_VERSION} or newer; declare unity and unityRelease")
            if not name.startswith("com.riseon."):
                report.add("E_METADATA", manifest_path, "Expected com.riseon.* package")
            if any(name == old or name.startswith(old + ".") for old in RENAME_MAPPING["packages"]):
                report.add("E_LEGACY_NAME", manifest_path, "Use the singular replacement package ID")
            raw = json.dumps(manifest)
            if re.search(r"PackageName|packagename|YOUR_|TODO|<[^>]+>|YYYY-MM-DD", raw):
                report.add("E_METADATA", manifest_path, "Unfilled metadata placeholder")
            for key in ("displayName", "description", "unity"):
                if not isinstance(manifest.get(key), str) or not manifest[key].strip():
                    report.add("E_METADATA", manifest_path, f"Missing {key}")
            description = manifest.get("description")
            if isinstance(description, str) and VIETNAMESE_MARKS.search(unicodedata.normalize("NFC", description)):
                report.add("E_LANGUAGE", manifest_path, "Package description must be English")
            keywords = manifest.get("keywords")
            if (not isinstance(keywords, list) or not keywords or
                    any(not isinstance(k, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]*", k) for k in keywords)):
                report.add("E_KEYWORDS", manifest_path, "Add at least one lowercase domain keyword")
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
                expected_root = namespace_name(name)
                if namespace != expected_root:
                    report.add("E_NAMESPACE", manifest_path, f"Namespace must be {expected_root} for {name}")
            if not repository:
                report.add("E_CONFIG", "riseon-pack.json", "Specify repository owner/repo using config or --repository")
            for path, data in files.items():
                if path.startswith(prefix):
                    for offset, message in asset_import.inspect(data):
                        report.add("E_UNITY_YAML_EOF", path, message, line=data[:offset].count(b"\n") + 1, byte_offset=offset)
                if not path.startswith(prefix) or not path.endswith(".cs"):
                    continue
                for issue in bytes_format.inspect(data):
                    report.add("E_CS_FORMAT", path, issue.message, line=data[:issue.offset].count(b"\n") + 1, byte_offset=issue.offset)
                text = data.decode("utf-8-sig", errors="replace")
                for entry in sdk_classes(text):
                    if entry != sdk_name(name) and entry not in RENAME_MAPPING["subsystemBootFactories"].get(name, []):
                        report.add("E_SDK_NAME", path, f"Static Boot entry point {entry} must be named {sdk_name(name)}")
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
            _gradle(files, prefix, report)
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
    if profile == "riseon":
        language_exceptions = {}
        for manifest_path, manifest in discovered:
            if not isinstance(manifest, dict) or "languageExceptions" not in manifest:
                continue
            entries = manifest["languageExceptions"]
            prefix = manifest_path[:-len("package.json")]
            if not isinstance(entries, list):
                report.add("E_LANGUAGE_EXCEPTION", manifest_path, "languageExceptions must be complete lines")
                continue
            for entry in entries:
                if (not isinstance(entry, str) or len(entry.strip()) < 12 or
                        "\n" in entry or "\r" in entry):
                    report.add("E_LANGUAGE_EXCEPTION", manifest_path, "Exception must be one complete line of at least 12 characters")
                    continue
                matches = []
                for path, data in files.items():
                    leaf = PurePosixPath(path).name.lower()
                    if not path.startswith(prefix) or not (leaf in {"changelog.md", "contributing.md"} or
                            (leaf.startswith("readme") and leaf.endswith(".md"))):
                        continue
                    matches.extend((path, line) for line, text in enumerate(data.decode("utf-8-sig", errors="replace").splitlines(), 1)
                                   if text == entry)
                if not matches:
                    report.add("E_LANGUAGE_EXCEPTION", manifest_path, "Exception does not occur verbatim as a complete reader-facing line")
                for path, line in matches:
                    language_exceptions.setdefault(path, set()).add(line)
                    report.add("R_LANGUAGE_EXCEPTION", path, "Applied complete-line language exception", "review", line=line)
        for path, data in files.items():
            leaf = PurePosixPath(path).name.lower()
            reader_facing = (leaf == "changelog.md" or leaf == "contributing.md" or
                             (leaf.startswith("readme") and leaf.endswith(".md")))
            if path.lower().endswith(".md"):
                text = data.decode("utf-8-sig", errors="replace")
                if reader_facing:
                    for line in sorted(set(prose_encoding.markdown_lines(text, VIETNAMESE_MARKS)) | set(prose_encoding.vietnamese_lines(text))):
                        if line not in language_exceptions.get(path, set()):
                            report.add("E_LANGUAGE", path, "Reader-facing Markdown must be English", line=line)
                lines = prose_encoding.markdown_lines(text)
            elif path.lower().endswith(".cs"):
                lines = prose_encoding.csharp_lines(data)
            else:
                continue
            for line in sorted(set(lines)):
                report.add("E_LOSSY_TEXT", path, "Question mark between letters in prose; verify the original UTF-8 text", line=line)
    # GUID uniqueness and assembly names must also hold across sibling packages.
    guid_paths, assembly_paths = {}, {}
    for path, data in files.items():
        if path.endswith(".meta") and not _androidlib_content(path):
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


def _package_json_form(files, report):
    """Unity's packer rewrites package.json while signing, so any other committed form stops the release."""
    for path, data in files.items():
        if PurePosixPath(path).name != "package.json" or path.count("/") > 1:
            continue
        manifest = _json(files, path, Report("form"))
        if manifest is not None and data != (json.dumps(manifest, indent=2, ensure_ascii=False) + "\n").encode():
            report.add("E_PACKAGE_JSON_FORM", path,
                       "Commit it as Unity writes it: LF line endings, two-space indent, one final newline, no BOM")


def lint_repository(raw_files, worktree_files, *, source="lint", repository=None,
                    pack=None, profile="riseon", network=False, tag=None):
    """Evaluate the two source snapshots through one consolidated lint report.

    Metadata, dependency and byte rules run once for each snapshot; workflow
    coverage and analyzer declarations are shared checks and run once against
    the immutable raw snapshot.  This keeps the report useful without making
    callers invoke three independent tooling entry points.
    """
    sections = {}
    diagnostics = []
    common = dict(repository=repository, pack=pack, profile=profile,
                  network=network, tag=tag)
    for name, files, kind in (("raw-ref", raw_files, "ref"), ("worktree", worktree_files, "worktree")):
        report = validate_files(files, source=name, source_kind=kind,
                                include_workflow=False, include_analyzers=False,
                                network=network and kind == "ref", **{k: v for k, v in common.items() if k != "network"})
        if kind == "ref" and profile == "riseon":
            _package_json_form(files, report)
        value = report.to_dict()
        sections[name] = value
        diagnostics.extend(value["diagnostics"])

    shared = Report("workflow-coverage")
    try:
        from . import workflows
        workflows.static_check(raw_files, shared)
    except (ValueError, TypeError, KeyError) as error:
        shared.add("E_WORKFLOW", ".github/workflows", str(error))
    sections["workflow-coverage"] = shared.to_dict()
    diagnostics.extend(asdict(item) for item in shared.diagnostics)

    analyzer = Report("analyzer-declarations")
    try:
        settings = config.load(raw_files["riseon-pack.json"])
        from .analyzers import static_check
        static_check(raw_files, settings, analyzer, pack, "ref")
    except (KeyError, ValueError, UnicodeError, TypeError) as error:
        if "riseon-pack.json" in raw_files:
            analyzer.add("E_ANALYZER_CONFIG", "riseon-pack.json", str(error))
    sections["analyzer-declarations"] = analyzer.to_dict()
    diagnostics.extend(asdict(item) for item in analyzer.diagnostics)
    errors = [item for item in diagnostics if item["severity"] == "error"]
    return {"schemaVersion": 2, "toolingRevision": REVISION, "source": source,
            "ok": not errors, "exitCode": 5 if any(item["code"] == "E_DEP_FETCH" for item in errors) else 3 if errors else 0,
            "networkChecked": network, "sections": sections,
            "diagnostics": diagnostics}
