"""Deterministic, offline singular-name migration. See README.md for the wave protocol."""
import argparse
import difflib
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import types

HERE = Path(__file__).resolve().parent
if __package__ == "tools.rename":
    from ..riseon import bytes_format
    from ..riseon import markdown as markdown_parser
else:
    if __name__ == "__main__":
        sys.path.insert(0, str(HERE.parent))
    from riseon import bytes_format
    from riseon import markdown as markdown_parser

if __name__ == "__main__":
    # A downloaded bundle launches this file directly, while the source tree
    # imports it as rename.rename. Expose the same package shape in both modes.
    package = types.ModuleType("rename")
    package.__path__ = [str(HERE)]
    sys.modules.setdefault("rename", package)
    sys.modules["rename.rename"] = sys.modules[__name__]

MAPPING = json.loads((HERE / "mapping.json").read_text(encoding="utf-8"))
RULE_KINDS = frozenset({"identifier", "namespace", "package", "repository", "path", "label",
                        "unity-api", "notification-type", "json", "version", "dependency",
                        "documentation", "cs-format", "filename", "changelog"})
TEXT_SUFFIXES = {".cs", ".json", ".asmdef", ".asmref", ".md", ".yml", ".yaml", ".csproj",
                 ".props", ".targets", ".py", ".sh", ".ps1", ".java", ".xml", ".gradle",
                 ".pro", ".properties", ".asset", ".prefab", ".unity", ".txt", ".rsp", ".cginc", ".hlsl"}
NATIVE_TEXT_SUFFIXES = {".java", ".gradle", ".kts", ".xml", ".pro", ".properties", ".txt",
                        ".h", ".hpp", ".c", ".cc", ".cpp", ".cxx", ".m", ".mm", ".kt", ".swift",
                        ".pbxproj", ".xcconfig", ".plist"}
TEXT_SUFFIXES |= NATIVE_TEXT_SUFFIXES
VENDOR = {"thirdparty", "third-party", "vendor", "vendors", "rtltmpro"}
SKIP = {".git", "library", "temp", "logs", "obj", "bin", "build", "builds", "node_modules"}
# The lexer separates trivia and literals from identifiers. Dotted C# names are
# replaced only as complete segments; Unity.Notifications is never RiseOn's namespace.
TOKEN = re.compile(r'//[^\r\n]*|/\*[\s\S]*?\*/|(?:\$@|@\$|@)"(?:""|[^"])*"|\$?"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|@?[A-Za-z_][A-Za-z_0-9]*|\s+|.', re.DOTALL)


def git(root, *args):
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="Never", GIT_ASKPASS="")
    return subprocess.check_output(["git", "-C", str(root), *args], env=env, timeout=60)


def sibling_module(name):
    """Load a rename helper when this file is launched directly from a bundle."""
    spec = importlib.util.spec_from_file_location("_rename_" + name, HERE / (name + ".py"))
    if spec is None or spec.loader is None:
        raise ImportError("Missing rename helper: " + name)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    sys.modules["rename." + name] = module
    return module


def blocked(path):
    return any(part.lower() in VENDOR | SKIP for part in Path(path).parts)


def tracked(root, ref=None):
    args = ("ls-tree", "-r", "--name-only", "-z", ref) if ref else ("ls-files", "-z")
    return [p for p in git(root, *args).decode("utf-8").split("\0") if p]


def read_tree(root, ref=None):
    if ref:
        entries = []
        for entry in git(root, 'ls-tree', '-r', '-z', '-l', ref).split(b'\0'):
            if not entry: continue
            metadata, path = entry.split(b'\t', 1)
            mode, kind, oid, size = metadata.split()
            if mode == b'120000' or kind != b'blob': raise ValueError('Symlink/submodule inputs are unsupported')
            if int(size) > 50 * 1024 * 1024: raise ValueError('Input blob exceeds 50 MiB analysis budget')
            entries.append((path.decode('utf-8'), oid, int(size)))
        files = {}
        while entries:
            chunk, size = [], 0
            while entries and (not chunk or size + entries[0][2] <= 16 * 1024 * 1024):
                item = entries.pop(0); chunk.append(item); size += item[2]
            env = dict(os.environ, GIT_TERMINAL_PROMPT='0', GCM_INTERACTIVE='Never', GIT_ASKPASS='')
            output = subprocess.check_output(['git', '-C', str(root), 'cat-file', '--batch'], input=b''.join(oid + b'\n' for _, oid, _ in chunk), env=env, timeout=60)
            offset = 0
            for path, oid, length in chunk:
                end = output.index(b'\n', offset)
                header = output[offset:end].split()
                if header != [oid, b'blob', str(length).encode()]: raise ValueError('Unexpected Git object')
                offset = end + 1
                files[path] = output[offset:offset + length]
                offset += length + 1
        return files
    if not ref and any((root / p).is_symlink() for p in tracked(root)):
        raise ValueError('Symlink inputs are not supported by the rename tool')
    # After a path move the index may still list the deleted source until the
    # caller stages the complete plan. The working-tree view must describe files
    # that exist; cached deleted entries are represented by verify's full-tree
    # comparison, not by a second phantom input to plan().
    return {p: (root / p).read_bytes() for p in tracked(root) if (root / p).is_file()}


def bounded(text, pairs):
    if not pairs:
        return text
    pattern = re.compile(r"(?<![A-Za-z0-9_])(?:" + "|".join(re.escape(k) for k in sorted(pairs, key=lambda s: (-len(s), s))) + r")(?![A-Za-z0-9_])")
    return pattern.sub(lambda m: pairs[m[0]], text)


def package_name(name):
    for old, new in MAPPING["packages"].items():
        if name == old or name.startswith(old + "."):
            return new + name[len(old):]
    return name


def namespace_name(name):
    return "RiseOn." + ".".join(MAPPING["namespaceSegmentCase"].get(s, s[:1].upper() + s[1:])
                               for s in name.removeprefix("com.riseon.").split("."))


def sdk_name(name):
    return namespace_name(name).removeprefix("RiseOn.").replace(".", "") + "Sdk"


def references(text, *, labels=False):
    for key in ("packages", "namespaces", "identifiers", "paths"):
        text = bounded(text, MAPPING[key])
    # Repository slugs are changed only in explicit owner/repository references.
    for old, new in MAPPING["repositories"].items():
        text = re.sub(r"(?<=riseongamestudio/)" + old + r"(?=$|[/.#\s\"')\]`])", new, text)
    if labels:
        # Bare pack labels may change; a vendor's qualified namespace may not.
        pattern = r'(?<![A-Za-z0-9_.])(?:' + '|'.join(map(re.escape, MAPPING['labels'])) + r')(?![A-Za-z0-9_])'
        text = re.sub(pattern, lambda m: MAPPING['labels'][m[0]], text)
    return text


def retired_native_tokens(data):
    """Return retired package/namespace IDs still present in native text contracts."""
    text = data.decode("utf-8-sig", errors="replace")
    tokens = set(MAPPING["packages"]) | set(MAPPING["namespaces"])
    return sorted(token for token in tokens if re.search(r"(?<![A-Za-z0-9_.])" + re.escape(token) + r"(?![A-Za-z0-9_])", text))


def csharp(text, repo, path):
    tokens = TOKEN.findall(text)
    significant = [i for i, value in enumerate(tokens) if not value.isspace() and not value.startswith(("//", "/*"))]
    # Namespace/asmdef names embedded in generated C# strings and XML docs use
    # the same exact qualified-name rules as ordinary C# source.
    for i, token in enumerate(tokens):
        if token.startswith(('"', '@"', '$"', '$@"', '@$"', "//", "/*")):
            tokens[i] = references(token)
            # These words are pack-owned UX and emitted identifiers, scoped to
            # their owning repo. Never rewrite platform/vendor notification APIs.
            labels = {"bootstrapper": "Bootstrapper", "friends": "Friends", "notifications": "Notifications", "propositions": "Propositions", "utils": "Utils"}
            word = labels.get(repo.lower())
            if word:
                tokens[i] = re.sub(r"(?<![A-Za-z0-9_.])" + word + r"(?![A-Za-z0-9_])", MAPPING["labels"][word], tokens[i])
            if repo.lower() == 'notifications':
                for old, new in MAPPING['generatedNotificationType'].items():
                    # Metadata lookup suffixes are not pack namespaces. Keep
                    # them in sync with the generated class, leaving Unity's
                    # qualified namespaces and unrelated consumer types alone.
                    tokens[i] = tokens[i].replace('".' + old + '"', '".' + new + '"')
            # Dependent editor settings/help strings are pack-owned UX too.
            # CHANGELOG.md and vendor folders never enter this lexer path.
            tokens[i] = re.sub(r"(?<![A-Za-z0-9_.])Bootstrapper(?![A-Za-z0-9_])", "Bootstrap", tokens[i])
            continue
        if re.fullmatch(r"@?[A-Za-z_][A-Za-z_0-9]*", token):
            tokens[i] = MAPPING["identifiers"].get(token, token)
    # Complete namespace segments may have arbitrary trivia around the dot.
    for old, new in MAPPING["namespaces"].items():
        parts, replacements = old.split("."), new.split(".")
        for n in range(len(significant) - 2 * len(parts) + 2):
            indices = significant[n:n + 2 * len(parts) - 1]
            if [tokens[j] for j in indices] == [v for k, p in enumerate(parts) for v in ((["."] if k else []) + [p])]:
                for j, value in zip(indices[::2], replacements):
                    tokens[j] = value
    # Newly introduced Utility names shadow these existing Unity APIs. Apply to
    # pre-rename token identity only, so renamed pack calls remain pack calls.
    original = TOKEN.findall(text)
    for n, i in enumerate(significant):
        token = original[i]
        if token in MAPPING["unityApiCollisions"] and n + 1 < len(significant) and original[significant[n + 1]] == ".":
            if n == 0 or original[significant[n - 1]] not in (".", "::"):
                tokens[i] = MAPPING["unityApiCollisions"][token] + "." + token
        if token == "Propositions" and n >= 2 and original[significant[n - 1]] == "(" and original[significant[n - 2]] == "nameof":
            tokens[i] = "Proposition"
        if token == "Notifications" and repo.lower() == "notifications":
            if n < 2 or original[significant[n - 2]] != "Unity":
                tokens[i] = "Notification"
    return qualify_types("".join(tokens), repo)


def qualify_types(text, repo):
    """Disambiguate imported types shadowed by new sibling namespaces."""
    from tree_sitter import Language, Parser
    from tree_sitter_c_sharp import language
    selected = {name: rule['namespace'] + '.' + name for name, rule in MAPPING['typeNamespaceCollisions'].items()
                if repo.casefold() != rule['owner'] and re.search(r'\busing\s+' + re.escape(rule['namespace']) + r'\s*;', text)}
    if not selected:
        return text
    data = text.encode('utf-8');edits = []
    def visit(node):
        if node.type == 'identifier':
            name = data[node.start_byte:node.end_byte].decode('utf-8')
            parent = node.parent
            if name in selected and parent is not None:
                typed = parent.child_by_field_name('type') == node or parent.type in {'base_list', 'type_argument_list', 'nullable_type', 'array_type', 'pointer_type'}
                if typed:
                    edits.append((node.start_byte, node.end_byte, ('global::' + selected[name]).encode('utf-8')))
        for child in node.named_children:
            visit(child)
    visit(Parser(Language(language())).parse(data).root_node)
    for start, end, replacement in reversed(edits):
        data = data[:start] + replacement + data[end:]
    return data.decode('utf-8')


def sdk_classes(text):
    """Find each public static class's own Boot member, including partial classes.

    Comments/literals are blanked, and brace depth excludes nested classes and
    method bodies. There is deliberately no Sdk suffix filter: RemoteConfigInit
    must also fail the entry-point contract.
    """
    values = TOKEN.findall(text)
    clean = "".join(" " * len(v) if v.startswith(('"', '@"', '$"', '$@"', '@$"', "'", "//", "/*")) else v for v in values)
    pattern = re.compile(r"\b((?:(?:public|static|partial|unsafe|abstract|sealed|new)\s+)+)class\s+(\w+)[^{;]*\{")
    result = []
    for match in pattern.finditer(clean):
        modifiers = match[1].split()
        if "public" not in modifiers or "static" not in modifiers:
            continue
        depth, end = 1, match.end()
        member = []
        while end < len(clean) and depth:
            char = clean[end]
            if depth == 1:
                member.append(char)
            if char == "{": depth += 1
            if char == "}": depth -= 1
            end += 1
        if re.search(r"\bpublic\s+static\s+[^;{}=]+\bBoot\s*(?:[({=;])", "".join(member)):
            result.append(match[2])
    return result


def json_transform(value, versions):
    if isinstance(value, str):
        return references(value, labels=value.startswith("RiseOn "))
    if isinstance(value, list):
        return [json_transform(v, versions) for v in value]
    if not isinstance(value, dict):
        return value
    result = {references(k): json_transform(v, versions) for k, v in value.items()}
    if "dependencies" in result and isinstance(result["dependencies"], dict):
        result["dependencies"] = {k: versions.get(k, v) for k, v in result["dependencies"].items()}
    if result.get("name") in versions and "version" in result:
        result["version"] = versions[result["name"]]
    return result


def markdown_target(target, heading_anchors=None):
    path, mark, anchor = target.partition('#')
    path = references(path)
    path = re.sub(r'(?<![\w])Utils(?=$|[/\.])', 'Utility', path)
    if mark:
        if not path and heading_anchors is not None:
            # Ordinary lower-case prose such as "Opening notifications" is
            # unchanged by the pack-label rules, so its anchor must stay too.
            from urllib.parse import unquote
            anchor = heading_anchors.get(unquote(anchor), anchor)
        else:
            pairs = {old.lower(): new.lower() for section in ('identifiers', 'labels')
                     for old, new in MAPPING[section].items()}
            anchor = bounded(anchor, pairs)
    return path + mark + anchor


def historical_markdown(text):
    # Preserve released facts, labels, versions and prose. Only destinations
    # follow the files/headings moved by this plan, so old entries stay usable.
    return re.sub(r'\]\(([^\r\n)]+)\)', lambda m: '](' + markdown_target(m[1]) + ')', text)


def markdown(text, versions):
    # Prose labels are not path segments. Preserve each link's path semantics
    # while migrating identifier-derived heading anchors separately.
    old_headings = markdown_parser.parse(text).headings
    links = []
    def hold(match):
        links.append(match[1])
        return '](__RISEON_LINK_' + str(len(links)-1) + '__)'
    text = re.sub(r'\]\(([^\r\n)]+)\)', hold, text)
    text = references(text, labels=True)
    old_slugger, new_slugger = markdown_parser.GithubSlugger(), markdown_parser.GithubSlugger()
    heading_anchors = {old_slugger.slug(a): new_slugger.slug(b)
                       for a, b in zip(old_headings, markdown_parser.parse(text).headings)}
    for n, target in enumerate(links):
        text = text.replace('__RISEON_LINK_' + str(n) + '__', markdown_target(target, heading_anchors))
    lines = text.splitlines(keepends=True)
    for i, line in enumerate(lines):
        # A dependency row/install example is keyed by its exact package ID.
        for name, version in sorted(versions.items(), key=lambda p: -len(p[0])):
            line = re.sub(r'("' + re.escape(name) + r'"\s*:\s*")\d+\.\d+\.\d+(?:[-+][\w.-]+)?(\")', lambda m: m[1] + version + m[2], line)
            line = re.sub(r'((?<![\w.])' + re.escape(name) + r'(?![\w.])`?\s*\|\s*`?)\d+\.\d+\.\d+(?:[-+][\w.-]+)?', lambda m: m[1] + version, line)
            line = re.sub(r'((?<![\w.])' + re.escape(name) + r'(?![\w.])`?\s+)\d+\.\d+\.\d+(?:[-+][\w.-]+)?', lambda m: m[1] + version, line)
            line = re.sub(r'(?<=/)' + re.escape(name) + r'/\d+\.\d+\.\d+', name + '/' + version, line)
        lines[i] = line
    return "".join(lines)


def filename(path, repo):
    result = references(path)
    # Filenames are identifier-bearing contracts too (an analyzer DLL or SDK
    # entry may be loaded by its path). Apply only complete identifier tokens;
    # substrings in ordinary prose paths stay untouched.
    result = bounded(result, MAPPING["identifiers"])
    if repo.lower() == "firebase":
        result = result.replace("FirebaseInit.cs", "FirebaseSdk.cs")
    if repo.lower() == "utils":
        result = re.sub(r"(?<![\w])Utils(?=$|[/\.])", "Utility", result)
    if repo.lower() == "bootstrapper":
        result = result.replace("Bootstrapper.androidlib", "Bootstrap.androidlib")
    return result


def plan(files, repo, versions):
    if repo.casefold() in {x.casefold() for x in MAPPING["excludedRepositories"]}:
        raise ValueError(f"Excluded repository belongs to another owner: {repo}")
    if 'ProjectSettings/ProjectVersion.txt' in files:
        raise ValueError('Unity consumer projects are not rename-tool inputs; migrate the package repositories')
    for path, raw in files.items():
        if Path(path).name != 'package.json' or blocked(path): continue
        name = json.loads(raw).get('name', '')
        if any(name == excluded or name.startswith(excluded + '.') for excluded in MAPPING['excludedPackageRoots']):
            raise ValueError(f'Excluded package belongs to another owner: {name}')
    return _transform(files, repo, versions)


def external_fixture(files, repo, versions):
    """Project a released owner snapshot in memory for joint consumer tests.

    Normal plan/apply still reject these owners. This function does not read or
    write a checkout and its result is never a publishable owner release.
    """
    owners = {'serializables': {'com.riseon.serializables', 'com.riseon.serialization'},
              'transitions': {'com.riseon.transitions', 'com.riseon.transition'}}
    allowed = owners.get(repo.casefold())
    if allowed is None or 'ProjectSettings/ProjectVersion.txt' in files:
        raise ValueError('Only released Serialization/Transition package snapshots can be consumer fixtures')
    names = {json.loads(raw).get('name') for path, raw in files.items()
             if Path(path).name == 'package.json' and not blocked(path)}
    if not names or not names <= allowed:
        raise ValueError('External fixture package identity does not match its owner')
    return _transform(files, repo, versions)


def _transform(files, repo, versions):
    result, changes = {}, []
    for path, raw in sorted(files.items()):
        dest, data, rules = path, raw, []
        if not blocked(path):
            dest = filename(path, repo)
            if dest != path:
                rules.append("filename")
            if Path(path).suffix.lower() in TEXT_SUFFIXES:
                text = raw.decode("utf-8-sig")
                suffix = Path(path).suffix.lower()
                if suffix == ".cs":
                    changed = csharp(text, repo, path)
                    if changed != text: rules += ["identifier", "namespace", "path", "unity-api", "notification-type", "label"]
                    data = bytes_format.canonical(changed.encode("utf-8")) if changed != text else raw
                    if data != raw: rules.append("cs-format")
                elif suffix in {".json", ".asmdef", ".asmref"}:
                    needles = [k for section in ("packages", "namespaces", "identifiers", "paths", "labels", "repositories") for k in MAPPING[section]] + list(versions)
                    lock_names = {k.lower(): v.lower() for section in ('namespaces', 'identifiers') for k, v in MAPPING[section].items()} if Path(path).name == 'packages.lock.json' else {}
                    needles += list(lock_names)
                    if not any(needle in text for needle in needles):
                        result[dest] = raw
                        continue
                    value = json.loads(text)
                    updated = json_transform(json.loads(bounded(text, lock_names)) if lock_names else value, versions)
                    if Path(path).name == "package.json" and updated.get("name") in versions:
                        version = versions[updated["name"]]
                        url = updated.get("documentationUrl", "")
                        url = re.sub(r"(/blob/)v\d+\.\d+\.\d+", lambda m: m[1] + "v" + version, url)
                        url = re.sub(r"(/blob/com\.riseon\.[^/]+/)\d+\.\d+\.\d+", lambda m: m[1] + version, url)
                        if url: updated["documentationUrl"] = url
                    if updated != value:
                        newline = "\r\n" if b"\r\n" in raw else "\n"
                        ending = "\n"
                        if lock_names: newline, ending = "\r\n", ""
                        data = (json.dumps(updated, ensure_ascii=False, indent=2) + ending).replace("\n", newline).encode("utf-8")
                        rules += ["json", "package", "namespace", "repository", "version", "dependency", "label"]
                else:
                    if Path(path).name == 'CHANGELOG.md':
                        changed = historical_markdown(text)
                    else:
                        changed = markdown(text, versions) if suffix == ".md" else references(text, labels=suffix in {".py", ".sh", ".ps1"})
                    if changed != text:
                        data = (b"\xef\xbb\xbf" if raw.startswith(b"\xef\xbb\xbf") else b"") + changed.encode("utf-8")
                        rules += ["documentation" if suffix == ".md" else "identifier", "package", "namespace", "path", "repository"]
        if dest in result:
            raise ValueError(f"Rename collision: {path} -> {dest}")
        result[dest] = data
        if data != raw or dest != path:
            changes.append(dict(old=path, new=dest, rules=sorted(set(rules)), before=hashlib.sha256(raw).hexdigest(),
                                after=hashlib.sha256(data).hexdigest(), added=sum(x.startswith('+') and not x.startswith('+++') for x in difflib.unified_diff(raw.decode('utf-8-sig',errors='replace').splitlines(), data.decode('utf-8-sig',errors='replace').splitlines())),
                                removed=sum(x.startswith('-') and not x.startswith('---') for x in difflib.unified_diff(raw.decode('utf-8-sig',errors='replace').splitlines(), data.decode('utf-8-sig',errors='replace').splitlines()))))
    # Preserve changelog prose/history; prepend one explicit breaking migration.
    for path, raw in files.items():
        if Path(path).name != "package.json" or blocked(path): continue
        manifest = json.loads(raw)
        name = package_name(manifest.get("name", ""))
        if name not in versions: continue
        change = str(Path(path).parent / "CHANGELOG.md").replace("\\", "/")
        if change not in result: continue
        marker = f"- Breaking rename for `{name}@{versions[name]}`:"
        header = ("## [Unreleased]\n\n### Changed\n\n"
                  f"{marker} use `{name}`, `{namespace_name(name)}`, and the package-segment Sdk name "
                  f"(`{sdk_name(name)}` when the pack exposes Boot). Replace XxxUtils with XxxUtility; "
                  "update assembly references and singular RiseOn settings/resource paths together. No compatibility aliases are provided.\n\n")
        text = result[change].decode("utf-8-sig")
        draft = re.search(r'(?ms)^## Unreleased - ([^\r\n]+)\r?\n(.*?)(?=^## |\Z)', text)
        if draft:
            # Pilot notes are pending facts, not a released historical section.
            # Keep one canonical pending section so release metadata consumes
            # the complete AI CLI change alongside the breaking rename.
            title, body = draft[1], draft[2].strip()
            text = text[:draft.start()] + text[draft.end():]
            pending = re.search(r'(?m)^## \[Unreleased\][^\r\n]*(?:\r?\n)?', text)
            if pending:
                text = text[:pending.end()] + '\n### ' + title + '\n\n' + body + '\n\n' + text[pending.end():]
            else:
                text = '## [Unreleased]\n\n### ' + title + '\n\n' + body + '\n\n' + text
        if marker in text:
            continue
        pos = re.search(r"(?m)^## ", text)
        offset = pos.start() if pos else len(text)
        pending = re.search(r'(?m)^## \[Unreleased\][^\r\n]*(?:\r?\n)?', text)
        if pending:
            offset = pending.end()
            header = header.removeprefix('## [Unreleased]\n')
        newline = "\r\n" if b"\r\n" in result[change] else "\n"
        new = text[:offset] + header.replace("\n", newline) + text[offset:]
        result[change] = (b"\xef\xbb\xbf" if result[change].startswith(b"\xef\xbb\xbf") else b"") + new.encode("utf-8")
        changes.append(dict(old=change, new=change, rules=["changelog"], before=hashlib.sha256(files[change]).hexdigest(), after=hashlib.sha256(result[change]).hexdigest(), added=len(header.splitlines()), removed=0))
    return result, changes


def wave_versions(repositories, external=()):
    versions = {}
    for root in repositories:
        for path in tracked(root):
            if Path(path).name != "package.json" or blocked(path): continue
            value = json.loads((root / path).read_bytes())
            name = value.get("name", "")
            if not name.startswith("com.riseon.") or name == "com.riseon.packagename": continue
            name = package_name(name)
            if name in versions: raise ValueError(f"Duplicate package: {name}")
            versions[name] = str(int(value["version"].split(".")[0]) + 1) + ".0.0"
    # External owners supply already-renamed releases. Consume their exact
    # versions; never increment or transform their repositories.
    for root in external:
        for path in tracked(root):
            if Path(path).name != 'package.json' or blocked(path): continue
            value = json.loads((root / path).read_bytes())
            name = value.get('name', '')
            if not name.startswith('com.riseon.'): continue
            if package_name(name) != name:
                raise ValueError('External package must already use its renamed ID: ' + name)
            if name in versions: raise ValueError('Duplicate package: ' + name)
            versions[name] = value['version']
    return dict(sorted(versions.items()))


def check_closure(repositories):
    """Reject incompatible mixed old/new installs before opening Unity."""
    packages, guids, conflicts, errors = {}, {}, [], []
    for root in repositories:
        for path in tracked(root):
            if Path(path).name != 'package.json' or blocked(path): continue
            manifest = json.loads((root/path).read_bytes())
            name = manifest.get('name', '')
            if not name.startswith('com.riseon.'): continue
            if name in packages: errors.append('Duplicate package ' + name)
            packages[name] = manifest
            folder = (root/path).parent
            for meta in folder.rglob('*.meta'):
                if blocked(meta.relative_to(root)): continue
                match = re.search(rb'(?m)^guid: ([0-9a-f]{32})\s*$', meta.read_bytes())
                if not match: continue
                guid = match[1].decode()
                if guid in guids:
                    conflicts.append(dict(guid=guid, first=guids[guid], second=str(meta)))
                else: guids[guid] = str(meta)
    for name, manifest in packages.items():
        for dependency, version in manifest.get('dependencies', {}).items():
            if dependency in packages and packages[dependency]['version'] != version:
                errors.append(f'{name}: {dependency} requires {version}, provided {packages[dependency]["version"]}')
            elif dependency.startswith('com.riseon.') and dependency not in packages:
                errors.append(f'{name}: missing local RiseOn dependency {dependency}@{version}')
    if conflicts: errors.append(f'{len(conflicts)} duplicate asset GUIDs; old/new identities cannot coexist')
    return dict(ok=not errors, packages={k:v.get('version') for k,v in sorted(packages.items())}, errors=errors, guidConflicts=conflicts)


def verify(root, base, repo, versions, artifacts=None, *, owner_fixture=False):
    artifact_module = sibling_module("artifacts")
    generator_module = sibling_module("build_generators")
    requirements, coverage = artifact_module.requirements, artifact_module.coverage
    source_digest, recipe_digest = generator_module.source_digest, generator_module.recipe_digest
    before = read_tree(root, base)
    expected, changes = (external_fixture if owner_fixture else plan)(before, repo, versions)
    actual = {p: (root / p).read_bytes() for p in git(root, "ls-files", "--cached", "--others", "--exclude-standard", "-z").decode().split("\0") if p and (root / p).is_file()}
    discovered = requirements(*({p: data for p, data in tree.items() if not blocked(p)} for tree in (before, expected, actual)))
    recipes = {r['output']: r for r in MAPPING['generators'] if r['repo'] == repo}
    artifact_errors = coverage(discovered, [r for r in MAPPING['generators'] if r['repo'] == repo])
    required = set(discovered['requiredOutputs'])
    if required and not artifacts:
        artifact_errors.append('Missing generator build receipt: ' + ', '.join(sorted(required)))
    if artifacts is not None:
        valid = (artifacts.get('ok') is True and artifacts.get('schemaVersion') == 2 and
                 artifacts.get('repo') == repo and artifacts.get('base') == git(root, 'rev-parse', base).decode().strip() and
                 artifacts.get('sourceDigest') == source_digest(root) and artifacts.get('recipeDigest') == recipe_digest(repo))
        commands = {c.get('label'): c for c in artifacts.get('commands', [])}
        seen = set()
        if not valid:
            artifact_errors.append('Generator receipt source/base/recipe mismatch or failed build')
        for artifact in artifacts.get('artifacts', []):
            path = artifact.get('path')
            recipe = recipes.get(path)
            data = actual.get(path)
            labels = [recipe['assembly'] + '-build'] if recipe else []
            if recipe and 'tests' in recipe: labels.append(recipe['assembly'] + '-tests')
            passed = all(label in commands and commands[label].get('exitCode') == 0 for label in labels)
            if not valid or not recipe or path in seen or data is None or hashlib.sha256(data).hexdigest() != artifact.get('sha256') or not passed:
                artifact_errors.append('Invalid or incomplete generator artifact: ' + str(path))
            else:
                expected[path] = data
                changes.append(dict(old=path, new=path, rules=['generator-build'], after=artifact['sha256']))
            seen.add(path)
        artifact_errors += ['Missing generator artifact receipt: ' + path for path in sorted(required - seen)]
    errors = artifact_errors + [p for p in sorted(set(expected) | set(actual)) if expected.get(p) != actual.get(p)]
    for path, data in actual.items():
        if blocked(path) or Path(path).name == "CHANGELOG.md" or Path(path).suffix.lower() not in NATIVE_TEXT_SUFFIXES:
            continue
        for token in retired_native_tokens(data):
            errors.append(f"retired native package ID: {path}: {token}")
    for change in changes:
        if not set(change["rules"]) <= RULE_KINDS | {'generator-build'}: errors.append("unapproved rule: " + change["new"])
        if change["new"].endswith(".cs") and bytes_format.inspect(actual.get(change["new"], b"")): errors.append("byte format: " + change["new"])
    return dict(ok=not errors, unexpected=errors, changes=changes, artifactRequirements=discovered, base=git(root, "rev-parse", base).decode().strip())


def apply_plan(root, before, after):
    """Write mapped files and remove emptied old directories before Unity import."""
    root = root.resolve()
    removed = sorted(set(before) - set(after))
    for path in removed:
        target = (root / path).resolve()
        if not target.is_relative_to(root):
            raise ValueError('Mapped path escapes scratch checkout: ' + path)
        target.unlink()
    for path, data in after.items():
        if data != before.get(path):
            target = (root / path).resolve()
            if not target.is_relative_to(root):
                raise ValueError('Mapped path escapes scratch checkout: ' + path)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
    # Git does not track empty folders. Leaving one after a path rename causes
    # Unity to recreate the retired folder's .meta with a fresh GUID.
    parents = {parent for path in removed for parent in (root/path).parents
               if parent != root and parent.is_relative_to(root)}
    for parent in sorted(parents, key=lambda p: len(p.parts), reverse=True):
        if parent.is_dir() and not any(parent.iterdir()):
            parent.rmdir()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["versions", "closure", "dry-run", "apply", "verify"])
    parser.add_argument("--root", type=Path, action="append", required=True)
    parser.add_argument("--repo")
    parser.add_argument("--external-root", type=Path, action="append", default=[], help="Read exact versions from excluded owners' renamed releases (versions command only)")
    parser.add_argument("--versions", type=Path)
    parser.add_argument("--base", default="HEAD")
    parser.add_argument("--artifacts", type=Path)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    roots = [r.resolve() for r in args.root]
    if any(args.report.resolve().is_relative_to(r) for r in roots): parser.error("Report must be outside source repositories")
    if args.command == "versions":
        report = wave_versions(roots, [r.resolve() for r in args.external_root])
    elif args.command == 'closure':
        report = check_closure(roots)
    else:
        if len(roots) != 1 or not args.repo or not args.versions: parser.error("Supply one root, --repo and --versions")
        root = roots[0]
        versions = json.loads(args.versions.read_text(encoding="utf-8"))
        if args.command == "verify":
            artifacts = json.loads(args.artifacts.read_text(encoding='utf-8')) if args.artifacts else None
            report = verify(root, args.base, args.repo, versions, artifacts)
        else:
            if git(root, "status", "--porcelain").strip(): raise ValueError("Apply/dry-run requires a clean scratch checkout")
            if git(root, 'rev-parse', '--abbrev-ref', 'HEAD').decode().strip() != 'HEAD':
                raise ValueError('Apply/dry-run requires a detached scratch checkout; do not mutate an owned branch')
            before = read_tree(root)
            after, changes = plan(before, args.repo, versions)
            report = dict(ok=True, repo=args.repo, base=git(root, "rev-parse", "HEAD").decode().strip(), changes=changes)
            if args.command == "apply":
                apply_plan(root, before, after)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return 0 if report.get("ok", True) else 1


if __name__ == "__main__":
    raise SystemExit(main())
