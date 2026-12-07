"""Offline consumer/deployment/doctor contract regressions; no remote writes."""
import io
import gzip
import json
import os
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch
import urllib.error

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import index
from tools.riseon import doctor

NAME = "com.riseon.fixture"
REPO = "riseongamestudio/Fixture"
SHA = "a" * 40
SITE = "https://registry.test"


def archive(name=NAME, version="1.0.0", entries=None):
    out = io.BytesIO()
    values = {"package/package.json":index.encoded({"name":name, "version":version, "dependencies":{}})} if entries is None else entries
    with tarfile.open(fileobj=out, mode="w") as tar:
        for path, data in sorted(values.items()):
            info = tarfile.TarInfo(path)
            if data is None:
                info.type, info.linkname, data = tarfile.SYMTYPE, "../outside", b""
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return gzip.compress(out.getvalue(), mtime=0)


def asset(version="1.0.0", identity=1, data=None, name=NAME):
    data = archive(name, version) if data is None else data
    return {"id":identity, "name":f"{name}-{version}.tgz", "state":"uploaded", "size":len(data),
            "browser_download_url":f"https://github.com/{REPO}/releases/download/v{version}/{name}-{version}.tgz",
            "digest":"sha256:" + index.hashes(data)["sha256"]}, data


class FakeHttp:
    def __init__(self, assets=(), release_flags=None):
        self.assets = [a for a, data in assets]
        self.data = {a["browser_download_url"]:data for a, data in assets}
        self.errors, self.calls = {}, []
        self.sleep = lambda delay: None
        self.flags = release_flags or {"draft":False, "prerelease":False}

    def get(self, url, **kwargs):
        self.calls.append(url)
        if url in self.errors:
            raise self.errors[url]
        if "/tags?" in url:
            return b"[]"
        if "/releases?" in url:
            return index.encoded([dict(self.flags, assets=self.assets)]) if url.endswith("&page=1") else b"[]"
        if url not in self.data:
            raise AssertionError("Unexpected GET " + url)
        value = self.data[url]
        return value if isinstance(value, bytes) else index.encoded(value)

    def object(self, url, **kwargs):
        return json.loads(self.get(url, **kwargs))


class FixtureBase:
    def setUp(self):
        root = os.environ.get("RISEON_TEST_ROOT")
        if root:
            Path(root).mkdir(parents=True, exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(prefix="index-", dir=root)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.site = self.root / "site"
        self.site.mkdir()
        self.sources = self.root / "sources.json"
        index.write_json(self.sources, {"schemaVersion":1, "sources":[{"repository":REPO, "kind":"riseon", "packages":{NAME:"."}}]})
        self.sequence = 0

    def build(self, http, bootstrap=True, source=None):
        self.sequence += 1
        stage = self.root / f"stage-{self.sequence}"
        result = index.build(source or self.site, stage, sources=self.sources, http=http, bootstrap=bootstrap)
        return result, stage

    def seed(self, versions=("2.0.0",)):
        values = [asset(v, n+1) for n,v in enumerate(versions)]
        http = FakeHttp(values)
        report, stage = self.build(http)
        index.record_deployment(stage, report["revision"], "https://github.com/test/run")
        return http, report, stage


class IndexTests(FixtureBase, unittest.TestCase):
    def test_mixed_assets_quarantine_and_valid_data(self):
        values = [asset(), asset("1.0.1", 2, b"broken"), asset("1.0.2", 3, archive(entries={"package/readme":b"x"})), asset("1.0.3", 4), asset("1.0.4",5)]
        http = FakeHttp(values)
        http.errors[values[3][0]["browser_download_url"]] = index.IndexFailure("HTTP_404", "missing")
        http.assets[-1]["state"] = "starter"
        before = index.snapshot_files(self.site)
        report, stage = self.build(http)
        self.assertEqual(report["exitCode"], 8)
        self.assertEqual(report["added"], [NAME+"@1.0.0"])
        reasons = {q["reason"] for q in report["issues"]}
        self.assertEqual(reasons, {"E_ARCHIVE", "HTTP_404", "ASSET_PENDING"})
        self.assertEqual(index.snapshot_files(self.site), before)
        quarantine = json.loads((stage/"-/quarantine.json").read_bytes())
        self.assertFalse(quarantine["2"]["retryable"])
        self.assertTrue(quarantine["4"]["retryable"])
        for record in quarantine.values():
            self.assertIn("firstSeen", record)
            self.assertIn("lastChecked", record)

    def test_infrastructure_failures_never_stage(self):
        for status in (401,403,429,500,503):
            with self.subTest(status=status):
                first, second = asset(), asset("1.0.1",2)
                http = FakeHttp([first,second])
                http.errors[second[0]["browser_download_url"]] = index.IndexFailure(f"HTTP_{status}", "failed")
                before = index.snapshot_files(self.site)
                with self.assertRaises(index.IndexFailure):
                    self.build(http)
                self.assertEqual(index.snapshot_files(self.site), before)
                self.assertFalse((self.root/f"stage-{self.sequence}").exists())

    def test_truncated_download_stops_mixed_build_before_staging(self):
        first, second = asset(), asset("1.0.1", 2)
        http = FakeHttp([first, second])
        original_get = http.get
        before = index.snapshot_files(self.site)
        raw = b"HTTP/1.1 200 OK\r\nContent-Length: " + str(len(second[1])).encode() + b"\r\n\r\n" + second[1][:-5]
        def get(url, **kwargs):
            if url == second[0]["browser_download_url"]:
                response = HttpTests.response(raw)
                return index.Http(lambda request, timeout: response).get(url)
            return original_get(url, **kwargs)
        with patch.object(http, "get", side_effect=get):
            with self.assertRaisesRegex(index.IndexFailure, "E_TRANSPORT"):
                self.build(http)
        self.assertIn(first[0]["browser_download_url"], http.calls)
        self.assertEqual(index.snapshot_files(self.site), before)
        self.assertFalse((self.root / f"stage-{self.sequence}").exists())

    def test_api_404_is_fatal_not_asset_quarantine(self):
        http = FakeHttp([asset()])
        http.errors[f"https://api.github.com/repos/{REPO}/releases?per_page=100&page=1"] = index.IndexFailure("HTTP_404", "missing repo")
        with self.assertRaises(index.IndexFailure):
            self.build(http)

    def test_semver_prerelease_numeric_and_stable_policy(self):
        values = [asset(v,n+1) for n,v in enumerate(("1.0.0-preview.9", "1.0.0-preview.10"))]
        report, stage = self.build(FakeHttp(values, {"draft":False,"prerelease":True}))
        doc = json.loads((stage/NAME).read_bytes())
        self.assertEqual(doc["dist-tags"]["latest"], "1.0.0-preview.10")
        values += [asset("0.9.0",3)]
        report, stage = self.build(FakeHttp(values))
        self.assertEqual(json.loads((stage/NAME).read_bytes())["dist-tags"]["latest"], "0.9.0")

    def test_invalid_versions_never_indexed(self):
        values = [asset()] + [asset(v,n+2) for n,v in enumerate(("01.0.0","1.0.0-preview..1","1.0.0-01","1.0.0+build"))]
        report, stage = self.build(FakeHttp(values))
        self.assertEqual(len(report["issues"]), 4)
        self.assertEqual(set(json.loads((stage/NAME).read_bytes())["versions"]), {"1.0.0"})

    def test_draft_is_ignored_and_empty_bootstrap_blocked(self):
        with self.assertRaisesRegex(index.IndexFailure, "empty"):
            self.build(FakeHttp([asset()], {"draft":True,"prerelease":False}))
        with self.assertRaisesRegex(index.IndexFailure, "explicit"):
            self.build(FakeHttp([asset()]), bootstrap=False)

    def test_ownership_and_duplicate_collision_hard_stop(self):
        for values in ([asset(name="com.riseon.stolen")], [asset(),asset(identity=2)]):
            with self.subTest(values=len(values)), self.assertRaises(index.IndexFailure) as context:
                self.build(FakeHttp(values))
            self.assertIn(context.exception.code, ("E_OWNERSHIP","E_COLLISION"))
        config = json.loads(self.sources.read_bytes())
        config["sources"].append({"repository":"other/Repo", "kind":"mirror", "packages":{NAME:"."}})
        index.write_json(self.sources,config)
        with self.assertRaisesRegex(index.IndexFailure,"Duplicate owner"):
            self.build(FakeHttp())

    def test_archive_path_link_budget_and_wrong_identity(self):
        invalid = [archive(entries={"../evil":b"x"}), archive(entries={"package/link":None}), archive(name="other"), archive(entries={"package/package.json":b"{}"})]
        for data in invalid:
            with self.subTest(data=data[:8]):
                report, stage = self.build(FakeHttp([asset(),asset("1.0.1",2,data)]))
                self.assertTrue(report["partial"])
        with patch.object(index.config,"MAX_ARCHIVE_BYTES",1):
            with self.assertRaisesRegex(index.IndexFailure,"empty"):
                self.build(FakeHttp([asset()]))

    def test_permanent_quarantine_skips_fetch_but_stays_partial(self):
        values = [asset(),asset("1.0.1",2,b"bad")]
        report, stage = self.build(FakeHttp(values))
        http = FakeHttp(values)
        report2, stage2 = self.build(http,source=stage)
        self.assertTrue(report2["partial"])
        self.assertNotIn(values[1][0]["browser_download_url"],http.calls)
        self.assertEqual(report["revision"],report2["revision"])

    def test_pending_asset_retries_and_resolves(self):
        values = [asset(),asset("1.0.1",2)]
        http = FakeHttp(values)
        http.assets[1]["state"] = "starter"
        report, stage = self.build(http)
        http.assets[1]["state"] = "uploaded"
        report2, stage2 = self.build(http,source=stage)
        self.assertFalse(report2["partial"])
        self.assertIn("resolvedAt",json.loads((stage2/"-/quarantine.json").read_bytes())["2"])

    def test_backfill_retry_after_save_without_deploy(self):
        http, first, stage = self.seed()
        old_all = (stage/"-/all").read_bytes()
        a,data = asset("1.0.0",2)
        http.assets.append(a)
        http.data[a["browser_download_url"]] = data
        backfill, saved = self.build(http,source=stage)
        self.assertEqual(old_all,(saved/"-/all").read_bytes())
        self.assertNotEqual(first["revision"],backfill["revision"])
        self.assertTrue(backfill["deploy"])
        retry, retried = self.build(http,source=saved)
        self.assertEqual(retry["added"],[])
        self.assertTrue(retry["deploy"])
        self.assertEqual(retry["revision"],backfill["revision"])
        index.record_deployment(retried,retry["revision"],"https://github.com/test/success")
        done, deployed = self.build(http,source=retried)
        self.assertFalse(done["deploy"])
        with self.assertRaises(index.IndexFailure):
            index.record_deployment(deployed,"f"*64,"bad")

    def test_served_versions_skip_validation_with_or_without_ledger(self):
        for legacy in (False, True):
            with self.subTest(legacy=legacy):
                http, _, stage = self.seed(("1.0.0",))
                if legacy:
                    (stage/"-/assets.json").write_bytes(b"{}")
                before = (stage/NAME).read_bytes()
                # Even a replaced, oversized, incomplete or now corrupt old asset
                # cannot rewrite the immutable packument or trigger revalidation.
                http.assets[0].update(id=999, size=index.config.MAX_ARCHIVE_BYTES+1, state="starter", digest="sha256:changed")
                http.data[http.assets[0]["browser_download_url"]] = b"corrupt"
                with patch.object(index, "inspect_asset", side_effect=AssertionError("served asset validated")):
                    report, saved = self.build(http, source=stage)
                self.assertFalse(report["partial"])
                self.assertEqual(before, (saved/NAME).read_bytes())
                self.assertEqual(json.loads((stage/"-/assets.json").read_bytes()), json.loads((saved/"-/assets.json").read_bytes()))
                http.assets = []
                report, missing = self.build(http, source=saved)
                self.assertFalse(report["partial"])
                self.assertEqual(before, (missing/NAME).read_bytes())

    def test_served_quarantine_retires_once_but_new_corruption_stays_partial(self):
        http, _, stage = self.seed(("1.0.0",))
        (stage/"-/assets.json").write_bytes(b"{}")
        index.write_json(stage/"-/quarantine.json", {"1":dict(assetId=1, name=NAME, version="1.0.0", reason="E_ARCHIVE", retryable=False, attempts=1, firstSeen="old")})
        report, saved = self.build(http, source=stage)
        self.assertFalse(report["partial"])
        self.assertEqual(json.loads((saved/"-/quarantine.json").read_bytes())["1"]["resolution"], "SERVED_IMMUTABLE")
        again, unchanged = self.build(http, source=saved)
        self.assertEqual(report["revision"], again["revision"])
        bad, data = asset("1.0.1", 2, b"broken")
        http.assets.append(bad); http.data[bad["browser_download_url"]] = data
        partial, rejected = self.build(http, source=unchanged)
        self.assertTrue(partial["partial"])
        self.assertEqual(partial["issues"][0]["reason"], "E_ARCHIVE")
        self.assertEqual(partial["issues"][0]["version"], "1.0.1")

    def test_existing_latest_is_repaired_without_rewriting_versions(self):
        http,_,stage=self.seed(("1.0.0-preview.9","1.0.0-preview.10"))
        doc=json.loads((stage/NAME).read_bytes())
        previous=json.loads(json.dumps(doc["versions"]))
        doc["dist-tags"]["latest"]="1.0.0-preview.9"
        index.write_json(stage/NAME,doc)
        result,saved=self.build(http,source=stage)
        actual=json.loads((saved/NAME).read_bytes())
        self.assertEqual(actual["dist-tags"]["latest"],"1.0.0-preview.10")
        self.assertEqual(actual["versions"],previous)
        self.assertEqual(result["added"],[])

    def test_malformed_snapshot_state_and_foreign_dist_fail_closed(self):
        http,_,stage=self.seed(("1.0.0",))
        for path,value in (("-/assets.json",{NAME+"@1.0.0":"invalid"}),("-/quarantine.json",{"1":{"reason":"invalid"}})):
            before=(stage/path).read_bytes()
            index.write_json(stage/path,value)
            with self.assertRaises(index.IndexFailure):
                self.build(http,source=stage)
            (stage/path).write_bytes(before)
        doc=json.loads((stage/NAME).read_bytes())
        doc["versions"]["1.0.0"]["dist"]["tarball"]="https://github.com/foreign/Repo/releases/download/v1.0.0/asset.tgz"
        index.write_json(stage/NAME,doc)
        with self.assertRaisesRegex(index.IndexFailure,"E_OWNERSHIP"):
            self.build(http,source=stage)

    def test_staging_must_be_new_and_outside_source(self):
        for path in (self.site,self.site/"child",self.root):
            with self.assertRaises(index.IndexFailure):
                index.build(self.site,path,sources=self.sources,http=FakeHttp(),bootstrap=True)

    def test_cli_partial_returns_build_success_for_deferred_failure(self):
        report = self.root/"report.json"
        output = self.root/"output.txt"
        with patch.object(index,"http_client",return_value=FakeHttp([asset(),asset("1.0.1",2,b"bad")])), patch.dict(os.environ,{"GITHUB_OUTPUT":str(output)}), patch("sys.stdout",new=io.StringIO()):
            code = index.main([str(self.site),"--staging",str(self.root/"cli"),"--sources",str(self.sources),"--bootstrap","--report",str(report)])
        self.assertEqual(code,0)
        self.assertEqual(json.loads(report.read_bytes())["exitCode"],8)
        self.assertIn("partial=1",output.read_text(encoding="utf-8"))


class HttpTests(unittest.TestCase):
    @staticmethod
    def response(raw):
        import http.client
        class Socket:
            def makefile(self, *args):
                return io.BytesIO(raw)
        response = http.client.HTTPResponse(Socket())
        response.begin()
        return response

    def test_content_length_truncation_is_transport_failure(self):
        response = self.response(b"HTTP/1.1 200 OK\r\nContent-Length: 6\r\n\r\nabc")
        http = index.Http(lambda request, timeout: response)
        with self.assertRaisesRegex(index.IndexFailure, "E_TRANSPORT"):
            http.get("https://example.test/truncated")

    def test_complete_content_length_chunked_and_close_delimited_bodies(self):
        responses = [b"HTTP/1.1 200 OK\r\nContent-Length: 3\r\n\r\nabc",
                     b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n3\r\nabc\r\n0\r\n\r\n",
                     b"HTTP/1.1 200 OK\r\n\r\nabc"]
        for raw in responses:
            with self.subTest(raw=raw):
                response = self.response(raw)
                self.assertEqual(index.Http(lambda request, timeout: response).get("https://example.test"), b"abc")

    def test_status_retry_budgets_and_no_bodies_in_error(self):
        for status, attempts in ((404,1),(403,1),(429,3),(500,3),(503,3)):
            calls=[]
            def opener(request,timeout):
                calls.append(request)
                raise urllib.error.HTTPError(request.full_url,status,"secret response",{"Retry-After":"1"},None)
            sleeps=[]
            with patch.dict(os.environ,{"GH_TOKEN":"private-credential"}):
                with self.assertRaises(index.IndexFailure) as context:
                    index.Http(opener,sleeps.append).get("https://api.github.com/repos/test/releases",api=True)
            self.assertEqual(len(calls),attempts)
            self.assertTrue(all(s<=5 for s in sleeps))
            self.assertNotIn("secret response",str(context.exception))
            self.assertNotIn("private-credential",str(context.exception))

    def test_long_server_cooldown_is_not_shortened(self):
        calls=[]
        sleeps=[]
        def opener(request,timeout):
            calls.append(request)
            raise urllib.error.HTTPError(request.full_url,429,"limited",{"Retry-After":"100"},None)
        with self.assertRaisesRegex(index.IndexFailure,"HTTP_429"):
            index.Http(opener,sleeps.append).get("https://api.github.com/test",api=True)
        self.assertEqual(len(calls),1)
        self.assertEqual(sleeps,[])

    def test_truncated_http_body_is_infrastructure_failure(self):
        import http.client
        def opener(request,timeout):
            raise http.client.IncompleteRead(b"short",100)
        with self.assertRaisesRegex(index.IndexFailure,"E_TRANSPORT"):
            index.Http(opener).get("https://example.test")

    def test_timeout_bounded_reads_and_api_redirect(self):
        def timeout(request,timeout):
            raise TimeoutError()
        with self.assertRaisesRegex(index.IndexFailure,"E_TRANSPORT"):
            index.Http(timeout).get("https://example.test")
        with self.assertRaisesRegex(index.IndexFailure,"E_BUDGET"):
            index.Http(lambda request,timeout:io.BytesIO(b"1234")).get("https://example.test",limit=3)
        import urllib.request
        request=urllib.request.Request("https://api.github.com/repos/test",headers={"Authorization":"Bearer fake"})
        with self.assertRaisesRegex(index.IndexFailure,"E_REDIRECT"):
            index.NoApiRedirect().redirect_request(request,None,302,"found",{},"https://elsewhere.test")


class DoctorTests(FixtureBase, unittest.TestCase):
    def remote(self):
        http,report,stage=self.seed(("1.0.0",))
        prefix=f"https://api.github.com/repos/{REPO}/"
        http.data[prefix+"git/ref/tags/v1.0.0"]={"object":{"sha":SHA,"type":"commit"}}
        http.data[prefix+f"actions/workflows/release.yml/runs?head_sha={SHA}&per_page=100"]={"workflow_runs":[{"id":2,"head_sha":"b"*40,"head_branch":"v1.0.0","run_number":2},{"id":1,"head_sha":SHA,"head_branch":"v1.0.0","run_number":1,"run_attempt":1,"status":"completed","conclusion":"success"}]}
        http.data[prefix+"releases/tags/v1.0.0"]={"draft":False,"assets":http.assets}
        http.data[SITE+"/"+NAME]=json.loads((stage/NAME).read_bytes())
        http.data[SITE+"/-/revision.json"]={"revision":report["revision"]}
        return http,stage,prefix

    def diagnose(self,http,**kwargs):
        return doctor.diagnose(NAME,"1.0.0",sources=self.sources,site=SITE,http=http,**kwargs)

    def test_doctor_served_read_only_and_matching_sha_run(self):
        http,stage,prefix=self.remote()
        before=index.snapshot_files(stage)
        result=self.diagnose(http,snapshot=stage,expected_sha=SHA)
        self.assertEqual(result["state"],"SERVED_VERIFIED")
        self.assertEqual(result["run"]["id"],1)
        self.assertEqual(result["deployment"],"DEPLOYED")
        self.assertEqual(result["indexRequest"],"UNKNOWN")
        self.assertEqual(before,index.snapshot_files(stage))
        self.assertTrue(all(url.startswith("https://") for url in http.calls))

    def test_doctor_annotated_tag_and_expected_sha_conflict(self):
        http,_,prefix=self.remote()
        http.data[prefix+"git/ref/tags/v1.0.0"]={"object":{"sha":"c"*40,"type":"tag"}}
        http.data[prefix+"git/tags/"+"c"*40]={"object":{"sha":SHA,"type":"commit"}}
        self.assertEqual(self.diagnose(http)["commit"],SHA)
        with self.assertRaisesRegex(index.IndexFailure,"E_TAG_CONFLICT"):
            self.diagnose(http,expected_sha="d"*40)

    def test_doctor_missing_packument_pending_and_403_fatal(self):
        http,_,_=self.remote()
        for status in (404,403,429,500):
            http.errors[SITE+"/"+NAME]=index.IndexFailure(f"HTTP_{status}","denied")
            if status==404:
                self.assertEqual(self.diagnose(http)["state"],"ASSET_PUBLISHED_INDEX_PENDING")
            else:
                with self.assertRaises(index.IndexFailure):
                    self.diagnose(http)

    def test_doctor_replaced_asset_and_dist_hash_mismatch(self):
        http,_,prefix=self.remote()
        served=http.data[SITE+"/"+NAME]
        served["versions"]["1.0.0"]["dist"]["integrity"]="sha512-bad"
        with self.assertRaisesRegex(index.IndexFailure,"E_SERVED_DIGEST"):
            self.diagnose(http)
        http.data[prefix+"releases/tags/v1.0.0"]["assets"]=[]
        self.assertNotEqual(self.diagnose(http)["state"],"SERVED_VERIFIED")

    def test_doctor_client_longest_scope_and_conflict(self):
        manifest,_=self.client_project(direct=True)
        index.write_json(manifest,{"dependencies":{NAME:"1.0.0"},"scopedRegistries":[{"url":"https://other.test","scopes":["com"]},{"url":SITE,"scopes":["com.riseon"]}]})
        http,_,_=self.remote()
        self.assertEqual(self.diagnose(http,client_manifest=manifest)["state"],"SERVED_VERIFIED")
        value=json.loads(manifest.read_bytes())
        value["scopedRegistries"].append({"url":"https://collision.test","scopes":["com.riseon"]})
        index.write_json(manifest,value)
        result=self.diagnose(http,client_manifest=manifest)
        self.assertEqual(result["state"],"CLIENT_CONFIGURATION_REQUIRED")
        self.assertEqual(result["client"]["state"],"CLIENT_SCOPE_COLLISION")

    def client_project(self, direct=False):
        manifest=self.root/"manifest.json"
        consumer="com.riseon.consumer"
        index.write_json(manifest,{"dependencies":{NAME:"1.0.0"} if direct else {consumer:"1.0.0"},
                                   "scopedRegistries":[{"url":SITE,"scopes":["com.riseon"]}]})
        lock=self.root/"packages-lock.json"
        resolved={"version":"1.0.0","depth":0 if direct else 1,"source":"registry","url":SITE,"dependencies":{}}
        index.write_json(lock,{"dependencies":{NAME:resolved,consumer:{"version":"1.0.0","depth":0,
                         "source":"registry","url":SITE,"dependencies":{NAME:"1.0.0"}}}})
        return manifest,lock

    def test_doctor_client_indirect_dependency_resolved_in_lock(self):
        manifest,lock=self.client_project()
        before={p:p.read_bytes() for p in (manifest,lock)}
        http,_,_=self.remote()
        result=self.diagnose(http,client_manifest=manifest)
        self.assertEqual(result["state"],"SERVED_VERIFIED")
        self.assertEqual(result["exitCode"],0)
        self.assertIsNone(result["client"]["dependency"])
        self.assertEqual(result["client"]["resolution"]["state"],"CLIENT_RESOLUTION_VERIFIED")
        self.assertEqual(before,{p:p.read_bytes() for p in before})

    def test_doctor_client_direct_dependency_uses_resolved_version(self):
        manifest,lock=self.client_project(direct=True)
        value=json.loads(manifest.read_bytes())
        value["dependencies"][NAME]="0.9.0"
        index.write_json(manifest,value)
        http,_,_=self.remote()
        result=self.diagnose(http,client_manifest=manifest)
        self.assertEqual(result["state"],"SERVED_VERIFIED")
        self.assertEqual(result["client"]["dependency"],"0.9.0")
        self.assertEqual(result["client"]["resolution"]["version"],"1.0.0")

    def test_doctor_client_missing_lock_is_unverified_for_direct_and_indirect(self):
        for direct in (False,True):
            with self.subTest(direct=direct):
                manifest,lock=self.client_project(direct)
                lock.unlink()
                http,_,_=self.remote()
                result=self.diagnose(http,client_manifest=manifest)
                self.assertEqual(result["state"],"CLIENT_RESOLUTION_UNVERIFIED")
                self.assertEqual(result["exitCode"],6)
                self.assertEqual(result["client"]["state"],"CLIENT_SCOPE_OK")
                self.assertEqual(result["client"]["resolution"]["reason"],"LOCK_MISSING")
                self.assertFalse(lock.exists())

    def test_doctor_client_missing_lock_entry_or_fields_is_unverified(self):
        for field in (None,"version","source","url"):
            with self.subTest(field=field):
                manifest,lock=self.client_project()
                value=json.loads(lock.read_bytes())
                if field is None:
                    del value["dependencies"][NAME]
                else:
                    del value["dependencies"][NAME][field]
                index.write_json(lock,value)
                http,_,_=self.remote()
                result=self.diagnose(http,client_manifest=manifest)
                self.assertEqual(result["state"],"CLIENT_RESOLUTION_UNVERIFIED")
                self.assertEqual(result["exitCode"],6)

    def test_doctor_client_wrong_locked_version_source_or_registry(self):
        for field,value in (("version","2.0.0"),("source","git"),("source","local"),
                            ("source","embedded"),("url","https://other.test")):
            with self.subTest(field=field,value=value):
                manifest,lock=self.client_project()
                document=json.loads(lock.read_bytes())
                document["dependencies"][NAME][field]=value
                index.write_json(lock,document)
                http,_,_=self.remote()
                result=self.diagnose(http,client_manifest=manifest)
                self.assertEqual(result["state"],"CLIENT_CONFIGURATION_REQUIRED")
                self.assertEqual(result["exitCode"],3)
                self.assertEqual(result["client"]["resolution"]["state"],"CLIENT_RESOLUTION_WRONG")
                self.assertEqual(result["client"]["resolution"]["reason"],field.upper()+"_MISMATCH")

    def test_doctor_client_scope_errors_remain_errors_without_lock(self):
        for registries,state in (([],"CLIENT_SCOPE_MISSING"),
                ([{"url":"https://other.test","scopes":["com.riseon"]}],"CLIENT_SCOPE_WRONG"),
                ([{"url":SITE,"scopes":["com.riseon"]},{"url":"https://other.test","scopes":["com.riseon"]}],"CLIENT_SCOPE_COLLISION")):
            with self.subTest(state=state):
                manifest,lock=self.client_project()
                lock.unlink()
                index.write_json(manifest,{"scopedRegistries":registries})
                http,_,_=self.remote()
                result=self.diagnose(http,client_manifest=manifest)
                self.assertEqual(result["state"],"CLIENT_CONFIGURATION_REQUIRED")
                self.assertEqual(result["exitCode"],3)
                self.assertEqual(result["client"]["state"],state)

    def test_doctor_client_invalid_lock_is_not_missing_evidence(self):
        for value in ({}, {"dependencies":[]}, {"dependencies":{NAME:None}},
                      {"dependencies":{NAME:{"version":1,"source":"registry","url":SITE}}},
                      {"dependencies":{NAME:{"version":"1.0.0","source":None,"url":SITE}}},
                      {"dependencies":{NAME:{"version":"1.0.0","source":"registry","url":[]}}}):
            with self.subTest(value=value):
                manifest,lock=self.client_project()
                index.write_json(lock,value)
                http,_,_=self.remote()
                with self.assertRaisesRegex(index.IndexFailure,"E_CLIENT"):
                    self.diagnose(http,client_manifest=manifest)

    def test_doctor_deleted_tag_or_release_is_corruption_when_version_served(self):
        for endpoint in ("git/ref/tags/v1.0.0", "releases/tags/v1.0.0"):
            http,_,prefix=self.remote()
            http.errors[prefix+endpoint]=index.IndexFailure("HTTP_404","not found")
            result=self.diagnose(http)
            self.assertEqual(result["state"],"E_SERVED_SOURCE_MISSING")
            self.assertEqual(result["exitCode"],3)

    def test_doctor_receipt_missing_dispatch_and_unversioned_site(self):
        http,_,_=self.remote()
        receipt=self.root/"release-receipt.json"
        index.write_json(receipt,{"package":NAME,"version":"1.0.0","tag":"v1.0.0","commit":SHA,"indexState":"INDEX_NOT_REQUESTED"})
        result=self.diagnose(http,release_receipt=receipt)
        self.assertEqual(result["indexRequest"],"INDEX_NOT_REQUESTED")
        http.errors[SITE+"/-/revision.json"]=index.IndexFailure("HTTP_404","no marker")
        result=self.diagnose(http)
        self.assertEqual(result["state"],"SERVED_VERIFIED")
        self.assertEqual(result["deployment"],"REVISION_NOT_AVAILABLE")
        index.write_json(receipt,{"package":"other"})
        with self.assertRaisesRegex(index.IndexFailure,"E_RECEIPT"):
            self.diagnose(http,release_receipt=receipt)

    def test_doctor_pages_timeout_does_not_mark_served(self):
        http,_,_=self.remote()
        http.errors[SITE+"/-/revision.json"]=index.IndexFailure("E_TRANSPORT","timeout")
        with self.assertRaises(index.IndexFailure):
            self.diagnose(http)


if __name__ == "__main__":
    unittest.main()
