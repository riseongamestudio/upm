"""Public repository contract shared by check/init/release/sandbox."""
import json
import re
from pathlib import PurePosixPath

SCHEMA_VERSION = 1
MAX_FILES = 20000
MAX_FILE_BYTES = 32 * 1024 * 1024
MAX_TOTAL_BYTES = 256 * 1024 * 1024
# Vendor inventory, 2026-12-02: FirebaseMirror release 6.16.0, asset 799984629:
# https://github.com/riseongamestudio/FirebaseMirror/releases/download/6.16.0/com.google.firebase.app-6.16.0.tgz
# Largest tgz: 270,762,969 B; tar: 959,139,840 B; largest native .so: 891,556,344 B.
# Round up with headroom; source/JSON budgets above remain independent.
# GitHub requires each release file < 2 GiB:
# https://docs.github.com/en/repositories/releasing-projects-on-github/about-releases#storage-and-bandwidth-quotas
MAX_ARCHIVE_BYTES = 384 * 1024 * 1024
MAX_ARCHIVE_FILE_BYTES = 1024 * 1024 * 1024
MAX_ARCHIVE_TOTAL_BYTES = 1280 * 1024 * 1024
REGISTRIES = {
    "com.riseon": "https://upm.riseongamestudio.com",
    "com.google.firebase": "https://upm.riseongamestudio.com",
    "appsflyer-unity-plugin": "https://upm.riseongamestudio.com",
    "com.google": "https://package.openupm.com",
    "com.cysharp": "https://package.openupm.com",
    "com.annulusgames": "https://package.openupm.com",
    "com.applovin": "https://unity.packages.applovin.com",
    "com.unity": "https://packages.unity.com",
}


# BuiltInPackages manifests verified in Unity 6000.3.19f1.
UNITY_VERSION = "6000.3.19f1"
UNITY_MODULES = frozenset({
    'com.unity.modules.accessibility',
    'com.unity.modules.adaptiveperformance',
    'com.unity.modules.ai',
    'com.unity.modules.amd',
    'com.unity.modules.androidjni',
    'com.unity.modules.animation',
    'com.unity.modules.assetbundle',
    'com.unity.modules.audio',
    'com.unity.modules.cloth',
    'com.unity.modules.director',
    'com.unity.modules.hierarchy',
    'com.unity.modules.hierarchycore',
    'com.unity.modules.imageconversion',
    'com.unity.modules.imgui',
    'com.unity.modules.jsonserialize',
    'com.unity.modules.nvidia',
    'com.unity.modules.particlesystem',
    'com.unity.modules.physics',
    'com.unity.modules.physics2d',
    'com.unity.modules.screencapture',
    'com.unity.modules.subsystems',
    'com.unity.modules.terrain',
    'com.unity.modules.terrainphysics',
    'com.unity.modules.tilemap',
    'com.unity.modules.ui',
    'com.unity.modules.uielements',
    'com.unity.modules.uielementsnative',
    'com.unity.modules.umbra',
    'com.unity.modules.unityanalytics',
    'com.unity.modules.unitywebrequest',
    'com.unity.modules.unitywebrequestassetbundle',
    'com.unity.modules.unitywebrequestaudio',
    'com.unity.modules.unitywebrequesttexture',
    'com.unity.modules.unitywebrequestwww',
    'com.unity.modules.vectorgraphics',
    'com.unity.modules.vehicles',
    'com.unity.modules.video',
    'com.unity.modules.vr',
    'com.unity.modules.wind',
    'com.unity.modules.xr',
})

# Fixed-version packages shipped in Unity 6000.3.19f1 BuiltInPackages.
# Feature sets with "default" dependencies are not exact package contracts.
UNITY_BUILTIN_PACKAGES = {
    "com.unity.2d.sprite": {
        "version": "1.0.0",
        "dependencies": {}
    },
    "com.unity.2d.tilemap": {
        "version": "1.0.0",
        "dependencies": {
            "com.unity.modules.tilemap": "1.0.0",
            "com.unity.modules.uielements": "1.0.0"
        }
    },
    "com.unity.adaptiveperformance": {
        "version": "6.0.0",
        "dependencies": {
            "com.unity.modules.adaptiveperformance": "1.0.0"
        }
    },
    "com.unity.adaptiveperformance.google.android": {
        "version": "6.0.0",
        "dependencies": {
            "com.unity.modules.adaptiveperformance": "1.0.0",
            "com.unity.modules.androidjni": "1.0.0"
        }
    },
    "com.unity.ext.nunit": {
        "version": "2.0.5",
        "dependencies": {}
    },
    "com.unity.multiplayer.center": {
        "version": "1.0.1",
        "dependencies": {
            "com.unity.modules.uielements": "1.0.0"
        }
    },
    "com.unity.package-manager-ui": {
        "version": "2.2.0",
        "dependencies": {}
    },
    "com.unity.path-tracing": {
        "version": "1.0.0",
        "dependencies": {
            "com.unity.collections": "1.2.4",
            "com.unity.render-pipelines.core": "12.1.6",
            "com.unity.mathematics": "1.2.6",
            "com.unity.burst": "1.7.4",
            "com.unity.rendering.denoising": "1.0.4",
            "com.unity.modules.imageconversion": "1.0.0"
        }
    },
    "com.unity.render-pipelines.core": {
        "version": "17.3.0",
        "dependencies": {
            "com.unity.burst": "1.8.14",
            "com.unity.mathematics": "1.3.2",
            "com.unity.ugui": "2.0.0",
            "com.unity.collections": "2.4.3",
            "com.unity.modules.physics": "1.0.0",
            "com.unity.modules.terrain": "1.0.0",
            "com.unity.modules.jsonserialize": "1.0.0"
        }
    },
    "com.unity.render-pipelines.high-definition": {
        "version": "17.3.0",
        "dependencies": {
            "com.unity.modules.video": "1.0.0",
            "com.unity.modules.animation": "1.0.0",
            "com.unity.modules.imageconversion": "1.0.0",
            "com.unity.render-pipelines.core": "17.3.0",
            "com.unity.shadergraph": "17.3.0",
            "com.unity.visualeffectgraph": "17.3.0",
            "com.unity.render-pipelines.high-definition-config": "17.3.0"
        }
    },
    "com.unity.render-pipelines.high-definition-config": {
        "version": "17.3.0",
        "dependencies": {
            "com.unity.render-pipelines.core": "17.3.0"
        }
    },
    "com.unity.render-pipelines.universal": {
        "version": "17.3.0",
        "dependencies": {
            "com.unity.render-pipelines.core": "17.3.0",
            "com.unity.shadergraph": "17.3.0",
            "com.unity.render-pipelines.universal-config": "17.0.3"
        }
    },
    "com.unity.render-pipelines.universal-config": {
        "version": "17.0.3",
        "dependencies": {
            "com.unity.render-pipelines.core": "17.0.3"
        }
    },
    "com.unity.rendering.denoising": {
        "version": "1.0.5",
        "dependencies": {}
    },
    "com.unity.sentis": {
        "version": "2.2.0",
        "dependencies": {
            "com.unity.ai.inference": "2.2.1"
        }
    },
    "com.unity.shaderanalysis": {
        "version": "1.0.0",
        "dependencies": {}
    },
    "com.unity.shadergraph": {
        "version": "17.3.0",
        "dependencies": {
            "com.unity.render-pipelines.core": "17.3.0",
            "com.unity.searcher": "4.9.3"
        }
    },
    "com.unity.test-framework": {
        "version": "1.6.0",
        "dependencies": {
            "com.unity.ext.nunit": "2.0.3",
            "com.unity.modules.imgui": "1.0.0",
            "com.unity.modules.jsonserialize": "1.0.0"
        }
    },
    "com.unity.textmeshpro": {
        "version": "5.0.0",
        "dependencies": {
            "com.unity.ugui": "2.0.0"
        }
    },
    "com.unity.ugui": {
        "version": "2.0.0",
        "dependencies": {
            "com.unity.modules.ui": "1.0.0",
            "com.unity.modules.imgui": "1.0.0"
        }
    },
    "com.unity.ui": {
        "version": "2.0.0",
        "dependencies": {}
    },
    "com.unity.ui.builder": {
        "version": "2.0.0",
        "dependencies": {}
    },
    "com.unity.ui.test-framework": {
        "version": "6.3.0",
        "dependencies": {
            "com.unity.ext.nunit": "2.0.3",
            "com.unity.modules.imgui": "1.0.0",
            "com.unity.modules.uielements": "1.0.0"
        }
    },
    "com.unity.visualeffectgraph": {
        "version": "17.3.0",
        "dependencies": {
            "com.unity.shadergraph": "17.3.0",
            "com.unity.render-pipelines.core": "17.3.0"
        }
    },
    "nuget.mono-cecil": {
        "version": "1.0.0",
        "dependencies": {
            "com.unity.nuget.mono-cecil": "1.10.1"
        }
    }
}

def json_object(data):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"Duplicate JSON key: {key}")
            result[key] = value
        return result
    def invalid_constant(token):
        raise ValueError(f"Invalid JSON constant: {token}")
    try:
        value = json.loads(data.decode("utf-8-sig"), object_pairs_hook=unique, parse_constant=invalid_constant)
    except RecursionError as error:
        raise ValueError("JSON nesting exceeds parser capacity") from error
    if not isinstance(value, dict):
        raise ValueError("Expected JSON object")
    return value


def package_path(value):
    if value == ".":
        return value
    if not isinstance(value, str) or not value or "\\" in value or ":" in value:
        raise ValueError("Package path must be '.' or one folder")
    path = PurePosixPath(value)
    if len(path.parts) != 1 or path.parts[0] in (".", "..") or str(path) != value:
        raise ValueError("Packages must be at root or exactly one level deep")
    return value


def load(data):
    value = json_object(data)
    if value.get("schemaVersion") != SCHEMA_VERSION:
        raise ValueError("Expected riseon-pack.json schemaVersion 1")
    if not isinstance(value.get("repository"), str) or not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", value["repository"]):
        raise ValueError("repository must be owner/repo")
    packs = value.get("packages")
    if not isinstance(packs, list) or not packs:
        raise ValueError("packages must be a nonempty array")
    paths, names = set(), set()
    for pack in packs:
        if not isinstance(pack, dict):
            raise ValueError("Invalid package entry")
        path = package_path(pack.get("path"))
        name, namespace = pack.get("name", ""), pack.get("namespace", "")
        if not isinstance(name, str) or not isinstance(namespace, str) or not re.fullmatch(r"[a-z0-9][a-z0-9._-]*", name) or not re.fullmatch(r"RiseOn(?:\.[A-Za-z_][A-Za-z0-9_]*)+", namespace):
            raise ValueError("Invalid package name or namespace")
        if path in paths or name in names:
            raise ValueError("Duplicate package path/name")
        paths.add(path)
        names.add(name)
        from .analyzers import declarations
        declarations(pack)
    if "." in paths and len(paths) != 1:
        raise ValueError("Cannot mix root package and subpackages")
    registries = value.get("registries", REGISTRIES)
    if not isinstance(registries, dict) or any(not isinstance(k, str) or not isinstance(v, str) or not v.startswith("https://") for k, v in registries.items()):
        raise ValueError("registries must map scopes to HTTPS URLs")
    return value


def registry_for(name, registries=None):
    mapping = REGISTRIES if registries is None else registries
    matches = [scope for scope in mapping if name == scope or name.startswith(scope + ".")]
    if not matches:
        raise ValueError(f"No registry mapping for {name}")
    return mapping[max(matches, key=len)]
