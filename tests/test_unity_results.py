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
                    ET.SubElement(suite, "test-case", name=f"{name}.{index}", fullname=f"{name}.{index}", runstate="Runnable", result="Passed")
                self.counts(suite)
            self.counts(root)
            ET.ElementTree(root).write(path, encoding="utf-8")
            self.operations.append({"kind": mode, "packageTestAssemblies": self.packages[0]["candidateAssemblies"]})
            self.rows.append(dict(resultPath=str(path), passed=len(names) * 2, failed=0,
                                  testAssemblies=names, compiledTestAssemblies=["Helper", "Editor", "Player"],
                                  discoveredTestSuites=[dict(assembly=name, testCases=2) for name in names]))

    @staticmethod
    def counts(node):
        cases = list(node.iter("test-case"))
        node.attrib.update(testcasecount=str(len(cases)), total=str(len(cases)),
                           passed=str(sum(c.get("result") == "Passed" for c in cases)),
                           skipped=str(sum(c.get("result") == "Skipped" for c in cases)), failed="0", inconclusive="0")

    def test_every_discovered_suite_runs_with_helpers_and_unconventional_names(self):
        self.assertEqual(test_coverage(self.operations, self.rows, self.packages),
                         {"Editor", "Player", "Odd.Location"})

    def explicit(self, *, inherited=False, inventory=False, omit=False):
        row = self.rows[0]
        path = Path(row["resultPath"])
        root = ET.parse(path).getroot()
        suite = root.find("test-suite")
        case = suite.find("test-case")
        name = case.get("fullname")
        source = case
        if inherited:
            suite.remove(case)
            source = ET.SubElement(suite, "test-suite", type="TestFixture", fullname="Fixture", result="Skipped", label="Ignored", runstate="Explicit")
            source.append(case)
        source.set("runstate", "Explicit")
        case.attrib.update(result="Skipped", label="Ignored")
        ET.SubElement(ET.SubElement(source, "properties"), "property", name="_SKIPREASON", value="Fresh process only")
        row["passed"] -= 1
        if inventory:
            row["caseEvidenceVersion"] = 1
            for discovered in row["discoveredTestSuites"]:
                discovered["cases"] = [dict(fullName=f"{discovered['assembly']}.{i}", assembly=discovered["assembly"],
                    mode="editmode", runState="Runnable", disposition="required", explicitSource="", reason="", ancestors=["Fixture"]) for i in range(2)]
            row["discoveredTestSuites"][0]["cases"][0].update(runState="Explicit", disposition="excluded-explicit",
                                                                         explicitSource="Fixture" if inherited else name, reason="Fresh process only")
        if omit:
            (source if inherited else suite).remove(case)
            if inherited:
                suite.remove(source)
        for node in list(root.iter("test-suite"))[::-1] + [root]:
            self.counts(node)
            if int(node.get("skipped")):
                node.set("result", "Skipped:Ignored" if node is root else "Skipped")
                node.set("label", "Ignored")
        ET.ElementTree(root).write(path, encoding="utf-8")
        return root, suite, case

    def test_legacy_explicit_metadata_proves_aggregate_skip_including_inherited_fixture(self):
        for inherited in (False, True):
            self.setUp()
            self.explicit(inherited=inherited)
            validation = {}
            test_coverage(self.operations, self.rows, self.packages, validation=validation)
            self.assertEqual(validation["passed"], 5)
            self.assertEqual(validation["excludedExplicitCases"][0]["fullName"], "Editor.0")
            self.assertEqual(validation["excludedExplicitCases"][0]["reason"], "Fresh process only")

    def test_new_inventory_keeps_excluded_case_when_allowlist_omits_it_from_xml(self):
        self.explicit(inherited=True, inventory=True, omit=True)
        validation = {}
        test_coverage(self.operations, self.rows, self.packages, validation=validation)
        self.assertEqual(len(validation["excludedExplicitCases"]), 1)
        self.assertEqual(self.rows[0]["discoveredTestSuites"][0]["testCases"], 2)

    def test_explicit_execution_is_rejected_even_when_it_passes(self):
        root, _, case = self.explicit(inventory=True)
        case.attrib.update(result="Passed", label="")
        ET.ElementTree(root).write(self.rows[0]["resultPath"], encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Explicit case executed"):
            test_coverage(self.operations, self.rows, self.packages)

    def test_arbitrary_ignore_reason_does_not_prove_explicit(self):
        root, _, case = self.explicit()
        case.set("runstate", "Ignored")
        ET.ElementTree(root).write(self.rows[0]["resultPath"], encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Non-Explicit"):
            test_coverage(self.operations, self.rows, self.packages)

    def test_new_case_contract_rejects_unknown_missing_and_contradictory_evidence(self):
        self.explicit(inventory=True, omit=True)
        original = deepcopy(self.rows)
        mutations = [
            lambda r: r.update(caseEvidenceVersion=2),
            lambda r: r.update(caseEvidenceVersion=True),
            lambda r: r.update(caseEvidenceVersion=None),
            lambda r: r.pop("caseEvidenceVersion"),
            lambda r: r.update(empty="true"),
            lambda r: r["discoveredTestSuites"][0]["cases"][0].update(reason=""),
            lambda r: r["discoveredTestSuites"][0]["cases"][0].update(runState="Unknown"),
            lambda r: r["discoveredTestSuites"][0]["cases"][1].update(fullName="absent"),
            lambda r: r["discoveredTestSuites"][0]["cases"][1].update(runState="Ignored"),
            lambda r: r["discoveredTestSuites"][0]["cases"][1].update(disposition="not-selected"),
            lambda r: r["discoveredTestSuites"][0]["cases"].pop(),
            lambda r: r.update(failed=False),
        ]
        for mutate in mutations:
            rows = deepcopy(original)
            mutate(rows[0])
            with self.subTest(row=rows[0]), self.assertRaises(ValueError):
                test_coverage(self.operations, rows, self.packages)

    def test_every_nunit_aggregate_must_match_cases_and_outcome(self):
        root, suite, _ = self.explicit(inherited=True)
        path = Path(self.rows[0]["resultPath"])
        original = path.read_bytes()
        for tag, key, value in (("test-run", "total", "99"), ("test-suite", "passed", "3"),
                                ("test-suite", "inconclusive", "1"), ("test-suite", "result", "Failed"),
                                ("test-run", "result", "Passed"), ("test-run", "skipped", "")):
            root = ET.fromstring(original)
            node = root if tag == "test-run" else root.find("test-suite")
            node.set(key, value)
            ET.ElementTree(root).write(path, encoding="utf-8")
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                test_coverage(self.operations, self.rows, self.packages)

    def test_only_explicit_package_still_fails_zero_runnable_test_gate(self):
        self.explicit(inventory=True, omit=True)
        row = self.rows[0]
        suite = row["discoveredTestSuites"][0]
        suite["cases"] = suite["cases"][:1]
        suite["testCases"] = 1
        row.update(empty=True, passed=0, testAssemblies=["Editor"], discoveredTestSuites=[suite])
        with self.assertRaisesRegex(ValueError, "zero tests"):
            test_coverage(self.operations[:1], [row], [dict(name="only.explicit", assemblies=["Editor"])])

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
