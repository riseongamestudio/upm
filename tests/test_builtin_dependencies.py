"""Engine-shipped UI/render packages need no network registry entry."""
import unittest

from riseon import config
from riseon.validate import Registry, Report


class BuiltinDependencyTests(unittest.TestCase):
    def test_ugui_shipped_version_is_verified_without_registry(self):
        def fetch(url):
            self.fail('Builtin unexpectedly fetched: '+url)
        report=Report('fixture')
        Registry(fetch=fetch, sleep=lambda _: None).check({'com.unity.ugui':'2.0.0'},report,'package.json')
        self.assertEqual(report.exit_code,0)
        self.assertEqual(config.UNITY_BUILTIN_PACKAGES['com.unity.ugui']['dependencies'],{
            'com.unity.modules.ui':'1.0.0','com.unity.modules.imgui':'1.0.0'})

    def test_urp_builtin_closure_checks_external_exact_versions(self):
        calls=[]
        def fetch(url):
            name=url.rsplit('/',1)[-1]; calls.append(name)
            versions={'com.unity.burst':'1.8.14','com.unity.mathematics':'1.3.2',
                      'com.unity.collections':'2.4.3','com.unity.searcher':'4.9.3'}
            version=versions[name]
            return {'name':name,'versions':{version:{'name':name,'version':version,'dependencies':{}}}}
        report=Report('fixture')
        Registry(fetch=fetch, sleep=lambda _: None).check({'com.unity.render-pipelines.universal':'17.3.0'},report,'package.json')
        self.assertEqual(report.diagnostics,[])
        self.assertEqual(set(calls),{'com.unity.burst','com.unity.mathematics','com.unity.collections','com.unity.searcher'})

    def test_nonbuiltin_version_is_not_exempted(self):
        for version in ('1.0.0','9.0.0'):
            calls=[]
            def fetch(url):
                calls.append(url)
                return {'name':'com.unity.ugui','versions':{}}
            report=Report('fixture')
            Registry(fetch=fetch, sleep=lambda _: None).check({'com.unity.ugui':version},report,'package.json')
            self.assertEqual(report.diagnostics[0].code,'E_DEP_MISSING')
            self.assertEqual(len(calls),1)

    def test_builtin_closure_cannot_hide_external_missing_dependency(self):
        def fetch(url):
            name=url.rsplit('/',1)[-1]
            return {'name':name,'versions':{}}
        report=Report('fixture')
        Registry(fetch=fetch, sleep=lambda _: None).check({'com.unity.render-pipelines.universal':'17.3.0'},report,'package.json')
        self.assertTrue(report.diagnostics)
        self.assertTrue(all(d.code=='E_DEP_MISSING' for d in report.diagnostics))

    def test_purchasing_ugui_minimum_resolves_to_engine_builtin(self):
        calls=[]
        def fetch(url):
            calls.append(url)
            name='com.unity.purchasing'
            return {'name':name,'versions':{'5.4.3':{'name':name,'version':'5.4.3',
                    'dependencies':{'com.unity.ugui':'1.0.0'}}}}
        report=Report('fixture')
        Registry(fetch=fetch, sleep=lambda _: None).check({'com.unity.purchasing':'5.4.3'},report,'package.json')
        self.assertEqual(report.diagnostics,[])
        self.assertEqual(len(calls),1)
