"""The gate must prove execution for the whole discovered suite, not a label."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from xml.etree import ElementTree as ET

from riseon.unity_results import test_coverage


class UnityResultTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.packages = [{"name": "com.riseon.pack", "assemblies": ["Helper", "Editor", "Player"],
                          "candidateAssemblies": ["Helper", "Editor", "Player", "Odd.Location"]}]
        self.operations, self.rows = [], []
        for mode, names in (("editmode", ["Editor", "Odd.Location"]), ("playmode", ["Player"])):
            path = self.root / (mode + '.xml')
            root = ET.Element("test-run", result="Passed")
            for name in names:
                suite = ET.SubElement(root, "test-suite", type="Assembly", name=name + ".dll", result="Passed")
                for index in range(2):
                    ET.SubElement(suite, "test-case", name=f"{name}.{index}", result="Passed")
            ET.ElementTree(root).write(path, encoding="utf-8")
            self.operations.append({"kind": mode, "packageTestAssemblies": self.packages[0]["candidateAssemblies"]})
            self.rows.append(dict(resultPath=str(path), passed=len(names) * 2, failed=0,
                                  testAssemblies=names, compiledTestAssemblies=["Helper", "Editor", "Player"],
                                  discoveredTestSuites=[dict(assembly=name, testCases=2) for name in names]))

    def test_every_discovered_suite_runs_with_helpers_and_unconventional_names(self):
        self.assertEqual(test_coverage(self.operations, self.rows, self.packages),
                         {"Editor", "Player", "Odd.Location"})

    def test_positive_aggregate_cannot_hide_any_incomplete_suite(self):
        mutations = [
            lambda row: row.update(testAssemblies=["Editor"]),
            lambda row: row.update(discoveredTestSuites=row["discoveredTestSuites"] * 2),
            lambda row: row["discoveredTestSuites"][0].update(testCases=3),
            lambda row: row.update(resultPath=str(self.root / "absent.xml")),
            lambda row: row.update(passed=True),
        ]
        for mutate in mutations:
            rows = deepcopy(self.rows)
            mutate(rows[0])
            with self.subTest(row=rows[0]), self.assertRaises(ValueError):
                test_coverage(self.operations, rows, self.packages)

    def test_xml_is_the_authority_for_missing_empty_failed_or_unrun_cases(self):
        original = Path(self.rows[0]["resultPath"]).read_bytes()
        for kind in ("missing-suite", "placeholder", "empty-suite", "omitted-case", "failed-case", "inconclusive", "bad-xml"):
            path = Path(self.rows[0]["resultPath"])
            root = ET.fromstring(original)
            suite = root.find("test-suite")
            if kind == "missing-suite":
                root.remove(suite)
            elif kind == "placeholder":
                suite.set("name", "Gate.Placeholder.dll")
            elif kind == "empty-suite":
                suite.clear()
            elif kind == "omitted-case":
                suite.remove(suite.find("test-case"))
            elif kind in {"failed-case", "inconclusive"}:
                suite.find("test-case").set("result", "Failed" if kind == "failed-case" else "Inconclusive")
            ET.ElementTree(root).write(path, encoding="utf-8")
            if kind == "bad-xml":
                path.write_text("<", encoding="utf-8")
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                test_coverage(self.operations, self.rows, self.packages)

    def test_another_package_cannot_hide_zero_discovered_tests(self):
        packages = self.packages + [{"name": "com.riseon.empty", "assemblies": ["Zero.Tests"]}]
        for row in self.rows:
            row["compiledTestAssemblies"].append("Zero.Tests")
        with self.assertRaisesRegex(ValueError, "zero tests"):
            test_coverage(self.operations, self.rows, packages)

    def test_empty_mode_requires_package_discovery_and_cannot_cover_declared_package(self):
        row = dict(empty=True, passed=0, failed=0, testAssemblies=[], compiledTestAssemblies=["Zero"],
                   discoveredTestSuites=[])
        self.assertEqual(test_coverage([dict(kind="playmode", packageTestAssemblies=["Runtime"])],
                                      [row], []), set())
        with self.assertRaisesRegex(ValueError, "zero tests"):
            test_coverage([dict(kind="playmode", packageTestAssemblies=["Zero"])], [row],
                          [dict(name="com.riseon.empty", assemblies=["Zero"])])
        with self.assertRaises(ValueError):
            test_coverage([dict(kind="playmode")], [row], [])
