"""Verify case evidence, Explicit exclusions and NUnit aggregate consistency."""
from pathlib import Path
from xml.etree import ElementTree


STATES = {"Runnable", "Explicit", "Ignored", "Skipped", "NotRunnable"}


def _integer(value):
    if type(value) is not int or value < 0:
        raise ValueError("Invalid Unity case count")
    return value


def _names(value):
    if (not isinstance(value, list) or any(not isinstance(x, str) or not x for x in value)
            or len(set(value)) != len(value)):
        raise ValueError("Invalid Unity assembly names")
    return set(value)


def _xml_cases(node, inherited=None):
    state = node.get("runstate")
    if state is not None and state not in STATES:
        raise ValueError("Unknown NUnit runstate")
    if state == "Explicit":
        inherited = node
    if state in {"Ignored", "Skipped", "NotRunnable"} and inherited is None:
        raise ValueError("Non-Explicit NUnit node is not runnable")
    if node.tag == "test-case":
        yield node, inherited
    else:
        for child in node:
            if child.tag in {"test-suite", "test-case"}:
                yield from _xml_cases(child, inherited)


def _aggregates(root):
    # Validate every aggregate, including fixtures; summary strings never override cases.
    for node in root.iter():
        if node.tag not in {"test-run", "test-suite"}:
            continue
        cases = list(node.iter("test-case"))
        counts = dict(total=len(cases), passed=sum(c.get("result") == "Passed" for c in cases),
                      skipped=sum(c.get("result") == "Skipped" for c in cases), failed=0, inconclusive=0)
        for key, expected in counts.items():
            raw = node.get(key, "")
            if not raw.isdecimal() or int(raw) != expected:
                raise ValueError("NUnit aggregate count contradiction: " + key)
        # NUnit testcasecount describes the unfiltered source tree, even at
        # project-level suites containing unselected assemblies. Execution
        # counters above and the separate discovery inventory must match exactly.
        raw = node.get("testcasecount", "")
        if not raw.isdecimal() or int(raw) < len(cases):
            raise ValueError("Invalid NUnit testcasecount")
        result = node.get("result")
        if result == "Passed":
            if counts["skipped"] or node.get("label"):
                raise ValueError("NUnit Passed aggregate contains skipped cases")
        elif result in {"Skipped", "Skipped:Ignored"}:
            if counts["skipped"] == 0 or node.get("label", "Ignored") != "Ignored":
                raise ValueError("Unproven NUnit aggregate skip")
        else:
            raise ValueError("NUnit aggregate did not pass")


def test_coverage(operations, rows, packages, *, validation=None):
    """Validate new case inventories or read-only legacy NUnit runstate evidence.

    New receipts enumerate all leaves before selection. Legacy receipts have only
    discovered counts, so XML runstate (including ancestors) proves exclusions;
    they cannot prove corrected selector behavior. Optional validation receives a
    separate normalized case report; input receipts are never changed.
    """
    if len(operations) != len(rows):
        raise ValueError("Batch operation count differs from result rows")
    executed, compiled, report = set(), set(), []
    for operation, row in zip(operations, rows):
        mode = operation["kind"]
        if mode not in {"editmode", "playmode"}:
            continue
        try:
            automatic = bool(operation.get("packageTestAssemblies"))
            names = _names(row["testAssemblies"])
            compiled.update(_names(row["compiledTestAssemblies"]))
            suites = row["discoveredTestSuites"]
            discovered = {suite["assembly"]: _integer(suite["testCases"]) for suite in suites}
            if len(discovered) != len(suites) or any(not name or count == 0 for name, count in discovered.items()):
                raise ValueError("Invalid Unity suite discovery")
            if automatic and names != set(discovered):
                raise ValueError("Not every discovered package suite was selected")
            if automatic and not set(discovered).issubset(operation["packageTestAssemblies"]):
                raise ValueError("Discovery contains assemblies outside the package plan")
            if "testAssemblies" in operation and names != _names(operation["testAssemblies"]):
                raise ValueError("Requested test assemblies differ from the receipt")
            if not names.issubset(discovered):
                raise ValueError("Selected assembly was not discovered")
            if _integer(row["failed"]) != 0:
                raise ValueError("Failed Unity cases")
            version = row.get("caseEvidenceVersion")
            if "empty" in row and type(row["empty"]) is not bool:
                raise ValueError("Invalid Unity empty-phase evidence")
            if "caseEvidenceVersion" in row and (type(version) is not int or version != 1):
                raise ValueError("Unknown Unity case evidence version")
            if version is None and any("cases" in suite for suite in suites):
                raise ValueError("Case inventory has no evidence version")
            inventory = {}
            if version == 1:
                for suite in suites:
                    cases = suite["cases"]
                    if not isinstance(cases, list) or len(cases) != suite["testCases"]:
                        raise ValueError("Unity discovery case count mismatch")
                    for case in cases:
                        name = case["fullName"]
                        key = (suite["assembly"], name)
                        state, disposition = case["runState"], case["disposition"]
                        if (not isinstance(name, str) or not name or key in inventory or
                                case["assembly"] != suite["assembly"] or case["mode"] != mode or state not in STATES):
                            raise ValueError("Invalid Unity case identity or metadata")
                        ancestors = _names(case["ancestors"])
                        lineage = ancestors | {name}
                        filters = operation.get("testNames", [])
                        positive = {f for f in filters if not f.startswith("!")}
                        negative = {f[1:] for f in filters if f.startswith("!")}
                        selected = (not positive or bool(positive & lineage)) and not negative & lineage
                        if state == "Explicit":
                            if (disposition != "excluded-explicit" or not isinstance(case["reason"], str) or
                                    not case["reason"] or case["explicitSource"] not in lineage):
                                raise ValueError("Unproven Explicit exclusion")
                            report.append(dict(case))
                        elif (disposition != ("required" if selected else "not-selected") or
                              (automatic and disposition != "required") or case["reason"] or case["explicitSource"]):
                            raise ValueError("Invalid non-Explicit selection")
                        elif selected and state != "Runnable":
                            raise ValueError("Non-Explicit discovery case is not runnable")
                        inventory[key] = case
            if row.get("empty") is True:
                if _integer(row["passed"]) != 0:
                    raise ValueError("Empty phase claims passing tests")
                if not discovered:
                    if not automatic or names:
                        raise ValueError("Empty requested test phase")
                elif version != 1 or any(c["disposition"] != "excluded-explicit" for c in inventory.values()):
                    raise ValueError("Empty phase has required cases")
                continue
            if not names:
                raise ValueError("No unique passing test assemblies")
            xml = ElementTree.parse(Path(row["resultPath"])).getroot()
            if xml.tag != "test-run":
                raise ValueError("Invalid NUnit root")
            assemblies = [node for node in xml.iter("test-suite") if node.get("type") == "Assembly"]
            actual = {Path(node.get("name", "").replace("\\", "/")).name.removesuffix(".dll"): node for node in assemblies}
            required = {assembly for (assembly, _), c in inventory.items() if c["disposition"] == "required"} if version == 1 else names
            if (len(actual) != len(assemblies) or not required.issubset(actual) or not set(actual).issubset(names)
                    or len(list(xml.iter("test-case"))) != sum(len(list(n.iter("test-case"))) for n in assemblies)):
                raise ValueError("NUnit assembly results differ from selected suites")
            passed, seen = 0, set()
            for assembly, node in actual.items():
                cases = list(_xml_cases(node))
                raw_count = node.get("testcasecount", "")
                if not raw_count.isdecimal() or int(raw_count) not in {len(cases), discovered[assembly]}:
                    raise ValueError("NUnit assembly discovery count contradiction")
                if version is None and automatic and len(cases) != discovered[assembly]:
                    raise ValueError("NUnit suite is incomplete: " + assembly)
                for case, explicit in cases:
                    name = case.get("fullname")
                    key = (assembly, name)
                    if not name or key in seen:
                        raise ValueError("Missing or duplicate NUnit case identity")
                    seen.add(key)
                    entry = inventory.get(key)
                    if version == 1:
                        if entry is None or entry["disposition"] == "not-selected":
                            raise ValueError("Undiscovered or unselected NUnit case")
                        excluded = entry["disposition"] == "excluded-explicit"
                        if explicit is not None and not excluded:
                            raise ValueError("NUnit Explicit metadata contradicts discovery")
                    else:
                        excluded = explicit is not None
                    if excluded:
                        if case.get("result") != "Skipped" or case.get("label") != "Ignored":
                            raise ValueError("Explicit case executed or was not excluded")
                        if version is None:
                            reason = explicit.find("./properties/property[@name='_SKIPREASON']")
                            report.append(dict(fullName=name, assembly=assembly, mode=mode, runState="Explicit",
                                               disposition="excluded-explicit", explicitSource=explicit.get("fullname") or name,
                                               reason=reason.get("value") if reason is not None else "NUnit Explicit"))
                    elif case.get("result") != "Passed" or case.get("label") or case.get("runstate", "Runnable") != "Runnable":
                        raise ValueError("Non-Explicit case did not pass: " + name)
                    else:
                        passed += 1
                        executed.add(assembly)
                if not cases:
                    raise ValueError("Empty NUnit assembly: " + assembly)
            if version == 1 and any(c["disposition"] == "required" and key not in seen for key, c in inventory.items()):
                raise ValueError("Missing required NUnit case")
            _aggregates(xml)
            if passed != _integer(row["passed"]):
                raise ValueError("NUnit case counts differ from the batch receipt")
        except (KeyError, TypeError, AttributeError, OSError, ElementTree.ParseError) as error:
            raise ValueError("Missing or invalid Unity test evidence") from error
    for package in packages:
        if not set(package["assemblies"]).issubset(compiled):
            raise ValueError("Declared package test assemblies did not compile: " + package["name"])
        if package["assemblies"] and not executed.intersection(package.get("candidateAssemblies", package["assemblies"])):
            raise ValueError("Package with test asmdefs yielded zero tests: " + package["name"])
    if validation is not None:
        validation.update(executedAssemblies=sorted(executed), excludedExplicitCases=report,
                          passed=sum(row["passed"] for op, row in zip(operations, rows) if op["kind"] in {"editmode", "playmode"}))
    return executed

# Helper API, not a pytest test function; callers invoke it directly.
test_coverage.__test__ = False
