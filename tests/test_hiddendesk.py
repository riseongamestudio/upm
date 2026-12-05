"""Check the Windows launcher without opening application windows."""
import json
import os
from pathlib import Path
import subprocess
import unittest


@unittest.skipUnless(os.name == "nt", "HiddenDesk requires Windows PowerShell 5.1")
class HiddenDeskTests(unittest.TestCase):
    root = Path(__file__).resolve().parents[1]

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
            Add-Type -Path tools/hiddendesk/hiddendesk.cs -ReferencedAssemblies System.Web.Extensions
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
