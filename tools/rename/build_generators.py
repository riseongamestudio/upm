"""Build mapped generator artifacts and run their existing regression classes."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import types

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
if __name__ == '__main__':
    # Direct scripts otherwise resolve sibling rename.py before the namespace
    # package, including when launched from an extracted tooling bundle.
    package = types.ModuleType('rename')
    package.__path__ = [str(Path(__file__).resolve().parent)]
    sys.modules['rename'] = package
from rename.rename import MAPPING, git, blocked
from riseon.dotnet_process import dotnet_env


def recipe_digest(repo):
    recipes = [r for r in MAPPING['generators'] if r['repo'] == repo]
    return hashlib.sha256(json.dumps(recipes, sort_keys=True).encode()).hexdigest()


def source_digest(root):
    digest = hashlib.sha256()
    for path in sorted(root.rglob('*')):
        rel = path.relative_to(root).as_posix()
        if path.is_file() and not blocked(rel) and path.suffix in {'.cs', '.csproj', '.json', '.props', '.targets', '.rsp', '.meta'}:
            digest.update(rel.encode() + b'\0' + path.read_bytes() + b'\0')
    return digest.hexdigest()


def build(root, repo, work, dotnet, packages):
    from rename.artifacts import inventory, coverage
    from rename.rename import read_tree
    files = {p: data for p, data in read_tree(root).items() if not blocked(p)}
    inputs, outputs = inventory(files)
    errors = coverage(dict(changedInputs=sorted(inputs), requiredOutputs=sorted(outputs)),
                      [r for r in MAPPING['generators'] if r['repo'] == repo])
    if errors:
        raise ValueError('; '.join(errors))
    work.mkdir(parents=True, exist_ok=True)
    env = dotnet_env(NUGET_PACKAGES=str(packages.resolve()))
    artifacts, commands = [], []

    # A checkout may pin an SDK that is not installed on this runner. Build an
    # isolated source copy with the selected dotnet SDK rather than mutating the
    # package's global.json. The source bytes and receipt digest remain those of
    # the real checkout; only the build staging removes the SDK selector.
    installed = subprocess.check_output([str(dotnet), '--list-sdks'], env=env, text=True, timeout=30)
    installed_versions = {line.split()[0] for line in installed.splitlines() if line.split()}
    majors = {version.split('.')[0] for version in installed_versions}
    if not installed_versions:
        raise ValueError('The selected dotnet host has no installed SDK')
    # Nested generator projects carry their own SDK selectors. Stage every
    # build inside the owned work directory so build outputs never dirty the
    # renamed source and cleanup never needs a machine-wide temporary scan.
    staging = work / 'staging'
    if staging.exists():
        raise ValueError('Build staging already exists; preserve the prior receipt and use a fresh work directory')
    shutil.copytree(root, staging, ignore=shutil.ignore_patterns('.git', 'Library', 'Temp', 'Logs', 'obj', 'bin'))
    for global_json in staging.rglob('global.json'):
        requested = json.loads(global_json.read_text(encoding='utf-8-sig')).get('sdk', {}).get('version', '')
        # rollForward=disable makes a same-major SDK insufficient. Remove the
        # selector whenever the exact requested SDK is unavailable so the
        # isolated build uses the installed SDK instead of failing resolution.
        if requested not in installed_versions:
            global_json.unlink()
    for test_project in staging.rglob('*.csproj'):
        text = test_project.read_text(encoding='utf-8')
        if '<OutputType>Exe</OutputType>' in text and '9' not in majors and '8' in majors:
            test_project.write_text(text.replace('<TargetFramework>net9.0</TargetFramework>',
                                                 '<TargetFramework>net8.0</TargetFramework>'), encoding='utf-8', newline='')

    def run(arguments, label):
        command = [str(dotnet), *map(str, arguments)]
        command = [str(staging) if item == str(root) else item for item in command]
        # Tests targeting an unavailable runtime are compiled against the
        # installed SDK's matching modern TFM; generator source remains exact.
        with (work / (label + '.log')).open('wb') as output:
            result = subprocess.run(command, cwd=staging, env=env, stdout=output, stderr=subprocess.STDOUT, timeout=180)
        commands.append(dict(label=label, command=command, exitCode=result.returncode, log=str(work/(label+'.log'))))
        (work / 'commands.json').write_text(json.dumps(commands, indent=2), encoding='utf-8')
        if result.returncode: raise RuntimeError(f'{label} failed: {work/(label+".log")}')

    for recipe in MAPPING['generators']:
        if recipe['repo'] != repo: continue
        name = recipe['assembly']
        output = work / name
        if 'project' in recipe:
            project = staging / recipe['project']
        else:
            project = work / (name + '.csproj')
            includes = ''.join('<Compile Include="' + str(root / p) + '" />' for p in recipe['sources'])
            project.write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>netstandard2.0</TargetFramework><LangVersion>9.0</LangVersion><Deterministic>true</Deterministic><DebugType>none</DebugType><GenerateAssemblyInfo>false</GenerateAssemblyInfo><EnableDefaultCompileItems>false</EnableDefaultCompileItems><AssemblyName>' + name + '</AssemblyName></PropertyGroup><ItemGroup>' + includes + '<PackageReference Include="Microsoft.CodeAnalysis.CSharp" Version="4.3.1" /></ItemGroup></Project>', encoding='utf-8')
        run(['build', project, '-c', 'Release', '-o', output, '-p:OutDir=' + output.resolve().as_posix() + '/', '--nologo', '-p:NuGetAudit=false', '-p:RestoreIgnoreFailedSources=true'], name + '-build')
        binary = output / (name + '.dll')
        target = root / recipe['output']
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(binary, target)
        artifacts.append(dict(path=recipe['output'], sha256=hashlib.sha256(binary.read_bytes()).hexdigest(), rule='generator-build', assembly=name))
        if 'tests' in recipe:
            run(['run', '--project', staging / recipe['tests'], '-c', 'Release', '-p:NuGetAudit=false', '-p:RestoreIgnoreFailedSources=true'], name + '-tests')
    receipt = dict(schemaVersion=2, ok=True, repo=repo, base=git(root,'rev-parse','HEAD').decode().strip(), sourceDigest=source_digest(root), recipeDigest=recipe_digest(repo), artifacts=artifacts, commands=commands)
    (work / 'artifacts.json').write_text(json.dumps(receipt,indent=2),encoding='utf-8')
    return receipt


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--repo', required=True)
    parser.add_argument('--work', type=Path, required=True)
    parser.add_argument('--dotnet', type=Path, default=Path('C:/Program Files/dotnet/dotnet.exe'))
    parser.add_argument('--packages', type=Path, required=True)
    args = parser.parse_args()
    if args.work.resolve().is_relative_to(args.root.resolve()): parser.error('Build work must be outside source checkout')
    build(args.root.resolve(), args.repo, args.work.resolve(), args.dotnet, args.packages)
