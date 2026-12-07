"""Run the complete fixture suite and report its slowest tests on every CI OS."""
import sys

sys.dont_write_bytecode = True

from pathlib import Path
import time
import unittest


class TimedResult(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.durations = []

    def startTest(self, test):
        from tooling_test_support import guard_user_wide_state
        guard_user_wide_state(test)
        self.started = time.perf_counter()
        super().startTest(test)

    def stopTest(self, test):
        self.durations.append((time.perf_counter() - self.started, test.id()))
        super().stopTest(test)


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root))
    sys.path.insert(0, str(root / "tools"))
    from riseon.user_state import repair_legacy_path
    repair_legacy_path()
    suite = unittest.defaultTestLoader.discover(str(root / "tests"))
    result = unittest.TextTestRunner(verbosity=2, resultclass=TimedResult).run(suite)
    print("\nSlowest fixtures (seconds):", flush=True)
    for duration, name in sorted(result.durations, reverse=True)[:20]:
        print(f"{duration:8.3f}  {name}", flush=True)
    raise SystemExit(0 if result.wasSuccessful() else 1)
