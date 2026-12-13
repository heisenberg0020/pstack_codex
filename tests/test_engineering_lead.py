"""Exercise scheduling and authority with private files and offline service doubles."""
import fcntl
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Barrier, Lock
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import engineering_lead as lead
from lead_ci import InspectionError
from lead_pr import MonitorError

HEAD = "a1" * 20
OTHER = "b2" * 20


def qa(name, repo="one", **extra):
    return dict(id=name, kind="qa", repo=repo, map="map.json", head=HEAD, **extra)


def pr(name="pr", **extra):
    return dict(id=name, kind="pr", repository="example/app", pr=17, branch="fix/units", head=HEAD) | extra


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.plan = self.root / "plan.json"
        self.out = self.root / "queue"
        for repo in ("one", "two"):
            (self.root / repo).mkdir()
        (self.root / "map.json").write_text('{"commands":[["unit-test"]]}')
        (self.root / "input.txt").write_text("A local report")
        (self.root / "review.json").write_text("{}")
        self.head = self.enterContext(patch("engineering_lead.case.git", return_value=HEAD))
        self.remote = self.enterContext(patch("engineering_lead.lead_fix.execute", return_value={"status": "passed"}))
        self.local = self.enterContext(patch("engineering_lead.subprocess.run", side_effect=self.worker))
        self.benny = self.enterContext(patch("engineering_lead.benny_watch.handle"))
        self.pause = self.enterContext(patch("engineering_lead.time.sleep"))

    def submit(self, *tasks, flags=()):
        if tasks:
            self.plan.write_text(json.dumps({"tasks": tasks}))
        return lead.run(lead.parse(["--plan", str(self.plan), "--out", str(self.out), *flags]))

    def worker(self, argv, **kwargs):
        self.assertEqual(argv[:2], [sys.executable, "-IB"])
        self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)
        self.assertNotIn("publish", argv)
        program = Path(argv[2]).name
        out = Path(argv[argv.index("--out") + 1])
        out.mkdir()
        config = Path(argv[argv.index("--map") + 1])
        self.assertEqual(config.name, "map.frozen")
        if program == "project_qa.py":
            (out / "map.json").write_bytes(config.read_bytes())
            (out / "command-0.log").write_text("OK")
            artifacts = {p.name: sha256(p.read_bytes()).hexdigest() for p in out.iterdir()}
            report = dict(status="passed", commit=HEAD, map_sha256=artifacts["map.json"],
                          artifacts=artifacts, checks=[dict(kind="command", status="passed")])
            lead.case.save(out / "report.json", report)
        elif program == "sandcastle.py":
            self.assertEqual(argv[3], "prepare")
            self.assertNotIn("--codex", argv)
            report = {"status": "ready_for_review", "digest": "e" * 64}
        else:
            self.fail(f"Unexpected command {program}")
        return subprocess.CompletedProcess(argv, 0, json.dumps(report).encode(), b"")

    def test_invalid_dependencies_duplicate_pr_and_embedded_authority_stop_before_work(self):
        for tasks in ([qa("x", depends_on=["missing"])],
                      [qa("x", depends_on=["y"]), qa("y", depends_on=["x"])],
                      [qa("x"), qa("x")], [qa("x", depends_on=["x"])],
                      [pr(), pr("second", repository="EXAMPLE/App")],
                      [pr(push=True)], [qa("x", codex=True)], [pr(repo="one", map="map.json")]):
            with self.subTest(tasks=tasks), self.assertRaises(ValueError):
                self.submit(*tasks)
        self.remote.assert_not_called()
        self.local.assert_not_called()
        self.assertFalse(self.out.exists())

    def test_plan_pins_normalized_paths_inputs_and_task_identity_across_restarts(self):
        task = pr(repo="one", map="map.json", input="input.txt")
        self.submit(task)
        bound = lead.case.read(self.out / "plan.json")["pr"]
        self.assertEqual(bound["repo"], str(self.root / "one"))
        for name, filename in (("input", "input.txt"), ("map", "map.json")):
            path = self.root / filename
            original = path.read_bytes()
            self.assertEqual((self.out / "pr" / (name + ".frozen")).read_bytes(), original)
            path.write_bytes(original + b" ")
            with self.assertRaises(MonitorError):
                self.submit()
            path.write_bytes(original)
        with self.assertRaises(MonitorError):
            self.submit(dict(task, head=OTHER))
        self.remote.assert_called_once()

    def test_push_scope_cannot_be_claimed_by_the_plan_or_other_tasks(self):
        task = pr(repo="one", map="map.json", check="units")
        for flags in (("--push-task", "pr"), ("--codex", "--push-task", "qa"),
                      ("--codex", "--push-task", "absent")):
            with self.assertRaises(ValueError):
                self.submit(task, qa("qa"), flags=flags)
        with self.assertRaises(ValueError):
            self.submit(pr(), flags=("--codex", "--push-task", "pr"))
        self.remote.assert_not_called()
        self.local.assert_not_called()
        other = dict(task, id="other", pr=18, branch="fix/other")
        self.submit(task, other, flags=("--codex", "--push-task", "pr"))
        self.assertEqual({c.args[0].pr: c.args[0].push for c in self.remote.call_args_list},
                         {17: True, 18: False})
        self.remote.reset_mock()
        self.submit()
        for call in self.remote.call_args_list:
            self.assertFalse(call.args[0].push or call.args[0].codex)

    def test_each_sweep_rechecks_pending_or_previously_green_pr_before_dependent_work(self):
        self.remote.side_effect = [{"status": "pending"}, {"status": "passed"},
                                   {"status": "head_changed", "head": OTHER}]
        task = qa("test", depends_on=["pr"])
        result = self.submit(task, pr(), flags=("--cycles", "2", "--interval", "30"))
        self.assertEqual(result["status"], "passed")
        self.pause.assert_called_once_with(30)
        self.local.assert_called_once()
        again = self.submit()
        self.assertEqual(again["tasks"], {"pr": "head_changed", "test": "deferred"})
        self.assertEqual(lead.case.read(self.out / "summary.json")["test"]["waiting_on"], ["pr"])
        self.assertEqual(self.remote.call_count, 3)
        self.local.assert_called_once()

    def test_draft_green_pending_proposals_and_unreachable_pr_never_unlock_dependents(self):
        self.remote.side_effect = [{"status": "draft_green"}, {"status": "ready_for_review"},
                                   {"status": "review_required"}, {"status": "blocked"},
                                   InspectionError("unable to query"), ValueError("not verified")]
        for status in ("draft_green", "ready_for_review", "review_required", "blocked", "unavailable", "blocked"):
            result = self.submit(pr(inspect_draft=True), qa("child", depends_on=["pr"]))
            self.assertEqual(result["tasks"], {"pr": status, "child": "deferred"})
            self.assertNotEqual(result["status"], "passed")
            self.assertTrue(self.remote.call_args.args[0].inspect_draft)
        self.local.assert_not_called()

    def test_independent_projects_run_together_but_aliases_of_one_checkout_serialize(self):
        (self.root / "alias").symlink_to(self.root / "one", target_is_directory=True)
        barrier = Barrier(2, timeout=5)
        seen, active = set(), set()
        lock = Lock()

        def concurrent(argv, **kwargs):
            repo = argv[argv.index("--repo") + 1]
            name = Path(argv[argv.index("--out") + 1]).parent.name
            with lock:
                self.assertNotIn(repo, active)
                seen.add(name)
                active.add(repo)
            try:
                if name in ("a", "c"):
                    barrier.wait()
                return self.worker(argv, **kwargs)
            finally:
                with lock:
                    active.remove(repo)

        self.local.side_effect = concurrent
        result = self.submit(qa("a"), qa("b", "alias"), qa("c", "two"), flags=("--workers", "3"))
        self.assertEqual(result["status"], "passed")
        self.assertEqual(seen, {"a", "b", "c"})
        self.submit()
        self.assertEqual(self.local.call_count, 3)

    def test_cached_qa_requires_the_same_checkout_report_and_artifacts(self):
        for change in ("head", "report.json", "command-0.log", "map.json"):
            with self.subTest(change=change):
                self.out = self.root / ("queue-" + change)
                self.head.return_value = HEAD
                self.local.reset_mock()
                self.assertEqual(self.submit(qa("job"))["status"], "passed")
                saved = lead.case.read(self.out / "state.json")["job"]
                if change == "head":
                    self.head.return_value = OTHER
                else:
                    path = self.out / "job" / saved["evidence"] / change
                    path.write_bytes(path.read_bytes() + b" ")
                self.assertEqual(self.submit()["tasks"]["job"], "blocked")
                self.local.assert_called_once()

    def test_interrupted_feature_is_not_dispatched_again_and_missing_proof_blocks(self):
        self.out.mkdir()
        work = dict(qa("feature"), kind="feature", input="input.txt")
        lead.case.save(self.plan, {"tasks": [work, qa("child", depends_on=["feature"])]})
        lead.case.save(self.out / "state.json", {"feature": {"status": "running"}})
        with self.assertRaises(ValueError):
            self.submit()
        lead.case.save(self.out / "plan.json", lead.assignments(self.plan))
        for status, expected in (("running", "needs_reconciliation"), ("ready_for_review", "blocked")):
            lead.case.save(self.out / "state.json", {"feature": {"status": status}})
            result = self.submit(work, qa("child", depends_on=["feature"]), flags=("--codex",))
            self.assertEqual(result["tasks"], {"feature": expected, "child": "deferred"})
        self.local.assert_not_called()

    def test_candidate_only_prepares_and_never_releases_or_unlocks_child(self):
        task = dict(qa("package"), kind="candidate", version="v1.2.3", review="review.json")
        result = self.submit(task, qa("later", depends_on=["package"]), flags=("--codex",))
        self.assertEqual(result["tasks"], {"package": "ready_for_review", "later": "deferred"})
        self.local.assert_called_once()
        self.remote.assert_not_called()
        self.benny.assert_not_called()

    def test_feedback_recovery_requires_unchanged_proof_and_patch(self):
        task = dict(qa("report"), kind="feedback", input="input.txt")
        folder = self.out / "report" / "cases" / "synthetic"
        folder.mkdir(parents=True)
        lead.case.save(folder / "case.json", {"commit": HEAD})
        patch_path = folder / "candidate.patch"
        patch_path.write_text("verified")
        verdict = dict(case=str(folder), status="ready_for_review", proof="fingerprint",
                       patch_sha256=sha256(patch_path.read_bytes()).hexdigest())
        lead.case.save(folder / "result.json", verdict)
        lead.case.save(folder / "replayed.json", {"proof": verdict["proof"]})
        self.benny.return_value = verdict
        with patch("engineering_lead.case.create", return_value=folder):
            self.assertEqual(self.submit(task)["status"], "ready_for_review")
            self.assertIsNone(self.benny.call_args.args[0].publish)
            self.assertFalse(self.benny.call_args.args[0].codex)
            self.assertEqual(self.submit()["status"], "ready_for_review")
            patch_path.write_text("stale")
            self.assertEqual(self.submit()["tasks"]["report"], "blocked")
        self.benny.assert_called_once()
        self.local.assert_not_called()
        self.remote.assert_not_called()

    def test_follow_plan_handles_intervals_not_divisible_by_thirty(self):
        self.submit(qa("poll"), flags=("--follow-plan", "--cycles", "2", "--interval", "45"))
        self.assertEqual([c.args[0] for c in self.pause.call_args_list], [30, 15])

    def test_repeat_checks_require_first_receipt_on_resume(self):
        task = qa("repeat")
        self.plan.write_text(json.dumps({"tasks": [task]}))
        prior = lead.assignments(self.plan)["repeat"]
        lead.memory.learn(self.out / ".history.sqlite", prior, {"status": "failed"})
        self.assertEqual(self.submit()["status"], "passed")
        self.assertEqual(self.local.call_count, 2)
        result = lead.case.read(self.out / "state.json")["repeat"]
        first = self.out / "repeat" / result["first_evidence"]
        (first / "report.json").write_text("{}")
        self.assertEqual(self.submit()["tasks"]["repeat"], "blocked")

    def test_stop_and_exclusive_queue_lock_prevent_dispatch(self):
        self.out.mkdir()
        (self.out / "STOP").touch()
        self.assertEqual(self.submit(qa("hold"))["status"], "paused")
        with (self.out / "queue.lock").open("a") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            with self.assertRaises(BlockingIOError):
                self.submit()
        self.local.assert_not_called()


if __name__ == "__main__":
    unittest.main()
