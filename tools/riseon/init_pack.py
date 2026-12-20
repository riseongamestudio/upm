"""Initialize one root package or one-level monorepo package from a pinned skeleton."""
import base64
import json
from pathlib import Path
import re
import urllib.parse

from . import bytes_format, config, semver
from .file_identity import file_identity
from .release import ReleaseError, atomic, dump, git, output_command, replace_text, sha, urls
from .validate import read_ref

FILES = (
    "package.json", "README.md", "CHANGELOG.md", "LICENSE.md",
    "Runtime/RiseOn.PackageName.asmdef", "Editor/Requirements/RiseOn.PackageName.Requirements.asmdef",
    "Editor/Requirements/OdinInspector.cs",
)
ROOT_FILES = (".gitignore",)


def workflow(tooling_sha, kind):
    name = "Release" if kind == "release" else "Pack lint"
    trigger = '  push:\n    tags: ["**"]' if kind == "release" else '  push:\n    branches: ["**"]\n  pull_request:'
    permissions = "write" if kind == "release" else "read"
    inherit = "\n    secrets: inherit" if kind == "release" else ""
    return (f"name: {name}\non:\n{trigger}\npermissions:\n  contents: {permissions}\njobs:\n  {kind}:\n"
            f"    uses: riseongamestudio/upm/.github/workflows/pack-{kind}.yml@{tooling_sha}\n"
            f"    with:\n      tooling-sha: {tooling_sha}{inherit}\n").encode()


def validate_input(args):
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", args.repo):
        raise ReleaseError("E_INIT_INPUT", "Expected --repo owner/repo", 2)
    if not re.fullmatch(r"com\.riseon\.[a-z0-9][a-z0-9._-]*", args.package):
        raise ReleaseError("E_INIT_INPUT", "Expected com.riseon.* package ID", 2)
    folder = config.package_path(args.path)
    if folder != "." and (re.search(r'[<>:"|?*\x00-\x1f]', folder) or folder.endswith((".", " ")) or
        re.fullmatch(r"(?i)(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?", folder)):
        raise ReleaseError("E_INIT_INPUT", "Package folder must also be valid on Windows", 2)
    entry = {"schemaVersion": 1, "repository": args.repo, "description": args.description.strip(),
             "packages": [{"name": args.package, "path": folder, "namespace": args.namespace}]}
    config.load(dump(entry))
    semver.parse(args.version)
    if not args.description.strip() or re.search(r"PackageName|packagename|TODO|YYYY-MM-DD", args.description):
        raise ReleaseError("E_INIT_INPUT", "Provide the package's actual --description", 2)
    for value in (args.template_sha, args.tooling_sha):
        if not re.fullmatch(r"[0-9a-f]{40}", value):
            raise ReleaseError("E_INIT_PIN", "Template and tooling pins must be full commit SHAs", 2)
    return entry


def build(args):
    settings = validate_input(args)
    files = read_ref(args.template_root, args.template_sha)
    if any(path.endswith(".meta") for path in files):
        raise ReleaseError("E_INIT_META_PRESENT", "Pinned template contains .meta; choose a GUID-free skeleton", 3)
    if config.json_object(files.get("package.json", b"{}" )).get("name") != "com.riseon.packagename":
        raise ReleaseError("E_INIT_TEMPLATE", "Pinned source is not the PackageName skeleton", 3)
    missing = set(FILES + ROOT_FILES) - files.keys()
    if missing:
        raise ReleaseError("E_INIT_TEMPLATE", "Missing whitelisted skeleton files: " + ", ".join(sorted(missing)), 3)
    prefix = "" if args.path == "." else args.path + "/"
    output, normalized = {path: files[path] for path in ROOT_FILES}, []
    if ".npmignore" in files:
        output[prefix + ".npmignore"] = files[".npmignore"]
    for path in FILES:
        data = files[path]
        if path.endswith(".cs") and bytes_format.inspect(data):
            if not args.normalize_template:
                raise ReleaseError("E_INIT_FORMAT", f"{path}: template bytes violate C# rules; review --normalize-template diff", 3)
            data = bytes_format.canonical(data)
            normalized.append(path)
        data.decode("utf-8-sig")
        data = data.replace(b"RiseOn.PackageName", args.namespace.encode()).replace(b"com.riseon.packagename", args.package.encode())
        data = data.replace(b"PackageName", args.namespace.removeprefix("RiseOn.").encode())
        dest = path.replace("RiseOn.PackageName", args.namespace)
        output[prefix + dest] = data
    path = prefix + "package.json"
    manifest = config.json_object(output[path])
    manifest.update(name=args.package, version=args.version, description=args.description,
                    displayName=args.display_name or args.namespace.replace(".", " "),
                    unity=config.UNITY_MINIMUM, unityRelease=config.UNITY_RELEASE)
    # Drop skeleton labels; preserve usable keywords owned by the pinned source.
    placeholders = {"template", "packagename"}
    reserved = {"unity", "upm", "openupm", "package"}
    keywords = [key for key in manifest.get("keywords", [])
                if isinstance(key, str) and re.fullmatch(r"[a-z0-9][a-z0-9-]*", key)
                and key not in placeholders]
    if not any(key not in reserved for key in keywords):
        domain = re.sub(r"[^a-z0-9]+", "-", args.namespace.removeprefix("RiseOn.").lower()).strip("-")
        if not domain or domain in reserved | placeholders:
            domain = re.sub(r"[^a-z0-9]+", "-", args.package.removeprefix("com.riseon.")).strip("-")
        if domain in reserved | placeholders:
            domain = "riseon-" + domain
        keywords.append(domain)
    manifest["keywords"] = keywords
    manifest["documentationUrl"], manifest["repository"] = urls(args.repo, args.package, args.version, args.path)
    output[path] = replace_text(output[path], json.dumps(manifest, ensure_ascii=False, indent=2))
    path = prefix + "README.md"
    data = output[path]
    text = data.decode("utf-8-sig")
    # Repository and namespace are independent; replace only the skeleton's installation examples.
    previous_repo = "https://github.com/riseongamestudio/" + args.namespace.removeprefix("RiseOn.")
    git_url = "https://github.com/" + args.repo + ".git" + ("?path=/" + urllib.parse.quote(args.path) if args.path != "." else "")
    text = text.replace(previous_repo + ".git", git_url)
    local_install = "file:D:/clones/" + args.repo.split("/")[1] + ("/" + args.path if args.path != "." else "")
    for placeholder in (
        "file:D:/path/to/" + args.namespace.removeprefix("RiseOn."),
        "file:D:/path/to/PackageName",
        "file:D:/clones/PackageTemplate",
    ):
        text = text.replace(placeholder, local_install)
    pattern = r'"' + re.escape(args.package) + r'"\s*:\s*"[0-9][^"]*"'
    matches = list(re.finditer(pattern, text))
    if len(matches) != 1 and "<!-- riseon:self-install -->" not in text:
        raise ReleaseError("E_INIT_TEMPLATE", "Skeleton README needs one registry install entry or self-install marker", 3)
    text = re.sub(pattern, lambda _: f'"{args.package}": "{args.version}"', text)
    if "<!-- riseon:self-install -->" not in text:
        # Wrap the full JSON fence, so release replaces only the marked installation block.
        position = text.index('"' + args.package + '": "' + args.version + '"')
        fence = text.rfind("```", 0, position)
        end = text.index("```", position) + 3
        text = text[:fence] + "<!-- riseon:self-install -->\n" + text[fence:end] + "\n<!-- /riseon:self-install -->" + text[end:]
    output[path] = replace_text(data, text)
    path = prefix + "CHANGELOG.md"
    output[path] = replace_text(output[path], "# Change log\n\n## [Unreleased]\n\n<!-- Record package changes and migration notes here. -->\n")
    return settings, output, normalized


def root_readme(settings):
    text = "# " + settings["repository"].split("/")[1] + "\n\nChoose a package from the table below.\n\n| Package | Documentation |\n|---|---|\n"
    for pack in settings["packages"]:
        text += f"| `{pack['name']}` | [{pack['path']}]({urllib.parse.quote(pack['path'])}/README.md) |\n"
    return text.encode()


def same_generated_text(path, previous, expected):
    if previous is None:
        return False
    if path.endswith(".cs"):
        return previous == expected
    return previous.replace(b"\r\n", b"\n") == expected.replace(b"\r\n", b"\n")


def initialize(args):
    settings, output, normalized = build(args)
    if args.root.is_symlink():
        raise ReleaseError("E_INIT_PATH", "Destination cannot be a symlink")
    root = args.root.resolve()
    if root.is_symlink():
        raise ReleaseError("E_INIT_PATH", "Destination cannot be a symlink")
    existing = root / "riseon-pack.json"
    editable = set()
    if existing.exists():
        old_settings = config.load(existing.read_bytes())
        if old_settings["repository"] != args.repo:
            raise ReleaseError("E_INIT_REPOSITORY", "Existing repository differs")
        matching = [p for p in old_settings["packages"] if p["name"] == args.package or file_identity(p["path"], root) == file_identity(args.path, root)]
        if matching:
            if matching != settings["packages"]:
                raise ReleaseError("E_INIT_COLLISION", "Existing package ID/path differs")
            settings = old_settings
        elif args.add_package:
            settings = dict(old_settings, packages=old_settings["packages"] + settings["packages"])
            config.load(dump(settings))
            editable.add("riseon-pack.json")
            if args.path != ".":
                expected = root_readme(old_settings)
                if not (root / "README.md").is_file() or not same_generated_text("README.md", (root / "README.md").read_bytes(), expected):
                    raise ReleaseError("E_INIT_COLLISION", "Root README has custom content; merge the package table manually")
                editable.add("README.md")
        else:
            raise ReleaseError("E_INIT_COLLISION", "Use --add-package for an existing monorepo")
    elif args.add_package:
        raise ReleaseError("E_INIT_CONFIG", "--add-package needs an initialized monorepo")
    output["riseon-pack.json"] = dump(settings)
    output[".github/workflows/release.yml"] = workflow(args.tooling_sha, "release")
    output[".github/workflows/lint.yml"] = workflow(args.tooling_sha, "lint")
    output["CONTRIBUTING.md"] = ("# Contributing\n\nAuthors and reviewers read the [RiseOn contribution rules](https://github.com/riseongamestudio/upm/blob/" + args.tooling_sha + "/CONTRIBUTING.md), validate the sandbox, and record package changes in CHANGELOG before release. All user-facing documentation, including CONTRIBUTING, is written in English. Odin Inspector is required in every RiseOn project; install the licensed SDK before opening Unity.\n").encode()
    output[".gitattributes"] = b"*.cs -text whitespace=cr-at-eol\n/tools/riseon.py -text\n"
    output[".editorconfig"] = b"root = true\n\n[*.cs]\ncharset = utf-8-bom\nend_of_line = crlf\ninsert_final_newline = false\n\n[*.{prefab,asset,unity,mat,controller,anim,overridecontroller,mask,playable,rendertexture,guiskin,physicmaterial,physicsmaterial2d,flare,lighting,terrainlayer,spriteatlas,preset,meta,uxml,uss}]\ncharset = utf-8\ninsert_final_newline = true\n"
    if args.path != ".":
        output["README.md"] = root_readme(settings)
        output["LICENSE.md"] = output[args.path + "/LICENSE.md"]
    old, changes = {}, {}
    for relative, data in output.items():
        destination = root / relative
        if not file_identity(destination, root).is_relative_to(file_identity(root, root)):
            raise ReleaseError("E_INIT_PATH", f"Destination escapes root: {relative}")
        for parent in [destination, *destination.parents]:
            if parent == root.parent:
                break
            if parent.is_symlink():
                raise ReleaseError("E_INIT_PATH", f"Symlink destination: {relative}")
        previous = destination.read_bytes() if destination.is_file() else None
        if destination.exists() and not destination.is_file():
            raise ReleaseError("E_INIT_COLLISION", f"Not a regular file: {relative}")
        if same_generated_text(relative, previous, data):
            continue
        if previous is not None and relative not in editable:
            raise ReleaseError("E_INIT_COLLISION", f"Refusing to overwrite {relative}")
        old[relative], changes[relative] = previous, data
    state = {"schemaVersion": 1, "state": "PLANNED", "templateSha": args.template_sha, "toolingSha": args.tooling_sha,
             "package": args.package, "path": args.path, "normalized": normalized,
             "files": {p: {"before": sha(old[p]) if old[p] is not None else None, "after": sha(data)} for p, data in changes.items()},
             "next": ["Review README descriptions and write Unreleased notes", "Generate meta in a new sandbox", "Run validator and Unity profiles", "Register repository ownership with registry maintainer"]}
    if args.dry_run:
        return dict(state, state="DRY_RUN")
    if not changes:
        result = dict(state, state="ALREADY_INITIALIZED")
        return _finish(args, root, result)
    journal = root / ".riseon-state/init.json"
    if not file_identity(journal, root).is_relative_to(file_identity(root, root)) or journal.parent.is_symlink() or journal.is_symlink():
        raise ReleaseError("E_INIT_PATH", "Transaction journal must stay within destination root")
    if journal.exists():
        prior = config.json_object(journal.read_bytes())
        if prior.get("state") not in ("COMPLETE", "ROLLED_BACK"):
            raise ReleaseError("E_INIT_TRANSACTION", "Inspect pending .riseon-state/init.json before retry")
    state["before"] = {p: base64.b64encode(data).decode() if data is not None else None for p, data in old.items()}
    state["state"] = "WRITING"
    atomic(journal, dump(state))
    applied = []
    try:
        for relative, data in changes.items():
            destination = root / relative
            now = destination.read_bytes() if destination.is_file() else None
            if now != old[relative]:
                raise ReleaseError("E_INIT_COLLISION", f"File changed during transaction: {relative}")
            atomic(destination, data)
            applied.append(relative)
        state["state"] = "COMPLETE"
        atomic(journal, dump(state))
    except (OSError, ValueError):
        for relative in reversed(applied):
            destination = root / relative
            if destination.read_bytes() != changes[relative]:
                raise ReleaseError("E_INIT_TRANSACTION", f"Concurrent change; inspect journal: {relative}")
            if old[relative] is None:
                destination.unlink()
            else:
                atomic(destination, old[relative])
        state["state"] = "ROLLED_BACK"
        atomic(journal, dump(state))
        raise
    result = {k: v for k, v in state.items() if k != "before"}
    return _finish(args, root, result)


def _finish(args, root, result):
    if getattr(args, "apply", False):
        try:
            from . import repo_meta
            owner, repository = args.repo.split("/", 1)
            if owner.casefold() != repo_meta.OWNER.casefold():
                raise ValueError("Metadata sync only supports the RiseOn organization")
            info = json.loads(repo_meta._run("gh", "api", f"repos/{args.repo}"))
            if info.get("full_name", "").casefold() != args.repo.casefold() or info.get("is_template") is not False:
                raise ValueError("Package initialization requires a verified non-template repository")
            expected = repo_meta.expected(repository, root, is_template=False)
            repo_meta._set(repository, expected)
            result["repoMeta"] = expected
        except Exception as error:
            raise ReleaseError("E_INIT_REPO_META", "Repository files were initialized but GitHub metadata apply failed: " + str(error), 3)
    return result


def add_commands(commands):
    parser = commands.add_parser("init", help="Create whitelisted skeleton files and synchronize repository metadata")
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--repo", required=True)
    parser.add_argument("--package", required=True)
    parser.add_argument("--namespace", required=True)
    parser.add_argument("--path", required=True)
    parser.add_argument("--version", default="1.0.0")
    parser.add_argument("--description", required=True)
    parser.add_argument("--display-name")
    parser.add_argument("--template-root", type=Path, required=True)
    parser.add_argument("--template-sha", required=True)
    parser.add_argument("--tooling-sha", required=True)
    parser.add_argument("--normalize-template", action="store_true", help="Explicitly normalize invalid skeleton C# bytes; report lists files")
    parser.add_argument("--add-package", action="store_true")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--apply", action="store_true")
    parser.set_defaults(func=output_command(initialize))
