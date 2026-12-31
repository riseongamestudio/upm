"""G02 fixtures: no remote writes; tag/push/gh operations are in-memory fakes."""
import argparse
import base64
import contextlib
import importlib.util
import urllib.error
import copy
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from test_tooling import good, write
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from riseon.git_process import run_git
from riseon import bytes_format, init_pack, release, prepush
from riseon.validate import read_ref
from tooling_test_support import checkout_snapshot

REPO = "riseongamestudio/Fixture"
NAME = "com.riseon.fixture"


def completed(stdout=b"", code=0, stderr=b""):
    return subprocess.CompletedProcess([], code, stdout, stderr)


def fixture(root, folder="."):
    files = good(folder)
    prefix = "" if folder == "." else folder + "/"
    files[prefix + "CHANGELOG.md"] = b"# Changes\n\n## [Unreleased]\n\n### Sua\n\n- Fix for developers.\n\n## [1.0.0] - 2026-12-02\n\n- Initial.\n"
    files["riseon-pack.json"] = release.dump({"schemaVersion": 1, "repository": REPO,
        "packages": [{"name": NAME, "path": folder, "namespace": "RiseOn.Fixture"}]})
    write(root, files)
    run_git("init", "-b", "main", str(root), check=True, capture_output=True)
    for key, value in [("user.name", "Fixture"), ("user.email", "fixture@example.invalid"), ("core.autocrlf", "false")]:
        release.git(root, "config", key, value)
    release.git(root, "add", "--", *files)
    release.git(root, "commit", "-m", "Fixture")
    origin = root.parent / "fixture-origin.git"
    run_git("init", "--bare", str(origin), check=True, capture_output=True)
    release.git(root, "remote", "add", "origin", str(origin))
    return files


class TemporaryFixture(unittest.TestCase):
    def setUp(self):
        base = os.environ.get("RISEON_TEST_ROOT")
        if base:
            Path(base).mkdir(parents=True, exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(prefix="g02-", dir=base)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve() / "fixture with spaces"
        self.root.mkdir()


class PublisherTests(TemporaryFixture):
    def setUp(self):
        super().setUp()
        files = fixture(self.root)
        files["CHANGELOG.md"] = good()["CHANGELOG.md"]
        write(self.root, {"CHANGELOG.md": files["CHANGELOG.md"]})
        release.git(self.root, "add", "CHANGELOG.md")
        release.git(self.root, "commit", "-m", "Ready")
        self.commit = release.current(self.root)
        self.files = read_ref(self.root, "HEAD")
        self.data = release.archive_bytes(release.package_files(self.files, "."))
        self.asset = {"id": 41, "name": NAME + "-1.0.0.tgz", "state": "uploaded", "size": len(self.data),
            "digest": "sha256:" + release.sha(self.data), "browser_download_url": "https://github.com/" + REPO + "/releases/download/v1.0.0/" + NAME + "-1.0.0.tgz"}
        self.remote = {"assets": [self.asset], "draft": False, "prerelease": False}
        self.commands = []
        self.runs = {"workflow_runs": []}
        self.ci_runs = {"total_count": 2, "workflow_runs": [
            {"id": i, "name": "Fixture CI", "path": ".github/workflows/ci.yml", "event": "push",
             "head_sha": self.commit, "head_branch": ref, "status": "completed", "conclusion": "success",
             "html_url": f"https://github.com/{REPO}/actions/runs/{i}"} for i, ref in enumerate(("main", "v1.0.0"), 1)]}
        self.real_git = release.git
        self.patch_git = patch.object(release, "git", side_effect=self.fake_git)
        self.patch_git.start(); self.addCleanup(self.patch_git.stop)
        self.patch_run = patch.object(release, "run", side_effect=self.fake_run)
        self.patch_run.start(); self.addCleanup(self.patch_run.stop)

    def fake_git(self, root, *args, **kwargs):
        # GitHub identity is a fake transport; fixture remotes remain local.
        if args[:2] == ("remote", "get-url") and self.real_git(root, *args, **kwargs).stdout.decode().strip().endswith("fixture-origin.git"):
            return completed(("https://github.com/" + REPO + ".git\n").encode())
        if args[0] == "rev-parse" and args[-1] == "refs/tags/v1.0.0^{commit}":
            return completed((self.commit + "\n").encode())
        with patch.object(release, "run", wraps=self.real_run):
            return self.real_git(root, *args, **kwargs)

    @staticmethod
    def real_run(command, **kwargs):
        runner = (lambda command, **options: run_git(*command[1:], **options)) if command[0] == "git" else subprocess.run
        return runner(command, cwd=kwargs.get("root"), capture_output=True, check=kwargs.get("check", True), timeout=120)

    def fake_run(self, command, **kwargs):
        self.commands.append(command)
        if command[1] == "api":
            endpoint = command[4]
            if "/git/ref/tags/" in endpoint:
                value = {"object": {"type": "commit", "sha": self.commit}}
            elif "/releases/assets/" in endpoint:
                return completed(self.data)
            elif "/actions/runs?" in endpoint:
                value = self.ci_runs
            elif "/actions/workflows/" in endpoint:
                value = self.runs
            elif "/releases/tags/" in endpoint:
                if isinstance(self.remote, int):
                    return completed(code=1, stderr=f"gh: rejected (HTTP {self.remote})".encode())
                value = self.remote
            else:
                raise AssertionError(command)
            return completed(release.dump(value))
        if command[1:3] == ["release", "create"]:
            self.remote = {"assets": [self.asset]}
        elif command[1:3] == ["release", "upload"]:
            self.remote["assets"] = [self.asset]
        elif command[1:3] != ["workflow", "run"]:
            raise AssertionError(command)
        return completed()

    def publish(self, **kwargs):
        return release.publish(self.root, REPO, "v1.0.0", **kwargs)

    def writes(self):
        return [c for c in self.commands if c[1] != "api"]

    def test_complete_downloaded_asset_is_immutable(self):
        self.assertEqual(self.publish()["state"], "ASSET_PUBLISHED")
        self.assertFalse(self.writes())

    def test_pending_and_zero_never_upload_or_delete(self):
        for state, size in [("starter", 0), ("uploaded", 0), ("starter", 1)]:
            with self.subTest(state=state, size=size):
                self.asset.update(state=state, size=size)
                with self.assertRaisesRegex(release.ReleaseError, "E_ASSET_PENDING"):
                    self.publish()
                self.assertFalse(self.writes())

    def test_only_404_can_create(self):
        for status in (401, 403, 429, 500, 502):
            with self.subTest(status=status):
                self.remote = status
                with self.assertRaisesRegex(release.ReleaseError, f"HTTP {status}"):
                    self.publish()
                self.assertFalse(self.writes())
        self.remote = 404
        self.assertEqual(self.publish()["state"], "ASSET_PUBLISHED")
        self.assertEqual(len(self.writes()), 1)
        self.assertEqual(self.writes()[0][1:3], ["release", "create"])

    def test_existing_release_without_asset_uploads(self):
        self.remote = {"assets": []}
        self.publish()
        self.assertEqual(self.writes()[0][1:3], ["release", "upload"])
        self.assertNotIn("--clobber", self.writes()[0])

    def test_dry_run_no_api_no_receipt_no_write(self):
        receipt = self.root / "receipt.json"
        self.assertEqual(self.publish(dry_run=True, receipt=receipt)["state"], "VALIDATED")
        self.assertFalse(self.commands)
        self.assertFalse(receipt.exists())

    def test_release_plan_contains_immutable_archive_digest(self):
        receipt = self.root / "release-plan.json"
        plan = release.create_release_plan(self.root, REPO, "v1.0.0", receipt)
        self.assertEqual(plan["state"], "PLAN_VERIFIED")
        self.assertTrue(receipt.is_file())
        archive = Path(plan["archive"])
        self.assertEqual(plan["archiveSha256"], release.sha(archive.read_bytes()))

    def test_publish_can_consume_plan_without_revalidating_archive(self):
        receipt = self.root / "release-plan.json"
        release.create_release_plan(self.root, REPO, "v1.0.0", receipt)
        with patch.object(release, "validate", side_effect=AssertionError("plan must be reused")):
            result = self.publish(dry_run=True, plan=receipt)
        self.assertEqual(result["state"], "VALIDATED")

    def test_tag_shell_text_rejected_before_git(self):
        with patch.object(release, "git") as mock_git:
            with self.assertRaises(ValueError):
                release.publish(self.root, REPO, "v1.0.0$(touch${IFS}INJECTED)")
            mock_git.assert_not_called()
        self.assertFalse(self.commands)

    def test_raw_invalid_and_archive_invalid_fail_before_api(self):
        files = dict(self.files, **{"Runtime/Fixture.cs": b"invalid LF\n"})
        with patch.object(release, "read_ref", return_value=files):
            with self.assertRaisesRegex(release.ReleaseError, "E_CS_FORMAT"):
                self.publish()
        bad_export = dict(release.package_files(self.files, ".")); del bad_export["Runtime/Fixture.cs.meta"]
        with patch.object(release, "package_files", return_value=bad_export):
            with self.assertRaisesRegex(release.ReleaseError, "E_META"):
                self.publish()
        self.assertFalse(self.commands)

    def sign(self, change=lambda files: None):
        plan = self.root / "plan.json"
        release.create_release_plan(self.root, REPO, "v1.0.0", plan)
        def cli(command, **kwargs):
            source, output = Path(command[2]), Path(command[6])
            files = {p.relative_to(source).as_posix(): p.read_bytes() for p in source.rglob("*") if p.is_file()}
            files[release.ATTESTATION] = b"signature"
            change(files)
            output.mkdir()
            manifest = json.loads((source / "package.json").read_bytes())
            (output / f"{manifest['name']}-{manifest['version']}.tgz").write_bytes(release.archive_bytes(files))
            return completed()
        keys = {"UPM_SERVICE_ACCOUNT_KEY_ID": "id", "UPM_SERVICE_ACCOUNT_KEY_SECRET": "secret"}
        with patch.object(release, "run", side_effect=cli), patch.dict(os.environ, keys):
            return plan, release.sign_release_plan(plan, "upm", "1")

    def test_signed_archive_is_published_and_a_retry_accepts_another_signature(self):
        plan, value = self.sign()
        self.data = Path(value["archive"]).read_bytes()
        self.asset.update(size=len(self.data), digest="sha256:" + release.sha(self.data))
        self.assertTrue(self.publish(plan=plan)["signed"])
        self.assertTrue(self.publish()["signed"])

    def test_signing_that_changes_or_leaves_the_package_unsigned_stops(self):
        for change in (lambda files: files.pop(release.ATTESTATION), lambda files: files.update({"README.md": b"other"})):
            with self.assertRaisesRegex(release.ReleaseError, "E_SIGN"):
                self.sign(change)

    def test_digest_size_content_and_draft_rejected(self):
        for key, value, code in [("digest", "sha256:bad", "E_INTEGRITY"), ("size", 2, "E_INTEGRITY")]:
            old = self.asset[key]; self.asset[key] = value
            with self.assertRaisesRegex(release.ReleaseError, code): self.publish()
            self.asset[key] = old
        self.remote["draft"] = True
        with self.assertRaisesRegex(release.ReleaseError, "E_RELEASE_VISIBILITY"): self.publish()
        self.assertFalse(self.writes())

    def test_upload_success_dispatch_failure_receipt_survives(self):
        receipt = self.root / "receipt.json"
        with patch.dict(os.environ, {"UPM_INDEX_TOKEN": ""}):
            with self.assertRaisesRegex(release.ReleaseError, "INDEX_NOT_REQUESTED"):
                self.publish(receipt=receipt, request_index=True)
        state = json.loads(receipt.read_bytes())
        self.assertEqual(state["state"], "ASSET_PUBLISHED")
        self.assertEqual(state["servedState"], "NOT_CHECKED")
        self.assertFalse(self.writes())

    def test_dispatch_failure_reports_no_false_indexed(self):
        receipt = self.root / "receipt.json"
        original = self.fake_run
        def fail(command, **kwargs):
            if command[1:3] == ["workflow", "run"]:
                return completed(code=1, stderr=b"dispatch (HTTP 403)")
            return original(command, **kwargs)
        with patch.object(release, "run", side_effect=fail), patch.dict(os.environ, {"UPM_INDEX_TOKEN": "fixture-token"}):
            with self.assertRaisesRegex(release.ReleaseError, "INDEX_REQUEST_FAILED"):
                self.publish(receipt=receipt, request_index=True)
        self.assertEqual(json.loads(receipt.read_bytes())["indexState"], "INDEX_REQUEST_FAILED")


    def test_export_ignore_and_raw_blob_bytes(self):
        attrs = self.files[".gitattributes"] + b"\nIgnored.cs export-ignore\nIgnored.cs.meta export-ignore\nREADME.md export-subst\n"
        additions = {".gitattributes": attrs, "Ignored.cs": bytes_format.canonical(b"// Not exported"),
                     "Ignored.cs.meta": b"fileFormatVersion: 2\nguid: 00000000000000000000000000000001\n"}
        write(self.root, additions)
        release.git(self.root, "add", "--", *additions)
        release.git(self.root, "commit", "-m", "Export attributes")
        commit = release.current(self.root)
        files = read_ref(self.root, commit)
        exported = release.export_package(self.root, commit, files, ".")
        self.assertNotIn("Ignored.cs", exported)
        self.assertNotIn("Ignored.cs.meta", exported)
        self.assertEqual(exported["README.md"], files["README.md"])
        self.assertEqual(exported["Runtime/Fixture.cs"], files["Runtime/Fixture.cs"])

    def test_corrupt_and_wrong_content_existing_assets_are_not_overwritten(self):
        original = self.data
        for data in (b"not gzip", release.archive_bytes(dict(release.package_files(self.files, "."), **{"LICENSE.md": b"MIT License modified"}))):
            with self.subTest(size=len(data)):
                self.data = data
                self.asset.update(size=len(data), digest="sha256:" + release.sha(data))
                with self.assertRaises(ValueError):
                    self.publish()
                self.assertFalse(self.writes())
        self.data = original

    def test_upload_interrupted_then_resume_same_tag(self):
        receipt = self.root / "receipt.json"
        self.remote = 404
        original = self.fake_run
        def fail(command, **kwargs):
            result = original(command, **kwargs)
            if command[1:3] == ["release", "create"]:
                raise release.ReleaseError("E_COMMAND", "upload connection lost", 5)
            return result
        with patch.object(release, "run", side_effect=fail):
            with self.assertRaisesRegex(release.ReleaseError, "E_UPLOAD_PENDING"):
                self.publish(receipt=receipt)
        self.assertEqual(json.loads(receipt.read_bytes())["state"], "ASSET_UPLOAD_UNVERIFIED")
        writes = len(self.writes())
        self.assertEqual(self.publish(receipt=receipt)["state"], "ASSET_PUBLISHED")
        self.assertEqual(len(self.writes()), writes)

    def test_successful_dispatch_and_timeout_keep_asset_receipt(self):
        receipt = self.root / "receipt.json"
        with patch.dict(os.environ, {"UPM_INDEX_TOKEN": "fixture-token"}):
            self.assertEqual(self.publish(receipt=receipt, request_index=True)["indexState"], "INDEX_REQUESTED")
            original = self.fake_run
            def timeout(command, **kwargs):
                if command[1:3] == ["workflow", "run"]:
                    raise release.ReleaseError("E_COMMAND", "fixture timeout", 5)
                return original(command, **kwargs)
            with patch.object(release, "run", side_effect=timeout):
                with self.assertRaisesRegex(release.ReleaseError, "INDEX_REQUEST_FAILED"):
                    self.publish(receipt=receipt, request_index=True)
        state = json.loads(receipt.read_bytes())
        self.assertEqual(state["state"], "ASSET_PUBLISHED")
        self.assertEqual(state["indexState"], "INDEX_REQUEST_FAILED")
        self.assertNotIn("fixture-token", receipt.read_text(encoding="utf-8"))

    def test_custom_registry_mapping_shared_by_raw_archive_and_existing_asset(self):
        files = dict(self.files)
        manifest = json.loads(files["package.json"])
        manifest["dependencies"] = {"com.vendor.module": "2.0.0"}
        files["package.json"] = release.dump(manifest)
        marker = b"<!-- /riseon:self-install -->"
        self.assertIn(marker, files["README.md"])
        files["README.md"] = files["README.md"].replace(marker, b'"scopedRegistries": [{"scopes": ["com.vendor"]}]\n' + marker)
        settings = json.loads(files["riseon-pack.json"])
        settings["registries"] = {"com.vendor": "https://registry.invalid"}
        files["riseon-pack.json"] = release.dump(settings)
        document = {"name": "com.vendor.module", "versions": {"2.0.0": {"name": "com.vendor.module", "version": "2.0.0"}}}
        fetches = []
        def fetch(url):
            fetches.append(url)
            return document
        self.data = release.archive_bytes(release.package_files(files, "."))
        self.asset.update(size=len(self.data), digest="sha256:" + release.sha(self.data))
        with patch.object(release, "read_ref", return_value=files), patch.object(release.Registry, "_fetch", side_effect=fetch):
            self.assertEqual(self.publish()["state"], "ASSET_PUBLISHED")
        self.assertEqual(fetches, ["https://registry.invalid/com.vendor.module"])
        self.assertFalse(self.writes())
        with patch.object(release, "read_ref", return_value=files), patch.object(release.Registry, "_fetch", side_effect=urllib.error.HTTPError("https://registry.invalid", 403, "Forbidden", {}, None)):
            with self.assertRaisesRegex(release.ReleaseError, "E_DEP_FETCH"):
                self.publish()
        self.assertFalse(self.writes())

    def test_direct_publisher_entrypoint_validates_without_launcher(self):
        source = Path(__file__).resolve().parents[1] / "pack_release.py"
        spec = importlib.util.spec_from_file_location("g02_direct", source)
        direct = importlib.util.module_from_spec(spec); spec.loader.exec_module(direct)
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = direct.main(["v1.0.0", "--root", str(self.root), "--repository", REPO, "--dry-run"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output.getvalue())["state"], "VALIDATED")
        files = dict(self.files, **{"Runtime/Fixture.cs": b"bad\n"})
        with patch.object(release, "read_ref", return_value=files), contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(direct.main(["v1.0.0", "--root", str(self.root), "--repository", REPO]), 3)
        self.assertIn("E_CS_FORMAT", output.getvalue())
        self.assertFalse(self.commands)

    def served_manifest(self):
        value = json.loads(self.files["package.json"])
        value["dist"] = {"tarball": self.asset["browser_download_url"],
            "shasum": hashlib.sha1(self.data).hexdigest(),
            "integrity": "sha512-" + base64.b64encode(hashlib.sha512(self.data).digest()).decode()}
        return value

    def status(self):
        return release.release_status(self.root, REPO, NAME, "1.0.0")

    def test_hotfix_status_uses_current_branch_and_detached_requires_explicit_branch(self):
        run_git("switch", "-c", "hotfix/1.0.0", root=self.root, capture_output=True, check=True)
        self.ci_runs["workflow_runs"][0]["head_branch"] = "hotfix/1.0.0"
        with patch.object(release, "registry_version", return_value=None):
            self.assertEqual(self.status()["ciState"], "CI_VERIFIED")
            run_git("switch", "--detach", self.commit, root=self.root, capture_output=True, check=True)
            with self.assertRaisesRegex(release.ReleaseError, "E_CI_BRANCH"):
                self.status()
            self.assertEqual(release.release_status(self.root, REPO, NAME, "1.0.0",
                            branch="hotfix/1.0.0")["ciState"], "CI_VERIFIED")

    def test_status_missing_index_is_pending_and_served_checks_both_hashes(self):
        with patch.object(release, "registry_version", return_value=None):
            status = self.status()
            self.assertEqual(status["state"], "ASSET_PUBLISHED")
            self.assertEqual(status["servedState"], "NOT_SERVED")
        served = self.served_manifest()
        with patch.object(release, "registry_version", return_value=served), patch.object(release.urllib.request, "urlopen", return_value=io.BytesIO(self.data)):
            self.assertEqual(self.status()["servedState"], "SERVED_VERIFIED")
        for key in ("shasum", "integrity", "tarball"):
            bad = copy.deepcopy(served); bad["dist"][key] = "bad"
            with self.subTest(key=key), patch.object(release, "registry_version", return_value=bad), patch.object(release.urllib.request, "urlopen", return_value=io.BytesIO(self.data)):
                with self.assertRaisesRegex(release.ReleaseError, "E_INTEGRITY"):
                    self.status()
        with patch.object(release, "registry_version", return_value=served), patch.object(release.urllib.request, "urlopen", return_value=io.BytesIO(b"bad")):
            with self.assertRaisesRegex(release.ReleaseError, "E_INTEGRITY"):
                self.status()
        self.assertFalse(self.writes())

    def test_status_queued_and_failed_run_match_tag_sha(self):
        self.remote = 404
        self.runs = {"workflow_runs": [
            {"id": 1, "head_sha": self.commit, "head_branch": "wrong-tag", "status": "completed", "conclusion": "failure"},
            {"id": 2, "head_sha": self.commit, "head_branch": "v1.0.0", "status": "queued", "conclusion": None, "run_number": 2, "html_url": "https://github.com/run/2"}]}
        status = self.status()
        self.assertEqual(status["state"], "TAG_PUSHED_RELEASE_PENDING")
        self.assertEqual(status["runId"], 2)
        self.assertEqual(status["runStatus"], "queued")
        self.runs["workflow_runs"][1].update(status="completed", conclusion="failure")
        with self.assertRaisesRegex(release.ReleaseError, "E_RELEASE_RUN"):
            self.status()
        self.assertFalse(self.writes())

    def test_remote_conflict_and_stderr_credentials_redacted(self):
        with patch.object(release, "remote_commit", return_value="f" * 40):
            with self.assertRaisesRegex(release.ReleaseError, "E_REMOTE_CONFLICT"):
                self.publish()
            with self.assertRaisesRegex(release.ReleaseError, "E_REMOTE_CONFLICT"):
                self.status()
        self.assertFalse(self.writes())
        with patch.dict(os.environ, {"GH_TOKEN": "fixture-secret"}):
            error = release.redact("HTTP 403 Authorization: Bearer fixture-secret https://user:password@github.com/x ghp_fake123")
        self.assertIn("HTTP 403", error)
        self.assertNotIn("fixture-secret", error)
        self.assertNotIn("user:password", error)
        self.assertNotIn("ghp_fake123", error)


class InitTests(TemporaryFixture):
    def setUp(self):
        super().setUp()
        self.template = Path(self.temp.name) / "template"
        source = good()
        skeleton = {}
        for path, data in source.items():
            target = path.replace("RiseOn.Fixture", "RiseOn.PackageName")
            if target not in init_pack.FILES:
                continue
            skeleton[target] = data.replace(b"com.riseon.fixture", b"com.riseon.packagename").replace(b"Fixture", b"PackageName")
        skeleton["README.md"] = b"\xef\xbb\xbf" + skeleton["README.md"].replace(b"\n", b"\r\n")
        skeleton[".gitignore"] = b".riseon-state/\n.riseon-cache/\n"
        write(self.template, skeleton)
        run_git("init", "-b", "main", str(self.template), capture_output=True, check=True)
        for key, value in [("user.name", "Fixture"), ("user.email", "fixture@example.invalid"), ("core.autocrlf", "false")]:
            release.git(self.template, "config", key, value)
        release.git(self.template, "add", "--", *skeleton)
        release.git(self.template, "commit", "-m", "Pinned skeleton")
        self.pin = release.current(self.template)

    def args(self, **changes):
        values = dict(root=self.root, repo="riseongamestudio/Container", package="com.riseon.widget",
            namespace="RiseOn.Widget", path=".", version="1.0.0", description="A useful widget",
            display_name=None, template_root=self.template, template_sha=self.pin, tooling_sha="a" * 40,
            normalize_template=False, add_package=False, dry_run=False)
        values.update(changes)
        return argparse.Namespace(**values)

    def test_dry_run_bytes_idempotence_and_meta_preserved(self):
        self.assertEqual(init_pack.initialize(self.args(dry_run=True))["state"], "DRY_RUN")
        self.assertFalse(list(self.root.iterdir()))
        state = init_pack.initialize(self.args())
        self.assertEqual(state["state"], "COMPLETE")
        req = self.root / "Editor/Requirements/OdinInspector.cs"
        self.assertFalse(bytes_format.inspect(req.read_bytes()))
        original = read_ref(self.template, self.pin)["Editor/Requirements/OdinInspector.cs"]
        self.assertEqual(req.read_bytes(), original.replace(b"RiseOn.PackageName", b"RiseOn.Widget"))
        readme = (self.root / "README.md").read_bytes()
        self.assertTrue(readme.startswith(b"\xef\xbb\xbf"))
        self.assertNotIn(b"\n", readme.replace(b"\r\n", b""))
        self.assertIn(b"https://github.com/riseongamestudio/Container.git", readme)
        self.assertFalse(list(self.root.rglob("*.meta")))
        meta = self.root / "Runtime.meta"; meta.write_bytes(b"unique-guid")
        self.assertEqual(init_pack.initialize(self.args())["state"], "ALREADY_INITIALIZED")
        self.assertEqual(meta.read_bytes(), b"unique-guid")

    def test_gitignore_uses_pinned_template_bytes_at_repository_root(self):
        expected = b".riseon-state/\r\n.riseon-cache/\r\n/PackageName.custom\r\n/tools/**/*.meta\r\n"
        (self.template / ".gitignore").write_bytes(expected)
        release.git(self.template, "add", "--", ".gitignore")
        release.git(self.template, "commit", "-m", "Customize template ignore rules")
        self.pin = release.current(self.template)
        (self.template / ".gitignore").write_bytes(b"uncommitted-rule\n")
        for folder in (".", "Core"):
            with self.subTest(folder=folder):
                root = self.root / ("root" if folder == "." else "mono")
                args = self.args(root=root, path=folder)
                plan = init_pack.initialize(self.args(root=root, path=folder, dry_run=True))
                self.assertEqual(plan["files"][".gitignore"]["after"], release.sha(expected))
                self.assertFalse(root.exists())
                self.assertEqual(init_pack.initialize(args)["state"], "COMPLETE")
                self.assertEqual((root / ".gitignore").read_bytes(), expected)
                if folder != ".":
                    self.assertFalse((root / folder / ".gitignore").exists())
                self.assertEqual(init_pack.initialize(args)["state"], "ALREADY_INITIALIZED")

    def test_missing_template_gitignore_fails_before_writes(self):
        release.git(self.template, "rm", "--", ".gitignore")
        release.git(self.template, "commit", "-m", "Remove template ignore rules")
        self.pin = release.current(self.template)
        for folder in (".", "Core"):
            for dry_run in (True, False):
                with self.subTest(folder=folder, dry_run=dry_run):
                    with self.assertRaisesRegex(release.ReleaseError, r"E_INIT_TEMPLATE.*Missing whitelisted skeleton files: \.gitignore"):
                        init_pack.initialize(self.args(path=folder, dry_run=dry_run))
                    self.assertFalse(list(self.root.iterdir()))

    def test_gitignore_collision_preserves_custom_rules(self):
        path = self.root / ".gitignore"
        path.write_bytes(b"custom-rule\n")
        for dry_run in (True, False):
            with self.subTest(dry_run=dry_run):
                with self.assertRaisesRegex(release.ReleaseError, r"E_INIT_COLLISION.*\.gitignore"):
                    init_pack.initialize(self.args(dry_run=dry_run))
                self.assertEqual(path.read_bytes(), b"custom-rule\n")
                self.assertEqual(list(self.root.iterdir()), [path])

    def git_checkout(self):
        run_git("init", "-b", "main", str(self.root), capture_output=True, check=True)
        for key, value in [("user.name", "Fixture"), ("user.email", "fixture@example.invalid"), ("core.autocrlf", "true")]:
            release.git(self.root, "config", key, value)
        files = sorted(p for p in self.root.rglob("*") if p.is_file() and ".git" not in p.parts and ".riseon-state" not in p.parts)
        for path in files:
            if path.suffix != ".cs":
                path.write_bytes(path.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
        release.git(self.root, "add", "--", *[p.relative_to(self.root).as_posix() for p in files])
        release.git(self.root, "commit", "-m", "Initialized checkout")
        self.assertFalse(release.git(self.root, "status", "--porcelain").stdout)

    def test_init_autocrlf_rerun_preserves_all_bytes_and_guids(self):
        init_pack.initialize(self.args())
        (self.root / "Runtime.meta").write_bytes(b"guid: unique-guid\r\n")
        self.git_checkout()
        before = checkout_snapshot(self.root)
        for dry_run in (True, False):
            state = init_pack.initialize(self.args(dry_run=dry_run))
            self.assertFalse(state["files"])
            self.assertEqual(state["state"], "DRY_RUN" if dry_run else "ALREADY_INITIALIZED")
        self.assertEqual(before, checkout_snapshot(self.root))
        self.assertFalse(release.git(self.root, "status", "--porcelain").stdout)

    def test_windows_clone_preserves_pinned_launcher_bytes(self):
        init_pack.initialize(self.args())
        expected = (Path(__file__).resolve().parents[1] / "tools/riseon.py").read_bytes()
        (self.root / "tools").mkdir()
        (self.root / "tools/riseon.py").write_bytes(expected)
        run_git("init", "-b", "main", str(self.root), capture_output=True, check=True)
        for key, value in [("user.name", "Fixture"), ("user.email", "fixture@example.invalid"), ("core.autocrlf", "true")]:
            release.git(self.root, "config", key, value)
        release.git(self.root, "add", "--", ".")
        release.git(self.root, "commit", "-m", "Initialize launcher fixture")
        clone = Path(self.temp.name) / "windows clone"
        run_git("-c", "core.autocrlf=true", "clone", str(self.root), str(clone), capture_output=True, check=True)
        self.assertEqual((clone / "tools/riseon.py").read_bytes(), expected)

    def test_init_autocrlf_add_package_preserves_existing_guids(self):
        init_pack.initialize(self.args(path="Core"))
        meta = self.root / "Core/Runtime.meta"
        meta.write_bytes(b"guid: core-unique-guid\r\n")
        self.git_checkout()
        init_pack.initialize(self.args(path="RemoteConfig", package="com.riseon.remoteconfig",
            namespace="RiseOn.RemoteConfig", add_package=True))
        self.assertEqual(meta.read_bytes(), b"guid: core-unique-guid\r\n")
        self.assertIn(b"RemoteConfig", (self.root / "README.md").read_bytes())
        self.assertEqual(init_pack.initialize(self.args(path="Core"))["state"], "ALREADY_INITIALIZED")

    def test_init_eol_equivalence_keeps_content_and_csharp_collisions(self):
        init_pack.initialize(self.args())
        self.git_checkout()
        for relative in ("README.md", "package.json", "Editor/Requirements/OdinInspector.cs"):
            with self.subTest(path=relative):
                path = self.root / relative
                original = path.read_bytes()
                changed = original.replace(b"\r\n", b"\n") if relative.endswith(".cs") else original + b"custom"
                path.write_bytes(changed)
                with self.assertRaisesRegex(release.ReleaseError, "E_INIT_COLLISION"):
                    init_pack.initialize(self.args())
                self.assertEqual(path.read_bytes(), changed)
                path.write_bytes(original)

    def test_core_remoteconfig_repo_and_package_independent(self):
        init_pack.initialize(self.args(path="Core", package="com.riseon.firebase", namespace="RiseOn.Firebase"))
        init_pack.initialize(self.args(path="RemoteConfig", package="com.riseon.firebase.remoteconfig",
            namespace="RiseOn.Firebase.RemoteConfig", add_package=True))
        for folder, name in [("Core", "com.riseon.firebase"), ("RemoteConfig", "com.riseon.firebase.remoteconfig")]:
            manifest = json.loads((self.root / folder / "package.json").read_bytes())
            self.assertEqual(manifest["repository"]["directory"], folder)
            self.assertEqual(manifest["documentationUrl"], f"https://github.com/riseongamestudio/Container/blob/{name}/1.0.0/{folder}/README.md")
            self.assertIn(f"Container.git?path=/{folder}".encode(), (self.root / folder / "README.md").read_bytes())
        self.assertEqual(len(json.loads((self.root / "riseon-pack.json").read_bytes())["packages"]), 2)
        self.assertEqual(len(list(self.root.rglob("release.yml"))), 1)
        self.assertIn(b"RemoteConfig", (self.root / "README.md").read_bytes())

    def test_unicode_spaces_and_invalid_path_collision(self):
        init_pack.initialize(self.args(path="Gói mới"))
        manifest = json.loads((self.root / "Gói mới/package.json").read_bytes())
        self.assertIn("G%C3%B3i%20m%E1%BB%9Bi", manifest["documentationUrl"])
        for path in ("../escape", "A/B", "CON", "trailing.", "bad?"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                init_pack.initialize(self.args(path=path))
        with self.assertRaisesRegex(release.ReleaseError, "E_INIT_COLLISION"):
            init_pack.initialize(self.args(path="Other", add_package=True))

    def test_collision_and_transaction_failure_keep_existing_bytes(self):
        (self.root / "README.md").write_bytes(b"custom")
        with self.assertRaisesRegex(release.ReleaseError, "E_INIT_COLLISION"):
            init_pack.initialize(self.args())
        self.assertEqual((self.root / "README.md").read_bytes(), b"custom")
        self.assertEqual(list(self.root.iterdir()), [self.root / "README.md"])
        (self.root / "README.md").unlink()
        real_atomic = init_pack.atomic
        def fail(path, data):
            if Path(path) == self.root / "LICENSE.md":
                raise PermissionError("fixture write failure")
            return real_atomic(path, data)
        with patch.object(init_pack, "atomic", side_effect=fail), self.assertRaises(PermissionError):
            init_pack.initialize(self.args())
        self.assertEqual(json.loads((self.root / ".riseon-state/init.json").read_bytes())["state"], "ROLLED_BACK")
        self.assertFalse((self.root / "package.json").exists())
        self.assertEqual(init_pack.initialize(self.args())["state"], "COMPLETE")

    def test_directory_link_cannot_escape_destination(self):
        target = Path(self.temp.name) / "outside"
        target.mkdir()
        link = self.root / "Core"
        if os.name == "nt":
            subprocess.run(["cmd", "/d", "/c", "mklink", "/J", str(link), str(target)], capture_output=True, check=True)
        else:
            link.symlink_to(target, target_is_directory=True)
        try:
            with self.assertRaisesRegex(release.ReleaseError, "E_INIT_PATH"):
                init_pack.initialize(self.args(path="Core"))
            self.assertFalse(list(target.iterdir()))
        finally:
            if os.name == "nt":
                link.rmdir()
            else:
                link.unlink()

    def test_meta_source_bad_bytes_and_source_pin(self):
        files = read_ref(self.template, self.pin)
        with patch.object(init_pack, "read_ref", return_value=dict(files, **{"Runtime.meta": b"guid"})):
            with self.assertRaisesRegex(release.ReleaseError, "E_INIT_META_PRESENT"):
                init_pack.initialize(self.args())
        files["Editor/Requirements/OdinInspector.cs"] = b"#if !ODIN_INSPECTOR_4_1\n#error RiseOn.PackageName needs Odin Inspector.\n#endif\n"
        with patch.object(init_pack, "read_ref", return_value=files):
            with self.assertRaisesRegex(release.ReleaseError, "E_INIT_FORMAT"):
                init_pack.initialize(self.args())
            self.assertIn("Editor/Requirements/OdinInspector.cs", init_pack.initialize(self.args(normalize_template=True))["normalized"])
        with self.assertRaisesRegex(release.ReleaseError, "E_INIT_PIN"):
            init_pack.initialize(self.args(template_sha="main"))


class ReleaseFlowTests(TemporaryFixture):
    def setUp(self):
        super().setUp()
        fixture(self.root)
        self.base = release.current(self.root)
        self.remote = {"refs/heads/main": self.base}
        self.tags = {}
        self.commands = []
        self.failure_phase = None
        self.protected = False
        self.status = {"state": "ASSET_PUBLISHED", "indexState": "INDEXED", "servedState": "SERVED_VERIFIED"}
        self.real_git = release.git
        self.real_atomic = release.atomic
        self.real_validate = release.validate
        self.validation = []
        self.prepush = patch.object(prepush, "verify", side_effect=lambda root, **kwargs: {
            "ok": True, "state": "PREPUSH_VERIFIED", "sha": release.current(root)})
        self.prepush_mock = self.prepush.start()
        self.addCleanup(self.prepush.stop)
        for attr, side in [("git", self.fake_git), ("remote_ref", self.fake_remote), ("api", self.fake_api),
                           ("registry_version", lambda *a: None), ("release_status", lambda *a: self.status),
                           ("atomic", self.fake_atomic), ("validate", self.validate)]:
            patcher = patch.object(release, attr, side_effect=side)
            patcher.start(); self.addCleanup(patcher.stop)

    def args(self, **changes):
        values = dict(root=self.root, name=NAME, version="1.0.1", date="2026-12-02", resume=False,
                      dry_run=False, prepare_pr=False, merge_sha=None)
        values.update(changes)
        return argparse.Namespace(**values)

    def validate(self, *args, **kwargs):
        self.validation.append((args[5], kwargs.get("archive", False)))
        return self.real_validate(*args, **kwargs)

    def fake_remote(self, root, ref):
        return self.remote.get(ref)

    def fake_api(self, repo, endpoint, **kwargs):
        if endpoint.startswith("branches/"):
            return {"protected": self.protected}
        if endpoint.startswith("releases/tags/"):
            return None
        raise AssertionError(endpoint)

    def fake_atomic(self, path, data):
        if self.failure_phase == "metadata" and Path(path) == self.root / "README.md":
            raise PermissionError("fixture interrupted metadata")
        result = self.real_atomic(path, data)
        if self.failure_phase and Path(path).suffix == ".json" and "releases" in Path(path).parts:
            state = json.loads(data)
            if state["state"] == self.failure_phase:
                raise PermissionError("fixture interrupted after durable journal")
        return result

    def fake_git(self, root, *args, **kwargs):
        self.commands.append(args)
        if args[:2] == ("remote", "get-url") and self.real_git(root, *args, **kwargs).stdout.decode().strip().endswith("fixture-origin.git"):
            return completed(("https://github.com/" + REPO + ".git\n").encode())
        if args[0] == "show-ref":
            return completed(code=0 if args[-1] in self.tags else 1)
        if args[0] == "rev-parse" and args[-1].startswith("refs/tags/"):
            ref = args[-1].removesuffix("^{commit}")
            return completed((self.tags[ref] + "\n").encode()) if ref in self.tags else completed(code=1)
        if args[0] == "tag":
            if self.failure_phase == "tag":
                raise release.ReleaseError("E_COMMAND", "fixture tag failed", 5)
            self.tags["refs/tags/" + args[1]] = args[2]
            if self.failure_phase == "after-tag":
                raise release.ReleaseError("E_COMMAND", "lost completion after tag", 5)
            return completed()
        if args[0] == "push":
            source, target = args[-1].split(":")
            phase = "branch" if target.startswith("refs/heads/") else "push-tag"
            if self.failure_phase == phase:
                raise release.ReleaseError("E_COMMAND", "fixture push failed", 5)
            self.remote[target] = self.tags.get(source, source)
            if self.failure_phase == "after-" + phase:
                raise release.ReleaseError("E_COMMAND", "lost push completion", 5)
            return completed()
        if args[0] == "commit" and self.failure_phase == "commit":
            raise release.ReleaseError("E_COMMAND", "fixture commit failed", 5)
        result = self.real_git(root, *args, **kwargs)
        if args[0] == "commit" and self.failure_phase == "after-commit":
            raise release.ReleaseError("E_COMMAND", "lost commit completion", 5)
        return result

    def test_release_only_metadata_one_tag_two_pushes_and_hash_journal(self):
        result = release.release_command(self.args())
        self.assertEqual(result["servedState"], "SERVED_VERIFIED")
        self.prepush_mock.assert_called_once_with(self.root, tag="v1.0.1", expected_sha=release.current(self.root), hosted=True)
        diff = self.real_git(self.root, "diff", "--name-only", self.base, "HEAD").stdout.decode().splitlines()
        self.assertEqual(set(diff), {"package.json", "README.md", "CHANGELOG.md"})
        self.assertEqual([c[0] for c in self.commands].count("tag"), 1)
        pushes = [c for c in self.commands if c[0] == "push"]
        self.assertEqual(len(pushes), 2)
        self.assertEqual(pushes[-1][-1], "refs/tags/v1.0.1:refs/tags/v1.0.1")
        self.assertFalse(any("--tags" in c or "--force" in c for c in self.commands))
        state = json.loads(release.journal_path(self.root, NAME, "1.0.1").read_bytes())
        self.assertTrue(all(len(value) == 64 for value in state["changes"].values()))
        self.assertIn(("v1.0.1", True), self.validation)
        self.assertFalse(self.real_git(self.root, "status", "--porcelain").stdout)

    def alias_origin(self):
        self.real_git(self.root, "config", "remote.origin.url", "git@github-riseon:" + REPO + ".git")
        real_run = subprocess.run
        def resolve(command, **kwargs):
            if command[:2] == ["ssh", "-G"]:
                return completed(b"hostname github.com\nuser git\nport 22\n")
            return real_run(command, **kwargs)
        patcher = patch.object(release.subprocess, "run", side_effect=resolve)
        patcher.start(); self.addCleanup(patcher.stop)

    def test_alias_release_resume_preserves_origin_and_other_gates(self):
        self.alias_origin()
        config_before = (self.root / ".git/config").read_bytes()
        self.assertEqual(release.release_command(self.args(dry_run=True))["state"], "PLANNED")
        self.failure_phase = "after-commit"
        with self.assertRaisesRegex(release.ReleaseError, "E_COMMIT"):
            release.release_command(self.args())
        self.failure_phase = None
        self.assertEqual(release.release_command(self.args(resume=True))["servedState"], "SERVED_VERIFIED")
        self.assertEqual((self.root / ".git/config").read_bytes(), config_before)
        self.assertEqual(self.real_git(self.root, "rev-list", "--count", self.base + "..HEAD").stdout.strip(), b"1")
        self.assertEqual(len(self.tags), 1)

    def test_alias_still_checks_dirty_branch_version_and_resume_journal(self):
        self.alias_origin()
        extra = self.root / "untracked.txt"
        extra.write_bytes(b"fixture")
        with self.assertRaisesRegex(release.ReleaseError, "E_DIRTY_TREE"):
            release.release_command(self.args(dry_run=True))
        extra.unlink()
        self.protected = True
        with self.assertRaisesRegex(release.ReleaseError, "E_BRANCH_POLICY"):
            release.release_command(self.args(dry_run=True))
        self.protected = False
        with self.assertRaisesRegex(release.ReleaseError, "E_VERSION_EXISTS"):
            release.release_command(self.args(version="1.0.0", dry_run=True))
        with self.assertRaisesRegex(release.ReleaseError, "E_RESUME"):
            release.release_command(self.args(resume=True))
        self.assertFalse(release.journal_path(self.root, NAME, "1.0.1").exists())
        self.assertFalse(any(c[0] in ("commit", "tag", "push") for c in self.commands))

    def test_wrong_push_origin_stops_before_metadata_journal_or_remote_probe(self):
        self.alias_origin()
        self.real_git(self.root, "config", "remote.origin.pushurl", "https://github.com/other/Fixture")
        before = read_ref(self.root, "HEAD")
        with patch.object(release, "remote_ref") as remote:
            with self.assertRaisesRegex(release.ReleaseError, "E_REPOSITORY.*push URL"):
                release.release_command(self.args())
        remote.assert_not_called()
        self.assertEqual(read_ref(self.root, "HEAD"), before)
        self.assertFalse(release.journal_path(self.root, NAME, "1.0.1").exists())
        self.assertFalse(any(c[0] in ("add", "commit", "tag", "push") for c in self.commands))

    def checkout_metadata(self, attributes=None, raw_crlf=False, filter_command=None):
        manifest = self.root / "package.json"
        manifest.write_bytes((json.dumps(json.loads(manifest.read_bytes()), indent=2) + "\n").encode())
        self.real_git(self.root, "add", "--", "package.json")
        self.real_git(self.root, "commit", "-m", "Formatted manifest")
        if raw_crlf:
            for name in ("package.json", "README.md", "CHANGELOG.md"):
                path = self.root / name
                path.write_bytes(path.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
            self.real_git(self.root, "add", "--", "package.json", "README.md", "CHANGELOG.md")
            self.real_git(self.root, "commit", "-m", "Raw CRLF metadata")
        self.real_git(self.root, "config", "core.autocrlf", "true")
        if filter_command:
            self.real_git(self.root, "config", "filter.fixture.clean", filter_command + " clean")
            self.real_git(self.root, "config", "filter.fixture.smudge", filter_command + " smudge")
            self.real_git(self.root, "config", "filter.fixture.required", "true")
        if attributes:
            path = self.root / ".gitattributes"
            path.write_bytes(path.read_bytes() + attributes)
            self.real_git(self.root, "add", "--", ".gitattributes")
        self.real_git(self.root, "add", "--renormalize", "--", "package.json", "README.md", "CHANGELOG.md")
        if self.real_git(self.root, "diff", "--cached", "--quiet", check=False).returncode:
            self.real_git(self.root, "commit", "-m", "Checkout policy")
        # Remove only fixture metadata so checkout-index applies the current conversion policy.
        for name in ("package.json", "README.md", "CHANGELOG.md"):
            (self.root / name).unlink()
        self.real_git(self.root, "checkout-index", "--force", "--all")
        self.real_git(self.root, "add", "--", "package.json", "README.md", "CHANGELOG.md")
        self.base = release.current(self.root)
        self.remote["refs/heads/main"] = self.base
        self.assertFalse(self.real_git(self.root, "status", "--porcelain").stdout)

    def check_converted_release(self):
        before = {p: (self.root / p).read_bytes() for p in ("package.json", "README.md", "CHANGELOG.md")}
        checkout = checkout_snapshot(self.root)
        planned = release.release_command(self.args(dry_run=True))
        self.assertEqual(planned["before"], {p: release.sha(data) for p, data in before.items()})
        self.assertEqual(checkout, checkout_snapshot(self.root))
        self.assertFalse(release.journal_path(self.root, NAME, "1.0.1").exists())
        self.assertEqual(before, {p: (self.root / p).read_bytes() for p in before})
        self.failure_phase = "after-commit"
        with self.assertRaisesRegex(release.ReleaseError, "E_COMMIT"):
            release.release_command(self.args())
        self.failure_phase = None
        self.assertEqual(release.release_command(self.args(resume=True))["servedState"], "SERVED_VERIFIED")
        self.assertFalse(self.real_git(self.root, "status", "--porcelain").stdout)
        committed = read_ref(self.root, "HEAD")
        self.assertEqual(planned["changes"], {p: release.sha(committed[p]) for p in planned["changes"]})
        self.assertEqual(self.real_git(self.root, "rev-list", "--count", self.base + "..HEAD").stdout.strip(), b"1")

    def test_release_autocrlf_dry_run_release_resume(self):
        self.checkout_metadata()
        self.assertNotIn(b"\r\n", read_ref(self.root, "HEAD")["CHANGELOG.md"])
        self.assertIn(b"\r\n", (self.root / "CHANGELOG.md").read_bytes())
        self.check_converted_release()

    def test_release_raw_crlf_clean_conversion(self):
        self.checkout_metadata(raw_crlf=True)
        self.check_converted_release()

    def test_release_attributes_override_autocrlf(self):
        self.checkout_metadata(b"*.md text eol=lf\n*.json text eol=crlf\n")
        self.assertNotIn(b"\r\n", (self.root / "CHANGELOG.md").read_bytes())
        self.assertIn(b"\r\n", (self.root / "package.json").read_bytes())
        self.check_converted_release()

    def test_release_required_clean_smudge_filter(self):
        script = Path(self.temp.name) / "metadata-filter.py"
        script.write_bytes(b"import sys\ndata=sys.stdin.buffer.read()\nsys.stdout.buffer.write(data.replace(b'developers', b'maintainers') if sys.argv[1]=='clean' else data.replace(b'maintainers', b'developers'))\n")
        command = '"' + Path(sys.executable).as_posix() + '" "' + script.as_posix() + '"'
        self.checkout_metadata(b"*.md text filter=fixture\n", filter_command=command)
        self.assertIn(b"maintainers", read_ref(self.root, "HEAD")["CHANGELOG.md"])
        self.assertIn(b"developers", (self.root / "CHANGELOG.md").read_bytes())
        self.check_converted_release()

    def test_required_filter_failure_stops_before_journal_or_effects(self):
        script = Path(self.temp.name) / "metadata-filter.py"
        script.write_bytes(b"import sys\nsys.stdout.buffer.write(sys.stdin.buffer.read())\n")
        command = '"' + Path(sys.executable).as_posix() + '" "' + script.as_posix() + '"'
        self.checkout_metadata(b"*.md text filter=fixture\n", filter_command=command)
        self.real_git(self.root, "config", "filter.fixture.smudge", "git riseon-nonexistent-filter")
        with self.assertRaisesRegex(release.ReleaseError, "E_COMMAND"):
            release.release_command(self.args(dry_run=True))
        self.assertFalse(release.journal_path(self.root, NAME, "1.0.1").exists())
        self.assertEqual(release.current(self.root), self.base)
        self.assertFalse(self.tags)

    def test_autocrlf_resume_after_partial_metadata_write(self):
        self.checkout_metadata()
        self.failure_phase = "metadata"
        with self.assertRaises(release.ReleaseError):
            release.release_command(self.args())
        self.failure_phase = None
        self.assertEqual(release.release_command(self.args(resume=True))["servedState"], "SERVED_VERIFIED")
        self.assertFalse(self.real_git(self.root, "status", "--porcelain").stdout)
        self.assertEqual(self.real_git(self.root, "rev-list", "--count", self.base + "..HEAD").stdout.strip(), b"1")

    def test_resume_refuses_changed_checkout_policy_and_legacy_journal(self):
        self.checkout_metadata()
        self.failure_phase = "METADATA_WRITTEN"
        with self.assertRaises(release.ReleaseError):
            release.release_command(self.args())
        self.failure_phase = None
        self.real_git(self.root, "config", "core.autocrlf", "false")
        with self.assertRaisesRegex(release.ReleaseError, "E_RESUME"):
            release.release_command(self.args(resume=True))
        path = release.journal_path(self.root, NAME, "1.0.1")
        state = json.loads(path.read_bytes())
        state["schemaVersion"] = 1
        path.write_bytes(release.dump(state))
        with self.assertRaisesRegex(release.ReleaseError, "E_RESUME.*predates"):
            release.release_command(self.args(resume=True))
        self.assertEqual(release.current(self.root), self.base)
        self.assertFalse(self.tags)

    def test_autocrlf_resume_refuses_real_content_edit(self):
        self.checkout_metadata()
        self.failure_phase = "METADATA_WRITTEN"
        with self.assertRaises(release.ReleaseError):
            release.release_command(self.args())
        self.failure_phase = None
        path = self.root / "README.md"
        custom = path.read_bytes() + b"custom"
        path.write_bytes(custom)
        with self.assertRaisesRegex(release.ReleaseError, "E_METADATA_DIFF"):
            release.release_command(self.args(resume=True))
        self.assertEqual(path.read_bytes(), custom)
        self.assertEqual(release.current(self.root), self.base)
        self.assertFalse(self.tags)
        self.assertFalse(any(c[0] in ("commit", "tag", "push") for c in self.commands))

    def test_dry_run_does_not_change_head_index_files_or_journal(self):
        before = read_ref(self.root, "HEAD")
        result = release.release_command(self.args(dry_run=True))
        self.assertEqual(result["state"], "PLANNED")
        self.assertEqual(release.current(self.root), self.base)
        self.assertEqual(read_ref(self.root, "HEAD"), before)
        self.assertFalse(release.journal_path(self.root, NAME, "1.0.1").exists())
        self.assertFalse(self.real_git(self.root, "status", "--porcelain").stdout)
        self.assertFalse(any(c[0] in ("add", "commit", "tag", "push") for c in self.commands))

    def test_dirty_untracked_staged_and_tracked_refused(self):
        path = self.root / "Runtime/Fixture.cs"
        original = path.read_bytes()
        for kind in ("untracked", "modified", "staged"):
            with self.subTest(kind=kind):
                if kind == "untracked":
                    (self.root / "extra.txt").write_bytes(b"untracked")
                else:
                    path.write_bytes(original + b" ")
                    if kind == "staged":
                        self.real_git(self.root, "add", "--", "Runtime/Fixture.cs")
                with self.assertRaisesRegex(release.ReleaseError, "E_DIRTY_TREE"):
                    release.release_command(self.args(dry_run=True))
                if kind == "untracked":
                    (self.root / "extra.txt").unlink()
                else:
                    path.write_bytes(original)
                    self.real_git(self.root, "add", "--", "Runtime/Fixture.cs")

    def test_protected_branch_prepare_pr_then_checked_merge_sha(self):
        self.protected = True
        with self.assertRaisesRegex(release.ReleaseError, "E_BRANCH_POLICY"):
            release.release_command(self.args())
        result = release.release_command(self.args(prepare_pr=True))
        self.assertEqual(result["state"], "PREPARED_PR")
        self.assertFalse(self.tags)
        self.assertFalse(any(c[0] == "push" for c in self.commands))
        self.remote["refs/heads/main"] = release.current(self.root)
        result = release.release_command(self.args(merge_sha=release.current(self.root)))
        self.assertEqual(result["servedState"], "SERVED_VERIFIED")

    def test_resume_pending_index_does_not_repeat_push_or_commit(self):
        self.status = dict(self.status, indexState="NOT_INDEXED", servedState="NOT_SERVED")
        with self.assertRaisesRegex(release.ReleaseError, "E_RELEASE_PENDING"):
            release.release_command(self.args())
        before = list(self.commands)
        self.status.update(indexState="INDEXED", servedState="SERVED_VERIFIED")
        release.release_command(self.args(resume=True))
        self.assertFalse(any(c[0] in ("commit", "tag", "push") for c in self.commands[len(before):]))

    def test_failed_prepush_blocks_tag_and_both_pushes_including_resume(self):
        self.prepush_mock.side_effect = release.ReleaseError("E_PREPUSH_FAILED", "macos parity failed", 3)
        for resume in (False, True):
            with self.assertRaisesRegex(release.ReleaseError, "macos parity failed"):
                release.release_command(self.args(resume=resume))
            self.assertFalse(any(c[0] in ("tag", "push") for c in self.commands))

    def test_remote_tag_conflict_stops_without_force(self):
        self.failure_phase = "push-tag"
        with self.assertRaisesRegex(release.ReleaseError, "E_PUSH_TAG"):
            release.release_command(self.args())
        self.failure_phase = None
        self.remote["refs/tags/v1.0.1"] = "f" * 40
        with self.assertRaisesRegex(release.ReleaseError, "E_REMOTE_CONFLICT"):
            release.release_command(self.args(resume=True))

    def test_monorepo_prerelease(self):
        other = self.root / "mono"
        fixture(other, "Core")
        self.remote["refs/heads/main"] = release.current(other)
        release.release_command(self.args(root=other, version="1.0.1-preview.10"))
        self.assertIn("refs/tags/com.riseon.fixture/1.0.1-preview.10", self.tags)
        manifest = json.loads((other / "Core/package.json").read_bytes())
        self.assertEqual(manifest["repository"]["directory"], "Core")
        self.assertIn("/blob/com.riseon.fixture/1.0.1-preview.10/Core/", manifest["documentationUrl"])

    def test_first_release_commits_only_metadata_that_changed(self):
        write(self.root, {"CHANGELOG.md": b"## [Unreleased]\n\n- Initial public package.\n"})
        self.real_git(self.root, "add", "--", "CHANGELOG.md")
        self.real_git(self.root, "commit", "-m", "Initial package notes")
        self.base = release.current(self.root)
        self.remote["refs/heads/main"] = self.base
        files = read_ref(self.root, "HEAD")
        _, projected = release.prepare(files, REPO, NAME, "1.0.0", "2026-12-02")
        for path, data in projected.items():
            if path != "CHANGELOG.md":
                write(self.root, {path: data})
        self.real_git(self.root, "add", "--", "package.json", "README.md")
        if self.real_git(self.root, "diff", "--cached", "--quiet", check=False).returncode:
            self.real_git(self.root, "commit", "-m", "Ready metadata")
        self.base = release.current(self.root)
        self.remote["refs/heads/main"] = self.base
        release.release_command(self.args(version="1.0.0"))
        self.assertEqual(self.real_git(self.root, "diff", "--name-only", self.base, "HEAD").stdout.strip(), b"CHANGELOG.md")
        self.assertIn("refs/tags/v1.0.0", self.tags)

    def test_first_release_can_use_initialized_manifest_version(self):
        files = read_ref(self.root, "HEAD")
        files["CHANGELOG.md"] = b"## [Unreleased]\n\n- Initial public package.\n"
        _, changed = release.prepare(files, REPO, NAME, "1.0.0", "2026-12-02")
        self.assertIn(b"## [1.0.0] - 2026-12-02", changed["CHANGELOG.md"])
        with self.assertRaisesRegex(release.ReleaseError, "E_VERSION_EXISTS"):
            release.prepare(read_ref(self.root, "HEAD"), REPO, NAME, "1.0.0", "2026-12-02")
        with self.assertRaisesRegex(release.ReleaseError, "E_VERSION_EXISTS"):
            release.prepare(files, REPO, NAME, "0.9.0", "2026-12-02")

    def test_legacy_pending_and_missing_self_install(self):
        files = read_ref(self.root, "HEAD")
        files["CHANGELOG.md"] = "## [1.0.1] - Chưa phát hành\n\n- Sửa lỗi.\n".encode()
        _, changed = release.prepare(files, REPO, NAME, "1.0.1", "2026-12-02")
        self.assertIn(b"## [1.0.1] - 2026-12-02", changed["CHANGELOG.md"])
        files["README.md"] = b"No marker"
        with self.assertRaisesRegex(release.ReleaseError, "E_SELF_INSTALL"):
            release.prepare(files, REPO, NAME, "1.0.1", "2026-12-02")


# Each phase gets an isolated real Git fixture. Tags/pushes/GitHub stay fake.
def resume_case(phase):
    def test(self):
        self.failure_phase = phase
        with self.assertRaises((release.ReleaseError, PermissionError)):
            release.release_command(self.args())
        self.failure_phase = None
        result = release.release_command(self.args(resume=True))
        self.assertEqual(result["servedState"], "SERVED_VERIFIED")
        self.assertEqual(self.real_git(self.root, "rev-list", "--count", self.base + "..HEAD").stdout.strip(), b"1")
        self.assertEqual(len(self.tags), 1)
        self.assertEqual(self.remote["refs/tags/v1.0.1"], release.current(self.root))
    return test


for phase in ("metadata", "METADATA_WRITTEN", "commit", "COMMITTED", "tag", "TAGGED", "branch", "BRANCH_PUSHED", "push-tag", "TAG_PUSHED", "after-commit", "after-tag", "after-branch", "after-push-tag"):
    setattr(ReleaseFlowTests, "test_resume_after_" + phase, resume_case(phase))
