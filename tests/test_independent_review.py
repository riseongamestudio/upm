"""Independent deployment acceptance tests; assert failures, never waive gates."""
import hashlib, json, pathlib, re, unittest, urllib.request
from unittest.mock import patch
import index
from test_index_doctor import FakeHttp, FixtureBase, NAME, REPO, SITE, SHA
import test_index_doctor as fixtures
from tools.riseon import doctor

NEW='riseongamestudio/RenamedFixture'
RID=123456

class IndependentRenameTests(FixtureBase, unittest.TestCase):
    def policy(self):
        value=json.loads(self.sources.read_bytes())
        value['sources'][0].update(repository=NEW, repositoryId=RID, repositoryAliases=[REPO])
        index.write_json(self.sources,value)

    def remote(self,http,current=NEW):
        response={'id':RID,'private':False,'full_name':current}
        http.data[f'https://api.github.com/repositories/{RID}']=response
        for name in (NEW,REPO):http.data[f'https://api.github.com/repos/{name}']=dict(response)
        return http

    def test_reused_old_name_denied_before_any_staging(self):
        http,_,seed=self.seed(('1.0.0',))
        self.policy();self.remote(http)
        http.data[f'https://api.github.com/repos/{REPO}']={'id':999999,'private':False,'full_name':REPO}
        with self.assertRaisesRegex(index.IndexFailure,'E_OWNERSHIP'):
            self.build(http,source=seed)
        self.assertFalse((self.root/f'stage-{self.sequence}').exists())

    def test_occupied_destination_denied_before_rename(self):
        http,_,seed=self.seed(('1.0.0',))
        self.policy();self.remote(http,current=REPO)
        http.data[f'https://api.github.com/repos/{NEW}']={'id':999999,'private':False,'full_name':NEW}
        with self.assertRaisesRegex(index.IndexFailure,'E_OWNERSHIP'):
            self.build(http,source=seed)

    def test_missing_historical_alias_is_not_treated_as_free_destination(self):
        http,_,seed=self.seed(('1.0.0',))
        self.policy();self.remote(http)
        http.errors[f'https://api.github.com/repos/{REPO}']=index.IndexFailure('HTTP_404','missing')
        with self.assertRaises(index.IndexFailure):self.build(http,source=seed)

    def test_free_destination_allowed_before_rename(self):
        http,_,seed=self.seed(('1.0.0',));before=index.snapshot_files(seed)
        self.policy();self.remote(http,current=REPO)
        http.errors[f'https://api.github.com/repos/{NEW}']=index.IndexFailure('HTTP_404','free')
        result,stage=self.build(http,source=seed)
        self.assertFalse(result['deploy']);self.assertEqual(before,index.snapshot_files(stage))

    def test_nonrenamed_source_has_no_new_identity_requests_or_byte_changes(self):
        http,_,seed=self.seed(('1.0.0','2.0.0'));before=index.snapshot_files(seed)
        http.calls.clear();result,stage=self.build(http,source=seed)
        self.assertFalse(result['deploy']);self.assertEqual(before,index.snapshot_files(stage))
        self.assertFalse(any('/repositories/' in call for call in http.calls))
        self.assertFalse(any(call.endswith('.tgz') for call in http.calls))

    def test_alias_tampered_public_bytes_fail_doctor(self):
        http,seed,prefix=fixtures.DoctorTests.remote(self)
        self.policy();self.remote(http)
        for url,value in list(http.data.items()):
            if url.startswith(prefix):http.data[url.replace(REPO,NEW)]=value
        for asset in http.assets:
            old=asset['browser_download_url'];new=old.replace(REPO,NEW)
            asset['browser_download_url']=new;http.data[new]=http.data[old]
            http.data[old]=b'corrupted old-name bytes'
        before=index.snapshot_files(seed)
        with self.assertRaisesRegex(index.IndexFailure,'E_SERVED_DIGEST'):
            doctor.diagnose(NAME,'1.0.0',sources=self.sources,site=SITE,http=http,expected_sha=SHA)
        self.assertEqual(before,index.snapshot_files(seed))

    def test_identity_outage_never_stages_or_enumerates(self):
        self.policy();http=FakeHttp()
        http.errors[f'https://api.github.com/repositories/{RID}']=index.IndexFailure('HTTP_403','denied')
        with self.assertRaisesRegex(index.IndexFailure,'HTTP_403'):self.build(http)
        self.assertEqual(len(http.calls),1)

class RedirectAndScopeTests(unittest.TestCase):
    def test_actual_tooling_workflow_digest_matches_selected_bytes(self):
        from tools.riseon.tooling_pin import fingerprint
        root=pathlib.Path(index.__file__).parent
        files={p.relative_to(root).as_posix():p.read_bytes() for p in root.rglob('*') if p.is_file()}
        for kind in ('lint','release'):
            with self.subTest(kind=kind):
                declared=re.search(rb'TOOLING_DIGEST: ([0-9a-f]{64})',files[f'.github/workflows/pack-{kind}.yml']).group(1).decode()
                self.assertEqual(declared,fingerprint(files,kind=='release'))

    def test_inspected_alias_301_is_identity_witness_without_second_request(self):
        for authenticated in (False,True):
            calls=[]
            def opener(request,timeout):
                calls.append(request)
                return index.NoApiRedirect().redirect_request(request,None,301,'moved',{},f'https://api.github.com/repositories/{RID}')
            with self.subTest(authenticated=authenticated),patch.dict('os.environ',{'GH_TOKEN':'test-only' if authenticated else ''}):
                result=index.Http(opener).object(f'https://api.github.com/repos/{REPO}',api=True,repository_id=RID)
            self.assertEqual(result,{'id':RID});self.assertEqual(len(calls),1)

    def test_alias_probe_rejects_unapproved_redirect_shapes(self):
        for status,target in ((302,f'https://api.github.com/repositories/{RID}'),(301,'https://api.github.com/repositories/999999'),(301,f'https://api.github.com/repositories/{RID}?x=1'),(301,f'https://api.github.com/repositories/{RID}#x'),(301,f'http://api.github.com/repositories/{RID}'),(301,f'https://api.github.com@foreign.test/repositories/{RID}'),(301,'https://foreign.test/x')):
            def opener(request,timeout):
                return index.NoApiRedirect().redirect_request(request,None,status,'moved',{},target)
            with self.subTest(status=status,target=target),self.assertRaisesRegex(index.IndexFailure,'E_REDIRECT'):
                index.Http(opener).object(f'https://api.github.com/repos/{REPO}',api=True,repository_id=RID)

    def test_alias_probe_capability_is_limited_to_exact_api_name_get(self):
        for url,api in ((f'https://github.com/repos/{REPO}',False),(f'https://api.github.com/repos/{REPO}/releases',True),(f'https://api.github.com/repos/{REPO}?x=1',True)):
            def opener(*args,**kwargs):raise AssertionError('invalid probe sent')
            with self.subTest(url=url),self.assertRaisesRegex(index.IndexFailure,'E_URL'):
                index.Http(opener).object(url,api=api,repository_id=RID)

    def test_unauthenticated_api_redirect_to_foreign_host_is_denied(self):
        request=urllib.request.Request('https://api.github.com/repos/old/Name')
        with self.assertRaisesRegex(index.IndexFailure,'E_REDIRECT'):
            index.NoApiRedirect().redirect_request(request,None,302,'moved',{},'https://foreign.test/payload')

    def test_authenticated_api_redirect_never_forwards_credentials(self):
        for target in ('https://api.github.com/repositories/123456','https://foreign.test/x','http://api.github.com/x'):
            with self.subTest(target=target):
                request=urllib.request.Request('https://api.github.com/repos/old/Name',headers={'Authorization':'Bearer test-only'})
                with self.assertRaisesRegex(index.IndexFailure,'E_REDIRECT'):
                    index.NoApiRedirect().redirect_request(request,None,301,'moved',{},target)

    def test_archive_owner_cannot_be_escaped_by_dot_segments(self):
        name=NAME+'-1.0.0.tgz'
        for middle in ('../../../intruder/Repo/releases/download/v1','%2e%2e/%2e%2e/%2e%2e/intruder/Repo/v1','v1/..'):
            with self.subTest(middle=middle),self.assertRaisesRegex(index.IndexFailure,'E_ASSET_URL'):
                index.asset_url(REPO,{'name':name,'browser_download_url':f'https://github.com/{REPO}/releases/download/{middle}/{name}'})

    def test_nonapi_archive_redirect_has_no_authorization(self):
        observed=[]
        class Response:
            headers={}
            def read(self,n):return b'x'
            def __enter__(self):return self
            def __exit__(self,*args):pass
        def opener(request,timeout):observed.append(request);return Response()
        with patch.dict('os.environ',{'GH_TOKEN':'test-only-credential'}):
            self.assertEqual(index.Http(opener).get('https://github.com/owner/Repo/releases/download/v1/file.tgz'),b'x')
        self.assertFalse(observed[0].has_header('Authorization'))

if __name__=='__main__':unittest.main()
