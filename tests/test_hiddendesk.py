"""Check the Windows launcher without opening application windows."""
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
