"""Offline regressions at the service/queue and PR/repair boundaries."""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_lead_campaign as campaigns
import test_lead_pr as monitors
import test_lead_service as services
import lead_campaign as campaign
import lead_fix as fix
import lead_pr
import lead_service as service


class LeadContracts(unittest.TestCase):
    def fixture(self, cls):
        case = cls()
        self.addCleanup(case.doCleanups)
        case.setUp()
        return case

    def test_deferred_display_does_not_replace_waiting_receipt(self):
        c = self.fixture(services.ServiceTests)
        repo = services.PROJECT["repository"]
        c.add(dict(id="up", kind="pr", repository=repo, pr=17, branch="trial", head=c.head),
              dict(c.task("child", "report.txt"), depends_on=["up"]))
        statuses = ["passed", "pending", "passed", "passed"]
        with patch.object(fix, "execute", side_effect=[{"status": s} for s in statuses]) as remote:
            for i, (child, used) in enumerate([("awaiting_triage", 2), ("deferred", 3),
                                               ("awaiting_triage", 4), ("needs_info", 6)]):
                if i == 3:
                    request, = (c.out / "queue/child/cases").rglob("triage.request.json")
                    reply = dict(kind="needs_info", gate="open", area="CLI", reason="missing input",
                                 stdin="", wrong_signal="", expected_stdout="", control_stdin="")
                    (request.parent / "triage.json").write_text(json.dumps(reply))
                result = c.invoke("--repository", repo)
                self.assertEqual(result["tasks"], dict(up=statuses[i], child=child))
                self.assertEqual(result["dispatches"], used)
        self.assertEqual(remote.call_count, 4)
        self.assertFalse(any(call.args[0].push or call.args[0].codex for call in remote.call_args_list))

    def test_service_honors_queue_lock_and_rechecks_inputs_before_reservation(self):
        c = self.fixture(services.ServiceTests)
        c.add(c.task("job"))
        args = service.parse(c.args())
        service.configure(args)
        tasks = service.read_tasks(args, {})
        queue = c.out / "queue"
        queue.mkdir(parents=True)
        state = dict(dispatches=0, tasks={}, active=[], board={})
        with patch.object(service.lead, "execute") as worker:
            with service.locked(queue / "queue.lock"), self.assertRaises(BlockingIOError):
                service.dispatch(args, tasks, state)
            (c.root / "known.txt").write_text("changed after validation")
            with self.assertRaises(ValueError):
                service.dispatch(args, tasks, state)
            worker.assert_not_called()
        self.assertEqual((state["dispatches"], state["active"]), (0, []))

    def test_new_pending_check_between_follow_and_monitor_defers_model(self):
        c = self.fixture(monitors.LeadPRTests)
        failed = monitors.observation("failed")
        c.github.return_value = dict(failed, pending_checks=1)
        pr = dict(state="open", draft=False, head=dict(sha=monitors.HEAD), base=dict(ref="main"))
        with patch.object(fix, "pull", return_value=pr), patch.object(fix, "inspect_pr", return_value=failed), \
                patch.object(fix, "git", return_value=monitors.HEAD):
            result = fix.execute(fix.options(["--repository", monitors.REPO, "--pr", "17", "--head", monitors.HEAD,
                                              "--out", str(c.out), "--branch", "trial", "--report", str(c.report),
                                              "--map", str(c.project), "--repo", str(c.repo), "--codex",
                                              "--reworks", "1", "--replacements", "2"]))
        c.handle.assert_not_called()
        self.assertEqual(result["status"], "pending")
        self.assertEqual(result["remote"], c.github.return_value)

    def test_pending_checks_during_each_repair_guard_stop_before_worker(self):
        c = self.fixture(monitors.LeadPRTests)
        failed = monitors.observation("failed")
        for stable_polls in (1, 2):
            with self.subTest(stable_polls=stable_polls):
                changed = dict(failed, pending_checks=1)
                c.github.side_effect = [failed] * stable_polls + [changed] * 4
                with self.assertRaises(lead_pr.MonitorError):
                    c.run_monitor(*c.repair, "--reworks", "1", "--replacements", "2")
                c.handle.assert_not_called()

    def test_campaign_keeps_annotation_bytes_and_rejects_line_ending_change(self):
        c = self.fixture(campaigns.CampaignTests)
        message = "red rate is too low by four\r\nObserved 2\r\n"

        def read(method, path):
            data = c.read(method, path)
            if "/annotations?" in path:
                data[0]["message"] = message
            return data

        c.api.side_effect = read
        self.assertEqual(c.invoke(push=False)["status"], "ready_for_review")
        frozen = c.out / "round-01/failure.txt"
        self.assertEqual(frozen.read_bytes(), message.encode())
        frozen.write_bytes(message.replace("\r\n", "\n").encode())
        with self.assertRaises((ValueError, lead_pr.MonitorError)):
            c.invoke()
        self.assertEqual(c.worker.call_count, 3)
        self.assertFalse(c.pushes)

    def test_named_actions_check_requires_unique_complete_match_at_the_head(self):
        target = dict(repository="example/app", head="a" * 40, check="unit")
        check = dict(id=10, name="unit", head_sha=target["head"], app={"slug": "github-actions"},
                     status="completed", conclusion="success", output={"annotations_count": 1})
        other = [dict(check, id=11, app={"slug": "other"}), dict(check, id=12, head_sha="b" * 40),
                 dict(check, id=13, name="integration")]
        note = dict(title="Poteto regression", annotation_level="failure", path="app.py", message="broken")
        with patch.object(fix, "github") as api:
            for conclusion in ("success", "failure"):
                selected = dict(check, conclusion=conclusion)
                runs = [*other, selected]
                data = dict(total_count=len(runs), check_runs=runs)
                api.side_effect = [data, data, [note]]
                self.assertEqual(campaign.green_check(target), conclusion == "success")
                if conclusion == "failure":
                    self.assertEqual(fix.annotation(target, ["app.py"])["check"], 10)
                else:
                    with self.assertRaises(ValueError):
                        fix.annotation(target, ["app.py"])
                for invalid in (dict(data, total_count=5),
                                dict(total_count=2, check_runs=[selected, dict(selected, id=14, status="queued")])):
                    api.side_effect = [invalid, invalid]
                    with self.assertRaises(ValueError):
                        campaign.green_check(target)
                    with self.assertRaises(ValueError):
                        fix.annotation(target, ["app.py"])


if __name__ == "__main__":
    unittest.main()
