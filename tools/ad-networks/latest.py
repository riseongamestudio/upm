"""Prints, or writes with --write, the newest version of every ad package in a Unity project's manifest.

python tools/ad-networks/latest.py <project>/Packages/manifest.json [--write]
"""
import concurrent.futures
import json
import sys
import urllib.request

REGISTRIES = {"com.applovin": "https://unity.packages.applovin.com/"}
AD_PACKAGES = ("com.applovin", "com.google.ads", "com.google.external-dependency-manager")


def newest(name):
    registry = next((url for scope, url in REGISTRIES.items() if name.startswith(scope)), "https://package.openupm.com/")
    with urllib.request.urlopen(registry + name, timeout=30) as response:
        package = json.load(response)
    return name, package.get("dist-tags", {}).get("latest") or list(package["versions"])[-1]


def main():
    path = sys.argv[1]
    with open(path, encoding="utf-8") as file:
        manifest = json.load(file)
    dependencies = manifest["dependencies"]
    names = [name for name in dependencies if name.startswith(AD_PACKAGES)]
    with concurrent.futures.ThreadPoolExecutor(12) as pool:
        for name, version in pool.map(newest, names):
            print(f"{'  ' if dependencies[name] == version else '* '}{name} {dependencies[name]} -> {version}")
            dependencies[name] = version
    if "--write" in sys.argv:
        with open(path, "w", encoding="utf-8", newline="\n") as file:
            file.write(json.dumps(manifest, indent=2) + "\n")


main()
