"""Read-only remote tag/run/asset/registry/client diagnosis (Python 3.11+).

python tools/riseon/doctor.py <package> <version> [--client-manifest <manifest.json>]
"""
import argparse
from pathlib import Path
import re
import sys
import urllib.parse

# The Index consumer contract is also used to inspect exact downloaded archives.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import index as registry_index
from tools.riseon import config, semver


def api(http, repo, endpoint, *, absent=False):
    try:
        return http.object(f"https://api.github.com/repos/{repo}/{endpoint}", api=True)
    except registry_index.IndexFailure as error:
        if absent and error.code == "HTTP_404":
            return None
        raise


def remote_tag(http, repo, tag):
    value = api(http, repo, "git/ref/tags/" + urllib.parse.quote(tag, safe=""), absent=True)
    if value is None:
        return None
    seen = set()
    for _ in range(8):
        obj = value.get("object")
        if not isinstance(obj, dict) or not isinstance(obj.get("sha"), str) or not re.fullmatch(r"[0-9a-f]{40}", obj["sha"]):
            raise registry_index.IndexFailure("E_TAG", "Invalid tag object")
        if obj.get("type") == "commit":
            return obj["sha"]
        if obj.get("type") != "tag" or obj["sha"] in seen:
            raise registry_index.IndexFailure("E_TAG", "Invalid or cyclic annotated tag")
        seen.add(obj["sha"])
        value = api(http, repo, "git/tags/" + obj["sha"])
    raise registry_index.IndexFailure("E_TAG", "Annotated tag depth budget exceeded")


def matching_run(http, repo, workflow, commit, tag):
    query = urllib.parse.urlencode({"head_sha":commit, "per_page":100})
    response = api(http, repo, f"actions/workflows/{workflow}/runs?{query}", absent=True)
    if response is None:
        return {"state":"WORKFLOW_NOT_FOUND"}
    runs = response.get("workflow_runs")
    if not isinstance(runs, list) or any(not isinstance(r, dict) for r in runs):
        raise registry_index.IndexFailure("E_RESPONSE", "Invalid workflow runs")
    matches = [r for r in runs if r.get("head_sha") == commit and r.get("head_branch") == tag]
    if not matches:
        return {"state":"RUN_NOT_FOUND"}
    latest = max(matches, key=lambda r:(r.get("run_number", 0), r.get("run_attempt", 0)))
    return {"state":"RUN_FOUND", **{k:latest.get(k) for k in ("id", "html_url", "head_sha", "status", "conclusion", "run_attempt")}}


def client_scope(path, name, site):
    manifest = config.json_object(Path(path).read_bytes())
    registries = manifest.get("scopedRegistries", [])
    if not isinstance(registries, list):
        raise registry_index.IndexFailure("E_CLIENT", "scopedRegistries must be an array", 3)
    matches = []
    for entry in registries:
        if (not isinstance(entry, dict) or not isinstance(entry.get("url"), str)
                or not isinstance(entry.get("scopes"), list) or any(not isinstance(s, str) for s in entry["scopes"])):
            raise registry_index.IndexFailure("E_CLIENT", "Invalid registry entry", 3)
        for scope in entry["scopes"]:
            if name == scope or name.startswith(scope + "."):
                matches.append((len(scope), entry["url"], scope))
    if not matches:
        return {"state":"CLIENT_SCOPE_MISSING"}
    best = max(m[0] for m in matches)
    selected = {(url.rstrip("/"), scope) for length, url, scope in matches if length == best}
    if len({url for url, scope in selected}) > 1:
        return {"state":"CLIENT_SCOPE_COLLISION"}
    url, scope = sorted(selected)[0]
    result = {"state":"CLIENT_SCOPE_OK" if url == site.rstrip("/") else "CLIENT_SCOPE_WRONG", "url":url, "scope":scope}
    dependency = manifest.get("dependencies", {}).get(name) if isinstance(manifest.get("dependencies", {}), dict) else None
    result["dependency"] = dependency
    return result


def client_resolution(path, name, version, site):
    lock = Path(path).with_name("packages-lock.json")
    result = {"state":"CLIENT_RESOLUTION_UNVERIFIED", "reason":"LOCK_MISSING"}
    try:
        data = lock.read_bytes()
    except FileNotFoundError:
        return result
    document = config.json_object(data)
    dependencies = document.get("dependencies")
    if not isinstance(dependencies, dict):
        raise registry_index.IndexFailure("E_CLIENT", "Lock dependencies must be an object", 3)
    if name not in dependencies:
        return dict(result, reason="PACKAGE_NOT_LOCKED")
    entry = dependencies[name]
    if not isinstance(entry, dict):
        raise registry_index.IndexFailure("E_CLIENT", "Invalid locked dependency", 3)
    for field, expected in (("source", "registry"), ("version", version), ("url", site.rstrip("/"))):
        if field not in entry:
            continue
        value = entry[field]
        if not isinstance(value, str) or not value:
            raise registry_index.IndexFailure("E_CLIENT", "Invalid locked dependency " + field, 3)
        result[field] = value
        if (value.rstrip("/") if field == "url" else value) != expected:
            return dict(result, state="CLIENT_RESOLUTION_WRONG", reason=field.upper() + "_MISMATCH")
    if any(field not in entry for field in ("source", "version", "url")):
        return dict(result, reason="LOCK_INCOMPLETE")
    result.update(state="CLIENT_RESOLUTION_VERIFIED")
    del result["reason"]
    return result


def diagnose(name, version, *, sources=registry_index.ROOT / "sources.json", site=registry_index.SITE,
             client_manifest=None, snapshot=None, expected_sha=None, release_receipt=None, http=None):
    semver.parse(version)
    _, owners, retired = registry_index.load_sources(sources)
    if name not in owners:
        raise registry_index.IndexFailure("E_OWNERSHIP", "Package has no allowlisted owner", 3)
    source = owners[name]
    repo, folder = source["repository"], source["packages"][name]
    tag = version if source["kind"] == "mirror" else "v" + version if folder == "." else name + "/" + version
    http = http or registry_index.http_client()
    result = {"schemaVersion":1, "readOnly":True, "repository":repo, "name":name, "version":version, "tag":tag,
              "state":"TAG_NOT_FOUND", "indexRequest":"UNKNOWN", "exitCode":6}
    if name in retired:
        result["lifecycle"] = {"state": "retired", "replacement": retired[name]}
    if release_receipt:
        receipt = config.json_object(Path(release_receipt).read_bytes())
        if (receipt.get("package"), receipt.get("version"), receipt.get("tag")) != (name, version, tag):
            raise registry_index.IndexFailure("E_RECEIPT", "Release receipt identity differs from request", 3)
        requested = receipt.get("indexState")
        if requested not in ("INDEX_NOT_REQUESTED", "INDEX_REQUESTED", "INDEX_REQUEST_FAILED"):
            raise registry_index.IndexFailure("E_RECEIPT", "Unknown Index request state", 3)
        result["indexRequest"] = requested
        receipt_sha = receipt.get("commit")
        if not isinstance(receipt_sha, str) or not re.fullmatch("[0-9a-f]{40}", receipt_sha):
            raise registry_index.IndexFailure("E_RECEIPT", "Release receipt must identify a commit SHA", 3)
        if expected_sha is not None and receipt_sha != expected_sha:
            raise registry_index.IndexFailure("E_RECEIPT", "Release receipt differs from expected commit", 3)
        expected_sha = receipt_sha
    if client_manifest:
        client_path = Path(client_manifest)
        client_document = config.json_object(client_path.read_bytes())
        installed = client_document.get("dependencies", {})
        if not isinstance(installed, dict):
            raise registry_index.IndexFailure("E_CLIENT", "Manifest dependencies must be an object", 3)
        installed = set(installed)
        lock_path = client_path.with_name("packages-lock.json")
        if lock_path.exists():
            locked = config.json_object(lock_path.read_bytes()).get("dependencies")
            if not isinstance(locked, dict):
                raise registry_index.IndexFailure("E_CLIENT", "Lock dependencies must be an object", 3)
            installed.update(locked)
        for legacy, replacement in retired.items():
            if legacy in installed and replacement in installed:
                raise registry_index.IndexFailure("E_RETIRED_CONFLICT",
                    f"{legacy} and {replacement} share assets; remove {legacy} and migrate to {replacement}", 3)
        result["client"] = client_scope(client_manifest, name, site)
        result["client"]["resolution"] = client_resolution(client_manifest, name, version, site)
    def pending(state):
        try:
            document = http.object(site.rstrip("/") + "/" + urllib.parse.quote(name, safe=""))
        except registry_index.IndexFailure as error:
            if error.code != "HTTP_404":
                raise
        else:
            if document.get("name") != name or not isinstance(document.get("versions"), dict):
                raise registry_index.IndexFailure("E_PACKUMENT", "Invalid served packument", 3)
            if version in document["versions"]:
                return dict(result, state="E_SERVED_SOURCE_MISSING", missingSource=state, exitCode=3)
        return dict(result, state=state)

    source = registry_index.resolve_source(source, http)
    repo = source["repository"]
    result["repository"] = repo
    commit = remote_tag(http, repo, tag)
    if commit is None:
        return pending("TAG_NOT_FOUND")
    result["commit"] = commit
    if expected_sha is not None and commit != expected_sha:
        raise registry_index.IndexFailure("E_TAG_CONFLICT", "Remote tag differs from expected commit", 3)
    result["run"] = matching_run(http, repo, "mirror.yml" if source["kind"] == "mirror" else "release.yml", commit, tag)
    release = api(http, repo, "releases/tags/" + urllib.parse.quote(tag, safe=""), absent=True)
    if release is None:
        return pending("TAG_PUSHED_RELEASE_PENDING")
    if not isinstance(release.get("draft"), bool):
        raise registry_index.IndexFailure("E_RESPONSE", "Invalid release draft flag")
    if release["draft"]:
        return pending("RELEASE_DRAFT")
    assets = release.get("assets")
    if not isinstance(assets, list) or any(not isinstance(a, dict) for a in assets):
        raise registry_index.IndexFailure("E_RESPONSE", "Invalid release assets")
    selected = [a for a in assets if a.get("name") == f"{name}-{version}.tgz"]
    if len(selected) > 1:
        raise registry_index.IndexFailure("E_COLLISION", "Multiple assets for package/version", 3)
    if not selected:
        return pending("ASSET_PENDING")
    asset = selected[0]
    if type(asset.get("id")) is not int:
        raise registry_index.IndexFailure("E_RESPONSE", "Invalid asset ID")
    try:
        manifest, digest = registry_index.inspect_asset(http, repo, asset, name, version)
    except registry_index.IndexFailure as error:
        if error.code == "ASSET_PENDING":
            return dict(result, state="ASSET_PENDING", reason=str(error))
        raise
    result.update(state="ASSET_PUBLISHED_INDEX_PENDING", asset=digest)
    try:
        doc = http.object(site.rstrip("/") + "/" + urllib.parse.quote(name, safe=""))
    except registry_index.IndexFailure as error:
        if error.code == "HTTP_404":
            return result
        raise
    if doc.get("name") != name or not isinstance(doc.get("versions"), dict):
        raise registry_index.IndexFailure("E_PACKUMENT", "Invalid served packument", 3)
    served = doc["versions"].get(version)
    if served is None:
        return result
    if not isinstance(served, dict) or {k:v for k,v in served.items() if k != "dist"} != manifest:
        raise registry_index.IndexFailure("E_SERVED_METADATA", "Packument differs from asset manifest", 3)
    dist = served.get("dist")
    if not isinstance(dist, dict):
        raise registry_index.IndexFailure("E_SERVED_URL", "Served distribution is missing", 3)
    if dist.get("tarball") != digest["url"]:
        # A renamed repo's API returns the current URL; the immutable packument
        # keeps its original URL. Accept that historical owner only after ID
        # verification, then independently verify the exact old public bytes.
        try:
            registry_index.asset_url(repo, {"browser_download_url": dist.get("tarball"),
                "name": asset["name"]}, repositories=registry_index.served_repositories(source))
        except registry_index.IndexFailure as error:
            raise registry_index.IndexFailure("E_SERVED_URL", "Served tarball URL differs from release owner", 3) from error
        if "_verifiedRepositories" not in source:
            raise registry_index.IndexFailure("E_SERVED_URL", "Served tarball URL differs from release asset", 3)
    # Fetch the exact public dist URL separately from API/release metadata.
    public = registry_index.hashes(http.get(dist["tarball"]))
    if any(dist.get(k) != public[k] for k in ("shasum", "integrity")) or public["sha256"] != digest["sha256"]:
        raise registry_index.IndexFailure("E_SERVED_DIGEST", "Distribution checksum differs from served metadata", 3)
    result.update(state="SERVED_VERIFIED", exitCode=0)
    try:
        served_revision = http.object(site.rstrip("/") + "/-/revision.json")
    except registry_index.IndexFailure as error:
        if error.code != "HTTP_404":
            raise
        served_revision = {}
    marker = served_revision.get("revision")
    if marker is not None and (not isinstance(marker, str) or not re.fullmatch("[0-9a-f]{64}", marker)):
        raise registry_index.IndexFailure("E_REVISION", "Invalid served revision marker", 3)
    result["servedRevision"] = marker
    if marker is None:
        result["deployment"] = "REVISION_NOT_AVAILABLE"
    if snapshot:
        files = registry_index.snapshot_files(Path(snapshot))
        local_revision = registry_index.revision(files)
        result["snapshotRevision"] = local_revision
        result["deployment"] = "DEPLOYED" if result["servedRevision"] == local_revision else "DEPLOY_PENDING"
        if result["deployment"] == "DEPLOY_PENDING":
            result["exitCode"] = 6
    if client_manifest:
        resolution = result["client"]["resolution"]["state"]
        if result["client"]["state"] != "CLIENT_SCOPE_OK" or resolution == "CLIENT_RESOLUTION_WRONG":
            result.update(state="CLIENT_CONFIGURATION_REQUIRED", exitCode=3)
        elif resolution == "CLIENT_RESOLUTION_UNVERIFIED" and result["exitCode"] == 0:
            result.update(state="CLIENT_RESOLUTION_UNVERIFIED", exitCode=6)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name")
    parser.add_argument("version")
    parser.add_argument("--sources", type=Path, default=registry_index.ROOT / "sources.json")
    parser.add_argument("--site", default=registry_index.SITE)
    parser.add_argument("--client-manifest", type=Path)
    parser.add_argument("--snapshot", type=Path)
    parser.add_argument("--expected-sha")
    parser.add_argument("--release-receipt", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.expected_sha and not re.fullmatch(r"[0-9a-f]{40}", args.expected_sha):
            raise registry_index.IndexFailure("E_TAG", "--expected-sha must be a full SHA", 3)
        result = diagnose(args.name, args.version, sources=args.sources, site=args.site, client_manifest=args.client_manifest,
                          snapshot=args.snapshot, expected_sha=args.expected_sha, release_receipt=args.release_receipt)
    except (registry_index.IndexFailure, OSError, ValueError, KeyError) as error:
        result = {"state":"FAILED", "readOnly":True, "exitCode":getattr(error, "exit_code", 3),
                  "error":str(error) if isinstance(error, registry_index.IndexFailure) else type(error).__name__}
    if args.output:
        registry_index.write_json(args.output, result)
    print(registry_index.encoded(result).decode(), end="")
    return result["exitCode"]


if __name__ == "__main__":
    raise SystemExit(main())
