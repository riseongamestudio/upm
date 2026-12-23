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

    def test_editor_code_uses_the_same_range_as_the_module(self):
        files = good()
        path = "Runtime/RiseOn.Fixture.asmdef"
        asm = json.loads(files[path])
        asm["versionDefines"] = [{"name": "com.riseon.scene", "expression": "[5.0.0,6.0.0)", "define": "FIXTURE_SUPPORT_SCENE"}]
        asm["defineConstraints"].append("FIXTURE_SUPPORT_SCENE")
        files[path] = json.dumps(asm).encode()
        source = 'const string Package = "com.riseon.scene"; const string Range = ">=%s.0.0 <%s.0.0"; Regex.Match(version, @"^(%s)\\.x");'
        files["Editor/SceneModule.cs"] = (source % (5, 6, 5)).encode()
        self.assertNotIn("E_MODULE_RANGE", codes(files))
        for values in ((4, 5, 5), (5, 6, 4)):
            files["Editor/SceneModule.cs"] = (source % values).encode()
            self.assertIn("E_MODULE_RANGE", codes(files))

    def test_packages_that_code_compiles_against_are_declared(self):
        path = "Runtime/RiseOn.Fixture.asmdef"

        def result(references=(), source=None, package=None, optional=None, folder="Runtime"):
            files = good()
            asm = json.loads(files[path])
            asm["references"] = asm.get("references", []) + list(references)
            if optional:
                asm["versionDefines"] = asm.get("versionDefines", []) + [{"name": optional, "expression": "2.0.0", "define": "FIXTURE_SUPPORT_X"}]
            files[path] = json.dumps(asm).encode()
            if source:
                files[folder + "/Json.cs"] = source
            if package:
                manifest = json.loads(files["package.json"])
                manifest["dependencies"][package] = "2.0.0"
                files["package.json"] = json.dumps(manifest).encode()
            return codes(files)

        ugui, newtonsoft = "com.unity.ugui", "com.unity.nuget.newtonsoft-json"
        for reference in ("UnityEngine.UI", "GUID:2bafac87e7f4b9b418d9448d219b01ab", "Unity.TextMeshPro"):
            self.assertIn("E_DEP_UNDECLARED", result([reference]))
            self.assertNotIn("E_DEP_UNDECLARED", result([reference], package=ugui))
            self.assertNotIn("E_DEP_UNDECLARED", result([reference], optional=ugui))
        for source in (b"using Newtonsoft.Json;", b"using System;\r\nusing Newtonsoft.Json.Linq;", b"using J = Newtonsoft.Json.JsonConvert;"):
            self.assertIn("E_DEP_UNDECLARED", result(source=source))
            self.assertNotIn("E_DEP_UNDECLARED", result(source=source, package=newtonsoft))
        self.assertNotIn("E_DEP_UNDECLARED", result(source=b"// using Newtonsoft.Json;"))
        self.assertNotIn("E_DEP_UNDECLARED", result(source=b"using Newtonsoft.Json;", folder="Tests/Editor"))
