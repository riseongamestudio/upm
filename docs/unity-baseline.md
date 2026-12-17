# Unity authoring baseline

Package authors must use Unity **6000.7.0f1 or newer** for new RiseOn releases.
Raising an existing package's minimum is a breaking change and requires a new
major version. Existing tags, release assets and published metadata are immutable.
The `Auth` repository, `com.riseon.auth` package and `RiseOn.Auth` namespace keep
their names. This baseline change introduces no compatibility adapters.

Init always writes these fields, including when the pinned template is older:

```json
"unity": "6000.7",
"unityRelease": "0f1"
```

Source checks (`worktree` and `ref`, including release checks) reject a minimum
below 6000.7.0f1 with `E_UNITY_MINIMUM`. At the baseline series, `unityRelease`
is required so preview releases cannot satisfy the final-release floor. A newer
series may omit `unityRelease`. Third-party vendor metadata is outside this
RiseOn authoring policy. Archive inspection and the registry Index retain
historical Unity requirements; this exception preserves old downloads and does
not authorize publishing new source against an older Editor.

Sandbox recipes and consumer checks use exactly **6000.7.0f1**, rather than
guessing the built-in packages for another Editor. Upgrade plans reject projects
older than this floor before starting an Editor. Their existing explicit-version
compatibility checks still apply to the selected distribution.
Sandbox checks require both the recorded `unityVersion` and the project's exact
`m_EditorVersion` to match. Old or incomplete state is rejected before writing a
harness or launching an Editor; create a fresh sandbox with the current recipe.

The inventory in `tools/riseon/config.py` is copied from the installed Editor's
`Editor/Data/Resources/PackageManager/BuiltInPackages/*/package.json` files:
47 modules at 1.0.0 and 51 fixed-version packages. Nine feature sets containing
`default` dependencies are excluded from the exact-version contract. The offline
snapshot in `tests/fixtures/unity6000.7-builtins.json` records the same versions
and dependencies; its regression test checks the full inventory. When updating
the baseline, maintainers must compare every real manifest and review the diff.

Examples include uGUI 2.7.0, URP/Core/Shader Graph 17.7.0 and Test Framework
1.9.0. Sandbox test installation reads the framework version from this inventory.
Transitive built-in minima resolve to the installed version when sufficient;
non-built-in dependencies still require registry verification. Source inventory
checks and mocked Editor fixtures do not establish successful Unity import,
compilation, EditMode/PlayMode or device execution. Those require separate runs
on the actual candidate when authorized.
