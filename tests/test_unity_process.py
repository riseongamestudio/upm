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


@unittest.skipUnless(os.name == "nt", "Windows launcher integration")
class UnityLifetimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory(prefix="unity-lifetime-")
        cls.root = Path(cls.directory.name)
        fixture = Path(__file__).parent / "fixtures/unity_process.cs"
        script = cls.root / "compile.ps1"
        script.write_text("$ErrorActionPreference='Stop'\nAdd-Type -Path '" + str(fixture) +
                          "' -OutputAssembly '" + str(cls.root / "Unity.exe") + "' -OutputType ConsoleApplication\n")
        result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-File", str(script)],
                                capture_output=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
        if result.returncode:
            raise RuntimeError(result.stdout + result.stderr)
        for name in ("UnityPackageManager", "Unity.Licensing.Client"):
            shutil.copyfile(cls.root / "Unity.exe", cls.root / (name + ".exe"))

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def setUp(self):
        guard_user_wide_state(self)
        self.case = self.root / self._testMethodName
        self.case.mkdir()

    def clean_service(self, log):
        from riseon.win_process import K, times
        match = re.search(r"Unity.Licensing.Client_PID=(\d+)", log.read_text())
        self.assertIsNotNone(match, log.read_text())
        pid = int(match[1])
        handle = K.OpenProcess(0x101001, False, pid)
        self.assertTrue(handle, "Shared child was killed with the root job")
        # Keep the exact object, and verify its image before terminating the fixture.
        K.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE,wintypes.DWORD,wintypes.LPWSTR,ctypes.POINTER(wintypes.DWORD)]
        image = ctypes.create_unicode_buffer(32768)
        size = wintypes.DWORD(len(image))
        self.assertTrue(K.QueryFullProcessImageNameW(handle,0,image,ctypes.byref(size)))
        self.assertEqual(Path(image.value), self.root / "Unity.Licensing.Client.exe")
        self.assertEqual(K.WaitForSingleObject(handle,0), 258)
        K.TerminateProcess.argtypes = [wintypes.HANDLE,wintypes.UINT]
        self.addCleanup(K.CloseHandle, handle)
        def terminate_fixture():
            K.TerminateProcess(handle, 0)
            K.WaitForSingleObject(handle, 5000)
        self.addCleanup(terminate_fixture)
        return pid, times(handle)[0]

    def test_root_exit_preserves_service_reaps_upm_and_releases_logs(self):
        from riseon.win_process import file_lockers
        log = self.case / "unity.log"
        self.assertEqual(run_unity(self.root / "Unity.exe", ["--children"], log, 15), 0)
        pid, _ = self.clean_service(log)
        receipt = json.loads(log.with_suffix(".log.process.json").read_text())
        self.assertEqual(file_lockers(receipt["log"])["lockers"], [])
        self.assertEqual(file_lockers(log)["lockers"], [])
        self.assertEqual(file_lockers(Path(receipt["receipt"]).parent / "launcher.stdout.log")["lockers"], [])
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
                code = run_unity(self.root / "Unity.exe", ["--children", "--life", "1500", "--upm-life", "200", "--upm-exit", "1", *extra], log, 15)
                self.clean_service(log)
                self.assertEqual(code, expected)

    def test_status_100_requires_native_parent_loss_or_acknowledged_shutdown(self):
        for label, root_life, upm_life, extra, expected in (
                ("early", "1500", "200", [], 126),
                ("late", "500", "1200", [], 0),
                ("early-ack", "1500", "200", ["--server-shutdown"], 0),
                ("early-ipc", "1500", "200", ["--server-shutdown", "--ipc-error"], 126),
                ("late-ipc", "500", "1200", ["--ipc-error"], 126)):
            with self.subTest(label=label):
                log = self.case / (label + ".log")
                code = run_unity(self.root / "Unity.exe", ["--children", "--life", root_life,
                    "--upm-life", upm_life, "--upm-exit", "100", *extra], log, 15)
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
                deadline = time.monotonic() + 10
                while True:
                    logs = list(self.case.glob("unity-runs/*/unity.log"))
                    if logs and "FIXTURE_UNITY_OUTPUT" in logs[0].read_text():
                        break
                    if time.monotonic() >= deadline:
                        self.fail("Fixture did not create its children")
                    time.sleep(.02)
                self.clean_service(logs[0])
                events = [json.loads(x)["data"] for x in next(self.case.glob("run-*.jsonl")).read_text().splitlines()]
                root_pid = next(x["pid"] for x in events if x["kind"] == "unityRoot")
                upm_pid = int(re.search(r"UnityPackageManager_PID=(\d+)", logs[0].read_text())[1])
                handles = []
                for pid, name in ((root_pid, "Unity"), (upm_pid, "UnityPackageManager")):
                    handle = K.OpenProcess(0x101001, False, pid)
                    self.assertTrue(handle)
                    image = ctypes.create_unicode_buffer(32768)
                    size = wintypes.DWORD(len(image))
                    self.assertTrue(K.QueryFullProcessImageNameW(handle, 0, image, ctypes.byref(size)))
                    self.assertEqual(Path(image.value), self.root / (name + ".exe"))
                    handles.append(handle)
                    self.addCleanup(K.CloseHandle, handle)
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
                self.assertEqual(file_lockers(logs[0])["lockers"], [])
                self.assertEqual(file_lockers(self.case / "launcher.log")["lockers"], [])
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
