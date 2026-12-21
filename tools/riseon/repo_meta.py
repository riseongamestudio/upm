"""Read and synchronize public metadata for RiseOn pack repositories.

The package manifest (or riseon-pack.json for a monorepo) is the source of
truth. GitHub is only updated through the authenticated ``gh`` CLI.
"""
import argparse
import base64
import json
import os
import re
import subprocess
import urllib.error
import urllib.request
from pathlib import Path, PurePosixPath, PureWindowsPath

OWNER = "riseongamestudio"
EXCLUDED = {"FishSort-Tools", "Planka", "Cockdex", "riseon-store-cli", "RemoteKit", "PeerLink"}
_OPENUPM_INDEX = None
_RESERVED_TOPICS = frozenset({"unity", "upm", "openupm", "package", "mirror"})
_ABSENT = object()


def _run(*args, timeout=30, input=None):
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="Never", GIT_ASKPASS="")
    result = subprocess.run(args, input=input, text=True, encoding="utf-8", errors="replace",
                            capture_output=True, timeout=timeout, check=True, env=env)
    return result.stdout


def _gh_json(repo, path=None, ref=None):
    endpoint = f"repos/{OWNER}/{repo}/contents"
    if path:
        endpoint += "/" + path.replace("\\", "/")
    if ref:
        endpoint += "?ref=" + ref
    try:
        raw = _run("gh", "api", endpoint)
    except subprocess.CalledProcessError as error:
        stderr = (error.stderr or "").lower()
        if "404" in stderr or "not found" in stderr:
            raise FileNotFoundError(f"{repo}/{path or ''}") from error
        raise RuntimeError(f"GitHub read failed for {repo}/{path or ''}: {error}") from error
    value = json.loads(raw)
    if isinstance(value, dict) and value.get("encoding") == "base64":
        return json.loads(base64.b64decode(value["content"]).decode("utf-8-sig"))
    return value


def _repo_list():
    return json.loads(_run("gh", "repo", "list", OWNER, "--limit", "1000",
                           "--json", "name,isPrivate,isArchived,isTemplate,defaultBranchRef,description,repositoryTopics,homepageUrl"))


def _manifest_path(configured, repo):
    """Return one portable repository-relative manifest path for either source."""
    if not isinstance(configured, str) or not configured.strip():
        raise ValueError(f"{repo}: package path must be a non-empty relative path")
    relative = PurePosixPath(configured.replace("\\", "/"))
    if (relative.is_absolute() or PureWindowsPath(configured).drive
            or ".." in relative.parts):
        raise ValueError(f"{repo}: package path is outside the repository: {configured!r}")
    return (relative / "package.json").as_posix()


class _RepositorySource:
    """Read repository-owned JSON with identical local/remote selection rules."""

    def __init__(self, repo, local_root=None, ref=None):
        self.repo = repo
        self.root = Path(local_root).resolve() if local_root is not None else None
        self.ref = ref

    def read(self, path):
        if self.root is None:
            value = _gh_json(self.repo, path, ref=self.ref)
        else:
            candidate = (self.root / path).resolve()
            try:
                candidate.relative_to(self.root)
            except ValueError as error:
                raise ValueError(f"{self.repo}: source path is outside the repository: {path!r}") from error
            value = json.loads(candidate.read_text(encoding="utf-8-sig"))
        if not isinstance(value, dict):
            raise ValueError(f"{self.repo}: {path} must contain a JSON object")
        return value

    def optional(self, path):
        try:
            return self.read(path)
        except FileNotFoundError:
            return _ABSENT


def _local_manifest(repo, local_root=None, ref=None):
    source = _RepositorySource(repo, local_root, ref)
    pack = source.optional("riseon-pack.json")
    if pack is _ABSENT:
        repo_meta = source.optional("repo-meta.json")
        if repo_meta is not _ABSENT:
            return _repo_meta(repo_meta, repo), []
        manifest = source.optional("package.json")
        if manifest is not _ABSENT:
            return None, [manifest]
        location = source.root or f"{repo}@{ref or 'default'}"
        raise FileNotFoundError(f"{location}: missing package.json, riseon-pack.json, or repo-meta.json")
    packages = pack.get("packages")
    if not isinstance(packages, list) or not packages or any(not isinstance(entry, dict) for entry in packages):
        raise ValueError(f"{repo}: riseon-pack.json packages must be a non-empty array of objects")
    entries = []
    for entry in packages:
        path = entry.get("path", ".")
        manifest = source.read(_manifest_path(path, repo))
        if manifest.get("name") != entry.get("name"):
            raise ValueError(f"{repo}: package manifest name does not match riseon-pack.json: {path}")
        entries.append(manifest)
    return pack, entries


def _keywords(entries, repo):
    result = []
    for entry in entries:
        for key in entry.get("keywords", []):
            if (isinstance(key, str) and re.fullmatch(r"[a-z0-9][a-z0-9-]*", key)
                    and key not in _RESERVED_TOPICS and key not in result):
                result.append(key)
    if not result and entries:
        raise ValueError(f"{repo}: package.json keywords are required")
    return list(dict.fromkeys(result))


def _repo_meta(value, repo):
    if not isinstance(value, dict):
        raise ValueError(f"{repo}: repo-meta.json must contain an object")
    description = value.get("description")
    topics = value.get("topics")
    homepage = value.get("homepage", "")
    if not isinstance(description, str) or not description.strip() or len(description.strip()) > 160:
        raise ValueError(f"{repo}: repo-meta.json requires a non-empty description of at most 160 characters")
    if not isinstance(topics, list) or not topics or any(
        not isinstance(topic, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]*", topic)
        for topic in topics
    ):
        raise ValueError(f"{repo}: repo-meta.json topics must be lowercase slug strings")
    if not ({"unity", "upm"}.issubset(topics) or "package" in topics or "mirror" in topics):
        raise ValueError(f"{repo}: repo-meta.json topics require package or both unity and upm")
    if "openupm" in topics:
        raise ValueError(f"{repo}: openupm requires a package manifest and verified registration")
    if not isinstance(homepage, str):
        raise ValueError(f"{repo}: repo-meta.json homepage must be a string")
    # A mirror declaration explicitly identifies a package producer even when it
    # has no package.json. A generic template, registry, or tool does not.
    if "mirror" in topics and "package" not in topics:
        topics = [*topics, "package"]
    return {"description": description.strip(), "topics": list(dict.fromkeys(
        topic for topic in topics if topic != "mirror")), "homepage": homepage}


def _description(pack, entries, repo, fallback=None):
    # The number of actual packages determines ownership, not the presence of
    # a similarly named field in another manifest.
    source = entries[0] if len(entries) == 1 else pack
    result = source.get("description")
    # Older monorepos predate the top-level riseon-pack description field.
    # Their GitHub About description is already the maintained repository
    # summary and is supplied only by the metadata sync caller. Package
    # validation remains strict because it does not pass this fallback.
    if len(entries) > 1 and (not isinstance(result, str) or not result.strip()):
        result = fallback
    if not isinstance(result, str) or not result.strip():
        raise ValueError(f"{repo}: {'package.json' if len(entries) == 1 else 'riseon-pack.json'} requires an English description")
    if len(result) > 160:
        raise ValueError(f"{repo}: description exceeds GitHub's 160-character limit")
    return result


def _openupm(name):
    global _OPENUPM_INDEX
    try:
        if _OPENUPM_INDEX is None:
            with urllib.request.urlopen("https://package.openupm.com/-/all", timeout=20) as response:
                payload = json.loads(response.read())
            if not isinstance(payload, dict) or not all(isinstance(name, str) for name in payload):
                raise ValueError("OpenUPM index schema is not an object of package IDs")
            _OPENUPM_INDEX = set(payload)
        return name in _OPENUPM_INDEX
    except (OSError, urllib.error.HTTPError, ValueError, KeyError, TypeError, AttributeError) as error:
        raise RuntimeError(f"OpenUPM lookup failed: {type(error).__name__}: {error}") from error


def _template_topics(topics, is_template):
    # Template manifests describe the repositories generated from them.
    # They must not repopulate the template's own GitHub topics.
    return [] if is_template else [topic for topic in topics if topic != "mirror"]


def expected(repo, local_root=None, openupm_registered=None, ref=None, *, is_template=False,
             description_fallback=None):
    # Missing/null GitHub status is unknown, not evidence of a real repository.
    if not isinstance(is_template, bool):
        raise ValueError(f"{repo}: GitHub isTemplate must be a boolean")
    pack, entries = _local_manifest(repo, local_root, ref=ref)
    if pack and "topics" in pack and "packages" not in pack:
        return {"description": pack["description"], "topics": _template_topics(pack["topics"], is_template),
                "homepage": pack["homepage"]}
    topics = ["unity", "upm", "package"] + _keywords(entries, repo)[:6]
    names = [x.get("name") for x in entries if x.get("name")]
    registered = [name for name in names if
                  (_openupm(name) if openupm_registered is None else openupm_registered)]
    if registered:
        topics.insert(2, "openupm")
    homepage = ""
    if registered:
        homepage = "https://openupm.com/packages/" + registered[0] + "/"
    description = _description(pack, entries, repo, fallback=description_fallback)
    return {"description": description,
            "topics": _template_topics(list(dict.fromkeys(topics)), is_template), "homepage": homepage}


def _current(item):
    topics = item.get("repositoryTopics") or []
    topics = [x.get("name") if isinstance(x, dict) else x for x in topics]
    return {"description": item.get("description") or "",
            "topics": sorted(x for x in topics if isinstance(x, str)),
            "homepage": item.get("homepageUrl") or ""}


def _set(repo, meta):
    _run("gh", "repo", "edit", f"{OWNER}/{repo}", "--description", meta["description"],
         "--homepage", meta["homepage"])
    _run("gh", "api", "--method", "PUT", f"repos/{OWNER}/{repo}/topics",
         "-H", "Accept: application/vnd.github+json", "--input", "-",
         input=json.dumps({"names": meta["topics"]}))


def execute(args):
    if getattr(args, "root", None) is not None and not getattr(args, "local", False):
        print(json.dumps({"ok": False, "rows": [], "errors": ["--root requires explicit --local mode"]}, indent=2))
        return 3
    items = _repo_list()
    selected = [x for x in items if not x.get("isPrivate") and not x.get("isArchived")
                and x["name"] not in EXCLUDED]
    if args.repo:
        selected = [x for x in selected if x["name"] in args.repo]
        missing = sorted(set(args.repo) - {x["name"] for x in selected})
        if missing:
            return print(json.dumps({"ok": False, "rows": [], "errors": [f"Unknown repository: {name}" for name in missing]}, indent=2)) or 3
    rows, failed = [], []
    for item in selected:
        try:
            local = None
            if args.local:
                if not args.root or len(selected) != 1:
                    raise ValueError("--local requires --root and exactly one --repo")
                local = args.root
            ref = ((item.get("defaultBranchRef") or {}).get("name") or "main")
            meta = expected(item["name"], local, None, ref=ref, is_template=item.get("isTemplate"),
                            description_fallback=item.get("description"))
            actual = _current(item)
            drift = actual != {**meta, "topics": sorted(meta["topics"])}
            if args.mode == "apply" and drift:
                _set(item["name"], meta)
                actual = {**meta, "topics": sorted(meta["topics"])}
            rows.append({"repo": item["name"], "source": "local-worktree" if local else f"remote:{ref}",
                         "openupm": "openupm" in meta["topics"], **actual, "drift": drift})
        except Exception as error:
            failed.append(f"{item['name']}: {type(error).__name__}: {error}")
    print(json.dumps({"ok": not failed and (args.mode == "apply" or not any(r["drift"] for r in rows)),
                      "rows": rows, "errors": failed}, ensure_ascii=False, indent=2))
    return 0 if not failed and (args.mode == "apply" or not any(r["drift"] for r in rows)) else 3


def add_commands(commands):
    parser = commands.add_parser("repo-meta", help="Check or apply GitHub pack metadata")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", dest="mode", action="store_const", const="check")
    mode.add_argument("--apply", dest="mode", action="store_const", const="apply")
    parser.add_argument("--repo", action="append", help="Repository name (repeatable)")
    parser.add_argument("--all", action="store_true")
    parser.add_argument("--root", type=Path, help="Local checkout used only with --local and one --repo")
    parser.add_argument("--local", action="store_true", help="Explicitly inspect a selected local checkout")
    parser.set_defaults(func=execute)
