"""Build mapped generator artifacts and run their existing regression classes."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from rename.rename import MAPPING, git, blocked
from riseon.dotnet_process import dotnet_env


def source_digest(root):
    digest = hashlib.sha256()
    for path in sorted(root.rglob('*')):
        rel = path.relative_to(root).as_posix()
        if path.is_file() and not blocked(rel) and path.suffix in {'.cs', '.csproj', '.json', '.props', '.targets'}:
            digest.update(rel.encode() + b'\0' + path.read_bytes() + b'\0')
    return digest.hexdigest()


def build(root, repo, work, dotnet, packages):
    work.mkdir(parents=True, exist_ok=True)
    env = dotnet_env(NUGET_PACKAGES=str(packages.resolve()))
    artifacts, commands = [], []

    def run(arguments, label):
        command = [str(dotnet), *map(str, arguments)]
        with (work / (label + '.log')).open('wb') as output:
            result = subprocess.run(command, env=env, stdout=output, stderr=subprocess.STDOUT, timeout=180)
        commands.append(dict(command=command, exitCode=result.returncode, log=str(work/(label+'.log'))))
        (work / 'commands.json').write_text(json.dumps(commands, indent=2), encoding='utf-8')
        if result.returncode: raise RuntimeError(f'{label} failed: {work/(label+".log")}')

    for recipe in MAPPING['generators']:
        if recipe['repo'] != repo: continue
        name = recipe['assembly']
        output = work / name
        if 'project' in recipe:
            project = root / recipe['project']
        else:
            project = work / (name + '.csproj')
            includes = ''.join('<Compile Include="' + str(root / p) + '" />' for p in recipe['sources'])
            project.write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>netstandard2.0</TargetFramework><LangVersion>9.0</LangVersion><Deterministic>true</Deterministic><DebugType>none</DebugType><GenerateAssemblyInfo>false</GenerateAssemblyInfo><EnableDefaultCompileItems>false</EnableDefaultCompileItems><AssemblyName>' + name + '</AssemblyName></PropertyGroup><ItemGroup>' + includes + '<PackageReference Include="Microsoft.CodeAnalysis.CSharp" Version="4.3.1" /></ItemGroup></Project>', encoding='utf-8')
        run(['build', project, '-c', 'Release', '-o', output, '--nologo', '-p:NuGetAudit=false', '-p:RestoreIgnoreFailedSources=true'], name + '-build')
        binary = output / (name + '.dll')
        target = root / recipe['output']
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(binary, target)
        artifacts.append(dict(path=recipe['output'], sha256=hashlib.sha256(binary.read_bytes()).hexdigest(), rule='generator-build', assembly=name))
        if 'tests' in recipe:
            run(['run', '--project', root / recipe['tests'], '-c', 'Release', '-p:NuGetAudit=false', '-p:RestoreIgnoreFailedSources=true'], name + '-tests')
    receipt = dict(ok=True, repo=repo, base=git(root,'rev-parse','HEAD').decode().strip(), sourceDigest=source_digest(root), artifacts=artifacts, commands=commands)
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
