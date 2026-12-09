"""DNS sinkholes fail before Editor launch without network configuration IO."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from riseon.unity_preflight import HOSTS, check_dns, validate_addresses
from tooling_test_support import guard_user_wide_state


class UnityDnsTests(unittest.TestCase):
    def test_public_resolution_is_recorded_once(self):
        calls = []
        def resolve(host):
            calls.append(host)
            return ['34.107.172.168', '2600:1901:0:38d7::']
        self.assertEqual(check_dns(resolve), {HOSTS[0]: ['2600:1901:0:38d7::', '34.107.172.168']})
        self.assertEqual(calls, list(HOSTS))

    def test_every_sinkhole_variant_is_rejected_without_retry(self):
        for address in ['127.0.0.1', '127.2.3.4', '0.0.0.0', '::1', '::', '::ffff:127.0.0.1', '::ffff:0.0.0.0']:
            with self.subTest(address=address):
                calls = []
                def resolve(host):
                    calls.append(host)
                    return ['34.107.172.168', address]
                with self.assertRaisesRegex(ValueError, 'sinkhole.*Change DNS'):
                    check_dns(resolve)
                self.assertEqual(calls, [HOSTS[0]])

    def test_empty_and_timed_out_resolution_are_actionable(self):
        with self.assertRaisesRegex(ValueError, 'no addresses.*Change DNS'):
            validate_addresses(HOSTS[0], [])
        with patch('riseon.unity_preflight.subprocess.run', side_effect=subprocess.TimeoutExpired('resolver', 10)) as run:
            with self.assertRaisesRegex(ValueError, 'resolver TimeoutExpired.*Change DNS'):
                check_dns()
        self.assertEqual(run.call_count, 1)

    @unittest.skipIf(os.name == 'nt', 'POSIX launch boundary')
    def test_sinkhole_prevents_process_creation_and_leaves_receipt(self):
        from riseon.unity_process import run_unity
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with patch('riseon.unity_preflight.check_dns', side_effect=ValueError('sinkhole: Change DNS')), patch('riseon.unity_process.subprocess.Popen') as spawn:
                with self.assertRaisesRegex(ValueError, 'sinkhole'):
                    run_unity(root/'Unity', [], root/'unity.log', 15)
            spawn.assert_not_called()
            receipt = json.loads((root/'unity.log.process.json').read_bytes())
            self.assertNotIn('unityPid', receipt)
            self.assertIn('sinkhole', receipt['error'])

    @unittest.skipUnless(os.name == 'nt', 'Windows native preflight parity')
    def test_native_preflight_accepts_public_and_rejects_sinkholes(self):
        guard_user_wide_state(self)
        root = Path(__file__).resolve().parents[1]
        native = root/'tools/hiddendesk'
        fixture = root/'tests/fixtures/unity_preflight.cs'
        with tempfile.TemporaryDirectory() as temporary:
            script = Path(temporary)/'check.ps1'
            paths = ','.join("'"+str(p).replace("'", "''")+"'" for p in [native/'hiddendesk.cs', native/'UnityLifetime.cs', fixture])
            script.write_text("$ErrorActionPreference='Stop'\nAdd-Type -Path @("+paths+") -ReferencedAssemblies System.Web.Extensions\n[HiddenDesk.UnityPreflightProbe]::Verify()\n", encoding='utf-8-sig')
            result = subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass','-File',str(script)],capture_output=True,text=True,timeout=40)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertIn('DNS_PREFLIGHT_PASS',result.stdout)
