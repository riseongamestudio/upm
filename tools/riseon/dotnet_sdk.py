"""Check SDK selection for tools that load Roslyn from the selected .NET SDK."""
import json
import re
import xml.etree.ElementTree as ET


def check(files, report):
    for path, data in files.items():
        if not path.startswith("tools/") or not path.endswith(".csproj"):
            continue
        try:
            project = ET.fromstring(data)
        except ET.ParseError:
            report.add("E_DOTNET_SDK", path, "Invalid tool project XML")
            continue
        references = [node.get("HintPath", "") or node.findtext("HintPath", "")
                      for node in project.iter("Reference")]
        if not any("$(MSBuildSDKsPath)" in hint and "/Roslyn/" in hint.replace("\\", "/") for hint in references):
            continue
        target = project.findtext(".//TargetFramework", "")
        match = re.fullmatch(r"net([0-9]+)\.([0-9]+)", target)
        if not match:
            report.add("E_DOTNET_SDK", path, "SDK Roslyn tools require one explicit netX.Y target")
            continue
        try:
            pin = json.loads(files["global.json"].decode("utf-8-sig"))["sdk"]
            version = pin["version"]
            sdk = re.fullmatch(r"([0-9]+)\.([0-9]+)\.([0-9]+)", version)
            valid = (sdk is not None and sdk.group(1, 2) == match.group(1, 2)
                     and pin.get("rollForward", "patch") in
                         ("disable", "patch", "latestPatch", "feature", "latestFeature")
                     and pin.get("allowPrerelease") is False)
        except (KeyError, TypeError, ValueError, UnicodeError):
            valid = False
        if not valid:
            report.add("E_DOTNET_SDK", "global.json",
                       "Pin the repo-root SDK to the Roslyn tool target with allowPrerelease=false and no major/minor roll-forward: " + path)
