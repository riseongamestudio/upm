"""Release preparation, immutable publisher and resumable local release operations."""
import base64
import datetime
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile
import urllib.error
import urllib.parse
import urllib.request

from .file_identity import file_identity
from .git_process import non_interactive_env, run_git
from . import config, semver
from .validate import Registry, read_archive, read_ref, validate_files

ATTESTATION = ".attestation.p7m"


class ReleaseError(ValueError):
    def __init__(self, code, message, exit_code=4):
        super().__init__(f"{code}: {message}")
        self.code, self.exit_code = code, exit_code


def redact(message):
    text = str(message)
    for key, value in os.environ.items():
        if re.search(r"TOKEN|PASSWORD|SECRET|AUTHORIZATION", key, re.I) and value:
            text = text.replace(value, "[REDACTED]")
    text = re.sub(r"(?i)(?:bearer|token|authorization)[ :=]+\S+", "credential [REDACTED]", text)
    text = re.sub(r"(?:github_pat_|gh[pousr]_)[A-Za-z0-9_]+", "[REDACTED]", text)
    return re.sub(r"(https?://)[^/\s@]+@", r"\1[REDACTED]@", text)


def run(command, *, root=None, check=True, env=None, input=None):
    try:
        environment = non_interactive_env(env)
        runner = (lambda command, **kwargs: run_git(*command[1:], **kwargs)) if command[0] == "git" else subprocess.run
        result = runner(command, cwd=root, env=environment, input=input, capture_output=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ReleaseError("E_COMMAND", f"{command[0]}: {type(error).__name__}", 5) from error
    if check and result.returncode:
        raise ReleaseError("E_COMMAND", redact(result.stderr.decode("utf-8", "replace")) or
                           f"{command[0]} exited {result.returncode}", 5)
    return result


def git(root, *args, check=True):
    return run(["git", "-C", str(root), *args], check=check)


def filter_bytes(root, files, *, to_worktree):
    """Use Git's path attributes without adding objects to the repository."""
    objects = git(root, "rev-parse", "--path-format=absolute", "--git-path", "objects").stdout.decode().strip()
    with tempfile.TemporaryDirectory(prefix="riseon-filters-") as temporary:
        alternates = objects
        if os.environ.get("GIT_ALTERNATE_OBJECT_DIRECTORIES"):
            alternates += os.pathsep + os.environ["GIT_ALTERNATE_OBJECT_DIRECTORIES"]
        env = dict(os.environ, GIT_OBJECT_DIRECTORY=temporary, GIT_ALTERNATE_OBJECT_DIRECTORIES=alternates)
        output = {}
        for path, data in files.items():
            args = ["--no-filters"] if to_worktree else ["--path=" + path]
            oid = run(["git", "-C", str(root), "hash-object", "-w", *args, "--stdin"],
                      env=env, input=data).stdout.decode().strip()
            args = ["--filters", "--path=" + path] if to_worktree else ["blob"]
            output[path] = run(["git", "-C", str(root), "cat-file", *args, oid], env=env).stdout
        return output


def prepare_metadata(root, files, repository, name, version, date):
    folder, candidates = prepare(files, repository, name, version, date)
    worktree = filter_bytes(root, candidates, to_worktree=True)
    committed = filter_bytes(root, worktree, to_worktree=False)
    committed = {p: data for p, data in committed.items() if data != files[p]}
    return folder, committed, {p: worktree[p] for p in committed}


def atomic(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp = tempfile.mkstemp(prefix=".riseon-", dir=path.parent)
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def dump(value):
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def api(repository, endpoint, *, absent=False, binary=False, env=None):
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository):
        raise ReleaseError("E_REPOSITORY", "Expected owner/repo", 2)
    command = ["gh", "api", "--method", "GET", f"repos/{repository}/{endpoint}"]
    if binary:
        command += ["-H", "Accept: application/octet-stream"]
    result = run(command, check=False, env=env)
    if result.returncode:
        error = redact(result.stderr.decode("utf-8", "replace"))
        if absent and re.search(r"\bHTTP 404\b", error):
            return None
        raise ReleaseError("E_GITHUB_API", error or f"gh exited {result.returncode}", 5)
    if binary:
        if len(result.stdout) > config.MAX_ARCHIVE_BYTES:
            raise ReleaseError("E_INTEGRITY", "Downloaded asset exceeds budget", 3)
        return result.stdout
    try:
        return config.json_object(result.stdout)
    except (ValueError, UnicodeError) as error:
        raise ReleaseError("E_GITHUB_API", "Invalid GitHub JSON response", 5) from error


def registry_version(name, version):
    try:
        return Registry().lookup(name, version)
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return None
        raise ReleaseError("E_REGISTRY", f"Registry HTTP {error.code}", 5) from error
    except (OSError, ValueError) as error:
        raise ReleaseError("E_REGISTRY", redact(error), 5) from error


def select(files, *, name=None, tag=None):
    matches = []
    for path, data in files.items():
        if path != "package.json" and not (path.count("/") == 1 and path.endswith("/package.json")):
            continue
        manifest = config.json_object(data)
        if not isinstance(manifest.get("name"), str) or not re.fullmatch(r"com\.riseon\.[a-z0-9._-]+", manifest["name"]):
            raise ReleaseError("E_PACKAGE", f"Invalid package identity: {path}", 3)
        semver.parse(manifest.get("version"))
        folder = path.removesuffix("/package.json") if "/" in path else "."
        expected = tag_for(manifest["name"], manifest["version"], folder)
        if (name is None or manifest.get("name") == name) and (tag is None or tag == expected):
            matches.append((folder, manifest))
    if len(matches) != 1:
        raise ReleaseError("E_PACKAGE", "Select exactly one matching package/tag", 2)
    return matches[0]


def tag_for(name, version, folder):
    semver.parse(version)
    return f"v{version}" if folder == "." else f"{name}/{version}"


def urls(repository, name, version, folder):
    base = f"https://github.com/{repository}"
    prefix = "" if folder == "." else urllib.parse.quote(folder) + "/"
    metadata = {"type": "git", "url": base + ".git"}
    if folder != ".":
        metadata["directory"] = folder
    return base + "/blob/" + tag_for(name, version, folder) + "/" + prefix + "README.md", metadata


def validate(files, repository, folder, name, version, tag, *, archive=False, registry=None):
    report = validate_files(files, source=tag, repository=repository, release=True, pack=name,
        expected_name=name, expected_version=version, package_folder=folder, tag=tag,
        source_kind="archive" if archive else "ref", registry=registry)
    if report.exit_code:
        errors = [f"{d.path}:{d.line} {d.code}: {d.message}" for d in report.diagnostics if d.severity == "error"]
        raise ReleaseError("E_VALIDATION", "\n".join(errors), report.exit_code)
    return report


def package_files(files, folder):
    from . import package_export
    prefix = "" if folder == "." else folder + "/"
    return {p[len(prefix):]: data for p, data in package_export.files(files, folder).items()}


def export_package(root, ref, files, folder):
    """Honor committed export-ignore selection, retaining the validated raw blob bytes."""
    prefix = "" if folder == "." else folder + "/"
    command = ["archive", "--format=tar", ref]
    if folder != ".":
        command += ["--", folder]
    raw = git(root, *command).stdout
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as archive:
        exported = {member.name for member in archive if member.isfile()}
    return {path: data for path, data in package_files(files, folder).items() if prefix + path in exported}


def archive_bytes(files):
    output = io.BytesIO()
    with gzip.GzipFile(fileobj=output, mode="wb", mtime=0, filename="") as compressed:
        with tarfile.open(fileobj=compressed, mode="w", format=tarfile.PAX_FORMAT) as archive:
            for name, data in sorted(files.items()):
                member = tarfile.TarInfo("package/" + name)
                member.size, member.mode, member.mtime = len(data), 0o644, 0
                archive.addfile(member, io.BytesIO(data))
    data = output.getvalue()
    if len(data) > config.MAX_ARCHIVE_BYTES:
        raise ReleaseError("E_ARCHIVE", "Compressed package exceeds budget", 3)
    return data


def create_release_plan(root, repository, tag, receipt, *, registry=None):
    """Create one immutable raw/archive validation receipt for a release.

    The archive is written beside the receipt and content-addressed.  Hosted
    publishing can consume this pair without running source/archive validation
    wrappers a second time.
    """
    if not (tag.startswith("v") or tag.count("/") == 1):
        raise ReleaseError("E_TAG", "Invalid release tag", 2)
    commit = git(root, "rev-parse", "--verify", "--end-of-options", "refs/tags/" + tag + "^{commit}").stdout.decode().strip()
    files = read_ref(root, commit)
    folder, manifest = select(files, tag=tag)
    identity = (repository, folder, manifest["name"], manifest["version"], tag)
    registry = dependency_registry(files, registry)
    validate(files, *identity, registry=registry)
    expected = export_package(root, commit, files, folder)
    data = archive_bytes(expected)
    receipt = Path(receipt)
    archive = receipt.with_suffix(receipt.suffix + ".tgz")
    atomic(archive, data)
    validate(read_archive(archive), *identity, archive=True, registry=registry)
    result = {"schemaVersion": 2, "state": "PLAN_VERIFIED", "repository": repository,
              "tag": tag, "commit": commit, "package": manifest["name"], "version": manifest["version"],
              "archive": str(archive), "archiveSha256": sha(data), "archiveBytes": len(data),
              "files": sorted(expected), "identity": {"folder": folder}}
    atomic(receipt, dump(result))
    return result


def sign_release_plan(plan, cli, organization):
    """Replace the planned archive with the one Unity signed for the organization.

    Unity adds one file, the attestation. Any other difference stops the release.
    """
    plan = Path(plan)
    value = json.loads(plan.read_text(encoding="utf-8"))
    archive = Path(value["archive"])
    if value.get("state") != "PLAN_VERIFIED" or sha(archive.read_bytes()) != value.get("archiveSha256"):
        raise ReleaseError("E_PLAN", "Release archive differs from immutable plan", 4)
    missing = [name for name in ("UPM_SERVICE_ACCOUNT_KEY_ID", "UPM_SERVICE_ACCOUNT_KEY_SECRET") if not os.environ.get(name)]
    if missing:
        raise ReleaseError("E_SIGN", "Missing " + ", ".join(missing), 6)
    expected = read_archive(archive)
    with tempfile.TemporaryDirectory(prefix="riseon-sign-") as temporary:
        source, output = Path(temporary) / "package", Path(temporary) / "signed"
        for name, data in expected.items():
            path = source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        run([str(cli), "pack", str(source), "--organization-id", organization, "--destination", str(output)])
        signed = output / f"{value['package']}-{value['version']}.tgz"
        if not signed.is_file():
            raise ReleaseError("E_SIGN", "Unity did not write the signed archive", 6)
        actual = read_archive(signed)
        if not actual.pop(ATTESTATION, None):
            raise ReleaseError("E_SIGN", "The archive has no Unity signature", 6)
        if actual != expected:
            changed = sorted(name for name in actual.keys() | expected.keys() if actual.get(name) != expected.get(name))
            raise ReleaseError("E_SIGN", "Signing changed " + ", ".join(changed[:20]), 3)
        data = signed.read_bytes()
    atomic(archive, data)
    value.update(archiveSha256=sha(data), archiveBytes=len(data), signed=True)
    atomic(plan, dump(value))
    return value


def inspect_asset(repository, asset, expected_files, identity, *, registry=None):
    if asset.get("state") != "uploaded" or not isinstance(asset.get("size"), int) or asset["size"] <= 0:
        raise ReleaseError("E_ASSET_PENDING", f"Asset ID {asset.get('id')} is pending; maintainer must inspect it. No replacement is automatic.", 6)
    if not isinstance(asset.get("id"), int) or asset["id"] <= 0:
        raise ReleaseError("E_INTEGRITY", "Invalid asset ID", 3)
    if asset["size"] > config.MAX_ARCHIVE_BYTES:
        raise ReleaseError("E_INTEGRITY", "Asset exceeds archive budget", 3)
    data = api(repository, f"releases/assets/{asset['id']}", binary=True)
    if len(data) != asset["size"]:
        raise ReleaseError("E_INTEGRITY", "Asset size differs from GitHub metadata", 3)
    digest = sha(data)
    if asset.get("digest") and asset["digest"] != "sha256:" + digest:
        raise ReleaseError("E_INTEGRITY", "Asset digest differs from GitHub metadata", 3)
    with tempfile.TemporaryDirectory(prefix="riseon-asset-") as temporary:
        path = Path(temporary) / "asset.tgz"
        path.write_bytes(data)
        try:
            actual = read_archive(path)
        except (ValueError, OSError, EOFError, tarfile.TarError) as error:
            raise ReleaseError("E_INTEGRITY", "Existing asset is not a valid bounded package archive", 3) from error
    # Every signature is different, so a retry compares the package without it.
    signed = actual.pop(ATTESTATION, None) is not None
    validate(actual, *identity, archive=True, registry=registry)
    if actual != expected_files:
        raise ReleaseError("E_INTEGRITY", "Existing asset contents differ from validated tagged tree; asset is immutable", 3)
    return {"assetId": asset["id"], "sha256": digest, "url": asset.get("browser_download_url"), "size": len(data), "signed": signed}


def asset_from(release, asset_name):
    assets = release.get("assets")
    if not isinstance(assets, list):
        raise ReleaseError("E_GITHUB_API", "Release assets must be an array", 5)
    matches = [a for a in assets if isinstance(a, dict) and a.get("name") == asset_name]
    if len(matches) > 1:
        raise ReleaseError("E_INTEGRITY", "Duplicate release asset names", 3)
    if release.get("draft") or release.get("prerelease"):
        raise ReleaseError("E_RELEASE_VISIBILITY", "Release must be public and not marked prerelease for the index", 4)
    return matches[0] if matches else None


def dependency_registry(files, registry=None):
    if registry is not None:
        return registry
    settings = config.load(files["riseon-pack.json"]) if "riseon-pack.json" in files else {}
    return Registry(settings.get("registries"))


def remote_commit(repository, tag):
    remote = api(repository, "git/ref/tags/" + urllib.parse.quote(tag, safe=""))
    obj = remote.get("object", {})
    for _ in range(5):
        if obj.get("type") != "tag":
            break
        obj = api(repository, "git/tags/" + obj["sha"]).get("object", {})
    if obj.get("type") != "commit" or not re.fullmatch(r"[0-9a-f]{40}", str(obj.get("sha", ""))):
        raise ReleaseError("E_REMOTE_CONFLICT", "Remote tag does not resolve to a commit", 4)
    return obj["sha"]


def publish(root, repository, tag, *, dry_run=False, receipt=None, request_index=False,
            registry=None, plan=None):
    # Reject shell-like input before Git, gh or writes, including direct entry point use.
    if tag.startswith("v"):
        semver.parse(tag[1:])
    elif tag.count("/") == 1 and re.fullmatch(r"com\.riseon\.[a-z0-9._-]+", tag.split("/")[0]):
        semver.parse(tag.split("/")[1])
    else:
        raise ReleaseError("E_TAG", "Invalid release tag", 2)
    if plan:
        plan_path = Path(plan)
        try:
            plan_value = json.loads(plan_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeError) as error:
            raise ReleaseError("E_PLAN", "Release plan could not be read", 3) from error
        if plan_value.get("tag") != tag or plan_value.get("repository") != repository or plan_value.get("state") != "PLAN_VERIFIED":
            raise ReleaseError("E_PLAN", "Release plan identity/state differs from publish request", 4)
        commit, name, version = plan_value["commit"], plan_value["package"], plan_value["version"]
        current_tag_commit = git(root, "rev-parse", "--verify", "--end-of-options", "refs/tags/" + tag + "^{commit}").stdout.decode().strip()
        if current_tag_commit != commit:
            raise ReleaseError("E_PLAN", "Tag no longer resolves to the planned commit", 4)
        archive_path = Path(plan_value["archive"])
        data = archive_path.read_bytes()
        if sha(data) != plan_value.get("archiveSha256"):
            raise ReleaseError("E_PLAN", "Release archive differs from immutable plan", 4)
        files = read_ref(root, commit)
        folder = plan_value.get("identity", {}).get("folder", ".")
        identity = (repository, folder, name, version, tag)
        registry = dependency_registry(files, registry)
        expected = export_package(root, commit, files, folder)
    else:
        commit = git(root, "rev-parse", "--verify", "--end-of-options", "refs/tags/" + tag + "^{commit}").stdout.decode().strip()
        files = read_ref(root, commit)
        registry = dependency_registry(files, registry)
        folder, manifest = select(files, tag=tag)
        name, version = manifest["name"], manifest["version"]
        identity = (repository, folder, name, version, tag)
        validate(files, *identity, registry=registry)
        expected = export_package(root, commit, files, folder)
        data = archive_bytes(expected)
    with tempfile.TemporaryDirectory(prefix="riseon-publish-") as temporary:
        path = Path(temporary) / f"{name}-{version}.tgz"
        path.write_bytes(data)
        if not plan:
            validate(read_archive(path), *identity, archive=True, registry=registry)
        result = {"schemaVersion": 1, "tag": tag, "commit": commit, "package": name, "version": version,
                  "state": "VALIDATED", "indexState": "INDEX_NOT_REQUESTED", "servedState": "NOT_CHECKED",
                  "sha256": sha(data), "dryRun": dry_run}
        if dry_run:
            result["effects"] = ["create release if HTTP 404", "upload absent asset", "verify downloaded asset"] + (["request Index workflow"] if request_index else [])
            return result
        if receipt:
            atomic(receipt, dump(result))
        if remote_commit(repository, tag) != commit:
            raise ReleaseError("E_REMOTE_CONFLICT", "Remote tag does not resolve to the validated commit", 4)
        endpoint = "releases/tags/" + urllib.parse.quote(tag, safe="")
        remote_release = api(repository, endpoint, absent=True)
        asset = asset_from(remote_release, path.name) if remote_release else None
        if asset is None:
            if remote_release is None:
                command = ["gh", "release", "create", tag, str(path), "--verify-tag", "--title", f"{name} {version}",
                           "--notes", "Validated RiseOn UPM package.", "-R", repository]
            else:
                command = ["gh", "release", "upload", tag, str(path), "-R", repository]
            try:
                run(command)
            except ReleaseError as error:
                result.update(state="ASSET_UPLOAD_UNVERIFIED", error=redact(error))
                if receipt:
                    atomic(receipt, dump(result))
                raise ReleaseError("E_UPLOAD_PENDING", f"{error}; inspect asset and rerun the same tag", 6) from error
            remote_release = api(repository, endpoint)
            asset = asset_from(remote_release, path.name)
            if asset is None:
                raise ReleaseError("E_ASSET_PENDING", "Upload is not visible; rerun same tag after inspecting release", 6)
        result.update(inspect_asset(repository, asset, expected, identity, registry=registry))
        result["state"] = "ASSET_PUBLISHED"
        if receipt:
            atomic(receipt, dump(result))
        if request_index:
            token = os.environ.get("UPM_INDEX_TOKEN")
            if token:
                env = dict(os.environ, GH_TOKEN=token)
                try:
                    dispatch = run(["gh", "workflow", "run", "index.yml", "-R", "riseongamestudio/upm"], check=False, env=env)
                except ReleaseError as error:
                    dispatch = subprocess.CompletedProcess([], 1, b"", redact(error).encode())
                result["indexState"] = "INDEX_REQUESTED" if dispatch.returncode == 0 else "INDEX_REQUEST_FAILED"
                if dispatch.returncode:
                    result["indexError"] = redact(dispatch.stderr.decode("utf-8", "replace"))
            if receipt:
                atomic(receipt, dump(result))
            if result["indexState"] != "INDEX_REQUESTED":
                raise ReleaseError("E_INDEX_DISPATCH", f"Asset published; {result['indexState']}. {result.get('indexError', 'UPM_INDEX_TOKEN is missing.')}", 6)
        return result


def replace_text(data, text):
    """Keep the original BOM, line endings and final newline policy."""
    old = data.decode("utf-8-sig")
    eol = "\r\n" if "\r\n" in old else "\n"
    text = text.replace("\r\n", "\n").replace("\n", eol)
    text = text.rstrip("\r\n") + (eol if old.endswith(("\n", "\r")) else "")
    return (b"\xef\xbb\xbf" if data.startswith(b"\xef\xbb\xbf") else b"") + text.encode()


def prepare(files, repository, name, version, date):
    semver.parse(version)
    datetime.date.fromisoformat(date)
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
        raise ReleaseError("E_DATE", "Expected YYYY-MM-DD", 2)
    folder, manifest = select(files, name=name)
    if semver.parse(version) < semver.parse(manifest["version"]):
        raise ReleaseError("E_VERSION_EXISTS", "Target cannot downgrade the current package version", 4)
    prefix = "" if folder == "." else folder + "/"
    changed = {}
    old = files[prefix + "package.json"]
    manifest["version"] = version
    manifest["documentationUrl"], manifest["repository"] = urls(repository, name, version, folder)
    changed[prefix + "package.json"] = replace_text(old, json.dumps(manifest, ensure_ascii=False, indent=2))
    path = prefix + "CHANGELOG.md"
    old = files[path]
    text = old.decode("utf-8-sig").replace("\r\n", "\n")
    headings = list(re.finditer(r"(?m)^## \[([^\]]+)\](?: - ([^\n]+))?[ \t]*$", text))
    pending = [h for h in headings if h[1] == "Unreleased" or h[2] in ("Chưa phát hành", "YYYY-MM-DD")]
    if any(h[1] == version and h not in pending for h in headings):
        raise ReleaseError("E_VERSION_EXISTS", "Target already has released CHANGELOG notes", 4)
    if len(pending) != 1 or not headings or pending[0] != headings[0]:
        raise ReleaseError("E_CHANGELOG_PENDING", "Write one leading pending CHANGELOG section", 3)
    h = pending[0]
    end = headings[1].start() if len(headings) > 1 else len(text)
    body = text[h.end():end]
    content = re.sub(r"<!--.*?-->|(?m:^#{1,6}[^\n]*$)", "", body, flags=re.S).strip()
    if not content:
        raise ReleaseError("E_CHANGELOG_PENDING", "Pending CHANGELOG section needs release notes", 3)
    text = text[:h.start()] + f"## [Unreleased]\n\n## [{version}] - {date}" + text[h.end():]
    changed[path] = replace_text(old, text)
    path = prefix + "README.md"
    old = files[path]
    text = old.decode("utf-8-sig")
    start, end_marker = "<!-- riseon:self-install -->", "<!-- /riseon:self-install -->"
    if text.count(start) != 1 or text.count(end_marker) != 1 or text.index(start) >= text.index(end_marker):
        raise ReleaseError("E_SELF_INSTALL", "README needs one paired self-install marker", 3)
    before, rest = text.split(start)
    block, after = rest.split(end_marker)
    pattern = r'("' + re.escape(name) + r'"\s*:\s*")[^"\r\n]+(")'
    block, count = re.subn(pattern, lambda m: m[1] + version + m[2], block)
    if count != 1:
        raise ReleaseError("E_SELF_INSTALL", "Marker must contain exactly one package entry", 3)
    changed[path] = replace_text(old, before + start + block + end_marker + after)
    return folder, {path: data for path, data in changed.items() if data != files[path]}


def remote_ref(root, ref):
    result = git(root, "ls-remote", "--refs", "origin", ref).stdout.decode().splitlines()
    if len(result) > 1:
        raise ReleaseError("E_REMOTE_CONFLICT", "Ambiguous remote ref")
    return result[0].split()[0] if result else None


def clean(root, allowed=()):
    paths = git(root, "status", "--porcelain=v1", "-z", "--untracked-files=all").stdout.split(b"\0")
    allowed = set(allowed)
    for entry in paths:
        if not entry:
            continue
        path = entry[3:].decode("utf-8")
        if path not in allowed or entry[:2] not in (b" M", b"M ", b"MM"):
            raise ReleaseError("E_DIRTY_TREE", f"Commit or remove unrelated changes before release: {path}")


def mutate_git(root, code, *args):
    try:
        return git(root, *args)
    except ReleaseError as error:
        raise ReleaseError(code, f"{error}; inspect journal and use --resume", 6) from error


def current(root):
    return git(root, "rev-parse", "HEAD").stdout.decode().strip()


def journal_path(root, name, version):
    directory = git(root, "rev-parse", "--absolute-git-dir").stdout.decode().strip()
    return Path(directory) / "riseon" / "releases" / f"{name}-{version}.json"


def verify_origin(root, repository):
    """Check effective GitHub identities without changing Git's account selection."""
    resolved = {}

    def identity(url):
        if not url or re.search(r"\s|[\x00-\x1f\x7f]", url):
            raise ValueError("invalid URL characters")
        if "://" in url:
            try:
                parsed = urllib.parse.urlsplit(url)
                host, user, port = parsed.hostname, parsed.username, parsed.port
            except ValueError:
                raise ValueError("invalid URL authority or port") from None
            if "?" in url or "#" in url or parsed.password is not None:
                raise ValueError("URL credentials, query and fragment are not supported")
            path = parsed.path.removeprefix("/")
            if parsed.scheme == "https":
                if host != "github.com" or user is not None or port not in (None, 443):
                    raise ValueError("HTTPS endpoint must be github.com:443 without credentials")
                transport = "https"
            elif parsed.scheme == "ssh":
                transport = "ssh"
            else:
                raise ValueError("expected HTTPS, SSH or SCP-style SSH")
        else:
            match = re.fullmatch(r"(?:(?P<user>[A-Za-z0-9_.-]+)@)?(?P<host>[A-Za-z0-9][A-Za-z0-9.-]*):(?P<path>.+)", url)
            if not match:
                raise ValueError("expected HTTPS, SSH or SCP-style SSH")
            host, user, port = match["host"], match["user"], None
            path, transport = match["path"].removeprefix("/"), "ssh"
        path = path.removesuffix(".git")
        if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", path) or any(p in (".", "..") for p in path.split("/")):
            raise ValueError("expected an exact owner/repo path")
        if path.casefold() != repository.casefold():
            raise ValueError("owner/repo differs from configured GitHub repository")
        if transport == "https":
            return
        if (not host or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]*", host)
                or (user is not None and not re.fullmatch(r"[A-Za-z0-9_.-]+", user))
                or (port is not None and not 1 <= port <= 65535)):
            raise ValueError("invalid SSH host, user or port")
        key = (host, user, port)
        if key not in resolved:
            if os.environ.get("GIT_SSH_COMMAND") or os.environ.get("GIT_SSH"):
                raise ValueError("custom Git SSH command cannot be verified by ssh -G")
            override = git(root, "config", "--get", "core.sshCommand", check=False)
            if override.returncode != 1:
                raise ValueError("custom or unreadable Git SSH command cannot be verified by ssh -G")
            command = ["ssh", "-G"]
            if user is not None:
                command += ["-l", user]
            if port is not None:
                command += ["-p", str(port)]
            command += ["--", host]
            try:
                result = subprocess.run(command, cwd=root, env=non_interactive_env(), capture_output=True, timeout=10)
            except (OSError, subprocess.TimeoutExpired) as error:
                raise ValueError(f"SSH configuration resolution failed ({type(error).__name__})") from error
            if result.returncode:
                raise ValueError(f"SSH configuration resolution failed (exit {result.returncode})")
            # Never include the SSH configuration or its stderr in diagnostics.
            fields = {}
            for line in result.stdout.decode("utf-8", "replace").splitlines():
                parts = line.split(None, 1)
                if parts and parts[0] in ("hostname", "user", "port"):
                    if len(parts) != 2 or parts[0] in fields:
                        raise ValueError("ambiguous SSH endpoint configuration")
                    fields[parts[0]] = parts[1]
            resolved[key] = fields
        fields = resolved[key]
        if (fields.get("user") != "git" or
                (fields.get("hostname", "").lower(), fields.get("port")) not in
                (("github.com", "22"), ("ssh.github.com", "443"))):
            raise ValueError("resolved SSH endpoint must be git@github.com:22 or git@ssh.github.com:443")

    for direction, options in (("fetch", ()), ("push", ("--push",))):
        result = git(root, "remote", "get-url", *options, "--all", "origin", check=False)
        if result.returncode:
            raise ReleaseError("E_REPOSITORY", f"Cannot read effective origin {direction} URLs (Git exit {result.returncode})")
        try:
            urls = result.stdout.decode("utf-8").splitlines()
        except UnicodeError as error:
            raise ReleaseError("E_REPOSITORY", f"Invalid effective origin {direction} URL encoding") from error
        if not urls:
            raise ReleaseError("E_REPOSITORY", f"No effective origin {direction} URL")
        for index, url in enumerate(urls, 1):
            try:
                identity(url)
            except ValueError as error:
                raise ReleaseError("E_REPOSITORY", f"origin {direction} URL {index}: {error}") from error


def release_status(root, repository, name, version, *, registry=None, branch=None):
    files = read_ref(root, "HEAD")
    folder, _ = select(files, name=name)
    tag = tag_for(name, version, folder)
    state = {"tag": tag, "state": "TAG_NOT_FOUND", "indexState": "NOT_CHECKED", "servedState": "NOT_CHECKED"}
    local = git(root, "rev-parse", "--verify", "--end-of-options", "refs/tags/" + tag + "^{commit}", check=False)
    if local.returncode:
        return state
    commit = local.stdout.decode().strip()
    files = read_ref(root, commit)
    registry = dependency_registry(files, registry)
    if remote_commit(repository, tag) != commit:
        raise ReleaseError("E_REMOTE_CONFLICT", "Remote tag differs from local tag", 4)
    if branch is None:
        branch = git(root, "symbolic-ref", "--quiet", "--short", "HEAD", check=False).stdout.decode().strip()
    if not branch:
        raise ReleaseError("E_CI_BRANCH", "Detached release status requires --branch <release-branch>", 4)
    from . import ci
    state.update(ci.verify(repository, commit, tag, files, branch=branch))
    validate(files, repository, folder, name, version, tag, registry=registry)
    remote_release = api(repository, "releases/tags/" + urllib.parse.quote(tag, safe=""), absent=True)
    if not remote_release:
        runs = api(repository, "actions/workflows/release.yml/runs?" + urllib.parse.urlencode({"event": "push", "head_sha": commit, "per_page": 100}), absent=True)
        candidates = runs.get("workflow_runs", []) if runs else []
        if not isinstance(candidates, list):
            raise ReleaseError("E_GITHUB_API", "Workflow runs must be an array", 5)
        matching = [r for r in candidates if isinstance(r, dict) and r.get("head_sha") == commit and r.get("head_branch") == tag]
        if matching:
            latest = max(matching, key=lambda r: (r.get("run_number", 0), r.get("run_attempt", 0)))
            state.update(runId=latest.get("id"), runUrl=latest.get("html_url"),
                         runStatus=latest.get("status"), runConclusion=latest.get("conclusion"))
            if latest.get("status") == "completed" and latest.get("conclusion") != "success":
                raise ReleaseError("E_RELEASE_RUN", f"Release run {latest.get('html_url')} concluded {latest.get('conclusion')}; inspect before retry", 6)
        return dict(state, state="TAG_PUSHED_RELEASE_PENDING", commit=commit)
    asset = asset_from(remote_release, f"{name}-{version}.tgz")
    if not asset:
        return dict(state, state="ASSET_PENDING", commit=commit)
    integrity = inspect_asset(repository, asset, export_package(root, commit, files, folder),
                              (repository, folder, name, version, tag), registry=registry)
    state.update(integrity, state="ASSET_PUBLISHED", commit=commit)
    served = registry_version(name, version)
    if served is None:
        return dict(state, indexState="NOT_INDEXED", servedState="NOT_SERVED")
    manifest = config.json_object(files[("" if folder == "." else folder + "/") + "package.json"])
    if any(served.get(key) != value for key, value in manifest.items()):
        raise ReleaseError("E_INTEGRITY", "Packument metadata differs from tagged manifest", 3)
    dist = served.get("dist", {})
    if not isinstance(dist, dict):
        raise ReleaseError("E_INTEGRITY", "Packument dist must be an object", 3)
    if dist.get("tarball") != integrity["url"]:
        raise ReleaseError("E_INTEGRITY", "Packument points to a different asset", 3)
    parsed = urllib.parse.urlsplit(dist["tarball"])
    if parsed.scheme != "https" or parsed.hostname != "github.com":
        raise ReleaseError("E_INTEGRITY", "Unexpected distribution URL", 3)
    try:
        with urllib.request.urlopen(dist["tarball"], timeout=30) as response:
            downloaded = response.read(config.MAX_ARCHIVE_BYTES + 1)
    except OSError as error:
        raise ReleaseError("E_REGISTRY", redact(error), 5) from error
    expected_integrity = "sha512-" + base64.b64encode(hashlib.sha512(downloaded).digest()).decode()
    if (sha(downloaded) != integrity["sha256"] or hashlib.sha1(downloaded).hexdigest() != dist.get("shasum")
            or expected_integrity != dist.get("integrity")):
        raise ReleaseError("E_INTEGRITY", "Served distribution digest mismatch", 3)
    return dict(state, indexState="INDEXED", servedState="SERVED_VERIFIED")


def release_command(args):
    try:
        return _release_command(args)
    except OSError as error:
        raise ReleaseError("E_RELEASE_INTERRUPTED", f"{type(error).__name__}: inspect the release journal in the Git directory, then use --resume; no history was rewritten", 6) from error


def _release_command(args):
    root = args.root.resolve()
    semver.parse(args.version)
    files = read_ref(root, "HEAD")
    if "riseon-pack.json" not in files:
        raise ReleaseError("E_CONFIG", "Commit riseon-pack.json before release", 2)
    settings = config.load(files["riseon-pack.json"])
    repository = settings["repository"]
    registry = dependency_registry(files)
    verify_origin(root, repository)
    branch = git(root, "symbolic-ref", "--quiet", "--short", "HEAD").stdout.decode().strip()
    head = current(root)
    journal = journal_path(root, args.name, args.version)
    folder, manifest = select(files, name=args.name)
    tag = tag_for(args.name, args.version, folder)
    if args.resume:
        if not journal.is_file():
            raise ReleaseError("E_RESUME", "No release journal exists")
        state = config.json_object(journal.read_bytes())
        if state.get("schemaVersion") != 2:
            raise ReleaseError("E_RESUME", "Journal predates Git/worktree byte separation; inspect it before starting a new release")
        if (state["repository"], state["branch"], state["tag"]) != (repository, branch, tag):
            raise ReleaseError("E_RESUME", "Journal identity differs from current repository/branch/tag")
    else:
        clean(root)
        if journal.exists():
            previous_journal = config.json_object(journal.read_bytes())
            if not args.merge_sha or previous_journal.get("state") != "PREPARED_PR":
                raise ReleaseError("E_RESUME", "Journal already exists; inspect release-status then use --resume")
        remote = remote_ref(root, "refs/heads/" + branch)
        if not remote or git(root, "merge-base", "--is-ancestor", remote, head, check=False).returncode:
            raise ReleaseError("E_REMOTE_CONFLICT", "Remote branch is missing or is not an ancestor of HEAD")
        if remote_ref(root, "refs/tags/" + tag) or git(root, "show-ref", "--verify", "refs/tags/" + tag, check=False).returncode == 0:
            raise ReleaseError("E_VERSION_EXISTS", "Target tag already exists")
        if api(repository, "releases/tags/" + urllib.parse.quote(tag, safe=""), absent=True) or registry_version(args.name, args.version):
            raise ReleaseError("E_VERSION_EXISTS", "Target release or registry version already exists")
        policy = api(repository, "branches/" + urllib.parse.quote(branch, safe=""))
        if policy.get("protected") is not False and not args.prepare_pr and not args.merge_sha:
            raise ReleaseError("E_BRANCH_POLICY", "Protected/unknown branch policy: use --prepare-pr, review/merge, then --merge-sha")
        if args.merge_sha:
            if not re.fullmatch(r"[0-9a-f]{40}", args.merge_sha) or args.merge_sha != head or remote != head:
                raise ReleaseError("E_REMOTE_CONFLICT", "--merge-sha must equal clean HEAD and remote branch tip")
            if manifest["version"] != args.version:
                raise ReleaseError("E_VERSION", "Merged metadata version must match target")
            changed, worktree_changes = {}, {}
        else:
            folder, changed, worktree_changes = prepare_metadata(root, files, repository, args.name, args.version, args.date)
        projected = dict(files, **changed)
        validate(projected, repository, folder, args.name, args.version, tag, registry=registry)
        with tempfile.TemporaryDirectory(prefix="riseon-plan-") as temporary:
            path = Path(temporary) / "package.tgz"
            path.write_bytes(archive_bytes(export_package(root, head, projected, folder)))
            validate(read_archive(path), repository, folder, args.name, args.version, tag, archive=True, registry=registry)
        state = {"schemaVersion": 2, "repository": repository, "name": args.name, "version": args.version,
                 "branch": branch, "base": head, "remoteBase": remote, "tag": tag, "folder": folder,
                 "state": "PLANNED", "preparePr": args.prepare_pr, "mergeSha": args.merge_sha,
                 "date": args.date, "changes": {p: sha(data) for p, data in changed.items()},
                 "worktreeChanges": {p: sha(data) for p, data in worktree_changes.items()},
                 "before": {p: sha((root / p).read_bytes()) for p in changed}, "effects":
                 ["write listed metadata", "validate", "commit allowlist"] + ([] if args.prepare_pr else ["tag checked commit", "push branch", "push one tag", "verify asset/index/served"])}
        if args.dry_run:
            return state
        atomic(journal, dump(state))

    if state["mergeSha"]:
        changes, worktree_changes = {}, {}
    else:
        _, changes, worktree_changes = prepare_metadata(root, read_ref(root, state["base"]), repository, args.name, args.version, state["date"])
    if ({p: sha(data) for p, data in changes.items()} != state["changes"] or
            {p: sha(data) for p, data in worktree_changes.items()} != state["worktreeChanges"]):
        raise ReleaseError("E_RESUME", "Rebuilt metadata differs from journal hashes")
    expected_head = state.get("commit", state["base"])
    if current(root) != expected_head:
        parent = git(root, "rev-parse", "HEAD^", check=False).stdout.decode().strip()
        committed, previous = read_ref(root, "HEAD"), read_ref(root, state["base"])
        actual_diff = {p for p in set(committed) | set(previous) if committed.get(p) != previous.get(p)}
        if state.get("commit") or parent != state["base"] or actual_diff != set(changes) or any(committed.get(p) != v for p, v in changes.items()):
            raise ReleaseError("E_RESUME", "HEAD differs from journal; inspect without rewriting history")
        state["commit"], state["state"] = current(root), "COMMITTED"
        atomic(journal, dump(state))
    clean(root, changes if "commit" not in state else ())
    if "commit" not in state:
        for path, data in worktree_changes.items():
            if (root / path).is_symlink():
                raise ReleaseError("E_METADATA_DIFF", f"Symlink metadata is not allowed: {path}")
            if not file_identity(path, root).is_relative_to(file_identity(root, root)):
                raise ReleaseError("E_METADATA_DIFF", f"Metadata escapes repository: {path}")
            existing = (root / path).read_bytes()
            if existing != data and sha(existing) != state["before"][path]:
                raise ReleaseError("E_METADATA_DIFF", f"Metadata differs from journal: {path}")
        for path, data in worktree_changes.items():
            if (root / path).is_symlink():
                raise ReleaseError("E_METADATA_DIFF", f"Symlink metadata is not allowed: {path}")
            atomic(root / path, data)
        state["state"] = "METADATA_WRITTEN"
        atomic(journal, dump(state))
        projected = dict(read_ref(root, state["base"]), **changes)
        validate(projected, repository, folder, args.name, args.version, tag, registry=registry)
        if changes:
            mutate_git(root, "E_STAGE", "add", "--", *changes)
            staged = git(root, "diff", "--cached", "--name-only", "-z").stdout.split(b"\0")
            if {x.decode() for x in staged if x} != set(changes):
                raise ReleaseError("E_METADATA_DIFF", "Index differs from release allowlist")
            if any(git(root, "show", ":" + p).stdout != data for p, data in changes.items()):
                raise ReleaseError("E_METADATA_DIFF", "Staged bytes differ from the release plan")
            mutate_git(root, "E_COMMIT", "commit", "-m", f"~Release {args.name} {args.version}")
        state["commit"], state["state"] = current(root), "COMMITTED"
        atomic(journal, dump(state))
    clean(root)
    committed = read_ref(root, state["commit"])
    if changes:
        previous = read_ref(root, state["base"])
        actual_diff = {p for p in set(committed) | set(previous) if committed.get(p) != previous.get(p)}
        if actual_diff != set(changes) or any(committed.get(p) != v for p, v in changes.items()):
            raise ReleaseError("E_METADATA_DIFF", "Committed bytes differ from the release plan")
    validate(committed, repository, folder, args.name, args.version, tag, registry=registry)
    with tempfile.TemporaryDirectory(prefix="riseon-committed-") as temporary:
        path = Path(temporary) / "package.tgz"
        path.write_bytes(archive_bytes(export_package(root, state["commit"], committed, folder)))
        validate(read_archive(path), repository, folder, args.name, args.version, tag, archive=True, registry=registry)
    if state["preparePr"]:
        state["state"] = "PREPARED_PR"
        atomic(journal, dump(state))
        return dict(state, next="Review this commit in a PR; after merge run release --merge-sha <full-SHA> from the merged branch")
    if not state["mergeSha"]:
        policy = api(repository, "branches/" + urllib.parse.quote(branch, safe=""))
        if policy.get("protected") is not False:
            raise ReleaseError("E_BRANCH_POLICY", "Branch policy changed; prepare/review a PR before tagging")
    from . import prepush
    # Rebuild evidence on every resume; a journal flag is not proof of a green SHA.
    state["prepush"] = prepush.verify(root, tag=tag, expected_sha=state["commit"], hosted=True)
    if (state["prepush"].get("ok") is not True or state["prepush"].get("sha") != state["commit"]
            or state["prepush"].get("state") != "PREPUSH_VERIFIED"):
        raise ReleaseError("E_PREPUSH_SHA", "Missing green prepush evidence for the commit to push", 4)
    atomic(journal, dump(state))
    local_tag = git(root, "rev-parse", "--verify", "--end-of-options", "refs/tags/" + tag + "^{commit}", check=False)
    if local_tag.returncode == 0 and local_tag.stdout.decode().strip() != state["commit"]:
        raise ReleaseError("E_REMOTE_CONFLICT", "Local tag points to another commit")
    if local_tag.returncode:
        mutate_git(root, "E_TAG_CREATE", "tag", tag, state["commit"])
    state["state"] = "TAGGED"
    atomic(journal, dump(state))
    remote = remote_ref(root, "refs/heads/" + branch)
    if remote != state["commit"]:
        if remote != state["remoteBase"]:
            raise ReleaseError("E_REMOTE_CONFLICT", "Remote branch moved; inspect before resume")
        mutate_git(root, "E_PUSH_BRANCH", "push", "origin", f"{state['commit']}:refs/heads/{branch}")
    state["state"] = "BRANCH_PUSHED"
    atomic(journal, dump(state))
    remote = remote_ref(root, "refs/tags/" + tag)
    if remote and remote != state["commit"]:
        raise ReleaseError("E_REMOTE_CONFLICT", "Remote tag points to another object")
    if not remote:
        mutate_git(root, "E_PUSH_TAG", "push", "origin", f"refs/tags/{tag}:refs/tags/{tag}")
    state["state"] = "TAG_PUSHED"
    atomic(journal, dump(state))
    status = release_status(root, repository, args.name, args.version)
    state.update(status)
    atomic(journal, dump(state))
    if status["servedState"] != "SERVED_VERIFIED":
        raise ReleaseError("E_RELEASE_PENDING", f"{status['state']}; inspect release-status then --resume. Journal: {journal}", 6)
    return status


def status_command(args):
    files = read_ref(args.root, "HEAD")
    repository = config.load(files["riseon-pack.json"])["repository"]
    return release_status(args.root, repository, args.name, args.version, branch=args.branch)


def output_command(function):
    def wrapped(args):
        print(json.dumps(function(args), ensure_ascii=True, indent=2))
        return 0
    return wrapped


def add_commands(commands):
    parser = commands.add_parser("release", help="Write metadata, commit, tag, push ONE tag, then verify; --dry-run writes nothing")
    parser.add_argument("name")
    parser.add_argument("version")
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--date", default=datetime.date.today().isoformat())
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--resume", action="store_true")
    policy = parser.add_mutually_exclusive_group()
    policy.add_argument("--prepare-pr", action="store_true", help="Prepare and commit locally; no tag or push")
    policy.add_argument("--merge-sha", help="Checked, merged remote branch tip; metadata must already be ready")
    parser.set_defaults(func=output_command(release_command))
    parser = commands.add_parser("release-status", help="Read-only asset, registry metadata and served checksum verification")
    parser.add_argument("name")
    parser.add_argument("version")
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--branch", help="Release branch whose SHA-bound CI must pass; defaults to the current branch")
    parser.set_defaults(func=output_command(status_command))
