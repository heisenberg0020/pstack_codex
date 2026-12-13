"""Replay the two archived Cloud prototypes through their stdin/stdout interface."""
import subprocess
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ORIGINAL = (HERE.parent / "attempts.csv").read_bytes()
EXPECTED = b"job,attempt,status\nA,1,ok\nB,2,ok\nC,1,failed\nD,1,ok\nE,3,ok\nF,1,ok\nG,2,failed\n"
CONFLICT = b"E,3,failed\n"
REVIEW = EXPECTED.replace(b"E,3,ok\n", b"E,3,needs_review\n")


def run(version, data):
    return subprocess.run(
        [sys.executable, str(HERE / version)], input=data, capture_output=True, check=False
    )


class PrototypeReplay(unittest.TestCase):
    def test_original_input_in_both_versions(self):
        for version in ("v1.py", "v2.py"):
            with self.subTest(version=version):
                result = run(version, ORIGINAL)
                self.assertEqual((result.returncode, result.stdout, result.stderr), (0, EXPECTED, b""))

    def test_v1_stops_on_conflict(self):
        result = run("v1.py", ORIGINAL + CONFLICT)
        self.assertEqual((result.returncode, result.stdout), (1, b""))
        self.assertIn(b"E, attempt 3: conflicting statuses", result.stderr)

    def test_v2_keeps_the_other_jobs(self):
        result = run("v2.py", ORIGINAL + CONFLICT)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, REVIEW, b""))

    def test_v2_ignores_row_order_and_duplicate_reports(self):
        header, *rows = (ORIGINAL + CONFLICT + CONFLICT).splitlines(keepends=True)
        result = run("v2.py", header + b"".join(reversed(rows)))
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, REVIEW, b""))

    def test_v2_newer_attempt_supersedes_an_old_conflict(self):
        result = run("v2.py", ORIGINAL + CONFLICT + b"E,10,ok\n")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, EXPECTED.replace(b"E,3,ok\n", b"E,10,ok\n"))
        self.assertEqual(result.stderr, b"")


if __name__ == "__main__":
    unittest.main()
