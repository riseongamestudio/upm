"""Production compile checks must not require assemblies reserved for test runs."""
import unittest

from tools.riseon import sandbox


class ProductionAssemblyTests(unittest.TestCase):
    def test_test_assemblies_are_not_required_without_a_test_run(self):
        inventory = [{"assemblies": [
            {"name": "RiseOn.Fixture", "defineConstraints": ["ODIN_INSPECTOR_4_1"]},
            {"name": "RiseOn.Fixture.Editor", "includePlatforms": ["Editor"],
             "defineConstraints": ["ODIN_INSPECTOR_4_1"]},
            {"name": "RiseOn.Fixture.PlayModeTests", "autoReferenced": False,
             "optionalUnityReferences": ["TestAssemblies"], "defineConstraints": ["ODIN_INSPECTOR_4_1"]},
            {"name": "RiseOn.Fixture.Editor.Tests", "includePlatforms": ["Editor"],
             "optionalUnityReferences": ["TestAssemblies"],
             "defineConstraints": ["ODIN_INSPECTOR_4_1", "UNITY_INCLUDE_TESTS"]},
            {"name": "RiseOn.Fixture.ConstrainedTests",
             "defineConstraints": ["ODIN_INSPECTOR_4_1", "UNITY_INCLUDE_TESTS"]},
            {"name": "RiseOn.Fixture.OptionalProduction", "autoReferenced": False,
             "defineConstraints": ["ODIN_INSPECTOR_4_1", "FEATURE"]},
        ]}]
        for target in ("Editor", "Android", "iOS"):
            with self.subTest(target=target):
                expected = {"RiseOn.Fixture", "RiseOn.Fixture.OptionalProduction"}
                if target == "Editor":
                    expected.add("RiseOn.Fixture.Editor")
                self.assertEqual(set(sandbox.required_assemblies(inventory, target)), expected)
