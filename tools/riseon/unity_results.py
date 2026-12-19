"""Verify Unity test execution from NUnit XML, rather than summary claims."""
from pathlib import Path
from xml.etree import ElementTree


def test_coverage(operations, rows, packages):
    """Require every discovered package suite and case to appear in results.

    Unity owns assembly/mode discovery. ElementTree owns NUnit syntax. A
    helper assembly may compile without tests; a package declaring test
    assemblies must still execute at least one real suite across both modes.
    """
    executed, compiled = set(), set()
    for operation, row in zip(operations, rows):
        if operation["kind"] not in {"editmode", "playmode"}:
            continue
        try:
            automatic = bool(operation.get("packageTestAssemblies"))
            names = row["testAssemblies"]
            compiled.update(row["compiledTestAssemblies"])
            suites = row["discoveredTestSuites"]
            discovered = {suite["assembly"]: suite["testCases"] for suite in suites}
            if (len(discovered) != len(suites) or any(
                    not isinstance(name, str) or not name or type(count) is not int or count <= 0
                    for name, count in discovered.items())):
                raise ValueError("Invalid Unity suite discovery")
            if automatic and set(names) != set(discovered):
                raise ValueError("Not every discovered package suite was selected")
            if row.get("empty") is True:
                if not automatic or names or discovered or row["passed"] != 0:
                    raise ValueError("Empty requested test phase")
                continue
            if not names or len(names) != len(set(names)) or row["failed"] != 0:
                raise ValueError("No unique passing test assemblies")
            xml = ElementTree.parse(Path(row["resultPath"])).getroot()
            if xml.tag != "test-run" or xml.get("result") != "Passed":
                raise ValueError("NUnit run did not pass")
            assemblies = [node for node in xml.iter("test-suite") if node.get("type") == "Assembly"]
            actual = {Path(node.get("name", "")).name.removesuffix(".dll"): node for node in assemblies}
            if len(actual) != len(assemblies) or set(actual) != set(names):
                raise ValueError("NUnit assembly results differ from selected suites")
            passed = 0
            for name, node in actual.items():
                cases = list(node.iter("test-case"))
                successes = sum(case.get("result") == "Passed" for case in cases)
                if (node.get("result") != "Passed" or successes == 0 or
                        any(case.get("result") not in {"Passed", "Skipped"} for case in cases) or
                        (automatic and len(cases) != discovered[name])):
                    raise ValueError("NUnit suite is failed, empty or incomplete: " + name)
                passed += successes
            if type(row["passed"]) is not int or passed != row["passed"]:
                raise ValueError("NUnit case counts differ from the batch receipt")
            executed.update(actual)
        except (KeyError, TypeError, OSError, ElementTree.ParseError) as error:
            raise ValueError("Missing or invalid Unity test evidence") from error
    for package in packages:
        if not set(package["assemblies"]).issubset(compiled):
            raise ValueError("Declared package test assemblies did not compile: " + package["name"])
        if package["assemblies"] and not executed.intersection(package.get("candidateAssemblies", package["assemblies"])):
            raise ValueError("Package with test asmdefs yielded zero tests: " + package["name"])
    return executed

# Helper API, not a pytest test function; callers invoke it directly.
test_coverage.__test__ = False
