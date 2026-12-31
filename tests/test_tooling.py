import copy
import hashlib
import io
import gzip
import json
import os
from pathlib import Path, PurePosixPath
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch
import urllib.error
import urllib.parse

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from riseon.git_process import run_git
from riseon import bytes_format, config, semver
from riseon.sandbox import no_odin_errors
from riseon.validate import Registry, Report, read_archive, read_ref, read_worktree, validate_files


def encoded(value):
    return json.dumps(value, ensure_ascii=False).encode()


def good(folder=".", name="com.riseon.fixture", namespace="RiseOn.Fixture"):
    prefix = "" if folder == "." else folder + "/"
    tag = "v1.0.0" if folder == "." else name + "/1.0.0"
    base = "https://github.com/riseongamestudio/Fixture"
    manifest = {"name": name, "version": "1.0.0", "displayName": "Fixture", "description": "Offline fixture", "keywords": ["fixture"], "unity": "6000.7", "unityRelease": "0f1",
        "documentationUrl": base + "/blob/" + tag + "/" + urllib.parse.quote(prefix) + "README.md",
        "repository": {"type": "git", "url": base + ".git"}, "dependencies": {}}
    if folder != ".":
        manifest["repository"]["directory"] = folder
    asm = {"name": namespace, "rootNamespace": namespace, "references": [], "defineConstraints": ["ODIN_INSPECTOR_4_1"]}
    requirement = {"name": namespace + ".Requirements", "rootNamespace": namespace + ".Requirements", "references": [],
        "includePlatforms": ["Editor"], "excludePlatforms": [], "noEngineReferences": True, "autoReferenced": False, "defineConstraints": []}
    readme = "\n\n".join("## " + s + "\n\nFixture documentation." for s in ["Contents", "Requirements", "Installation", "Overview", "Quick start", "Components", "Change log", "License"])
    readme += '\nOdin Inspector\n<!-- riseon:self-install -->\n"' + name + '": "1.0.0"\n<!-- /riseon:self-install -->\n'
    readme += base + ".git" + ("?path=/" + urllib.parse.quote(folder) if folder != "." else "") + "\nfile:D:/path/to/Fixture\n[license](LICENSE.md)\n"
    files = {
        ".gitattributes": b"*.cs -text\n",
        "package.json": (json.dumps(manifest, indent=2, ensure_ascii=False) + "\n").encode(), "README.md": readme.encode(),
        "LICENSE.md": b"MIT License\nCopyright RiseOn Game Studio", "CHANGELOG.md": b"## [Unreleased]\n\n## [1.0.0] - 2026-12-02\n\n- Initial fixture.\n",
        "Runtime/" + namespace + ".asmdef": encoded(asm),
        "Runtime/Fixture.cs": bytes_format.canonical(b"namespace " + namespace.encode() + b" { public sealed class Fixture {} }"),
        "Editor/Requirements/" + namespace + ".Requirements.asmdef": encoded(requirement),
        "Editor/Requirements/OdinInspector.cs": bytes_format.canonical(("#if !ODIN_INSPECTOR_4_1\n#error " + namespace + " needs Odin Inspector.\n#endif").encode()),
    }
    dirs = {str(parent) for p in files for parent in PurePosixPath(p).parents if str(parent) != "."}
    for path in list(files) + sorted(dirs):
        files[path + ".meta"] = ("fileFormatVersion: 2\nguid: " + hashlib.md5((prefix + path).encode()).hexdigest() + "\n").encode()
    return {prefix + p: v for p, v in files.items()}


def codes(files, **kwargs):
    return {d.code for d in validate_files(files, repository="riseongamestudio/Fixture", **kwargs).diagnostics if d.severity == "error"}


def write(root, files):
    for rel, data in files.items():
        dest = Path(root) / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)


def tgz(members):
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w") as archive:
        for name, data in sorted(members.items()):
            member = tarfile.TarInfo(name)
            if data is None:
                member.type = tarfile.SYMTYPE
                member.linkname = "../../outside"
                archive.addfile(member)
            else:
                member.size = len(data)
                archive.addfile(member, io.BytesIO(data))
    return gzip.compress(stream.getvalue(), mtime=0)


class SemVerTests(unittest.TestCase):
    def test_numeric_and_official_precedence(self):
        versions = ["1.0.0-alpha", "1.0.0-alpha.1", "1.0.0-alpha.beta", "1.0.0-beta", "1.0.0-beta.2", "1.0.0-beta.11", "1.0.0-rc.1", "1.0.0"]
        self.assertEqual(sorted(reversed(versions), key=semver.parse), versions)
        self.assertLess(semver.parse("1.0.0-preview.9"), semver.parse("1.0.0-preview.10"))

    def test_numeric_prerelease_asset(self):
        self.assertEqual(semver.asset_identity("com.vendor-sdk-1.0.0-2.tgz"), ("com.vendor-sdk", "1.0.0-2"))
        self.assertEqual(semver.asset_identity("com.vendor-2d-1.0.0.tgz"), ("com.vendor-2d", "1.0.0"))

    def test_invalid(self):
        for value in ["01.0.0", "1.01.0", "1.0.0-01", "1.0.0-..", "1.0.0-preview..1", "1.0.0+build", "v1.0.0", "1.0", "1.0.0\n", "１.0.0", None]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                semver.parse(value)

    def test_assets(self):
        self.assertEqual(semver.asset_identity("com.riseon.utils-1.0.0-preview.10.tgz"), ("com.riseon.utils", "1.0.0-preview.10"))
        for value in ["a-01.0.0.tgz", "a-1.0.0-01.tgz", "a-1.0.0-preview..1.tgz", "a-1.0.0.zip"]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                semver.asset_identity(value)


class BytesTests(unittest.TestCase):
    def test_bytes_matrix(self):
        self.assertEqual(bytes_format.inspect(b"\xef\xbb\xbfhello\r\nworld"), [])
        for data in [b"hello", b"\xef\xbb\xbfhello\nworld", b"\xef\xbb\xbfhello\rworld", b"\xef\xbb\xbfhello\r\n", b"\xef\xbb\xbf\xff", b"\xef\xbb\xbfhello\r"]:
            with self.subTest(data=data):
                self.assertTrue(bytes_format.inspect(data))
        self.assertEqual(bytes_format.canonical(b"hello\nworld\n"), b"\xef\xbb\xbfhello\r\nworld")
        doubled = b"\xef\xbb\xbf\xef\xbb\xbfhello"
        self.assertEqual([issue.message for issue in bytes_format.inspect(doubled)], ["Unexpected second UTF-8 BOM"])
        self.assertEqual(bytes_format.canonical(doubled), b"\xef\xbb\xbfhello")
        invalid = [issue for issue in bytes_format.inspect(b"\xef\xbb\xbf\xff") if issue.message == "Invalid UTF-8"]
        self.assertEqual(invalid[0].offset, 3)

    def test_harness_format_and_bundle_pairing(self):
        import re
        root = Path(__file__).resolve().parents[1]
        def canonical(path):
            return path.relative_to(root).as_posix()
        paths = sorted((root / "tools/riseon").glob("*.py"), key=canonical) + sorted((root / "sandbox").rglob("*.cs"), key=canonical) + [root / "sandbox/sandbox.json", root / "tools/riseon/requirements.txt"]
        paths = paths[:-2] + sorted((p for p in (root / "tools/analyzers").rglob("*") if p.is_file()), key=lambda p: p.as_posix()) + [root / "tools/hiddendesk" / name for name in ("UnityLifetime.cs", "hiddendesk.cs", "hiddendesk.ps1")] + [root / "tools/unity.py", root / "tools/riseon.py"] + paths[-2:]
        index = next(i for i, path in enumerate(paths) if path.name == "UnityLifetime.cs")
        paths[index:index] = [root / "tools/rename" / name for name in ("artifacts.py", "build_generators.py", "mapping.json", "rename.py")]
        digest = hashlib.sha256()
        for path in paths:
            digest.update(path.relative_to(root).as_posix().encode() + b"\0" + path.read_bytes() + b"\0")
            if path.suffix == ".cs":
                self.assertEqual(bytes_format.inspect(path.read_bytes()), [])
        workflow = (root / ".github/workflows/pack-lint.yml").read_text(encoding="utf-8")
        self.assertIn("workflow/tooling content digest:", workflow)
        self.assertNotIn("TOOLING_DIGEST:", workflow)
        self.assertNotIn("pull_request_target", workflow)



class ValidatorTests(unittest.TestCase):
    def test_good_root_and_mono(self):
        self.assertEqual(codes(good(), release=True), set())
        self.assertEqual(codes(good("Core"), release=True), set())
        self.assertEqual(codes(good("Módulo space"), release=True), set())

    def test_gate_and_fake_requirements(self):
        path = "Runtime/RiseOn.Fixture.asmdef"
        for gate in [[], ["!ODIN_INSPECTOR_4_1"], ["ODIN_INSPECTOR_4_1 || OTHER"], ["ODIN_INSPECTOR_4_1", "!ODIN_INSPECTOR_4_1"]]:
            files = good()
            asm = json.loads(files[path]); asm["defineConstraints"] = gate; files[path] = encoded(asm)
            with self.subTest(gate=gate):
                self.assertIn("E_ODIN_GATE", codes(files))
        files = good(); asm = json.loads(files[path]); asm["defineConstraints"] = []; asm["rootNamespace"] = "ODIN_INSPECTOR_4_1"; files[path] = encoded(asm)
        self.assertIn("E_ODIN_GATE", codes(files))
        for key, value in [("defineConstraints", ["ODIN_INSPECTOR_4_1"]), ("references", ["UnityEngine"]), ("noEngineReferences", False), ("includePlatforms", []), ("autoReferenced", True), ("versionDefines", [{"define": "X"}])]:
            files = good(); req = "Editor/Requirements/RiseOn.Fixture.Requirements.asmdef"
            asm = json.loads(files[req]); asm[key] = value; files[req] = encoded(asm)
            with self.subTest(key=key):
                self.assertIn("E_REQUIREMENTS", codes(files))

    def test_fake_error(self):
        path = "Editor/Requirements/OdinInspector.cs"
        for source in ["// #if !ODIN_INSPECTOR_4_1\n// #error RiseOn.Fixture needs Odin Inspector\n// #endif", "#if !ODIN_INSPECTOR_4_1\n#if FALSE\n#error RiseOn.Fixture needs Odin Inspector\n#endif\n#endif", "#if !ODIN_INSPECTOR_4_1\n#error Other needs Odin Inspector\n#endif"]:
            files = good(); files[path] = bytes_format.canonical(source.encode())
            self.assertIn("E_REQUIREMENTS", codes(files))

    def test_metadata_and_docs(self):
        for key, value, code in [("documentationUrl", "WRONG", "E_DOC_URL"), ("repository", {}, "E_REPOSITORY"), ("description", "TODO", "E_METADATA"), ("version", "1.0.0-01", "E_VERSION"), ("dependencies", {"com.riseon.other": "latest"}, "E_DEP_VERSION")]:
            files = good(); m = json.loads(files["package.json"]); m[key] = value; files["package.json"] = encoded(m)
            with self.subTest(key=key):
                self.assertIn(code, codes(files))
        files = good(); files["README.md"] = files["README.md"].replace(b'"1.0.0"', b'"2.0.0"')
        self.assertIn("E_SELF_INSTALL", codes(files))
        files = good(); files["README.md"] += b"[missing](not-here.md)\n[anchor](#not-here)"
        self.assertIn("E_DOC_LINK", codes(files))

    def test_changelog_pending_and_dates(self):
        files = good(); files["CHANGELOG.md"] = b"## [Unreleased]\n\n- New API\n\n## [1.0.0] - 2026-12-02\n"
        self.assertNotIn("E_CHANGELOG", codes(files))
        self.assertIn("E_CHANGELOG", codes(files, release=True))
        files["CHANGELOG.md"] = "## [1.0.0] - Chưa phát hành\n\n- Mới".encode()
        self.assertNotIn("E_CHANGELOG", codes(files))
        self.assertIn("E_CHANGELOG", codes(files, release=True))
        files["CHANGELOG.md"] = b"## [1.0.0] - 2026-02-30\n"
        self.assertIn("E_CHANGELOG", codes(files, release=True))

    def test_meta_and_duplicates(self):
        files = good(); del files["Runtime/Fixture.cs.meta"]
        self.assertIn("E_META", codes(files))
        files = good(); files["Runtime/Fixture.cs.meta"] = files["README.md.meta"]
        self.assertIn("E_META", codes(files))
        files = good("Core") | good("Other", "com.riseon.other", "RiseOn.Other")
        self.assertEqual(codes(files), set())
        files["Other/Runtime/Fixture.cs.meta"] = files["Core/Runtime/Fixture.cs.meta"]
        self.assertIn("E_META", codes(files))

    def test_layout_config_and_json(self):
        files = {"Deep/" + key: value for key, value in good("Core").items()}
        self.assertIn("E_PACKAGE_LAYOUT", codes(files))
        files = good(); files["riseon-pack.json"] = encoded({"schemaVersion": 1, "repository": "riseongamestudio/Fixture", "packages": [{"name": "com.riseon.fixture", "path": ".", "namespace": "RiseOn.Fixture"}]})
        self.assertEqual(codes(files), set())
        files["riseon-pack.json"] = b'{"schemaVersion":1,"schemaVersion":1}'
        self.assertIn("E_CONFIG", codes(files))
        files["package.json"] = b'[]'
        self.assertIn("E_JSON", codes(files))

    def test_vendor_never_applies_studio_bytes(self):
        files = {"package.json": encoded({"name": "vendor.sdk", "version": "1.0.0"}), "Source.cs": b"class SDK {}\n"}
        self.assertEqual(codes(files, profile="vendor"), set())
        self.assertIn("E_CONFIG", codes(good(), profile="vendor"))

    def test_untrusted_json_types(self):
        for value in [None, 3, [], {}]:
            files = good(); m = json.loads(files["package.json"]); m["name"] = value; files["package.json"] = encoded(m)
            self.assertIn("E_METADATA", codes(files))
            path = "Runtime/RiseOn.Fixture.asmdef"; files = good(); m = json.loads(files[path]); m["name"] = value; files[path] = encoded(m)
            self.assertIn("E_ASMDEF", codes(files))

    def test_review_evidence_not_static_error(self):
        files = good(); files["Runtime/Fixture.cs"] = bytes_format.canonical(b"// [Obsolete(\"sample\")]\nnamespace RiseOn.Fixture { public class Fixture {} }")
        report = validate_files(files, repository="riseongamestudio/Fixture")
        self.assertEqual(report.exit_code, 0)
        self.assertTrue(any(x.code == "R_COMPAT" and x.severity == "review" for x in report.diagnostics))


class SourceTests(unittest.TestCase):
    def test_raw_git_worktree_archive_spaces_unicode(self):
        with tempfile.TemporaryDirectory(prefix="riseon space é ") as root:
            files = good(); write(root, files)
            run_git("init", "-q", root, check=True)
            run_git("-C", root, "-c", "core.autocrlf=true", "add", ".", check=True)
            run_git("-C", root, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qm", "fixture", check=True)
            self.assertEqual(read_worktree(root), files)
            self.assertEqual(read_ref(root, "HEAD"), files)
            with self.assertRaises(subprocess.CalledProcessError):
                read_ref(root, "$(echo untrusted)")
            raw = files["Runtime/Fixture.cs"]
            Path(root, "Runtime/Fixture.cs").write_bytes(raw.replace(b"\r\n", b"\n") + b"\n")
            self.assertIn("E_CS_FORMAT", codes(read_worktree(root)))
            self.assertEqual(codes(read_ref(root, "HEAD")), set())
            archive = Path(root, "fixture.tgz"); archive.write_bytes(tgz({"package/" + p: v for p, v in files.items()}))
            self.assertEqual(read_archive(archive), files)

    def test_archive_attacks_and_budget(self):
        cases = [b"corrupt", tgz({"outside/package.json": b"{}"}), tgz({"package/../../escape": b"x"}),
            tgz({"/package/package.json": b"{}"}), tgz({"package/link": None}), tgz({"package/a": b"x", "package/a/b": b"x"}),
            tgz({"package/secret.pass": b"do not read"}), tgz({"package/no-manifest": b"x"})]
        with tempfile.TemporaryDirectory() as root:
            path = Path(root, "fixture.tgz")
            for data in cases:
                path.write_bytes(data)
                with self.subTest(size=len(data)), self.assertRaises((ValueError, OSError, tarfile.TarError)):
                    read_archive(path)
            path.write_bytes(tgz({"package/package.json": b"{}"}))
            with patch.object(config, "MAX_ARCHIVE_FILE_BYTES", 1), self.assertRaises(ValueError):
                read_archive(path)

    def test_annotation_escaping(self):
        report = Report("fixture"); report.add("E_JSON", "a,b:cs", "bad\n::warning::injected", byte_offset=2)
        self.assertIn("file=a%2Cb%3Acs", report.annotations())
        self.assertIn("bad%0A::warning::injected", report.annotations())


class DependencyTests(unittest.TestCase):
    def test_exact_closure_cycle(self):
        calls = []
        def fetch(url):
            name = url.rsplit("/", 1)[-1]; calls.append(name)
            return {"name": name, "versions": {"1.0.0": {"name": name, "version": "1.0.0", "dependencies": {"com.riseon.child": "1.0.0"}}}}
        report = Report("fixture")
        Registry(fetch=fetch, sleep=lambda _: None).check({"com.riseon.parent": "1.0.0"}, report, "package.json")
        self.assertEqual(report.exit_code, 0)
        self.assertEqual(calls, ["com.riseon.parent", "com.riseon.child"])

    def test_http_failures(self):
        for status in [403, 404, 429, 500, 503]:
            def fetch(url):
                raise urllib.error.HTTPError(url, status, "fixture", {}, None)
            report = Report("fixture")
            Registry(fetch=fetch, sleep=lambda _: None).check({"com.riseon.missing": "1.0.0"}, report, "package.json")
            with self.subTest(status=status):
                self.assertEqual(report.diagnostics[0].code, "E_DEP_MISSING" if status == 404 else "E_DEP_FETCH")
                self.assertEqual(report.exit_code, 3 if status == 404 else 5)

    def test_timeout_missing_schema(self):
        for fetch in [lambda url: {}, lambda url: (_ for _ in ()).throw(TimeoutError())]:
            report = Report("fixture"); Registry(fetch=fetch, sleep=lambda _: None).check({"com.riseon.fixture": "1.0.0"}, report, "package.json")
            self.assertEqual(report.exit_code, 5)

    def test_longest_scope(self):
        self.assertEqual(config.registry_for("com.google.firebase.app"), "https://upm.riseongamestudio.com")
        self.assertEqual(config.registry_for("com.google.ads.mobile"), "https://package.openupm.com")


class SandboxTests(unittest.TestCase):
    def test_no_odin_only_expected_errors(self):
        line = "LocalPackages/com.riseon.fixture/Editor/Requirements/OdinInspector.cs(2,8): error CS1029: #error: 'RiseOn.Fixture needs Odin Inspector.'"
        self.assertTrue(no_odin_errors(line, [{"namespace": "RiseOn.Fixture", "paths": ["LocalPackages/com.riseon.fixture/Editor/Requirements/OdinInspector.cs"]}], Path.cwd())[0])
        self.assertFalse(no_odin_errors(line + "\nfoo.cs(1,1): error CS0246: Missing type", [{"namespace": "RiseOn.Fixture", "paths": ["LocalPackages/com.riseon.fixture/Editor/Requirements/OdinInspector.cs"]}], Path.cwd())[0])
        self.assertFalse(no_odin_errors("", ["RiseOn.Fixture"], Path.cwd())[0])
        self.assertFalse(no_odin_errors(line, [{"namespace": "RiseOn.Other", "paths": []}], Path.cwd())[0])


if __name__ == "__main__":
    unittest.main()
