"""Check the Windows launcher without opening application windows."""
import json
import os
from pathlib import Path
import subprocess
import unittest
from tooling_test_support import guard_user_wide_state


@unittest.skipUnless(os.name == "nt", "HiddenDesk requires Windows PowerShell 5.1")
class HiddenDeskTests(unittest.TestCase):
    root = Path(__file__).resolve().parents[1]

    def setUp(self):
        guard_user_wide_state(self)

    def powershell(self, *arguments):
        return subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", *arguments],
            cwd=self.root, capture_output=True, timeout=30,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )

    def test_scripts_parse_and_runner_compiles(self):
        result = self.powershell("-Command", r"""
            $ErrorActionPreference = 'Stop'
            foreach ($path in @('tools/hiddendesk/hiddendesk.ps1', 'tools/hiddendesk/inspect-desktops.ps1')) {
                $tokens = $null; $errors = $null
                $null = [System.Management.Automation.Language.Parser]::ParseFile(
                    (Join-Path (Get-Location) $path), [ref]$tokens, [ref]$errors)
                if ($errors.Count) { throw ($errors | Out-String) }
            }
            Add-Type -Path @('tools/hiddendesk/hiddendesk.cs','tools/hiddendesk/UnityLifetime.cs') -ReferencedAssemblies System.Web.Extensions
            if (-not ('HiddenDesk.Runner' -as [type])) { throw 'Runner type missing' }
        """)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_invalid_parameters_fail_before_launch(self):
        for arguments in (
            ("-Desktop", "bad/name"),
            ("-Desktop", "a\n"),
            ("-Desktop", "a" * 80 + "\n"),
            ("-Desktop", "a" * 81),
            ("-TimeoutSec", "-1"),
            ("-TimeoutSec", "2147484"),
        ):
            with self.subTest(arguments=arguments):
                result = self.powershell(
                    "-File", "tools/hiddendesk/hiddendesk.ps1",
                    "-Exe", "missing-hiddendesk-fixture.exe", *arguments,
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(b"ParameterArgumentValidationError", result.stderr)
                self.assertNotIn(b"Hidden desktop log:", result.stdout)

        result = self.powershell(
            "-File", "tools/hiddendesk/hiddendesk.ps1",
            "-Exe", "missing-hiddendesk-fixture.exe",
        )
        self.assertEqual(result.returncode, 125, result.stdout + result.stderr)
        self.assertNotIn(b"Hidden desktop log:", result.stdout)

    def test_probe_run_reports_setup_exceptions_and_registers_update_on_success(self):
        # Exercise the actual Run and Finish methods with Unity/Win32 stubs only.
        result = self.powershell("-Command", r'''
            $ErrorActionPreference = 'Stop'
            $source = Get-Content tools/hiddendesk/UnityProbe.cs -Raw
            $run = [regex]::Match($source, '(?ms)^    public static void Run\(\) \{.*?^    \}')
            $finish = [regex]::Match($source, '(?ms)^    static void Finish\(string reason\) \{.*?^    \}')
            if (-not $run.Success -or -not $finish.Success) { throw 'Probe methods missing' }
            $harness = @'
using System;
using System.Text;
public static class EditorApplication {
    public static double timeSinceStartup=10;
    public static Action update;
    public static int ExitCode;
    public static void Exit(int code) { ExitCode=code; }
}
public static class Application {
    public static string unityVersion="fixture";
    public static bool isBatchMode=true;
}
public static class SystemInfo {
    public static string graphicsDeviceType="Direct3D11", graphicsDeviceName="fixture", graphicsDeviceVersion="fixture";
}
public sealed class GUIContent { public GUIContent(string text) {} }
public struct Rect { public Rect(int x, int y, int width, int height) {} }
public sealed class HiddenDesktopProbe {
    static HiddenDesktopProbe window;
    static double started, next;
    static int step;
    static string phase, failure, result;
    static bool textOk, pickerOk, pickerStayedOpen, renderOk;
    static bool closed;
    public GUIContent titleContent;
    public Rect position;
    static void FailAt(string operation) {
        if (failure==operation) throw new InvalidOperationException("simulated "+operation+" failure");
    }
    static void Log(string text) { if (text.StartsWith("RESULT ")) result=text; }
    static uint GetCurrentThreadId() { return 1; }
    static IntPtr GetThreadDesktop(uint id) { return IntPtr.Zero; }
    static bool GetUserObjectInformation(IntPtr obj, int index, StringBuilder value, int size, out int needed) {
        needed=0; return true;
    }
    static void TestRender() { FailAt("render"); renderOk=true; }
    static T CreateInstance<T>() where T:new() { FailAt("CreateInstance"); return new T(); }
    public void ShowUtility() { FailAt("ShowUtility"); }
    public void Focus() { FailAt("Focus"); }
    public void Repaint() { FailAt("Repaint"); }
    public void Close() { closed=true; }
    static void Tick() {}
RUN_METHOD
FINISH_METHOD
    public static string Check(string operation) {
        window=null; started=next=0; step=-1; phase="startup";
        textOk=pickerOk=pickerStayedOpen=renderOk=closed=false;
        failure=operation; result="";
        EditorApplication.ExitCode=-1;
        EditorApplication.update=null;
        Run();
        return EditorApplication.ExitCode+"|"+result+"|"+closed+"|"+(EditorApplication.update==null)+"|"+step+"|"+next;
    }
}
'@
            Add-Type -TypeDefinition $harness.Replace('RUN_METHOD', $run.Value).Replace('FINISH_METHOD', $finish.Value)
            $results = foreach ($operation in @('render', 'CreateInstance', 'ShowUtility', 'Focus', 'Repaint', 'success')) {
                [pscustomobject]@{ operation=$operation; result=[HiddenDesktopProbe]::Check($operation) }
            }
            ConvertTo-Json -InputObject @($results) -Compress
        ''')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        cases = json.loads(result.stdout)
        self.assertEqual(len(cases), 6)
        for case in cases:
            with self.subTest(operation=case["operation"]):
                code, log, closed, unsubscribed, step, next_tick = case["result"].split("|")
                if case["operation"] == "success":
                    self.assertEqual((code, log, closed, unsubscribed), ("-1", "", "False", "False"))
                    self.assertEqual((step, next_tick), ("0", "12"))
                    continue
                self.assertEqual(code, "3")
                self.assertIn("smokePass=False ", log)
                self.assertIn("reason=exception ", log)
                self.assertIn("sequenceCompleted=False ", log)
                phase = "render" if case["operation"] == "render" else "window-setup"
                self.assertIn(f"phase={phase}", log)
                self.assertEqual(unsubscribed, "True")
                self.assertEqual(closed, str(case["operation"] not in ("render", "CreateInstance")))

    def test_probe_finish_requires_complete_sequence_and_all_smoke_checks(self):
        # Compile the actual Finish method with Unity API stubs, without launching Unity.
        result = self.powershell("-Command", r'''
            $ErrorActionPreference = 'Stop'
            $source = Get-Content tools/hiddendesk/UnityProbe.cs -Raw
            $finish = [regex]::Match($source, '(?ms)^    static void Finish\(string reason\) \{.*?^    \}')
            if (-not $finish.Success) { throw 'Probe Finish method missing' }
            $harness = @'
using System;
public static class EditorApplication {
    public static Action update;
    public static int ExitCode;
    public static void Exit(int code) { ExitCode=code; }
}
public static class ProbeFinishFixture {
    sealed class Window {
        public bool Closed;
        public void Close() { Closed=true; }
    }
    static Window window;
    static bool textOk, pickerOk, pickerStayedOpen, renderOk;
    static string phase="texture-import", result;
    static void Tick() {}
    static void Log(string text) { result=text; }
FINISH_METHOD
    public static string Check(string reason, int mask) {
        textOk=(mask & 1)!=0;
        pickerOk=(mask & 2)!=0;
        renderOk=(mask & 4)!=0;
        pickerStayedOpen=false;
        window=new Window();
        EditorApplication.ExitCode=-1;
        EditorApplication.update=Tick;
        Finish(reason);
        return EditorApplication.ExitCode+"|"+result+"|"+window.Closed+"|"+(EditorApplication.update==null);
    }
}
'@
            Add-Type -TypeDefinition $harness.Replace('FINISH_METHOD', $finish.Value)
            $results = foreach ($reason in @('complete', 'exception', 'internal-timeout')) {
                foreach ($mask in 0..7) {
                    [pscustomobject]@{ reason=$reason; mask=$mask; result=[ProbeFinishFixture]::Check($reason, $mask) }
                }
            }
            ConvertTo-Json -InputObject @($results) -Compress
        ''')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        cases = json.loads(result.stdout)
        self.assertEqual(len(cases), 24)
        for case in cases:
            with self.subTest(reason=case["reason"], mask=case["mask"]):
                code, log, closed, unsubscribed = case["result"].split("|")
                passed = case["reason"] == "complete" and case["mask"] == 7
                self.assertEqual(int(code), 0 if passed else 3)
                self.assertIn(f"smokePass={str(passed)} ", log)
                self.assertIn(f"reason={case['reason']} ", log)
                self.assertIn(f"sequenceCompleted={case['reason'] == 'complete'} ", log)
                self.assertIn("phase=texture-import", log)
                self.assertEqual((closed, unsubscribed), ("True", "True"))
