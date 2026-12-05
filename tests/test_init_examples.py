"""Build metadata from the three documented init commands using a skeleton double."""
import argparse
import json
from pathlib import Path
import shlex
import unittest
from unittest.mock import patch

from test_tooling import good
from tools.riseon import init_pack


class InitExampleTests(unittest.TestCase):
    def test_documented_descriptions_reach_manifest_in_american_english(self):
        readme = (Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8-sig")
        commands = [line for line in readme.splitlines() if line.startswith("python ") and "cli.py init " in line]
        self.assertEqual(len(commands), 3)
        expected = ["Widget tools for Unity developers", "Example initialization for Unity developers",
                    "Example network utilities for Unity developers"]
        skeleton = {}
        for path, data in good().items():
            target = path.replace("RiseOn.Fixture", "RiseOn.PackageName")
            if target in init_pack.FILES:
                skeleton[target] = data.replace(b"com.riseon.fixture", b"com.riseon.packagename").replace(b"Fixture", b"PackageName")
        skeleton[".gitignore"] = b".riseon-state/\n.riseon-cache/\n"
        parser = argparse.ArgumentParser()
        init_pack.add_commands(parser.add_subparsers(dest="command", required=True))
        for command, description in zip(commands, expected):
            with self.subTest(description=description):
                tokens = shlex.split(command.replace("<40-hex-SHA>", "a" * 40))
                args = parser.parse_args(tokens[2:])
                self.assertEqual(args.description, description)
                with patch.object(init_pack, "read_ref", return_value=skeleton) as read_ref:
                    _, output, _ = init_pack.build(args)
                prefix = "" if args.path == "." else args.path + "/"
                manifest = json.loads(output[prefix + "package.json"])
                self.assertEqual(manifest["description"], description)
                self.assertEqual(manifest["name"], args.package)
                read_ref.assert_called_once_with(args.template_root, args.template_sha)
