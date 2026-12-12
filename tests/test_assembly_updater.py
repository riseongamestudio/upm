import json
import struct
from pathlib import Path
import tempfile
import unittest

from riseon import assembly_updater, package_inventory


class AssemblyUpdaterProfileTests(unittest.TestCase):
    def test_native_pe_dlls_are_not_managed_updater_targets(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            plugins = project / "Assets/Plugins"
            plugins.mkdir(parents=True)
            for magic, size, table in ((0x10b, 224, 96), (0x20b, 240, 112)):
                for managed in (False, True):
                    data = bytearray(64 + 24 + size)
                    data[:2] = b"MZ"
                    struct.pack_into("<I", data, 60, 64)
                    data[64:68] = b"PE\0\0"
                    struct.pack_into("<HH", data, 84, size, 0x2000)
                    struct.pack_into("<H", data, 88, magic)
                    struct.pack_into("<I", data, 88 + table - 4, 16)
                    if managed:
                        struct.pack_into("<II", data, 88 + table + 14 * 8, 0x2000, 72)
                    name = ("Managed" if managed else "Native") + str(magic) + ".dll"
                    (plugins / name).write_bytes(data)
            (plugins / "Unknown.dll").write_bytes(b"MZ")
            profile = assembly_updater.profile(["-projectPath", str(project)], project)
            self.assertEqual(profile["targets"], ["Managed267.dll", "Managed523.dll", "Unknown.dll"])
            log = project / "Editor.log"
            log.write_text("\n".join("Ignoring assembly Assets/Plugins/" + name +
                           " as requested by command line parameter" for name in profile["targets"]))
            self.assertEqual(assembly_updater.audit(log, profile)["missingSkippedFiles"], [])
            log.write_text("")
            self.assertEqual(len(assembly_updater.audit(log, profile)["missingSkippedFiles"]), 3)

    def test_uses_project_lock_when_cached_version_and_dll_name_change(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            packages = project / "Packages"
            packages.mkdir()
            name = "com.google.external-dependency-manager"
            (packages / "manifest.json").write_text('{"dependencies":{"com.google.play.games":"2.3.0"}}')

            def version_cache(version, dlls):
                cache = project / "Library/PackageCache" / (name + "@" + version)
                cache.mkdir(parents=True)
                (cache / "package.json").write_text(json.dumps({"name": name, "version": version}))
                for dll in dlls:
                    (cache / dll).touch()

            version_cache("1.2.177", ["LegacyResolver.dll"])
            version_cache("1.2.182", ["Google.JarResolver.dll", "Google.IOSResolver.dll"])
            game = project / "Library/PackageCache/com.google.play.games@game-hash"
            game.mkdir()
            (game / "package.json").write_text('{"name":"com.google.play.games","version":"2.3.0"}')
            (packages / "packages-lock.json").write_text(json.dumps({"dependencies": {
                name: {"version": "1.2.182", "source": "registry", "depth": 1},
                "com.google.play.games": {"version": "2.3.0", "source": "registry", "depth": 0}
            }}))
            arguments = ["-projectPath", str(project)]
            profile = assembly_updater.profile(arguments, project, require_lock=False)
            self.assertEqual(arguments[2:], [assembly_updater.FLAG, "Google.IOSResolver.dll", "Google.JarResolver.dll"])
            log = project / "Editor.log"
            log.write_text("Ignoring assembly [Packages/" + name +
                           "/Google.IOSResolver.dll] as requested by command line parameter.\n")
            self.assertEqual(assembly_updater.audit(log, profile)["missingSkippedFiles"],
                             ["Packages/" + name + "/Google.JarResolver.dll"])

    def test_project_profile_uses_real_dlls_and_package_ownership(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            files = {
                "Assets/Plugins/Odin/Odin.dll": "",
                "Assets/Plugins/Some Vendor.dll": "",
                "Assets/Plugins/.hidden/Tool.dll": "",
                "Packages/com.vendor/package.json": json.dumps({"name": "com.vendor"}),
                "Packages/com.vendor/Runtime/Shared.dll": "",
                "Packages/com.vendor/Samples~/Unused.dll": "",
                "Packages/com.riseon.pack/package.json": json.dumps({"name": "com.riseon.pack"}),
                "Packages/com.riseon.pack/Runtime/RiseOn.dll": "",
                "Packages/com.riseon.pack/Runtime/Shared.dll": "",
                "Library/ScriptAssemblies/Generated.dll": "",
            }
            for name, data in files.items():
                path = project / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(data, encoding="utf-8")
            arguments = ["-projectPath", str(project), "-quit"]
            profile = assembly_updater.profile(arguments, project, require_lock=False)
            self.assertEqual(arguments[3:], [assembly_updater.FLAG,
                             "Odin.dll", "Packages/com.vendor/Runtime/Shared.dll", "Some Vendor.dll"])
            self.assertEqual(profile["riseOnFiles"], [
                "Packages/com.riseon.pack/Runtime/RiseOn.dll", "Packages/com.riseon.pack/Runtime/Shared.dll"])
            log = project / "Editor.log"
            log.write_text(
                "[Assembly Updater] warning: Ignoring assembly Assets/Plugins/Odin/Odin.dll as requested by command line parameter.\n"
                "[Assembly Updater] warning: Ignoring assembly [Packages/com.riseon.pack/Runtime/Shared.dll] as requested by command line parameter.\n"
                'Arguments: "AssemblyUpdater.dll" update -a "Packages/com.vendor/Runtime/Shared.dll"\n'
                'Arguments: "AssemblyUpdater.dll" update -a "Packages/com.riseon.pack/Runtime/RiseOn.dll"\n',
                encoding="utf-8")
            audit = assembly_updater.audit(log, profile)
            self.assertEqual(audit["unexpectedIgnored"], ["Packages/com.riseon.pack/Runtime/Shared.dll"])
            self.assertEqual(audit["vendorUpdaterCommands"], ["Packages/com.vendor/Runtime/Shared.dll"])

    def test_cold_project_rejects_missing_lock_and_foreign_package_roots(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory) / "clean"
            resolved = Path(directory) / "resolved"
            manifest = {"dependencies": {"com.vendor": "1.2.3"}}
            for root in (project, resolved):
                (root / "Packages").mkdir(parents=True)
                (root / "Packages/manifest.json").write_text(json.dumps(manifest))
            (resolved / "Packages/packages-lock.json").write_text(json.dumps({"dependencies": {
                "com.vendor": {"version": "1.2.3", "source": "registry", "depth": 0},
            }}))
            cache = resolved / "Library/PackageCache/com.vendor@digest"
            cache.mkdir(parents=True)
            (cache / "package.json").write_text(json.dumps({"name": "com.vendor", "version": "1.2.3"}))
            (cache / "Vendor.dll").touch()
            arguments = ["-projectPath", str(project)]
            with self.assertRaisesRegex(ValueError, "Project package lock is missing com.vendor"):
                assembly_updater.profile(arguments, project)
            self.assertFalse((project / "Library").exists())
            (project / "Packages/packages-lock.json").write_bytes((resolved / "Packages/packages-lock.json").read_bytes())
            with self.assertRaisesRegex(ValueError, "Expected one resolved package directory for com.vendor"):
                assembly_updater.profile(arguments, project)

    def test_empty_profile_never_passes_the_unqualified_flag(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            arguments = ["-createProject", str(project), "-quit"]
            self.assertEqual(assembly_updater.profile(arguments, project)["targets"], [])
            self.assertNotIn(assembly_updater.FLAG, arguments)
            with self.assertRaises(ValueError):
                assembly_updater.profile([*arguments, assembly_updater.FLAG], project)

    def test_warm_profile_reads_builtin_files_from_the_editor_installation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / "project"
            (project / "Packages").mkdir(parents=True)
            (project / "Packages/packages-lock.json").write_text(json.dumps({"dependencies": {
                "com.unity.ext.nunit": {"source": "builtin", "version": "2.0.5"}
            }}))
            unity = root / "Unity.app/Contents/MacOS/Unity"
            builtin = unity.parent.parent / "Resources/PackageManager/BuiltInPackages"
            installed = builtin / "com.unity.ext.nunit"
            installed.mkdir(parents=True)
            (installed / "package.json").write_text('{"name":"com.unity.ext.nunit","version":"2.0.5"}')
            (installed / "nunit.framework.dll").touch()
            (builtin / "unrelated.dll").touch()
            arguments = ["-projectPath", str(project)]
            self.assertEqual(package_inventory.builtin_packages(unity), builtin)
            self.assertEqual(assembly_updater.profile(arguments, root, builtin_root=builtin)["vendorFiles"],
                             ["Packages/com.unity.ext.nunit/nunit.framework.dll"])
            self.assertEqual(arguments[2:], [assembly_updater.FLAG, "nunit.framework.dll"])

    def test_cold_resolver_reads_actual_transitive_dlls_without_importing_assets(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory) / "cold"
            packages = project / "Packages"
            packages.mkdir(parents=True)
            local = project / "LocalPackages/local"
            local.mkdir(parents=True)
            (local / "package.json").write_text('{"name":"com.riseon.local"}')
            (local / "Shared.dll").touch()
            scope = [{"name": "Fixture", "url": "https://example.invalid", "scopes": ["com.vendor"]}]
            (packages / "manifest.json").write_text(json.dumps({"dependencies": {
                "com.riseon.local": "file:../LocalPackages/local", "com.vendor.direct": "1.2.3",
            }, "scopedRegistries": scope, "testables": ["com.riseon.local"]}))
            (project / "Assets").mkdir()
            (project / "Assets/untouched.txt").write_text("test fixture")
            original_manifest = (packages / "manifest.json").read_bytes()
            stale = project / "Library/PackageCache/com.vendor.transitive@old"
            stale.mkdir(parents=True)
            (stale / "package.json").write_text('{"name":"com.vendor.transitive","version":"1.0.0"}')
            (stale / "Stale.dll").touch()

            def launch(arguments, log):
                scratch = Path(arguments[arguments.index("-projectPath") + 1])
                self.assertEqual(scratch, project)
                self.assertFalse((scratch / "Assets/untouched.txt").exists())
                self.assertFalse(stale.exists())
                self.assertEqual(json.loads((scratch / "Packages/manifest.json").read_bytes()),
                                 {"dependencies": {}, "scopedRegistries": scope})
                self.assertEqual(json.loads((scratch / "riseon-package-plan.json").read_bytes())["selectors"],
                                 ["file:" + local.resolve().as_posix(), "com.vendor.direct@1.2.3"])
                direct = scratch / "Library/PackageCache/com.vendor.direct@digest"
                transitive = scratch / "Library/PackageCache/com.vendor.transitive@digest"
                direct.mkdir(parents=True)
                transitive.mkdir()
                (direct / "package.json").write_text('{"name":"com.vendor.direct","version":"1.2.3"}')
                (transitive / "package.json").write_text('{"name":"com.vendor.transitive","version":"2.0.0"}')
                (transitive / "Shared.dll").touch()
                (packages / "packages-lock.json").write_text(json.dumps({"dependencies": {
                    "com.riseon.local": {"version": "file:../LocalPackages/local", "source": "local"},
                    "com.vendor.direct": {"version": "1.2.3", "source": "registry"},
                    "com.vendor.transitive": {"version": "2.0.0", "source": "registry"},
                }}))
                return 0

            self.assertTrue(package_inventory.resolve(project, project / "resolve.log", launch))
            self.assertEqual((packages / "manifest.json").read_bytes(), original_manifest)
            self.assertEqual((project / "Assets/untouched.txt").read_text(), "test fixture")
            arguments = ["-projectPath", str(project)]
            profile = assembly_updater.profile(arguments, project)
            self.assertEqual(arguments[2:], [assembly_updater.FLAG, "Packages/com.vendor.transitive/Shared.dll"])
            self.assertEqual(profile["riseOnFiles"], ["Packages/com.riseon.local/Shared.dll"])
            self.assertTrue((project / "Library/PackageCache/com.vendor.transitive@digest/Shared.dll").is_file())
