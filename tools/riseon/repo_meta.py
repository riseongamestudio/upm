"""Read and synchronize public metadata for RiseOn pack repositories.

The package manifest (or riseon-pack.json for a monorepo) is the source of
truth. GitHub is only updated through the authenticated ``gh`` CLI.
"""
import argparse
import base64
import json
import re
import subprocess
import urllib.error
import urllib.request
from pathlib import Path, PureWindowsPath

OWNER = "riseongamestudio"
EXCLUDED = {"FishSort-Tools", "Planka", "Cockdex", "riseon-store-cli"}
_OPENUPM_INDEX = None


def _run(*args, timeout=30, input=None):
    result = subprocess.run(args, input=input, text=True, encoding="utf-8", errors="replace",
                            capture_output=True, timeout=timeout, check=True)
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
                           "--json", "name,isPrivate,isArchived,defaultBranchRef,description,repositoryTopics,homepageUrl"))


def _local_manifest(repo, local_root=None, ref=None):
    root = Path(local_root) if local_root else None
    if root and (root / "riseon-pack.json").is_file():
        pack = json.loads((root / "riseon-pack.json").read_text(encoding="utf-8-sig"))
        if len(pack.get("packages", [])) > 1 and not str(pack.get("description", "")).strip():
            raise ValueError(f"{repo}: monorepo riseon-pack.json requires an English description")
        entries = []
        for entry in pack.get("packages", []):
            p = root / entry.get("path", ".") / "package.json"
            if not p.is_file():
                raise FileNotFoundError(f"{repo}: configured package manifest is missing: {p}")
            manifest = json.loads(p.read_text(encoding="utf-8-sig"))
            if manifest.get("name") != entry.get("name"):
                raise ValueError(f"{repo}: package manifest name does not match riseon-pack.json: {p}")
            entries.append(manifest)
        return pack, entries
    if root and (root / "package.json").is_file():
        return None, [json.loads((root / "package.json").read_text(encoding="utf-8-sig"))]
    if root and (root / "repo-meta.json").is_file():
        return _repo_meta(json.loads((root / "repo-meta.json").read_text(encoding="utf-8-sig"),), repo), []
    if root:
        raise FileNotFoundError(f"{root}: missing package.json, riseon-pack.json, or repo-meta.json")
    try:
        pack = _gh_json(repo, "riseon-pack.json", ref=ref)
    except FileNotFoundError:
        try:
            return _repo_meta(_gh_json(repo, "repo-meta.json", ref=ref), repo), []
        except FileNotFoundError:
            try:
                return None, [_gh_json(repo, "package.json", ref=ref)]
            except FileNotFoundError:
                raise FileNotFoundError(f"{repo}: missing riseon-pack.json, package.json, or repo-meta.json")
    if len(pack.get("packages", [])) > 1 and not str(pack.get("description", "")).strip():
        raise ValueError(f"{repo}: monorepo riseon-pack.json requires an English description")
    entries = []
    for entry in pack.get("packages", []):
        path = entry.get("path", ".")
        if not isinstance(path, str) or not path or path in (".", "./"):
            manifest_path = "package.json"
        elif (path.startswith(("/", "\\")) or Path(path).is_absolute() or
              PureWindowsPath(path).drive or ".." in Path(path).parts or ".." in PureWindowsPath(path).parts):
            raise ValueError(f"{repo}: package path is outside the repository: {path!r}")
        else:
            manifest_path = path.rstrip("/\\") + "/package.json"
        manifest = _gh_json(repo, manifest_path, ref=ref)
        if manifest.get("name") != entry.get("name"):
            raise ValueError(f"{repo}: package manifest name does not match riseon-pack.json: {manifest_path}")
        entries.append(manifest)
    return pack, entries


def _keywords(entries, repo):
    result = []
    for entry in entries:
        for key in entry.get("keywords", []):
            if isinstance(key, str) and re.fullmatch(r"[a-z0-9][a-z0-9-]*", key) and key not in result:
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
    if "unity" not in topics or "upm" not in topics:
        raise ValueError(f"{repo}: repo-meta.json topics must include unity and upm")
    if not isinstance(homepage, str):
        raise ValueError(f"{repo}: repo-meta.json homepage must be a string")
    return {"description": description.strip(), "topics": list(dict.fromkeys(topics)), "homepage": homepage}


def _description(pack, entries, repo):
    if pack and "topics" in pack and "packages" not in pack:
        return pack["description"]
    if pack and pack.get("description"):
        result = str(pack["description"]).strip()
        if len(result) > 160:
            raise ValueError(f"{repo}: description exceeds GitHub's 160-character limit")
        return result
    if pack is not None and not entries:
        if isinstance(pack, dict) and pack.get("description"):
            return pack["description"]
        raise ValueError(f"{repo}: repo-meta.json requires description")
    descriptions = [str(x.get("description", "")).strip() for x in entries if x.get("description")]
    if not descriptions:
        raise ValueError(f"{repo}: package.json has no description")
    if len(descriptions) == 1:
        if len(descriptions[0]) > 160:
            raise ValueError(f"{repo}: description exceeds GitHub's 160-character limit")
        return descriptions[0]
    result = f"{repo} Unity packages: " + "; ".join(descriptions) + "."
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


def expected(repo, local_root=None, openupm_registered=None, ref=None):
    pack, entries = _local_manifest(repo, local_root, ref=ref)
    if pack and "topics" in pack and "packages" not in pack:
        return {"description": pack["description"], "topics": pack["topics"], "homepage": pack["homepage"]}
    topics = ["unity", "upm"] + _keywords(entries, repo)[:6]
    names = [x.get("name") for x in entries if x.get("name")]
    if openupm_registered is None:
        openupm_registered = any(_openupm(name) for name in names)
    if openupm_registered:
        topics.insert(2, "openupm")
    homepage = ""
    if "openupm" in topics and names:
        homepage = "https://openupm.com/packages/" + names[0] + "/"
    description = _description(pack, entries, repo)
    return {"description": description,
            "topics": list(dict.fromkeys(topics)), "homepage": homepage}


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
            meta = expected(item["name"], local, None, ref=ref)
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
