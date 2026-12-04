import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from riseon import dotnet_sdk
from riseon.validate import Report, validate_files


class DotnetSdkTests(unittest.TestCase):
    project = b'<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net8.0</TargetFramework></PropertyGroup><ItemGroup><Reference Include="Microsoft.CodeAnalysis" HintPath="$(MSBuildSDKsPath)/../Roslyn/bincore/Microsoft.CodeAnalysis.dll" /></ItemGroup></Project>'

    def files(self, **changes):
        pin = dict(version="8.0.100", rollForward="latestFeature", allowPrerelease=False)
        pin.update(changes)
        return {"tools/SourcePolicy/SourcePolicy.csproj": self.project,
                "global.json": json.dumps({"sdk": pin}).encode()}

    def errors(self, files):
        report = Report("fixture")
        dotnet_sdk.check(files, report)
        return report.diagnostics

    def test_pin_prevents_newer_host_sdk_selection(self):
        self.assertEqual(self.errors(self.files()), [])

    def test_missing_root_pin_reproduces_ads_ci_failure(self):
        self.assertEqual(self.errors({"tools/SourcePolicy/SourcePolicy.csproj": self.project})[0].code, "E_DOTNET_SDK")

    def test_incompatible_sdk_and_roll_forward_are_rejected(self):
        for changes in ({"version": "11.0.100"}, {"version": "8.1.100"}, {"rollForward": "latestMajor"}, {"rollForward": "minor"}, {"allowPrerelease": True}, {"version": "8.0.100-preview.1"}):
            with self.subTest(changes=changes):
                self.assertTrue(self.errors(self.files(**changes)))

    def test_nested_hint_path_is_checked(self):
        files = self.files(version="11.0.100")
        files["tools/SourcePolicy/SourcePolicy.csproj"] = self.project.replace(b'HintPath="$(MSBuildSDKsPath)/../Roslyn/bincore/Microsoft.CodeAnalysis.dll" />', b'><HintPath>$(MSBuildSDKsPath)/../Roslyn/bincore/Microsoft.CodeAnalysis.dll</HintPath></Reference>')
        self.assertTrue(self.errors(files))

    def test_malformed_pin_is_rejected(self):
        for value in (b"[]", b"null", b'{"sdk":null}', b"invalid"):
            files = self.files()
            files["global.json"] = value
            with self.subTest(value=value):
                self.assertTrue(self.errors(files))

    def test_unrelated_projects_do_not_require_pin(self):
        self.assertEqual(self.errors({"tools/Other/Other.csproj": self.project.replace(b"$(MSBuildSDKsPath)", b"vendor")}), [])

    def test_validator_source_gate_and_archive_boundary(self):
        files = {"tools/SourcePolicy/SourcePolicy.csproj": self.project}
        self.assertIn("E_DOTNET_SDK", {d.code for d in validate_files(files).diagnostics})
        self.assertNotIn("E_DOTNET_SDK", {d.code for d in validate_files(files, source_kind="archive").diagnostics})
        self.assertNotIn("E_DOTNET_SDK", {d.code for d in validate_files(files, release=True).diagnostics})
