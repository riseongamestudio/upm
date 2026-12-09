import json
from pathlib import Path
import tempfile
import unittest

from riseon import assembly_updater


class AssemblyUpdaterProfileTests(unittest.TestCase):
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
            profile = assembly_updater.profile(arguments, project)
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

    def test_cold_project_uses_matching_resolved_package_files_without_copying_them(self):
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
            self.assertEqual(assembly_updater.profile(arguments, project, resolved)["targets"], ["Vendor.dll"])
            self.assertFalse((project / "Library").exists())
            (project / "Packages/manifest.json").write_text("{}")
            with self.assertRaisesRegex(ValueError, "same project manifest"):
                assembly_updater.profile(["-projectPath", str(project)], project, resolved)

    def test_empty_profile_never_passes_the_unqualified_flag(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            arguments = ["-createProject", str(project), "-quit"]
            self.assertEqual(assembly_updater.profile(arguments, project)["targets"], [])
            self.assertNotIn(assembly_updater.FLAG, arguments)
            with self.assertRaises(ValueError):
                assembly_updater.profile([*arguments, assembly_updater.FLAG], project)
