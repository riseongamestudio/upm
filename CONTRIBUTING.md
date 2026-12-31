# Contributing to RiseOn UPM

This repository contains the shared validator, Unity gate harness, reusable workflows and publisher used by RiseOn packages. Pin a reviewed full tooling SHA in each package caller; do not use a moving branch or tag.

## Lean release flow

1. Commit the package source and metadata, then run the consolidated lint once. It checks the immutable raw ref and current worktree, workflow coverage, metadata, dependency closure, byte rules and analyzer declarations in one report:

   ```text
   python <upm>/tools/riseon/cli.py lint --root <pack> --ref HEAD --repository <owner/repo> --network
   ```

2. Select PATCH, MINOR or MAJOR risk. Run one batched Unity gate for the changed risk path, with one fresh Odin and one fresh no-Odin consumer before release. Keep the single session receipt with the review.

3. Push the candidate commit to `rc/<version>` and wait for every hosted workflow on that exact SHA. Run a native job locally only when it declares a self-hosted runner:

   ```text
   python <upm>/tools/riseon/cli.py prepush --root <repo> --hosted --version <version>
   ```

   Do not repeat green jobs. Preserve a failed receipt, fix its root cause, and rerun only that step.

4. Create one immutable release-plan/archive receipt and pass it to `pack_release.py`. The hosted release consumes that receipt; it does not re-run source/archive validation. Pack release workflows are disabled for `rc/**`; lint and generator workflows may still run there.

Budgets are less than 30 minutes wall for PATCH and less than two hours per pack for MINOR/MAJOR. Device or native checks are conditional on the package acceptance contract. Reviewers read code and receipts first and replay only a suspected defect.

## When a standard gets a new rule

Whoever writes the rule into `docs/standards` checks every released pack against it in the same round, not only the pack at hand. They give the owner a list: which packs already follow it, which do not, and what is missing. The packs that do not are fixed in that round, or the owner decides to leave them.

## Tooling tests

Use Python 3.11+ and run:

```text
python -m unittest discover -s tests -v
```

Tests must use the tooling's isolated .NET environment and must not change account-wide settings. New text is UTF-8; read bytes back after writing it.

## Repository metadata

Pack manifests are the source of truth for public repository description, topics, and homepage. Validate or apply the projection with:

```text
python tools/riseon/cli.py repo-meta --check --repo <RepoName>
python tools/riseon/cli.py repo-meta --apply --repo <RepoName>
python tools/riseon/cli.py repo-meta --check --all
```

`package.json.description` must be a non-empty English sentence and `keywords` must contain lowercase domain terms. Repositories without a package manifest use a validated, repository-owned `repo-meta.json`. Manifest topics always include `unity`, `upm`, and `package`; `openupm` and its homepage are used only after an OpenUPM lookup confirms registration. README, CHANGELOG, and CONTRIBUTING are English documentation for pack users and maintainers. Use `--local --root <checkout>` only for an explicit single-repository worktree check; the default reads the repository's remote default branch.

The tooling owns the infrastructure topics `unity`, `upm`, `openupm`, `package`, and the suppressed legacy `mirror`; package keywords supply only domain topics. A monorepo homepage targets a package whose registration was confirmed. All configured package paths must remain inside the repository, including after resolving local filesystem links. Both source modes select `riseon-pack.json`, then `repo-meta.json`, then `package.json`, and propagate malformed or unreadable sources instead of falling back.

See [batched Unity operations](docs/lean-unity-gate.md) for typed plans, focused test filters, per-target expectations and receipt requirements.

# Package naming for the joint release wave

Package, repository, namespace, and assembly names are singular; `ads` and
`analytics` retain their established forms. A package's static Boot entry uses
the exact package segments in order plus `Sdk`, with canonical brand casing.
Use `tools/rename/README.md` and its single mapping table for existing packages.
Do not add compatibility aliases or hand-edit stale rename branches.

The topic `mirror` is not published. A legacy repository-owned `repo-meta.json` declaring it is projected to `package`; explicit package-only metadata is also valid and preserves its declared topics. Generic `template` metadata, registry metadata, and tools are not inferred to be packages. Mirrors without a manifest must provide repository-owned metadata; `mirror.py` plus `tooling-pin.json` alone does not supply a description or domain topics and remains an explicit error.
