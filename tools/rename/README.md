# Singular package rename tool

For the manager preparing the joint rename/AI CLI release wave. Run against
scratch checkouts of the **then-released mains**, never against a game's checkout
or an in-flight group's branch. This tool does not push, rename GitHub repositories,
change remotes, publish, or update registry history. Those actions remain under the
manager's release locks. UI, Serializables/Serialization, Transitions/Transition,
and ProjectTemplate belong to their respective owners and are rejected as inputs.
The Utility/UI subpackage is included.

`mapping.json` is the only rename table. It covers package and namespace prefixes,
assembly names, exact Utility/Sdk identifiers, repository slugs, generated names,
settings/resource paths, labels, Unity API collisions, and generator build recipes.
Package suffixes are retained, including a future Utility/PlatformKit subpackage.
Names such as `NotificationCollectionUtils` and `Unity.Notifications` are not
Utility identifiers or RiseOn namespaces and remain intact.

1. Make clean scratch clones of the released pack mains. Record their SHAs.
2. Create the version plan from all participating roots:
   `python tools/rename/rename.py versions --root <repo> [--root <repo> ...] --report <versions.json>`.
   One major increment per included package is computed from those mains. Add
   `--external-root <renamed-owner-checkout>` for each compatible excluded-owner
   release. These packages contribute their exact versions without incrementing
   or modifying them; old-name external packages are rejected. Retain
   this plan for all repositories in this wave; do not recompute it on renamed output.
3. Run `dry-run`, then `apply`, with `--root <scratch> --repo <original-repo-name>
   --versions <versions.json> --report <outside-repo.json>`.
   Reports contain every changed/moved file, hashes, diff counts, and allowed rule kinds.
4. Rebuild source generators/analyzers and run their existing regressions:
   `python tools/rename/build_generators.py --root <scratch> --repo <repo>
   --work <outside-repo-build-directory> --packages <NuGet-cache>`.
   All dotnet invocations use `dotnet_env`; wrap real-tool execution in
   `guard_user_wide_state` as in the validation receipt. Failed logs are retained.
5. Run `verify` with the same options and `--base <recorded-main-sha>`.
   When generator inputs or committed analyzers change, supply
   `--artifacts <build-directory/artifacts.json>`. Verify replays the allowed rules
   from raw Git blobs and compares the entire resulting tree. It rejects unrelated
   edits, missing/moved files, vendor edits, changed `.meta` bytes, invalid changed
   C# bytes, and artifacts with a different source/base fingerprint. Building a
   generator is an explicit derived-artifact rule, never a text substitution on a DLL.
   Artifact obligations are discovered independently from `Generator~`/`Analyzer~`
   source roots, XML Roslyn project references, and Unity's `RoslynAnalyzer` labels.
   A changed input invalidates all shipped analyzers in that repository. Missing
   recipes, absent/partial receipts, failed builds/tests and stale source/base/recipe
   hashes fail verification. Recipe omission can no longer make a stale DLL pass.
   The builder runs MSBuild in an isolated staging tree inside the owned build
   directory. Root and nested SDK selectors are retained when their SDK is
   installed; unavailable selectors are omitted only in staging. Net9 executable
   checks use net8 when that is the selected installed SDK. The receipt binds the
   original source/base/recipe bytes, and the command records the selected SDK.
   MSBuild owns source/include/condition semantics. Explicit OutDir keeps projects
   that set their own output directory inside the receipt's artifact directory.
6. In a clean Odin consumer, install the complete package closure with local `file:`
   references to these outputs. Run a batched Editor compile and the affected tests.
   Run `closure --root <repo> [--root <external-repo> ...] --report <closure.json>`
   first. Learn-ui must supply Utility-compatible Serialization/Transition packages.
   Old Utils and new Utility preserve GUIDs and cannot coexist. The preflight rejects
   duplicate GUIDs, missing RiseOn dependencies, and mismatched exact versions.
   Do not edit excluded owners' packages or count a partial compile as the full gate.
7. Stage the reviewed outputs; inspect raw Git blobs and the dry-run archive with
   `bytes_format.inspect`, then commit with a `~` prefix. Do not amend.

Changed C# is UTF-8 BOM, CRLF, without a final newline. C# identifiers, qualified
names, literals, and trivia are processed separately. JSON is traversed by value;
YAML GUIDs and `.meta` contents are preserved. ThirdParty/vendor/RTLTMPro folders,
binary contents and generated caches are immutable. Released changelog prose,
names and versions stay intact; link destinations follow renamed paths/headings
so historical entries remain navigable.
Apply removes emptied old directories so Unity cannot re-import retired paths
and create replacement GUIDs. Native namespaces such as `Unity.Notifications`
remain unchanged in source, generator fixtures, and documentation.
Current docs/install tables are updated to exact planned versions. One breaking
changelog entry is prepended without rewriting history. Existing prose is not
bulk-translated.

Native text contracts, including ProGuard/R8 rules, are transformed alongside
their Java/Kotlin/Objective-C/Swift package references. Verification independently
rejects retired qualified native IDs, including class and wildcard suffixes.
Run release shrinking/DEX packaging for changed keep rules; an Editor compile
cannot validate them. Current dependent settings/help labels and maintenance
scripts migrate too: sibling paths, the `RISEON_UTILITY_TOOLS` override, and
`--utility`/`--serialization` arguments use the new identities without aliases.
Vendor-qualified labels and released changelog facts remain unchanged.

The downloadable tooling bundle includes every rename verification helper.
Its archive selection and fingerprint cover `artifacts.py`; the extracted-bundle
regression executes the documented `rename.py verify` command in a fresh process
and checks both documented CLIs with `--help` in source and extracted trees.
Moved maintenance-script filenames use the shared reference mapping, so their
current commands and documentation follow the same move without compatibility scripts.
At rollout, update downstream pins to the reviewed UPM commit and its bundle
fingerprint together. The UPM source repository has no caller tooling pin.

The joint integration driver merges each reviewed wave branch into its current
main. For content-frozen owners, `riseon.wave_replay.merge_wave` first verifies
that the branch delta contains only the tooling pin, launcher, attributes,
contribution rules and RiseOn caller workflows. A normal three-way merge retains
new owner content and custom workflow jobs; content edits and merge conflicts
stop the replay. Before accepting any renamed output, `verify_tooling` checks
its pin, launcher, both workflow callers and contribution-rule link against the
same selected public tooling bundle. Update every wave pin before replay;
an explicit `--tooling-sha` on the integration driver must match them all.

Reference mappings and repository ownership are independent. Dependents migrate
Serialization/Transition package IDs, namespaces, assembly references and docs;
their owners' repositories remain forbidden inputs. A provisional version plan
does not prove those external packages exist: `closure` and the complete consumer
remain mandatory once the compatible owner outputs are available.

For integration preparation, `external_fixture(files, repo, versions)` projects
only a released Serializables/Transitions snapshot in memory. It does not write
an owner checkout, and ordinary plan/apply still reject excluded owners. The
integration driver writes these projections only to consumer fixture clones,
rebuilds changed analyzers, verifies them with `owner_fixture=True`, and records
the exact released source commits. Such fixtures prove compatibility, not owner
publication or release readiness; a release-day replay requires actual compatible
owner releases. The additional Transition generator recipe exists for this
fixture build and for the owners' review; it grants no publication permission.

Self links follow the transformed document's actual heading slugs. Ordinary
lowercase words such as "Opening notifications" retain their anchors. Imported
types shadowed by renamed sibling namespaces are qualified at C# type syntax
positions using `mapping.json`'s `typeNamespaceCollisions`; local declarations,
member names, comments, and strings retain their own meaning.

The package entry that exposes `Boot` is the concatenation of package segments,
with canonical brand/initialism casing: `NotificationCloudSdk`, `RemoteConfigSdk`,
`AnalyticsFirebaseSdk`, `AnalyticsAppsFlyerSdk`, `IapSdk`, `AdsAdMobNativeSdk`.
Lint checks every public static class, including partial classes, independently;
neither a correct sibling nor a non-Sdk suffix hides a wrong entry. Bootstrap's
`AddressablesSdk` and `ShaderSdk` are the two explicit subsystem step factories,
not independently installable pack entries. They keep their existing names and
Boot properties; changing their structure would be a separate API redesign.

The registry must retain old packuments. At the locked joint release, rename
GitHub repos and metadata using the restored `repo-meta` command, register new
OpenUPM IDs, update registry source entries/remotes atomically, and publish in
dependency order. This tool deliberately leaves the active registry on released
names until that operation.
