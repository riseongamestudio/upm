"""Session integrity, process failures and complete execution evidence."""
import copy
import io
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from riseon import prepush, prepush_protocol as protocol, release
from tooling_test_support import guard_user_wide_state


class ProtocolTests(unittest.TestCase):
    def stream(self):
        stream = io.StringIO()
        writer = protocol.Writer(stream, "session")
        writer.emit("phase", phase="bootstrap")
        writer.emit("phase", phase="command_started", jobIndex=0, commandIndex=0)
        writer.emit("result", payloadSha256="digest", report={"ok": True, "results": []})
        return stream.getvalue().encode()

    def test_complete_session_uses_json_types_and_exact_request(self):
        report, events = protocol.report(self.stream(), "session", "digest")
        self.assertTrue(report["ok"])
        self.assertEqual([e["sequence"] for e in events], [0, 1, 2])

    def test_missing_corrupt_reordered_duplicate_or_foreign_events_never_pass(self):
        original = self.stream().splitlines(keepends=True)
        streams = [b"", b"[]", b"noise\n" + b"".join(original), b"".join(original[:-1]),
                   b"".join(original[1:]), b"".join(original + original[-1:]),
                   b"".join([original[1], original[0], original[2]]),
                   self.stream().replace(b'"session"', b'"foreign"'),
                   self.stream().replace(b'"digest"', b'"other"'),
                   self.stream().replace(b'"sequence": 1', b'"sequence": 7'),
                   self.stream().replace(b'"report": {"ok": true, "results": []}', b'"report": []'),
                   self.stream() + b'\xff']
        for data in streams:
            with self.subTest(data=data), self.assertRaises((ValueError, UnicodeError)):
                protocol.report(data, "session", "digest")

    def native(self, source, timeout=60):
        guard_user_wide_state(self)
        os_key = {"win32": "windows", "darwin": "macos", "linux": "linux"}[sys.platform]
        # Exercise the real bootstrap and pipes without Git/venv setup in these
        # protocol-only fixtures. Native jobs are covered in test_prepush.
        with patch.object(Path, "read_text", return_value=source):
            return prepush.run_host(b"", {"python": sys.executable, "timeout": timeout}, os_key)

    def test_native_noise_and_large_logs_cannot_become_protocol_records(self):
        report = self.native("""def execute(payload, settings, progress):
    print('unstructured library output')
    progress('command_started', jobIndex=0, commandIndex=0)
    return {'ok': True, 'log': 'x' * (512 * 1024)}
""")
        self.assertEqual(len(report["log"]), 512 * 1024)
        evidence = json.loads(Path(report["transport"]["evidence"]).read_bytes())
        self.assertIn("unstructured library output", evidence["stderr"])
        self.assertNotIn("unstructured library output", evidence["stdout"])
        self.assertEqual(evidence["exitCode"], 0)

    def test_native_exception_and_abrupt_exit_keep_phase_and_native_status(self):
        for failure, native_exit in [("raise ValueError('controlled exception')", 3),
                                     ("raise SystemExit(0)", 0),
                                     ("import os; os._exit(23)", 23)]:
            source = "def execute(payload, settings, progress):\n    progress('command_started', jobIndex=0, commandIndex=0)\n    " + failure + "\n"
            with self.subTest(failure=failure), self.assertRaises(release.ReleaseError) as raised:
                self.native(source)
            path = Path(str(raised.exception).split("; evidence: ")[-1])
            evidence = json.loads(path.read_bytes())
            self.assertEqual(evidence["exitCode"], native_exit)
            self.assertIn("command_started", evidence["stdout"])
            if native_exit == 3:
                self.assertIn("controlled exception", evidence["stderr"])
                self.assertIn("Traceback", evidence["stderr"])

    def test_native_payload_corruption_fails_before_worker_execution(self):
        run = subprocess.run
        def corrupt(command, **kwargs):
            kwargs["input"] += b"corrupted in transit"
            return run(command, **kwargs)
        with patch.object(prepush.subprocess, "run", side_effect=corrupt), self.assertRaises(release.ReleaseError) as raised:
            self.native("def execute(*args): raise AssertionError('must not execute')")
        evidence = json.loads(Path(str(raised.exception).split("; evidence: ")[-1]).read_bytes())
        self.assertIn("Prepush payload checksum differs", evidence["stderr"])
        self.assertNotIn("must not execute", evidence["stderr"])
        self.assertEqual(len(evidence["stdout"].splitlines()), 1)

    def test_timeout_or_spawn_failure_persists_available_diagnostics(self):
        for failure in [subprocess.TimeoutExpired(["python"], 1, output=b'partial ghp_fakecredential', stderr=b'blocked'),
                        FileNotFoundError("missing host")]:
            with patch.object(prepush.subprocess, "run", side_effect=failure), self.assertRaises(release.ReleaseError) as raised:
                self.native("def execute(*args): return {'ok': True}")
            evidence = json.loads(Path(str(raised.exception).split("; evidence: ")[-1]).read_bytes())
            self.assertEqual(evidence["error"], type(failure).__name__)
            self.assertTrue(evidence["errorMessage"])
            if isinstance(failure, subprocess.TimeoutExpired):
                self.assertIn("[REDACTED]", evidence["stdout"])
                self.assertNotIn("ghp_fakecredential", evidence["stdout"])
                self.assertEqual(evidence["stderr"], "blocked")

    def test_labels_cannot_replace_commands_or_cross_job_ref_or_os_boundaries(self):
        job = dict(workflow="ci", job="test", matrix={}, os="linux", refName="main",
                   commands=[{"run": "first"}, {"run": "second"}])
        identity = dict(workflow="ci", job="test", matrix={}, os="linux", ref="main", exitCode=0, jobIndex=0)
        rows = [dict(identity, command="first", commandIndex=0), dict(identity, command="second", commandIndex=1), dict(identity, state="JOB_VERIFIED")]
        prepush.require_results({"results": rows}, [job])
        mutations = [rows[1:], rows[:-1], rows[::-1], [rows[-1]], rows + rows[-1:], rows + [None]]
        for field, value in [("command", "wrong"), ("exitCode", 1), ("job", "other"),
                             ("matrix", {"x": "y"}), ("ref", "tag"), ("os", "windows"), ("jobIndex", 1), ("commandIndex", 1)]:
            changed = copy.deepcopy(rows)
            changed[0][field] = value
            mutations.append(changed)
        for mutated in mutations:
            with self.subTest(rows=mutated), self.assertRaises(release.ReleaseError):
                prepush.require_results({"results": mutated}, [job])


if __name__ == "__main__":
    unittest.main()
