"""Read-only upgrade plans and reviewed single-root local transactions."""
import difflib
import json
import re
import urllib.error
import urllib.parse
from pathlib import Path

from . import compiler_log, config, semver, sandbox
from .file_identity import file_identity
from .git_process import run_git
from .unity_process import read_version
from .release import atomic, dump, filter_bytes, sha
from .validate import Registry, valid_dependencies

HARNESS = Path(__file__).resolve().parents[2] / "sandbox/Editor/ResolveAndCheck.cs"
RISEON = "https://upm.riseongamestudio.com"
MANIFEST = "Packages/manifest.json"
LOCK = "Packages/packages-lock.json"


class UpgradeError(ValueError):
    def __init__(self, code, message, exit_code=3):
        super().__init__(f"{code}: {message}")
        self.code, self.exit_code = code, exit_code


def fail(code, message, exit_code=3):
    raise UpgradeError(code, message, exit_code)


def git(root, *args, check=True):
    result = run_git(*args, root=root, capture_output=True, timeout=60)
    if check and result.returncode:
        fail("E_GIT", "Git command failed: " + args[0], 4)
    return result


def status(root):
    return git(root, "status", "--porcelain=v1", "-z", "--untracked-files=all").stdout


def project_path(root, relative):
    if not isinstance(relative, str) or not relative or "\\" in relative or ":" in relative or "//" in relative:
        fail("E_PATH", "Expected a project-relative file path", 2)
    path = root / relative
    if (Path(relative).is_absolute() or ".." in Path(relative).parts
            or relative != Path(relative).as_posix()
            or any(part.startswith(".") for part in Path(relative).parts)
            or not file_identity(path.absolute(), root).is_relative_to(file_identity(root.absolute(), root))
            or any(p.is_symlink() or p.is_junction() if hasattr(p, "is_junction") else p.is_symlink()
                   for p in [path, *path.parents] if p != root and p.is_relative_to(root))):
        fail("E_PATH", "Unsafe project path", 2)
    return path


def read_json(path):
    return config.json_object(Path(path).read_bytes())


def unity_tuple(value):
    match = re.fullmatch(r"(\d+)\.(\d+)(?:\.(\d+)(?:([abfp])(\d+))?)?", value or "")
    if not match:
        fail("E_UNITY_VERSION", "Unsupported Unity version format", 2)
    major, minor, patch, phase, build = match.groups()
    return int(major), int(minor), int(patch or 0), {None: -1, "a": 0, "b": 1, "f": 2, "p": 3}[phase], int(build or 0)


def editor_version(root):
    text = (root / "ProjectSettings/ProjectVersion.txt").read_bytes().decode("utf-8-sig")
    match = re.search(r"(?m)^m_EditorVersion: (\S+)", text)
    if not match:
        fail("E_UNITY_VERSION", "Project has no Editor version", 2)
    if unity_tuple(match[1]) < unity_tuple(config.UNITY_VERSION):
        fail("E_UNITY_VERSION", "Upgrade tooling requires Unity " + config.UNITY_VERSION + " or newer", 2)
    return match[1]


def mappings(manifest):
    if manifest.get("registry", "https://packages.unity.com") != "https://packages.unity.com":
        fail("E_SCOPE", "Custom default registry requires an explicit scoped mapping", 2)
    result = {"com.unity": "https://packages.unity.com"}
    entries = manifest.get("scopedRegistries", [])
    if not isinstance(entries, list):
        fail("E_SCOPE", "scopedRegistries must be an array", 2)
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get("scopes"), list):
            fail("E_SCOPE", "Invalid scoped registry", 2)
        url = entry.get("url", "")
        parsed = urllib.parse.urlsplit(url) if isinstance(url, str) else None
        if not parsed or parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
            fail("E_SCOPE", "Registry must be HTTPS without credentials/query/fragment", 2)
        for scope in entry["scopes"]:
            if not isinstance(scope, str) or not re.fullmatch(r"[a-z0-9][a-z0-9._-]*", scope):
                fail("E_SCOPE", "Invalid registry scope", 2)
            url = url.rstrip("/")
            if scope in result and result[scope] != url:
                fail("E_SCOPE_CONFLICT", "One scope maps to multiple registries", 3)
            result[scope] = url
    return result


def source_kind(root, name, value, locked):
    if (root / "Packages" / name / "package.json").exists():
        return "embedded"
    try:
        semver.parse(value)
    except ValueError:
        return "local" if isinstance(value, str) and value.startswith("file:") else "git/other"
    return locked.get(name, {}).get("source", "unresolved")


def check_unity(item, unity):
    minimum = item.get("unity")
    if minimum:
        if not isinstance(minimum, str):
            fail("E_UNITY_VERSION", "Invalid package Unity minimum")
        release = item.get("unityRelease", "")
        required = minimum + ("." + release if release else "")
        if unity_tuple(unity) < unity_tuple(required):
            fail("E_NO_COMPATIBLE_VERSION", "Package requires Unity " + required)


def metadata(registry, name, version, unity):
    semver.parse(version)
    try:
        item = registry.lookup(name, version)
    except urllib.error.HTTPError as error:
        fail("E_DEP_MISSING" if error.code == 404 else "E_NETWORK", "Registry HTTP " + str(error.code), 3 if error.code == 404 else 5)
    except OSError:
        fail("E_NETWORK", "Registry could not be read", 5)
    if item is None:
        fail("E_DEP_MISSING", name + "@" + version + " is unavailable")
    if not valid_dependencies(item.get("dependencies", {})):
        fail("E_DEP_CONFLICT", "Only exact UPM minimum versions are supported: " + name)
    check_unity(item, unity)
    return item


def latest(registry, name):
    url = config.registry_for(name, registry.registries).rstrip("/") + "/" + urllib.parse.quote(name, safe="")
    try:
        doc = registry.fetch(url)
    except OSError:
        fail("E_NETWORK", "Registry could not be read", 5)
    if not isinstance(doc, dict) or doc.get("name") != name or not isinstance(doc.get("versions"), dict):
        fail("E_PACKUMENT", "Invalid package listing")
    tags = doc.get("dist-tags", {})
    if not isinstance(tags, dict):
        fail("E_PACKUMENT", "Invalid registry dist-tags")
    version = tags.get("latest")
    try:
        parsed = semver.parse(version)
    except ValueError:
        fail("E_NO_COMPATIBLE_VERSION", "Registry latest is not a valid version")
    if parsed.prerelease:
        fail("E_NO_COMPATIBLE_VERSION", "Registry latest is a prerelease; select --version explicitly")
    registry.cache[(config.registry_for(name, registry.registries).rstrip("/"), name)] = doc
    return version


def graph(root, manifest, locked, name, version, registry, unity):
    """Preserve roots and locks; resolve changed closure by explicit minimums."""
    direct = manifest["dependencies"]
    chosen, items, todo = {}, {}, [(name, version)]

    def reachable(roots, replacements):
        seen, pending = set(), list(roots)
        while pending:
            node = pending.pop()
            if node in seen:
                continue
            seen.add(node)
            item = replacements.get(node, locked.get(node))
            if not isinstance(item, dict) or not isinstance(item.get("dependencies", {}), dict):
                fail("E_LOCK", "Missing or invalid reachable lock entry: " + node, 4)
            pending.extend(item.get("dependencies", {}))
        return seen

    old_closure = reachable([name], {})
    # Every reverse dependency remains constrained, even outside the new closure.
    requirements = {}
    for owner, entry in locked.items():
        if not isinstance(entry, dict) or not isinstance(entry.get("dependencies", {}), dict):
            fail("E_LOCK", "Invalid locked dependency", 4)
        for dep, minimum in entry.get("dependencies", {}).items():
            requirements.setdefault(dep, {})[owner] = minimum
    for _ in range(1024):
        if not todo:
            break
        dep, needed = todo.pop(0)
        minimum = semver.parse(needed)
        old = locked.get(dep, {})
        if dep in direct:
            selected = version if dep == name else old.get("version")
            if source_kind(root, dep, selected, locked) not in ("registry", "builtin"):
                fail("E_SOURCE_KIND", "Changed dependency closure reaches a non-registry root: " + dep, 4)
            if not selected:
                fail("E_LOCK", "Direct root has no resolved version: " + dep, 4)
            if semver.parse(selected) < minimum:
                code = "E_GROUP_POLICY" if dep.startswith("com.google.firebase.") else "E_DEP_CONFLICT"
                fail(code, "Another direct root must be upgraded separately: " + dep)
            if (semver.parse(selected) < semver.parse(direct[dep])
                    or (old.get("source") == "registry" and old.get("url", "").rstrip("/") !=
                        config.registry_for(dep, registry.registries).rstrip("/"))):
                fail("E_LOCK", "Direct root lock identity/version differs from manifest: " + dep, 4)
        else:
            if old and old.get("source") not in ("registry", "builtin"):
                fail("E_SOURCE_KIND", "Changed closure reaches a non-registry dependency: " + dep, 4)
            selected = needed
            if old.get("version") and semver.parse(old["version"]) > minimum:
                selected = old["version"]
            if dep in chosen and semver.parse(chosen[dep]) > semver.parse(selected):
                selected = chosen[dep]
        if chosen.get(dep) == selected:
            continue
        chosen[dep] = selected
        if len(chosen) > 512:
            fail("E_DEP_CONFLICT", "Dependency graph exceeds budget")
        builtin = config.UNITY_BUILTIN_PACKAGES.get(dep) if unity == config.UNITY_VERSION else None
        if dep in config.UNITY_MODULES and selected == "1.0.0" and unity == config.UNITY_VERSION:
            item = {"name": dep, "version": selected, "dependencies": {}, "builtin": True}
        elif builtin and semver.parse(selected) <= semver.parse(builtin["version"]):
            selected = builtin["version"]
            chosen[dep] = selected
            item = dict(builtin, name=dep, builtin=True)
        else:
            item = metadata(registry, dep, selected, unity)
        items[dep] = item
        for owners in requirements.values():
            owners.pop(dep, None)
        for child, required in item.get("dependencies", {}).items():
            requirements.setdefault(child, {})[dep] = required
            todo.append((child, required))
    else:
        fail("E_DEP_CONFLICT", "Dependency graph did not converge")
    retained = reachable(direct, items)
    removed = old_closure - retained
    chosen = {dep: selected for dep, selected in chosen.items() if dep in retained}
    for dep, selected in chosen.items():
        for owner, minimum in requirements.get(dep, {}).items():
            if owner not in retained:
                continue
            try:
                compatible = semver.parse(selected) >= semver.parse(minimum)
            except ValueError:
                fail("E_DEP_CONFLICT", "Non-version dependency constraint requires manual review: " + owner)
            if not compatible:
                fail("E_DEP_CONFLICT", "Resolved version violates a retained dependency: " + dep)
    firebase = {n: (chosen.get(n) or v.get("version")) for n, v in locked.items()
                if n.startswith("com.google.firebase.") and n not in removed}
    firebase.update({n: v for n, v in chosen.items() if n.startswith("com.google.firebase.")})
    if len(set(firebase.values())) > 1:
        fail("E_GROUP_POLICY", "Firebase modules require an atomic family plan; no grouped apply is authorized")
    return chosen, items, old_closure, retained


def blockers(root):
    issues = []
    if status(root):
        issues.append("E_DIRTY")
    if (root / "Temp/UnityLockfile").exists():
        issues.append("E_PROJECT_OPEN")
    return issues


def make_plan(root, names, version=None, registry=None):
    root = Path(root).resolve()
    top = Path(git(root, "rev-parse", "--show-toplevel").stdout.decode().strip()).resolve()
    if file_identity(root, root) != file_identity(top, root):
        fail("E_PROJECT", "Unity project must be the Git root", 4)
    manifest, lock = read_json(root / MANIFEST), read_json(root / LOCK)
    direct, locked = manifest.get("dependencies"), lock.get("dependencies")
    if (not isinstance(direct, dict) or not isinstance(locked, dict)
            or any(not isinstance(n, str) or not isinstance(v, str) for n, v in direct.items())
            or any(not isinstance(n, str) or not isinstance(v, dict) for n, v in locked.items())):
        fail("E_LOCK", "Manifest and resolved lock are required", 4)
    mapping = mappings(manifest)
    registry = registry or Registry(mapping)
    if registry.registries != mapping:
        fail("E_SCOPE", "Registry mapping differs from project scopes")
    unity = editor_version(root)
    names = sorted(names or [n for n in direct if n.startswith("com.riseon.")])
    entries = []
    for name in names:
        entry = {"name": name}
        try:
            if name not in direct:
                fail("E_ROOT", "Select a direct package root", 2)
            kind = source_kind(root, name, direct[name], locked)
            entry["source"] = kind
            if kind != "registry":
                fail("E_SOURCE_KIND", "Only registry roots can be upgraded", 4)
            site = config.registry_for(name, mapping).rstrip("/")
            if name.startswith("com.riseon.") and site != RISEON:
                fail("E_SCOPE", "RiseOn root is not mapped to the RiseOn registry")
            entry["registry"] = site
            old = locked[name].get("version")
            if (not old or semver.parse(old) < semver.parse(direct[name])
                    or locked[name].get("url", "").rstrip("/") != site):
                fail("E_LOCK", "Root lock identity/source differs from manifest", 4)
            target = version or latest(registry, name)
            if semver.parse(target) < semver.parse(old):
                fail("E_DOWNGRADE", "Downgrades are not allowed")
            entry.update(requested=direct[name], current=old, target=target)
            chosen, items, old_closure, retained = graph(root, manifest, locked, name, target, registry, unity)
            entry["graph"] = {n: {"version": v, "source": "builtin" if items[n].get("builtin") else "registry",
                                  "registry": None if items[n].get("builtin") else config.registry_for(n, mapping).rstrip("/"),
                                  "dependencies": items[n].get("dependencies", {})} for n, v in sorted(chosen.items())}
            # Old descendants shared with another root stay installed; only depth may change.
            for n in sorted((old_closure & retained) - set(chosen)):
                item = locked[n]
                entry["graph"][n] = {"version": item.get("version"), "source": item.get("source"),
                    "registry": item.get("url", "").rstrip("/") if item.get("source") == "registry" else None,
                    "dependencies": item.get("dependencies", {}),
                    "preservedLock": {key: value for key, value in item.items() if key != "depth"}}
            entry["removedPackages"] = sorted(old_closure - retained)
            entry["changedPackages"] = {n: {"from": locked.get(n, {}).get("version"), "to": v}
                for n, v in chosen.items() if locked.get(n, {}).get("version") != v}
            entry["changedPackages"].update({n: {"from": locked[n].get("version"), "to": None}
                                               for n in entry["removedPackages"]})
            entry["reviewRequired"] = bool(entry["changedPackages"])
            entry["ok"] = True
        except (UpgradeError, ValueError) as error:
            entry.update(ok=False, error=getattr(error, "code", "E_INPUT"))
        entries.append(entry)
    data = {"schemaVersion": 1, "readOnly": True, "project": str(root), "head": git(root, "rev-parse", "HEAD").stdout.decode().strip(),
            "unity": unity, "inputs": {p: sha((root / p).read_bytes()) for p in (MANIFEST, LOCK, "ProjectSettings/ProjectVersion.txt")},
            "blockers": blockers(root), "packages": entries, "harnessSha256": sha(HARNESS.read_bytes())}
    data["planSha256"] = sha(dump(data))
    return data


def external(path, root):
    path = Path(path).resolve()
    if file_identity(path, root).is_relative_to(file_identity(root, root)):
        fail("E_OUTPUT", "Reports and review files must be outside the game project", 2)
    return path


def allowed_change(relative):
    return (relative.startswith("Assets/") or relative == "ProjectSettings/PackageManagerSettings.asset") and not any(
        part.lower().endswith((".pass", ".p8", ".keystore")) or part.lower() == "riseon-play-api.json"
        for part in Path(relative).parts)


def review_changes(root, plan, review_path):
    from .yaml_migration import migrate
    review_path = external(review_path, root)
    review = read_json(review_path)
    if review.get("schemaVersion") != 1 or review.get("planSha256") != plan["planSha256"]:
        fail("E_MIGRATION_REQUIRED", "Review must bind the current plan hash", 7)
    entry = plan["packages"][0]
    execution = review.get("execution")
    if not isinstance(execution, dict) or set(execution) != {"targets", "smokeMethod"}:
        fail("E_REVIEW", "Review must specify execution targets and smokeMethod", 2)
    acknowledgements = review.get("packages", {})
    if not isinstance(acknowledgements, dict):
        fail("E_REVIEW", "packages must be an object", 2)
    if set(acknowledgements) != set(entry["changedPackages"]):
        fail("E_MIGRATION_REQUIRED", "Review every changed package, including transitive dependencies", 7)
    for name, versions in entry["changedPackages"].items():
        note = acknowledgements[name]
        if (not isinstance(note, dict) or not isinstance(note.get("changelog"), str) or not note["changelog"].strip()
                or not isinstance(note.get("apiAndData"), str) or not note["apiAndData"].strip()):
            fail("E_MIGRATION_REQUIRED", "Review complete old-to-new changelog/API/data interval: " + name, 7)
    changes = {}
    identities = set()
    if not isinstance(review.get("files", []), list):
        fail("E_REVIEW", "files must be an array", 2)
    for item in review.get("files", []):
        if not isinstance(item, dict) or set(item) != {"path", "beforeSha256", "afterSha256", "contentFile"}:
            fail("E_REVIEW", "Invalid reviewed replacement", 2)
        rel = item["path"]
        path = project_path(root, rel)
        identity = file_identity(path, root)
        if not allowed_change(rel) or identity in identities:
            fail("E_REVIEW", "Replacement must be an explicit Assets file or package manager settings", 2)
        identities.add(identity)
        before = sha(path.read_bytes()) if path.is_file() else None
        if before != item["beforeSha256"]:
            fail("E_MIGRATION_PRECONDITION", "Replacement before hash differs: " + rel, 7)
        content = external(review_path.parent / item["contentFile"], root).read_bytes()
        if sha(content) != item["afterSha256"]:
            fail("E_MIGRATION_PRECONDITION", "Replacement content hash differs", 7)
        changes[rel] = content
    rules = review.get("migrations", [])
    if not isinstance(rules, list):
        fail("E_REVIEW", "migrations must be an array", 2)
    migrated, counts = migrate(root, rules)
    if {file_identity(p, root) for p in migrated} & identities:
        fail("E_MIGRATION_PRECONDITION", "A file cannot have both YAML and manual replacements", 7)
    changes.update(migrated)
    identities.update(file_identity(p, root) for p in migrated)
    generated = review.get("generated", [])
    if (not isinstance(generated, list) or any(not isinstance(p, str) or not allowed_change(p) for p in generated)
            or len({file_identity(p, root) for p in generated}) != len(generated)
            or {file_identity(p, root) for p in generated} & identities):
        fail("E_REVIEW", "Invalid generated-file allowlist", 2)
    for rel in generated:
        project_path(root, rel)
    return changes, generated, counts, sha(review_path.read_bytes())


def lock_check(root, plan):
    locked = read_json(root / LOCK).get("dependencies", {})
    entry = plan["packages"][0]
    for name in entry["removedPackages"]:
        if name in locked:
            fail("E_UNITY_RESOLVE", "Unity retained a dependency approved for removal: " + name, 7)
    for name, expected in entry["graph"].items():
        actual = locked.get(name, {})
        if "preservedLock" in expected and {key: value for key, value in actual.items() if key != "depth"} != expected["preservedLock"]:
            fail("E_UNITY_RESOLVE", "Unity changed a shared dependency beyond its depth: " + name, 7)
        if (actual.get("version") != expected["version"] or actual.get("source") != expected["source"]
                or actual.get("dependencies", {}) != expected["dependencies"]
                or (expected["source"] == "registry" and actual.get("url", "").rstrip("/") != expected["registry"])):
            fail("E_UNITY_RESOLVE", "Unity resolved a different dependency/source: " + name, 7)
    return locked


def unity_log_errors(text):
    lines = text.splitlines()
    recovered = max((i for i, line in enumerate(lines)
                     if line.startswith("[Licensing::Client] Successfully updated license, isAsync: True")), default=-1)
    advisories = {"[Licensing::Module] LicensingClient has failed validation; ignoring",
                  "[Licensing::Module] Error: Access token is unavailable; failed to update"}
    pattern = re.compile(r"(?i)(scripts have compiler errors|Aborting batchmode|\b(?:error|exception):|licens(?:e|ing).*fail)")
    compiler = set(compiler_log.errors(text))
    return [line for i, line in enumerate(lines) if (line.strip() in compiler or pattern.search(line))
            and not (line.strip() in advisories and i < recovered)]


def invoke_unity(args, root, reports, phase, target="Editor"):
    result_path = reports / (phase + ".json")
    log = reports / (phase + ".log")
    if result_path.exists():
        fail("E_REPORT", "Use a fresh report directory", 4)
    arguments = ["-projectPath", str(root), "-standaloneBuildSubtarget", "Player", "-buildTarget", sandbox.editor_target() if target == "Editor" else
                 {"StandaloneWindows64": "Win64", "StandaloneLinux64": "Linux64", "StandaloneOSX": "OSXUniversal"}.get(target, target),
                 "-executeMethod", "RiseOn.Upgrade.ResolveAndCheck.Run", "-riseonPhase", phase,
                 "-riseonTarget", target, "-riseonResult", str(result_path), "-riseonSmoke", args.smoke_method]
    try:
        code = sandbox.run_unity(args.unity, arguments, log, args.timeout, updater_profile=False)
    except (ValueError, OSError):
        fail("E_UNITY_RESOLVE" if phase == "resolve" else "E_COMPILE", "Unity failed/timed out; inspect " + str(log), 7)
    error_code = "E_UNITY_RESOLVE" if phase == "resolve" else "E_COMPILE"
    if code or not result_path.is_file():
        fail(error_code, "Unity did not complete successfully; inspect " + str(log), 7)
    result = read_json(result_path)
    if not result.get("ok") or result.get("phase") != phase or result.get("target") != target or result.get("unity") != editor_version(root):
        fail(error_code, "Unity result identity/checks failed", 7)
    text = log.read_bytes().decode("utf-8", "replace") if log.exists() else ""
    if unity_log_errors(text):
        fail(error_code, "Unity log contains an error; inspect " + str(log), 7)


def apply_upgrade(args, plan):
    root = args.project.resolve()
    if len(plan["packages"]) != 1 or not plan["packages"][0].get("ok"):
        fail("E_PLAN", "Apply requires one valid root plan", 4)
    if plan["blockers"]:
        fail(plan["blockers"][0], "Close the project Editor and start from a clean Git tree", 4)
    if not plan["packages"][0]["changedPackages"]:
        print(dump(dict(plan, state="NO_CHANGE")).decode(), end="")
        return 0
    if (not args.review or not args.unity or not args.report_dir or not args.target
            or not args.smoke_method or not re.fullmatch(r"[A-Za-z_][\w.]+\.[A-Za-z_]\w*", args.smoke_method)
            or args.timeout <= 0):
        fail("E_INPUT", "Apply requires --review, --unity, --target, --smoke-method, --report-dir and a positive timeout", 2)
    args.unity = args.unity.resolve()
    if not args.unity.is_file():
        fail("E_UNITY_VERSION", "Unity executable is unavailable", 4)
    # Verify the executable before writing to the game, including license errors.
    version_code, version_text, version_log = read_version(args.unity)
    if version_code or plan["unity"] not in version_text.split():
        fail("E_UNITY_VERSION", "Unity executable must match ProjectVersion exactly; inspect " + str(version_log), 4)
    reports = external(args.report_dir, root)
    if reports.exists():
        fail("E_REPORT", "Use a new report directory", 4)
    replacements, generated, counts, review_hash = review_changes(root, plan, args.review)
    reviewed_execution = read_json(args.review)["execution"]
    if reviewed_execution != {"targets": list(dict.fromkeys(args.target)), "smokeMethod": args.smoke_method}:
        fail("E_REVIEW", "Execution arguments differ from reviewed targets/smoke method", 2)
    manifest = read_json(root / MANIFEST)
    entry = plan["packages"][0]
    manifest["dependencies"][entry["name"]] = entry["target"]
    raw = (root / MANIFEST).read_bytes()
    eol = b"\r\n" if b"\r\n" in raw else b"\n"
    content = dump(manifest).replace(b"\n", eol)
    if raw.startswith(b"\xef\xbb\xbf"):
        content = b"\xef\xbb\xbf" + content
    replacements[MANIFEST] = content
    harness_rel = "Assets/RiseOnUpgrade/Editor/ResolveAndCheck.cs"
    temporary = ["Assets/RiseOnUpgrade.meta", "Assets/RiseOnUpgrade/Editor.meta", harness_rel, harness_rel + ".meta"]
    harness = project_path(root, harness_rel)
    if harness.parent.parent.exists() or any(project_path(root, p).exists() for p in temporary):
        fail("E_HARNESS", "Temporary Assets/RiseOnUpgrade must not exist", 4)
    allowlist = set(replacements) | set(generated) | {LOCK}
    ignored = git(root, "check-ignore", "--", *sorted(allowlist), check=False)
    if ignored.returncode != 1:
        fail("E_REVIEW", "Allowlisted files must not be ignored by Git", 2)
    before_lock = read_json(root / LOCK)["dependencies"]
    protected = {p: (root / p).read_bytes() for p in ("ProjectSettings/ProjectSettings.asset", "ProjectSettings/ProjectVersion.txt") if (root / p).exists()}
    # All preconditions are checked again immediately before the first write.
    if blockers(root) or git(root, "rev-parse", "HEAD").stdout.decode().strip() != plan["head"]:
        fail("E_STALE_PLAN", "Project changed after planning", 4)
    if any(sha((root / p).read_bytes()) != h for p, h in plan["inputs"].items()):
        fail("E_STALE_PLAN", "Plan input bytes changed", 4)
    reports.mkdir(parents=True)
    journal = {"schemaVersion": 1, "state": "PREPARED", "planSha256": plan["planSha256"], "reviewSha256": review_hash,
               "head": plan["head"], "before": {p: sha((root / p).read_bytes()) if (root / p).is_file() else None for p in sorted(allowlist)},
               "planned": {p: sha(b) for p, b in replacements.items()}}
    atomic(reports / "journal.json", dump(journal))
    # Persist the reviewable diff outside the project before modifying any asset.
    diff = ""
    for p, data in replacements.items():
        old = (root / p).read_bytes() if (root / p).is_file() else b""
        diff += "".join(difflib.unified_diff(old.decode("utf-8-sig", "replace").splitlines(True),
            data.decode("utf-8-sig", "replace").splitlines(True), fromfile="a/" + p, tofile="b/" + p))
    atomic(reports / "review.diff", diff.encode("utf-8"))
    installed = False
    try:
        for p, data in replacements.items():
            atomic(project_path(root, p), data)
        journal["state"] = "WRITTEN"
        atomic(reports / "journal.json", dump(journal))
        harness.parent.mkdir(parents=True)
        harness.write_bytes(HARNESS.read_bytes())
        installed = True
        invoke_unity(args, root, reports, "resolve")
        lock_check(root, plan)
        for target in dict.fromkeys(args.target):
            invoke_unity(args, root, reports, "check-" + target, target)
        journal["state"] = "CHECKED"
    except Exception:
        journal["state"] = "CHECK_FAILED"
        atomic(reports / "journal.json", dump(journal))
        raise
    finally:
        if installed:
            # Remove only our new harness and its Unity-created metadata.
            for rel in reversed(temporary):
                path = project_path(root, rel)
                if path.is_file():
                    path.unlink()
            for path in (harness.parent, harness.parent.parent):
                if path.exists() and not any(path.iterdir()):
                    path.rmdir()
    actual_lock = lock_check(root, plan)
    for name, old in before_lock.items():
        actual = actual_lock.get(name)
        if name in entry["removedPackages"]:
            if actual is not None:
                fail("E_UNEXPECTED_DIFF", "Unity retained a removed dependency: " + name, 7)
        elif name not in entry["graph"]:
            if actual != old:
                fail("E_UNEXPECTED_DIFF", "Unity changed a lock entry outside the approved closure: " + name, 7)
        elif (actual and actual.get("source") in ("registry", "builtin")
                and semver.parse(actual["version"]) < semver.parse(old["version"])):
            fail("E_DOWNGRADE", "Unity downgraded an installed dependency", 7)
    if set(actual_lock) - set(before_lock) - set(entry["graph"]):
        fail("E_UNEXPECTED_DIFF", "Unity added an unplanned lock dependency", 7)
    for p, raw in protected.items():
        if (root / p).read_bytes() != raw:
            fail("E_UNEXPECTED_DIFF", "Unity changed game/build version settings", 7)
    for p, raw in replacements.items():
        if project_path(root, p).read_bytes() != raw:
            fail("E_UNEXPECTED_DIFF", "Unity changed reviewed replacement bytes: " + p, 7)
    # Use NUL-delimited Git output so Unicode/spaces/renames cannot hide paths.
    changed = set(git(root, "diff", "--name-only", "-z", "HEAD").stdout.decode("utf-8").rstrip("\0").split("\0")) - {""}
    changed |= set(git(root, "ls-files", "--others", "--exclude-standard", "-z").stdout.decode("utf-8").rstrip("\0").split("\0")) - {""}
    if not changed or not changed <= allowlist:
        fail("E_UNEXPECTED_DIFF", "Unreviewed files changed; inspect git status before continuing", 7)
    if git(root, "diff", "--cached", "--name-only", "-z").stdout:
        fail("E_UNEXPECTED_DIFF", "Index changed during checks", 7)
    if git(root, "rev-parse", "HEAD").stdout.decode().strip() != plan["head"] or (root / "Temp/UnityLockfile").exists():
        fail("E_STALE_PLAN", "HEAD or Editor state changed during checks", 4)
    worktree = {p: project_path(root, p).read_bytes() for p in changed}
    expected_git = filter_bytes(root, worktree, to_worktree=False)
    journal.update(state="READY_TO_COMMIT", after={p: sha(b) for p, b in worktree.items()})
    atomic(reports / "journal.json", dump(journal))
    if git(root, "add", "--", *sorted(changed), check=False).returncode:
        fail("E_COMMIT", "Git add failed; reviewed files remain for manual inspection", 6)
    for p, raw in expected_git.items():
        if git(root, "show", ":" + p).stdout != raw:
            fail("E_COMMIT", "Staged bytes differ from reviewed Git-filtered bytes", 6)
    if git(root, "commit", "-m", "~Update RiseOn " + entry["name"] + " " + entry["target"], check=False).returncode:
        journal["state"] = "COMMIT_FAILED"
        atomic(reports / "journal.json", dump(journal))
        fail("E_COMMIT", "Commit failed; no rollback or push; inspect staged files", 6)
    commit = git(root, "rev-parse", "HEAD").stdout.decode().strip()
    if git(root, "rev-parse", "HEAD^").stdout.decode().strip() != plan["head"]:
        fail("E_COMMIT", "Commit parent changed", 6)
    committed = set(git(root, "diff-tree", "--no-commit-id", "--name-only", "-r", "-z", "HEAD").stdout.decode().rstrip("\0").split("\0"))
    if committed != changed or any(git(root, "show", "HEAD:" + p).stdout != raw for p, raw in expected_git.items()) or status(root):
        fail("E_COMMIT", "Committed tree or remaining worktree differs from reviewed files", 6)
    journal.update(state="COMMITTED", commit=commit)
    atomic(reports / "journal.json", dump(journal))
    print(dump({"ok": True, "state": "COMMITTED", "commit": commit, "journal": str(reports / "journal.json"), "migrationCounts": counts}).decode(), end="")
    return 0


def command(args):
    root = args.project.resolve()
    if args.all_riseon and (args.apply or args.version):
        fail("E_GROUP_POLICY", "--all-riseon only creates independent plans", 2)
    plan = make_plan(root, [args.pack] if args.pack else None, args.version)
    if args.apply:
        return apply_upgrade(args, plan)
    if args.json_output:
        atomic(external(args.json_output, root), dump(plan))
    print(dump(plan).decode(), end="")
    return 0 if plan["packages"] and all(p["ok"] for p in plan["packages"]) else 3


def add_commands(commands):
    parser = commands.add_parser("upgrade-game", help="Plan by default; --apply writes, checks and commits ONE reviewed root locally")
    parser.add_argument("--project", required=True, type=Path)
    roots = parser.add_mutually_exclusive_group(required=True)
    roots.add_argument("--pack")
    roots.add_argument("--all-riseon", action="store_true")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--plan", action="store_true")
    mode.add_argument("--apply", action="store_true")
    parser.add_argument("--version")
    parser.add_argument("--json-output", type=Path)
    parser.add_argument("--review", type=Path)
    parser.add_argument("--unity", type=Path)
    parser.add_argument("--target", action="append", choices=["Android", "iOS", "StandaloneWindows64", "StandaloneLinux64", "StandaloneOSX"])
    parser.add_argument("--smoke-method", help="Reviewed static bool Namespace.Type.Method()")
    parser.add_argument("--timeout", type=int, default=900)
    parser.add_argument("--report-dir", type=Path)
    parser.set_defaults(func=command)
