# RiseOn UPM

RiseOn's static Unity Package Manager registry. This repository builds the index; packages live in Releases of their publishing repositories.

| Source | Packages | Release |
|---|---|---|
| RiseOn pack repositories | `com.riseon.*` | One Release per tag, containing `<package>-<version>.tgz` |
| [Achievement](https://github.com/riseongamestudio/Achievement/tree/main/Core) | `com.riseon.achievement` | `com.riseon.achievement/<version>` |
| [Achievement.Cloud](https://github.com/riseongamestudio/Achievement/tree/main/Cloud) | `com.riseon.achievement.cloud` | `com.riseon.achievement.cloud/<version>` |
| [Auth](https://github.com/riseongamestudio/Auth) | `com.riseon.auth` | `v<version>` |
| [Audio](https://github.com/riseongamestudio/Audio/tree/main/Core) | `com.riseon.audio` | `com.riseon.audio/<version>` |
| [Audio Scene](https://github.com/riseongamestudio/Audio/tree/main/Core) | `com.riseon.audio.scene` (retired; use `com.riseon.audio`) | Immutable historical tags |
| [Bootstrapper](https://github.com/riseongamestudio/Bootstrapper) | `com.riseon.bootstrapper` | `v<version>` |
| [Scene](https://github.com/riseongamestudio/Scene) | `com.riseon.scene` | `v<version>` |
| [Friends](https://github.com/riseongamestudio/Friends) | `com.riseon.friends` | `v<version>` |
| [Leaderboard](https://github.com/riseongamestudio/Leaderboard) | `com.riseon.leaderboard` | `v<version>` |
| [Localization](https://github.com/riseongamestudio/Localization) | `com.riseon.localization` | `v<version>` |
| [RemoteConfig](https://github.com/riseongamestudio/RemoteConfig) | `com.riseon.remoteconfig` | `v<version>` |
| [Outline](https://github.com/riseongamestudio/Outline) | `com.riseon.outline` | `v<version>` |
| [Notifications](https://github.com/riseongamestudio/Notifications) | `com.riseon.notifications` | `v<version>` |
| [Data](https://github.com/riseongamestudio/Data/tree/main/Core) | `com.riseon.data` | `com.riseon.data/<version>` |
| [Data.Cloud](https://github.com/riseongamestudio/Data/tree/main/Cloud) | `com.riseon.data.cloud` | `com.riseon.data.cloud/<version>` |
| [Debug](https://github.com/riseongamestudio/Debug) | `com.riseon.debug` | `v<version>` |
| [Utils Pause](https://github.com/riseongamestudio/Utils/tree/main/Pause) | `com.riseon.utils.pause` | `com.riseon.utils.pause/<version>` |
| [FirebaseMirror](https://github.com/riseongamestudio/FirebaseMirror) | 15 candidate `com.google.firebase.*` modules, including Dynamic Links and historical Instance ID; only downloadable Google versions are mirrored | One Release per Firebase version |
| [AppsFlyerMirror](https://github.com/riseongamestudio/AppsFlyerMirror) | `appsflyer-unity-plugin` | One Release per version |
| [AppleMirror](https://github.com/riseongamestudio/AppleMirror) | `com.apple.unityplugin.core` 3.3.0; `com.apple.unityplugin.gamekit` 4.1.0 | Separate version tags; see [Apple mirror contract](docs/apple-mirror.md) |

Operators run Actions > Index > Run workflow or wait for the five-minute schedule; GitHub may delay scheduled runs. Release and mirror workflows request Index after publishing only when the repository has `UPM_INDEX_TOKEN`; without the secret the publisher records `INDEX_NOT_REQUESTED`. A Release created outside those workflows requires a manual Index run or the schedule. The registry maintainer approves owners and packages in [sources.json](sources.json); Index accepts only approved sources. Repository renames use reviewed [immutable-ID mappings](docs/repository-renames.md), preserving historical package metadata and archive URLs.

## Unity baseline

New RiseOn packages require **Unity 6000.7.0f1 or newer**. Init writes `"unity": "6000.7"` and `"unityRelease": "0f1"`; source checks reject an older minimum. Sandbox and consumer runs use exactly 6000.7.0f1 and its installed built-in inventory. Historical registry versions and downloads keep their original metadata. See [the baseline contract](docs/unity-baseline.md) for inventory provenance and validation limits.

## Package lifecycle

Consumers discover active packages through `-/all` or `-/v1/search`. `com.riseon.firebase.remoteconfig` is retired; current integrations use `com.riseon.remoteconfig` and must not install both IDs because their assets share GUIDs.

To migrate a project, remove the retired ID, add `com.riseon.remoteconfig` from 1.0.1, change the using directive to `RiseOn.RemoteConfig`, and use Ads Core from 6.0.0 when advertising integration is required. Preserve numeric IDs and existing assets according to the pack CHANGELOG; do not change GUIDs while both IDs exist. Confirm target versions are served before directing a project to the real registry.

The registry maintainer records `retiredPackages` in [sources.json](sources.json) as retired-ID to active-ID mappings and keeps both owners in `sources`. Index removes retired IDs from discovery while preserving their historical packument, latest, and served distributions. Keep the ledger, tags, and tgz immutable and verify the replacement packument before accepting retirement. Doctor checks exact retired versions and reports lifecycle and replacement information.

## Use in a project

Add both registries to `Packages/manifest.json`, then declare package versions like ordinary Unity packages:

```json
"scopedRegistries": [
  {
    "name": "RiseOn",
    "url": "https://upm.riseongamestudio.com",
    "scopes": [ "com.riseon", "com.google.firebase", "appsflyer-unity-plugin", "com.apple.unityplugin" ]
  },
  {
    "name": "OpenUPM",
    "url": "https://package.openupm.com",
    "scopes": [ "com.cysharp", "com.annulusgames", "com.google" ]
  }
]
```

```json
"com.riseon.utils": "1.0.13",
"com.google.firebase.analytics": "13.17.0",
"appsflyer-unity-plugin": "7.0.41"
```

OpenUPM supplies dependencies used by RiseOn and Firebase packs, including Google Play Games 2.3.0, UniTask, LitMotion, Google Mobile Ads, and External Dependency Manager. Do not add `com.riseon` to OpenUPM: every `com.riseon.*` package comes from this registry. Unity selects the registry with the longest matching scope, so `com.google.firebase` still comes from RiseOn even when OpenUPM declares `com.google`.

Google Play Games is supplied only by OpenUPM for active integrations. Remove any explicit `com.google.play.games` RiseOn scope (and any broader Google Play scope pointing to RiseOn), keep `com.google.firebase` on RiseOn and `com.google` on OpenUPM, then resolve `com.google.play.games` 2.3.0 again and verify its lock URL is `https://package.openupm.com`. Do not fall back to the old mirror if OpenUPM is unavailable.

The former Google Play Games mirror is removed from [sources.json](sources.json). `delistedPackages` removes its current packument and discovery entries without contacting the deleted source repository. The asset ledger and prior registry Git revisions remain audit history; old mirror URLs are not an installation route. Existing project manifests/locks are not rewritten automatically. During rollout, the registry maintainer also removes the exact `com.google.play.games` file from the saved registry branch once: the existing snapshot-copy workflow does not propagate deletions. Do not alter the historical ledger, tags or prior commits.

The `com.apple.unityplugin` scope routes optional Apple packages to RiseOn. Adding a scope does not install packages or add an Apple dependency to existing projects. Projects that need Apple GameKit explicitly select the reviewed version after verifying that it is served; see [Apple mirror setup and provenance](docs/apple-mirror.md).

## Upgrade a game dependency

Run `upgrade-game` to create a read-only plan from the game manifest, lock file, and scoped registries. The plan lists versions, dependency closure, and review points; `--all-riseon` creates independent plans. After reviewing CHANGELOG/API/data changes, `--apply` updates one root, migrates approved files, lets Unity resolve and compile, runs smoke tests, and leaves a local commit for review. Read [the workflow and JSON review contract](docs/upgrade-game.md) before applying.

```text
python <clone-upm>/tools/riseon/cli.py upgrade-game --project <game> --all-riseon --plan --json-output <outside-game>/plan.json
```

Before pushing a caller or template, run `check-tooling-pin --root <repo-caller>`. It downloads the public archive at the immutable SHA, checks the bundle digest, and fingerprints reusable workflow inputs. A local-only pin is rejected. Publish the cleaned tooling revision before bootstrapping with an empty cache, and update launcher bytes and digest together.

## Release a RiseOn pack

Pack authors run the console contract with `dotnet run --project <literal.csproj>` so assertions execute in `Main`. `dotnet test <literal.csproj>` counts only for a supported VSTest project with a directly declared framework and adapter; restore, build, `IsTestProject=true`, or exit 0 alone do not prove execution. Prepush evidence keeps session IDs, payload checksums, job/command/cleanup markers, native exit codes, stdout, and stderr. Missing or corrupt evidence blocks release.

Run all .NET processes through `dotnet_env`; use per-job home/config/cache and never add tools to the account PATH or create a development certificate. A `PREPUSH_VERIFIED` result requires one run for every required OS and job at the pinned SHA. The hosted gate evaluates `steps.if` in the same OS/matrix/ref context used for inventory; push the candidate to `rc/<version>` and wait for every hosted workflow on that exact SHA. Do not repeat green jobs. After fixing a failed step's root cause, rerun only that step.

Use `consumer-check` with exact versions once with Odin and once without Odin. Keep evidence outside the project. The Odin profile must compile the full RiseOn closure and force-import its Unity assets; the no-Odin profile may show only the documented Requirements errors. Parse/import errors block acceptance even when Unity exits 0.

## Create a new pack

Create a public repository from [`riseongamestudio/PackageTemplate`](https://github.com/riseongamestudio/PackageTemplate), clone it under `D:\Unity\Projects\<repo>`, and run the pinned init command. The template has no `.meta` files, so Unity assigns fresh GUIDs. Complete the package `displayName`, English `description`, keywords, README, CHANGELOG, and dependency entries. The validator checks bytes, documentation, metadata, Requirements assemblies, and the `riseon-pack.json` mapping.

For a root package, the three documented init examples are:

```text
python <clone-upm>/tools/riseon/cli.py init --root <destination> --repo riseongamestudio/StudioToolkit --package com.riseon.widget --namespace RiseOn.Widget --path . --description "Widget tools for Unity developers" --template-root <template> --template-sha <40-hex-SHA> --tooling-sha <40-hex-SHA> --dry-run
python <clone-upm>/tools/riseon/cli.py init --root <destination> --repo riseongamestudio/Example --package com.riseon.example --namespace RiseOn.Example --path Core --description "Example initialization for Unity developers" --template-root <template> --template-sha <40-hex-SHA> --tooling-sha <40-hex-SHA> --dry-run
python <clone-upm>/tools/riseon/cli.py init --root <destination> --repo riseongamestudio/Example --package com.riseon.example.network --namespace RiseOn.Example.Network --path Network --description "Example network utilities for Unity developers" --template-root <template> --template-sha <40-hex-SHA> --tooling-sha <40-hex-SHA> --dry-run
```

For a monorepo, put each package in a directory directly under the root, keep one generated release workflow and one `sources.json` entry, and tag each package as `<package-id>/<version>`. The root README lists all packages. Run the sandbox recipe with one `--source` per package and copy only the required new `.meta` files back after checking GUID uniqueness.

## Add a mirror repository

Create a mirror from [`riseongamestudio/MirrorTemplate`](https://github.com/riseongamestudio/MirrorTemplate), follow its README and workflow, implement the vendor version list, and submit its repository, `kind: mirror`, and package mappings in [sources.json](sources.json) for review. Add its package scope to this README, the tooling registry mapping, and consumer manifests that use the package. See the [mirror contract](docs/mirrors.md).

## Repository metadata

`package.json` descriptions and keywords, or a validated repository-owned `repo-meta.json` for repositories without packages, are the source of truth. Run:

```text
python <clone-upm>/tools/riseon/cli.py repo-meta --check --repo <RepoName>
python <clone-upm>/tools/riseon/cli.py repo-meta --apply --repo <RepoName>
```

Manifest topics always include `unity`, `upm`, and `package`; `openupm` and its homepage appear only after an OpenUPM lookup confirms registration. All reader-facing README, CHANGELOG, and CONTRIBUTING text is English. Every RiseOn package requires Odin Inspector; install the licensed SDK before opening Unity.
