from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from riseon import asset_import
from riseon.consumer import primary_assemblies
from riseon.validate import read_archive
from test_tooling import good, codes, tgz


class AssetImportTests(unittest.TestCase):
    def test_concatenated_curl_transport_error_is_not_an_import_failure(self):
        importing = "Start importing Packages/com.riseon.bootstrapper/Runtime/Loading/BootLoading.prefab using Guid(c733a4ba442a10e40b628d76df8a545d) (PrefabImporter)"
        curl = "Curl error 7: Failed to connect to config.uca.cloud.unity3d.com port 443 after 2253 ms: Could not connect to server"
        for trace in (importing, "Start importing Packages/foo.uss (StyleSheetImporter)",
                      "Start importing Packages/foo.uxml (UXMLImporter)"):
            for separator in ("", " ", "\n"):
                self.assertEqual(asset_import.errors(trace + separator + curl), [])
        # Preserve real importer failures on either side of interleaved transport.
        for line in ("PrefabImporter failed: invalid source" + curl,
                     importing + curl + "\nPrefabImporter error: invalid source",
                     importing + curl + " PrefabImporter failed: invalid source",
                     "PrefabImporter: Curl error 7: Failed to connect",
                     importing + curl + "\nFailed to import Assets/broken.prefab"):
            self.assertTrue(asset_import.errors(line), line)

    def test_primary_dll_checks_leave_optional_integrations_to_unity(self):
        inventory = [{"requirements": [{"namespace": "RiseOn.Fixture"}], "assemblies": [
            {"name": "RiseOn.Fixture", "defineConstraints": ["ODIN_INSPECTOR_4_1"]},
            {"name": "RiseOn.Fixture.Editor", "includePlatforms": ["Editor"]},
            {"name": "RiseOn.Fixture.DOTween", "defineConstraints": ["ODIN_INSPECTOR_4_1", "DOTWEEN"]}]}]
        self.assertEqual(primary_assemblies(inventory), ["RiseOn.Fixture", "RiseOn.Fixture.Editor"])

    def test_yaml_eof_matrix_and_csharp_scope(self):
        for eol in (b"\n", b"\r\n"):
            for bom in (b"", b"\xef\xbb\xbf"):
                data = bom + eol.join((b"%YAML 1.1", b"MonoBehaviour:", b"  m_EditorClassIdentifier:"))
                self.assertTrue(asset_import.inspect(data))
                self.assertEqual(asset_import.inspect(data + eol), [])
        self.assertEqual(asset_import.inspect(b"\xef\xbb\xbfclass Foo {}"), [])
        self.assertEqual(asset_import.inspect(b"<UXML />"), [])

    def test_raw_archive_blocks_bad_yaml_before_publish(self):
        for folder in (".", "Core"):
            prefix = "" if folder == "." else folder + "/"
            files = good(folder)
            path = prefix + "Runtime/Loading.prefab"
            files[path] = b"%YAML 1.1\nMonoBehaviour:\n  m_EditorClassIdentifier:"
            files[path + ".meta"] = b"fileFormatVersion: 2\nguid: 12345678901234567890123456789012\n"
            self.assertIn("E_UNITY_YAML_EOF", codes(files))
            with tempfile.TemporaryDirectory() as directory:
                archive = Path(directory) / "fixture.tgz"
                archive.write_bytes(tgz({"package/" + key.removeprefix(prefix): value for key, value in files.items()}))
                self.assertIn("E_UNITY_YAML_EOF", codes(read_archive(archive)))
            files[path] += b"\n"
            self.assertNotIn("E_UNITY_YAML_EOF", codes(files))

    def test_unity_zero_exit_does_not_hide_import_errors(self):
        for line in ("Unable to parse file Packages/foo.prefab: [Parser Failure at line 501]",
                     "Failed to import Assets/foo.asset", "Error while importing Assets/foo.mat",
                     "UXML import error: invalid attribute", "Failed to load asset: foo",
                     "Unable to update following assemblies:Assets/Plugins/Sirenix.dll (Error = 131)",
                     "[API Updater] Update finished with error in 6238 ms"):
            self.assertTrue(asset_import.errors(line))
            with self.assertRaises(ValueError):
                asset_import.require_clean("Unity exit code 0\n" + line)
        asset_import.require_clean("Start importing foo using PrefabImporter\nImport completed successfully")


if __name__ == "__main__":
    unittest.main()
