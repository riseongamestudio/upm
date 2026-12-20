# Apple Unity plug-in mirror

[AppleMirror](https://github.com/riseongamestudio/AppleMirror) is an optional source registered in [sources.json](../sources.json). It mirrors only these reviewed packages from Apple's Unity plug-ins release 27.0, source commit `ffe61740e2fad5015948b14d41dbc0486664aed0`:

| Package | Package version and mirror tag | Release asset | Dependencies |
|---|---|---|---|
| `com.apple.unityplugin.core` | `3.3.0` | `com.apple.unityplugin.core-3.3.0.tgz` | None |
| `com.apple.unityplugin.gamekit` | `4.1.0` | `com.apple.unityplugin.gamekit-4.1.0.tgz` | `com.apple.unityplugin.core` exactly `3.3.0` |

The upstream release number is not a UPM package version. Each mirror release uses the package's own version tag. Both package mappings use `.` in the existing mirror schema: Index validates each release asset's manifest identity independently; it does not require the two packages to share a version. This registration does not claim that a release or registry version is already served.

## Optional project setup

Use the [standard registry example](../README.md#use-in-a-project), whose RiseOn entry includes the narrow scope `com.apple.unityplugin`. Do not route all of `com.apple` to RiseOn. This scope does not install either package and does not change an existing project's manifest or lock file.

After independently verifying the exact version, distribution URL, and digest in the live registry, a project that needs GameKit can add this entry to its existing `dependencies` object:

```json
"com.apple.unityplugin.gamekit": "4.1.0"
```

GameKit resolves Core `3.3.0` through the same scope. A project that needs only Core can declare `com.apple.unityplugin.core` `3.3.0` without installing GameKit. Other projects need neither dependency. Registry routing is not proof of native platform compatibility; this UPM integration's baseline is Unity `6000.7.0f1`, and consumers must verify their required Apple build/runtime paths separately.

## Producer and registry checks

The mirror producer retains the upstream source SHA, package versions, archive digests, and vendor license notices. Its archives use regular files under `package/` and the existing vendor archive validator; no traversal, links, duplicate paths, identity mismatch, or budget exception is allowed. Publish only reviewed immutable assets. Do not replace a tag or an asset already served.

Index enumerates only the approved repository and rejects other package names or duplicate package/version assets. The existing Index workflow and Pages deployment are unchanged. Release publication and registry availability are separate milestones: request Index through the supported workflow when authorized, or wait for the normal schedule, then run the read-only doctor for each exact package version:

```text
python tools/riseon/doctor.py com.apple.unityplugin.core 3.3.0
python tools/riseon/doctor.py com.apple.unityplugin.gamekit 4.1.0
```

Do not use an offline fixture result as served, Unity consumer, native Apple, or game acceptance evidence.
