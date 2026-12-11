"""A runner can see a stale Pages packument after another region verified it."""
import io
import unittest
from unittest.mock import patch
import urllib.error

from test_tooling import Registry, Report
from riseon import release

NAME='com.riseon.serializables'
URL='https://upm.riseongamestudio.com/'+NAME

def document(present):
    return {'name':NAME,'versions':{'2.0.0':{'name':NAME,'version':'2.0.0','dependencies':{}}} if present else {}}


class RegistryFreshnessTests(unittest.TestCase):
    def test_old_edge_document_refreshes_once_and_updates_cache(self):
        calls=[]
        def fetch(url):
            calls.append(url)
            return document(url!=URL)
        registry=Registry(fetch=fetch, sleep=lambda _: None);report=Report('fixture')
        registry.check({NAME:'2.0.0'},report,'package.json')
        self.assertEqual(report.diagnostics,[])
        self.assertEqual(calls[0],URL)
        self.assertTrue(calls[1].startswith(URL+'?riseon-refresh='))
        self.assertEqual(registry.lookup(NAME,'2.0.0')['version'],'2.0.0')
        self.assertEqual(len(calls),2)

    def test_still_missing_is_an_error_after_bounded_refreshes(self):
        with patch.object(Registry,'_fetch',return_value=document(False)) as fetch:
            report=Report('fixture');Registry(sleep=lambda _:None).check({NAME:'2.0.0'},report,'package.json')
        self.assertEqual(report.diagnostics[0].code,'E_DEP_MISSING')
        self.assertEqual(fetch.call_count,4)

    def test_cached_404_is_revalidated_but_api_failure_is_not_hidden(self):
        for status in (404,403,429,503):
            calls=[]
            def fetch(url):
                calls.append(url)
                if url==URL:raise urllib.error.HTTPError(url,status,'fixture',{},None)
                return document(True)
            report=Report('fixture');Registry(fetch=fetch, sleep=lambda _: None).check({NAME:'2.0.0'},report,'package.json')
            self.assertEqual(report.exit_code,0 if status==404 else 5)
            self.assertEqual(len(calls),2 if status==404 else 1)

    def test_multiple_stale_edges_recover_with_backoff_and_unique_requests(self):
        responses=iter([document(False),document(False),document(False),document(True)])
        calls=[];delays=[]
        def fetch(url):
            calls.append(url);return next(responses)
        registry=Registry(fetch=fetch,sleep=delays.append)
        self.assertEqual(registry.lookup(NAME,'2.0.0')['version'],'2.0.0')
        self.assertEqual(len(set(calls)),4)
        self.assertEqual(delays,[2,4])
        self.assertEqual(registry.lookup(NAME,'2.0.0')['version'],'2.0.0')
        self.assertEqual(len(calls),4)

    def test_refresh_api_failure_never_becomes_success_or_further_retries(self):
        for status in (403,429,503):
            calls=[]
            def fetch(url):
                calls.append(url)
                if len(calls)==1:return document(False)
                raise urllib.error.HTTPError(url,status,'fixture',{},None)
            with self.assertRaises(urllib.error.HTTPError):
                Registry(fetch=fetch,sleep=lambda _:None).lookup(NAME,'2.0.0')
            self.assertEqual(len(calls),2)

    def test_bad_refresh_schema_or_identity_stays_fatal(self):
        for bad in ({}, {'name':NAME,'versions':{'2.0.0':{'name':'com.riseon.other','version':'2.0.0'}}}):
            def fetch(url):return document(False) if url==URL else bad
            report=Report('fixture');Registry(fetch=fetch, sleep=lambda _: None).check({NAME:'2.0.0'},report,'package.json')
            self.assertEqual(report.exit_code,5)

    def test_http_fetch_revalidates_and_release_status_uses_same_lookup(self):
        with patch.object(release.Registry,'_fetch',side_effect=[document(False),document(True)]) as fetch:
            self.assertEqual(release.registry_version(NAME,'2.0.0')['version'],'2.0.0')
        self.assertEqual(fetch.call_count,2)
        response=io.BytesIO(b'{"name":"fixture","versions":{}}')
        with patch('riseon.validate.urllib.request.urlopen',return_value=response) as opened:
            Registry._fetch(URL)
        self.assertEqual(opened.call_args.args[0].get_header('Cache-control'),'no-cache')
