"""Read push workflow coverage conservatively; unsupported syntax fails closed."""
import ast
import argparse
import copy
import itertools
import json
from pathlib import PurePosixPath
import posixpath
import re
import shlex
import xml.etree.ElementTree as ET

import yaml


class WorkflowError(ValueError):
    pass


class Loader(yaml.SafeLoader):
    # YAML 1.1 treats the Actions key `on` as a boolean.
    yaml_implicit_resolvers = copy.deepcopy(yaml.SafeLoader.yaml_implicit_resolvers)


for key, resolvers in Loader.yaml_implicit_resolvers.items():
    Loader.yaml_implicit_resolvers[key] = [(tag, exp) for tag, exp in resolvers if tag != "tag:yaml.org,2002:bool"]


def _mapping(loader, node, deep=False):
    result = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in result:
            raise WorkflowError(f"Duplicate workflow key: {key}")
        result[key] = loader.construct_object(value_node, deep=deep)
    return result


Loader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _mapping)


def parse(data):
    try:
        value = yaml.load(data.decode("utf-8-sig"), Loader=Loader)
    except (yaml.YAMLError, UnicodeError) as error:
        raise WorkflowError("Invalid workflow YAML") from error
    if not isinstance(value, dict) or not isinstance(value.get("jobs"), dict) or not value["jobs"]:
        raise WorkflowError("Workflow must declare jobs")
    return value


def definitions(files):
    return {p: parse(data) for p, data in sorted(files.items())
            if re.fullmatch(r"\.github/workflows/[^/]+\.ya?ml", p)}


def patterns(value, rules):
    if not isinstance(rules, list) or not all(isinstance(p, str) for p in rules):
        raise WorkflowError("Workflow filters must be arrays of literal patterns")
    selected = False
    for pattern in rules:
        negative = pattern.startswith("!")
        pattern = pattern.removeprefix("!")
        # fnmatch's * crosses slash. Ref filtering must not silently drop a run.
        if any(c in pattern for c in "[+\\"):
            raise WorkflowError("Unsupported workflow glob: " + pattern)
        regex = re.escape(pattern).replace(r"\*\*", ".*").replace(r"\*", "[^/]*").replace(r"\?", "[^/]")
        if re.fullmatch(regex, value):
            selected = not negative
    return selected


def push_enabled(workflow, ref, *, tag=False, changed=None):
    events = workflow.get("on")
    if isinstance(events, str):
        events = {events: None}
    elif isinstance(events, list):
        events = dict.fromkeys(events)
    if not isinstance(events, dict):
        raise WorkflowError("Workflow must declare on")
    if "push" not in events:
        return False
    filters = events["push"] or {}
    if not isinstance(filters, dict) or set(filters) - {"branches", "branches-ignore", "tags", "tags-ignore", "paths", "paths-ignore"}:
        raise WorkflowError("Unsupported push filters")
    for category in ("branches", "tags", "paths"):
        if category in filters and category + "-ignore" in filters:
            raise WorkflowError("Mutually exclusive push filters: " + category)
    key, other = ("tags", "branches") if tag else ("branches", "tags")
    if key not in filters and key + "-ignore" not in filters and (other in filters or other + "-ignore" in filters):
        return False
    if key in filters and not patterns(ref, filters[key]):
        return False
    if key + "-ignore" in filters and patterns(ref, filters[key + "-ignore"]):
        return False
    # Tags ignore paths. Without a complete push diff, include rather than omit.
    if not tag and changed is not None:
        if "paths" in filters and not any(patterns(p, filters["paths"]) for p in changed):
            return False
        if "paths-ignore" in filters and all(patterns(p, filters["paths-ignore"]) for p in changed):
            return False
    return True


def matrix(job):
    strategy = job.get("strategy", {})
    if not isinstance(strategy, dict):
        raise WorkflowError("Invalid job strategy")
    axes = strategy.get("matrix", {})
    if not isinstance(axes, dict):
        raise WorkflowError("Dynamic matrix requires a local equivalent")
    dimensions = {k: v for k, v in axes.items() if k not in ("include", "exclude")}
    for key in ("include", "exclude"):
        if not isinstance(axes.get(key, []), list) or not all(isinstance(row, dict) for row in axes.get(key, [])):
            raise WorkflowError("Matrix include/exclude must be arrays of objects")
    if any(not isinstance(v, list) or not v or len(v) > 64 for v in dimensions.values()):
        raise WorkflowError("Matrix axes must be nonempty literal arrays")
    if dimensions and __import__("math").prod(map(len, dimensions.values())) > 256:
        raise WorkflowError("Matrix exceeds 256 jobs")
    original = [dict(zip(dimensions, values)) for values in itertools.product(*dimensions.values())]
    rows = [dict(row) for row in original] if dimensions or not axes.get("include") else []
    for exclude in axes.get("exclude", []):
        if not isinstance(exclude, dict):
            raise WorkflowError("Invalid matrix exclusion")
        rows = [row for row in rows if not all(row.get(k) == v for k, v in exclude.items())]
    for extra in axes.get("include", []):
        if not isinstance(extra, dict):
            raise WorkflowError("Invalid matrix inclusion")
        targets = [i for i, row in enumerate(original) if dimensions and all(k not in row or row[k] == v for k, v in extra.items())]
        if targets:
            applied = False
            for row in rows:
                if any(all(row.get(k) == v for k, v in original[i].items()) for i in targets):
                    row.update(extra)
                    applied = True
            if not applied:
                rows.append(extra)
        else:
            rows.append(extra)
    return rows


def condition(value, context):
    """Evaluate repository/ref guards; unknown conditions require an adapter."""
    if value is None:
        return True
    value = str(value).strip()
    if value.startswith("${{") and value.endswith("}}"):
        value = value[3:-2].strip()
    if value in ("true", "always()", "success()", "success() || failure()"):
        return True
    if value == "false":
        return False
    prefix = re.fullmatch(r"(!?)startsWith\((github\.(?:ref|ref_name)),\s*'([^']*)'\)", value)
    if prefix and prefix[2] in context:
        result = str(context[prefix[2]]).startswith(prefix[3])
        return not result if prefix[1] else result
    match = re.fullmatch(r"(github\.(?:repository|ref|ref_name|ref_type)|runner\.os|matrix\.[\w-]+)\s*(==|!=)\s*'([^']*)'", value)
    if match and match[1] in context:
        return (context[match[1]] == match[3]) == (match[2] == "==")
    raise WorkflowError("No local equivalent for workflow condition: " + value)


def expand(value, context):
    if isinstance(value, str):
        def replace(match):
            key = match[1].strip()
            if key not in context:
                raise WorkflowError("No local equivalent for Actions expression: " + key)
            return str(context[key])
        return re.sub(r"\$\{\{(.*?)\}\}", replace, value)
    if isinstance(value, dict):
        return {k: expand(v, context) for k, v in value.items()}
    if isinstance(value, list):
        return [expand(v, context) for v in value]
    return value


def os_name(label):
    if isinstance(label, list) and all(isinstance(value, str) for value in label):
        labels = {value.lower() for value in label}
        operating_systems = labels & {"windows", "macos", "linux"}
        if "self-hosted" in labels and len(operating_systems) == 1:
            return operating_systems.pop()
    if isinstance(label, str):
        for prefix, name in (("windows-", "windows"), ("macos-", "macos"), ("ubuntu-", "linux")):
            if label.startswith(prefix):
                return name
    raise WorkflowError(f"No local OS equivalent for runner: {label!r}")


def test_projects(files):
    result = set()
    for path, data in files.items():
        if not path.lower().endswith(".csproj"):
            continue
        if any("test" in part.lower() or "contract" in part.lower() for part in PurePosixPath(path).parts):
            result.add(path)
            continue
        try:
            project = ET.fromstring(data)
        except ET.ParseError as error:
            raise WorkflowError("Invalid project XML: " + path) from error
        for node in project.iter():
            name = node.tag.rsplit("}", 1)[-1]
            if name in ("IsTestProject", "IsTestingPlatformApplication") and (node.text or "").strip().lower() not in ("", "false"):
                result.add(path)
            if name == "PackageReference" and node.get("Include", "").lower() in ("microsoft.net.test.sdk", "nunit", "xunit", "mstest.testframework"):
                result.add(path)
    return result


def shell_commands(source, cwd, shell="bash"):
    """Recognize a literal process list, not a general shell program."""
    result = []
    try:
        for line in source.splitlines():
            if shell == "pwsh" and line.lstrip().startswith(("'", '"')):
                return []  # A PowerShell string expression does not invoke a command.
            lexer = shlex.shlex(line, posix=True, punctuation_chars=";&|()<>")
            lexer.whitespace_split = True
            argv = list(lexer)
            if not argv:
                continue
            if any("$" in word for word in argv):
                raw = shlex.shlex(line, posix=False, punctuation_chars=";&|()<>")
                raw.whitespace_split = True
                quoted = list(raw)
                if len(quoted) != len(argv) or any("$" in word and
                        (not re.fullmatch(r"\$RUNNER_TEMP/[\w./-]+", word) or quoted[i] != '"' + word + '"')
                        for i, word in enumerate(argv)):
                    return []
            if argv[0] == "&":  # PowerShell's invocation operator.
                if shell != "pwsh":
                    return []
                argv = argv[1:]
            if (not argv or not (argv[0] in ("dotnet", "pwsh", "bash", "cmd") or
                                 re.fullmatch(r"python(?:\d+(?:\.\d+)*)?(?:\.exe)?", argv[0]) or
                                 argv[0].endswith((".py", ".ps1", ".sh", ".cmd"))) or
                    any(any(c in word for c in "`;&|()<>{}") for word in argv)):
                return []
            result.append((argv, cwd, shell))
    except ValueError:
        return []
    if len(result) > 1 and any(argv[0].endswith((".py", ".ps1", ".sh", ".cmd")) for argv, _, _ in result):
        return []
    return result


def python_commands(source, cwd):
    """Use Python syntax, never interpret strings or function bodies as shell."""
    try:
        tree = ast.parse(source)
        imports, result = {}, []
        def block(nodes):
            for node in nodes:
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        imports[alias.asname or alias.name] = alias.name
                elif isinstance(node, ast.ImportFrom) and node.module == "subprocess" and not node.level:
                    for alias in node.names:
                        imports[alias.asname or alias.name] = "subprocess." + alias.name
                elif isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
                    continue
                elif (isinstance(node, ast.If) and ast.dump(node.test) ==
                      ast.dump(ast.parse("__name__ == '__main__'", mode="eval").body)):
                    block(node.body)
                elif isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
                    call = node.value
                    name = (imports.get(call.func.id) if isinstance(call.func, ast.Name) else
                            imports.get(call.func.value.id, "") + "." + call.func.attr
                            if isinstance(call.func, ast.Attribute) and isinstance(call.func.value, ast.Name) else None)
                    if name not in ("subprocess.run", "subprocess.check_call", "subprocess.check_output") or len(call.args) != 1:
                        raise ValueError("Dynamic Python execution requires a direct workflow command")
                    argv = ast.literal_eval(call.args[0])
                    options = {k.arg: ast.literal_eval(k.value) for k in call.keywords}
                    if (not isinstance(argv, (list, tuple)) or not argv or not all(isinstance(v, str) for v in argv) or
                            set(options) - {"check", "cwd", "timeout"} or
                            (name == "subprocess.run" and options.get("check") is not True)):
                        raise ValueError("Python subprocess must execute literal argv and propagate failure")
                    directory = options.get("cwd", ".")
                    if not isinstance(directory, str):
                        raise ValueError("Python working directory must be literal")
                    result.append((list(argv), posixpath.normpath(cwd + "/" + directory), None))
                else:
                    raise ValueError("Python control flow requires a direct workflow command")
        block(tree.body)
        return result
    except (SyntaxError, ValueError, TypeError):
        return []


def dotnet_project(argv):
    """Parse a supported SDK execution contract, excluding help/list/app modes."""
    if argv[:3] == ["dotnet", "run", "--project"] and len(argv) >= 4:
        project, options = argv[3], argv[4:]
    elif argv[:2] == ["dotnet", "test"] and len(argv) >= 3:
        project, options = argv[2], argv[3:]
    else:
        return None
    if project.startswith("~") or not re.fullmatch(r"[\w ./~+-]+\.csproj", project):
        return None
    parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False, exit_on_error=False)
    for long, short in (("configuration", "c"), ("framework", "f"), ("runtime", "r"), ("verbosity", "v"), ("arch", "a")):
        parser.add_argument("--" + long, "-" + short)
    parser.add_argument("--os")
    parser.add_argument("--no-build", action="store_true")
    parser.add_argument("--no-restore", action="store_true")
    try:
        _, unknown = parser.parse_known_args(options)
    except argparse.ArgumentError:
        return None
    return None if unknown else project


def vstest_project(files, path):
    """Recognize a literal VSTest project, not a successful no-op SDK target."""
    if path not in files:
        return False
    try:
        project = ET.fromstring(files[path])
    except ET.ParseError:
        return False
    if project.tag != "Project" or project.attrib != {"Sdk": "Microsoft.NET.Sdk"}:
        return False
    # Imports and custom targets can replace VSTest or its classification. We do
    # not evaluate MSBuild; these projects need a supported execution adapter.
    for parent in PurePosixPath(path).parents:
        if any(str(parent / name) in files for name in ("Directory.Build.props", "Directory.Build.targets", "Directory.Packages.props")):
            return False
        global_path = str(parent / "global.json")
        if global_path in files:
            try:
                if json.loads(files[global_path]).get("test", {}).get("runner", "VSTest") != "VSTest":
                    return False
            except (ValueError, AttributeError, TypeError):
                return False
    properties, packages = {}, set()
    for group in project:
        if group.tag not in ("PropertyGroup", "ItemGroup") or group.attrib:
            return False
        for node in group:
            if node.attrib.get("Condition") or any("$(" in value or "@(" in value for value in node.attrib.values()):
                return False
            if group.tag == "PropertyGroup":
                value = (node.text or "").strip()
                if node.attrib or list(node) or "$(" in value or "@(" in value or node.tag.lower() in properties:
                    return False
                properties[node.tag.lower()] = value.lower()
            elif node.tag == "PackageReference":
                # Excluding build/runtime assets can remove the SDK or adapter.
                if set(node.attrib) - {"Include", "Version", "PrivateAssets"} or list(node):
                    return False
                packages.add(node.get("Include", "").lower())
            elif node.tag not in ("Compile", "ProjectReference", "Reference", "None", "Content", "EmbeddedResource"):
                return False
    if properties.get("istestproject", "true") != "true":
        return False
    # Package references do not prove that a console contract's Main executes.
    if properties.get("outputtype", "library") != "library":
        return False
    if any(key.startswith(("vstest", "testingplatform", "istestingplatform", "importdirectory")) for key in properties):
        return False
    adapters = ({"nunit", "nunit3testadapter"}, {"xunit", "xunit.runner.visualstudio"},
                {"mstest.testframework", "mstest.testadapter"})
    return "microsoft.net.test.sdk" in packages and any(pair <= packages for pair in adapters)


def executed_projects(files, commands):
    """Recognize explicit execution contracts; arbitrary program text proves none."""
    found, visited = set(), set()
    pending = []
    for item in commands:
        if isinstance(item, dict):
            source, cwd, shell = item["run"], item.get("cwd", "."), item.get("shell")
        else:
            source, cwd, shell = item, ".", None
        pending.extend(python_commands(source, cwd) if shell == "python" else shell_commands(source, cwd, shell or "bash"))
    while pending:
        argv, cwd, invoking_shell = pending.pop()
        project = dotnet_project(argv)
        if project:
            path = posixpath.normpath(cwd + "/" + project.replace("\\", "/"))
            if argv[1] == "run" or vstest_project(files, path):
                found.add(path)
        command = list(argv)
        interpreter = None
        if command and (re.fullmatch(r"python(?:\d+(?:\.\d+)*)?(?:\.exe)?", command[0]) or command[0] in ("pwsh", "bash", "cmd")):
            interpreter = "python" if command[0].startswith("python") else command[0]
            command.pop(0)
            while command and command[0].lower() in ("-b", "-noprofile", "-noninteractive", "-file", "--noprofile", "--norc", "/c"):
                command.pop(0)
        # This tooling entrypoint owns the declared analyzer execution contract.
        entrypoints = {"tools/riseon.py", "tools/riseon/cli.py", ".upm/tools/riseon.py", ".upm/tools/riseon/cli.py"}
        analyzer = command[1:] if interpreter == "python" and command and posixpath.normpath(command[0]) in entrypoints else []
        if len(analyzer) >= 2 and analyzer[:2] in (["analyzers", "check"], ["analyzers", "build"]) and "riseon-pack.json" in files:
            from .analyzers import execution_projects
            found.update(execution_projects(files, analyzer, cwd))
        if not command:
            continue
        path = posixpath.normpath(cwd + "/" + command[0].replace("\\", "/"))
        # A suffix does not choose the interpreter: Python may run a .ps1 file,
        # and an executable .py/.sh can have an unrelated shebang.
        language = interpreter or ("pwsh" if invoking_shell == "pwsh" and path.endswith(".ps1") else
                                   "cmd" if invoking_shell == "pwsh" and path.endswith(".cmd") else None)
        identity = path, cwd, language
        if path not in files or identity in visited or not path.endswith((".py", ".ps1", ".sh", ".cmd")):
            continue
        visited.add(identity)
        source = files[path].decode("utf-8-sig")
        if language is not None:
            pending.extend(python_commands(source, cwd) if language == "python" else shell_commands(source, cwd, language))
    return found


def coverage(files, commands):
    return sorted(test_projects(files) - executed_projects(files, commands))


def static_check(files, report):
    try:
        workflows = definitions(files)
        from .prepush import inventory
        settings = json.loads(files.get("riseon-pack.json", b'{}'))
        if not isinstance(settings, dict):
            raise WorkflowError("riseon-pack.json must be an object")
        commands = []
        if any(push_enabled(workflow, ref, tag=is_tag)
               for workflow in workflows.values()
               for ref, is_tag in (("main", False), ("v1.0.0", True))):
            # Use exactly the same expansion and step guards as execution,
            # including nested reusable workflows at their immutable pins.
            jobs, _ = inventory(files, settings.get("repository", "owner/repo"), "0" * 40,
                                tag="v1.0.0", check_coverage=False, replay=False)
            commands = [command for job in jobs for command in job["commands"]]
        for path in coverage(files, commands):
            report.add("E_TEST_WORKFLOW", path, "Test/contract project has no push workflow executing dotnet run or a supported dotnet test runner")
    except (WorkflowError, ValueError, TypeError, KeyError) as error:
        report.add("E_WORKFLOW", ".github/workflows", str(error))
