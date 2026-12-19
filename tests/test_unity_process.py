"""Execute the real Windows launcher against service/UPM lifetime fixtures."""
import ctypes
import concurrent.futures
from ctypes import wintypes
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

from tooling_test_support import guard_user_wide_state
from riseon.unity_process import run_unity
from riseon.file_identity import file_identity, physical_path


def short_path(path):
    function = ctypes.WinDLL("kernel32", use_last_error=True).GetShortPathNameW
    function.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
    function.restype = wintypes.DWORD
    buffer = ctypes.create_unicode_buffer(32768)
    if not function(str(path), buffer, len(buffer)):
        raise ctypes.WinError(ctypes.get_last_error())
    return Path(buffer.value)


class UnityBundleTests(unittest.TestCase):
    def test_fingerprint_requires_and_covers_native_launcher_sources(self):
        from riseon.tooling_pin import fingerprint
        from riseon.release import ReleaseError
        files = {name: b"fixture" for name in ("tools/riseon/cli.py", "tools/riseon/unity_process.py",
                 "sandbox/sandbox.json", "tools/riseon/requirements.txt", "pack_release.py",
                 "tools/unity.py", "tools/hiddendesk/UnityLifetime.cs", "tools/hiddendesk/hiddendesk.cs", "tools/hiddendesk/hiddendesk.ps1")}
        digest = fingerprint(files, True)
        for path in [p for p in files if p.startswith("tools/hiddendesk/")]:
            mutant = dict(files)
            mutant[path] += b"mutant"
            self.assertNotEqual(fingerprint(mutant, True), digest)
            del mutant[path]
            with self.assertRaises(ReleaseError):
                fingerprint(mutant, True)


@unittest.skipIf(os.name == "nt", "POSIX pipe and root lifetime")
class PosixUnityLifetimeTests(unittest.TestCase):
    def setUp(self):
        guard_user_wide_state(self)

    def test_shared_pipe_writer_does_not_hold_the_launcher_open(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            unity = root / "Unity"
            unity.write_text(f"#!{sys.executable}\nimport os,time\n"
                             "if os.fork()==0:\n time.sleep(4)\n os._exit(0)\n"
                             "print('fixture output',flush=True)\n")
            unity.chmod(0o755)
            started = time.monotonic()
            self.assertEqual(run_unity(unity, [], root / "unity.log", 2), 0)
            self.assertLess(time.monotonic() - started, 3)
            self.assertIn("fixture output", (root / "unity.log").read_text())

    def test_timeout_records_root_exit_and_keeps_log(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            unity = root / "Unity"
            unity.write_text(f"#!{sys.executable}\nimport time\nprint('before timeout',flush=True)\ntime.sleep(10)\n")
            unity.chmod(0o755)
            self.assertEqual(run_unity(unity, [], root / "unity.log", .2), 124)
            receipt = json.loads((root / "unity.log.process.json").read_text())
            self.assertLess(receipt["unityExitCode"], 0)
            self.assertEqual(receipt["termination"]["api"], "Popen.kill (root only)")

    def test_launcher_passes_the_scoped_assembly_updater_arguments(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "Assets").mkdir()
            (root / "Assets/Some Vendor.dll").touch()
            unity = root / "Unity"
            unity.write_text(f"#!{sys.executable}\nimport json,sys\nprint(json.dumps(sys.argv[1:]))\n"
                             "if '--skip-evidence' in sys.argv:\n"
                             "    print('Ignoring assembly Assets/Some Vendor.dll as requested by command line parameter.')\n")
            unity.chmod(0o755)
            log = root / "unity.log"
            arguments = ["-projectPath", str(root), "-quit"]
            self.assertEqual(run_unity(unity, arguments, log, 10), 126)
            receipt = json.loads((root / "unity.log.process.json").read_text())
            self.assertEqual(receipt["assemblyUpdaterProfile"]["missingSkippedFiles"], ["Assets/Some Vendor.dll"])
            arguments.append("--skip-evidence")
            self.assertEqual(run_unity(unity, arguments, log, 10), 0)
            self.assertEqual(json.loads(log.read_text().splitlines()[0]), [
                *arguments, "-disable-assembly-updater", "Some Vendor.dll", "-logFile", "-",
                "-upmLogFile", json.loads((root / "unity.log.process.json").read_text())["upmLog"]])


@unittest.skipUnless(os.name == "nt", "Windows launcher integration")
class UnityLifetimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory(prefix="unity-lifetime-")
        cls.addClassCleanup(cls.directory.cleanup)
        cls.root = Path(cls.directory.name)
        fixture = Path(__file__).parent / "fixtures/unity_process.cs"
        script = cls.root / "compile.ps1"
        script.write_text("$ErrorActionPreference='Stop'\nAdd-Type -Path '" + str(fixture).replace("'", "''") +
                          "' -OutputAssembly '" + str(cls.root / "Unity.exe").replace("'", "''") + "' -OutputType ConsoleApplication\n", encoding='utf-8-sig')
        result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(script)],
                                capture_output=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
        if result.returncode:
            raise RuntimeError(result.stdout + result.stderr)
        for name in ("UnityPackageManager", "Unity.Licensing.Client"):
            shutil.copyfile(cls.root / "Unity.exe", cls.root / (name + ".exe"))

    def setUp(self):
        guard_user_wide_state(self)
        self.case = self.root / self._testMethodName
        self.case.mkdir()
        # Runs even if run_unity or a preceding assertion fails. Only retained
        # handles whose image is one of this class's private fixtures are killed.
        self.addCleanup(self.reap_fixtures)

    def test_native_launcher_passes_the_scoped_assembly_updater_arguments(self):
        (self.case / "Assets").mkdir()
        (self.case / "Assets/Some Vendor.dll").touch()
        log = self.case / "unity.log"
        self.assertEqual(run_unity(self.root / "Unity.exe",
                                 ["-projectPath", str(self.case), "--print-args"], log, 15), 126)
        receipt = json.loads((self.case / "unity.log.process.json").read_text())
        self.assertEqual(receipt["assemblyUpdaterProfile"]["missingSkippedFiles"], ["Assets/Some Vendor.dll"])
        self.assertEqual(run_unity(self.root / "Unity.exe",
                                 ["-projectPath", str(self.case), "--print-args", "--skip-evidence"], log, 15), 0)
        lines = log.read_text(encoding="utf-8").splitlines()
        args = [line.removeprefix("FIXTURE_ARG ") for line in lines if line.startswith("FIXTURE_ARG ")]
        index = args.index("-disable-assembly-updater")
        self.assertEqual(args[index:index + 3], ["-disable-assembly-updater", "Some Vendor.dll", "-logFile"])

    def tearDown(self):
        result = self._outcome.result
        # pytest exposes the unittest outcome as a TestCaseFunction, while the
        # stdlib runner exposes a result with failures/errors collections.
        # Evidence dumping must work in both runners without masking the test.
        failures = getattr(result, 'failures', ())
        errors = getattr(result, 'errors', ())
        if any(test is self or getattr(test, 'test_case', None) is self for test, _ in [*failures, *errors]):
            for path in self.case.rglob('process.json'):
                print('FAILED_FIXTURE_EVIDENCE', path, path.read_text(encoding='utf-8'), file=sys.stderr)
            for path in self.case.rglob('run-*.jsonl'):
                entries = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]
                print('FAILED_FIXTURE_NATIVE', path, json.dumps([x for x in entries if x['data']['kind'] not in {'foreground', 'sample'}]), file=sys.stderr)
            for path in self.case.glob('launcher.log'):
                print('FAILED_FIXTURE_LAUNCHER', path.read_text(encoding='utf-8', errors='replace'), file=sys.stderr)

    def ordered_run(self, log, arguments, order):
        ready, release = log.with_suffix('.ready'), log.with_suffix('.release')
        expected_children = 2 if '--extra-upm' in arguments else 1
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(run_unity, self.root / 'Unity.exe', [*arguments,
                '--upm-order', order, '--upm-ready', str(ready), '--wait-file', str(release)], log, 15)
            try:
                # Match run_unity's existing startup allowance; the native Unity
                # deadline starts after PowerShell compiles the launcher.
                deadline = time.monotonic() + 15 + 60
                while True:
                    traces = list(log.parent.glob('unity-invocations/*/run-*.jsonl'))
                    observed = False
                    for trace in traces:
                        this_log, child_seen = False, set()
                        for line in trace.read_text(encoding='utf-8').splitlines():
                            try:
                                entry = json.loads(line)['data']
                            except json.JSONDecodeError:
                                continue  # The writer can be in the middle of its last line.
                            if entry['kind'] == 'unityLogs' and entry.get('requestedLog'):
                                this_log = file_identity(entry['requestedLog'], self.root) == file_identity(log, self.root)
                            if entry['kind'] == 'childStarted' and entry['name'] == 'UnityPackageManager.exe':
                                child_seen.add(entry['pid'])
                        observed = observed or (this_log and len(child_seen) >= expected_children)
                    if ready.exists() and observed:
                        break
                    if future.done():
                        self.fail('Fixture exited before the native observer retained its child: ' + str(future.result()))
                    self.assertLess(time.monotonic(), deadline, 'Native observer did not retain the ready child')
                    time.sleep(.02)
            finally:
                release.touch()
            return future.result(timeout=30)

    def reap_fixtures(self):
        from riseon.win_process import K, snapshot
        K.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE,wintypes.DWORD,wintypes.LPWSTR,ctypes.POINTER(wintypes.DWORD)]
        K.TerminateProcess.argtypes = [wintypes.HANDLE,wintypes.UINT]
        images = [self.root / (name + ".exe") for name in ("Unity", "UnityPackageManager", "Unity.Licensing.Client")]
        for item in snapshot():
            if item['name'].lower() not in {p.name.lower() for p in images}:
                continue
            handle = K.OpenProcess(0x101001, False, item['pid'])
            if not handle:
                continue
            try:
                image = ctypes.create_unicode_buffer(32768)
                size = wintypes.DWORD(len(image))
                if K.QueryFullProcessImageNameW(handle, 0, image, ctypes.byref(size)):
                    # Native file identity provides an independent cleanup safety
                    # check, including while testing broken normalization mutants.
                    if any(os.path.samefile(image.value, path) for path in images):
                        K.TerminateProcess(handle, 0)
                        self.assertEqual(K.WaitForSingleObject(handle, 5000), 0)
            finally:
                K.CloseHandle(handle)

    def clean_service(self, log):
        from riseon.win_process import K, times
        match = re.search(r"Unity.Licensing.Client_PID=(\d+)", log.read_text())
        self.assertIsNotNone(match, log.read_text())
        pid = int(match[1])
        handle = K.OpenProcess(0x101001, False, pid)
        self.assertTrue(handle, "Shared child was killed with the root job")
        self.addCleanup(K.CloseHandle, handle)
        # Keep the exact object, and verify its image before terminating the fixture.
        K.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE,wintypes.DWORD,wintypes.LPWSTR,ctypes.POINTER(wintypes.DWORD)]
        image = ctypes.create_unicode_buffer(32768)
        size = wintypes.DWORD(len(image))
        self.assertTrue(K.QueryFullProcessImageNameW(handle,0,image,ctypes.byref(size)))
        self.assertEqual(file_identity(image.value, self.root), file_identity(self.root / "Unity.Licensing.Client.exe", self.root))
        K.TerminateProcess.argtypes = [wintypes.HANDLE,wintypes.UINT]
        def terminate_fixture():
            K.TerminateProcess(handle, 0)
            K.WaitForSingleObject(handle, 5000)
        self.addCleanup(terminate_fixture)
        self.assertEqual(K.WaitForSingleObject(handle,0), 258)
        return pid, times(handle)[0]

    def assert_unlocked(self, path):
        from riseon.win_process import file_lockers
        result = file_lockers(path)
        self.assertEqual(result.get('error'), 0, (str(path), result))
        self.assertEqual(result.get('lockers'), [], (str(path), result))

    def test_long_paths_report_real_lockers_in_python_and_native_launcher(self):
        directory = tempfile.TemporaryDirectory(prefix='g_unityenv-long-rm-')
        self.addCleanup(directory.cleanup)
        folder = Path(directory.name)
        while len(str(folder)) < 320:
            folder /= 'Long directory component for Restart Manager'
        folder.mkdir(parents=True, exist_ok=True)
        log = folder / 'locked.log'
        log.write_text('fixture')
        if len(str(short_path(log))) >= 260:
            self.skipTest('Volume has no usable 8.3 alias for a path longer than Restart Manager MAX_PATH')
        child = subprocess.Popen([sys.executable, '-c',
            'import json,os,sys; f=open(sys.argv[1],"rb"); print(json.dumps({"pid":os.getpid()}),flush=True); sys.stdin.buffer.read(); f.close()', str(log)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW)
        def stop():
            if not child.stdin.closed:
                child.stdin.close()
            child.wait(timeout=10)
            child.stdout.close()
        self.addCleanup(stop)
        keeper_pid = json.loads(child.stdout.readline())['pid']
        # A Windows venv executable can be a redirector with a distinct PID.
        # Retain the process that actually opened the file, not its launcher.
        from riseon.win_process import K, file_lockers, times
        keeper = K.OpenProcess(0x101000, False, keeper_pid)
        self.assertTrue(keeper)
        self.addCleanup(K.CloseHandle, keeper)
        identity = (keeper_pid, times(keeper)[0])
        result = file_lockers(log)
        self.assertEqual(result.get('error'), 0, result)
        self.assertIn(identity, [(row['pid'], row['createdFileTime']) for row in result['lockers']], result)
        script = self.case / 'native-lockers.ps1'
        sources = Path(__file__).resolve().parents[1] / 'tools/hiddendesk'
        quote = lambda path: str(path).replace("'", "''")
        script.write_text("$ErrorActionPreference='Stop'\nAdd-Type -Path @('" + quote(sources / 'hiddendesk.cs') + "','" + quote(sources / 'UnityLifetime.cs') + "') -ReferencedAssemblies System.Web.Extensions\n"
            "$type=[HiddenDesk.Runner].Assembly.GetType('HiddenDesk.UnityLifetime')\n"
            "$result=$type.GetMethod('Lockers',[Reflection.BindingFlags]'NonPublic,Static').Invoke($null,@('" + quote(log) + "'))\n"
            "Write-Output ((New-Object System.Web.Script.Serialization.JavaScriptSerializer).Serialize($result))\n", encoding='utf-8-sig')
        native = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', str(script)],
            capture_output=True, text=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
        self.assertEqual(native.returncode, 0, native.stdout + native.stderr)
        result = json.loads(native.stdout)
        self.assertEqual(result.get('error'), 0, result)
        self.assertIn(identity, [(row['pid'], row['createdFileTime']) for row in result['lockers']], result)
        stop()
        self.assert_unlocked(log)

    def test_short_temp_preserves_lifetime_and_normalizes_native_paths(self):
        directory = tempfile.TemporaryDirectory(prefix="Long Windows alias regression ")
        self.addCleanup(directory.cleanup)
        long_root = Path(directory.name)
        short = short_path(long_root)
        if str(short).casefold() == str(long_root).casefold():
            self.skipTest("Volume does not generate 8.3 directory names (GetShortPathName returned the long name)")
        self.assertEqual(file_identity(short, self.root), file_identity(long_root, self.root))
        variant = str(short).swapcase().replace('\\', '/')
        self.assertEqual(file_identity(variant + '/not-created/tail.log', self.root),
                         file_identity(long_root / 'not-created/tail.log', self.root))
        self.assertEqual(file_identity(variant + '/NOT-CREATED/TAIL.LOG', self.root),
                         file_identity(long_root / 'not-created/tail.log', self.root))
        env = dict(os.environ, TEMP=str(short), TMP=str(short), TMPDIR=str(short), PYTHONDONTWRITEBYTECODE='1')
        env['PYTHONPATH'] = os.pathsep.join([str(Path(__file__).resolve().parents[1] / 'tools'), str(Path(__file__).resolve().parent), env.get('PYTHONPATH', '')])
        result = subprocess.run([sys.executable, '-c',
            'import os,tempfile,unittest; assert tempfile.gettempdir() == os.environ["TEMP"]; unittest.main(module=None)', '-v',
            'test_unity_process.UnityLifetimeTests.test_root_exit_preserves_service_reaps_upm_and_releases_logs',
            'test_unity_process.UnityLifetimeTests.test_launcher_death_preserves_shared_service_and_releases_physical_logs',
            'test_unity_process.UnityLifetimeTests.test_failure_still_reaps_private_fixture'],
            env=env, cwd=Path(__file__).parent, capture_output=True, text=True, timeout=90,
            creationflags=subprocess.CREATE_NO_WINDOW)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        # Exercise the public native entry point directly, bypassing Python's
        # normalization. Both executable and not-yet-created alias use 8.3 TEMP.
        shutil.copyfile(self.root / 'Unity.exe', long_root / 'Unity.exe')
        script = Path(__file__).resolve().parents[1] / 'tools/hiddendesk/hiddendesk.ps1'
        command = ['powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', str(script),
            '-Exe', variant + '/Unity.exe', '-Args', '-logFile "' + variant + '/native.log"',
            '-WorkDir', variant, '-LogDir', variant, '-TimeoutSec', '10', '-RootOnly']
        result = subprocess.run(command, env=env, capture_output=True, text=True, timeout=30,
                                creationflags=subprocess.CREATE_NO_WINDOW)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        events = [json.loads(line)['data'] for line in next(long_root.glob('run-*.jsonl')).read_text().splitlines()]
        start = next(x for x in events if x['kind'] == 'start')
        logs = next(x for x in events if x['kind'] == 'unityLogs')
        self.assertEqual(start['exe'], str(physical_path(long_root / 'Unity.exe', self.root)))
        self.assertEqual(logs['requestedLog'], str(physical_path(long_root / 'native.log', self.root)))
        # Native keys must also agree for case/separator variants and missing tails.
        check = long_root / 'identity.ps1'
        sources = [script.with_name(name) for name in ('hiddendesk.cs', 'UnityLifetime.cs')]
        check.write_text("$ErrorActionPreference='Stop'\nAdd-Type -Path @('" + "','".join(map(str, sources)) + "') -ReferencedAssemblies System.Web.Extensions\n"
            "if ([HiddenDesk.PathIdentity]::Key('" + variant.replace("'", "''") + "/missing/tail') -cne [HiddenDesk.PathIdentity]::Key('" + str(long_root / 'missing/tail').replace("'", "''") + "')) { exit 19 }\n", encoding='utf-8-sig')
        result = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', str(check)],
            capture_output=True, text=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_failure_still_reaps_private_fixture(self):
        outer = self
        class FailingCase(UnityLifetimeTests):
            def tearDown(inner):
                pass  # This failure is intentional and checked by the outer test.
            def runTest(inner):
                log = inner.case / 'unity.log'
                outer.assertEqual(run_unity(inner.root / 'Unity.exe', ['--children'], log, 15), 0)
                inner.fail('intentional assertion after spawning the service')
        case = FailingCase('runTest')
        result = unittest.TestResult()
        case.run(result)
        self.assertEqual(len(result.failures), 1)
        self.assertEqual(result.errors, [])
        self.assertIn('intentional assertion', result.failures[0][1])
        from riseon.win_process import file_lockers
        for name in ('Unity', 'UnityPackageManager', 'Unity.Licensing.Client'):
            self.assertEqual(file_lockers(self.root / (name + '.exe'))['lockers'], [])

    def test_root_exit_preserves_service_reaps_upm_and_releases_logs(self):
        from riseon.win_process import file_lockers
        log = self.case / "unity.log"
        self.assertEqual(run_unity(self.root / "Unity.exe", ["--children"], log, 15), 0)
        pid, _ = self.clean_service(log)
        receipt = json.loads(log.with_suffix(".log.process.json").read_text())
        self.assert_unlocked(receipt["log"])
        self.assert_unlocked(log)
        self.assert_unlocked(Path(receipt["receipt"]).parent / "launcher.stdout.log")
        self.assertIn("FIXTURE_UNITY_OUTPUT", log.read_text())
        events = [json.loads(x)["data"] for x in Path(receipt["hiddenLog"]).read_text().splitlines()]
        stopped = [x for x in events if x["kind"] == "childStopped" and x["name"] == "UnityPackageManager.exe"]
        self.assertEqual(len(stopped), 1)
        self.assertFalse(any(x["kind"] == "terminationRequested" and x.get("pid") == pid for x in events))
        # The physical log can be renamed while the inherited-pipe writer is alive.
        canonical = Path(receipt["log"])
        canonical.rename(canonical.with_suffix(".moved"))

    def test_timeout_preserves_service_and_records_the_termination_actor(self):
        log = self.case / "unity.log"
        self.assertEqual(run_unity(self.root / "Unity.exe", ["--children", "--life", "20000"], log, 3), 124)
        self.clean_service(log)
        receipt = json.loads(log.with_suffix(".log.process.json").read_text())
        events = [json.loads(x)["data"] for x in Path(receipt["hiddenLog"]).read_text().splitlines()]
        self.assertTrue(any(x["kind"] == "terminationRequested" and x.get("reason") == "timeout" and x.get("actorPid") for x in events))

    def test_upm_failure_cannot_be_hidden_by_editor_exit_zero(self):
        log = self.case / "unity.log"
        self.assertEqual(run_unity(self.root / "Unity.exe", ["--children", "--life", "1500", "--upm-life", "200", "--upm-exit", "37"], log, 15), 126)
        self.clean_service(log)
        receipt = json.loads(log.with_suffix(".log.process.json").read_text())
        self.assertEqual(receipt["unityExitCode"], 0)
        self.assertIn('"kind":"processHealthFailure"', Path(receipt["hiddenLog"]).read_text())

    def test_repeated_invocations_keep_distinct_log_and_upm_evidence(self):
        log = self.case / "unity.log"
        receipts = []
        for code in (0, 7):
            self.assertEqual(run_unity(self.root / "Unity.exe", ["--exit", str(code)], log, 15), code)
            receipts.append(json.loads(log.with_suffix(".log.process.json").read_text()))
        for key in ("log", "upmLog", "receipt", "hiddenLog"):
            self.assertNotEqual(receipts[0][key], receipts[1][key])
        self.assertTrue(Path(receipts[0]["log"]).is_file())

    def test_spawn_failure_has_a_receipt_and_does_not_accept_a_stale_log(self):
        log = self.case / "unity.log"
        log.write_text("stale output")
        self.assertEqual(run_unity(self.root / "missing/Unity.exe", [], log, 15), 125)
        receipt = json.loads(log.with_suffix(".log.process.json").read_text())
        self.assertNotIn("unityPid", receipt)
        self.assertEqual(receipt["exitCode"], 125)

    def test_additional_log_switches_are_rejected(self):
        for flag in ("-logFile", "-upmLogFile", "-LOGFILE"):
            with self.assertRaises(ValueError):
                run_unity(self.root / "Unity.exe", [flag, "bad"], self.case / "unity.log", 1)

    def test_exit_127_and_file_error_capture_timestamp_and_directory_acl(self):
        for name, arguments, expected in (("exit127", ["--exit", "127"], 127),
                                           ("open-error", ["--file-error"], 126)):
            log = self.case / (name + ".log")
            self.assertEqual(run_unity(self.root / "Unity.exe", arguments, log, 15), expected)
            receipt = json.loads(log.with_suffix(".log.process.json").read_text())
            events = [json.loads(line)["data"] for line in Path(receipt["hiddenLog"]).read_text().splitlines()]
            error = next(x for x in events if x["kind"] == "unityLogError")
            self.assertTrue(error["capturedUtc"].endswith("Z"))
            self.assertIn("lockers", error["lockers"])
            self.assertTrue(error["directories"])
            self.assertTrue(all(x.get("acl") for x in error["directories"]))

    def test_editor_zero_cannot_hide_ipc_loss_even_without_an_abnormal_exit_status(self):
        self.assertEqual(run_unity(self.root / "Unity.exe", ["--ipc-error"], self.case / "unity.log", 15), 126)

    def test_child_output_is_drained_during_root_exit_cleanup(self):
        log = self.case / "unity.log"
        self.assertEqual(run_unity(self.root / "Unity.exe", ["--children", "--upm-flood"], log, 15), 0)
        self.clean_service(log)
        self.assertIn("CHILD_OUTPUT_DRAINED", log.read_text())

    def test_status_one_requires_shutdown_acknowledgement_and_no_ipc_loss(self):
        for label, extra, expected in (("normal", ["--server-shutdown"], 0), ("unacknowledged", [], 126),
                                       ("lost-ipc", ["--server-shutdown", "--ipc-error"], 126)):
            with self.subTest(label=label):
                log = self.case / (label + ".log")
                code = self.ordered_run(log, ["--children", "--life", "0", "--upm-life", "0", "--upm-exit", "1", *extra], 'early')
                self.clean_service(log)
                self.assertEqual(code, expected)

    def test_status_100_requires_native_parent_loss_or_acknowledged_shutdown(self):
        for label, extra, expected in (
                ("early", [], 126),
                ("late", [], 0),
                ("early-ack", ["--server-shutdown"], 0),
                ("early-ipc", ["--server-shutdown", "--ipc-error"], 126),
                ("late-ipc", ["--ipc-error"], 126)):
            with self.subTest(label=label):
                log = self.case / (label + ".log")
                code = self.ordered_run(log, ["--children", "--life", "0",
                    "--upm-life", "0", "--upm-exit", "100", *extra], 'late' if label.startswith('late') else 'early')
                self.clean_service(log)
                self.assertEqual(code, expected)
                receipt = json.loads(log.with_suffix(".log.process.json").read_text())
                self.assertEqual(receipt["unityExitCode"], 0)
                events = [json.loads(x)["data"] for x in Path(receipt["hiddenLog"]).read_text().splitlines()]
                upm = next(x for x in events if x["kind"] == "childStopped" and x["name"] == "UnityPackageManager.exe")
                root = next(x for x in events if x["kind"] == "unityRootStopped")
                self.assertEqual(upm["exitCode"], 100)
                self.assertEqual(upm["exitedFileTime"] > root["exitedFileTime"], label.startswith("late"))
                self.assertFalse(any(x["kind"] == "terminationRequested" and x.get("pid") == upm["pid"] for x in events))

    def test_status_100_accepts_scoped_matching_parent_loss_before_native_root_exit(self):
        log = self.case / "parent-loss.log"
        code = self.ordered_run(log, ["--children", "--life", "0", "--upm-life", "0", "--upm-exit", "100", "--upm-parent-loss", "valid"], "early")
        self.clean_service(log)
        self.assertEqual(code, 0)
        receipt = json.loads(log.with_suffix(".log.process.json").read_text())
        events = [json.loads(line)["data"] for line in Path(receipt["hiddenLog"]).read_text().splitlines()]
        ack = next(row for row in events if row["kind"] == "upmParentLossAcknowledged")
        self.assertEqual(ack["rootPid"], receipt["unityPid"])
        self.assertLess(ack["exitedFileTime"], ack["rootExitedFileTime"])
        self.assertEqual(ack["log"], receipt["upmLog"])

    def test_parent_loss_acknowledgement_keeps_strict_pid_status_ipc_and_scope_checks(self):
        cases = (("wrong-pid", "100", ["--upm-parent-loss", "wrong"]),
                 ("wrong-status", "1", ["--upm-parent-loss", "valid"]),
                 ("lost-ipc", "100", ["--upm-parent-loss", "valid", "--ipc-error"]),
                 ("multiple-upm", "100", ["--upm-parent-loss", "valid", "--extra-upm"]),
                 ("editor-log-only", "100", ["--editor-parent-loss"]))
        for label, exit_code, extra in cases:
            with self.subTest(label=label):
                log = self.case / (label + ".log")
                code = self.ordered_run(log, ["--children", "--life", "0", "--upm-life", "0", "--upm-exit", exit_code, *extra], "early")
                self.clean_service(log)
                self.assertEqual(code, 126)
                receipt = json.loads(log.with_suffix(".log.process.json").read_text())
                events = [json.loads(line)["data"] for line in Path(receipt["hiddenLog"]).read_text().splitlines()]
                self.assertTrue(any(row["kind"] == "processHealthFailure" for row in events))
                if label != "lost-ipc":
                    self.assertFalse(any(row["kind"] == "upmParentLossAcknowledged" for row in events))

    def test_capture_marker_matches_native_desktop_and_preserves_caller_environment(self):
        log = self.case / "unity.log"
        env = dict(os.environ, RISEON_UNITY_DESKTOP="stale-caller-marker", FIXTURE_SENTINEL="capture-output")
        self.assertEqual(run_unity(self.root / "Unity.exe", ["--check-desktop"], log, 15, env=env), 0)
        self.assertEqual(env["RISEON_UNITY_DESKTOP"], "stale-caller-marker")
        receipt = json.loads(log.with_suffix(".log.process.json").read_text())
        events = [json.loads(x)["data"] for x in Path(receipt["hiddenLog"]).read_text().splitlines()]
        start = next(x for x in events if x["kind"] == "start")
        self.assertNotIn(start["desktop"].lower(), {start["callerDesktop"].lower(), start["inputDesktop"].lower()})
        self.assertIn("DESKTOP_EXPECTED=" + start["desktop"] + " ACTUAL=" + start["desktop"] + " SENTINEL=capture-output", log.read_text())

    def test_launcher_death_preserves_shared_service_and_releases_physical_logs(self):
        from riseon.win_process import K, file_lockers
        script = Path(__file__).resolve().parents[1] / "tools/hiddendesk/hiddendesk.ps1"
        command = ["powershell.exe", "-NoProfile", "-NonInteractive", "-File", str(script),
                   "-Exe", str(self.root / "Unity.exe"), "-Args",
                   subprocess.list2cmdline(["--children", "--life", "20000", "-logFile", str(self.case / "alias.log")]),
                   "-Desktop", "lifetime-fixture-" + str(os.getpid()), "-LogDir", str(self.case), "-TimeoutSec", "15", "-RootOnly"]
        with (self.case / "launcher.log").open("wb") as output:
            process = subprocess.Popen(command, stdout=output, stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW)
            try:
                # PowerShell startup/Add-Type precedes the native 15-second timer,
                # just as in run_unity(timeout + 60). Fail immediately on exit.
                deadline = time.monotonic() + 15 + 60
                while True:
                    logs = list(self.case.glob("unity-runs/*/unity.log"))
                    if logs and "FIXTURE_UNITY_OUTPUT" in logs[0].read_text():
                        break
                    if process.poll() is not None or time.monotonic() >= deadline:
                        self.fail("Fixture did not create its children; launcher status=" + str(process.poll()))
                    time.sleep(.02)
                self.clean_service(logs[0])
                events = [json.loads(x)["data"] for x in next(self.case.glob("run-*.jsonl")).read_text().splitlines()]
                root_pid = next(x["pid"] for x in events if x["kind"] == "unityRoot")
                upm_pid = int(re.search(r"UnityPackageManager_PID=(\d+)", logs[0].read_text())[1])
                handles = []
                for pid, name in ((root_pid, "Unity"), (upm_pid, "UnityPackageManager")):
                    handle = K.OpenProcess(0x101001, False, pid)
                    self.assertTrue(handle)
                    self.addCleanup(K.CloseHandle, handle)
                    image = ctypes.create_unicode_buffer(32768)
                    size = wintypes.DWORD(len(image))
                    self.assertTrue(K.QueryFullProcessImageNameW(handle, 0, image, ctypes.byref(size)))
                    self.assertEqual(file_identity(image.value, self.root), file_identity(self.root / (name + ".exe"), self.root))
                    handles.append(handle)
                    def cleanup(handle=handle):
                        if K.WaitForSingleObject(handle, 0) == 258:
                            K.TerminateProcess(handle, 0)
                            K.WaitForSingleObject(handle, 5000)
                    self.addCleanup(cleanup)
                process.kill()
                process.wait(timeout=10)
                self.assertEqual(K.WaitForSingleObject(handles[0], 5000), 0)
                self.clean_service(logs[0])
                output.close()
                self.assert_unlocked(logs[0])
                self.assert_unlocked(self.case / "launcher.log")
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=10)

    def test_concurrent_alias_collision_is_reported_before_second_root_launch(self):
        log = self.case / "unity.log"
        release = self.case / "release"
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            first = pool.submit(run_unity, self.root / "Unity.exe", ["--life", "0", "--wait-file", str(release)], log, 15)
            try:
                while True:
                    logs = list(self.case.glob("unity-runs/*/unity.log"))
                    if logs and "FIXTURE_UNITY_OUTPUT" in logs[0].read_text():
                        break
                    if first.done():
                        self.fail("First invocation finished before the fixture was ready: " + str(first.result()))
                    time.sleep(.02)
                self.assertEqual(run_unity(self.root / "Unity.exe", [], log, 15), 125)
            finally:
                release.touch()
            self.assertEqual(first.result(timeout=20), 0)
        receipts = [json.loads(path.read_text()) for path in self.case.glob("unity-invocations/*/process.json")]
        blocked = next(x for x in receipts if x["exitCode"] == 125)
        self.assertNotIn("unityPid", blocked)
        entries = [json.loads(line)["data"] for line in Path(blocked["hiddenLog"]).read_text().splitlines()]
        error = next(x for x in entries if x["kind"] == "unityLogError")
        self.assertTrue(error["ownerLockers"]["lockers"])
        self.assertTrue(error["capturedUtc"].endswith("Z"))
        self.assertTrue(error["directories"])
        self.assertTrue(all(x.get("acl") for x in error["directories"]))
