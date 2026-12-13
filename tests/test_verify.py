"""Black-box checks for tools/verify.py, including a deliberately broken copy."""
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class VerifyTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        self.script = Path(__file__).resolve().parents[1] / "tools/verify.py"

    def run_cli(self, script, out, expected=0):
        result = subprocess.run([sys.executable, str(script), "--out", str(out)],
                                cwd=self.work, capture_output=True, timeout=20)
        self.assertEqual(result.returncode, expected, result.stderr or result.stdout)
        return json.loads((out / "report.json").read_bytes())

    def test_replay_and_refuse_overwrite(self):
        first = self.work / "first"
        report = self.run_cli(self.script, first)
        self.assertTrue(report["ok"])
        self.assertEqual((first / "v1-conflict.stdout").read_bytes(), b"")
        self.assertIn(b"E,3,needs_review\n", (first / "v2-conflict.stdout").read_bytes())
        again = self.run_cli(first / "tools/verify.py", self.work / "second")
        self.assertEqual(report, again)
        self.assertEqual(self.run_cli(self.script, first, 2), report)
        for name, digest in report["sha256"].items():
            self.assertEqual(hashlib.sha256((first / name).read_bytes()).hexdigest(), digest)

    def test_regression_and_missing_file(self):
        copy = self.work / "copy"
        self.run_cli(self.script, copy)
        driver = copy / "tools/verify.py"
        cli = copy / "experiments/prototype-feedback/v2.py"
        cli.write_bytes(cli.with_name("v1.py").read_bytes())
        broken = self.work / "broken"
        report = self.run_cli(driver, broken, 1)
        self.assertFalse(report["ok"])
        self.assertTrue(report["cases"]["v2-normal"]["ok"])
        self.assertIn("stdout", report["cases"]["v2-conflict"]["failed"])
        self.assertIn(b"conflicting statuses", (broken / "v2-conflict.stderr").read_bytes())
        cli.unlink()
        self.assertIn("v2.py", self.run_cli(driver, self.work / "missing", 1)["error"])


if __name__ == "__main__":
    unittest.main()
