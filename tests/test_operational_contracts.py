"""Exercise public-action gates with local repositories and the existing offline forges."""
import argparse
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_benny_draft as drafts
import test_lead_campaign as campaigns
import test_lead_fix as fixes
import lead_pr


class OperationalContracts(unittest.TestCase):
    def fixture(self, cls):
        case = cls()
        self.addCleanup(case.doCleanups)
        case.setUp()
        return case

    def test_python_draft_entry_requires_explicit_destination_too(self):
        c = self.fixture(drafts.DraftTests)
        args = argparse.Namespace(case=c.case, publish=True, repository=None, base="main")
        with self.assertRaises(ValueError):
            drafts.benny_draft.run(args)
        c.api.assert_not_called()

    def test_approval_wait_after_repair_invalidates_push(self):
        c = self.fixture(fixes.LeadFixTests)
        c.build.side_effect = lambda *_: c.inspect.return_value.update(action_required=True) or fixes.NEXT
        with self.assertRaises(ValueError):
            c.invoke(*c.flags, "--push")
        c.push.assert_not_called()
        self.assertFalse((c.out / "intent.json").exists())

    def test_pr_base_commit_changes_during_replay(self):
        c = self.fixture(fixes.LeadFixTests)
        c.pr["base"]["sha"] = "d" * 40
        c.build.side_effect = lambda *_: c.pr["base"].update(sha="e" * 40) or fixes.NEXT
        with self.assertRaises((ValueError, lead_pr.MonitorError)):
            c.invoke(*c.flags, "--push")
        self.assertFalse((c.out / "intent.json").exists())
        c.push.assert_not_called()

    def test_retarget_between_runs_invalidates_existing_case(self):
        c = self.fixture(fixes.LeadFixTests)
        self.assertEqual(c.invoke(*c.flags)["status"], "ready_for_review")
        c.pr["base"]["ref"] = "other"
        with self.assertRaises((ValueError, lead_pr.MonitorError)):
            c.invoke(*c.flags, "--push")
        c.worker.assert_called_once()
        c.push.assert_not_called()

    def test_failure_and_approval_wait_cannot_dispatch_or_push(self):
        c = self.fixture(fixes.LeadFixTests)
        c.inspect.return_value.update(action_required=True, pending_checks=1)
        c.invoke(*c.flags, "--push")
        c.worker.assert_not_called()
        c.push.assert_not_called()

    def test_rerun_pending_disallows_stale_failure_annotation(self):
        c = self.fixture(fixes.LeadFixTests)
        rerun = dict(c.check, id=14, conclusion=None, status="in_progress")
        c.checks.update(total_count=2, check_runs=[c.check, rerun])
        with self.assertRaises(ValueError):
            c.invoke(*c.flags, "--push")
        c.worker.assert_not_called()
        c.push.assert_not_called()

    def test_symlink_report_never_copied_to_monitor(self):
        c = self.fixture(fixes.LeadFixTests)
        link = c.root / "linked-report"
        link.symlink_to(c.report)
        with self.assertRaises(lead_pr.MonitorError):
            c.invoke(*c.flags[:-2], "--report", str(link), "--push")
        self.assertFalse((c.out / "failure.txt").exists())
        c.worker.assert_not_called()

    def test_large_report_never_copied_to_monitor(self):
        c = self.fixture(fixes.LeadFixTests)
        c.report.write_text("x" * 65537)
        with self.assertRaises(lead_pr.MonitorError):
            c.invoke(*c.flags[:-2], "--report", str(c.report), "--push")
        self.assertFalse((c.out / "failure.txt").exists())
        c.worker.assert_not_called()

    def test_nonprivate_monitor_rejected_before_reading_report(self):
        c = self.fixture(fixes.LeadFixTests)
        c.out.mkdir()
        c.out.chmod(0o755)
        with self.assertRaises(ValueError):
            c.invoke(*c.flags)
        self.assertEqual(list(c.out.iterdir()), [])
        c.github.assert_not_called()

    def test_nonprivate_campaign_dir_rejected_before_writing_or_querying(self):
        c = self.fixture(campaigns.CampaignTests)
        c.out.mkdir()
        c.out.chmod(0o755)
        with self.assertRaises(ValueError):
            c.invoke()
        self.assertEqual(list(c.out.iterdir()), [])
        c.api.assert_not_called()

    def test_campaign_does_not_resume_a_rebased_round(self):
        c = self.fixture(campaigns.CampaignTests)
        upstream = "d" * 40

        def read(method, path):
            result = c.read(method, path)
            if path.endswith("/pulls/17"):
                result["base"]["sha"] = upstream
            return result

        c.api.side_effect = read
        self.assertEqual(c.invoke(push=False)["status"], "ready_for_review")
        upstream = "e" * 40
        with self.assertRaises((ValueError, lead_pr.MonitorError)):
            c.invoke()
        self.assertFalse(c.pushes)
