"""Replay a fork CI approval transition and upstream changes without GitHub requests."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_lead_fork as fixtures
import lead_ci
import lead_fork


class ForkWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ForkTests()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.scan = ["--repository", "owner/app", "--query", "price"]
        self.args = [*self.scan, "--fork", "user/app", "--branch", "topic",
                     "--repo", str(self.fixture.repo), "--out", str(self.fixture.out)]

    def test_recheck_same_run_follows_the_pr_head_without_repeating_a_code_change(self):
        fixture = self.fixture
        args = lead_fork.parse([*self.args, "--pr", "14", "--run-id", "71"])
        waiting = dict(head=fixture.head, state="pending", reason="action_required", action_required=True)
        passed = dict(head=fixture.head, state="passed", reason="checks_passed")
        with patch.object(lead_ci, "inspect_pr", side_effect=[waiting, passed, lead_ci.InspectionError]) as read:
            first = lead_fork.run(args)
            self.assertEqual(first["checks"], waiting)
            self.assertIn("action_required", lead_fork.checklist(first))
            read.assert_called_once_with("owner/app", 14, fixture.head, inspect_draft=True, run_id=71)
            second = lead_fork.run(args)
            self.assertEqual(second["checks"], passed)
            self.assertFalse(second["recheck"])
            fixture.remote = fixture.commit("price", "changed\n")
            with self.assertRaises(lead_ci.InspectionError):
                lead_fork.run(args)
            read.assert_called_with("owner/app", 14, fixture.remote, inspect_draft=True, run_id=71)
            self.assertEqual(json.loads((fixture.out / "latest.json").read_text()), second)

    def test_repeated_scans_and_unbounded_or_rapid_polling_are_rejected(self):
        self.assertEqual(lead_fork.parse(self.args).rounds, 1)
        for args in ([*self.scan, "--scan", "--rounds", "2"], [*self.args, "--rounds", "0"],
                     [*self.args, "--rounds", "1441"], [*self.args, "--rounds", "2", "--interval", "29"]):
            with self.subTest(args=args), redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                lead_fork.parse(args)

    def test_changed_upstream_updates_latest_and_stop_prevents_next_query(self):
        fixture = self.fixture
        elapsed = 0

        def advance(seconds):
            nonlocal elapsed
            elapsed += seconds
            if elapsed == 30:
                fixture.upstream("price")
            if elapsed > 30:
                (fixture.out / "STOP").touch()

        with patch("time.sleep", side_effect=advance), redirect_stdout(StringIO()):
            args = lead_fork.parse([*self.args, "--rounds", "3", "--interval", "30"])
            lead_fork.follow(args)
            self.assertEqual(len(list(fixture.out.glob("round-*.json"))), 2)
            first = json.loads((fixture.out / "round-0001.json").read_text())
            second = json.loads((fixture.out / "latest.json").read_text())
            self.assertIn("patch", first)
            self.assertNotIn("patch", second)
            self.assertEqual(second["moved"], ["base"])
            self.assertEqual(second["merge"]["conflicts"], ["price"])
            self.assertEqual(second["target"]["base"], fixture.base)
            self.assertTrue(second["recheck"])
            fixture.calls.clear()
            lead_fork.follow(args)
            self.assertEqual(fixture.calls, [])


if __name__ == "__main__":
    unittest.main()
