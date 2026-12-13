"""Exercise durable plan updates, real manual feature handoff and tamper refusal."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "tests")]
import engineering_lead as lead
from test_lead_feature import SPEC, CONFIG, PROPOSAL, REVIEW


class ResumeTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.plan = self.root / "plan.json"
        self.out = self.root / "team"
        self.args = lead.parse(["--plan", str(self.plan), "--out", str(self.out)])
        lead.case.save(self.root / "spec.json", SPEC)
        self.head = lead.case.git(ROOT, "rev-parse", "HEAD").strip()
        self.item = dict(id="order", kind="feature", repo=str(ROOT), head=self.head,
                         input="spec.json", map=str(CONFIG))
        lead.case.save(self.plan, {"tasks": [self.item]})

    def test_manual_resume_and_reject_forged_completion(self):
        # Probe host sandbox support separately so a dispatcher error cannot cause a skip.
        probe = subprocess.run([sys.executable, "-IB", ROOT / "tools/lead_feature.py",
                                "--repo", ROOT, "--commit", self.head, "--map", CONFIG,
                                "--input", self.root / "spec.json", "--out", self.root / "probe"],
                               text=True, capture_output=True, timeout=60)
        if probe.returncode and any(fragment in probe.stderr for fragment in (
                "sandbox_apply: Operation not permitted", "requires bubblewrap", "requires Node installed",
                "bwrap: Creating new namespace failed", "bwrap: No permissions to create")):
            self.skipTest(probe.stderr)
        self.assertEqual(probe.returncode, 0, probe.stderr)
        work = self.out / "order/work"
        for stage, response in [("proposal", PROPOSAL), ("review", REVIEW)]:
            self.assertEqual(lead.run(self.args)["tasks"]["order"], "awaiting_" + stage)
            lead.case.save(work / f"{stage}.json", response)
        self.assertEqual(lead.run(self.args)["status"], "ready_for_review")
        self.assertEqual(lead.run(self.args)["tasks"]["order"], "ready_for_review")
        self.assertEqual(lead.case.read(work / "after.json")["examples"][0]["stdout"], "$98\n")
        report = work / "report.json"
        lead.case.save(report, dict(lead.case.read(report), status="passed"))
        self.assertEqual(lead.run(self.args)["tasks"]["order"], "blocked")

    def test_append_and_stop(self):
        self.args.follow_plan = True
        self.args.cycles = 2
        second = dict(self.item, id="other")
        def append(_):
            lead.case.save(self.plan, {"tasks": [self.item, second]})
        with patch.object(lead.time, "sleep", side_effect=append), patch.object(
                lead, "execute", return_value={"status": "decline"}) as dispatch:
            self.assertEqual(set(lead.run(self.args)["tasks"]), {"order", "other"})
            self.assertEqual(dispatch.call_count, 2)
        lead.case.save(self.plan, {"tasks": [second]})
        with self.assertRaises(ValueError):
            lead.run(self.args)
        (self.out / "STOP").touch()
        self.assertEqual(lead.run(self.args)["status"], "paused")

    def test_plan_cannot_grant_push_or_model_access(self):
        for extra in ({"codex": True}, {"push": True}, {"kind": "shell"}, {"depends_on": ["order"]}):
            lead.case.save(self.plan, {"tasks": [{**self.item, **extra}]})
            with self.assertRaises(ValueError):
                lead.run(self.args)
        self.assertFalse(self.out.exists())


if __name__ == "__main__":
    unittest.main()
