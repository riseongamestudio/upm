"""Build a staged registry snapshot; served metadata and release bytes are immutable.

python index.py site --staging <new-folder> [--bootstrap]
Data failures produce a partial snapshot. Infrastructure/ownership failures leave no output.
"""
import argparse
import base64
import datetime
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

from tools.riseon import config, semver
from tools.riseon.validate import read_archive, valid_dependencies

SITE = "https://upm.riseongamestudio.com"
ROOT = Path(__file__).resolve().parent


class IndexFailure(ValueError):
    def __init__(self, code, message, exit_code=5):
        self.code, self.exit_code = code, exit_code
        super().__init__(f"{code}: {message}")


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def encoded(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=1) + "\n").encode("utf-8")


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(encoded(value))


def load_sources(path=ROOT / "sources.json", *, include_delisted=False):
    value = config.json_object(Path(path).read_bytes())
    if value.get("schemaVersion") != 1 or not isinstance(value.get("sources"), list) or not value["sources"]:
        raise IndexFailure("E_SOURCES", "Expected nonempty schemaVersion 1 sources", 3)
    owners, repos, identities = {}, set(), set()
    for source in value["sources"]:
        if not isinstance(source, dict):
            raise IndexFailure("E_SOURCES", "Source must be an object", 3)
        repo, packs = source.get("repository"), source.get("packages")
        if (not isinstance(repo, str) or not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo)
                or repo.lower() in repos or source.get("kind") not in ("riseon", "mirror")
                or not isinstance(packs, dict) or not packs):
            raise IndexFailure("E_SOURCES", "Invalid or duplicate source repository", 3)
        aliases = source.get("repositoryAliases")
        identity = source.get("repositoryId")
        if "repositoryAliases" in source or "repositoryId" in source:
            if (type(identity) is not int or identity <= 0 or identity in identities
                    or not isinstance(aliases, list) or not aliases
                    or any(not isinstance(alias, str) or not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", alias)
                           for alias in aliases)):
                raise IndexFailure("E_SOURCES", "Repository renames require a unique positive ID and explicit aliases", 3)
            identities.add(identity)
        names = [repo, *(aliases or [])]
        normalized = [name.lower() for name in names]
        if len(set(normalized)) != len(normalized) or repos.intersection(normalized):
            raise IndexFailure("E_OWNERSHIP", "Repository names and aliases must have one owner", 3)
        repos.update(normalized)
        for name, folder in packs.items():
            if not isinstance(name, str) or not re.fullmatch(r"[a-z0-9][a-z0-9._-]*", name):
                raise IndexFailure("E_SOURCES", "Invalid package ID", 3)
            config.package_path(folder)
            if name in owners:
                raise IndexFailure("E_OWNERSHIP", f"Duplicate owner for {name}", 3)
            owners[name] = source
    retired = value.get("retiredPackages", {})
    if not isinstance(retired, dict):
        raise IndexFailure("E_LIFECYCLE", "retiredPackages must map package IDs to active replacements", 3)
    for name, replacement in retired.items():
        if (not isinstance(name, str) or not re.fullmatch(r"[a-z0-9][a-z0-9._-]*", name)
                or not isinstance(replacement, str) or replacement not in owners):
            raise IndexFailure("E_LIFECYCLE", "Retirement requires a valid package ID and an active replacement", 3)
        if replacement == name or replacement in retired:
            raise IndexFailure("E_LIFECYCLE", "Retirement replacement must be active; chains/cycles are invalid", 3)
    delisted = value.get("delistedPackages", [])
    if (not isinstance(delisted, list)
            or any(not isinstance(name, str) or not re.fullmatch(r"[a-z0-9][a-z0-9._-]*", name) for name in delisted)
            or len(set(delisted)) != len(delisted) or set(delisted).intersection(owners)
            or not set(retired).issubset(set(owners) | set(delisted))):
        raise IndexFailure("E_LIFECYCLE", "Delisted packages must be unique valid IDs without active owners", 3)
    result = value["sources"], owners, retired
    return (*result, set(delisted)) if include_delisted else result


def resolve_source(source, http):
    """Resolve an allowlisted rename by immutable GitHub ID, never by API redirect."""
    result = dict(source)
    result.pop("_verifiedRepositories", None)
    if "repositoryId" not in source:
        return result
    identity = source["repositoryId"]
    remote = http.object(f"https://api.github.com/repositories/{identity}", api=True)
    names = [source["repository"], *source["repositoryAliases"]]
    if (type(remote.get("id")) is not int or remote["id"] != identity
            or remote.get("private") is not False or not isinstance(remote.get("full_name"), str)
            or remote["full_name"].lower() not in {name.lower() for name in names}):
        raise IndexFailure("E_OWNERSHIP", "Repository ID, public visibility or approved rename differs", 3)
    # Every approved name must still identify this repository. Recheck even
    # the current name: the ID and name endpoints can change between requests.
    # Only the not-yet-used canonical destination may be absent before rename.
    for name in names:
        try:
            named = http.object(f"https://api.github.com/repos/{name}", api=True,
                                repository_id=identity)
        except IndexFailure as error:
            if (error.code == "HTTP_404" and name == source["repository"]
                    and remote["full_name"].lower() in {a.lower() for a in source["repositoryAliases"]}):
                continue
            raise
        if (type(named.get("id")) is not int or named["id"] != identity
                or ("private" in named and named["private"] is not False)
                or ("full_name" in named and (not isinstance(named["full_name"], str)
                    or named["full_name"].lower() != remote["full_name"].lower()))):
            raise IndexFailure("E_OWNERSHIP", "Approved repository name was reused", 3)
    result["repository"] = remote["full_name"]
    result["_verifiedRepositories"] = tuple(dict.fromkeys([remote["full_name"], *names]))
    return result


def served_repositories(source):
    # Only resolve_source supplies aliases after a successful immutable-ID GET.
    return source.get("_verifiedRepositories", (source["repository"],))


class Http:
    """Bounded GET only; credentials are sent solely to api.github.com."""
    def __init__(self, opener=None, sleep=time.sleep):
        self.opener, self.sleep = opener or urllib.request.build_opener(NoApiRedirect()).open, sleep

    def get(self, url, *, api=False, limit=config.MAX_ARCHIVE_BYTES, repository_id=None):
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme != "https" or parsed.username or parsed.password or parsed.fragment:
            raise IndexFailure("E_URL", "Expected credential-free HTTPS URL", 3)
        if repository_id is not None and (not api or type(repository_id) is not int
                or repository_id <= 0 or not re.fullmatch(r"/repos/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", parsed.path)
                or parsed.query):
            raise IndexFailure("E_URL", "Repository identity probe requires an exact API name endpoint", 3)
        headers = {"User-Agent": "riseon-upm-index", "Accept": "application/vnd.github+json" if api else "*/*"}
        if api:
            if parsed.netloc != "api.github.com":
                raise IndexFailure("E_URL", "Unexpected API host", 3)
            # Do not forward Authorization to a redirected host.
            credential = os.environ.get("GH_TOKEN")
            if credential:
                headers["Authorization"] = "Bearer " + credential
        for attempt in range(3):
            try:
                request = urllib.request.Request(url, headers=headers)
                if api:
                    request.add_header("X-GitHub-Api-Version", "2022-11-28")
                if repository_id is not None:
                    request._riseon_repository_id = repository_id
                with self.opener(request, timeout=30) as response:
                    data = response.read(limit + 1)
                if len(data) > limit:
                    raise IndexFailure("E_BUDGET", "Response exceeds byte budget", 3)
                length = response.headers.get("Content-Length")
                if length is not None:
                    try:
                        expected = int(length)
                    except ValueError as error:
                        raise IndexFailure("E_TRANSPORT", "Invalid response Content-Length") from error
                    if expected != len(data):
                        raise IndexFailure("E_TRANSPORT", "Response body differs from Content-Length")
                return data
            except RepositoryNameRedirect as redirect:
                # A permanent Location to the already-verified immutable ID is
                # an identity witness. No redirected request is ever sent.
                return encoded({"id": redirect.repository_id})
            except urllib.error.HTTPError as error:
                if error.code in (429, 500, 502, 503, 504) and attempt < 2:
                    retry = error.headers.get("Retry-After") if error.headers else None
                    remaining = error.headers.get("X-RateLimit-Remaining") if error.headers else None
                    # A longer server cooldown is deferred to the next workflow, never shortened.
                    delay = int(retry) if retry and retry.isdigit() else 2 ** attempt if error.code != 429 else None
                    if delay is not None and delay <= 5 and remaining != "0":
                        self.sleep(delay)
                        continue
                # Preserve status, never response bodies, headers or credential-bearing URLs.
                raise IndexFailure(f"HTTP_{error.code}", f"GET {parsed.hostname} returned HTTP {error.code}") from error
            except (OSError, TimeoutError, http.client.HTTPException) as error:
                raise IndexFailure("E_TRANSPORT", f"GET {parsed.hostname}: {type(error).__name__}") from error
        raise AssertionError("unreachable")

    def object(self, url, *, api=False, repository_id=None):
        try:
            return config.json_object(self.get(url, api=api, limit=config.MAX_FILE_BYTES,
                                               repository_id=repository_id))
        except (ValueError, UnicodeError) as error:
            if isinstance(error, IndexFailure):
                raise
            raise IndexFailure("E_RESPONSE", "Expected JSON object") from error


class RepositoryNameRedirect(Exception):
    def __init__(self, repository_id):
        self.repository_id = repository_id


class NoApiRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        identity = getattr(req, "_riseon_repository_id", None)
        if (identity is not None and urllib.parse.urlsplit(req.full_url).netloc == "api.github.com"
                and code == 301 and newurl == f"https://api.github.com/repositories/{identity}"):
            raise RepositoryNameRedirect(identity)
        if req.has_header("Authorization") or urllib.parse.urlsplit(req.full_url).netloc == "api.github.com":
            raise IndexFailure("E_REDIRECT", "API redirect requires explicit identity inspection")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def http_client():
    return Http(urllib.request.build_opener(NoApiRedirect()).open)


def api_pages(http, repo, resource):
    for page in range(1, 1001):
        raw = http.get(f"https://api.github.com/repos/{repo}/{resource}?per_page=100&page={page}", api=True,
                       limit=config.MAX_FILE_BYTES)
        try:
            values = json.loads(raw)
        except (ValueError, UnicodeError, RecursionError) as error:
            raise IndexFailure("E_RESPONSE", f"Invalid {resource} JSON") from error
        if not isinstance(values, list):
            raise IndexFailure("E_RESPONSE", f"{resource} must be an array")
        yield from values
        if len(values) < 100:
            return  # A short page is the last one.
    raise IndexFailure("E_BUDGET", f"{resource} pagination budget exceeded")


def release_assets(release):
    if (not isinstance(release, dict) or not isinstance(release.get("draft"), bool)
            or not isinstance(release.get("prerelease"), bool) or not isinstance(release.get("assets"), list)):
        raise IndexFailure("E_RESPONSE", "Invalid release schema")
    if not release["draft"]:
        for asset in release["assets"]:
            if not isinstance(asset, dict) or not isinstance(asset.get("name"), str):
                raise IndexFailure("E_RESPONSE", "Invalid asset schema")
            if asset["name"].endswith(".tgz"):
                yield asset


def releases(http, repo, source, documents, retired=(), delisted=()):
    listed, by_tag = set(), {}
    for release in api_pages(http, repo, "releases"):
        assets = list(release_assets(release))
        by_tag[release.get("tag_name")] = release
        yield from assets
        listed.update(a["name"] for a in assets)
    if source["kind"] != "riseon":
        return
    # GitHub's releases collection can lag the tag endpoint after publication.
    # Discover unserved canonical tags independently; never revalidate served versions.
    checked = set()
    for item in api_pages(http, repo, "tags"):
        if not isinstance(item, dict) or not isinstance(item.get("name"), str):
            raise IndexFailure("E_RESPONSE", "Invalid tag schema")
        tag = item["name"]
        if tag in checked:
            continue
        checked.add(tag)
        candidates = [(name, tag[1:]) for name, folder in source["packages"].items()
                      if folder == "." and tag.startswith("v")]
        candidates += [(name, tag[len(name)+1:]) for name, folder in source["packages"].items()
                       if folder != "." and tag.startswith(name + "/")]
        if not candidates:
            continue
        # A root tag identifies the release version. Its archive identifies
        # which of the repository's historical or current package IDs owns it.
        version = candidates[0][1]
        try:
            semver.parse(version)
        except ValueError:
            continue
        expected = {f"{name}-{version}.tgz" for name, _ in candidates}
        if listed.intersection(expected) or any(
                version in documents.get(name, {}).get("versions", {}) for name, _ in candidates):
            continue
        endpoint = f"https://api.github.com/repos/{repo}/releases/tags/" + urllib.parse.quote(tag, safe="")
        # The collection lags only right after publication. Asking about every older tag
        # without a release would spend the hourly API quota within two or three runs.
        served = [documents.get(name, {}).get("versions") for name, _ in candidates]
        if tag not in by_tag and all(served) and all(
                semver.version_order(version) < max(map(semver.version_order, versions)) for versions in served):
            continue
        try:
            release = by_tag.get(tag) or http.object(endpoint, api=True)
        except IndexFailure as error:
            if error.code == "HTTP_404":
                continue  # A Git tag alone is not a published release.
            raise
        if release.get("tag_name") != tag:
            raise IndexFailure("E_RESPONSE", "Release tag differs from requested tag")
        assets = list(release_assets(release))
        if not release["draft"] and not any(a["name"] in expected for a in assets):
            # A historical release may contain only a retired package ID. It is
            # intentionally ignored after the replacement becomes canonical.
            historical = []
            for asset in assets:
                try:
                    old_name, _ = semver.asset_identity(asset["name"])
                except ValueError:
                    old_name = None
                historical.append(old_name)
            if historical and all(name in retired or name in delisted for name in historical):
                continue
            # A public release may become visible before its upload. Retry a bounded
            # number of times, then fail visibly so the next Index can retry it.
            for delay in (2, 4):
                http.sleep(delay)
                release = http.object(endpoint, api=True)
                if release.get("tag_name") != tag:
                    raise IndexFailure("E_RESPONSE", "Release tag differs from requested tag")
                assets = list(release_assets(release))
                if release["draft"] or any(a["name"] in expected for a in assets):
                    break
            else:
                raise IndexFailure("ASSET_PENDING", f"Published release {repo}/{tag} has no package asset", 8)
        if len(candidates) > 1 and sum(a["name"] in expected for a in assets) > 1:
            raise IndexFailure("E_COLLISION", f"Ambiguous root package release {repo}/{tag}", 3)
        yield from assets


def asset_url(repo, asset, *, repositories=None):
    url = asset.get("browser_download_url")
    parsed = urllib.parse.urlsplit(url) if isinstance(url, str) else None
    prefixes = tuple(f"/{name}/releases/download/" for name in (repositories or (repo,)))
    # A prefix is not an owner boundary if URL normalization can escape it.
    decoded = urllib.parse.unquote(parsed.path) if parsed else ""
    unsafe_segments = any(segment in (".", "..") for segment in decoded.split("/")) or "\\" in decoded
    if (not parsed or unsafe_segments or parsed.scheme != "https" or parsed.netloc != "github.com" or parsed.query
            or parsed.fragment or not parsed.path.startswith(prefixes) or parsed.username or parsed.password
            or urllib.parse.unquote(parsed.path.rsplit("/", 1)[-1]) != asset["name"]):
        raise IndexFailure("E_ASSET_URL", f"Invalid download URL for {repo}", 3)
    return url


def hashes(data):
    return {"sha256": hashlib.sha256(data).hexdigest(), "shasum": hashlib.sha1(data).hexdigest(),
            "integrity": "sha512-" + base64.b64encode(hashlib.sha512(data).digest()).decode()}


def read_manifest(data):
    with tempfile.TemporaryDirectory(prefix="riseon-index-archive-") as temp:
        path = Path(temp) / "asset.tgz"
        path.write_bytes(data)
        files = read_archive(path)
    manifest = config.json_object(files["package.json"])
    semver.parse(manifest.get("version"))
    if not valid_dependencies(manifest.get("dependencies", {})):
        raise ValueError("Dependencies must map package IDs to exact UPM versions")
    return manifest


def inspect_asset(http, repo, asset, name, version):
    url = asset_url(repo, asset)
    size = asset.get("size")
    if asset.get("state") != "uploaded" or type(size) is not int or size <= 0:
        raise IndexFailure("ASSET_PENDING", "Asset upload is incomplete", 8)
    if size > config.MAX_ARCHIVE_BYTES:
        raise IndexFailure("E_BUDGET", "Asset exceeds compressed archive budget", 3)
    data = http.get(url)
    if len(data) != size:
        raise IndexFailure("ASSET_PENDING", "Asset size differs from downloaded bytes", 8)
    digest = hashes(data)
    remote_digest = asset.get("digest")
    if remote_digest is not None and remote_digest != "sha256:" + digest["sha256"]:
        raise IndexFailure("E_DIGEST", "GitHub asset digest differs from bytes", 3)
    try:
        manifest = read_manifest(data)
    except (ValueError, UnicodeError, EOFError, OSError, tarfile.TarError) as error:
        raise IndexFailure("E_ARCHIVE", "Archive/manifest validation failed: " + type(error).__name__ + ": " + str(error), 3) from error
    if (manifest.get("name"), manifest.get("version")) != (name, version):
        raise IndexFailure("E_IDENTITY", "Manifest differs from asset name/version", 3)
    return manifest, dict(digest, url=url, assetId=asset["id"], size=size)


def snapshot_files(site):
    files = {}
    for folder, dirs, leaves in os.walk(site, followlinks=False):
        dirs[:] = [d for d in dirs if d != ".git"]
        for name in dirs + leaves:
            if (Path(folder) / name).is_symlink():
                raise IndexFailure("E_SNAPSHOT", "Snapshot contains a symlink", 3)
        for name in leaves:
            if name == ".git":
                continue
            path = Path(folder) / name
            rel = path.relative_to(site).as_posix()
            if not config_safe(rel):
                raise IndexFailure("E_SNAPSHOT", "Unsafe snapshot path", 3)
            if path.stat().st_size > config.MAX_FILE_BYTES:
                raise IndexFailure("E_BUDGET", "Snapshot file exceeds byte budget", 3)
            files[rel] = path.read_bytes()
    return files


def config_safe(path):
    from tools.riseon.validate import safe_path, secret_path
    return safe_path(path) and not secret_path(path)


def revision(files):
    digest = hashlib.sha256()
    for path in sorted(files):
        if path in ("-/revision.json", "-/deployed.json"):
            continue
        digest.update(path.encode("utf-8") + b"\0" + hashlib.sha256(files[path]).digest())
    return digest.hexdigest()


def load_documents(files, owners):
    docs = {}
    for path, data in files.items():
        if "/" in path or path.startswith(".") or path in ("README.md", "CNAME"):
            continue
        doc = config.json_object(data)
        if path not in owners or doc.get("name") != path or not isinstance(doc.get("versions"), dict):
            raise IndexFailure("E_SNAPSHOT", f"Invalid or unowned packument {path}", 3)
        if not isinstance(doc.get("time"), dict) or not isinstance(doc.get("dist-tags"), dict):
            raise IndexFailure("E_SNAPSHOT", f"Invalid packument structure {path}", 3)
        for version, manifest in doc["versions"].items():
            semver.parse(version)
            if not isinstance(manifest, dict) or (manifest.get("name"), manifest.get("version")) != (path, version):
                raise IndexFailure("E_SNAPSHOT", f"Invalid version metadata {path}@{version}", 3)
            dist = manifest.get("dist")
            if not isinstance(dist, dict) or not all(isinstance(dist.get(k), str) for k in ("tarball", "integrity", "shasum")):
                raise IndexFailure("E_SNAPSHOT", f"Invalid dist {path}@{version}", 3)
            source = owners[path]
            try:
                asset_url(source["repository"], {"browser_download_url": dist["tarball"],
                          "name": f"{path}-{version}.tgz"}, repositories=served_repositories(source))
            except IndexFailure as error:
                raise IndexFailure("E_OWNERSHIP", f"Served dist is outside owner of {path}", 3) from error
        docs[path] = doc
    return docs


def build(site, staging, *, sources=ROOT / "sources.json", http=None, bootstrap=False):
    site, staging = Path(site).resolve(), Path(staging).resolve()
    if site == staging or site in staging.parents or staging in site.parents or staging.exists():
        raise IndexFailure("E_STAGING", "Staging must be a new folder outside the source snapshot", 3)
    if not site.is_dir():
        raise IndexFailure("E_SNAPSHOT", "Source snapshot folder is missing", 3)
    http = http or http_client()
    entries, owners, retired, delisted = load_sources(sources, include_delisted=True)
    files = snapshot_files(site)
    # Explicit delisting removes current metadata, never asset-ledger history.
    # The saved registry branch must remove these same paths at rollout too.
    for name in delisted:
        files.pop(name, None)
    entries = [resolve_source(source, http) for source in entries]
    owners = {name: source for source in entries for name in source["packages"]}
    documents = load_documents(files, owners)
    if not documents and not bootstrap:
        raise IndexFailure("E_BOOTSTRAP", "Empty registry requires explicit --bootstrap", 3)
    quarantine = config.json_object(files.get("-/quarantine.json", b"{}"))
    ledger = config.json_object(files.get("-/assets.json", b"{}"))
    for key, item in ledger.items():
        if (not isinstance(item, dict) or type(item.get("assetId")) is not int
                or not isinstance(item.get("url"), str) or type(item.get("size")) is not int
                or not isinstance(item.get("sha256"), str) or not re.fullmatch("[0-9a-f]{64}", item["sha256"])):
            raise IndexFailure("E_SNAPSHOT", "Invalid asset ledger", 3)
    for identity, item in quarantine.items():
        if (not isinstance(item, dict) or str(item.get("assetId")) != identity
                or not isinstance(item.get("reason"), str) or type(item.get("retryable")) is not bool
                or type(item.get("attempts")) is not int or not isinstance(item.get("firstSeen"), str)):
            raise IndexFailure("E_SNAPSHOT", "Invalid quarantine entry", 3)
    # Retire historical validation failures for versions already served. Preserve
    # the audit record and its first resolution time across subsequent runs.
    for identity, item in list(quarantine.items()):
        if item.get("version") in documents.get(item.get("name"), {}).get("versions", {}) and "resolvedAt" not in item:
            quarantine[identity] = dict(item, resolvedAt=now(), resolution="SERVED_IMMUTABLE")
    observed, issues, added, cached_issues = {}, [], [], []
    # Finish all API enumeration and ownership checks before accepting any bytes.
    for source in entries:
        repo = source["repository"]
        for asset in releases(http, repo, source, documents, retired, delisted):
            if type(asset.get("id")) is not int or asset["id"] <= 0:
                raise IndexFailure("E_RESPONSE", "Asset ID must be a positive integer")
            try:
                name, version = semver.asset_identity(asset["name"])
            except ValueError:
                previous = quarantine.get(str(asset["id"]))
                if previous and not previous["retryable"]:
                    cached_issues.append(previous)
                else:
                    issues.append((repo, asset, None, None, IndexFailure("E_VERSION", "Invalid asset identity", 3)))
                continue
            # Retired/delisted package releases remain on GitHub for history but
            # are excluded from the active registry. Do not treat their old
            # assets as ownership collisions during a current Index run.
            if name in delisted:
                continue
            if name not in owners or owners[name]["repository"] != repo:
                raise IndexFailure("E_OWNERSHIP", f"{repo} cannot publish {name}", 3)
            key = name + "@" + version
            if key in observed:
                raise IndexFailure("E_COLLISION", f"Multiple assets for {key}", 3)
            if version not in documents.get(name, {}).get("versions", {}):
                asset_url(repo, asset)
            observed[key] = (repo, asset, name, version)
    active = list(cached_issues)
    for key, (repo, asset, name, version) in sorted(observed.items()):
        identity = str(asset["id"])
        existing = documents.get(name, {}).get("versions", {}).get(version)
        previous = quarantine.get(identity)
        if not isinstance(previous, (dict, type(None))):
            raise IndexFailure("E_SNAPSHOT", "Invalid quarantine entry", 3)
        if previous and not previous.get("retryable") and not existing:
            active.append(previous)
            continue
        # The packument is the authority for served versions, including snapshots
        # predating the ledger. Only new assets pass download/archive validation.
        if existing:
            continue
        try:
            manifest, digest = inspect_asset(http, repo, asset, name, version)
            timestamp = now()
            doc = documents.setdefault(name, {"name":name, "versions":{}, "time":{}})
            doc["versions"][version] = dict(manifest, dist={"tarball":digest["url"], "shasum":digest["shasum"], "integrity":digest["integrity"]})
            doc["time"][version] = doc["time"]["modified"] = timestamp
            stable = [v for v in doc["versions"] if not semver.parse(v).prerelease]
            if name not in retired or "dist-tags" not in doc:
                doc["dist-tags"] = {"latest":max(stable or list(doc["versions"]), key=semver.version_order)}
            added.append(key)
            ledger[key] = digest
            if identity in quarantine:
                quarantine[identity] = dict(quarantine[identity], resolvedAt=now())
        except IndexFailure as error:
            if error.exit_code == 5 and error.code != "HTTP_404":
                raise
            issues.append((repo, asset, name, version, error))
    for repo, asset, name, version, error in issues:
        identity = str(asset["id"])
        old = quarantine.get(identity, {})
        record = {"assetId":asset["id"], "repository":repo, "asset":asset["name"], "name":name, "version":version,
                  "reason":error.code, "message":str(error), "firstSeen":old.get("firstSeen", now()),
                  "lastChecked":now(), "attempts":old.get("attempts", 0)+1,
                  "retryable":error.code in ("HTTP_404", "ASSET_PENDING")}
        quarantine[identity] = record
        active.append(record)
    if not documents:
        raise IndexFailure("E_BOOTSTRAP", "Refusing to publish an empty registry", 3)
    for name, doc in documents.items():
        stable = [v for v in doc["versions"] if not semver.parse(v).prerelease]
        if not doc["versions"]:
            raise IndexFailure("E_SNAPSHOT", f"Empty packument {name}", 3)
        if name not in retired:
            doc["dist-tags"] = dict(doc["dist-tags"], latest=max(stable or list(doc["versions"]), key=semver.version_order))
        # Preserve bytes of unchanged packuments, including all served version metadata.
        if name not in files or config.json_object(files[name]) != doc:
            files[name] = encoded(doc)
    for name, replacement in retired.items():
        if name in documents and replacement not in documents:
            raise IndexFailure("E_LIFECYCLE", f"Replacement {replacement} for {name} has no served packument", 3)
    latest = []
    for name, doc in sorted(documents.items()):
        version = doc["dist-tags"].get("latest")
        if version not in doc["versions"] or version not in doc["time"]:
            raise IndexFailure("E_SNAPSHOT", f"Invalid latest/time for {name}", 3)
        if name in retired:
            continue
        latest.append({"name":name, "version":version, "date":doc["time"][version],
                       "description":doc["versions"][version].get("description", "")})
    files["-/v1/search"] = encoded({"objects":[{"package":p} for p in latest], "total":len(latest)})
    files["-/all"] = encoded({"_updated":0, **{p["name"]:p for p in latest}})
    files["-/quarantine.json"] = encoded(quarantine)
    files["-/assets.json"] = encoded(ledger)
    rev = revision(files)
    files["-/revision.json"] = encoded({"schemaVersion":1, "revision":rev})
    receipt = config.json_object(files.get("-/deployed.json", b"{}"))
    report = {"schemaVersion":1, "state":"PARTIAL" if active else "COMPLETE", "partial":bool(active),
              "added":added, "revision":rev, "deploy":receipt.get("revision") != rev,
              "issues":active, "exitCode":8 if active else 0}
    staging.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="riseon-snapshot-", dir=staging.parent) as temporary:
        candidate = Path(temporary) / "snapshot"
        for path, data in files.items():
            output = candidate / path
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_bytes(data)
        candidate.replace(staging)
    return report


def record_deployment(site, expected, run_url):
    site = Path(site)
    files = snapshot_files(site)
    if revision(files) != expected or config.json_object(files["-/revision.json"]).get("revision") != expected:
        raise IndexFailure("E_REVISION", "Deployment receipt revision differs from saved snapshot", 3)
    write_json(site / "-" / "deployed.json", {"schemaVersion":1, "revision":expected, "servedAt":now(), "runUrl":run_url})


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("site", type=Path)
    parser.add_argument("--staging", type=Path)
    parser.add_argument("--sources", type=Path, default=ROOT / "sources.json")
    parser.add_argument("--bootstrap", action="store_true")
    parser.add_argument("--report", type=Path)
    parser.add_argument("--record-deployed", metavar="REVISION")
    parser.add_argument("--run-url", default="")
    args = parser.parse_args(argv)
    try:
        if args.record_deployed:
            record_deployment(args.site, args.record_deployed, args.run_url)
            report = {"state":"DEPLOYED", "revision":args.record_deployed, "exitCode":0}
        else:
            if args.staging is None:
                parser.error("--staging is required when building")
            report = build(args.site, args.staging, sources=args.sources, bootstrap=args.bootstrap)
        if args.report:
            write_json(args.report, report)
        if os.environ.get("GITHUB_OUTPUT") and not args.record_deployed:
            with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
                output.write(f"added={len(report['added'])}\ndeploy={int(report['deploy'])}\npartial={int(report['partial'])}\nrevision={report['revision']}\n")
        print(encoded(report).decode(), end="")
        # Partial snapshots must be saved/deployed before the workflow returns exit 8.
        return 0
    except (IndexFailure, ValueError, OSError, KeyError) as error:
        code = getattr(error, "exit_code", 3)
        report = {"state":"FAILED", "exitCode":code, "error":str(error) if isinstance(error, IndexFailure) else type(error).__name__}
        if args.report:
            write_json(args.report, report)
        print(encoded(report).decode(), end="")
        return code


if __name__ == "__main__":
    raise SystemExit(main())
