"""Coverage comes from supported execution semantics, never textual mentions."""
from pathlib import Path
import json
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from riseon import prepush, workflows
from riseon.validate import Report

PROJECT = "Tests~/Action Contracts/Checks.csproj"
DOTNET = 'dotnet run --project "' + PROJECT + '"'
VSTEST = b'''<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net8.0</TargetFramework></PropertyGroup><ItemGroup><PackageReference Include="Microsoft.NET.Test.Sdk" Version="17.11.1" /><PackageReference Include="NUnit" Version="4.2.2" /><PackageReference Include="NUnit3TestAdapter" Version="4.6.0" /></ItemGroup></Project>'''


class ExecutionCoverageTests(unittest.TestCase):
    def test_command_options_use_execution_semantics_and_the_canonical_cli_parser(self):
        other = "Other/Tests~/Other.csproj"
        files = {PROJECT: b"<Project />", other: b"<Project />", "riseon-pack.json": json.dumps({"packages": [
            {"name": "first", "path": ".", "analyzers": [{"testProject": PROJECT}]},
            {"name": "second", "path": "Other", "analyzers": [{"testProject": "Tests~/Other.csproj"}]}]}).encode()}
        for command in (DOTNET + " --help", DOTNET + " -- --help", 'dotnet test "' + PROJECT + '" --list-tests',
                        'dotnet run --project "Tests~/[Action] Contracts/Checks.csproj"'):
            with self.subTest(command=command):
                self.assertEqual(workflows.coverage(files, [command]), sorted([PROJECT, other]))
        for options in (' --configuration Release --no-restore', ' -c Release --no-build --framework net8.0',
                        ' --runtime linux-x64 --verbosity minimal', ' --arch x64 --os linux'):
            with self.subTest(options=options):
                self.assertEqual(workflows.coverage(files, [DOTNET + options]), [other])
        for options in (' --configuration', ' --unknown', ' --configuration Release --help', ' -- --help'):
            self.assertEqual(workflows.coverage(files, [DOTNET + options]), sorted([PROJECT, other]))
        command = "python .upm/tools/riseon/cli.py analyzers check --root . --ref HEAD"
        self.assertEqual(workflows.coverage(files, [command + ' --json-output "$RUNNER_TEMP/lint-analyzers.json"']), [])
        self.assertEqual(workflows.coverage(files, [command + ' --pack first']), [other])
        for suffix in (' --help', ' --unknown', ' --root elsewhere', ' --ref old',
                       ' --json-output $RUNNER_TEMP/report.json'):
            with self.subTest(suffix=suffix):
                self.assertEqual(workflows.coverage(files, [command + suffix]), sorted([PROJECT, other]))

    def test_shell_control_flow_and_data_cannot_supply_coverage(self):
        sources = ["if false; then\n" + DOTNET + "\nfi", "if ($false) {\n" + DOTNET + "\n}",
                   "function Never {\n" + DOTNET + "\n}", "exit 0\n" + DOTNET,
                   "cat <<'EOF'\n" + DOTNET + "\nEOF", "echo '" + DOTNET + "'",
                   "cd elsewhere\n" + DOTNET, "alias dotnet=echo\n" + DOTNET,
                   "set -n\n" + DOTNET, "builtin exit 0\n" + DOTNET,
                   "command exit 0\n" + DOTNET, DOTNET + " || true"]
        for extension in ("sh", "ps1", "cmd"):
            interpreter = {"sh": "bash", "ps1": "pwsh -File", "cmd": "cmd /c"}[extension]
            for source in sources:
                path = "tools/check." + extension
                files = {PROJECT: b"<Project />", path: source.encode()}
                with self.subTest(extension=extension, source=source):
                    self.assertEqual(workflows.coverage(files, [interpreter + " " + path]), [PROJECT])
                    self.assertEqual(workflows.coverage(files, [source]), [PROJECT])
            files = {PROJECT: b"<Project />", path: ("# checks\n" + DOTNET + "\n").encode()}
            self.assertEqual(workflows.coverage(files, [interpreter + " " + path]), [])
        files = {PROJECT: b"<Project />", "tools/check.ps1": DOTNET.encode()}
        self.assertEqual(workflows.coverage(files, [{"run": "'./tools/check.ps1'", "shell": "pwsh"}]), [PROJECT])
        self.assertEqual(workflows.coverage(files, [{"run": "& './tools/check.ps1'", "shell": "pwsh"}]), [])

    def test_python_docstrings_functions_branches_and_dynamic_calls_prove_nothing(self):
        call = "subprocess.run(['dotnet', 'run', '--project', " + repr(PROJECT) + "], check=True)"
        sources = ['"""\n' + DOTNET + '\n"""\nprint("ok")',
                   "import subprocess\nif False:\n    " + call,
                   "import subprocess\ndef never():\n    " + call,
                   "import subprocess\nargs = ['dotnet']\nsubprocess.run(args, check=True)",
                   "import subprocess\n" + call.replace("check=True", "check=False"),
                   "import subprocess\n" + call.replace("check=True", "check=True, executable='echo'"),
                   "import subprocess\n" + call.replace("check=True", "check=True, shell=True")]
        for source in sources:
            files = {PROJECT: b"<Project />", "tools/check.py": source.encode()}
            with self.subTest(source=source):
                self.assertEqual(workflows.coverage(files, ["python -B tools/check.py"]), [PROJECT])
        files = {PROJECT: b"<Project />", "tools/check.ps1": ('"""\n' + DOTNET + '\n"""\n').encode()}
        self.assertEqual(workflows.coverage(files, ["python tools/check.ps1"]), [PROJECT])
        files = {PROJECT: b"<Project />", "tools/check.py": ("#!/bin/echo\nimport subprocess\nsubprocess.check_call(['dotnet', 'test', " + repr(PROJECT) + "])\n").encode()}
        self.assertEqual(workflows.coverage(files, ["./tools/check.py"]), [PROJECT])

    def test_python_stdlib_literal_argv_aliases_main_and_cwd_are_executable(self):
        sources = ["import subprocess\nsubprocess.check_call(['dotnet', 'test', " + repr(PROJECT) + "])",
                   "import subprocess as process\nif __name__ == '__main__':\n    process.run(['dotnet', 'run', '--project', 'Checks.csproj'], cwd='Tests~/Action Contracts', check=True)",
                   "from subprocess import check_output as execute\nexecute(['dotnet', 'test', " + repr(PROJECT) + "])"]
        for source in sources:
            files = {PROJECT: VSTEST, "tools/check.py": source.encode()}
            with self.subTest(source=source):
                self.assertEqual(workflows.coverage(files, ["python -B tools/check.py"]), [])
                self.assertEqual(workflows.coverage({PROJECT: VSTEST}, [{"run": source, "shell": "python"}]), [])

    def test_dotnet_test_requires_a_runner_contract_through_every_interpreter(self):
        command = 'dotnet test "' + PROJECT + '"'
        script = 'import subprocess\nsubprocess.run(["dotnet", "test", ' + repr(PROJECT) + '], check=True)\n'
        commands = [command, "bash tools/check.sh", "pwsh -File tools/check.ps1", "cmd /c tools/check.cmd",
                    "python tools/check.py", {"run": script, "shell": "python"},
                    {"run": 'dotnet test Checks.csproj', "cwd": "Tests~/Action Contracts"}]
        files = {"tools/check." + extension: command.encode() for extension in ("sh", "ps1", "cmd")}
        files["tools/check.py"] = script.encode()
        for data in (b"<Project />", b'<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType><TargetFramework>net8.0</TargetFramework></PropertyGroup></Project>',
                     b'<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><IsTestProject>true</IsTestProject></PropertyGroup></Project>',
                     VSTEST.replace(b'NUnit3TestAdapter', b'UnknownAdapter'),
                     VSTEST.replace(b'Microsoft.NET.Test.Sdk', b'UnknownTestSdk')):
            files[PROJECT] = data
            for invocation in commands:
                with self.subTest(data=data, command=invocation):
                    self.assertEqual(workflows.coverage(files, [invocation]), [PROJECT])
        files[PROJECT] = VSTEST
        for invocation in commands:
            self.assertEqual(workflows.coverage(files, [invocation]), [])

    def test_imported_conditional_or_custom_test_contracts_fail_closed(self):
        for data in (VSTEST.replace(b'Microsoft.NET.Sdk"', b'Custom.Sdk"', 1),
                     VSTEST.replace(b'<TargetFramework>', b'<OutputType>Exe</OutputType><GenerateProgramFile>false</GenerateProgramFile><TargetFramework>'),
                     VSTEST.replace(b'<ItemGroup>', b'<ItemGroup Condition="false">'),
                     VSTEST.replace(b'<TargetFramework>', b'<IsTestProject>false</IsTestProject><TargetFramework>'),
                     VSTEST.replace(b'<TargetFramework>', b'<IsTestingPlatformApplication>true</IsTestingPlatformApplication><TargetFramework>'),
                     VSTEST.replace(b'</Project>', b'<Import Project="runner.props" /></Project>'),
                     VSTEST.replace(b'</Project>', b'<Target Name="VSTest" /></Project>'),
                     VSTEST.replace(b'Include="NUnit3TestAdapter"', b'Include="NUnit3TestAdapter" ExcludeAssets="runtime"'),
                     VSTEST.replace(b'net8.0', b'$(TestFramework)'), b'<Project'):
            self.assertEqual(workflows.coverage({PROJECT: data}, ['dotnet test "' + PROJECT + '"']), [PROJECT])
        for path in ("Directory.Build.props", "Tests~/Directory.Build.targets", "Tests~/Action Contracts/Directory.Packages.props"):
            files = {PROJECT: VSTEST, path: b"<Project />"}
            self.assertEqual(workflows.coverage(files, ['dotnet test "' + PROJECT + '"']), [PROJECT])
        for data in (b'{"test":{"runner":"Microsoft.Testing.Platform"}}', b'{"test":true}', b'not json'):
            self.assertEqual(workflows.coverage({PROJECT: VSTEST, "global.json": data}, ['dotnet test "' + PROJECT + '"']), [PROJECT])

    def test_supported_vstest_framework_adapter_pairs_keep_coverage(self):
        for framework, adapter in ((b'NUnit', b'NUnit3TestAdapter'), (b'xunit', b'xunit.runner.visualstudio'),
                                   (b'MSTest.TestFramework', b'MSTest.TestAdapter')):
            data = VSTEST.replace(b'NUnit3TestAdapter', adapter).replace(b'Include="NUnit"', b'Include="' + framework + b'"')
            self.assertEqual(workflows.coverage({PROJECT: data}, ['dotnet test "' + PROJECT + '"']), [])

    def test_lint_and_prepush_both_reject_contract_mentioned_in_python_data(self):
        workflow = b"on: [push]\njobs:\n  tests:\n    runs-on: ubuntu-latest\n    steps:\n      - run: python tools/check.py\n"
        files = {".github/workflows/ci.yml": workflow, PROJECT: b"<Project />",
                 "tools/check.py": ('"""\n' + DOTNET + '\n"""\n').encode()}
        report = Report("fixture")
        workflows.static_check(files, report)
        self.assertIn("E_TEST_WORKFLOW", {d.code for d in report.diagnostics})
        with self.assertRaisesRegex(workflows.WorkflowError, "no executed workflow"):
            prepush.inventory(files, "owner/repo", "a" * 40)


if __name__ == "__main__":
    unittest.main()
