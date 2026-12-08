"""Optional RiseOn modules must not turn presence gates into mandatory installs."""
import json
import unittest

from test_tooling import good, codes


class OptionalModuleTests(unittest.TestCase):
    def test_presence_gated_module_cannot_declare_other_pack_as_dependency(self):
        files = good()
        path = "Runtime/RiseOn.Fixture.asmdef"
        asm = json.loads(files[path])
        asm["versionDefines"] = [{"name": "com.riseon.scene", "expression": "[2.0.0,3.0.0)", "define": "FIXTURE_SUPPORT_SCENE"}]
        asm["defineConstraints"].append("FIXTURE_SUPPORT_SCENE")
        files[path] = json.dumps(asm).encode()
        self.assertNotIn("E_OPTIONAL_DEPENDENCY", codes(files))
        manifest = json.loads(files["package.json"])
        manifest["dependencies"]["com.riseon.scene"] = "2.0.0"
        files["package.json"] = json.dumps(manifest).encode()
        self.assertIn("E_OPTIONAL_DEPENDENCY", codes(files))
