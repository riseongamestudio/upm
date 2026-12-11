# Contributing to RiseOn UPM

This document is for pack authors, reviewers, and tooling maintainers. The public rules are revision 1 and live with `tools/riseon/__init__.py`. Integrations pin the documentation, reusable workflows, and tooling to the same full commit SHA. The revision defines the contract; the SHA identifies the exact code that runs. Update pins only through a reviewed diff.

## Before submitting changes

1. Read [code](docs/standards/code.md), [optional modules](docs/standards/modules.md), [Editor UI](docs/standards/editor-ui.md), [documentation](docs/standards/documentation.md), [release](docs/standards/release.md), and [access](docs/access.md).
2. Use Python 3.11+ and a UPM clone at the pinned revision. Install the pinned dependencies with `python -m pip install -r <clone-upm>/tools/riseon/requirements.txt` before calling the CLI; use `python3 -m pip` on Linux. Invoke Python directly from PowerShell on Windows and use `python3` on Linux.
3. Add `riseon-pack.json` to every pack repository. A single-package repository uses `path: "."`; a monorepo has one directory level. The configuration must match the real `package.json` files, tree, and namespaces:

```json
{
  "schemaVersion": 1,
  "repository": "riseongamestudio/Firebase",
  "packages": [
    {"name": "com.riseon.firebase", "path": "Core", "namespace": "RiseOn.Firebase"},
    {"name": "com.riseon.firebase.remoteconfig", "path": "RemoteConfig", "namespace": "RiseOn.Firebase.RemoteConfig"}
  ]
}
```

4. Stage new source files with `git add` before checking the worktree. In a Git repository the index identifies pack files; the validator reads current bytes, including unstaged edits, and excludes deleted files. Tracked files are checked even when ignored or stored under a cache/temp-named directory. Untracked tooling checkouts, caches, and temporary workspace files are not pack source. Check the worktree and Git bytes independently:

```powershell
$reports = Join-Path ([IO.Path]::GetTempPath()) ("riseon-check-" + [guid]::NewGuid())
New-Item -ItemType Directory -Path $reports | Out-Null
python <clone-upm>/tools/riseon/cli.py check --root <repo-pack> --all --worktree --repository <owner/repo> --json-output "$reports/worktree.json" --annotations "$reports/worktree.annotations"
python <clone-upm>/tools/riseon/cli.py check --root <repo-pack> --all --ref HEAD --repository <owner/repo> --json-output "$reports/blobs.json"
```

Keep reports outside every repository and package; do not add reports or generated metadata to an archive.

5. Create a [new sandbox](docs/sandbox.md) and test both without Odin and with Odin. UI changes include the required screenshots and interactions; native changes include the target build and device evidence. Lint and compilation do not prove UI or native runtime acceptance.
6. Record user-visible changes in the `[Unreleased]` section of the English CHANGELOG. Group migration instructions under "Upgrade" when needed; do not put internal byte or tooling details in a pack CHANGELOG unless users observe the difference. Public API or serialized-data changes include upgrade steps, types/GUIDs, field keys, and prefab override `propertyPath`; use the highest required package version. Byte-only implementation work does not raise the package version.
7. Review concept/interface/base/`Concretes` layout, `SetupEditor`/`Reset`, inheritance hooks, and symmetric API families against the code standard. Check the English `package.json.description`, English GitHub About text, and functional topics without dependency names against the documentation standard. Check public/protected APIs against consumers and extension contracts, error and SDK-code tables, data readers/writers, value-preserving migration, and idempotence. `R_*` is review evidence, not proof of a machine-detected violation.
8. Stage exactly the files owned by the task and use the repository's `+Add`, `-Remove`, or `~` prefix with the product name. Keep one package per commit, including generated files that belong to it, and do not rewrite another author's history. Direct project-owner instructions may require a specific trailer for that task only.

## Tooling checks

Tooling, tests, and checking commands must not change machine-wide or account-wide settings. Route all dotnet invocations through `dotnet_env`; real-tool tests use `guard_user_wide_state`; environment and Git configuration apply only to child processes. The RiseOn command removes only the obsolete analyzer PATH/profile entries created by the old version, once per machine, and reports the count on stderr.

Editor tests on Windows use [hiddendesk](tools/hiddendesk/README.md) according to the [Editor UI standard](docs/standards/editor-ui.md).

Pack analyzers follow the [analyzer guide](docs/analyzers.md), declare input/output/scope and IDs in `riseon-pack.json`, and run both static checks and `analyzers check`. Review requires a committed parity DLL and passing semantic tests before release. Update the launcher, bundle pin, and caller workflow together when integrating tooling.

The helper build uses .NET SDK 8.0.408 through `RISEON_ANALYZER_DOTNET`. Keep analyzer `DebugType=none`; update golden hashes only after comparing bytes between local Windows and CI runners. Tooling changes install dependencies with `python -m pip install -r tools/riseon/requirements.txt`, then run `python -m unittest discover -s tests -v`. CI runs fixtures on Windows, Linux, and macOS with Python 3.11. Pack workflows call the approved `pack-lint.yml` SHA and pass the same `tooling-sha`; lint has read-only contents permission and never uses `pull_request_target`.

The source reader and reusable workflow keep the `test_ci_checkout` fixture in `tools/test_fixtures.py`. It models a consumer workspace with committed root/monorepo source, a nested tooling checkout, and untracked cache/temp paths. It runs the raw-ref and worktree commands from the workflow, validates reports, and confirms that the checkout is unchanged. Keep failures for untracked source, invalid bytes, and newly staged files covered.

The tooling provides validation, harness, init, and publishing commands. Publishers run the same validator on the raw tag and final tgz before create/upload; index maintainers use `semver.parse`, `semver.version_order`, and `semver.asset_identity` from the shared module. Validate parser and consumer integration before declaring the pipeline complete; publisher checks do not prove Index or Pages execution.

## Repository metadata

Pack manifests are the source of truth for public repository description, topics, and homepage. Validate or apply the projection with:

```text
python tools/riseon/cli.py repo-meta --check --repo <RepoName>
python tools/riseon/cli.py repo-meta --apply --repo <RepoName>
python tools/riseon/cli.py repo-meta --check --all
```

`package.json.description` must be a non-empty English sentence and `keywords` must contain lowercase domain terms. Repositories without a package manifest use a validated, repository-owned `repo-meta.json`. Topics always include `unity` and `upm`; `openupm` and its homepage are used only after an OpenUPM lookup confirms registration. README, CHANGELOG, and CONTRIBUTING are English documentation for pack users and maintainers. Use `--local --root <checkout>` only for an explicit single-repository worktree check; the default reads the repository's remote default branch.

The tooling owns the infrastructure topics `unity`, `upm`, and `openupm`; package keywords supply only domain topics. A monorepo homepage targets a package whose registration was confirmed. All configured package paths must remain inside the repository, including after resolving local filesystem links. Both source modes select `riseon-pack.json`, then `repo-meta.json`, then `package.json`, and propagate malformed or unreadable sources instead of falling back.
# Package naming for the joint release wave

Package, repository, namespace, and assembly names are singular; `ads` and
`analytics` retain their established forms. A package's static Boot entry uses
the exact package segments in order plus `Sdk`, with canonical brand casing.
Use `tools/rename/README.md` and its single mapping table for existing packages.
Do not add compatibility aliases or hand-edit stale rename branches.
