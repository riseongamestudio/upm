"""Release identity checks use effective Git URLs and bounded SSH config resolution."""
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

import test_release_init as flow

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from riseon import release


class OriginIdentityTests(unittest.TestCase):
    def verify(self, fetch, push=None, ssh=b"hostname github.com\nuser git\nport 22\n"):
        def git(root, *args, **kwargs):
            if args[0] == "config":
                self.assertEqual(args, ("config", "--get", "core.sshCommand"))
                return flow.completed(code=1)
            self.assertEqual(args[:2], ("remote", "get-url"))
            self.assertIn("--all", args)
            self.assertEqual(args[-1], "origin")
            return flow.completed(((push if push is not None else fetch) if "--push" in args else fetch).encode())
        with patch.object(release, "git", side_effect=git), patch.object(release.subprocess, "run", return_value=flow.completed(ssh)) as resolver:
            release.verify_origin(Path("."), flow.REPO)
        return resolver

    def test_https_needs_no_ssh(self):
        for suffix in ("", ".git"):
            self.assertFalse(self.verify("https://github.com/" + flow.REPO + suffix).called)
        self.assertFalse(self.verify("https://github.com:443/" + flow.REPO.upper() + ".git").called)

    def test_standard_scp_and_ssh_alias_keep_transport(self):
        for url in ("git@github.com:" + flow.REPO + ".git", "git@github-riseon:" + flow.REPO,
                    "github-riseon:" + flow.REPO + ".git", "ssh://git@github-riseon/" + flow.REPO + ".git",
                    "ssh://github-riseon/" + flow.REPO, "ssh://git@github.com:22/" + flow.REPO):
            with self.subTest(url=url):
                resolver = self.verify(url)
                resolver.assert_called_once()
                args, kwargs = resolver.call_args
                self.assertEqual(args[0][:2], ["ssh", "-G"])
                self.assertEqual(args[0][-2], "--")
                self.assertEqual(kwargs["timeout"], 10)
                self.assertNotIn("shell", kwargs)

    def test_explicit_ssh_port_and_user_reach_resolver(self):
        resolver = self.verify("ssh://git@github-riseon:443/" + flow.REPO + ".git",
                               ssh=b"hostname ssh.github.com\nuser git\nport 443\n")
        self.assertEqual(resolver.call_args.args[0], ["ssh", "-G", "-l", "git", "-p", "443", "--", "github-riseon"])

    def test_wrong_paths_transports_and_unsafe_hosts_stop(self):
        paths = ("other/Fixture", "riseongamestudio/Other", flow.REPO + "/extra", flow.REPO + "/",
                 "../Fixture", "riseongamestudio/..", "riseongamestudio/%46ixture", "/" + flow.REPO)
        urls = ["https://github.com/" + p for p in paths]
        urls += ["http://github.com/" + flow.REPO, "file:///" + flow.REPO, "ext::command",
                 "https://github.com.evil/" + flow.REPO, "https://github.com:444/" + flow.REPO,
                 "https://credential@github.com/" + flow.REPO, "https://github.com/" + flow.REPO + "?x=1",
                 "https://github.com/" + flow.REPO + "#main", "git@-unsafe:" + flow.REPO,
                 "ssh://git@-unsafe/" + flow.REPO, "ssh://git@github.com:0/" + flow.REPO,
                 "ssh://git@github.com:65536/" + flow.REPO, "ssh://git@github.com:bad/" + flow.REPO,
                 "ssh://git:password@github.com/" + flow.REPO, "git@github.com:" + flow.REPO + " bad"]
        for url in urls:
            with self.subTest(url=url), self.assertRaisesRegex(release.ReleaseError, "E_REPOSITORY.*fetch URL 1"):
                self.verify(url)

    def test_resolved_endpoint_user_port_and_incomplete_config_fail_closed(self):
        for fields in (b"hostname evil.example\nuser git\nport 22\n", b"hostname github.com\nuser root\nport 22\n",
                       b"hostname github.com\nuser git\nport 2222\n", b"hostname ssh.github.com\nuser git\nport 22\n",
                       b"hostname github.com\nuser git\n", b"", b"hostname github.com\nuser git\nport 22\nport 23\n",
                       b"hostname\nuser git\nport 22\n"):
            with self.subTest(fields=fields), self.assertRaisesRegex(release.ReleaseError, "E_REPOSITORY"):
                self.verify("git@github-riseon:" + flow.REPO, ssh=fields)

    def test_push_identity_and_every_push_url_checked(self):
        fetch = "https://github.com/" + flow.REPO
        self.verify(fetch, "git@github-riseon:" + flow.REPO + ".git")
        for push in ("https://github.com/other/Fixture", fetch + "\nhttps://github.com/other/Fixture"):
            with self.subTest(push=push), self.assertRaisesRegex(release.ReleaseError, "E_REPOSITORY.*push URL"):
                self.verify(fetch, push)
        with self.assertRaisesRegex(release.ReleaseError, "E_REPOSITORY.*fetch URL 2"):
            self.verify(fetch + "\nhttps://github.com/other/Fixture")

    def test_resolver_failure_timeout_and_private_output_are_not_exposed(self):
        private = b"PRIVATE_CONFIGURATION_AND_STDERR"
        for failure in (OSError("private path"), subprocess.TimeoutExpired(["ssh"], 10, output=private, stderr=private),
                        flow.completed(code=1, stdout=private, stderr=private)):
            with self.subTest(failure=type(failure).__name__):
                def git(root, *args, **kwargs):
                    return flow.completed(code=1) if args[0] == "config" else flow.completed(("git@github-riseon:" + flow.REPO).encode())
                with patch.object(release, "git", side_effect=git):
                    kwargs = {"side_effect": failure} if isinstance(failure, Exception) else {"return_value": failure}
                    with patch.object(release.subprocess, "run", **kwargs), self.assertRaisesRegex(release.ReleaseError, "E_REPOSITORY.*resolution failed") as caught:
                        release.verify_origin(Path("."), flow.REPO)
                self.assertNotIn("PRIVATE", str(caught.exception))
                self.assertNotIn("private path", str(caught.exception))

    def test_invalid_authority_diagnostic_does_not_echo_url_contents(self):
        with self.assertRaisesRegex(release.ReleaseError, "E_REPOSITORY.*invalid URL authority") as caught:
            self.verify("ssh://git@github.com:PRIVATE_PORT/" + flow.REPO)
        self.assertNotIn("PRIVATE_PORT", str(caught.exception))

    def test_custom_ssh_commands_are_not_mistaken_for_default_ssh_config(self):
        for key in ("GIT_SSH_COMMAND", "GIT_SSH"):
            with self.subTest(key=key), patch.dict(os.environ, {key: "private custom command"}):
                with self.assertRaisesRegex(release.ReleaseError, "E_REPOSITORY.*custom Git SSH command"):
                    self.verify("git@github-riseon:" + flow.REPO)

    def test_missing_origin_empty_or_invalid_effective_url_fails(self):
        for result in (flow.completed(code=2), flow.completed(), flow.completed(b"\xff"), flow.completed(b"\n")):
            with self.subTest(result=result), patch.object(release, "git", return_value=result):
                with self.assertRaisesRegex(release.ReleaseError, "E_REPOSITORY"):
                    release.verify_origin(Path("."), flow.REPO)


class EffectiveOriginTests(flow.TemporaryFixture):
    def setUp(self):
        super().setUp()
        # Ignore machine URL rewrites so these fixtures have deterministic transports.
        self.environment = patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"})
        self.environment.start()
        self.addCleanup(self.environment.stop)
        flow.fixture(self.root)
        # These tests inspect URL expansion only; no fetch/push transport is invoked.
        release.git(self.root, "config", "remote.origin.url", "https://github.com/" + flow.REPO)

    def verify(self, expected=None):
        local = self.root / ".git/config"
        before = local.read_bytes()
        with patch.object(release.subprocess, "run", wraps=subprocess.run) as commands:
            if expected:
                with self.assertRaisesRegex(release.ReleaseError, expected):
                    release.verify_origin(self.root, flow.REPO)
            else:
                release.verify_origin(self.root, flow.REPO)
        self.assertEqual(local.read_bytes(), before)
        self.assertTrue(all(c.args[0][0] == "git" and c.args[0][c.args[0].index("remote"):c.args[0].index("remote") + 2] == ["remote", "get-url"] for c in commands.call_args_list))

    def test_custom_core_ssh_command_fails_without_running_it(self):
        release.git(self.root, "config", "remote.origin.url", "git@github-riseon:" + flow.REPO)
        release.git(self.root, "config", "core.sshCommand", "must-not-run-private-command")
        before = (self.root / ".git/config").read_bytes()
        with self.assertRaisesRegex(release.ReleaseError, "E_REPOSITORY.*custom or unreadable Git SSH command"):
            release.verify_origin(self.root, flow.REPO)
        self.assertEqual((self.root / ".git/config").read_bytes(), before)

    def test_effective_fetch_rewrite(self):
        release.git(self.root, "config", "remote.origin.url", "riseon:Fixture.git")
        release.git(self.root, "config", "url.https://github.com/riseongamestudio/.insteadOf", "riseon:")
        self.verify()
        release.git(self.root, "config", "url.https://evil.example/.insteadOf", "riseon:Fixture")
        self.verify("E_REPOSITORY.*fetch URL")

    def test_effective_push_rewrite(self):
        release.git(self.root, "config", "url.https://github.com/other/.pushInsteadOf", "https://github.com/riseongamestudio/")
        self.verify("E_REPOSITORY.*push URL")

    def test_explicit_pushurl_overrides_push_rewrite(self):
        release.git(self.root, "config", "url.https://github.com/other/.pushInsteadOf", "https://github.com/riseongamestudio/")
        release.git(self.root, "config", "remote.origin.pushurl", "https://github.com/" + flow.REPO)
        self.verify()

    def test_every_pushurl_and_its_rewrite_are_checked(self):
        release.git(self.root, "config", "--add", "remote.origin.pushurl", "https://github.com/" + flow.REPO)
        release.git(self.root, "config", "--add", "remote.origin.pushurl", "push:Fixture.git")
        release.git(self.root, "config", "url.https://github.com/riseongamestudio/.insteadOf", "push:")
        self.verify()
        release.git(self.root, "config", "--unset", "url.https://github.com/riseongamestudio/.insteadOf")
        release.git(self.root, "config", "url.https://github.com/other/.insteadOf", "push:")
        self.verify("E_REPOSITORY.*push URL 2")
