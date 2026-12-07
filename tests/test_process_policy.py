"""Keep first-run capable process entry points under the shared policy."""
import ast
from pathlib import Path
import re
import unittest
import yaml


class ProcessPolicyTests(unittest.TestCase):
    def test_workflow_first_run_flags_cover_sdk_setup(self):
        root = Path(__file__).resolve().parents[1]
        for name in ("tooling-tests.yml", "pack-lint.yml", "pack-release.yml"):
            workflow = yaml.safe_load((root / ".github/workflows" / name).read_bytes())
            self.assertEqual(workflow["env"]["DOTNET_ADD_GLOBAL_TOOLS_TO_PATH"], "false")
            self.assertEqual(workflow["env"]["DOTNET_GENERATE_ASPNET_CERTIFICATE"], "false")

    def test_dotnet_processes_use_the_environment_helper(self):
        root = Path(__file__).resolve().parents[1]
        found = 0
        for folder in ("tools", "tests"):
            for path in (root / folder).rglob("*.py"):
                tree = ast.parse(path.read_bytes())
                environments = {node.targets[0].id for node in ast.walk(tree)
                                if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
                                and isinstance(node.value, ast.Call) and isinstance(node.value.func, ast.Name)
                                and node.value.func.id == "dotnet_env"}
                for node in ast.walk(tree):
                    if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute) or node.func.attr not in {"run", "call", "Popen", "check_output"}:
                        continue
                    if not node.args or not isinstance(node.args[0], ast.List) or not node.args[0].elts:
                        continue
                    command = ast.unparse(node.args[0].elts[0]).lower()
                    if "dotnet" not in command:
                        continue
                    found += 1
                    env = next((kw.value for kw in node.keywords if kw.arg == "env"), None)
                    safe = ((isinstance(env, ast.Call) and isinstance(env.func, ast.Name) and env.func.id == "dotnet_env") or
                            (isinstance(env, ast.Name) and env.id in environments))
                    self.assertTrue(safe, f"{path.relative_to(root)}:{node.lineno}: dotnet requires dotnet_env")
        self.assertGreaterEqual(found, 5)

    def test_owned_scripts_do_not_write_global_configuration(self):
        root = Path(__file__).resolve().parents[1]
        forbidden = re.compile(r"EditorPrefs\.(?:Set|Delete)|git\s+config\s+--global|\bsetx\s|\bdev-certs\s+https\s+--trust|\bnuget\s+(?:config|sources)\b", re.I)
        for folder in ("tools", "sandbox"):
            for path in (root / folder).rglob("*"):
                if path.suffix in {".ps1", ".sh", ".cs"}:
                    self.assertIsNone(forbidden.search(path.read_text(encoding="utf-8-sig")), str(path))
