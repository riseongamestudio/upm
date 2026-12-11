"""Discover derived-artifact obligations independently of the recipe allowlist."""
from pathlib import PurePosixPath
import xml.etree.ElementTree as ET


BUILD_INPUTS = {'.cs', '.csproj', '.props', '.targets', '.json', '.rsp'}


def inventory(files):
    """Unity's RoslynAnalyzer label is authoritative for shipped analyzers.

    Source roots come from Generator~/Analyzer~ folders and Roslyn projects,
    including projects outside the conventional folders. XML parsing avoids
    relying on attribute order, quote style or MSBuild's XML namespace.
    """
    roots, outputs = set(), set()
    for path, raw in files.items():
        parts = PurePosixPath(path).parts
        for i, part in enumerate(parts[:-1]):
            if part.casefold() in {'generator~', 'analyzer~'}:
                roots.add('/'.join(parts[:i + 1]))
        if path.endswith('.csproj'):
            project = ET.fromstring(raw)
            if any(node.tag.rsplit('}', 1)[-1] == 'PackageReference' and
                   node.get('Include', node.get('Update', '')).startswith('Microsoft.CodeAnalysis')
                   for node in project.iter()):
                roots.add(str(PurePosixPath(path).parent))
        if path.endswith('.dll.meta'):
            # Unity serializes labels as a block sequence. Do not infer analyzer
            # identity from a DLL filename (many retain their historical name).
            lines = raw.decode('utf-8-sig').splitlines()
            for i, line in enumerate(lines):
                if line.strip() == 'labels:':
                    labels = []
                    for item in lines[i + 1:]:
                        if not item.lstrip().startswith('- '):
                            break
                        labels.append(item.strip()[2:].strip().strip('\"\''))
                    if 'RoslynAnalyzer' in labels:
                        outputs.add(path[:-5])
    inputs = {path for path in files if PurePosixPath(path).suffix in BUILD_INPUTS and
              any(root == '.' or path.startswith(root + '/') for root in roots)}
    # Root/shared MSBuild configuration can affect any analyzer project.
    inputs.update(path for path in files if PurePosixPath(path).name == 'global.json' or
                  PurePosixPath(path).suffix in {'.props', '.targets'})
    return inputs, outputs


def requirements(before, mapped, actual):
    """A changed source or shipped binary requires every analyzer in that repo.

    Conservative repo-level invalidation avoids pretending to evaluate MSBuild
    imports, conditions or shared Compile items in Python. MSBuild owns builds.
    """
    old_inputs, old_outputs = inventory(before)
    inputs, outputs = inventory(mapped)
    _, actual_outputs = inventory(actual)
    changed = {p for p in old_inputs | inputs | outputs | actual_outputs
               if before.get(p) != mapped.get(p) or mapped.get(p) != actual.get(p)}
    return dict(changedInputs=sorted(changed), requiredOutputs=sorted(outputs | actual_outputs) if changed else [])


def coverage(requirement, recipes):
    outputs = [recipe['output'] for recipe in recipes]
    errors = ['Missing generator recipe: ' + path for path in requirement['requiredOutputs'] if path not in outputs]
    errors += ['Duplicate generator recipe: ' + path for path in sorted(set(outputs)) if outputs.count(path) > 1]
    if requirement['changedInputs'] and not requirement['requiredOutputs']:
        errors.append('Changed generator inputs have no shipped RoslynAnalyzer artifact')
    return errors
